"""drivers/infra 统一基础设施层行为测试（ARCH-02）

覆盖:
- ProtocolAuditCore: 线程安全环形缓冲、过滤查询、CSV 导出、统计
- 三份协议审计适配层: 既有公开行为保持（全局记录纳入规则、CSV/统计键名、转发）
- SqliteConfigVersionManager: 版本链持久化、回滚、diff、重启后数据保留
- S7ConfigVersionManager: 内存实现 → sqlite 迁移后的语义兼容（含重启保留验证）
"""

from __future__ import annotations

import asyncio
import threading

import pytest

from edgelite.drivers.fins_audit import FinsAudit
from edgelite.drivers.fins_config_version import FinsConfigVersionManager
from edgelite.drivers.infra import ProtocolAuditCore, SqliteConfigVersionManager
from edgelite.drivers.modbus_audit import ModbusAudit
from edgelite.drivers.opcua_audit import OpcUaAudit, OpcUaAuditAction
from edgelite.drivers.s7_config_version import S7ConfigVersionManager


@pytest.fixture(autouse=True)
def _isolate_cwd(tmp_path, monkeypatch):
    """隔离工作目录：各 manager 默认 legacy 路径是相对路径，防止测试触到仓库真实 data/ 目录。"""
    monkeypatch.chdir(tmp_path)


# ── ProtocolAuditCore ──


class TestProtocolAuditCore:
    def test_append_and_query(self):
        core = ProtocolAuditCore()
        core.append("dev1", "failover", {"a": 1})
        core.append("dev2", "rbac_check", {"b": 2})
        core.append("dev1", "write", {"c": 3})
        assert len(core.snapshot()) == 3
        recent = core.query(limit=2)
        assert [r["action"] for r in recent] == ["write", "rbac_check"]  # 倒序
        by_dev = core.query(device_id="dev1", limit=10)
        assert [r["action"] for r in by_dev] == ["write", "failover"]

    def test_include_device_ids(self):
        core = ProtocolAuditCore()
        core.append("global", "ota_start", {})
        core.append("dev1", "write", {})
        got = core.query(device_id="dev1", include_device_ids=("global",), limit=10)
        assert len(got) == 2

    def test_ring_buffer_overflow(self):
        core = ProtocolAuditCore(max_records=5)
        for i in range(10):
            core.append("d", f"a{i}", {})
        assert len(core.snapshot()) == 5
        assert [r["action"] for r in core.query(limit=10)] == ["a9", "a8", "a7", "a6", "a5"]

    def test_thread_safety(self):
        core = ProtocolAuditCore(max_records=5000)
        errors: list[Exception] = []

        def worker(n: int) -> None:
            try:
                for i in range(200):
                    core.append(f"dev{n}", f"action_{i}", {"seq": i})
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        assert len(core.snapshot()) == 1600
        assert core.stats()["by_device"]["dev0"] == 200

    def test_export_csv_and_service_forward(self):
        forwarded: list[dict] = []

        class Svc:
            def log(self, record: dict) -> None:
                forwarded.append(record)

        core = ProtocolAuditCore(Svc())
        core.append("dev1", "failover", {"primary": "1"})
        csv_out = core.export_csv("1970", "2999")
        assert "timestamp,device_id,action,details" in csv_out
        assert len(forwarded) == 1


# ── 协议适配层行为保持 ──


class TestFinsAudit:
    def test_log_and_get_by_device_includes_global(self):
        audit = FinsAudit()
        audit.log_failover("dev1", "1.1.1.1", "2.2.2.2")
        audit.log_ota("global", "ota_start", "2.0.0", "admin")
        audit.log_rbac_check("dev1", "write", "admin", True)
        got = audit.get_by_device("dev1", 10)
        assert len(got) == 3  # 含 global
        assert audit.get_stats()["total_records"] == 3
        assert "failover" in audit.get_stats()["action_counts"]

    def test_export_csv_required_args(self):
        audit = FinsAudit()
        audit.log_failover("dev1", "a", "b")
        out = audit.export_csv("1970-01-01", "2999-12-31")
        assert "failover" in out


class TestModbusAudit:
    @pytest.mark.asyncio
    async def test_log_methods(self):
        audit = ModbusAudit()
        await audit.log_write("dev1", "p1", 42, "op", "ok")
        await audit.log_failover("dev1", "h1", "h2")
        stats = audit.get_stats()
        assert stats["total"] == 2
        assert stats["by_action"]["write"] == 1
        got = audit.get_by_device("dev1", 10)
        assert got[0]["details"]["from"] == "h1"  # 倒序，最新在前
        assert got[1]["details"]["point"] == "p1"

    def test_exact_device_match_only(self):
        audit = ModbusAudit()
        audit._core.append("global", "ota_start", {})
        audit._core.append("dev1", "write", {})
        assert len(audit.get_by_device("dev1", 10)) == 1  # 不含 global


class TestOpcUaAudit:
    @pytest.mark.asyncio
    async def test_log_and_global_empty_device(self):
        audit = OpcUaAudit()
        await audit.log_ota("", OpcUaAuditAction.OTA_START, version="2.0.0")
        await audit.log_failover("dev1", "p", "b")
        got = audit.get_by_device("dev1", 10)
        assert len(got) == 2  # 空 device_id 视为全局
        stats = audit.get_stats()
        assert stats["total"] == 2
        assert stats["capacity"] == 10000

    @pytest.mark.asyncio
    async def test_async_service_forwarded_once(self):
        calls: list[dict] = []

        class AsyncSvc:
            async def log(self, record: dict) -> None:
                calls.append(record)

        audit = OpcUaAudit(AsyncSvc())
        await audit.log_failover("dev1", "p", "b")
        assert len(calls) == 1  # 只转发一次


# ── 配置版本统一核心 ──


class TestSqliteConfigVersionManager:
    @pytest.mark.asyncio
    async def test_version_chain_persist_and_rollback(self, tmp_path):
        db = str(tmp_path / "cv.db")
        mgr = FinsConfigVersionManager(db_path=db)
        v1 = await mgr.save_version("dev1", {"speed": 100}, "init", "op1")
        v2 = await mgr.save_version("dev1", {"speed": 200}, "tune", "op2")
        assert (v1, v2) == (1, 2)
        current = await mgr.get_current("dev1")
        assert current["config"] == {"speed": 200}
        rolled = await mgr.rollback("dev1", 1, "op3")
        assert rolled["config"] == {"speed": 100}
        trail = await mgr.get_audit_trail("dev1", 10)
        assert trail[0]["action"] == "rollback"
        await mgr.stop()

    @pytest.mark.asyncio
    async def test_persistence_across_restart(self, tmp_path):
        db = str(tmp_path / "cv.db")
        mgr = FinsConfigVersionManager(db_path=db)
        await mgr.save_version("dev1", {"a": 1}, "s", "op")
        await mgr.stop()
        mgr2 = FinsConfigVersionManager(db_path=db)
        current = await mgr2.get_current("dev1")
        assert current is not None and current["config"] == {"a": 1}
        await mgr2.stop()


class TestS7ConfigVersionManager:
    """S7 从内存实现迁移到 sqlite 后的语义兼容。"""

    @pytest.mark.asyncio
    async def test_save_and_current_shape(self, tmp_path):
        mgr = S7ConfigVersionManager(str(tmp_path / "s7cv.db"))
        info = await mgr.save_version("dev1", {"db1": {"start": 0}}, "init", "eng")
        assert set(info.keys()) == {"version", "device_id", "timestamp", "change_summary", "operator"}
        assert info["version"] == 1
        current = await mgr.get_current("dev1")
        assert "config" not in current
        cfg = await mgr.get_version_config("dev1", 1)
        assert cfg == {"db1": {"start": 0}}
        await mgr.stop()

    @pytest.mark.asyncio
    async def test_rollback_creates_new_version(self, tmp_path):
        mgr = S7ConfigVersionManager(str(tmp_path / "s7cv.db"))
        await mgr.save_version("dev1", {"x": 1}, "", "op")
        await mgr.save_version("dev1", {"x": 2}, "", "op")
        info = await mgr.rollback("dev1", 1, "op")
        assert info["version"] == 3  # 回滚创建新版本
        assert await mgr.get_version_config("dev1", 3) == {"x": 1}
        trail = await mgr.get_audit_trail("dev1", 10)
        assert trail[0]["action"] == "rollback"
        await mgr.stop()

    @pytest.mark.asyncio
    async def test_rollback_missing_raises(self, tmp_path):
        mgr = S7ConfigVersionManager(str(tmp_path / "s7cv.db"))
        with pytest.raises(ValueError):
            await mgr.rollback("dev1", 9, "op")
        await mgr.stop()

    @pytest.mark.asyncio
    async def test_diff_versions(self, tmp_path):
        mgr = S7ConfigVersionManager(str(tmp_path / "s7cv.db"))
        await mgr.save_version("dev1", {"a": 1, "b": 2}, "", "op")
        await mgr.save_version("dev1", {"b": 3, "c": 4}, "", "op")
        d = await mgr.diff_versions("dev1", 1, 2)
        assert d["only_in_a"] == ["a"]
        assert d["only_in_b"] == ["c"]
        assert d["changed"] == ["b"]
        with pytest.raises(ValueError):
            await mgr.diff_versions("dev1", 1, 99)
        await mgr.stop()

    @pytest.mark.asyncio
    async def test_persistence_across_restart(self, tmp_path):
        db = str(tmp_path / "s7cv.db")
        mgr = S7ConfigVersionManager(db)
        await mgr.save_version("dev1", {"x": 1}, "", "op")
        await mgr.stop()
        mgr2 = S7ConfigVersionManager(db)
        current = await mgr2.get_current("dev1")
        assert current is not None and current["version"] == 1
        await mgr2.stop()


def test_infra_exports():
    """infra 包公开导出检查。"""
    assert ProtocolAuditCore is not None
    assert SqliteConfigVersionManager is not None


# ── STOR-02: 配置版本共享库收敛与旧库自动迁移 ──


class TestSharedConfigVersionDb:
    @pytest.mark.asyncio
    async def test_shared_db_table_prefixes(self, tmp_path):
        """三个协议共用同一 db 文件，以表前缀隔离且互不可见。"""
        db = str(tmp_path / "config_versions.db")
        fins = FinsConfigVersionManager(db_path=db)
        s7 = S7ConfigVersionManager(db_path=db)
        v = await fins.save_version("plc1", {"rate": 10}, "", "op")
        assert v == 1
        v = await s7.save_version("plc1", {"db": 1}, "", "op")  # 同名设备 ID 不串号
        assert v["version"] == 1  # S7 适配层返回版本信息字典
        assert (await fins.get_current("plc1"))["config"] == {"rate": 10}
        assert await s7.get_version_config("plc1", 1) == {"db": 1}  # S7 get_current 不含 config
        await fins.stop()
        await s7.stop()

    @pytest.mark.asyncio
    async def test_legacy_migration(self, tmp_path):
        """旧独立库存在时，首次初始化自动迁移进共享库并改名 *.migrated。"""
        import os

        # autouse fixture 已 chdir 到 tmp_path，默认路径 data/* 即 tmp_path/data/*
        legacy = tmp_path / "data" / "fins_config_versions.db"
        legacy.parent.mkdir(parents=True)
        # 构造旧库（旧表名 config_versions / config_audit_trail）
        import sqlite3

        conn = sqlite3.connect(str(legacy))
        conn.execute(
            "CREATE TABLE config_versions (id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, "
            "version INTEGER, config_json TEXT, change_summary TEXT, operator TEXT, created_at REAL)"
        )
        conn.execute(
            "CREATE TABLE config_audit_trail (id INTEGER PRIMARY KEY AUTOINCREMENT, device_id TEXT, "
            "version INTEGER, action TEXT, operator TEXT, details TEXT, created_at REAL)"
        )
        conn.execute(
            "INSERT INTO config_versions (device_id, version, config_json, change_summary, operator, created_at) "
            "VALUES ('dev1', 1, '{\"a\": 1}', 'init', 'op', 1700000000)"
        )
        conn.commit()
        conn.close()

        mgr = FinsConfigVersionManager()  # 默认路径 data/config_versions.db
        current = await mgr.get_current("dev1")
        assert current is not None and current["config"] == {"a": 1}
        # 新版本继续自增
        v = await mgr.save_version("dev1", {"a": 2}, "t", "op")
        assert v == 2
        await mgr.stop()
        assert os.path.exists(str(legacy) + ".migrated")
        assert not os.path.exists(str(legacy))

    @pytest.mark.asyncio
    async def test_backup_sidecar_list_contains_shared_db(self):
        """备份清单应包含共享库且不再包含旧独立库路径。"""
        from edgelite.storage.database import _SQLITE_SIDECAR_DBS

        paths = {p for _, p in _SQLITE_SIDECAR_DBS}
        assert "data/config_versions.db" in paths
        for legacy in (
            "data/fins_config_versions.db",
            "data/s7_config_versions.db",
            "data/opcua_config_versions.db",
            "data/mc_config_versions.db",
            "data/ab_config_versions.db",
        ):
            assert legacy not in paths
