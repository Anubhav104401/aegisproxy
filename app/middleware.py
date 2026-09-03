"""Request-scoped middleware: correlation ids and legacy telemetry.

The middleware mints the request id *before* calling the route handler, so
the handler, the history database, the router-event ledger and the
response header all share one correlation id. The original implementation
generated it afterwards, which meant nothing downstream could reference
the id the client was ultimately given.

The legacy ``telemetry`` table is still written here. The richer
``history`` table is written by the route handler, which knows the routing
decision and the cache outcome; this keeps the older ``/v1/telemetry``
endpoints and their tests working unchanged.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from app import telemetry
from app.costs import estimate_cost

REQUEST_ID_HEADER = "X-Request-ID"


class TelemetryMiddleware(BaseHTTPMiddleware):
    """Assign a request id, time the request, write the legacy record."""

    async def dispatch(self, request: Request, call_next):
        # Honour a caller-supplied id so a trace can span several services.
        incoming = request.headers.get(REQUEST_ID_HEADER)
        request_id = incoming if incoming and len(incoming) <= 128 else str(uuid.uuid4())
        request.state.request_id = request_id

        instrumented = request.url.path.startswith("/v1/chat")
        start = time.monotonic()

        response = await call_next(request)

        latency_ms = (time.monotonic() - start) * 1000
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers["X-Response-Time-Ms"] = f"{latency_ms:.1f}"

        if not instrumented:
            return response

        state = request.state
        telemetry.write_record({
            "request_id": request_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model_requested": getattr(state, "model_requested", None),
            "model_used": getattr(state, "model_used", None),
            "cache_hit": getattr(state, "cache_hit", False),
            "similarity_score": getattr(state, "similarity_score", None),
            "prompt_tokens": getattr(state, "prompt_tokens", 0),
            "completion_tokens": getattr(state, "completion_tokens", 0),
            "estimated_cost_usd": estimate_cost(
                getattr(state, "model_used", "") or "",
                getattr(state, "prompt_tokens", 0),
                getattr(state, "completion_tokens", 0),
            ),
            "latency_ms": round(latency_ms, 2),
            "compressed": getattr(state, "compressed", False),
            "compression_ratio": getattr(state, "compression_ratio", 1.0),
        })
        return response
