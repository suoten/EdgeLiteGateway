"""驱动共享基础设施层（ARCH-02 统一）

drivers/ 下各协议（FINS/Modbus/OPC UA/S7/MC/AB...）的附属子系统——审计、配置版本、
时序落盘、OTA、离线同步——历史上按协议复制粘贴又各自演化，接口语义完全分裂
（详见《EdgeLiteGateway_Deep_Audit_Report.md》ARCH-02）。每次修复一个通用缺陷
（审计持久化、并发锁、队列溢出）都需要排查 4~5 份平行代码，漏改率极高。

本包把可共享的逻辑收敛为协议无关的核心实现，各协议模块改为薄适配层委托核心，
保持既有公开类名与方法签名不变（驱动与上层调用零改动）。

已统一（核心实现 + 薄适配）：
- ``audit``: ProtocolAuditCore —— 三份协议审计（FINS/Modbus/OPC UA）统一存储与查询
- ``config_version``: SqliteConfigVersionManager —— FINS/OPC UA/S7 配置版本统一持久化

统一路线图（尚未迁移，迁移前以各模块现状为准）：
- ts_store: 四份实现 schema 与写入模型差异大（值列 vs JSON、直写 vs 批量写线程、
  内存 vs sqlite），需先设计统一 schema 再迁移
- ota: FINS(同步 bool 返回)/S7(异步 dict 返回)/OPC UA(社区版不支持桩) 三套生命周期
- 离线同步: Modbus 用 drivers/offline_sync.py 共享实现，FINS/S7/OPC UA/AB 仍各自持有
"""

from __future__ import annotations

from edgelite.drivers.infra.audit import ProtocolAuditCore
from edgelite.drivers.infra.config_version import SqliteConfigVersionManager

__all__ = ["ProtocolAuditCore", "SqliteConfigVersionManager"]
