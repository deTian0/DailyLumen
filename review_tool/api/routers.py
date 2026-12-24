"""生产路由清单：``serve`` 用 ``default_routers()`` 交给 ``create_app(extra_routers=...)``。

新里程碑的路由在此追加（唯一接入点），测试可另行 ``build_router(...)`` 注入假依赖。
"""
from __future__ import annotations

from typing import Any


def default_routers(
    *,
    db_path: str | None = None,
    write_enabled: bool = False,
    paths_dir: str | None = None,
) -> list[Any]:
    from .routes_ai import build_router as ai_router
    from .routes_clickup import build_router as clickup_router
    from .routes_finance import build_router as finance_router
    from .routes_intake import build_router as intake_router
    from .routes_life import build_router as life_router
    from .routes_llm_payload import build_router as llm_payload_router
    from .routes_reports import build_router as reports_router

    routers = [
        clickup_router(db_path=db_path),
        reports_router(db_path=db_path),
        life_router(db_path=db_path, paths_dir=paths_dir),
        ai_router(db_path=db_path),
        llm_payload_router(),
        # preview 只读可在只读模式挂载；confirm 仅 write_enabled 时注册
        intake_router(db_path=db_path, write_enabled=write_enabled),
        finance_router(db_path=db_path, write_enabled=write_enabled),
    ]
    if write_enabled:
        # W9：写接口只在 serve --enable-write 时挂载；默认只读启动根本不存在这些路由
        from .routes_write import build_router as write_router

        routers.append(write_router(db_path=db_path, paths_dir=paths_dir))
    return routers
