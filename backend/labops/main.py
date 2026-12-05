from __future__ import annotations

import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from .api.routes import router as api_router
from .config import LabOpsSettings
from .db.connection import Database
from .domain.auto_mode import AutoModeManager
from .domain.catalog_manager import CatalogManager
from .domain.reconciler import WorkspaceManager
from .domain.scheduler import RunScheduler
from .domain.server_manager import ServerManager
from .domain.ssh_transport import SSHTransport
from .errors import LabOpsError
from .events import EventBus

ALLOWED_HOST_RE = re.compile(r"^(?:127\.0\.0\.1|localhost|testserver)(?::\d+)?$", re.IGNORECASE)


@dataclass
class ServiceContainer:
    settings: LabOpsSettings
    db: Database
    events: EventBus
    ssh: SSHTransport
    workspace: WorkspaceManager
    servers: ServerManager
    catalog: CatalogManager
    scheduler: RunScheduler
    auto_mode: AutoModeManager


def create_app(settings: LabOpsSettings | None = None, *, start_workers: bool = True) -> FastAPI:
    cfg = settings or LabOpsSettings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.db_path)
        await db.connect()
        events = EventBus()
        ssh = SSHTransport()
        workspace = WorkspaceManager(cfg, db, events)
        await workspace.initialize()
        servers = ServerManager(cfg, db, ssh, events)
        catalog = CatalogManager(db, workspace, events)
        scheduler = RunScheduler(cfg, db, ssh, workspace, servers, events)
        auto_mode = AutoModeManager(cfg, db, workspace, scheduler, events)

        app.state.container = ServiceContainer(
            settings=cfg,
            db=db,
            events=events,
            ssh=ssh,
            workspace=workspace,
            servers=servers,
            catalog=catalog,
            scheduler=scheduler,
            auto_mode=auto_mode,
        )

        if start_workers:
            await workspace.start_background_watchers()
            await servers.start_background_prober()
            await scheduler.start_background_workers()
            await auto_mode.start_background_consumer()

        try:
            yield
        finally:
            if start_workers:
                await auto_mode.stop_background_consumer()
                await scheduler.stop_background_workers()
                await servers.stop_background_prober()
                await workspace.stop_background_watchers()
            await db.close()

    app = FastAPI(
        title="LabOps",
        version="0.1.0",
        description="本地云端科研实验管理平台",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def same_origin_security_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if not host or not ALLOWED_HOST_RE.match(host):
            return JSONResponse(status_code=403, content={"error": "本地工作区只接受本机同源请求。"})
        if origin and origin not in (f"http://{host}", f"https://{host}"):
            # 允许 Vite 本地开发端口转发时的同机 localhost origin
            if not re.match(r"^http://(?:127\.0\.0\.1|localhost)(?::\d+)?$", origin):
                return JSONResponse(status_code=403, content={"error": "拒绝跨源请求访问本地工作区服务。"})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/") and request.url.path != "/api/events":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(LabOpsError)
    async def handle_labops_error(_request: Request, exc: LabOpsError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": exc.message})

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(x) for x in first.get("loc", []) if x != "body")
        msg = first.get("msg", "请求参数格式无效。")
        return JSONResponse(status_code=400, content={"error": f"参数错误 ({loc})：{msg}" if loc else f"请求格式无效：{msg}"})

    app.include_router(api_router)

    @app.get("/AGENT_PROTOCOL.md", response_class=PlainTextResponse)
    async def serve_root_protocol(request: Request) -> str:
        c: ServiceContainer = request.app.state.container
        proto = c.workspace.root / "AGENT_PROTOCOL.md"
        if not proto.is_file():
            raise LabOpsError(404, "找不到 AGENT_PROTOCOL.md。")
        return proto.read_text(encoding="utf-8")

    # 托管前端构建静态资源（若 frontend 已构建则优先使用，否则回退 prototype/ 以便开发期随时可打开）
    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str) -> FileResponse:
        static_root = cfg.static_dir
        fallback_proto = Path(__file__).resolve().parents[2] / "prototype"
        active_root = static_root if (static_root and (static_root / "index.html").is_file()) else fallback_proto
        if not active_root.is_dir():
            raise LabOpsError(404, "前端静态资源尚未构建。")
        root_resolved = active_root.resolve()
        rel = full_path.strip("/") or "index.html"
        candidate = (root_resolved / rel).resolve()
        if not candidate.is_relative_to(root_resolved):
            raise LabOpsError(403, "非法静态文件路径。")
        if candidate.is_file():
            return FileResponse(candidate)
        index_file = root_resolved / "index.html"
        if index_file.is_file() and "." not in Path(rel).name:
            return FileResponse(index_file)
        raise LabOpsError(404, "找不到页面资源。")

    return app


app = create_app()
