#!/usr/bin/env python3
"""SEC-02: API 路由权限静态审计门禁。

遍历 create_app() 注册的全部 HTTP 路由，校验每个端点的依赖树中存在认证依赖
（get_current_user / require_permission 生成的闭包），防止迭代中出现
"新增端点漏写 Depends()" 的越权暴露（历史事故: ota.py 曾漏写）。

公开端点白名单见 PUBLIC_PATHS；白名单外未受保护的路由 → 退出码 1（CI 失败）。

用法:
    python scripts/check_route_permissions.py
    python scripts/check_route_permissions.py --list   # 打印保护状态明细

加入 CI（.github/workflows/ci.yml lint/test job）随每次提交强制执行。
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)

os.environ.setdefault("DEV_MODE", "true")
os.environ.setdefault("EDGELITE_SECURITY__SECRET_KEY", "route-audit-secret-key-32+chars-long!")

from fastapi import FastAPI  # noqa: E402

from edgelite.api.deps import get_current_user  # noqa: E402
from edgelite.app import create_app  # noqa: E402

# 免认证公开端点（前缀精确匹配 path 或前缀 + "/"）。
# 每一条都有安全审计依据；新增公开端点必须在此登记理由并通过评审。
PUBLIC_PATHS: tuple[str, ...] = (
    "/health",
    "/live",  # K8s/Docker liveness 探针（仅返回 {"status":"ok"}）
    "/ready",  # K8s/Docker readiness 探针（仅返回 ready 状态）
    "/api/v1/system/health",
    "/api/v1/system/ready-status",  # API 版 readiness，仅返回 {ready, status} 最小信息
    "/api/v1/auth/login",
    "/api/v1/auth/refresh",
    "/api/v1/auth/forgot-password",  # 密码找回流程（凭重置 token 换新密码，重置 token 另行校验）
    "/api/v1/auth/reset-password",  # 同上
    "/api/v1/integration/health",  # 集成通道健康检查：无认证仅返回 status，认证后返回完整详情
    "/metrics",  # Prometheus 抓取入口：由网络层隔离保护（见部署文档），非匿名数据面
    "/{path:path}",  # SPA 静态资源 fallback（前端资产，无敏感数据）
)

# 带替代认证机制的端点（不走 get_current_user，由专属凭证/流程校验）。
# 键为路由 path，值为认证机制说明（写入报告便于审计复核）。
ALT_AUTH_PATHS: dict[str, str] = {
    "/api/v1/devices/{device_id}/push": (
        "设备数据推送: Bearer JWT(用户角色+共享级别校验) 或 server.webhook_api_key(HMAC+DEVICE_PUSH 权限)"
    ),
    "/api/v1/video/webhook": "视频回调: _verify_webhook_key 依赖校验 server.webhook_api_key",
    "/api/v1/mcp/sse": "SSE 流: 一次性短期 ticket(R11-API-05, 30s 有效) 或 Bearer JWT",
    "/api/v1/metrics": "MetricsAuth: JWT Bearer + SYSTEM_READ 权限",
    "/api/v1/metrics.json": "MetricsAuth: JWT Bearer + SYSTEM_READ 权限",
    "/ws/v1/realtime": "WebSocket: 建连后首帧消息携带 token, ws_manager.authenticate 校验",
    "/ws/v1/alarm": "WebSocket: 建连后首帧消息携带 token, ws_manager.authenticate 校验",
    "/ws/v1/device": "WebSocket: 建连后首帧消息携带 token, ws_manager.authenticate 校验",
    "/ws/v1/integration": "WebSocket: 建连后首帧消息携带 token, ws_manager.authenticate 校验",
    "/ws/v1/ai": "WebSocket: 建连后首帧消息携带 token, ws_manager.authenticate 校验",
}


def _is_public(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in PUBLIC_PATHS)


def _collect_api_routes(app: FastAPI) -> list[Any]:
    """收集全部 APIRoute（含 _IncludedRouter 解包，与 smoke_test_routes.py 同款）。"""
    routes: list[Any] = []

    def _walk(r: Any) -> None:
        inner = getattr(r, "original_router", None) or r
        if inner.__class__.__name__ == "APIRoute" or hasattr(inner, "dependant"):
            routes.append(inner)
        if hasattr(inner, "routes"):
            for sub in inner.routes:
                _walk(sub)

    for r in app.routes:
        _walk(r)
    return routes


def _is_protected(route: Any) -> bool:
    """检查路由依赖树（含子依赖）中是否存在认证依赖。"""
    stack = [route.dependant]
    while stack:
        d = stack.pop()
        call = getattr(d, "call", None)
        if call is get_current_user:
            return True
        if getattr(call, "__qualname__", "").startswith("require_permission"):
            return True
        stack.extend(getattr(d, "dependencies", []))
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="打印每条路由的保护状态")
    args = parser.parse_args()

    app = create_app()
    routes = _collect_api_routes(app)

    violations: list[str] = []
    alt_authed: list[str] = []
    for route in routes:
        path = route.path
        methods = ",".join(sorted(getattr(route, "methods", []) or []))
        protected = _is_protected(route)
        if path in ALT_AUTH_PATHS:
            alt_authed.append(path)
            if args.list:
                print(f"[   ALT-AUTH] {methods:<12} {path} — {ALT_AUTH_PATHS[path]}")
            continue
        if args.list:
            status = "PROTECTED" if protected else ("public " if _is_public(path) else "UNPROTECTED")
            print(f"[{status:>10}] {methods:<12} {path}")
        if not protected and not _is_public(path):
            violations.append(f"{methods} {path}")

    total = len(routes)
    public = sum(1 for r in routes if _is_public(r.path))
    print(
        f"\n审计完成: {total} 条路由, 公开白名单 {public} 条, "
        f"替代认证 {len(alt_authed)} 条, 未受保护违规 {len(violations)} 条"
    )
    if violations:
        print("\n违规路由（未绑定认证依赖且不在白名单）:")
        for v in violations:
            print(f"  - {v}")
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
