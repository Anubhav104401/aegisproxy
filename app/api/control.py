"""Control plane - the write side of the API.

Feedback, history search, cache and pointer management, tenant
provisioning, router introspection and retraining.

Everything that mutates state is guarded by
:func:`app.security.require_admin`.  With no ``ADMIN_API_KEY`` set the
guard passes - single-user local mode stays frictionless - and the
``/v1/control/status`` response says so explicitly, so an unlocked
deployment is visible rather than silent.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app import security, storage
from app.metrics import registry

logger = structlog.get_logger()

router = APIRouter(prefix="/v1", tags=["control"])


def _guard(request: Request) -> None:
    """Write gate."""
    if not security.require_admin(request.headers, request.app.state.settings):
        raise HTTPException(status_code=401, detail="admin credentials required")


async def _read_guard(request: Request) -> None:
    """Read gate - history carries redacted prompt and response text."""
    if not security.require_read(request.headers, request.app.state.settings):
        raise HTTPException(
            status_code=401,
            detail="Request history requires the admin API key "
                   "(X-API-Key or Authorization: Bearer).",
        )


# =========================================================================
#  Feedback
# =========================================================================


class FeedbackIn(BaseModel):
    request_id: str
    score: float = Field(ge=-1.0, le=1.0, description="-1 bad … +1 good")
    label: str | None = Field(
        default=None, description="corrected tier: 'simple' or 'complex'"
    )
    comment: str | None = None


@router.post("/feedback")
async def submit_feedback(request: Request, body: FeedbackIn) -> dict[str, Any]:
    """Record a quality signal and feed it straight back into the router.

    This is the loop that makes the system improve with use: the score
    updates the bandit's estimate for the model that served the request,
    and an accompanying ``label`` becomes a gold training row for the next
    retrain.
    """
    record = storage.get_history_record(body.request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown request_id")

    storage.record_feedback(body.request_id, body.score, body.label, body.comment)

    smart_router = getattr(request.app.state, "router", None)
    if smart_router is not None and hasattr(smart_router, "apply_feedback"):
        try:
            smart_router.apply_feedback(body.request_id, body.score)
        except Exception as exc:  # noqa: BLE001
            logger.warning("feedback.router_update_failed", error=str(exc))

    registry.inc("aegisproxy_feedback_total",
                 sentiment="positive" if body.score >= 0 else "negative")
    return {"status": "ok", "request_id": body.request_id, "score": body.score}


# =========================================================================
#  History
# =========================================================================


@router.get("/history", dependencies=[Depends(_read_guard)])
async def history(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    tenant_id: str | None = None,
    model: str | None = None,
    tier: str | None = None,
    category: str | None = None,
    status: str | None = None,
    cache_hit: bool | None = None,
    search: str | None = None,
    start: str | None = None,
    end: str | None = None,
    order: str = Query("desc", pattern="^(asc|desc)$"),
) -> dict[str, Any]:
    """Filtered, paginated request history."""
    return storage.get_history(
        limit=limit, offset=offset, tenant_id=tenant_id, model=model, tier=tier,
        category=category, status=status, cache_hit=cache_hit, search=search,
        start=start, end=end, order=order,
    )


@router.get("/history/{request_id}", dependencies=[Depends(_read_guard)])
async def history_detail(request_id: str) -> dict[str, Any]:
    record = storage.get_history_record(request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="unknown request_id")
    events = storage.query(
        "SELECT * FROM router_events WHERE request_id = ? ORDER BY id DESC", (request_id,)
    )
    record["router_events"] = events
    return record


@router.get("/history.csv", response_class=PlainTextResponse,
            dependencies=[Depends(_read_guard)])
async def history_csv(
    limit: int = Query(1000, ge=1, le=50000),
    start: str | None = None,
    end: str | None = None,
) -> PlainTextResponse:
    """CSV export for finance and offline analysis."""
    import csv
    import io

    page = storage.get_history(limit=limit, start=start, end=end)
    records = page["records"]
    columns = [
        "request_id", "timestamp", "tenant_id", "model_requested", "model_used",
        "provider", "tier", "category", "route_source", "route_confidence",
        "cache_hit", "similarity_score", "prompt_tokens", "completion_tokens",
        "cost_usd", "baseline_cost_usd", "saved_usd", "latency_ms", "status",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(records)
    return PlainTextResponse(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="aegisproxy-history.csv"'},
    )


@router.delete("/history")
async def purge_history(
    request: Request, older_than_days: int = Query(90, ge=1)
) -> dict[str, Any]:
    _guard(request)
    removed = storage.purge_history(older_than_days)
    return {"status": "ok", "rows_removed": removed, "older_than_days": older_than_days}


# =========================================================================
#  Cache & pointers
# =========================================================================


@router.post("/cache/sweep")
async def sweep_cache(request: Request) -> dict[str, Any]:
    """Reclaim vectors whose Redis payload has expired."""
    _guard(request)
    result = await request.app.state.cache.sweep()
    return {"status": "ok", **result}


@router.post("/cache/persist")
async def persist_index(request: Request) -> dict[str, Any]:
    _guard(request)
    request.app.state.vector_store.persist()
    return {"status": "ok", "index": request.app.state.vector_store.info()}


@router.delete("/pointers/{cache_key:path}")
async def delete_pointer(request: Request, cache_key: str) -> dict[str, Any]:
    _guard(request)
    removed = await request.app.state.cache.invalidate(cache_key)
    return {"status": "ok", "cache_key": cache_key, "removed": removed}


# =========================================================================
#  Router
# =========================================================================


class ExplainIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=32000)


@router.post("/router/explain")
async def explain(request: Request, body: ExplainIn) -> dict[str, Any]:
    """Dry-run the router on a prompt without calling any provider.

    The dashboard's routing playground uses this: paste a prompt, see the
    tier, the category, the calibrated confidence, the nearest labelled
    training examples, the structural features that moved the decision,
    and the projected cost - with nothing billed.
    """
    smart_router = request.app.state.router
    if not hasattr(smart_router, "explain"):
        raise HTTPException(status_code=503, detail="intelligent router not active")
    return smart_router.explain(body.prompt)


@router.get("/router/info")
async def router_info(request: Request) -> dict[str, Any]:
    smart_router = request.app.state.router
    return smart_router.info() if hasattr(smart_router, "info") else {"mode": "rules"}


@router.post("/router/reload")
async def reload_router(request: Request) -> dict[str, Any]:
    """Hot-reload the catalog and any newly trained model artifact."""
    _guard(request)
    smart_router = request.app.state.router
    if not hasattr(smart_router, "reload"):
        raise HTTPException(status_code=503, detail="intelligent router not active")
    info = smart_router.reload()
    request.app.state.catalog = smart_router.catalog
    return {"status": "ok", "router": info}


@router.post("/router/train")
async def train_router(
    request: Request,
    with_feedback: bool = Query(True, description="include human corrections"),
    epochs: int = Query(400, ge=20, le=2000),
) -> dict[str, Any]:
    """Retrain the classifier from the labelled set plus collected feedback.

    Training runs in a worker thread so the event loop keeps serving; the
    router hot-reloads the new artifact when it finishes.
    """
    _guard(request)
    settings = request.app.state.settings

    def _run() -> dict[str, Any]:
        from app.ml.train import train

        return train(
            model_path=settings.router_model_path,
            metrics_path=settings.router_metrics_path,
            with_feedback=with_feedback,
            epochs=epochs,
            verbose=False,
        )

    try:
        metrics = await asyncio.to_thread(_run)
    except SystemExit as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("router.train_failed")
        raise HTTPException(status_code=500, detail=f"training failed: {exc}") from exc

    request.app.state.router.reload()
    return {"status": "ok", "metrics": metrics}


@router.post("/breaker/reset")
async def reset_breaker(request: Request, provider: str | None = None) -> dict[str, Any]:
    _guard(request)
    breaker = request.app.state.breaker
    breaker.reset(provider)
    return {"status": "ok", "providers": breaker.snapshot()}


# =========================================================================
#  Tenants
# =========================================================================


class TenantIn(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    plan: str = "standard"
    daily_budget_usd: float = 0.0
    monthly_budget_usd: float = 0.0
    rpm_limit: int = 0
    tpm_limit: int = 0
    allowed_models: list[str] | None = None
    issue_key: bool = True


@router.post("/tenants")
async def create_tenant(request: Request, body: TenantIn) -> dict[str, Any]:
    """Provision a tenant.  The API key is returned once and never again."""
    _guard(request)
    api_key = security.generate_key() if body.issue_key else None
    storage.upsert_tenant({
        "tenant_id": body.tenant_id,
        "name": body.name,
        "plan": body.plan,
        "api_key_hash": security.hash_key(api_key) if api_key else None,
        "daily_budget_usd": body.daily_budget_usd,
        "monthly_budget_usd": body.monthly_budget_usd,
        "rpm_limit": body.rpm_limit,
        "tpm_limit": body.tpm_limit,
        "allowed_models": body.allowed_models,
        "enabled": 1,
    })
    request.app.state.budget_guard.invalidate(body.tenant_id)
    return {
        "status": "ok",
        "tenant_id": body.tenant_id,
        "api_key": api_key,
        "note": "Store this key now - only its hash is retained.",
    }


@router.delete("/tenants/{tenant_id}")
async def delete_tenant(request: Request, tenant_id: str) -> dict[str, Any]:
    _guard(request)
    if tenant_id == "default":
        raise HTTPException(status_code=400, detail="the default tenant cannot be deleted")
    removed = storage.delete_tenant(tenant_id)
    if not removed:
        raise HTTPException(status_code=404, detail="unknown tenant")
    return {"status": "ok", "tenant_id": tenant_id}


@router.post("/tenants/{tenant_id}/rotate-key")
async def rotate_key(request: Request, tenant_id: str) -> dict[str, Any]:
    _guard(request)
    tenant = storage.get_tenant(tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="unknown tenant")
    api_key = security.generate_key()
    storage.upsert_tenant({
        "tenant_id": tenant_id,
        "name": tenant["name"],
        "api_key_hash": security.hash_key(api_key),
    })
    return {"status": "ok", "tenant_id": tenant_id, "api_key": api_key}


# =========================================================================
#  Runtime configuration
# =========================================================================

# Only knobs that are safe to change without a restart. Everything else
# (credentials, paths, ports) stays in the environment where it belongs.
_MUTABLE_SETTINGS = {
    "similarity_threshold": float,
    "cache_ttl_seconds": int,
    "compress_threshold": int,
    "compress_keep_recent": int,
    "router_ml_enabled": bool,
    "router_bandit_enabled": bool,
    "router_bandit_alpha": float,
    "adaptive_threshold_enabled": bool,
    "budget_enforcement": bool,
    "breaker_enabled": bool,
    "redact_pii": bool,
    "store_prompt_previews": bool,
    "test_mode": bool,
}


@router.get("/config")
async def get_config(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "mutable": {name: getattr(settings, name) for name in _MUTABLE_SETTINGS},
        "readonly": {
            "preferred_provider": settings.preferred_provider,
            "vector_index_kind": settings.vector_index_kind,
            "require_auth": settings.require_auth,
            "admin_key_set": bool(settings.admin_api_key),
            "metrics_enabled": settings.metrics_enabled,
            "history_retention_days": settings.history_retention_days,
            "model_catalog_path": settings.model_catalog_path,
        },
        "providers_configured": [
            name.replace("_api_key", "")
            for name in (
                "openai_api_key", "anthropic_api_key", "gemini_api_key",
                "groq_api_key", "mistral_api_key", "cohere_api_key", "xai_api_key",
            )
            if getattr(settings, name)
        ],
    }


@router.patch("/config")
async def update_config(
    request: Request, updates: dict[str, Any] = Body(...)
) -> dict[str, Any]:
    """Change a runtime setting without a restart."""
    _guard(request)
    settings = request.app.state.settings
    applied: dict[str, Any] = {}
    rejected: dict[str, str] = {}

    for name, value in updates.items():
        caster = _MUTABLE_SETTINGS.get(name)
        if caster is None:
            rejected[name] = "not a runtime-mutable setting"
            continue
        try:
            if caster is bool:
                cast = value if isinstance(value, bool) else str(value).lower() in (
                    "1", "true", "yes", "on"
                )
            else:
                cast = caster(value)
        except (TypeError, ValueError) as exc:
            rejected[name] = f"invalid value: {exc}"
            continue
        setattr(settings, name, cast)
        applied[name] = cast

    if "router_bandit_alpha" in applied:
        request.app.state.router.bandit.alpha = applied["router_bandit_alpha"]

    logger.info("config.updated", applied=applied, rejected=rejected)
    return {"status": "ok", "applied": applied, "rejected": rejected}


@router.get("/control/status")
async def control_status(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    return {
        "version": request.app.version,
        "schema_version": storage.SCHEMA_VERSION,
        "auth": {
            "admin_key_set": bool(settings.admin_api_key),
            "require_auth": settings.require_auth,
            "control_plane_open": not bool(settings.admin_api_key),
            "warning": (
                None if settings.admin_api_key
                else "ADMIN_API_KEY is unset - the control plane accepts unauthenticated "
                     "writes. Set it before exposing this deployment."
            ),
        },
        "tables": storage.table_counts(),
    }


__all__ = ["router"]
