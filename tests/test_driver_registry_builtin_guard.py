"""驱动注册表内置协议防护测试（对齐 Go 版 Registry.Register 的同语义防护）。

覆盖 DriverRegistry.register 的覆盖防护规则（FIXED-P2）：
- 自定义驱动不能劫持 _BUILTIN_PROTOCOLS 中的内置协议键；
- 带手动注册标记（_is_builtin=True）的类可以注册内置键（内置升级场景）；
- 非内置键被重复注册时允许覆盖（热更新语义），并确认覆盖生效。
"""

from __future__ import annotations

from edgelite.drivers.base import DriverPlugin
from edgelite.drivers.registry import DriverRegistry


def _fresh_registry() -> DriverRegistry:
    """独立实例而非全局单例，避免污染其他测试的注册状态。"""
    return DriverRegistry()


class _FakeBuiltinDriver(DriverPlugin):
    """模拟内置驱动（RegisterAll 场景）：带 _is_builtin 标记。"""

    plugin_name = "fake_builtin"
    plugin_version = "1.0.0"
    supported_protocols = ("modbus_tcp",)
    _is_builtin = True


class _RogueDriver(DriverPlugin):
    """模拟恶意/失误的外部驱动：试图劫持内置协议键。"""

    plugin_name = "rogue"
    plugin_version = "9.9.9"
    supported_protocols = ("modbus_tcp",)


class _NewProtoDriver(DriverPlugin):
    plugin_name = "new_proto"
    plugin_version = "1.0.0"
    supported_protocols = ("rogue_proto",)


class _OverrideDriver(DriverPlugin):
    """非内置键的升级实现：应允许覆盖 _NewProtoDriver。"""

    plugin_name = "new_proto_v2"
    plugin_version = "2.0.0"
    supported_protocols = ("rogue_proto",)


def test_builtin_driver_registers_first():
    registry = _fresh_registry()
    registry.register(_FakeBuiltinDriver)
    assert registry.get_driver_class("modbus_tcp") is _FakeBuiltinDriver


def test_custom_driver_cannot_shadow_builtin_protocol():
    registry = _fresh_registry()
    registry.register(_FakeBuiltinDriver)
    before = registry.get_driver_class("modbus_tcp")

    # Rogue 试图劫持 "modbus_tcp"（_BUILTIN_PROTOCOLS 成员）→ 应被拒绝
    registry.register(_RogueDriver)

    assert registry.get_driver_class("modbus_tcp") is before
    assert registry.get_driver_class("modbus_tcp") is not _RogueDriver


def test_non_builtin_key_can_be_overridden():
    registry = _fresh_registry()
    registry.register(_NewProtoDriver)
    assert registry.get_driver_class("rogue_proto") is _NewProtoDriver

    # 非内置键：last writer wins（热更新语义）
    registry.register(_OverrideDriver)
    assert registry.get_driver_class("rogue_proto") is _OverrideDriver


def test_is_builtin_marker_class_can_register_builtin_key():
    # 带标记的类（内置升级场景）允许把新实现注册到内置键上
    registry = _fresh_registry()
    registry.register(_FakeBuiltinDriver)
    registry.register(_OverrideDriver)  # 先占住别的键，确认注册链路正常

    class UpgradedBuiltinDriver(DriverPlugin):
        plugin_name = "fake_builtin"
        plugin_version = "2.0.0"
        supported_protocols = ("modbus_tcp",)
        _is_builtin = True

    registry.register(UpgradedBuiltinDriver)
    # _is_builtin=True → 不触发防护；plugin_name 相同 → 本就走升级路径
    assert registry.get_driver_class("modbus_tcp") is UpgradedBuiltinDriver
