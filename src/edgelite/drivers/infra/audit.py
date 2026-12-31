"""协议驱动审计统一核心（ARCH-02）

此前 FINS/Modbus/OPC UA 三份审计模块各自维护一份 deque(maxlen=10000) 内存环形缓冲
（Modbus 用 list + Lock，FINS/OPC UA 用无锁 deque——严格说都不是线程安全的），查询、
CSV 导出、统计逻辑三处重复且行为细节漂移（全局记录判定分别用 "global" 与 ""）。

``ProtocolAuditCore`` 收敛为唯一实现：
- 单一 threading.Lock 保护的环形缓冲（真正的线程安全）；
- 统一记录字典形状 {timestamp, epoch, device_id, action, details}；
- 可选外部 audit_service 转发（同步 best-effort，失败不抛出）；
- 统一过滤查询 / CSV 导出 / 统计，协议差异由适配层参数表达。

各协议公开类（FinsAudit / ModbusAudit / OpcUaAudit）改为薄适配层，保持原有
方法签名与返回形状不变。
"""

from __future__ import annotations

import csv
import io
import json
import logging
import threading
import time
from collections import deque
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

# 审计记录环形缓冲默认上限，超出后自动丢弃最旧记录
DEFAULT_MAX_AUDIT_RECORDS = 10000


def _make_record(device_id: str, action: str, details: dict[str, Any]) -> dict[str, Any]:
    """构造统一形状的审计记录。"""
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "epoch": time.time(),
        "device_id": device_id,
        "action": action,
        "details": details,
    }


class ProtocolAuditCore:
    """协议驱动审计统一核心。

    线程安全：所有读写均在 ``threading.Lock`` 保护下进行（修复旧实现中
    FINS/OPC UA 无锁 deque 与 Modbus 淘汰逻辑非原子的隐患）。

    Args:
        audit_service: 可选外部审计服务（需具备 ``log(record)`` 方法），
            ``append`` 时同步 best-effort 转发，失败只记 debug 不抛出。
            注意：转发在调用线程内完成，若服务 ``log`` 为 async 函数，适配层
            需在 async 上下文中自行 await（见 OpcUaAudit.log）。
        max_records: 环形缓冲上限，默认 10000。
    """

    def __init__(
        self,
        audit_service: Any = None,
        *,
        max_records: int = DEFAULT_MAX_AUDIT_RECORDS,
    ) -> None:
        self._audit_service = audit_service
        self._records: deque[dict[str, Any]] = deque(maxlen=max(1, int(max_records)))
        self._lock = threading.Lock()

    # ── 写入 ──

    def append(self, device_id: str, action: str, details: dict[str, Any]) -> dict[str, Any]:
        """追加一条审计记录，返回该记录（深拷贝无关，调用方勿修改）。"""
        record = _make_record(device_id, action, details)
        with self._lock:
            self._records.append(record)
        self._forward(record)
        return record

    def _forward(self, record: dict[str, Any]) -> None:
        """转发到外部审计服务（best-effort，同步调用，失败不中断主流程）。"""
        if self._audit_service is None:
            return
        try:
            log_fn = getattr(self._audit_service, "log", None)
            if callable(log_fn):
                log_fn(record)
        except Exception as e:  # noqa: BLE001 - 审计转发失败不应中断主流程
            logger.debug("[infra-audit] 转发到 audit_service 失败: %s", e)

    # ── 查询 ──

    def snapshot(self) -> list[dict[str, Any]]:
        """返回缓冲区快照（时间正序副本）。"""
        with self._lock:
            return list(self._records)

    def query(
        self,
        *,
        device_id: str | None = None,
        action: str | None = None,
        include_device_ids: tuple[str, ...] = (),
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """统一过滤查询（倒序，最多 limit 条）。

        Args:
            device_id: 精确匹配的设备 ID；None 表示不过滤。
            action: 精确匹配的动作；None 表示不过滤。
            include_device_ids: 除精确匹配外额外纳入的 device_id
                （用于表达"全局事件同时属于每台设备"的协议差异：
                FINS 传 ("global",)，OPC UA 传 ("",)）。
            limit: 返回上限；<=0 返回空列表。
        """
        if limit <= 0:
            return []
        results: list[dict[str, Any]] = []
        with self._lock:
            for record in reversed(self._records):
                if device_id is not None:
                    rec_dev = record.get("device_id")
                    if rec_dev != device_id and rec_dev not in include_device_ids:
                        continue
                if action is not None and record.get("action") != action:
                    continue
                results.append(record)
                if len(results) >= limit:
                    break
        return results

    # ── 导出 / 统计 ──

    def export_csv(
        self,
        start_time: str | None = None,
        end_time: str | None = None,
        *,
        details_serializer: Any = None,
    ) -> str:
        """导出指定时间范围内的记录为 CSV 字符串。

        时间过滤基于 timestamp 字符串比较（ISO 字典序）。details 序列化方式
        由适配层决定：FINS/Modbus 历史 str(dict)，OPC UA 历史 json.dumps。
        """
        serialize = details_serializer or (lambda d: str(d))
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["timestamp", "device_id", "action", "details"])
        with self._lock:
            records = list(self._records)
        for record in records:
            ts = record.get("timestamp", "")
            if start_time and ts < start_time:
                continue
            if end_time and ts > end_time:
                continue
            details = record.get("details", {})
            try:
                details_str = serialize(details)
            except (TypeError, ValueError):
                details_str = str(details)
            writer.writerow([ts, record.get("device_id", ""), record.get("action", ""), details_str])
        return output.getvalue()

    def count_by(self, key: str) -> dict[str, int]:
        """按记录字段统计出现次数（如 "action" / "device_id"）。"""
        counts: dict[str, int] = {}
        with self._lock:
            for record in self._records:
                k = str(record.get(key, ""))
                counts[k] = counts.get(k, 0) + 1
        return counts

    def stats(self) -> dict[str, Any]:
        """通用统计信息（适配层可在此基础上补充协议特有键）。"""
        with self._lock:
            total = len(self._records)
            capacity = self._records.maxlen
        return {
            "total": total,
            "capacity": int(capacity) if capacity else 0,
            "by_action": self.count_by("action"),
            "by_device": self.count_by("device_id"),
        }
