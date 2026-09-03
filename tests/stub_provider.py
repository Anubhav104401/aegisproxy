"""An OpenAI-compatible stub upstream, for testing the real pipeline free.

``tests/test_e2e.py`` exercises the whole gateway — routing, compression,
caching, telemetry — against a live provider. That is the right test, and
it is unrunnable without paid credits, so in practice it is always skipped
and the integration path goes unverified until something breaks in
production.

This stub closes that gap. It is a real ASGI app served over a real socket
that speaks the OpenAI chat-completions API: LiteLLM connects to it with an
``api_base`` override and cannot tell the difference. Everything downstream
of the HTTP boundary — the router, the semantic cache, the pointer
database, compression, the history writer, the metrics — runs exactly as it
does in production.

What it deliberately does *not* prove: that any particular provider's real
API behaves this way. It is an integration harness, not a contract test.
The live suite still exists for that, and still skips without credits.
"""

from __future__ import annotations

import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


class StubState:
    """Recorded calls and configurable behaviour, shared with the test."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.fail_next: int = 0
        self.fail_status: int = 500
        self.latency_seconds: float = 0.0
        self.completion_text: str = "Paris is the capital of France."
        self.prompt_tokens: int = 12
        self.completion_tokens: int = 8

    def reset(self) -> None:
        self.__init__()

    @property
    def call_count(self) -> int:
        return len(self.requests)

    def models_called(self) -> list[str]:
        return [r.get("model", "") for r in self.requests]


def build_app(state: StubState) -> FastAPI:
    app = FastAPI()

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        body = await request.json()
        state.requests.append(body)

        if state.latency_seconds:
            time.sleep(state.latency_seconds)

        if state.fail_next > 0:
            state.fail_next -= 1
            return JSONResponse(
                status_code=state.fail_status,
                content={"error": {
                    "message": "stub upstream failure",
                    "type": "server_error",
                    "code": str(state.fail_status),
                }},
            )

        model = body.get("model", "stub-model")
        created = int(time.time())
        completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"

        if body.get("stream"):
            def event_stream():
                words = state.completion_text.split()
                for index, word in enumerate(words):
                    chunk = {
                        "id": completion_id, "object": "chat.completion.chunk",
                        "created": created, "model": model,
                        "choices": [{
                            "index": 0,
                            "delta": {"content": (" " if index else "") + word},
                            "finish_reason": None,
                        }],
                    }
                    yield f"data: {_dumps(chunk)}\n\n"
                final = {
                    "id": completion_id, "object": "chat.completion.chunk",
                    "created": created, "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {
                        "prompt_tokens": state.prompt_tokens,
                        "completion_tokens": state.completion_tokens,
                        "total_tokens": state.prompt_tokens + state.completion_tokens,
                    },
                }
                yield f"data: {_dumps(final)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(event_stream(), media_type="text/event-stream")

        return JSONResponse({
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": state.completion_text},
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": state.prompt_tokens,
                "completion_tokens": state.completion_tokens,
                "total_tokens": state.prompt_tokens + state.completion_tokens,
            },
            "system_fingerprint": "fp_stub",
        })

    @app.get("/v1/models")
    async def models():
        return {"object": "list", "data": [{"id": "stub-model", "object": "model"}]}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app


def _dumps(payload: dict[str, Any]) -> str:
    import json

    return json.dumps(payload)


class StubServer:
    """Runs the stub on a real port in a background thread."""

    def __init__(self, port: int = 8931) -> None:
        self.state = StubState()
        self.port = port
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def start(self, timeout: float = 10.0) -> None:
        config = uvicorn.Config(
            build_app(self.state), host="127.0.0.1", port=self.port,
            log_level="error", access_log=False,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._server.started:
                return
            time.sleep(0.05)
        raise RuntimeError(f"stub provider did not start within {timeout}s")

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)


@contextmanager
def stub_provider(port: int = 8931):
    """Context manager yielding a running stub server."""
    server = StubServer(port)
    server.start()
    try:
        yield server
    finally:
        server.stop()


__all__ = ["StubServer", "StubState", "build_app", "stub_provider"]
