from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib import error

if __package__:
    from . import demo
else:
    import demo


class FakeResponse:
    def __init__(self, payload=None, *, status=200, raw=None):
        self.status = status
        self.raw = raw if raw is not None else json.dumps(payload).encode("utf-8")
        self.closed = False

    def read(self):
        return self.raw

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class DemoHttpTests(unittest.TestCase):
    def test_post_uses_canonical_body_headers_and_idempotency_key(self):
        captured = []

        def fake_urlopen(http_request, timeout):
            captured.append((http_request, timeout))
            return FakeResponse({"ok": True}, status=201)

        client = demo.ApiClient("http://collector.test/", "secret-key", 4.0)
        body = {"b": 2, "a": 1}
        with patch.object(demo.request, "urlopen", fake_urlopen):
            result = client.post(
                "/v1/fixtures", body, expected_statuses=(201,)
            )

        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(captured), 1)
        http_request, timeout = captured[0]
        headers = {
            key.lower(): value for key, value in http_request.header_items()
        }
        self.assertEqual(http_request.full_url, "http://collector.test/v1/fixtures")
        self.assertEqual(http_request.get_method(), "POST")
        self.assertEqual(http_request.data, b'{"a":1,"b":2}')
        self.assertEqual(timeout, 4.0)
        self.assertEqual(headers["x-api-key"], "secret-key")
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(
            headers["idempotency-key"], demo.idempotency_key(body)
        )

    def test_http_error_is_sanitized_and_keeps_correlation_id(self):
        def fake_urlopen(http_request, timeout):
            raise error.HTTPError(
                http_request.full_url,
                409,
                "conflict",
                {"X-Correlation-ID": "corr-123"},
                io.BytesIO(b"raw-response-body"),
            )

        client = demo.ApiClient("http://collector.test", "secret-key", 1.0)
        with patch.object(demo.request, "urlopen", fake_urlopen):
            with self.assertRaises(demo.DemoError) as caught:
                client.post("/v1/fixtures", {"a": 1})

        message = str(caught.exception)
        self.assertEqual(
            message,
            "POST /v1/fixtures returned HTTP 409, correlation_id=corr-123",
        )
        self.assertNotIn("raw-response-body", message)
        self.assertNotIn("secret-key", message)

    def test_invalid_and_non_object_json_errors_do_not_echo_response_body(self):
        for raw in (b"raw-invalid-json", b'["raw-non-object"]'):
            with self.subTest(raw=raw):
                client = demo.ApiClient("http://collector.test", "secret-key", 1.0)
                with patch.object(
                    demo.request,
                    "urlopen",
                    lambda *_args, **_kwargs: FakeResponse(raw=raw),
                ):
                    with self.assertRaises(demo.DemoError) as caught:
                        client.get("/v1/decision")

                self.assertNotIn("raw-", str(caught.exception))
                self.assertNotIn("secret-key", str(caught.exception))

    def test_polling_uses_bounded_backoff_and_fake_clock(self):
        now = [0.0]
        sleeps = []
        calls = []

        def monotonic():
            return now[0]

        def sleep(delay):
            sleeps.append(delay)
            now[0] += delay

        client = Mock()
        responses = iter([
            {"decision": "pending"},
            {"decision": "pending"},
            {"decision": "blocked", "run_id": "run-1"},
        ])

        def get(path, timeout):
            calls.append((path, timeout))
            return next(responses)

        client.get.side_effect = get
        with (
            patch.object(demo.time, "monotonic", monotonic),
            patch.object(demo.time, "sleep", sleep),
        ):
            result = demo.poll_decision(client, "run/1", 10.0)

        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(sleeps, [0.25, 0.5])
        self.assertEqual(
            calls,
            [
                ("/v1/evaluations/run%2F1/decision", 10.0),
                ("/v1/evaluations/run%2F1/decision", 9.75),
                ("/v1/evaluations/run%2F1/decision", 9.25),
            ],
        )

    def test_polling_deadline_raises_without_real_sleep(self):
        now = [0.0]
        sleeps = []
        client = Mock()
        client.get.return_value = {"decision": "pending"}

        def monotonic():
            return now[0]

        def sleep(delay):
            sleeps.append(delay)
            now[0] += delay

        with (
            patch.object(demo.time, "monotonic", monotonic),
            patch.object(demo.time, "sleep", sleep),
        ):
            with self.assertRaisesRegex(demo.DemoError, "timed out.*run-1"):
                demo.poll_decision(client, "run-1", 0.5)

        self.assertEqual(sleeps, [0.25, 0.25])
        self.assertEqual(client.get.call_count, 2)

    def test_print_request_stops_before_evaluation_submission(self):
        paths = []

        def post(path, body, expected_statuses=(200, 201)):
            paths.append(path)
            if path == "/v1/fixtures":
                return {"ref": f"sha256:{'a' * 64}"}
            if path == "/v1/datasets/sourceful-rag/revisions":
                return {"revision": 7}
            if path == "/v1/datasets":
                return {"id": "sourceful-rag"}
            raise AssertionError(f"unexpected POST {path}")

        client = Mock()
        client.post.side_effect = post
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            args = argparse.Namespace(
                api_key="secret-key",
                api_url="http://collector.test",
                request_timeout=1.0,
                print_request=path,
            )
            with patch.object(demo, "ApiClient", return_value=client):
                result = demo.run(args)
            serialized = path.read_text(encoding="utf-8")

        self.assertEqual(result, 0)
        self.assertEqual(
            paths,
            [
                "/v1/fixtures",
                "/v1/fixtures",
                "/v1/datasets",
                "/v1/datasets/sourceful-rag/revisions",
            ],
        )
        self.assertNotIn("/v1/evaluations", paths)
        self.assertEqual(json.loads(serialized)["dataset"]["revision"], 7)
        self.assertNotIn("Synthetic access answer", serialized)
        self.assertNotIn("secret-key", serialized)

    def test_decision_summary_is_allowlisted_and_assertions_are_specific(self):
        decision = {
            "run_id": "run/1",
            "decision": "blocked",
            "completed": 200,
            "expected": 200,
            "pass_rate": {"baseline": 0.87, "candidate": 0.90},
            "delta_interval_95": [0.005, 0.06],
            "failed_rules": [
                {
                    "rule": "forbidden_citation",
                    "observed": 1,
                    "denominator": 200,
                    "threshold": 0,
                    "slice": "access",
                    "example_case_ids": ["case_042"],
                    "evidence": {"output": "raw-rule-output"},
                }
            ],
            "example_case_ids": ["case_042"],
            "input": "raw-input",
            "output": "raw-output",
        }

        summary = demo.decision_summary(
            decision, "run/1", "http://reports.test/evaluations"
        )
        serialized = json.dumps(summary)

        self.assertNotIn("raw-", serialized)
        self.assertEqual(
            summary["report_url"],
            "http://reports.test/evaluations/run%2F1",
        )
        self.assertEqual(demo.decision_assertion_errors(summary), [])

        summary["pass_rate"]["candidate"] = 0.91
        errors = demo.decision_assertion_errors(summary)
        self.assertTrue(any("0.91" in message for message in errors))

    def test_main_maps_success_assertion_and_operational_exits(self):
        for return_value, expected in ((0, 0), (1, 1)):
            with self.subTest(return_value=return_value):
                with patch.object(demo, "run", return_value=return_value):
                    self.assertEqual(demo.main(["--api-key", "secret-key"]), expected)

        stderr = io.StringIO()
        stdout = io.StringIO()
        with (
            patch.object(demo, "run", side_effect=demo.DemoError("safe failure")),
            redirect_stderr(stderr),
            redirect_stdout(stdout),
        ):
            result = demo.main(["--api-key", "secret-key"])

        self.assertEqual(result, 2)
        self.assertIn("safe failure", stderr.getvalue())
        self.assertNotIn("secret-key", stderr.getvalue() + stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
