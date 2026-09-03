"""Shared test fixtures for AegisProxy test suite."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.cache import CacheResult, SemanticCache
from app.config import Settings
from app.main import app
from app.proxy import ProxyClient
from app.router import ModelRouter, RoutingDecision, Tier

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures" / "openai_responses"


@pytest.fixture
def fixture_dir() -> Path:
    """Return the path to the fixtures directory."""
    return FIXTURES_DIR


@pytest.fixture
def chat_completion_fixture() -> dict:
    """Load the non-streaming chat completion fixture."""
    return json.loads((FIXTURES_DIR / "chat_completion.json").read_text())


@pytest.fixture
def stream_chunks_fixture() -> list[dict]:
    """Load the streaming chat completion chunks fixture."""
    return json.loads((FIXTURES_DIR / "chat_completion_stream.json").read_text())


@pytest.fixture
def error_429_fixture() -> dict:
    """Load the 429 rate limit error fixture."""
    return json.loads((FIXTURES_DIR / "error_429.json").read_text())


@pytest.fixture
def test_settings() -> Settings:
    """Return test settings with dummy keys."""
    return Settings(
        openai_api_key="sk-test-key-123",
        anthropic_api_key="sk-ant-test-123",
        openai_base_url="https://api.openai.com/v1",
        log_level="DEBUG",
        similarity_threshold=0.92,
        cache_ttl_seconds=86400,
        preferred_provider="openai",
        enable_cache=False,   # never touch Redis in unit tests
    )


@pytest.fixture
def mock_proxy_client() -> AsyncMock:
    """Return a mocked ProxyClient."""
    client = AsyncMock(spec=ProxyClient)
    client.close = AsyncMock()
    return client


@pytest.fixture
def mock_cache() -> AsyncMock:
    """Return a mocked SemanticCache."""
    cache = AsyncMock(spec=SemanticCache)
    cache.close = AsyncMock()
    cache.lookup.return_value = CacheResult(hit=False)
    cache.store.return_value = "mock_cache_key"
    return cache


@pytest.fixture
def mock_router() -> MagicMock:
    """Return a mocked ModelRouter with a default routing decision."""
    router = MagicMock(spec=ModelRouter)
    router.route.return_value = RoutingDecision(
        tier=Tier.SIMPLE,
        model_requested="gpt-3.5-turbo",
        model_selected="gpt-3.5-turbo",
        reason="token_count:2<=200",
        token_count=2,
    )
    return router


@pytest.fixture
def mock_embedder() -> MagicMock:
    """Return a mocked Embedder with deterministic outputs."""
    embedder = MagicMock()
    embedder.dimension = 384
    embedder.embed.return_value = np.random.randn(384).astype(np.float32)
    embedder.content_hash.return_value = "test_hash_abc123"
    embedder.messages_to_text.return_value = "user: Hello!"
    return embedder


@pytest.fixture
def mock_redis() -> AsyncMock:
    """Return a mocked async Redis client."""
    redis = AsyncMock()
    redis.get = AsyncMock(return_value=None)
    redis.set = AsyncMock()
    redis.close = AsyncMock()
    return redis


# Everything the request path reads off app.state. Listed explicitly so the
# fixture can clear it: `app` is a module-level singleton, and any suite that
# runs it under a real lifespan (test_e2e, test_integration) leaves real
# objects behind - a live catalog, a real rate limiter, a populated breaker.
# Overriding only four attributes left the rest of that state in place, which
# is how these tests passed in isolation and failed in a full run.
_APP_STATE_KEYS = (
    "proxy_client", "settings", "cache", "router", "embedder", "vector_store",
    "catalog", "breaker", "budget_guard", "rate_limiter", "threshold_manager",
    "redis", "maintenance", "replica",
)


def _clear_app_state() -> None:
    """Remove every known attribute from the shared app's state.

    Starlette's ``State`` keeps its values in an internal ``_state`` dict, not
    in ``__dict__`` — popping from ``__dict__`` looks right and silently does
    nothing. ``delattr`` goes through ``State.__delattr__``, which is the only
    thing that actually clears it.
    """
    for key in _APP_STATE_KEYS:
        try:
            delattr(app.state, key)
        except (AttributeError, KeyError):
            pass


@pytest.fixture
def test_client(
    mock_proxy_client: AsyncMock, mock_cache: AsyncMock, mock_router: MagicMock,
    test_settings: Settings,
) -> TestClient:
    """A TestClient with mocked proxy, cache and router, and nothing else.

    State is cleared before and after, so these tests neither inherit real
    objects from a live-lifespan suite nor leak mocks into one.
    """
    _clear_app_state()

    app.state.proxy_client = mock_proxy_client
    app.state.settings = test_settings
    app.state.cache = mock_cache
    app.state.router = mock_router

    # The catalog is a process-global for cost lookups; a live suite may have
    # registered its own, which would silently reprice these assertions.
    from app import costs
    previous_catalog = costs._catalog
    costs.set_catalog(None)

    yield TestClient(app, raise_server_exceptions=False)

    costs.set_catalog(previous_catalog)
    _clear_app_state()


@pytest.fixture
def sample_request_body() -> dict:
    """A minimal valid chat completion request body."""
    return {
        "model": "gpt-3.5-turbo",
        "messages": [{"role": "user", "content": "Hello!"}],
    }


@pytest.fixture
def sample_streaming_request_body() -> dict:
    """A minimal valid streaming chat completion request body."""
    return {
        "model": "gpt-3.5-turbo",
        "messages": [{"role": "user", "content": "Hello!"}],
        "stream": True,
    }
