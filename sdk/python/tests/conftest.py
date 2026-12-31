from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from llm_eval_instrumentation import Span


def make_span(span_id: str = "span", **overrides: Any) -> Span:
    values: dict[str, Any] = {
        "trace_id": "trace",
        "span_id": span_id,
        "parent_id": None,
        "kind": "tool",
        "name": "tool",
        "started_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "elapsed_ms": 1.25,
        "status": "ok",
        "attributes": {"step": "example"},
    }
    values.update(overrides)
    return Span(**values)


def accepted(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        202,
        json={
            "accepted": 1,
            "duplicates": 0,
            "dropped_attributes": 0,
            "discarded_payloads": 0,
            "trace_ids": ["trace"],
        },
        request=request,
    )
