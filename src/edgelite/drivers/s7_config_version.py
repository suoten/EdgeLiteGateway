"""S7 配置版本管理 —— infra 统一核心的 S7 适配层（ARCH-02）

原实现为纯内存存储（进程重启即丢全部配置历史），已改为委托
:mod:`edgelite.drivers.infra.config_version` 的 aiosqlite 持久化核心，
数据落盘到共享库 ``data/config_versions.db`` 的 ``s7_config_versions`` /
``s7_config_audit_trail`` 表（STOR-02 收敛），重启后版本链与审计轨迹保留。

保持既有公开方法签名与返回形状（s7.py 驱动调用零改动）：
- save_version 返回版本信息字典（不含 config）
- get_current 返回最新版本信息字典（不含 config）或 None
- get_version_config 返回配置正文（而非完整记录）或 None
- rollback 语义为"创建新版本、内容复制自目标版本"（区别于基座的只记轨迹）
- diff_versions 由同步改为 async（委托基座异步查询；s7.py 驱动未调用此方法）
"""

from __future__ import annotations

from typing import Any

from edgelite.drivers.infra.config_version import SqliteConfigVersionManager

_DB_PATH = "data/config_versions.db"  # STOR-02: 五份协议配置版本库收敛为共享库（表前缀隔离）
_LEGACY_DB_PATH = "data/s7_config_versions.db"


def _strip_config(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """把基座完整记录裁剪为 S7 既有返回形状（去除 config，created_at 改名 timestamp）。"""
    if record is None:
        return None
    info = {k: v for k, v in record.items() if k != "config"}
    info["timestamp"] = info.pop("created_at")
    return info


class S7ConfigVersionManager(SqliteConfigVersionManager):
    """S7 设备配置版本管理器（sqlite 持久化，委托 infra 统一核心）。

    为每个设备维护配置版本链，支持:
    - save_version: 保存新版本快照
    - get_current/get_versions: 查询版本信息
    - rollback: 回滚到指定版本（创建新版本）
    - diff_versions: 比较两个版本差异
    - get_audit_trail: 获取审计追踪记录
    """

    def __init__(self, db_path: str = _DB_PATH) -> None:
        super().__init__(db_path, table_prefix="s7", legacy_db_path=_LEGACY_DB_PATH)

    async def save_version(
        self,
        device_id: str,
        config: dict,
        change_summary: str = "",
        operator: str = "system",
    ) -> dict[str, Any]:
        """保存配置版本快照，返回版本信息字典（不含 config）。"""
        version = await self._insert_version(device_id, config, change_summary, operator, trail_action="save")
        record = await super().get_version_config(device_id, version)
        return {
            "version": version,
            "device_id": device_id,
            "timestamp": record["created_at"] if record else None,
            "change_summary": change_summary,
            "operator": operator,
        }

    async def get_current(self, device_id: str) -> dict[str, Any] | None:
        """获取设备当前（最新）版本信息（不含 config）。"""
        return _strip_config(await super().get_current(device_id))

    async def get_versions(self, device_id: str) -> list[dict[str, Any]]:
        """获取设备所有版本列表（不含 config，无实际上限——保持既有行为）。"""
        versions = await super().get_versions(device_id, limit=1_000_000)
        for v in versions:
            v["timestamp"] = v.pop("created_at")
        return versions

    async def get_version_config(self, device_id: str, version: int) -> dict[str, Any] | None:
        """获取指定版本的配置正文（区别于基座返回完整记录）。"""
        record = await super().get_version_config(device_id, version)
        return record["config"] if record is not None else None

    async def rollback(self, device_id: str, target_version: int, operator: str = "system") -> dict[str, Any]:
        """回滚到指定版本（创建新版本，内容复制自目标版本）。

        Raises:
            ValueError: 目标版本不存在（保持既有行为，与 FINS/OPC UA 返回 None 不同）。
        """
        target_config = await self.get_version_config(device_id, target_version)
        if target_config is None:
            raise ValueError(f"Version {target_version} not found for device {device_id}")
        summary = f"Rollback to version {target_version}"
        new_version = await self._insert_version(device_id, target_config, summary, operator, trail_action="rollback")
        record = await super().get_version_config(device_id, new_version)
        return {
            "version": new_version,
            "device_id": device_id,
            "timestamp": record["created_at"] if record else None,
            "change_summary": summary,
            "operator": operator,
        }

    async def diff_versions(self, device_id: str, version_a: int, version_b: int) -> dict[str, Any]:
        """比较两个版本的配置差异（async；原为同步内存实现，现委托基座）。

        Returns:
            {only_in_a: [...], only_in_b: [...], changed: [...], version_a, version_b}

        Raises:
            ValueError: 任一版本不存在。
        """
        config_a = await self.get_version_config(device_id, version_a)
        config_b = await self.get_version_config(device_id, version_b)
        if config_a is None or config_b is None:
            raise ValueError(f"Version(s) not found: {version_a}, {version_b}")
        keys_a = set(config_a.keys())
        keys_b = set(config_b.keys())
        changed = [k for k in keys_a & keys_b if config_a[k] != config_b[k]]
        return {
            "only_in_a": sorted(keys_a - keys_b),
            "only_in_b": sorted(keys_b - keys_a),
            "changed": sorted(changed),
            "version_a": version_a,
            "version_b": version_b,
        }

    async def stop(self) -> None:
        """停止管理器（关闭 sqlite 连接）。"""
        await super().stop()
