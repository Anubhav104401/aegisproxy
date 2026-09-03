"""FastAPI application entry point for AegisProxy.

Request pipeline for ``/v1/chat/completions``::

    authenticate -> rate limit -> budget check
        -> embed once (shared by router and cache)
        -> route (ML classifier + contextual bandit)
        -> compress context
        -> semantic cache lookup
             hit  -> return, record, credit the savings
             miss -> forward upstream (circuit-breaker aware)
                     -> cache, record, feed the bandit its reward
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import sys
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import structlog
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis

from app import costs, security, storage
from app import telemetry as tel
from app.adaptive import ThresholdManager, get_active_threshold
from app.api.admin import router as admin_router
from app.api.analytics import router as analytics_router
from app.api.control import router as control_router
from app.cache import SemanticCache
from app.catalog import ModelCatalog
from app.compressor import compress_context, count_tokens
from app.config import Settings, get_settings
from app.embedder import Embedder
from app.governance import BudgetGuard, CircuitBreaker, RateLimiter
from app.metrics import record_request, registry
from app.middleware import TelemetryMiddleware
from app.ml_router import IntelligentRouter
from app.models import ChatCompletionRequest, HealthResponse
from app.proxy import ProxyClient, UpstreamError
from app.vector_store import VectorStore

logger = structlog.get_logger()

APP_VERSION = "2.0.0"


def _configure_logging(settings: Settings) -> None:
    """Structured logs: JSON for production, coloured console for a terminal."""
    logging.basicConfig(
        format="%(message)s", stream=sys.stdout,
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
    )
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    processors.append(
        structlog.processors.JSONRenderer() if settings.log_json
        else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=processors,
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, settings.log_level.upper(), logging.INFO)
        ),
        cache_logger_on_first_use=True,
    )


# =========================================================================
#  Background maintenance
# =========================================================================


async def _maintenance_loop(application: FastAPI) -> None:
    """Periodic housekeeping: TTL sweep, index persist, threshold tuning.

    One task rather than three so the intervals stay coordinated and
    shutdown has a single thing to cancel.
    """
    settings: Settings = application.state.settings
    tick = 0
    while True:
        try:
            await asyncio.sleep(settings.cache_sweep_interval_seconds)
            tick += 1

            swept = await application.state.cache.sweep()
            if swept["pointers_removed"]:
                registry.inc("aegisproxy_cache_swept_total", swept["pointers_removed"])

            application.state.vector_store.persist()

            if settings.adaptive_threshold_enabled and (
                tick * settings.cache_sweep_interval_seconds
                >= settings.adaptive_threshold_interval_seconds
            ):
                tick = 0
                result = application.state.threshold_manager.evaluate(settings)
                registry.gauge("aegisproxy_similarity_threshold", result["threshold"])

            with contextlib.suppress(Exception):
                application.state.router.bandit.save(settings.router_bandit_path)

            registry.gauge("aegisproxy_vector_index_size",
                           application.state.vector_store.size)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - a failed sweep must not
            # kill the loop; log it and try again next interval.
            logger.warning("maintenance.iteration_failed", error=str(exc))


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    """Initialise and tear down every long-lived resource."""
    settings: Settings = get_settings()
    _configure_logging(settings)

    application.state.settings = settings
    migration_result = storage.init_storage()
    tel.init_db()

    # Hostname is the container id under Docker, which is exactly the
    # granularity we want to count replicas at.
    application.state.replica = storage.register_replica(
        os.environ.get("HOSTNAME") or socket.gethostname()
    )

    if settings.enable_otel:
        _init_otel(settings)

    catalog = ModelCatalog(settings.model_catalog_path, settings)
    costs.set_catalog(catalog)
    application.state.catalog = catalog

    breaker = CircuitBreaker(settings)
    application.state.breaker = breaker
    application.state.budget_guard = BudgetGuard(settings)

    proxy_client = ProxyClient(settings, catalog=catalog, breaker=breaker)
    application.state.proxy_client = proxy_client

    embedder = Embedder()
    application.state.embedder = embedder

    vector_store = VectorStore(
        dimension=embedder.dimension,
        index_path=settings.faiss_index_path,
        kind=settings.vector_index_kind,
        hnsw_threshold=settings.vector_hnsw_threshold,
        hnsw_m=settings.vector_hnsw_m,
        hnsw_ef_search=settings.vector_hnsw_ef_search,
    )
    application.state.vector_store = vector_store

    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    application.state.redis = redis_client

    rate_limiter = RateLimiter(redis_client)
    application.state.rate_limiter = rate_limiter

    application.state.cache = SemanticCache(
        embedder=embedder, vector_store=vector_store,
        redis=redis_client, settings=settings,
    )

    application.state.router = IntelligentRouter(
        settings,
        embedder=embedder,
        catalog=catalog,
        rules_path=settings.routing_rules_path,
        model_path=settings.router_model_path,
        bandit_path=settings.router_bandit_path,
        circuit_breaker=breaker,
    )

    application.state.threshold_manager = ThresholdManager(db_path=settings.sqlite_db_path)
    application.state.maintenance = asyncio.create_task(_maintenance_loop(application))

    logger.info(
        "aegisproxy.started",
        version=APP_VERSION,
        schema_version=migration_result.get("to_version"),
        migrations_applied=len(migration_result.get("applied", [])),
        replicas_sharing_state=len(application.state.replica.get("peers", [])),
        ml_router=application.state.router.classifier.is_ready,
        models_available=len(catalog.available_models()),
        vector_index=vector_store.kind,
        auth_required=settings.require_auth,
        test_mode=settings.test_mode,
    )

    yield

    application.state.maintenance.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await application.state.maintenance
    with contextlib.suppress(Exception):
        application.state.router.bandit.save(settings.router_bandit_path)
    await application.state.cache.close()
    await proxy_client.close()
    logger.info("aegisproxy.shutdown")


def _init_otel(settings: Settings) -> None:
    try:
        from opentelemetry import trace  # type: ignore[import-untyped]
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (  # type: ignore[import-untyped]
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import TracerProvider  # type: ignore[import-untyped]
        from opentelemetry.sdk.trace.export import (  # type: ignore[import-untyped]
            BatchSpanProcessor,
        )

        provider = TracerProvider()
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.otel_endpoint))
        )
        trace.set_tracer_provider(provider)

        import litellm

        if "otel" not in (litellm.callbacks or []):
            litellm.callbacks = list(litellm.callbacks or []) + ["otel"]
        logger.info("otel.initialized", endpoint=settings.otel_endpoint)
    except ImportError:
        logger.warning(
            "otel.sdk_not_installed",
            hint="pip install opentelemetry-sdk opentelemetry-exporter-otlp-proto-grpc",
        )


app = FastAPI(
    title="AegisProxy",
    description=(
        "Enterprise LLM gateway - ML-driven model routing, semantic caching, "
        "context compression, per-tenant governance and full-fidelity telemetry."
    ),
    version=APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(TelemetryMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Cache", "X-Cache-Kind", "X-Similarity", "X-Model-Tier",
        "X-Model-Selected", "X-Model-Served", "X-Request-ID", "X-Route-Source",
        "X-Route-Confidence", "X-Cost-USD", "X-Saved-USD", "X-Compressed",
        "X-Compression-Ratio", "X-Response-Time-Ms",
    ],
)

_dashboard_dir = Path(__file__).resolve().parent.parent / "docs" / "dashboard"
if _dashboard_dir.exists():
    app.mount("/dashboard", StaticFiles(directory=str(_dashboard_dir), html=True),
              name="dashboard")

async def read_guard(request: Request) -> None:
    """Gate observability data behind the admin key once one is configured.

    Applied to the analytics and admin routers, and to the read endpoints in
    the control router. The static console at /dashboard is deliberately
    NOT gated: it contains no secrets, and serving it lets the browser load
    the shell and prompt for a key rather than showing a bare 401 page.
    Everything it displays comes from these endpoints, which are gated.
    """
    settings = getattr(request.app.state, "settings", None) or get_settings()
    if not security.require_read(request.headers, settings):
        raise HTTPException(
            status_code=401,
            detail="Observability data requires the admin API key "
                   "(X-API-Key or Authorization: Bearer).",
        )


app.include_router(admin_router, dependencies=[Depends(read_guard)])
app.include_router(analytics_router, dependencies=[Depends(read_guard)])
app.include_router(control_router)


# =========================================================================
#  Health & metrics
# =========================================================================


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Liveness probe - intentionally dependency-free and always cheap."""
    return HealthResponse(version=APP_VERSION)


@app.get("/ready")
async def readiness(request: Request) -> JSONResponse:
    """Readiness probe - fails while a hard dependency is unavailable."""
    state = request.app.state
    checks = {
        "embedder": getattr(state, "embedder", None) is not None,
        "vector_store": getattr(state, "vector_store", None) is not None,
        "router": getattr(state, "router", None) is not None,
    }
    redis_client = getattr(state, "redis", None)
    if redis_client is not None:
        try:
            await redis_client.ping()
            checks["redis"] = True
        except Exception:  # noqa: BLE001
            checks["redis"] = False

    # Redis being down degrades caching but does not stop the proxy from
    # serving, so it is reported without failing the probe.
    hard_ok = all(v for k, v in checks.items() if k != "redis")
    return JSONResponse(
        status_code=200 if hard_ok else 503,
        content={"ready": hard_ok, "checks": checks, "version": APP_VERSION},
    )


@app.get("/metrics", response_class=PlainTextResponse)
async def metrics(request: Request) -> PlainTextResponse:
    """Prometheus exposition endpoint."""
    if not request.app.state.settings.metrics_enabled:
        return PlainTextResponse("metrics disabled\n", status_code=404)
    return PlainTextResponse(registry.render(), media_type="text/plain; version=0.0.4")


@app.get("/")
async def root() -> dict[str, Any]:
    return {
        "name": "AegisProxy",
        "version": APP_VERSION,
        "dashboard": "/dashboard",
        "docs": "/docs",
        "openai_compatible_endpoint": "/v1/chat/completions",
    }


# =========================================================================
#  Chat completions
# =========================================================================


def _error(status_code: int, message: str, error_type: str,
           headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": error_type,
                           "code": str(status_code)}},
        headers=headers or {},
    )


def _served_model(response_data: dict, routed: str, catalog) -> str:
    """Resolve the model that actually produced the response.

    Providers return a bare model id (``mistral-large-latest``); the catalog
    and the cost table are keyed by the prefixed form. Match it back so a
    failover is priced against the model that really ran.
    """
    reported = (response_data or {}).get("model")
    if not reported or not isinstance(reported, str):
        return routed
    if reported == routed:
        return routed
    if catalog is not None:
        if catalog.get(reported) is not None:
            return reported
        for spec in catalog.models.values():
            if spec.id.split("/")[-1] == reported:
                return spec.id
    # Unknown to the catalog: keep the provider prefix we routed to, since
    # that is still the right provider for attribution.
    prefix = routed.split("/")[0] if "/" in routed else ""
    return f"{prefix}/{reported}" if prefix else reported


def _estimate_request_tokens(body: ChatCompletionRequest) -> int:
    """Pre-flight token estimate for the TPM bucket.

    The true count is only known after the call, so this deliberately errs
    high: prompt characters at ~4 chars/token, plus the requested
    ``max_tokens`` (or a conservative default) for the completion. Charging
    too little here would let a burst of large requests slip past the limit
    entirely; charging slightly too much only delays the next request.
    """
    characters = 0
    for message in body.messages:
        content = message.content
        if isinstance(content, str):
            characters += len(content)
    prompt_tokens = characters // 4
    completion_tokens = body.max_tokens if body.max_tokens else 600
    return max(1, prompt_tokens + completion_tokens)


async def _reconcile_token_usage(limiter, tenant_id: str, tpm: int,
                                 estimated: int, actual: int) -> None:
    """Charge the TPM bucket the difference between estimate and reality.

    Only ever charges *more*: the bucket has no refund path, and giving
    tokens back on an over-estimate would let a client game the limit by
    declaring a huge ``max_tokens`` and then stopping early.
    """
    if limiter is None or tpm <= 0:
        return
    shortfall = actual - estimated
    if shortfall <= 0:
        return
    with contextlib.suppress(Exception):
        await limiter.check(tenant_id, tpm, cost=shortfall, scope="tpm")


def _extract_text(response_data: dict) -> str:
    try:
        return response_data["choices"][0]["message"].get("content") or ""
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(request: Request, body: ChatCompletionRequest):
    """OpenAI-compatible chat completions with routing, caching and governance."""
    state = request.app.state
    settings: Settings = state.settings
    proxy_client: ProxyClient = state.proxy_client
    cache: SemanticCache = state.cache
    smart_router = state.router

    embedder = getattr(state, "embedder", None)
    breaker = getattr(state, "breaker", None)
    limiter = getattr(state, "rate_limiter", None)
    budget_guard = getattr(state, "budget_guard", None)
    threshold_manager = getattr(state, "threshold_manager", None)
    catalog = getattr(state, "catalog", None)

    request_id = getattr(request.state, "request_id", None) or str(uuid.uuid4())
    started = time.perf_counter()

    # -- authentication ---------------------------------------------------
    principal = security.authenticate(request.headers, settings)
    if not principal.authenticated and settings.require_auth:
        registry.inc("aegisproxy_rejected_total", reason="unauthenticated")
        return _error(401, "A valid API key is required.", "authentication_error")

    # -- rate limiting ----------------------------------------------------
    # Two buckets. RPM is checked first because it is exact and cheap; TPM is
    # checked against an *estimate* of this request's size, since the real
    # token count is only known after the upstream call. The estimate is
    # reconciled below once the true usage is known, so a run of unusually
    # large requests still ends up correctly throttled - one request late,
    # which is the standard trade-off for pre-flight token limiting.
    if limiter is not None:
        rpm = principal.rpm_limit or settings.default_rpm_limit
        result = await limiter.check(principal.tenant_id, rpm, scope="rpm")
        if not result.allowed:
            registry.inc("aegisproxy_rejected_total", reason="rate_limited")
            return _error(
                429,
                f"Rate limit of {rpm} requests/minute exceeded for tenant "
                f"'{principal.tenant_id}'.",
                "rate_limit_error",
                headers=result.headers(),
            )

        tpm = principal.tpm_limit or settings.default_tpm_limit
        if tpm > 0:
            estimated_tokens = _estimate_request_tokens(body)
            token_result = await limiter.check(
                principal.tenant_id, tpm, cost=estimated_tokens, scope="tpm"
            )
            if not token_result.allowed:
                registry.inc("aegisproxy_rejected_total", reason="token_rate_limited")
                return _error(
                    429,
                    f"Token rate limit of {tpm} tokens/minute exceeded for tenant "
                    f"'{principal.tenant_id}' (this request needs ~{estimated_tokens}).",
                    "rate_limit_error",
                    headers=token_result.headers(),
                )

    # -- budget -----------------------------------------------------------
    budget = None
    if budget_guard is not None and settings.budget_enforcement:
        budget = budget_guard.status(principal.tenant)
        if budget.exceeded:
            registry.inc("aegisproxy_rejected_total", reason="budget_exceeded")
            return _error(
                402,
                f"{budget.period.capitalize()} budget exhausted for tenant "
                f"'{principal.tenant_id}'.",
                "budget_exceeded",
            )

    try:
        messages_dicts = [m.model_dump(exclude_none=True) for m in body.messages]

        # -- routing ------------------------------------------------------
        override_model = request.headers.get("x-aegisproxy-model-override")
        routing = _route(
            smart_router, body, messages_dicts, embedder,
            override_model=override_model,
            principal=principal,
            request_id=request_id,
        )
        tier = getattr(routing, "resolved_tier", routing.tier.value)
        embedding = getattr(routing, "embedding", None)

        # -- streaming ----------------------------------------------------
        if body.stream:
            return StreamingResponse(
                _stream_with_telemetry(
                    request, proxy_client, body, routing, principal, request_id, started
                ),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                    "X-Request-ID": request_id,
                    "X-Model-Tier": tier,
                    "X-Model-Selected": routing.model_selected,
                    "X-Route-Source": getattr(routing, "source", "rules"),
                },
            )

        # -- context compression ------------------------------------------
        no_compress = request.headers.get("x-aegisproxy-no-compress") == "true"
        compression_ratio = 1.0
        tokens_saved = 0
        compressed_messages = messages_dicts

        if not no_compress:
            tokens_before = count_tokens(messages_dicts, body.model)
            compressed_messages, compression_ratio = await compress_context(
                messages_dicts, body.model, proxy_client, settings
            )
            if compression_ratio < 1.0:
                tokens_saved = max(
                    0, tokens_before - count_tokens(compressed_messages, body.model)
                )
                body.messages = [
                    body.messages[0].__class__(**m) for m in compressed_messages
                ]

        # -- cache lookup --------------------------------------------------
        active_threshold = get_active_threshold(settings, threshold_manager)
        cache_result = await cache.lookup(
            body.model, compressed_messages,
            threshold=active_threshold,
            tenant_id=principal.tenant_id,
            embedding=embedding,
        )

        if cache_result.hit:
            return _serve_cache_hit(
                request, cache_result, routing, principal, request_id, started,
                tier=tier, compression_ratio=compression_ratio,
                tokens_saved=tokens_saved, compressed=not no_compress,
                catalog=catalog,
            )

        # -- upstream ------------------------------------------------------
        provider = routing.model_selected.split("/")[0] if "/" in routing.model_selected else "openai"
        upstream_started = time.perf_counter()
        try:
            response_data = await proxy_client.forward(
                body, model_override=routing.model_selected
            )
        except UpstreamError as exc:
            if breaker is not None:
                breaker.record_failure(provider, exc.detail)
            _record(
                request, request_id, routing, principal, started,
                tier=tier, cache_hit=False, status="error",
                status_code=exc.status_code, error_type="upstream_error",
                prompt_preview=security.safe_preview(
                    _last_user_message(messages_dicts), settings
                ),
                message_count=len(messages_dicts),
            )
            if hasattr(smart_router, "observe"):
                smart_router.observe(
                    request_id, success=False, cost_usd=0.0,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
            raise

        upstream_ms = (time.perf_counter() - upstream_started) * 1000
        if breaker is not None:
            breaker.record_success(provider, upstream_ms)

        usage = response_data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)

        # The model that actually answered may not be the one the router
        # picked: LiteLLM fails over across providers, and attributing the
        # spend to the *requested* model would silently misprice every
        # failover. The response's own `model` field is authoritative.
        served_model = _served_model(response_data, routing.model_selected, catalog)
        if served_model != routing.model_selected:
            logger.info(
                "upstream.failover",
                requested=routing.model_selected, served=served_model,
            )
            provider = served_model.split("/")[0] if "/" in served_model else provider

        cost = costs.estimate_cost(served_model, prompt_tokens, completion_tokens)
        baseline = (
            catalog.baseline_cost(prompt_tokens, completion_tokens) if catalog
            else costs.baseline_cost(prompt_tokens, completion_tokens)
        )
        saved = max(0.0, baseline - cost)

        prompt_preview = security.safe_preview(_last_user_message(messages_dicts), settings)
        response_preview = security.safe_preview(_extract_text(response_data), settings)

        # `A or B` on a NumPy array evaluates the array's truthiness and
        # raises; embeddings must be selected with an explicit None check.
        store_embedding = (
            cache_result.embedding if cache_result.embedding is not None else embedding
        )
        cache_key = await cache.store(
            body.model, compressed_messages, response_data,
            tenant_id=principal.tenant_id,
            embedding=store_embedding,
            prompt_preview=prompt_preview,
            response_preview=response_preview,
            cost_usd=cost,
            request_id=request_id,
        )

        if hasattr(smart_router, "observe"):
            smart_router.observe(
                request_id, success=True, cost_usd=cost, latency_ms=upstream_ms
            )
        if budget_guard is not None:
            budget_guard.invalidate(principal.tenant_id)

        # Settle the TPM bucket against what the request actually consumed.
        tpm_limit = principal.tpm_limit or settings.default_tpm_limit
        if tpm_limit > 0:
            await _reconcile_token_usage(
                limiter, principal.tenant_id, tpm_limit,
                _estimate_request_tokens(body), prompt_tokens + completion_tokens,
            )

        _record(
            request, request_id, routing, principal, started,
            tier=tier, cache_hit=False, status="success", status_code=200,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
            cost_usd=cost, baseline_cost_usd=baseline, saved_usd=saved,
            cache_key=cache_key, compressed=not no_compress,
            compression_ratio=compression_ratio, tokens_saved=tokens_saved,
            prompt_preview=prompt_preview, response_preview=response_preview,
            message_count=len(messages_dicts), provider=provider,
            served_model=served_model,
        )

        return JSONResponse(
            content=response_data,
            headers={
                "X-Cache": "MISS",
                "X-Request-ID": request_id,
                "X-Model-Tier": tier,
                # X-Model-Selected keeps its established meaning: what the
                # router chose. X-Model-Served says what actually answered,
                # which differs when LiteLLM fails over to another provider.
                "X-Model-Selected": routing.model_selected,
                "X-Model-Served": served_model,
                "X-Route-Source": getattr(routing, "source", "rules"),
                "X-Route-Confidence": f"{getattr(routing, 'confidence', 0.0):.3f}",
                "X-Cost-USD": f"{cost:.6f}",
                "X-Saved-USD": f"{saved:.6f}",
                "X-Compressed": str(not no_compress),
                "X-Compression-Ratio": str(compression_ratio),
            },
        )

    except UpstreamError as exc:
        logger.warning("upstream.error", status_code=exc.status_code, detail=exc.detail)
        registry.inc("aegisproxy_errors_total", kind="upstream")
        return _error(exc.status_code, exc.detail, "upstream_error",
                      headers={"X-Request-ID": request_id})


def _route(smart_router, body, messages_dicts, embedder, *, override_model,
           principal, request_id):
    """Call the router, tolerating the plain rule router used in tests."""
    try:
        return smart_router.route(
            body.model, messages_dicts,
            override_model=override_model,
            tenant=principal.tenant,
            request_id=request_id,
            needs_tools=bool(getattr(body, "tools", None)),
        )
    except TypeError:
        # A rule-only ModelRouter (or a test double) accepts the narrow
        # signature; fall back rather than failing the request.
        return smart_router.route(
            body.model, messages_dicts, override_model=override_model
        )


def _last_user_message(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str):
                return content
    return ""


def _serve_cache_hit(request, cache_result, routing, principal, request_id, started, *,
                     tier, compression_ratio, tokens_saved, compressed, catalog):
    """Return a cached response and credit the avoided spend."""
    pointer = cache_result.pointer or {}
    prompt_tokens = int(pointer.get("prompt_tokens") or 0)
    completion_tokens = int(pointer.get("completion_tokens") or 0)
    baseline = (
        catalog.baseline_cost(prompt_tokens, completion_tokens) if catalog
        else costs.baseline_cost(prompt_tokens, completion_tokens)
    )

    _record(
        request, request_id, routing, principal, started,
        tier=tier, cache_hit=True, status="success", status_code=200,
        prompt_tokens=0, completion_tokens=0,
        cost_usd=0.0, baseline_cost_usd=baseline, saved_usd=baseline,
        similarity=cache_result.similarity_score, cache_key=cache_result.cache_key,
        compressed=compressed, compression_ratio=compression_ratio,
        tokens_saved=tokens_saved,
        prompt_preview=pointer.get("prompt_preview", ""),
        response_preview=pointer.get("response_preview", ""),
        provider="cache",
    )

    return JSONResponse(
        content=cache_result.response,
        headers={
            "X-Cache": "HIT",
            "X-Cache-Kind": cache_result.match_kind,
            "X-Similarity": str(round(cache_result.similarity_score, 4)),
            "X-Request-ID": request_id,
            "X-Model-Tier": tier,
            "X-Model-Selected": routing.model_selected,
            "X-Route-Source": getattr(routing, "source", "rules"),
            "X-Cost-USD": "0.000000",
            "X-Saved-USD": f"{baseline:.6f}",
            "X-Compressed": str(compressed),
            "X-Compression-Ratio": str(compression_ratio),
        },
    )


def _record(request, request_id, routing, principal, started, *, tier, cache_hit,
            status, status_code, prompt_tokens=0, completion_tokens=0, cost_usd=0.0,
            baseline_cost_usd=0.0, saved_usd=0.0, similarity=None, cache_key=None,
            compressed=False, compression_ratio=1.0, tokens_saved=0,
            prompt_preview="", response_preview="", message_count=0,
            error_type=None, provider=None, streamed=False, ttft_ms=None,
            served_model=None) -> None:
    """Write the history row, the legacy request.state fields and the metrics."""
    latency_ms = (time.perf_counter() - started) * 1000
    # `model_used` is what answered, which after a failover is not what the
    # router chose. The routed model stays visible in `route_reason`.
    model_used = served_model or routing.model_selected
    provider = provider or (model_used.split("/")[0] if "/" in model_used else "openai")

    # Consumed by TelemetryMiddleware for the legacy telemetry table.
    request.state.model_requested = routing.model_requested
    request.state.model_used = model_used
    request.state.cache_hit = cache_hit
    request.state.similarity_score = similarity
    request.state.prompt_tokens = prompt_tokens
    request.state.completion_tokens = completion_tokens
    request.state.compressed = compressed
    request.state.compression_ratio = compression_ratio

    storage.record_history({
        "request_id": request_id,
        "timestamp": storage.utcnow(),
        "tenant_id": principal.tenant_id,
        "user_id": getattr(request.state, "user_id", None),
        "model_requested": routing.model_requested,
        "model_used": model_used,
        "routed_model": routing.model_selected,
        "provider": provider,
        "tier": tier,
        "category": getattr(routing, "category", "unknown"),
        "route_source": getattr(routing, "source", "rules"),
        "route_reason": (
            f"{routing.reason}|failover:{routing.model_selected}->{model_used}"
            if served_model and served_model != routing.model_selected
            else routing.reason
        ),
        "route_confidence": getattr(routing, "confidence", None),
        "route_latency_ms": getattr(routing, "decision_latency_ms", None),
        "escalated": getattr(routing, "escalated", False),
        "prompt_hash": storage.prompt_fingerprint(prompt_preview) if prompt_preview else None,
        "prompt_preview": prompt_preview,
        "response_preview": response_preview,
        "message_count": message_count,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cost_usd": cost_usd,
        "baseline_cost_usd": baseline_cost_usd,
        "saved_usd": saved_usd,
        "latency_ms": round(latency_ms, 2),
        "ttft_ms": ttft_ms,
        "streamed": streamed,
        "cache_hit": cache_hit,
        "cache_key": cache_key,
        "similarity_score": similarity,
        "compressed": compressed,
        "compression_ratio": compression_ratio,
        "tokens_saved": tokens_saved,
        "status": status,
        "status_code": status_code,
        "error_type": error_type,
    })

    record_request(
        tier=tier, model=model_used, provider=provider, cache_hit=cache_hit,
        status=status, latency_ms=latency_ms,
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        cost_usd=cost_usd, saved_usd=saved_usd,
    )


async def _stream_with_telemetry(request, proxy_client, body, routing, principal,
                                 request_id, started) -> AsyncGenerator[str, None]:
    """Proxy an SSE stream while still measuring it.

    Streaming used to bypass telemetry entirely, which meant streamed
    traffic was invisible in every cost and latency figure. Here the
    generator accumulates usage as chunks pass through and writes the
    history row once the stream closes - including on client disconnect,
    where the tokens were still billed by the provider.
    """
    state = request.app.state
    settings = state.settings
    catalog = getattr(state, "catalog", None)
    breaker = getattr(state, "breaker", None)
    smart_router = state.router

    tier = getattr(routing, "resolved_tier", routing.tier.value)
    provider = (
        routing.model_selected.split("/")[0] if "/" in routing.model_selected else "openai"
    )

    prompt_tokens = completion_tokens = 0
    ttft_ms: float | None = None
    chunks = 0
    text_parts: list[str] = []
    status, status_code, error_type = "success", 200, None

    try:
        async for chunk in proxy_client.forward_stream(
            body, model_override=routing.model_selected
        ):
            if ttft_ms is None:
                ttft_ms = (time.perf_counter() - started) * 1000
            chunks += 1

            # Providers attach a usage block to the final chunk; parse
            # cheaply and never let a malformed chunk break the stream.
            if chunks % 1 == 0 and '"usage"' in chunk:
                payload = chunk[6:].strip() if chunk.startswith("data: ") else chunk.strip()
                if payload and payload != "[DONE]":
                    try:
                        parsed = json.loads(payload)
                        usage = parsed.get("usage") or {}
                        prompt_tokens = int(usage.get("prompt_tokens") or prompt_tokens)
                        completion_tokens = int(
                            usage.get("completion_tokens") or completion_tokens
                        )
                    except (ValueError, TypeError):
                        pass
            if len(text_parts) < 40 and '"content"' in chunk:
                text_parts.append(chunk)

            yield chunk

        if breaker is not None:
            breaker.record_success(provider, (time.perf_counter() - started) * 1000)

    except UpstreamError as exc:
        status, status_code, error_type = "error", exc.status_code, "upstream_error"
        if breaker is not None:
            breaker.record_failure(provider, exc.detail)
        yield f"data: {json.dumps({'error': {'message': exc.detail, 'type': 'upstream_error'}})}\n\n"
        yield "data: [DONE]\n\n"
    except asyncio.CancelledError:
        # The client hung up. The upstream call still happened, so record it.
        status, error_type = "cancelled", "client_disconnected"
        raise
    finally:
        if completion_tokens == 0 and chunks:
            # No usage block: estimate from chunk count so streamed traffic
            # still contributes a defensible (clearly approximate) number.
            completion_tokens = chunks
        cost = costs.estimate_cost(routing.model_selected, prompt_tokens, completion_tokens)
        baseline = (
            catalog.baseline_cost(prompt_tokens, completion_tokens) if catalog
            else costs.baseline_cost(prompt_tokens, completion_tokens)
        )
        if hasattr(smart_router, "observe"):
            with contextlib.suppress(Exception):
                smart_router.observe(
                    request_id, success=(status == "success"), cost_usd=cost,
                    latency_ms=(time.perf_counter() - started) * 1000,
                )
        with contextlib.suppress(Exception):
            _record(
                request, request_id, routing, principal, started,
                tier=tier, cache_hit=False, status=status, status_code=status_code,
                prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                cost_usd=cost, baseline_cost_usd=baseline,
                saved_usd=max(0.0, baseline - cost),
                prompt_preview=security.safe_preview(
                    _last_user_message([m.model_dump() for m in body.messages]), settings
                ),
                message_count=len(body.messages), provider=provider,
                streamed=True, ttft_ms=ttft_ms, error_type=error_type,
            )


# =========================================================================
#  Legacy telemetry / threshold / cache endpoints (unchanged contracts)
# =========================================================================


@app.get("/v1/telemetry", dependencies=[Depends(read_guard)])
async def get_telemetry(limit: int = 50, offset: int = 0):
    return {"records": tel.get_records(limit, offset), "limit": limit, "offset": offset}


@app.get("/v1/telemetry/summary", dependencies=[Depends(read_guard)])
async def get_telemetry_summary():
    return tel.get_summary()


@app.get("/v1/threshold")
async def get_threshold(request: Request):
    """Current adaptive similarity threshold."""
    return request.app.state.threshold_manager.get_info(request.app.state.settings)


@app.post("/v1/threshold/evaluate")
async def evaluate_threshold(request: Request):
    """Force an adaptive threshold evaluation."""
    return request.app.state.threshold_manager.evaluate(request.app.state.settings)


@app.get("/v1/cache/stats")
async def cache_stats(request: Request):
    settings: Settings = request.app.state.settings
    stats = await request.app.state.cache.stats()
    stats["similarity_threshold"] = get_active_threshold(
        settings, getattr(request.app.state, "threshold_manager", None)
    )
    return stats


@app.delete("/v1/cache")
async def flush_cache(request: Request):
    if not security.require_admin(request.headers, request.app.state.settings):
        return _error(401, "admin credentials required", "authentication_error")
    result = await request.app.state.cache.flush()
    return {"status": "ok", **result}


@app.delete("/v1/cache/{key:path}")
async def invalidate_cache_key(key: str, request: Request):
    if not security.require_admin(request.headers, request.app.state.settings):
        return _error(401, "admin credentials required", "authentication_error")
    removed = await request.app.state.cache.invalidate(key)
    return {"status": "ok", "key": key, "removed": removed}
