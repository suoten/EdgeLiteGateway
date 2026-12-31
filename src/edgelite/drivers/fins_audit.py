"""FINS 驱动审计日志 —— infra 统一核心的 FINS 适配层（ARCH-02）

存储/查询/导出/统计逻辑已上移到 :mod:`edgelite.drivers.infra.audit` 的
``ProtocolAuditCore``（修复了原实现无锁 deque 的线程安全隐患），本文件仅保留
FINS 协议的接口适配差异：

关键差异（相对 OPC UA/S7）：
- 所有方法均为同步（sync），无 async 方法
- 不使用枚举，action 直接以字符串表达
- log_ota 接收 4 个位置参数（scope/action/version/role）
- export_csv 必传 2 个时间参数，无默认值
- get_by_device 同时纳入 device_id='global' 的全局记录
- CSV details 列使用 str(dict) 序列化（区别于 OPC UA 的 json.dumps）
"""

from __future__ import annotations

from typing import Any

from edgelite.drivers.infra.audit import DEFAULT_MAX_AUDIT_RECORDS, ProtocolAuditCore

__all__ = ["FinsAudit"]


class FinsAudit:
    """FINS 驱动审计日志器（纯同步实现，委托 infra 统一核心）。

    所有审计记录保存在线程安全的环形缓冲 deque(maxlen=10000) 中，进程重启后丢失。
    若构造时传入 audit_service（具备 log 等方法的服务对象），
    会同时尝试将记录转发给该服务做持久化，但转发失败不影响本地记录。
    """

    def __init__(self, audit_service: Any = None) -> None:
        self._core = ProtocolAuditCore(audit_service, max_records=DEFAULT_MAX_AUDIT_RECORDS)

    def log_failover(self, device_id: str, primary_ip: str, backup_ip: str) -> None:
        """记录主备链路切换事件。"""
        self._core.append(device_id, "failover", {"primary_ip": primary_ip, "backup_ip": backup_ip})

    def log_rbac_check(self, device_id: str, permission: str, role: str, granted: bool) -> None:
        """记录 RBAC 权限校验结果。"""
        self._core.append(
            device_id,
            "rbac_check",
            {"permission": permission, "role": role, "granted": bool(granted)},
        )

    def log_config_version(
        self,
        device_id: str,
        action: str,
        *,
        to_version: int | None = None,
        from_version: int | None = None,
        operator: str | None = None,
    ) -> None:
        """记录配置版本管理操作（action 如 save/rollback）。"""
        self._core.append(
            device_id,
            f"config_{action}",
            {"to_version": to_version, "from_version": from_version, "operator": operator},
        )

    def log_ota(self, scope: str, action: str, version: str, role: str) -> None:
        """记录 OTA 固件升级生命周期事件。

        Args:
            scope: 作用域，例如 global
            action: 动作名称，例如 ota_start / ota_completed
            version: 目标固件版本字符串
            role: 发起操作的用户角色
        """
        self._core.append(scope, action, {"version": version, "role": role})

    def get_recent(self, limit: int) -> list[dict[str, Any]]:
        """获取最近的审计记录（按时间倒序，最多 limit 条）。"""
        return self._core.query(limit=limit)

    def get_by_device(self, device_id: str, limit: int) -> list[dict[str, Any]]:
        """按设备 ID 过滤审计记录（倒序，最多 limit 条）。

        全局作用域（device_id='global'）的记录（如 OTA 事件）同时纳入
        每台设备的审计视图，因为全局事件同样影响具体设备。
        """
        return self._core.query(device_id=device_id, include_device_ids=("global",), limit=limit)

    def get_by_action(self, action: str, limit: int) -> list[dict[str, Any]]:
        """按 action 过滤审计记录（倒序，最多 limit 条）。"""
        return self._core.query(action=action, limit=limit)

    def export_csv(self, start_time: str, end_time: str) -> str:
        """导出指定时间范围内的审计记录为 CSV 字符串。

        时间范围过滤基于记录 timestamp 字符串比较，兼容 ISO 与 YYYY-MM-DD。
        """
        return self._core.export_csv(start_time, end_time)

    def get_stats(self) -> dict[str, Any]:
        """获取审计统计信息（保持既有键名）。"""
        stats = self._core.stats()
        return {
            "total_records": stats["total"],
            "max_capacity": stats["capacity"],
            "action_counts": stats["by_action"],
        }
