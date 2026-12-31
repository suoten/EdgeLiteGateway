# drivers/infra — 协议附属子系统统一基础设施（ARCH-02）

> 背景见《EdgeLiteGateway_Deep_Audit_Report.md》ARCH-02：drivers/ 下 14 份按协议复制
> 粘贴又各自演化的附属模块（audit / config_version / ts_store / ota / offline_sync），
> 接口语义分裂，通用缺陷修复漏改率极高。

## 架构

```
协议适配层（保持公开 API 不变）          统一核心（本包）
FinsAudit        ────────────────▶  ProtocolAuditCore
ModbusAudit      ────────────────▶  （线程安全环形缓冲 + 查询/CSV/统计）
OpcUaAudit       ────────────────▶

FinsConfigVersionManager   ──────▶  SqliteConfigVersionManager
OpcUaConfigVersionManager  ──────▶  （aiosqlite 版本链 + 审计轨迹，db_path 可配）
S7ConfigVersionManager     ──────▶
```

## 已完成

| 子系统 | 统一核心 | 适配层 | 行为修复 |
|--------|----------|--------|----------|
| audit | `audit.ProtocolAuditCore` | `fins_audit` / `modbus_audit` / `opcua_audit` | FINS/OPC UA 原 deque 无锁读写 → 统一 threading.Lock；Modbus 淘汰逻辑原子化 |
| config_version | `config_version.SqliteConfigVersionManager` | `fins_config_version` / `s7_config_version` / `opcua_config_version` | **S7 由纯内存实现改为 sqlite 持久化**，重启后配置历史不再丢失；**STOR-02: 三份协议库收敛为共享库 `data/config_versions.db`（fins/s7/opcua 表前缀隔离），旧独立库首次初始化自动迁移并改名 `*.migrated`** |

所有适配层保持既有公开类名与方法签名，驱动（fins.py / modbus_*.py / opcua.py / s7.py）零改动。
唯一 API 变化：`S7ConfigVersionManager.diff_versions` 由 sync 改为 async（驱动未调用；行为测试见 `tests/test_drivers_infra.py`）。

## 待迁移（按风险排序）

| 子系统 | 现状 | 迁移要点 |
|--------|------|----------|
| ts_store（含时序库收敛） | 4 份实现 schema 与写入模型差异大：FINS/Modbus 用 aiosqlite（Modbus 有批量写线程），OPC UA 内存队列 + 云端同步，S7 内存聚合 | 先统一 schema（值列 vs JSON 需决策）→ 逐协议灰度 → 保留 `query_latest` 等驱动侧 API |
| ota | FINS（同步、返回 bool）/ S7（async、返回 dict）/ OPC UA（社区版不支持桩）| 先统一返回语义 `OtaResult{ok, version, error}`，三份适配层做返回形状兼容 |
| modbus config_version | 全局版本号 + 导入导出 + 完整性校验，与其他协议的设备维度版本链语义不同 | 评估是否拆出"导入导出/完整性校验"通用能力供其余协议复用 |
| offline_sync | Modbus 已共享 `drivers/offline_sync.py`；FINS/S7/OPC UA/AB 各自持有 OfflineSyncManager | 将 Modbus 版泛化（ts_store 接口参数化）后逐协议替换 |
