"""Attach DataGram to the existing FastAPI application.

Off by default: the public synthetic tax demonstrator (``DATAGRAM_ENABLED`` unset) serves
exactly the routes it served before. A DataGram deployment sets ``DATAGRAM_ENABLED=true``
plus a database, object storage and a bootstrap administrator.
"""
from __future__ import annotations

import contextlib
import logging
import urllib.parse
from pathlib import Path

import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from . import db as T
from .actions_api import build_actions_router
from .agent_access import build_agent_router
from .api import build_router
from .cashflow_api import build_cashflow_router
from .auth import hash_password
from .config import Settings, load_settings
from .oauth import build_oauth_router
from .runtime import Runtime, build_runtime
from .tds_api import build_tds_router

log = logging.getLogger("datagram")
APP_DIR = Path(__file__).resolve().parent.parent / "static" / "app"


def spa_csp(settings: Settings) -> str:
    connect = ["'self'"]
    if settings.storage_backend == "s3" and settings.s3_endpoint:
        u = urllib.parse.urlparse(settings.s3_endpoint)
        connect.append(f"{u.scheme}://{u.netloc}")
    return "; ".join([
        "default-src 'none'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
        "font-src 'self' data:", "connect-src " + " ".join(connect), "base-uri 'none'", "form-action 'self'",
        "frame-ancestors 'none'", "object-src 'none'", "worker-src 'self' blob:"])


def bootstrap_admin(rt: Runtime) -> None:
    s = rt.settings
    if not (s.bootstrap_email and s.bootstrap_password):
        return
    with rt.engine.begin() as conn:
        row = conn.execute(sa.select(T.users.c.id).where(T.users.c.email == s.bootstrap_email)).first()
        if row is None:
            conn.execute(T.users.insert().values(id=T.new_id("usr"), email=s.bootstrap_email, name=s.bootstrap_name,
                                                 password_hash=hash_password(s.bootstrap_password), is_admin=True,
                                                 is_active=True, created_at=T.now()))
            log.info("bootstrap administrator created")


def install_datagram(app: FastAPI, settings: Settings | None = None, start_worker: bool = True) -> Runtime | None:
    settings = settings or load_settings()
    if not settings.enabled:
        return None
    rt = build_runtime(settings, start_worker=start_worker)
    bootstrap_admin(rt)
    app.include_router(build_router(rt))
    app.include_router(build_cashflow_router(rt))
    app.include_router(build_tds_router(rt))
    app.include_router(build_actions_router(rt))
    app.include_router(build_agent_router(rt))
    app.include_router(build_oauth_router(rt))
    app.state.datagram = rt
    csp = spa_csp(settings)

    def index() -> FileResponse:
        path = APP_DIR / "index.html"
        if not path.exists():
            raise HTTPException(503, "The DataGram web app has not been built (npm run build in frontend/)")
        return FileResponse(path, headers={"content-security-policy": csp, "cache-control": "no-store"})

    @app.get("/app", include_in_schema=False)
    def app_root() -> RedirectResponse:
        return RedirectResponse("/app/")

    @app.get("/app/{path:path}", include_in_schema=False)
    def app_files(path: str) -> FileResponse:
        if path.startswith("assets/"):
            target = (APP_DIR / path).resolve()
            if APP_DIR.resolve() in target.parents and target.is_file():
                return FileResponse(target, headers={"cache-control": "public, max-age=31536000, immutable",
                                                     "content-security-policy": csp})
            raise HTTPException(404, "Not found")
        static = (APP_DIR / path).resolve()
        if path and APP_DIR.resolve() in static.parents and static.is_file():
            return FileResponse(static, headers={"content-security-policy": csp})
        return index()

    if rt.worker:
        worker = rt.worker
        inner = app.router.lifespan_context

        @contextlib.asynccontextmanager
        async def lifespan(a):
            worker.start()
            try:
                async with inner(a) as state:
                    yield state
            finally:
                worker.stop()
        app.router.lifespan_context = lifespan
    return rt
