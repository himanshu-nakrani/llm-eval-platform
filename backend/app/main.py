from __future__ import annotations

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.errors import install_correlation_id_middleware, install_error_handlers


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    app = FastAPI(
        title=resolved_settings.app_name,
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = resolved_settings
    if settings is not None:
        app.dependency_overrides[get_settings] = lambda: settings

    install_error_handlers(app)
    install_correlation_id_middleware(app)

    @app.get("/health", tags=["system"])
    @app.get("/v1/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
