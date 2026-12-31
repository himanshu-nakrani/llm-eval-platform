"""Optional FastAPI request instrumentation."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from .instrumentation import Instrumentation


def instrument_fastapi(app: Any, instrumentation: Instrumentation) -> Instrumentation:
    """Trace requests using route templates, never raw paths or headers.

    FastAPI is imported by the application, not by this module's core package.
    The shutdown hook closes the exporter; request calls only enqueue spans.
    """

    @app.middleware("http")
    async def trace_requests(request: Any, call_next: Any) -> Any:
        with instrumentation.request_span(
            "http.request",
            attributes={"route": "/unmatched", "step": request.method},
            parent_id=None,
        ) as span:
            response = await call_next(request)
            route = request.scope.get("route")
            route_path = getattr(route, "path", "/unmatched")
            if not isinstance(route_path, str) or not route_path.startswith("/"):
                route_path = "/unmatched"
            span.set_attribute("route", route_path)
            if response.status_code >= 500:
                span.set_status("error")
            return response

    original_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(lifespan_app: Any):
        async with original_lifespan(lifespan_app) as state:
            try:
                yield state
            finally:
                instrumentation.close()

    app.router.lifespan_context = lifespan
    app.state.llm_eval_instrumentation = instrumentation
    return instrumentation


__all__ = ["instrument_fastapi"]
