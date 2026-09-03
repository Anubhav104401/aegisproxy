"""Integration tests for the proxy passthrough endpoint.

All tests use recorded fixtures — no live API calls.
"""

from __future__ import annotations

import json

import pytest

from app.proxy import UpstreamError

# ───────────────────────── Health Check ──────────────────────────────────


class TestHealthCheck:
    """Tests for GET /health."""

    def test_health_returns_200(self, test_client):
        resp = test_client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["version"] == "2.0.0"


# ──────────────────── Non-Streaming Completions ──────────────────────────


class TestChatCompletionsNonStreaming:
    """Tests for POST /v1/chat/completions (stream=false)."""

    def test_successful_completion(
        self,
        test_client,
        mock_proxy_client,
        chat_completion_fixture,
        sample_request_body,
    ):
        """Verify passthrough returns the upstream response as-is."""
        mock_proxy_client.forward.return_value = chat_completion_fixture

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == "chatcmpl-abc123"
        assert data["object"] == "chat.completion"
        assert data["choices"][0]["message"]["content"] == "Hello! How can I help you today?"
        assert data["usage"]["total_tokens"] == 18

        mock_proxy_client.forward.assert_called_once()

    def test_response_preserves_all_fields(
        self,
        test_client,
        mock_proxy_client,
        chat_completion_fixture,
        sample_request_body,
    ):
        """Verify no fields are dropped during passthrough."""
        mock_proxy_client.forward.return_value = chat_completion_fixture

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        data = resp.json()
        assert data["model"] == "gpt-3.5-turbo-0125"
        assert data["system_fingerprint"] == "fp_abc123"
        assert data["choices"][0]["finish_reason"] == "stop"

    def test_missing_messages_returns_422(self, test_client):
        """Verify request validation rejects missing messages field."""
        resp = test_client.post(
            "/v1/chat/completions",
            json={"model": "gpt-3.5-turbo"},
        )
        assert resp.status_code == 422

    def test_missing_model_returns_422(self, test_client):
        """Verify request validation rejects missing model field."""
        resp = test_client.post(
            "/v1/chat/completions",
            json={"messages": [{"role": "user", "content": "Hi"}]},
        )
        assert resp.status_code == 422

    def test_extra_fields_forwarded(
        self,
        test_client,
        mock_proxy_client,
        chat_completion_fixture,
    ):
        """Verify extra fields in the request are preserved (extra='allow')."""
        mock_proxy_client.forward.return_value = chat_completion_fixture

        resp = test_client.post(
            "/v1/chat/completions",
            json={
                "model": "gpt-3.5-turbo",
                "messages": [{"role": "user", "content": "Hi"}],
                "custom_field": "custom_value",
            },
        )
        assert resp.status_code == 200

        # Verify the proxy was called (the request made it through validation)
        mock_proxy_client.forward.assert_called_once()
        call_args = mock_proxy_client.forward.call_args[0][0]
        assert call_args.model == "gpt-3.5-turbo"


# ──────────────────────── Streaming Completions ──────────────────────────


class TestChatCompletionsStreaming:
    """Tests for POST /v1/chat/completions (stream=true)."""

    def test_streaming_response(
        self,
        test_client,
        mock_proxy_client,
        stream_chunks_fixture,
        sample_streaming_request_body,
    ):
        """Verify streaming returns SSE-formatted chunks."""

        async def mock_stream(request, model_override=None):
            for chunk in stream_chunks_fixture:
                yield f"data: {json.dumps(chunk)}\n\n"
            yield "data: [DONE]\n\n"

        mock_proxy_client.forward_stream = mock_stream

        resp = test_client.post(
            "/v1/chat/completions",
            json=sample_streaming_request_body,
        )

        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        # Parse SSE lines
        body = resp.text
        lines = [line for line in body.strip().split("\n\n") if line.startswith("data:")]

        # 4 chunks + [DONE]
        assert len(lines) == 5
        assert lines[-1].strip() == "data: [DONE]"

        # Verify first content chunk
        first_chunk = json.loads(lines[0].replace("data: ", ""))
        assert first_chunk["object"] == "chat.completion.chunk"

    def test_streaming_headers(
        self,
        test_client,
        mock_proxy_client,
        stream_chunks_fixture,
        sample_streaming_request_body,
    ):
        """Verify correct SSE headers are set."""

        async def mock_stream(request, model_override=None):
            for chunk in stream_chunks_fixture:
                yield f"data: {json.dumps(chunk)}\n\n"
            yield "data: [DONE]\n\n"

        mock_proxy_client.forward_stream = mock_stream

        resp = test_client.post(
            "/v1/chat/completions",
            json=sample_streaming_request_body,
        )

        assert "text/event-stream" in resp.headers["content-type"]
        assert resp.headers.get("cache-control") == "no-cache"


# ────────────────────── Error Propagation ────────────────────────────────


class TestErrorPropagation:
    """Tests for upstream error handling."""

    def test_upstream_429_returns_429(
        self,
        test_client,
        mock_proxy_client,
        sample_request_body,
    ):
        """Verify upstream 429 is propagated to the caller."""
        mock_proxy_client.forward.side_effect = UpstreamError(
            status_code=429,
            detail="Rate limit exceeded",
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 429
        data = resp.json()
        assert "error" in data
        assert data["error"]["code"] == "429"

    def test_upstream_500_returns_500(
        self,
        test_client,
        mock_proxy_client,
        sample_request_body,
    ):
        """Verify upstream 500 is propagated."""
        mock_proxy_client.forward.side_effect = UpstreamError(
            status_code=500,
            detail="Internal server error",
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 500
        data = resp.json()
        assert data["error"]["type"] == "upstream_error"

    def test_upstream_502_returns_502(
        self,
        test_client,
        mock_proxy_client,
        sample_request_body,
    ):
        """Verify connection errors show as 502."""
        mock_proxy_client.forward.side_effect = UpstreamError(
            status_code=502,
            detail="Upstream connection error",
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 502

    def test_error_response_format(
        self,
        test_client,
        mock_proxy_client,
        sample_request_body,
    ):
        """Verify error responses follow OpenAI error format."""
        mock_proxy_client.forward.side_effect = UpstreamError(
            status_code=429,
            detail="Rate limit exceeded",
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        data = resp.json()
        assert "error" in data
        assert "message" in data["error"]
        assert "type" in data["error"]
        assert "code" in data["error"]


# ═══════════════════════════════════════════════════════════════════════
#  Regression: NumPy embeddings on the cache-miss → store path
# ═══════════════════════════════════════════════════════════════════════


class TestEmbeddingHandoff:
    """The miss path hands the lookup's embedding to store().

    The mocked cache fixture returns ``CacheResult(hit=False)`` with
    ``embedding=None``, so a `A or B` selection between two embeddings looked
    fine in tests and raised ``ValueError: The truth value of an array with
    more than one element is ambiguous`` the moment a real encoder produced
    an array. These tests carry genuine ndarrays through that path.
    """

    def test_miss_with_ndarray_embedding_reaches_store(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        import numpy as np

        from app.cache import CacheResult

        vector = np.random.randn(384).astype(np.float32)
        mock_cache.lookup.return_value = CacheResult(hit=False, embedding=vector)
        mock_proxy_client.forward.return_value = chat_completion_fixture

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200, resp.text
        mock_cache.store.assert_called_once()
        passed = mock_cache.store.call_args[1]["embedding"]
        assert passed is not None
        assert np.array_equal(passed, vector), "the lookup's embedding should be reused"

    def test_miss_without_embedding_still_stores(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        from app.cache import CacheResult

        mock_cache.lookup.return_value = CacheResult(hit=False, embedding=None)
        mock_proxy_client.forward.return_value = chat_completion_fixture

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200, resp.text
        mock_cache.store.assert_called_once()

    def test_hit_with_ndarray_embedding_returns_cleanly(
        self, test_client, mock_cache, chat_completion_fixture, sample_request_body
    ):
        import numpy as np

        from app.cache import CacheResult

        mock_cache.lookup.return_value = CacheResult(
            hit=True, response=chat_completion_fixture, similarity_score=0.97,
            cache_key="default:abc", match_kind="semantic",
            embedding=np.random.randn(384).astype(np.float32),
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200, resp.text
        assert resp.headers["x-cache"] == "HIT"


class TestFailoverAttribution:
    """Cost is attributed to the model that answered, not the one routed to.

    LiteLLM fails over across providers transparently. Pricing the call
    against the *requested* model silently misprices every failover — which
    is the one moment the numbers matter most.
    """

    def _fixture_from(self, base: dict, model: str) -> dict:
        response = dict(base)
        response["model"] = model
        response["usage"] = {"prompt_tokens": 1000, "completion_tokens": 1000}
        return response

    def test_headers_report_both_models(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        from app.router import RoutingDecision, Tier

        test_client.app.state.router.route.return_value = RoutingDecision(
            tier=Tier.SIMPLE, model_requested="gpt-3.5-turbo",
            model_selected="openai/gpt-4o-mini", reason="r", token_count=5,
        )
        mock_proxy_client.forward.return_value = self._fixture_from(
            chat_completion_fixture, "mistral-large-latest"
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200
        assert "mistral" in resp.headers["x-model-served"]
        assert resp.headers["x-model-selected"] == "openai/gpt-4o-mini", (
            "X-Model-Selected keeps meaning 'what the router chose'"
        )

    def test_cost_uses_the_serving_model_rate(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        from app.costs import estimate_cost
        from app.router import RoutingDecision, Tier

        test_client.app.state.router.route.return_value = RoutingDecision(
            tier=Tier.SIMPLE, model_requested="gpt-3.5-turbo",
            model_selected="openai/gpt-4o-mini", reason="r", token_count=5,
        )
        mock_proxy_client.forward.return_value = self._fixture_from(
            chat_completion_fixture, "mistral-large-latest"
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        billed = float(resp.headers["x-cost-usd"])
        cheap = estimate_cost("openai/gpt-4o-mini", 1000, 1000)
        assert billed > cheap, "must not be priced at the cheaper routed model's rate"
        assert billed == pytest.approx(
            estimate_cost("mistral/mistral-large-latest", 1000, 1000), rel=0.02
        )

    def test_no_failover_keeps_the_routed_model(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        from app.router import RoutingDecision, Tier

        test_client.app.state.router.route.return_value = RoutingDecision(
            tier=Tier.SIMPLE, model_requested="gpt-3.5-turbo",
            model_selected="openai/gpt-4o-mini", reason="r", token_count=5,
        )
        mock_proxy_client.forward.return_value = self._fixture_from(
            chat_completion_fixture, "gpt-4o-mini"
        )

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.headers["x-model-served"] == "openai/gpt-4o-mini"

    def test_missing_model_field_falls_back_to_routed(
        self, test_client, mock_proxy_client, mock_cache, chat_completion_fixture,
        sample_request_body,
    ):
        response = dict(chat_completion_fixture)
        response.pop("model", None)
        mock_proxy_client.forward.return_value = response

        resp = test_client.post("/v1/chat/completions", json=sample_request_body)

        assert resp.status_code == 200
        assert resp.headers["x-model-served"] == resp.headers["x-model-selected"]


class TestTokenRateLimit:
    """TPM was declared in settings, the DB and the API but never enforced.

    Enforcement is necessarily two-phase: the true token count is only known
    after the upstream call, so the bucket is charged an estimate up front
    and reconciled afterwards.
    """

    def test_estimate_covers_prompt_and_requested_completion(self):
        from app.main import _estimate_request_tokens
        from app.models import ChatCompletionRequest

        small = ChatCompletionRequest(
            model="m", messages=[{"role": "user", "content": "hi"}], max_tokens=10)
        large = ChatCompletionRequest(
            model="m", messages=[{"role": "user", "content": "x" * 4000}], max_tokens=1000)

        assert _estimate_request_tokens(small) < _estimate_request_tokens(large)
        # ~4 chars/token on the prompt, plus the requested completion.
        assert _estimate_request_tokens(large) >= 1000 + (4000 // 4)

    def test_estimate_is_never_zero(self):
        from app.main import _estimate_request_tokens
        from app.models import ChatCompletionRequest

        empty = ChatCompletionRequest(model="m", messages=[{"role": "user", "content": ""}])
        assert _estimate_request_tokens(empty) >= 1

    def test_missing_max_tokens_still_reserves_headroom(self):
        """An unbounded completion must not be charged as if it were free."""
        from app.main import _estimate_request_tokens
        from app.models import ChatCompletionRequest

        request = ChatCompletionRequest(
            model="m", messages=[{"role": "user", "content": "hi"}])
        assert _estimate_request_tokens(request) > 100

    async def test_reconciliation_only_ever_charges_more(self):
        """No refunds: a refund would let a client game the limit by
        declaring a huge max_tokens and then stopping early."""
        from app.main import _reconcile_token_usage

        charged = []

        class Limiter:
            async def check(self, key, limit, cost=1.0, scope="rpm"):
                charged.append(cost)
                class R:
                    allowed = True
                return R()

        limiter = Limiter()
        await _reconcile_token_usage(limiter, "t", 1000, estimated=500, actual=800)
        assert charged == [300], "should charge the shortfall"

        charged.clear()
        await _reconcile_token_usage(limiter, "t", 1000, estimated=900, actual=400)
        assert charged == [], "over-estimates are not refunded"

    async def test_reconciliation_is_a_noop_when_tpm_is_off(self):
        from app.main import _reconcile_token_usage

        called = []

        class Limiter:
            async def check(self, *a, **k):
                called.append(1)

        await _reconcile_token_usage(Limiter(), "t", 0, estimated=1, actual=9999)
        assert called == []


class TestFixtureIsolation:
    """The mocked fixture must not inherit real state from a live suite.

    `app` is a module-level singleton. Any suite that runs it under a real
    lifespan (test_e2e) leaves a live catalog, breaker and rate limiter on
    `app.state`. These tests passed alone and failed in a full run until the
    fixture cleared that — and the first attempt to clear it popped from
    `app.state.__dict__`, which Starlette does not use, so it silently did
    nothing.
    """

    def test_starlette_state_needs_delattr_not_dict_pop(self):
        """The mechanism the first fix got wrong.

        Starlette's ``State`` keeps its values in an internal ``_state``
        dict. Popping from ``__dict__`` looks like it clears the attribute
        and silently does nothing — which is why the first attempt at
        fixture isolation appeared to work and changed nothing.
        """
        from starlette.datastructures import State

        state = State()
        state.embedder = "sentinel"

        state.__dict__.pop("embedder", None)
        assert getattr(state, "embedder", None) == "sentinel", (
            "__dict__.pop does not touch State — this is the trap"
        )

        delattr(state, "embedder")
        assert getattr(state, "embedder", None) is None

    def test_fixture_leaves_only_the_mocks(self, test_client):
        state = test_client.app.state

        assert getattr(state, "proxy_client", None) is not None
        assert getattr(state, "cache", None) is not None
        assert getattr(state, "router", None) is not None
        # Real collaborators a live lifespan would have installed.
        for leaked in ("embedder", "vector_store", "breaker", "rate_limiter"):
            assert getattr(state, leaked, None) is None, f"{leaked} leaked in"

    def test_global_cost_catalog_is_neutralised(self, test_client):
        """A live suite registers its own catalog, which would reprice these."""
        from app import costs

        assert costs._catalog is None
