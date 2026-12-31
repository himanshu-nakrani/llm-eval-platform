from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.calibration_routes import router as calibration_router
from app.config import Settings, get_settings
from app.database import create_db_engine, get_db
from app.dataset_routes import router as dataset_router
from app.errors import install_correlation_id_middleware, install_error_handlers
from app.evaluation_routes import router as evaluation_router
from app.evaluation_service import resume_incomplete_runs
from app.fixture_routes import router as fixture_router
from app.identity_routes import router as identity_router
from app.retention_routes import router as retention_router
from app.review_routes import router as review_router
from app.trace_routes import router as trace_router


def create_app(
    settings: Settings | None = None,
    *,
    recover_on_startup: bool | None = None,
) -> FastAPI:
    resolved_settings = settings or get_settings()
    should_recover = (
        settings is None if recover_on_startup is None else recover_on_startup
    )
    engine: Engine | None = None

    def get_or_create_engine() -> Engine:
        nonlocal engine
        if engine is None:
            engine = create_db_engine(resolved_settings)
            app.state.engine = engine
        return engine

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            if should_recover:
                resume_incomplete_runs(
                    engine=get_or_create_engine(),
                    payload_ttl_days=resolved_settings.payload_ttl_days,
                )
            yield
        finally:
            if engine is not None:
                engine.dispose()

    app = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.engine = None
    app.state.get_engine = get_or_create_engine
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings

    def app_db() -> Iterator[Session]:
        with Session(get_or_create_engine(), expire_on_commit=False) as session:
            yield session

    app.dependency_overrides[get_db] = app_db
    install_error_handlers(app)
    install_correlation_id_middleware(app)

    for router in (
        identity_router,
        trace_router,
        fixture_router,
        dataset_router,
        evaluation_router,
        retention_router,
        review_router,
        calibration_router,
    ):
        app.include_router(router)

    @app.get("/health", tags=["system"])
    @app.get("/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
