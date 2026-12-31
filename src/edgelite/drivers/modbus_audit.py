"""Modbus 操作审计 —— infra 统一核心的 Modbus 适配层（ARCH-02）

存储/查询/导出/统计逻辑已上移到 :mod:`edgelite.drivers.infra.audit` 的
``ProtocolAuditCore``，本文件仅保留 Modbus 协议的接口适配差异：

关键差异（相对 FINS/OPC UA）：
- log_* 方法为 async（实际写入是同步内存操作，保持既有签名以免改动调用方）
- 动作使用 ``ModbusAuditAction`` StrEnum 表达
- get_by_device 仅精确匹配（不纳入全局记录）
- stats 返回 {total, by_action}（区别于 FINS/OPC UA 的键名）
- AuditRecord dataclass 与 ModbusAuditAction 为既有公开导出，保留以兼容
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from edgelite.drivers.infra.audit import DEFAULT_MAX_AUDIT_RECORDS, ProtocolAuditCore

__all__ = ["ModbusAudit", "ModbusAuditAction", "AuditRecord"]


class ModbusAuditAction(StrEnum):
    """审计动作类型枚举"""

    WRITE = "write"
    CONFIG_CHANGE = "config_change"
    FAILOVER = "failover"
    RECONNECT = "reconnect"
    READ = "read"


class AuditRecord:
    """单条审计记录（兼容保留的 dataclass 形状）。

    内部存储已统一为字典，此类仅为兼容既有导入而保留。
    """

    def __init__(self, timestamp: str, device_id: str, action: str, details: dict[str, Any] | None = None) -> None:
        self.timestamp = timestamp
        self.device_id = device_id
        self.action = action
        self.details = details if details is not None else {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "device_id": self.device_id,
            "action": self.action,
            "details": self.details,
        }


def _to_dict(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp": record["timestamp"],
        "device_id": record["device_id"],
        "action": record["action"],
        "details": record["details"],
    }


class ModbusAudit:
    """Modbus 操作审计日志（委托 infra 统一核心）

    最大容量 10000 条 (FIFO 淘汰)，线程安全。
    """

    _MAX_RECORDS = DEFAULT_MAX_AUDIT_RECORDS

    def __init__(self) -> None:
        self._core = ProtocolAuditCore(max_records=self._MAX_RECORDS)

    async def log_write(self, device_id: str, point: str, value: Any, operator: str = "", status: str = "") -> None:
        """记录写操作"""
        self._core.append(
            device_id,
            ModbusAuditAction.WRITE,
            {"point": point, "value": value, "operator": operator, "status": status},
        )

    async def log_config_change(
        self, device_id: str, keys: list[str], old_config: dict, new_config: dict, operator: str = ""
    ) -> None:
        """记录配置变更"""
        self._core.append(
            device_id,
            ModbusAuditAction.CONFIG_CHANGE,
            {"keys": keys, "old": old_config, "new": new_config, "operator": operator},
        )

    async def log_failover(self, device_id: str, from_host: str, to_host: str) -> None:
        """记录故障转移"""
        self._core.append(device_id, ModbusAuditAction.FAILOVER, {"from": from_host, "to": to_host})

    async def log_reconnect(self, device_id: str, success: bool = True) -> None:
        """记录重连事件"""
        self._core.append(device_id, ModbusAuditAction.RECONNECT, {"success": success})

    def get_recent(self, limit: int = 100) -> list[dict[str, Any]]:
        """获取最近的审计记录"""
        return [_to_dict(r) for r in self._core.query(limit=limit)]

    def get_by_device(self, device_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """按设备 ID 查询审计记录"""
        return [_to_dict(r) for r in self._core.query(device_id=device_id, limit=limit)]

    def get_by_action(self, action: ModbusAuditAction | str, limit: int = 100) -> list[dict[str, Any]]:
        """按动作类型查询审计记录"""
        action_value = action.value if isinstance(action, ModbusAuditAction) else str(action)
        return [_to_dict(r) for r in self._core.query(action=action_value, limit=limit)]

    def get_stats(self) -> dict[str, Any]:
        """获取审计统计摘要"""
        stats = self._core.stats()
        return {"total": stats["total"], "by_action": stats["by_action"]}

    def export_csv(self, start_time: str | None = None, end_time: str | None = None) -> str:
        """导出审计记录为 CSV 字符串"""
        return self._core.export_csv(start_time, end_time)
