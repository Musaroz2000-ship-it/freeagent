"""FastAPI application: wiring, security headers, SPA hosting."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..cloud import CloudService
from .api_auth import router as auth_router
from .api_chat import router as chat_router
from .api_cloud import router as cloud_router
from .api_files import router as files_router
from .api_github import GitHubService, router as github_router
from .api_models import router as models_router
from .api_projects import plan_router, router as projects_router
from .api_runs import router as runs_router
from .api_settings import router as settings_router
from .api_terminal import router as terminal_router
from .config import ServerConfig
from .db import Database
from .deps import Services, ensure_admin
from ..isolation import IsolationBackend
from .jobs import RunManager
from .projects import ProjectManager
from .sandbox import PreviewManager, TerminalSandbox

VERSION = "1.0.0"

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def create_app(
    config: ServerConfig | None = None,
    *,
    client_factory: Callable[[str], Any] | None = None,
    start_runner: bool = True,
    cloud: CloudService | None = None,
    isolation: IsolationBackend | None = None,
) -> FastAPI:
    cfg = config or ServerConfig.from_env()
    cfg.ensure_dirs()

    db = Database(cfg.db_path)
    projects = ProjectManager(db, cfg)
    cloud_service = cloud if cloud is not None else CloudService(cfg.data_dir)
    terminal = TerminalSandbox(cfg, isolation=isolation)
    runs = RunManager(
        db,
        cfg,
        projects,
        client_factory=client_factory,
        cloud=cloud_service,
        isolation=terminal.isolation,
    )
    preview = PreviewManager(cfg, terminal)
    github = GitHubService(
        token=os.environ.get("GITHUB_TOKEN") or None,
        mode=db.get_setting("github_mode", cfg.github_mode),
    )
    services = Services(
        config=cfg,
        db=db,
        projects=projects,
        runs=runs,
        terminal=terminal,
        preview=preview,
        github=github,
        cloud=cloud_service,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_admin(cfg, db)
        try:
            yield
        finally:
            await asyncio.to_thread(runs.shutdown)
            for project_id in list(preview._servers):
                preview.stop(project_id)
            await asyncio.to_thread(cloud_service.shutdown)
            db.close()

    app = FastAPI(title="Free-Ares", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services

    for router in (
        auth_router,
        chat_router,
        projects_router,
        plan_router,
        files_router,
        runs_router,
        terminal_router,
        models_router,
        github_router,
        settings_router,
        cloud_router,
    ):
        app.include_router(router)

    @app.middleware("http")
    async def harden(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > cfg.max_upload_bytes + 1_000_000:
            return JSONResponse({"detail": "request body is too large"}, status_code=413)
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "product": "Free-Ares",
            "version": VERSION,
            "github_configured": bool(github.token),
            "frontend_built": (cfg.static_dir / "index.html").is_file(),
            "active_runs": len(runs._jobs),
            "cloud_configured": bool(getattr(cloud_service, "enabled", False)),
            "cloud_provider": getattr(cloud_service, "provider", None),
            "browser_available": bool(getattr(cloud_service, "enabled", False))
            and getattr(cloud_service, "provider", None) == "e2b",
            "daily_requests": runs.quota.summary(),
            "terminal": terminal.describe(),
        }

    if (cfg.static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=cfg.static_dir / "assets"), name="assets")

    @app.get("/{full_path:path}")
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="not found")
        if full_path:
            candidate = (cfg.static_dir / full_path).resolve()
            if cfg.static_dir.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
        index = cfg.static_dir / "index.html"
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            {"detail": "frontend is not built yet; run `npm install && npm run build` inside web/"},
            status_code=503,
        )

    return app
