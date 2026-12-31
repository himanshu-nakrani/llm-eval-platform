from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import pytest

CLI_SRC = Path(__file__).parents[1] / "src"
API_KEY = "fictitious-eval-key"
RUN_ID = "run-process-1"

Responder = Callable[
    [dict[str, Any]],
    tuple[int, Any] | tuple[int, Any, dict[str, str]],
]


class _ScriptedHandler(BaseHTTPRequestHandler):
    def _handle(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        request = {
            "method": self.command,
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": body,
        }
        self.server.requests.append(request)  # type: ignore[attr-defined]
        try:
            status, payload, *extra = self.server.responder(request)  # type: ignore[attr-defined]
            headers = extra[0] if extra else {}
        except Exception as error:  # Surface scripted-fixture failures in the test process.
            self.server.errors.append(error)  # type: ignore[attr-defined]
            status, payload, headers = 400, {"error": {"code": "script_error"}}, {}

        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Connection", "close")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(encoded)
        self.close_connection = True

    do_GET = _handle
    do_POST = _handle

    def log_message(self, *_: Any) -> None:
        pass


class _ScriptedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, responder: Responder) -> None:
        super().__init__(("127.0.0.1", 0), _ScriptedHandler)
        self.responder = responder
        self.requests: list[dict[str, Any]] = []
        self.errors: list[Exception] = []
        self.thread = threading.Thread(
            target=self.serve_forever,
            kwargs={"poll_interval": 0.01},
            daemon=True,
        )

    @property
    def url(self) -> str:
        host, port = self.server_address
        return f"http://{host}:{port}"

    def close(self) -> None:
        self.shutdown()
        self.server_close()
        self.thread.join(timeout=2)
        assert not self.thread.is_alive()


@pytest.fixture
def scripted_server():
    servers: list[_ScriptedHTTPServer] = []

    def start(responder: Responder) -> _ScriptedHTTPServer:
        server = _ScriptedHTTPServer(responder)
        server.thread.start()
        servers.append(server)
        return server

    yield start
    for server in reversed(servers):
        server.close()


@pytest.fixture
def api_key() -> str:
    return API_KEY


@pytest.fixture
def run_id() -> str:
    return RUN_ID


@pytest.fixture
def cli_env() -> dict[str, str]:
    environment = os.environ.copy()
    cleared = {
        "GH_TOKEN",
        "PR_NUMBER",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    }
    for name in tuple(environment):
        upper = name.upper()
        if upper.startswith(("LLM_EVAL_", "GITHUB_")) or upper in cleared:
            environment.pop(name, None)
    environment["PYTHONPATH"] = str(CLI_SRC)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["LLM_EVAL_API_KEY"] = API_KEY
    environment["NO_PROXY"] = "127.0.0.1,localhost"
    environment["no_proxy"] = "127.0.0.1,localhost"
    return environment


def _installed_console_script() -> Path | None:
    candidates = [Path(sys.executable).with_name("llm-eval-gate")]
    discovered = shutil.which("llm-eval-gate")
    if discovered:
        candidates.append(Path(discovered))
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


_CONSOLE_SCRIPT = _installed_console_script()


@pytest.fixture
def module_launcher() -> tuple[str, ...]:
    return (sys.executable, "-m", "llm_eval_ci")


@pytest.fixture
def console_launcher() -> tuple[str, ...] | None:
    if _CONSOLE_SCRIPT is None:
        return None
    return (str(_CONSOLE_SCRIPT),)


@pytest.fixture
def evaluation_body() -> dict[str, Any]:
    def arm(revision: str, fixture_character: str) -> dict[str, Any]:
        return {
            "app_revision": revision,
            "prompt_revision": "prompt-v1",
            "model": "model-v1",
            "provider_revision": "provider-v1",
            "adapter": {
                "type": "fixture",
                "ref": "sha256:" + fixture_character * 64,
            },
        }

    baseline = arm("app-base", "a")
    baseline["tool_fixtures"] = {
        "search": "sha256:" + "b" * 64,
        "lookup": "sha256:" + "c" * 64,
    }
    return {
        "dataset": {"id": "dataset-v1", "revision": 1},
        "baseline": baseline,
        "candidate": arm("app-candidate", "d"),
        "rubric_revision": 1,
        "grader_revision": "grader-v1",
        "gate": {
            "policy_revision": 1,
            "tolerance_points": 2.5,
            "mandatory_categories": ["access"],
        },
    }


@pytest.fixture
def decision_factory():
    def make(
        decision: str,
        *,
        state: str | None = "complete",
        completed: int = 1,
        expected: int = 1,
        **extra: Any,
    ) -> dict[str, Any]:
        body = {
            "run_id": RUN_ID,
            "decision": decision,
            "completed": completed,
            "expected": expected,
        }
        if state is not None:
            body["state"] = state
        body.update(extra)
        return body

    return make
