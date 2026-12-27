"""FastAPI application entrypoint and single-origin static SPA serving."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api.chat_routes import router as chat_router
from .api.demo_routes import router as demo_router
from .api.eval_routes import router as eval_router
from .api.health import router as health_router
from .api.maintenance_routes import router as maintenance_router
from .api.ops_routes import router as ops_router
from .api.webhooks import router as webhooks_router
from .config import get_settings, validate_runtime_settings
from .database import init_db, verify_production_schema_compatibility
from .services.scheduler import background_maintenance_loop

_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Validate runtime settings, verify/init DB schema, and optionally run single-worker loop."""
    settings = get_settings()
    validate_runtime_settings(settings)
    if settings.APP_ENV.strip().lower() == "production":
        verify_production_schema_compatibility()
    else:
        init_db()

    stop_event = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None
    if settings.BACKGROUND_WORKER_ENABLED:
        worker_task = asyncio.create_task(background_maintenance_loop(stop_event))
    recovery_task = None
    batch = os.getenv("SANDBOX_RECOVERY_BATCH", "").strip()
    if batch and settings.APP_ENV.strip().lower() == "production":
        from .services.confirmed_recovery import recover_selected
        recovery_task = asyncio.create_task(recover_selected(batch))
    try:
        yield
    finally:
        if recovery_task is not None:
            recovery_task.cancel()
            await asyncio.gather(recovery_task, return_exceptions=True)
        if worker_task is not None:
            stop_event.set()
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="ResQFlow AI",
        description="Failed-delivery COD recovery platform.",
        version="0.4.0",
        lifespan=lifespan,
    )

    origins = [
        origin.strip()
        for origin in settings.ALLOWED_ORIGINS.split(",")
        if origin.strip()
    ]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    app.include_router(health_router, prefix="/api")
    app.include_router(demo_router, prefix="/api")
    app.include_router(webhooks_router, prefix="/api")
    app.include_router(eval_router, prefix="/api")
    app.include_router(maintenance_router, prefix="/api")
    app.include_router(ops_router, prefix="/api")
    app.include_router(chat_router, prefix="/api")

    if (_FRONTEND_DIST / "index.html").is_file():
        assets_dir = _FRONTEND_DIST / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

        @app.get("/", include_in_schema=False)
        def serve_spa_root() -> FileResponse:
            return FileResponse(_FRONTEND_DIST / "index.html")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found.")
            candidate = (_FRONTEND_DIST / full_path).resolve()
            if (
                candidate.is_file()
                and _FRONTEND_DIST.resolve() in candidate.parents
            ):
                return FileResponse(candidate)
            return FileResponse(_FRONTEND_DIST / "index.html")

    return app


app = create_app()
