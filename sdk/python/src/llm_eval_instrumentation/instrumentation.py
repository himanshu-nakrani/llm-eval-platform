"""Request, retrieval, tool, and model span helpers."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from .exporter import ExporterStats, TraceExporter
from .spans import Span, SpanHandle

_INHERIT = object()


class Instrumentation:
    """Create nested span helpers backed by a :class:`TraceExporter`."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "http://127.0.0.1:8000",
        *,
        exporter: TraceExporter | None = None,
        **exporter_options: Any,
    ) -> None:
        if exporter is None:
            if api_key is None:
                raise ValueError("api_key is required when exporter is not supplied")
            exporter = TraceExporter(
                api_key=api_key,
                base_url=base_url,
                **exporter_options,
            )
        elif api_key is not None or exporter_options:
            raise ValueError("Pass either exporter or exporter configuration, not both")
        self.exporter = exporter
        self._current: ContextVar[SpanHandle | None] = ContextVar(
            f"llm_eval_span_{id(self)}",
            default=None,
        )

    @property
    def stats(self) -> ExporterStats:
        return self.exporter.stats

    @property
    def drop_count(self) -> int:
        return self.exporter.drop_count

    def emit(self, span: Span | Mapping[str, Any]) -> bool:
        return self.exporter.emit(span)

    def flush(self, timeout: float | None = 5.0) -> bool:
        return self.exporter.flush(timeout)

    def close(self, timeout: float | None = 5.0) -> bool:
        return self.exporter.close(timeout)

    @contextmanager
    def span(
        self,
        kind: str,
        name: str | None = None,
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
        parent_id: str | None | object = _INHERIT,
        attributes: Mapping[str, Any] | None = None,
        payload: Any = None,
    ) -> Iterator[SpanHandle]:
        """Record one span while preserving application exceptions.

        Trace and parent context are inherited by default. Pass ``parent_id=None``
        explicitly to force a root span. ``payload`` is accepted for call-site
        compatibility but discarded at this app boundary.
        """

        del payload
        parent = self._current.get()
        resolved_trace_id = trace_id or (parent.trace_id if parent else uuid4().hex)
        if parent_id is _INHERIT:
            resolved_parent_id = parent.span_id if parent else None
        else:
            resolved_parent_id = parent_id
        handle = SpanHandle(
            trace_id=resolved_trace_id,
            span_id=span_id or uuid4().hex,
            parent_id=resolved_parent_id,  # type: ignore[arg-type]
            kind=kind,
            name=name or kind,
            started_at=datetime.now(timezone.utc),
            attributes=dict(attributes or {}),
        )
        token = self._current.set(handle)
        started = time.perf_counter()
        try:
            yield handle
        except BaseException:
            handle.status = "error"
            raise
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1_000
            self._current.reset(token)
            try:
                self.exporter.emit(handle.to_span(elapsed_ms))
            except Exception:
                # Instrumentation must never replace an application outcome.
                pass

    def request_span(self, name: str = "request", **kwargs: Any):
        return self.span("request", name, **kwargs)

    def retrieval_span(self, name: str = "retrieval", **kwargs: Any):
        return self.span("retrieval", name, **kwargs)

    def tool_span(self, name: str = "tool", **kwargs: Any):
        return self.span("tool", name, **kwargs)

    def model_span(self, name: str = "model", **kwargs: Any):
        return self.span("model", name, **kwargs)


def request_span(instrumentation: Instrumentation, name: str = "request", **kwargs: Any):
    return instrumentation.request_span(name, **kwargs)


def retrieval_span(instrumentation: Instrumentation, name: str = "retrieval", **kwargs: Any):
    return instrumentation.retrieval_span(name, **kwargs)


def tool_span(instrumentation: Instrumentation, name: str = "tool", **kwargs: Any):
    return instrumentation.tool_span(name, **kwargs)


def model_span(instrumentation: Instrumentation, name: str = "model", **kwargs: Any):
    return instrumentation.model_span(name, **kwargs)


__all__ = [
    "Instrumentation",
    "model_span",
    "request_span",
    "retrieval_span",
    "tool_span",
]
