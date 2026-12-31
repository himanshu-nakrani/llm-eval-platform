"""Measure paired instrumentation overhead and real HTTP exporter statistics."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from llm_eval_instrumentation import Instrumentation  # noqa: E402


def paired_p95(values: list[float]) -> float:
    """Nearest-rank p95: the ceil(0.95 * n)th ordered observation."""

    if not values:
        raise ValueError("At least one observation is required")
    ordered = sorted(values)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def measure(call: Callable[[], None]) -> float:
    started = time.perf_counter()
    call()
    return time.perf_counter() - started


def run(request_count: int, rps: int) -> dict[str, object]:
    collector_lock = threading.Lock()
    collector = {"batches": 0, "spans": 0}

    class CollectorHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib handler API
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            parsed = json.loads(body)
            span_count = len(parsed["spans"])
            with collector_lock:
                collector["batches"] += 1
                collector["spans"] += span_count
            response = json.dumps(
                {
                    "accepted": span_count,
                    "duplicates": 0,
                    "dropped_attributes": 0,
                    "discarded_payloads": 0,
                    "trace_ids": [],
                }
            ).encode("utf-8")
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, format: str, *args: object) -> None:
            # Do not emit request lines, headers, keys, or payloads.
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), CollectorHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    instrumentation = Instrumentation(
        api_key="fictitious-benchmark-key",
        base_url=f"http://127.0.0.1:{server.server_address[1]}",
        queue_size=1_024,
        batch_size=20,
        timeout=1,
    )

    def workload() -> None:
        hashlib.sha256(b"fictitious-benchmark-input").digest()

    def uninstrumented() -> None:
        workload()

    def instrumented() -> None:
        with instrumentation.request_span(
            "benchmark.request",
            attributes={
                "route": "/benchmark",
                "model": "benchmark-model",
                "tokens_in": 1,
            },
            parent_id=None,
        ):
            workload()

    uninstrumented_latencies: list[float] = []
    instrumented_latencies: list[float] = []
    paired_deltas: list[float] = []
    flush_completed = False
    try:
        started = time.perf_counter()
        for index in range(request_count):
            if index % 2:
                instrumented_elapsed = measure(instrumented)
                uninstrumented_elapsed = measure(uninstrumented)
            else:
                uninstrumented_elapsed = measure(uninstrumented)
                instrumented_elapsed = measure(instrumented)
            uninstrumented_latencies.append(uninstrumented_elapsed)
            instrumented_latencies.append(instrumented_elapsed)
            paired_deltas.append(instrumented_elapsed - uninstrumented_elapsed)

            next_tick = started + (index + 1) / rps
            remaining = next_tick - time.perf_counter()
            if remaining > 0:
                time.sleep(remaining)
        flush_completed = instrumentation.flush(5)
    finally:
        instrumentation.close(5)
        server.shutdown()
        server.server_close()
        server_thread.join(2)

    return {
        "requests_per_arm": request_count,
        "target_rps_per_arm": rps,
        "p95": {
            "uninstrumented_ms": paired_p95(uninstrumented_latencies) * 1_000,
            "instrumented_ms": paired_p95(instrumented_latencies) * 1_000,
            "paired_instrumented_minus_uninstrumented_ms": paired_p95(paired_deltas)
            * 1_000,
            "rank": math.ceil(0.95 * request_count),
        },
        "flush_completed": flush_completed,
        "exporter": asdict(instrumentation.stats),
        "collector": collector,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--rps", type=int, default=20)
    args = parser.parse_args()
    if args.requests <= 0 or args.rps <= 0:
        parser.error("--requests and --rps must be positive")
    print(json.dumps(run(args.requests, args.rps), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
