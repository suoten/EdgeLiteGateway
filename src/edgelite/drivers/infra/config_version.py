"""协议驱动配置版本管理统一核心（ARCH-02 / STOR-02）

此前只有 FINS 用 aiosqlite 持久化，OPC UA 委托 FINS 实现，而 S7 是纯内存实现
（进程重启即丢全部配置历史）、Modbus 是另一套全局版本号 + 同步 sqlite3 的独立实现。
本模块把 FINS 的 aiosqlite 两表实现泛化为协议无关基座，供各协议适配层复用：

- ``SqliteConfigVersionManager``: 设备维度版本链 + 审计轨迹，db_path 可配置；
  FINS/OPC UA/S7 的配置版本存储统一落到这一份实现上（STOR-02: 多协议可共享同一
  db 文件，以 ``table_prefix`` 隔离表名，旧独立库自动一次性迁移）。
- Modbus 配置版本（全局版本号 + 导入导出 + 完整性校验）API 语义不同，暂独立保留。

并发模型：aiosqlite 单连接惰性初始化，WAL + busy_timeout；同一连接上的操作由
事件循环串行化，跨任务安全。
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiosqlite

logger = logging.getLogger(__name__)

_CREATE_VERSIONS_TABLE = """
CREATE TABLE IF NOT EXISTS {vt} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    change_summary TEXT NOT NULL DEFAULT '',
    operator TEXT NOT NULL DEFAULT 'system',
    created_at REAL NOT NULL,
    UNIQUE(device_id, version)
)
"""

_CREATE_AUDIT_TABLE = """
CREATE TABLE IF NOT EXISTS {at} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    version INTEGER,
    action TEXT NOT NULL,
    operator TEXT NOT NULL DEFAULT 'system',
    details TEXT,
    created_at REAL NOT NULL
)
"""

_CREATE_INDEX_DEVICE = """
CREATE INDEX IF NOT EXISTS {ix}
ON {vt} (device_id, version DESC)
"""

_CREATE_INDEX_AUDIT_DEVICE = """
CREATE INDEX IF NOT EXISTS {ix}
ON {at} (device_id, created_at DESC)
"""


class SqliteConfigVersionManager:
    """基于 aiosqlite 的设备维度配置版本管理器（协议无关基座）。

    两张表：``{prefix}_config_versions``（版本快照）与
    ``{prefix}_config_audit_trail``（变更轨迹），连接惰性初始化（首次操作时建立），
    每台设备独立的版本号序列（从 1 自增）。

    Args:
        db_path: SQLite 数据库文件路径（多协议可共享同一文件，以表前缀隔离）。
        table_prefix: 表名前缀，如 "fins" → fins_config_versions / fins_config_audit_trail。
        legacy_db_path: 旧版独立数据库文件路径；首次初始化时若存在且目标表为空，
            自动将其数据迁移进共享库并把旧文件改名为 ``*.migrated``（STOR-02 收敛）。
    """

    def __init__(self, db_path: str, *, table_prefix: str = "config", legacy_db_path: str | None = None) -> None:
        self._db_path = db_path
        self._table_prefix = table_prefix
        self._legacy_db_path = legacy_db_path
        self._db: aiosqlite.Connection | None = None

    # ── 表名 / SQL 辅助 ──

    @property
    def _versions_table(self) -> str:
        return f"{self._table_prefix}_config_versions"

    @property
    def _audit_table(self) -> str:
        return f"{self._table_prefix}_config_audit_trail"

    def _sql(self, template: str) -> str:
        """把含 {vt}/{at} 占位符的 SQL 模板渲染为实际表名。

        表名来自受控的 table_prefix 属性（仅允许出现在建表语句中），无注入面。
        """
        return template.format(vt=self._versions_table, at=self._audit_table)

    async def _ensure_db(self) -> aiosqlite.Connection:
        """惰性初始化数据库连接与表结构。"""
        if self._db is not None:
            return self._db
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(self._db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA synchronous=NORMAL")
        await self._db.execute("PRAGMA busy_timeout=5000")
        await self._db.execute(self._sql(_CREATE_VERSIONS_TABLE))
        await self._db.execute(self._sql(_CREATE_AUDIT_TABLE))
        await self._db.execute(
            _CREATE_INDEX_DEVICE.format(vt=self._versions_table, ix=f"idx_{self._table_prefix}_versions_device")
        )
        await self._db.execute(
            _CREATE_INDEX_AUDIT_DEVICE.format(at=self._audit_table, ix=f"idx_{self._table_prefix}_audit_device")
        )
        await self._db.commit()
        await self._migrate_legacy()
        logger.info("[infra-cv] 配置版本数据库已初始化: %s (tables: %s)", self._db_path, self._table_prefix)
        return self._db

    async def _migrate_legacy(self) -> None:
        """一次性迁移旧版独立数据库到共享库（STOR-02）。

        条件：legacy 文件存在且目标 versions 表为空。迁移完成后旧文件改名为
        ``*.migrated`` 防止重复迁移；迁移失败仅告警，不阻塞正常初始化。
        """
        legacy = self._legacy_db_path
        if not legacy or not os.path.exists(legacy):
            return
        db = self._db
        assert db is not None
        cursor = await db.execute(self._sql("SELECT COUNT(*) FROM {vt}"))
        row = await cursor.fetchone()
        if row and row[0] > 0:
            # 共享库已有数据，不再迁移，仅改名旧文件避免歧义
            try:
                os.rename(legacy, legacy + ".migrated")
                logger.info("[infra-cv] 共享库已有数据，旧库仅改名: %s", legacy)
            except OSError as e:
                logger.debug("[infra-cv] 旧库改名失败: %s (%s)", legacy, e)
            return
        try:
            # 注意：不能用 ATTACH + INSERT...SELECT —— 主连接是 WAL 而旧库是 rollback
            # journal，SQLite 不允许在同一事务中跨两种 journal 模式的库写入（报
            # "database legacy is locked"）。改用独立只读连接取数后逐批写入。
            import sqlite3 as _sqlite3

            legacy_conn = _sqlite3.connect(legacy)
            try:
                version_rows = legacy_conn.execute(
                    "SELECT device_id, version, config_json, change_summary, operator, created_at FROM config_versions"
                ).fetchall()
                trail_rows = legacy_conn.execute(
                    "SELECT device_id, version, action, operator, details, created_at FROM config_audit_trail"
                ).fetchall()
            finally:
                legacy_conn.close()
            if version_rows:
                await db.executemany(
                    self._sql(
                        """INSERT INTO {vt}
                       (device_id, version, config_json, change_summary, operator, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)"""
                    ),
                    version_rows,
                )
            if trail_rows:
                await db.executemany(
                    self._sql(
                        """INSERT INTO {at}
                       (device_id, version, action, operator, details, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)"""
                    ),
                    trail_rows,
                )
            await db.commit()
            os.rename(legacy, legacy + ".migrated")
            logger.info(
                "[infra-cv] 旧配置版本库已迁移至共享库: %s -> %s (versions=%d, trail=%d)",
                legacy,
                self._db_path,
                len(version_rows),
                len(trail_rows),
            )
        except Exception as e:  # noqa: BLE001 - 迁移失败不阻塞正常初始化
            logger.warning("[infra-cv] 旧库迁移失败(legacy=%s): %s", legacy, e)

    # ── 写入 ──

    async def _insert_version(
        self,
        device_id: str,
        config: dict[str, Any],
        change_summary: str,
        operator: str,
        *,
        trail_action: str = "save",
    ) -> int:
        """写入新版本快照并记录轨迹，返回新版本号。

        trail_action 允许适配层表达协议差异（如 S7 的 rollback 语义会创建
        "rollback" 轨迹而非 "save"）。
        """
        db = await self._ensure_db()
        cursor = await db.execute(
            self._sql("SELECT COALESCE(MAX(version), 0) FROM {vt} WHERE device_id = ?"),
            (device_id,),
        )
        row = await cursor.fetchone()
        current_max = row[0] if row else 0
        new_version = current_max + 1
        config_json = json.dumps(config, ensure_ascii=False, default=str)
        now = time.time()
        await db.execute(
            self._sql(
                """INSERT INTO {vt}
               (device_id, version, config_json, change_summary, operator, created_at)
               VALUES (?, ?, ?, ?, ?, ?)"""
            ),
            (device_id, new_version, config_json, change_summary, operator, now),
        )
        await db.execute(
            self._sql(
                """INSERT INTO {at}
               (device_id, version, action, operator, details, created_at)
               VALUES (?, ?, ?, ?, ?, ?)"""
            ),
            (device_id, new_version, trail_action, operator, change_summary, now),
        )
        await db.commit()
        return new_version

    async def save_version(
        self,
        device_id: str,
        config: dict[str, Any],
        change_summary: str = "",
        operator: str = "system",
    ) -> int:
        """保存配置快照，返回新版本号（从 1 开始自增）。"""
        version = await self._insert_version(device_id, config, change_summary, operator, trail_action="save")
        logger.info(
            "[infra-cv] 保存配置版本: device=%s version=%d operator=%s db=%s",
            device_id,
            version,
            operator,
            self._db_path,
        )
        return version

    async def rollback(
        self,
        device_id: str,
        target_version: int,
        operator: str = "system",
    ) -> dict[str, Any] | None:
        """回滚到目标版本（轨迹记录 rollback，不删除后续版本），返回该版本完整记录。

        目标版本不存在返回 None。注意：与 S7 适配层的"回滚创建新版本"语义不同，
        基座回滚只写轨迹并返回目标配置；适配层可在此基础上自行补版本。
        """
        config_data = await self.get_version_config(device_id, target_version)
        if config_data is None:
            logger.warning("[infra-cv] 回滚失败-目标版本不存在: device=%s version=%d", device_id, target_version)
            return None
        db = await self._ensure_db()
        now = time.time()
        await db.execute(
            self._sql(
                """INSERT INTO {at}
               (device_id, version, action, operator, details, created_at)
               VALUES (?, ?, ?, ?, ?, ?)"""
            ),
            (device_id, target_version, "rollback", operator, f"rollback to v{target_version}", now),
        )
        await db.commit()
        logger.info("[infra-cv] 回滚配置: device=%s to_version=%d operator=%s", device_id, target_version, operator)
        return config_data

    # ── 查询 ──

    async def get_current(self, device_id: str) -> dict[str, Any] | None:
        """获取设备当前（最新）版本完整记录（含 config），无记录返回 None。"""
        db = await self._ensure_db()
        cursor = await db.execute(
            self._sql(
                """SELECT version, config_json, change_summary, operator, created_at
               FROM {vt}
               WHERE device_id = ?
               ORDER BY version DESC
               LIMIT 1"""
            ),
            (device_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "device_id": device_id,
            "version": row["version"],
            "config": json.loads(row["config_json"]),
            "change_summary": row["change_summary"],
            "operator": row["operator"],
            "created_at": datetime.fromtimestamp(row["created_at"], tz=UTC).isoformat(),
        }

    async def get_versions(self, device_id: str, limit: int = 200) -> list[dict[str, Any]]:
        """获取设备历史版本列表（倒序，最多 limit 条，不含配置正文）。"""
        db = await self._ensure_db()
        cursor = await db.execute(
            self._sql(
                """SELECT version, change_summary, operator, created_at
               FROM {vt}
               WHERE device_id = ?
               ORDER BY version DESC
               LIMIT ?"""
            ),
            (device_id, limit),
        )
        rows = await cursor.fetchall()
        return [
            {
                "device_id": device_id,
                "version": row["version"],
                "change_summary": row["change_summary"],
                "operator": row["operator"],
                "created_at": datetime.fromtimestamp(row["created_at"], tz=UTC).isoformat(),
            }
            for row in rows
        ]

    async def get_version_config(self, device_id: str, version: int) -> dict[str, Any] | None:
        """获取指定版本的完整记录（含 config），不存在返回 None。"""
        db = await self._ensure_db()
        cursor = await db.execute(
            self._sql(
                """SELECT version, config_json, change_summary, operator, created_at
               FROM {vt}
               WHERE device_id = ? AND version = ?"""
            ),
            (device_id, version),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "device_id": device_id,
            "version": row["version"],
            "config": json.loads(row["config_json"]),
            "change_summary": row["change_summary"],
            "operator": row["operator"],
            "created_at": datetime.fromtimestamp(row["created_at"], tz=UTC).isoformat(),
        }

    async def get_audit_trail(self, device_id: str, limit: int = 100) -> list[dict[str, Any]]:
        """获取设备配置变更审计轨迹（倒序，最多 limit 条）。"""
        db = await self._ensure_db()
        cursor = await db.execute(
            self._sql(
                """SELECT version, action, operator, details, created_at
               FROM {at}
               WHERE device_id = ?
               ORDER BY created_at DESC
               LIMIT ?"""
            ),
            (device_id, limit),
        )
        rows = await cursor.fetchall()
        return [
            {
                "device_id": device_id,
                "version": row["version"],
                "action": row["action"],
                "operator": row["operator"],
                "details": row["details"],
                "created_at": datetime.fromtimestamp(row["created_at"], tz=UTC).isoformat(),
            }
            for row in rows
        ]

    async def diff_versions(self, device_id: str, version_a: int, version_b: int) -> dict[str, Any]:
        """对比两个版本的配置差异。

        Returns:
            含 changes 列表的字典，每个变更项含 key/old_value/new_value。
            若任一版本不存在，changes 为空列表并在 missing 中标注。
        """
        config_a = await self.get_version_config(device_id, version_a)
        config_b = await self.get_version_config(device_id, version_b)
        result: dict[str, Any] = {
            "device_id": device_id,
            "version_a": version_a,
            "version_b": version_b,
            "changes": [],
        }
        if config_a is None:
            result["missing"] = f"version {version_a} not found"
            return result
        if config_b is None:
            result["missing"] = f"version {version_b} not found"
            return result
        cfg_a = config_a["config"] if isinstance(config_a["config"], dict) else {}
        cfg_b = config_b["config"] if isinstance(config_b["config"], dict) else {}
        all_keys = set(cfg_a.keys()) | set(cfg_b.keys())
        changes: list[dict[str, Any]] = []
        for key in sorted(all_keys):
            val_a = cfg_a.get(key)
            val_b = cfg_b.get(key)
            if val_a != val_b:
                changes.append({"key": key, "old_value": val_a, "new_value": val_b})
        result["changes"] = changes
        return result

    # ── 生命周期 ──

    async def stop(self) -> None:
        """关闭数据库连接。"""
        if self._db is not None:
            try:
                await self._db.close()
            except Exception as e:  # noqa: BLE001
                logger.debug("[infra-cv] 关闭数据库异常: %s", e)
            self._db = None
            logger.info("[infra-cv] 配置版本数据库已关闭: %s", self._db_path)
