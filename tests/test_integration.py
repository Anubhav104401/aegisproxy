"""Full-pipeline integration tests against a stub upstream.

These do what ``test_e2e.py`` does — exercise routing, compression, the
semantic cache, the pointer database, history and metrics through a real
HTTP boundary — but against an OpenAI-compatible stub instead of a paid
provider. LiteLLM connects to it over a real socket and cannot tell the
difference, so everything below the transport runs exactly as in
production and the suite costs nothing to run.

``test_e2e.py`` still exists and still skips without credentials: only a
real provider can tell you a real provider's API still behaves as expected.
"""

from __future__ import annotations

import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from tests.stub_provider import StubServer

pytestmark = pytest.mark.integration


def _redis_reachable() -> bool:
    """The cache degrades open without Redis, which is correct behaviour and
    also means the caching tests would silently verify nothing."""
    import socket
    from urllib.parse import urlparse

    url = urlparse(os.environ.get("REDIS_URL", "redis://localhost:6379"))
    try:
        with socket.create_connection((url.hostname or "localhost",
                                       url.port or 6379), timeout=1.5):
            return True
    except OSError:
        return False


REDIS_AVAILABLE = _redis_reachable()
needs_redis = pytest.mark.skipif(
    not REDIS_AVAILABLE,
    reason="needs Redis — run inside the compose network: "
           "docker compose run --rm app python -m pytest tests/test_integration.py",
)


@pytest.fixture(scope="module")
def stub():
    server = StubServer(port=8931)
    server.start()
    yield server
    server.stop()


@pytest.fixture(scope="module")
def gateway(stub):
    """A real gateway wired to the stub, with its own throwaway state."""
    workdir = tempfile.mkdtemp()
    previous = {k: os.environ.get(k) for k in (
        "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
        "MISTRAL_API_KEY", "COHERE_API_KEY", "XAI_API_KEY",
        "OPENAI_BASE_URL", "SQLITE_DB_PATH", "FAISS_INDEX_PATH",
        "ROUTER_BANDIT_PATH", "SIMILARITY_THRESHOLD", "REDIS_URL",
        "ADMIN_API_KEY", "TEST_MODE",
    )}

    # Only OpenAI is credentialled, so every routing tier resolves to a
    # model the stub serves.
    os.environ.update({
        "OPENAI_API_KEY": "sk-stub",
        "OPENAI_BASE_URL": stub.base_url,
        "SQLITE_DB_PATH": os.path.join(workdir, "it.db"),
        "FAISS_INDEX_PATH": os.path.join(workdir, "it.index"),
        "ROUTER_BANDIT_PATH": os.path.join(workdir, "bandit.npz"),
        "SIMILARITY_THRESHOLD": "0.85",
        "TEST_MODE": "false",
        "ADMIN_API_KEY": "",
    })
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY",
                "MISTRAL_API_KEY", "COHERE_API_KEY", "XAI_API_KEY"):
        os.environ[key] = ""

    from app.config import get_settings
    get_settings.cache_clear()

    from app import storage
    storage._initialised_paths.clear()

    import importlib

    import app.main as main_module
    importlib.reload(main_module)

    with TestClient(main_module.app, raise_server_exceptions=False) as client:
        client.delete("/v1/cache")
        stub.state.reset()
        yield client

    get_settings.cache_clear()
    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value

    # Rebuild app.main under the restored environment. Without this, any
    # later `from app.main import app` gets an app still wired to the stub
    # upstream and this module's throwaway database.
    get_settings.cache_clear()
    storage._initialised_paths.clear()
    importlib.reload(main_module)


def chat(client, content, **kwargs):
    body = {
        "model": "gpt-3.5-turbo",
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 32,
    }
    body.update(kwargs)
    return client.post("/v1/chat/completions", json=body)


# ═══════════════════════════════════════════════════════════════════════
#  The happy path
# ═══════════════════════════════════════════════════════════════════════


class TestPipeline:
    def test_request_reaches_the_upstream_and_returns(self, gateway, stub):
        stub.state.reset()
        response = chat(gateway, "What is the capital of France?")

        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["choices"][0]["message"]["content"]
        assert stub.state.call_count == 1, "should have called upstream exactly once"

    def test_routing_headers_describe_the_decision(self, gateway, stub):
        stub.state.reset()
        response = chat(gateway, "Analyze the trade-offs of eventual consistency in detail.")

        assert response.headers["x-model-tier"] in {"simple", "balanced", "complex"}
        assert response.headers["x-model-selected"].startswith("openai/")
        assert response.headers["x-route-source"]
        assert 0.0 <= float(response.headers["x-route-confidence"]) <= 1.0
        assert response.headers["x-request-id"]

    def test_the_router_picks_different_tiers(self, gateway, stub):
        stub.state.reset()
        simple = chat(gateway, "hi there thanks")
        complex_ = chat(
            gateway,
            "Analyze the time and space complexity of this quicksort, prove the "
            "average case step by step, and propose optimisations for nearly "
            "sorted input considering cache locality trade-offs.",
        )
        assert simple.headers["x-model-tier"] == "simple"
        assert complex_.headers["x-model-tier"] in {"balanced", "complex"}
        assert simple.headers["x-model-selected"] != complex_.headers["x-model-selected"]

    def test_cost_headers_are_populated(self, gateway, stub):
        stub.state.reset()
        response = chat(gateway, "What is the speed of light?")
        assert float(response.headers["x-cost-usd"]) > 0
        assert float(response.headers["x-saved-usd"]) >= 0


# ═══════════════════════════════════════════════════════════════════════
#  Semantic cache
# ═══════════════════════════════════════════════════════════════════════


@needs_redis
class TestCaching:
    def test_identical_prompt_hits_the_cache(self, gateway, stub):
        gateway.delete("/v1/cache")
        stub.state.reset()

        first = chat(gateway, "Who wrote the novel Dune?")
        assert first.headers["x-cache"] == "MISS"
        assert stub.state.call_count == 1

        second = chat(gateway, "Who wrote the novel Dune?")
        assert second.headers["x-cache"] == "HIT"
        assert stub.state.call_count == 1, "a cache hit must not call upstream"
        assert second.json()["choices"][0]["message"]["content"] == \
            first.json()["choices"][0]["message"]["content"]

    def test_paraphrase_hits_semantically(self, gateway, stub):
        gateway.delete("/v1/cache")
        stub.state.reset()

        chat(gateway, "What is the capital city of France?")
        calls_after_first = stub.state.call_count

        paraphrase = chat(gateway, "What's the capital of France?")
        if paraphrase.headers["x-cache"] == "HIT":
            assert stub.state.call_count == calls_after_first
            assert float(paraphrase.headers["x-similarity"]) >= 0.85
        else:
            # Below threshold is a legitimate outcome; it must then have
            # gone upstream rather than returning a wrong answer.
            assert stub.state.call_count == calls_after_first + 1

    def test_cache_hit_costs_nothing_and_records_a_saving(self, gateway, stub):
        gateway.delete("/v1/cache")
        stub.state.reset()

        chat(gateway, "Define recursion in one sentence.")
        hit = chat(gateway, "Define recursion in one sentence.")

        assert hit.headers["x-cache"] == "HIT"
        assert float(hit.headers["x-cost-usd"]) == 0.0
        assert float(hit.headers["x-saved-usd"]) > 0

    def test_unrelated_prompt_misses(self, gateway, stub):
        gateway.delete("/v1/cache")
        stub.state.reset()

        chat(gateway, "What is the boiling point of water?")
        before = stub.state.call_count
        other = chat(gateway, "Write a Rust function that reverses a linked list.")

        assert other.headers["x-cache"] == "MISS"
        assert stub.state.call_count == before + 1

    def test_flush_forces_a_miss(self, gateway, stub):
        chat(gateway, "Name the largest ocean.")
        assert chat(gateway, "Name the largest ocean.").headers["x-cache"] == "HIT"

        gateway.delete("/v1/cache")
        assert chat(gateway, "Name the largest ocean.").headers["x-cache"] == "MISS"


# ═══════════════════════════════════════════════════════════════════════
#  Persistence: history, pointers, metrics
# ═══════════════════════════════════════════════════════════════════════


class TestPersistence:
    @needs_redis
    def test_every_request_lands_in_history(self, gateway, stub):
        gateway.delete("/v1/cache")
        before = gateway.get("/v1/history?limit=1").json()["total"]

        chat(gateway, "How many continents are there?")
        chat(gateway, "How many continents are there?")   # cache hit

        after = gateway.get("/v1/history?limit=5").json()
        assert after["total"] == before + 2, "cache hits are requests too"
        assert any(r["cache_hit"] for r in after["records"][:2])

    def test_history_records_the_routing_decision(self, gateway, stub):
        gateway.delete("/v1/cache")
        response = chat(gateway, "Debug this null pointer exception in my service.")
        request_id = response.headers["x-request-id"]

        record = gateway.get(f"/v1/history/{request_id}").json()
        assert record["tier"] in {"simple", "balanced", "complex"}
        assert record["category"]
        assert record["route_reason"]
        assert record["model_used"]
        assert record["latency_ms"] > 0

    @needs_redis
    def test_a_cached_response_registers_a_pointer(self, gateway, stub):
        gateway.delete("/v1/cache")
        chat(gateway, "What is the chemical symbol for gold?")

        pointers = gateway.get("/v1/analytics/pointers?limit=50").json()
        assert pointers["total"] >= 1
        assert any(p["faiss_id"] is not None for p in pointers["records"])

    @needs_redis
    def test_pointer_hit_count_increments(self, gateway, stub):
        gateway.delete("/v1/cache")
        chat(gateway, "What is the tallest mountain?")
        chat(gateway, "What is the tallest mountain?")

        pointers = gateway.get(
            "/v1/analytics/pointers?limit=50&sort=hit_count").json()["records"]
        assert any(p["hit_count"] >= 1 for p in pointers)

    def test_metrics_reflect_traffic(self, gateway, stub):
        chat(gateway, "What is 2 plus 2?")
        body = gateway.get("/metrics").text
        assert "aegisproxy_requests_total" in body
        assert "aegisproxy_request_latency_ms_bucket" in body

    def test_analytics_agree_with_history(self, gateway, stub):
        overview = gateway.get("/v1/analytics/overview?range=all").json()
        history = gateway.get("/v1/history?limit=1").json()
        assert overview["kpis"]["total_requests"] == history["total"]

    def test_savings_never_exceed_one_hundred_percent(self, gateway, stub):
        savings = gateway.get("/v1/analytics/savings?range=all").json()
        assert 0.0 <= savings["savings_pct"] <= 100.0


# ═══════════════════════════════════════════════════════════════════════
#  Streaming
# ═══════════════════════════════════════════════════════════════════════


class TestStreaming:
    def test_streaming_returns_sse_chunks(self, gateway, stub):
        stub.state.reset()
        response = chat(gateway, "Count to three.", stream=True)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = [ln for ln in response.text.split("\n\n") if ln.startswith("data:")]
        assert len(lines) >= 2
        assert lines[-1].strip() == "data: [DONE]"

    def test_streaming_is_recorded_in_history(self, gateway, stub):
        """Streamed traffic used to be invisible in every cost figure."""
        before = gateway.get("/v1/history?limit=1").json()["total"]
        response = chat(gateway, "Recite the alphabet.", stream=True)
        response.read()

        after = gateway.get("/v1/history?limit=5").json()
        assert after["total"] == before + 1
        streamed = [r for r in after["records"] if r["streamed"]]
        assert streamed, "the streamed request should be marked as such"
        assert streamed[0]["completion_tokens"] > 0


# ═══════════════════════════════════════════════════════════════════════
#  Failure handling
# ═══════════════════════════════════════════════════════════════════════


class TestFailures:
    def test_upstream_error_is_mapped_not_swallowed(self, gateway, stub):
        gateway.delete("/v1/cache")
        stub.state.reset()
        stub.state.fail_next = 10          # exhaust retries and fallbacks
        stub.state.fail_status = 500

        response = chat(gateway, "This request will fail upstream.")

        assert response.status_code >= 400
        assert response.status_code != 200
        payload = response.json()
        assert "error" in payload
        stub.state.reset()

    def test_a_failed_request_is_still_recorded(self, gateway, stub):
        gateway.delete("/v1/cache")
        before = gateway.get("/v1/history?limit=1").json()["total"]

        stub.state.reset()
        stub.state.fail_next = 10
        chat(gateway, "Another failing request.")
        stub.state.reset()

        after = gateway.get("/v1/history?limit=5").json()
        assert after["total"] > before, "failures must be observable"
        assert any(r["status"] != "success" for r in after["records"][:3])

    def test_the_gateway_recovers_after_a_failure(self, gateway, stub):
        stub.state.reset()
        stub.state.fail_next = 1
        chat(gateway, "Transient failure probe.")

        stub.state.reset()
        gateway.delete("/v1/cache")
        assert chat(gateway, "A perfectly fine request.").status_code == 200


# ═══════════════════════════════════════════════════════════════════════
#  Feedback loop
# ═══════════════════════════════════════════════════════════════════════


class TestFeedbackLoop:
    def test_feedback_attaches_to_the_request(self, gateway, stub):
        gateway.delete("/v1/cache")
        response = chat(gateway, "Explain HTTP caching briefly.")
        request_id = response.headers["x-request-id"]

        posted = gateway.post("/v1/feedback", json={
            "request_id": request_id, "score": -1, "label": "complex",
            "comment": "needed more depth",
        })
        assert posted.status_code == 200

        record = gateway.get(f"/v1/history/{request_id}").json()
        assert record["feedback_score"] == -1
        assert record["feedback"][0]["label"] == "complex"

    def test_feedback_on_an_unknown_request_is_rejected(self, gateway):
        response = gateway.post("/v1/feedback",
                                json={"request_id": "nope", "score": 1})
        assert response.status_code == 404
