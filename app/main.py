"""FastAPI application entry point for AegisProxy."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from app import telemetry as tel
from app.adaptive import ThresholdManager, get_active_threshold
from app.api.admin import router as admin_router
from app.cache import SemanticCache
from app.compressor import compress_context
from app.config import Settings, get_settings
from app.embedder import Embedder
from app.middleware import TelemetryMiddleware
from app.models import ChatCompletionRequest, HealthResponse
from app.proxy import ProxyClient, UpstreamError
from app.router import ModelRouter
from app.vector_store import VectorStore

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    """Manage application lifecycle — initialize and teardown resources."""
    settings: Settings = get_settings()

    # --- OpenTelemetry (opt-in) ---
    if settings.enable_otel:
        try:
            from opentelemetry import trace  # type: ignore[import-untyped]
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (  # type: ignore[import-untyped]
                OTLPSpanExporter,
            )
            from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-untyped]
            from opentelemetry.sdk.trace.export import BatchSpanProcessor  # type: ignore[import-untyped]

            _provider = TracerProvider()
            _provider.add_span_processor(
                BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint))
            )
            trace.set_tracer_provider(_provider)
            import litellm as _litellm
            if "otel" not in (_litellm.callbacks or []):
                _litellm.callbacks = list(_litellm.callbacks or []) + ["otel"]
            logger.info("otel.initialized", endpoint=settings.otel_endpoint)
        except ImportError:
            logger.warning(
                "otel.sdk_not_installed",
                hint="pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-grpc",
            )

    # --- Proxy client ---
    proxy_client = ProxyClient(settings)
    application.state.proxy_client = proxy_client
    application.state.settings = settings

    # --- Embedding model ---
    embedder = Embedder()
    application.state.embedder = embedder

    # --- Vector store (FAISS) ---
    vector_store = VectorStore(
        dimension=embedder.dimension,
        index_path=settings.faiss_index_path,
    )
    application.state.vector_store = vector_store

    # --- Redis ---
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    application.state.redis = redis_client

    # --- Semantic cache ---
    cache = SemanticCache(
        embedder=embedder,
        vector_store=vector_store,
        redis=redis_client,
        settings=settings,
    )
    application.state.cache = cache

    # --- Model router (with test_mode support) ---
    router = ModelRouter(
        config_path="config/routing_rules.yaml",
        preferred_provider=settings.preferred_provider,
        test_mode=settings.test_mode,
        simple_model=settings.simple_model,
        complex_model=settings.complex_model,
    )
    application.state.router = router

    # --- Telemetry DB ---
    tel.init_db()

    # --- Adaptive threshold manager ---
    threshold_manager = ThresholdManager(db_path=settings.sqlite_db_path)
    application.state.threshold_manager = threshold_manager

    logger.info("aegisproxy.started", version="1.0.0", log_level=settings.log_level, test_mode=settings.test_mode)
    yield

    # --- Shutdown ---
    await cache.close()
    await proxy_client.close()
    logger.info("aegisproxy.shutdown")


app = FastAPI(
    title="AegisProxy",
    description="Proxy middleware for LLM-powered apps — semantic caching, smart model routing, context compression.",
    version="1.0.0",
    lifespan=lifespan,
)

# ─── Middleware (order matters: first added = outermost) ─────────────────
# TelemetryMiddleware MUST be registered to write per-request telemetry.
app.add_middleware(TelemetryMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ─── Mount static dashboard at /dashboard ────────────────────────────────
_dashboard_dir = Path(__file__).resolve().parent.parent / "docs" / "dashboard"
if _dashboard_dir.exists():
    app.mount("/dashboard", StaticFiles(directory=str(_dashboard_dir), html=True), name="dashboard")

# ─── Admin router (cost reporting, request log) ──────────────────────────
app.include_router(admin_router)


# ───────────────────────── Health Check ──────────────────────────────────


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Simple health check endpoint."""
    return HealthResponse()


# ─────────────────── Chat Completions Endpoint ───────────────────────────


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(request: Request, body: ChatCompletionRequest):
    """OpenAI-compatible chat completions endpoint.

    Pipeline:
      1. Route model (classify complexity → select tier)
      2. Compress context if conversation is long
      3. Check semantic cache for a similar prompt
      4. On cache hit → return cached response immediately
      5. On cache miss → forward to upstream, cache the result
    Streaming requests bypass cache and compression.
    """
    proxy_client: ProxyClient = request.app.state.proxy_client
    cache: SemanticCache = request.app.state.cache
    router: ModelRouter = request.app.state.router
    settings: Settings = request.app.state.settings
    threshold_manager: ThresholdManager | None = getattr(request.app.state, "threshold_manager", None)

    try:
        messages_dicts = [m.model_dump(exclude_none=True) for m in body.messages]

        # --- Model routing ---
        override_model = request.headers.get("x-aegisproxy-model-override")
        routing = router.route(body.model, messages_dicts, override_model=override_model)

        # Streaming bypasses cache and compression
        if body.stream:
            return StreamingResponse(
                proxy_client.forward_stream(body, model_override=routing.model_selected),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                    "X-Model-Tier": routing.tier.value,
                    "X-Model-Selected": routing.model_selected,
                },
            )

        # --- Context compression ---
        no_compress = request.headers.get("x-aegisproxy-no-compress") == "true"
        compression_ratio = 1.0
        compressed_messages = messages_dicts

        if not no_compress:
            compressed_messages, compression_ratio = await compress_context(
                messages_dicts,
                body.model,
                proxy_client,
                request.app.state.settings,
            )
            # Update body.messages so forward() sends compressed messages upstream
            body.messages = [
                body.messages[0].__class__(**m) for m in compressed_messages
            ]

        # --- Semantic cache lookup (use adaptive threshold) ---
        active_threshold = get_active_threshold(settings, threshold_manager)
        cache_result = await cache.lookup(body.model, compressed_messages, threshold=active_threshold)

        if cache_result.hit:
            # --- Telemetry: cache hit ---
            request.state.model_requested = body.model
            request.state.model_used = routing.model_selected
            request.state.cache_hit = True
            request.state.similarity_score = cache_result.similarity_score
            request.state.prompt_tokens = 0
            request.state.completion_tokens = 0
            request.state.compressed = not no_compress
            request.state.compression_ratio = compression_ratio

            return JSONResponse(
                content=cache_result.response,
                headers={
                    "X-Cache": "HIT",
                    "X-Similarity": str(cache_result.similarity_score),
                    "X-Model-Tier": routing.tier.value,
                    "X-Model-Selected": routing.model_selected,
                    "X-Compressed": str(not no_compress),
                    "X-Compression-Ratio": str(compression_ratio),
                },
            )

        # --- Cache miss: forward upstream with routed model ---
        response_data = await proxy_client.forward(body, model_override=routing.model_selected)

        # Store in cache
        await cache.store(body.model, compressed_messages, response_data)

        # --- Telemetry: cache miss ---
        usage = response_data.get("usage") or {}
        request.state.model_requested = body.model
        request.state.model_used = routing.model_selected
        request.state.cache_hit = False
        request.state.similarity_score = None
        request.state.prompt_tokens = usage.get("prompt_tokens", 0)
        request.state.completion_tokens = usage.get("completion_tokens", 0)
        request.state.compressed = not no_compress
        request.state.compression_ratio = compression_ratio

        return JSONResponse(
            content=response_data,
            headers={
                "X-Cache": "MISS",
                "X-Model-Tier": routing.tier.value,
                "X-Model-Selected": routing.model_selected,
                "X-Compressed": str(not no_compress),
                "X-Compression-Ratio": str(compression_ratio),
            },
        )

    except UpstreamError as exc:
        logger.warning("upstream.error", status_code=exc.status_code, detail=exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "message": exc.detail,
                    "type": "upstream_error",
                    "code": str(exc.status_code),
                }
            },
        )


# ─────────────────── Telemetry Endpoints ─────────────────────────────────


@app.get("/v1/telemetry")
async def get_telemetry(limit: int = 50, offset: int = 0):
    return {"records": tel.get_records(limit, offset), "limit": limit, "offset": offset}


@app.get("/v1/telemetry/summary")
async def get_telemetry_summary():
    return tel.get_summary()


# ────────────────── Adaptive Threshold Endpoints ─────────────────────────


@app.get("/v1/threshold")
async def get_threshold(request: Request):
    """Return the current adaptive threshold info."""
    settings: Settings = request.app.state.settings
    manager: ThresholdManager = request.app.state.threshold_manager
    return manager.get_info(settings)


@app.post("/v1/threshold/evaluate")
async def evaluate_threshold(request: Request):
    """Manually trigger an adaptive threshold evaluation."""
    settings: Settings = request.app.state.settings
    manager: ThresholdManager = request.app.state.threshold_manager
    result = manager.evaluate(settings)
    return result


# ─────────────────── Cache Invalidation Endpoints ────────────────────────


@app.get("/v1/cache/stats")
async def cache_stats(request: Request):
    """Return cache statistics."""
    settings: Settings = request.app.state.settings
    cache: SemanticCache = request.app.state.cache
    threshold_manager: ThresholdManager | None = getattr(request.app.state, "threshold_manager", None)
    stats = await cache.stats()
    stats["similarity_threshold"] = get_active_threshold(settings, threshold_manager)
    return stats


@app.delete("/v1/cache")
async def flush_cache(request: Request):
    """Flush the entire semantic cache."""
    cache: SemanticCache = request.app.state.cache
    result = await cache.flush()
    return {"status": "ok", **result}


@app.delete("/v1/cache/{key}")
async def invalidate_cache_key(key: str, request: Request):
    """Invalidate a specific cache entry by key."""
    cache: SemanticCache = request.app.state.cache
    removed = await cache.invalidate(key)
    return {"status": "ok", "key": key, "removed": removed}
