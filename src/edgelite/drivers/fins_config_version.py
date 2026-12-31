"""FINS 驱动配置版本管理 —— infra 统一核心的 FINS 适配层（ARCH-02）

原实现（约 290 行 aiosqlite 两表版本控制）已上移到
:mod:`edgelite.drivers.infra.config_version`，本文件仅保留协议适配差异：

关键差异（相对 OPC UA/S7）：
- get_versions 接收 2 个参数（device_id, limit），而非 1 个（OPC UA 有默认值）
- save_version 的 change_summary/operator 为必传位置参数（无默认值）
- stop() 为 async 方法（fins.py:1136 需要 await）
"""

from __future__ import annotations

from typing import Any

from edgelite.drivers.infra.config_version import SqliteConfigVersionManager

_DB_PATH = "data/config_versions.db"  # STOR-02: 五份协议配置版本库收敛为共享库（表前缀隔离）
_LEGACY_DB_PATH = "data/fins_config_versions.db"


class FinsConfigVersionManager(SqliteConfigVersionManager):
    """FINS 配置版本管理器（全异步实现，委托 infra 统一核心）。

    使用 aiosqlite 持久化配置快照，连接惰性初始化（首次操作时建立）。
    每台设备维护独立的版本号序列（从 1 开始自增）。
    数据落盘到共享库 ``data/config_versions.db`` 的 ``fins_config_versions`` /
    ``fins_config_audit_trail`` 表；旧独立库 ``data/fins_config_versions.db``
    在首次初始化时自动迁移（STOR-02）。
    """

    def __init__(self, db_path: str = _DB_PATH) -> None:
        super().__init__(db_path, table_prefix="fins", legacy_db_path=_LEGACY_DB_PATH)

    async def save_version(
        self,
        device_id: str,
        config: dict[str, Any],
        change_summary: str,
        operator: str,
    ) -> int:
        """保存配置快照，返回新版本号（从 1 开始自增）。

        保持既有签名：change_summary 与 operator 为必传位置参数。
        """
        return await super().save_version(device_id, config, change_summary, operator)

    async def get_versions(self, device_id: str, limit: int = 200) -> list[dict[str, Any]]:
        """获取设备历史版本列表（倒序，最多 limit 条）。

        注意：接收 2 个参数（device_id, limit），与 OPC UA/S7 的 1 参数签名不同。
        """
        return await super().get_versions(device_id, limit)
