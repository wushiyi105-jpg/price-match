"""Shared fixtures: local synthetic model servers and the sample case."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "examples" / "price-match-case.json"


class ModelState:
    """Mutable state of a synthetic model endpoint."""

    def __init__(self) -> None:
        self.content: str = "{}"
        self.status: int = 200
        self.delay: float = 0.0
        self.requests: int = 0
        self.last_body: dict[str, Any] | None = None
        self.base_url: str = ""
        self.bodies: list[dict[str, Any]] = []
        self.authorization: list[str] = []
        self.queue: list[str] = []

    def answer(self, payload: dict[str, Any] | str) -> None:
        if isinstance(payload, str):
            self.content = payload
        else:
            self.content = json.dumps(payload, ensure_ascii=False)

    def fail(self, status: int) -> None:
        self.status = status
        self.content = "{}"

    def enqueue(self, payload: dict[str, Any] | str) -> None:
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        self.queue.append(text)


def _handler(state: ModelState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            state.last_body = body
            state.bodies.append(body or {})
            state.authorization.append(self.headers.get("Authorization", ""))
            state.requests += 1
            if state.delay:
                time.sleep(state.delay)
            content = state.queue.pop(0) if state.queue else state.content
            response = json.dumps(
                {"choices": [{"message": {"content": content}}]}, ensure_ascii=False
            ).encode("utf-8")
            self.send_response(state.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, *args: Any) -> None:
            return None

    return Handler


def _start(state: ModelState) -> tuple[ThreadingHTTPServer, threading.Thread]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    return server, thread


@pytest.fixture
def model_server() -> ModelState:
    state = ModelState()
    server, thread = _start(state)
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.fixture
def synthetic_servers():
    created: list[tuple[ThreadingHTTPServer, threading.Thread]] = []

    def make(content: str | dict[str, Any] | None = None, **kwargs: Any) -> ModelState:
        state = ModelState()
        for key, value in kwargs.items():
            setattr(state, key, value)
        if content is not None:
            state.answer(content)
        server, thread = _start(state)
        created.append((server, thread))
        return state

    try:
        yield make
    finally:
        for server, thread in created:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


@pytest.fixture
def sample_case() -> dict[str, Any]:
    return json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "reviews.db"
    monkeypatch.setenv("PRICE_MATCH_DB", str(path))
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY", "LLM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    return path