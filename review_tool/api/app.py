"""FastAPI 应用工厂：Host/Origin 守卫、统一错误体、health、dist 托管（SPA fallback）。"""
from __future__ import annotations

import os
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import BASE_DIR
from ..logging_cfg import set_request_id
from .auth import PING_PATH, extract_key, key_matches, requires_key
from .health import build_health
from .queries import QueryError

DEFAULT_DIST_DIR = os.path.join(BASE_DIR, "web", "dist")
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_NO_DIST_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>DailyLumen</title></head>
<body style="font-family:system-ui;padding:2rem;max-width:40rem">
<h1>前端尚未构建</h1>
<p>未找到 <code>web/dist/index.html</code>。请先在 <code>web/</code> 下执行
<code>npm ci &amp;&amp; npm run build</code>，或使用仓库入库的 <code>web/dist</code>。</p>
<p>API 仍可用：<a href="/api/health">/api/health</a></p>
</body></html>"""


class IntegrationsOut(BaseModel):
    clickup: bool
    keepstrong: bool
    deepseek: bool


class HealthOut(BaseModel):
    """health 响应模型（字段白名单；新增字段必须显式声明，杜绝整对象直出）。"""

    status: str
    version: str
    llm_mode: str
    integrations: IntegrationsOut
    ai_enabled: bool
    db_present: bool
    readonly: bool


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _host_of(value: str) -> str:
    """从 Host 头（host[:port] / [::1]:port）取主机名，小写。"""
    v = value.strip().lower()
    if v.startswith("["):
        return v[1 : v.find("]")] if "]" in v else v
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def create_app(
    *,
    dist_dir: str | None = None,
    write_enabled: bool = False,
    allowed_hosts: frozenset[str] | None = None,
    extra_routers: list[Any] | None = None,
    web_key: str | None = None,
) -> FastAPI:
    """构造应用。

    :param dist_dir: 前端构建目录；默认 ``web/dist``。
    :param write_enabled: 是否允许写接口（``serve --enable-write``）；默认只读。
    :param allowed_hosts: 允许的 Host 主机名集合；默认仅回环（防 DNS rebinding）。
    :param extra_routers: 业务路由（``APIRouter`` 列表），W3 起各里程碑的 ``/api/*``
        接口**必须**经此参数接入，而不是在 ``create_app`` 返回后 ``app.add_api_route``——
        后者会排在 SPA 通配路由之后，被 ``spa()`` 先截获（Starlette 按注册顺序匹配）。
    :param web_key: W14 访问密钥；非 ``None`` 时 ``/api/*``（``/api/ping`` 除外）必须在请求头
        带同值 key，空串等同「全部拒绝」。``None`` 仅供单元测试构造无鉴权实例——
        ``serve`` 未配置 key 时拒绝启动，生产路径永远传非空值。
    """
    dist = os.path.realpath(dist_dir or DEFAULT_DIST_DIR)
    hosts = frozenset(h.lower() for h in (allowed_hosts or LOOPBACK_HOSTS))

    # 轻量按 IP 统计 401 失败次数（60 秒窗口最多 20 次，防暴力猜测 key）
    auth_fail_lock = threading.Lock()
    auth_fails: dict[str, list[float]] = {}

    app = FastAPI(title="DailyLumen 看板 API", docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
    app.state.write_enabled = write_enabled
    app.state.dist_dir = dist

    @app.middleware("http")
    async def host_origin_guard(request: Request, call_next) -> Response:
        req_id = set_request_id(request.headers.get("x-request-id"))
        host = _host_of(request.headers.get("host", ""))
        if host not in hosts:
            return _error(403, "bad_host", "不允许的 Host（仅限本机访问）")
        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            if origin is not None and _host_of(urlsplit(origin).netloc) not in hosts:
                return _error(403, "bad_origin", "不允许的跨站来源")
        if web_key is not None and requires_key(request.url.path):
            ip = (request.client.host if request.client else "") or "local"
            now = time.monotonic()
            with auth_fail_lock:
                recent = [t for t in auth_fails.get(ip, []) if now - t < 60.0]
                if len(recent) >= 20:
                    auth_fails[ip] = recent
                    return _error(429, "auth_rate_limited", "鉴权失败次数过多，请 1 分钟后再试")
                auth_fails[ip] = recent
            if not key_matches(extract_key(request.headers), web_key):
                with auth_fail_lock:
                    auth_fails.setdefault(ip, []).append(now)
                resp = _error(401, "unauthorized", "需要访问密钥：请在登录页输入 DAILYLUMEN_WEB_KEY")
                resp.headers["WWW-Authenticate"] = "Bearer"
                return resp
        resp = await call_next(request)
        resp.headers.setdefault("X-Request-Id", req_id)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.url.path.startswith("/assets/"):
            resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        return resp

    @app.exception_handler(StarletteHTTPException)
    async def _http_exc(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _error(exc.status_code, f"http_{exc.status_code}", str(exc.detail))

    @app.exception_handler(QueryError)
    async def _query_exc(_req: Request, exc: QueryError) -> JSONResponse:
        # 文案来自下层既有中文提示，已确认不含密钥
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_exc(_req: Request, _exc: RequestValidationError) -> JSONResponse:
        # 不回显输入值，避免把任何敏感参数反射回响应
        return _error(422, "invalid_request", "请求参数不合法")

    @app.exception_handler(Exception)
    async def _unhandled(_req: Request, _exc: Exception) -> JSONResponse:
        return _error(500, "internal_error", "服务内部错误")

    @app.get(PING_PATH)
    def ping() -> dict[str, bool]:
        # 免 key 的存活探针：刻意不含版本 / mode / 开关等任何信息
        return {"ok": True}

    @app.get("/api/health", response_model=HealthOut)
    def health() -> dict[str, Any]:
        return build_health(write_enabled=app.state.write_enabled)

    # 业务路由必须在 SPA 通配之前注册
    for router in extra_routers or []:
        app.include_router(router)

    assets = os.path.join(dist, "assets")
    if os.path.isdir(assets):
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    # SPA fallback 用 api_route 接住全部方法：未注册的 /api/* 一律统一 404 错误体，
    # 不落到 index.html。⚠️ 不用「/api/{rest:path}」兜底路由——它会挡住之后
    # include_router / add_api_route 追加的接口（Starlette 按注册顺序匹配）。
    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
                   include_in_schema=False)
    def spa(request: Request, path: str) -> Response:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404, detail="接口不存在")
        if request.method != "GET":
            raise HTTPException(status_code=405, detail="方法不允许")
        index = os.path.join(dist, "index.html")
        if not os.path.isfile(index):
            return HTMLResponse(_NO_DIST_HTML, status_code=503)
        if path:
            candidate = os.path.realpath(os.path.join(dist, path))
            # 防路径穿越与符号链接逃逸：必须仍在 dist 内
            try:
                inside = os.path.commonpath([dist, candidate]) == dist
            except ValueError:
                inside = False
            if inside and os.path.isfile(candidate):
                return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
