"""慢 I/O 子系统的命名隔离线程池（DRV-01）

问题背景：全仓 150+ 处同步调用（InfluxDB 写入、ONVIF SOAP、SQLite 备份、各协议
驱动、OpenCV 抽帧）此前全部挤在 ``asyncio.to_thread`` 的默认线程池里。asyncio
默认池上限仅 min(32, cpu_count + 4)，在 2-4 核边缘工控机上约 6-8 个线程。当某个
外部服务慢阻塞（InfluxDB 网络超时、摄像头无响应）时会耗尽全部槽位，连带拖慢
DNS 解析、配置保存与所有其他协议的采集调度。

本模块为不同慢 I/O 子系统分配相互隔离的 ``ThreadPoolExecutor``：
单个子系统打满自己的池不再影响其他子系统的调度。

用法（替代 ``await asyncio.to_thread(fn, *args)``）::

    from edgelite.pools import run_in_pool

    result = await run_in_pool("influx", write_fn, arg1, arg2)

池的并发度按子系统特征设定：外部网络 I/O（influx/onvif）给小池避免排队放大，
本地 CPU/磁盘（db/cv）按核数给小池。线程为按需创建、空闲回收。
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

logger = logging.getLogger(__name__)

# 各子系统池大小（2-4 核边缘设备场景下保持小池，避免内存与上下文切换开销）
_POOL_SIZES: dict[str, int] = {
    "influx": 2,  # InfluxDB 行协议写入/查询（网络 I/O）
    "onvif": 2,  # ONVIF SOAP 摄像头控制（网络 I/O，串行化更安全）
    "db": 2,  # SQLite 备份/检查点等本地磁盘 I/O
    "s7": 2,  # S7 协议同步 I/O
    "fins": 2,  # FINS 协议同步 I/O
    "mc": 2,  # MC 协议同步 I/O
    "opc": 2,  # OPC UA / OPC DA 同步 I/O
    "cv": 1,  # OpenCV 抽帧/缩放（CPU 密集，串行防争抢）
    "generic": 4,  # 未归类慢 I/O 兜底
}

_pools: dict[str, ThreadPoolExecutor] = {}
_pools_lock = threading.Lock()


def get_pool(name: str) -> ThreadPoolExecutor:
    """获取（惰性创建）指定子系统的线程池。

    未知名称回退到 "generic" 池并记录告警，避免拼写错误静默创建野生池。
    """
    with _pools_lock:
        if name in _pools:
            return _pools[name]
        if name not in _POOL_SIZES:
            logger.warning("[pools] 未知线程池名称 '%s'，回退到 generic 池", name)
            name = "generic"
            if name in _pools:
                return _pools[name]
        size = _POOL_SIZES[name]
        # thread_name_prefix 便于在线程转储中定位子系统
        pool = ThreadPoolExecutor(
            max_workers=size,
            thread_name_prefix=f"edgelite-{name}",
        )
        _pools[name] = pool
        logger.info("[pools] 线程池已创建: %s (workers=%d)", name, size)
        return pool


async def run_in_pool(name: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """在指定子系统线程池中执行同步函数（``asyncio.to_thread`` 的隔离替代）。

    Args:
        name: 子系统池名称（见 _POOL_SIZES）。
        fn: 同步可调用对象。
        *args/**kwargs: 传给 fn 的参数。
    """
    loop = asyncio.get_running_loop()
    if kwargs:
        return await loop.run_in_executor(get_pool(name), functools.partial(fn, *args, **kwargs))
    return await loop.run_in_executor(get_pool(name), fn, *args)


def shutdown_all(wait: bool = False) -> None:
    """关闭全部线程池（应用优雅停机时调用）。"""
    with _pools_lock:
        pools = list(_pools.values())
        _pools.clear()
    for pool in pools:
        try:
            pool.shutdown(wait=wait, cancel_futures=not wait)
        except Exception as e:  # noqa: BLE001
            logger.debug("[pools] 线程池关闭异常: %s", e)


def pool_stats() -> dict[str, int]:
    """返回已创建池的名称与大小（诊断用）。"""
    with _pools_lock:
        return {name: p._max_workers for name, p in _pools.items()}  # noqa: SLF001 - 诊断用途


# 进程级环境信息（便于日志判断线程数是否合理）
_CPU_COUNT = os.cpu_count() or 1
