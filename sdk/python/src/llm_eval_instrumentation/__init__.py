"""Public API for privacy-preserving LLM application instrumentation."""

from __future__ import annotations

from typing import Any

from .exporter import ExporterStats, MAX_BATCH_SPANS, TraceExporter
from .instrumentation import (
    Instrumentation,
    model_span,
    request_span,
    retrieval_span,
    tool_span,
)
from .privacy import ALLOWED_ATTRIBUTES, strip_private_attributes
from .spans import Span, SpanHandle

__version__ = "0.1.0"


def instrument_fastapi(app: Any, instrumentation: Instrumentation) -> Instrumentation:
    """Lazily enable the optional FastAPI integration."""

    from .fastapi import instrument_fastapi as integrate

    return integrate(app, instrumentation)


__all__ = [
    "ALLOWED_ATTRIBUTES",
    "ExporterStats",
    "Instrumentation",
    "MAX_BATCH_SPANS",
    "Span",
    "SpanHandle",
    "TraceExporter",
    "instrument_fastapi",
    "model_span",
    "request_span",
    "strip_private_attributes",
    "retrieval_span",
    "tool_span",
]
