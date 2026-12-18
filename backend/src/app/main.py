from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.core.config import get_settings
from app.core.exception_handlers import register_exception_handlers
from app.core.logging import configure_logging
from app.health.router import router as health_router
from app.portal_embed.app import create_portal_app


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Application lifecycle hook reserved for shared resources."""
    yield


def create_app() -> FastAPI:
    """Application factory used by Uvicorn and tests."""
    settings = get_settings()
    configure_logging(settings.debug, settings.db_echo)

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Resource Studio 规划版本、资源分配与部门提交流程 API",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )

    # Workspace history and static bundles are large; negotiate compression without
    # caching permission-scoped responses. Also covers the mounted Portal app.
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    if settings.app_env == "test":
        from app.controllers.test_controller import router as test_router

        app.include_router(test_router, prefix=f"{settings.api_v1_prefix}/test", tags=["Test"])
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    portal_app = create_portal_app(settings)
    app.state.portal_embed = portal_app
    app.mount("/portal-embed", portal_app, name="portal-embed")
    if settings.serve_frontend:
        frontend = Path(settings.frontend_dist_path)
        if (frontend / "index.html").is_file():
            # API routes are registered first; the workbench uses state navigation.
            app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return app


app = create_app()

