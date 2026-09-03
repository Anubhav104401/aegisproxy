"""Analytics API - every number the dashboard renders.

One router, one shape: each endpoint answers a whole dashboard panel in a
single round trip, so the UI never fans out into a dozen requests and
never does arithmetic the database can do better.

All aggregation runs over the ``history`` table, which holds cache hits
and upstream calls alike.  That is deliberate: a cache hit is a served
request, and any "requests" or "hit rate" figure that silently excludes
them is wrong in the direction that flatters the product.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request

from app import storage
from app.metrics import registry

router = APIRouter(prefix="/v1/analytics", tags=["analytics"])

# Range token -> (timedelta, sqlite strftime bucket, human label).
# Endpoints expose this as the query parameter `range` but bind it to a
# parameter named `window`: `range` would shadow the builtin inside the
# function body, which is a silent, easy mistake to reintroduce.
_RANGES: dict[str, tuple[timedelta | None, str, str]] = {
    "1h":  (timedelta(hours=1),   "%Y-%m-%dT%H:%M", "minute"),
    "6h":  (timedelta(hours=6),   "%Y-%m-%dT%H:00", "hour"),
    "24h": (timedelta(hours=24),  "%Y-%m-%dT%H:00", "hour"),
    "7d":  (timedelta(days=7),    "%Y-%m-%d",       "day"),
    "30d": (timedelta(days=30),   "%Y-%m-%d",       "day"),
    "90d": (timedelta(days=90),   "%Y-%m-%d",       "day"),
    "all": (None,                 "%Y-%m-%d",       "day"),
}


def _window(range_key: str) -> tuple[str | None, str, str]:
    delta, bucket, label = _RANGES.get(range_key, _RANGES["24h"])
    if delta is None:
        return None, bucket, label
    return (datetime.now(timezone.utc) - delta).isoformat(), bucket, label


def _scope(start: str | None, tenant_id: str | None) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if start:
        clauses.append("timestamp >= ?")
        params.append(start)
    if tenant_id:
        clauses.append("tenant_id = ?")
        params.append(tenant_id)
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def _pct_change(current: float, previous: float) -> float | None:
    """Percentage change, or None when there is no baseline to compare to."""
    if previous == 0:
        return None
    return round((current - previous) / abs(previous) * 100, 1)


# =========================================================================
#  Overview
# =========================================================================


@router.get("/overview")
async def overview(
    request: Request,
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Headline KPIs with period-over-period deltas."""
    start, _, _ = _window(window)
    clause, params = _scope(start, tenant_id)

    totals = storage.query(
        f"""SELECT COUNT(*)                                        AS total_requests,
                   COALESCE(SUM(cache_hit), 0)                     AS cache_hits,
                   COALESCE(SUM(prompt_tokens), 0)                 AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0)             AS completion_tokens,
                   COALESCE(SUM(cost_usd), 0)                      AS cost_usd,
                   COALESCE(SUM(baseline_cost_usd), 0)             AS baseline_cost_usd,
                   COALESCE(SUM(saved_usd), 0)                     AS saved_usd,
                   COALESCE(SUM(tokens_saved), 0)                  AS tokens_saved,
                   AVG(latency_ms)                                 AS avg_latency_ms,
                   COALESCE(SUM(status <> 'success'), 0)           AS errors,
                   COALESCE(SUM(escalated), 0)                     AS escalations,
                   COUNT(DISTINCT model_used)                      AS models_used,
                   COUNT(DISTINCT tenant_id)                       AS tenants
              FROM history {clause}""",
        params,
    )[0]

    total = totals["total_requests"] or 0
    cache_hits = totals["cache_hits"] or 0
    cost = float(totals["cost_usd"] or 0.0)
    baseline = float(totals["baseline_cost_usd"] or 0.0)
    saved = float(totals["saved_usd"] or 0.0)

    # Previous window of equal length, for the trend arrows.
    previous: dict[str, Any] = {}
    if start:
        delta = datetime.now(timezone.utc) - datetime.fromisoformat(start)
        prior_start = (datetime.fromisoformat(start) - delta).isoformat()
        prior_clause, prior_params = _scope(prior_start, tenant_id)
        prior_params.append(start)
        previous = storage.query(
            f"""SELECT COUNT(*) AS total_requests,
                       COALESCE(SUM(cache_hit), 0) AS cache_hits,
                       COALESCE(SUM(cost_usd), 0)  AS cost_usd,
                       COALESCE(SUM(saved_usd), 0) AS saved_usd,
                       AVG(latency_ms)             AS avg_latency_ms
                  FROM history {prior_clause} AND timestamp < ?""",
            prior_params,
        )[0]

    prior_total = (previous.get("total_requests") or 0) if previous else 0
    prior_hit_rate = (
        (previous.get("cache_hits") or 0) / prior_total if prior_total else 0.0
    )
    hit_rate = cache_hits / total if total else 0.0

    latency = storage.query(
        f"""SELECT latency_ms FROM history {clause}
             {'AND' if clause else 'WHERE'} latency_ms IS NOT NULL
             ORDER BY latency_ms""",
        params,
    )
    latencies = [row["latency_ms"] for row in latency]

    return {
        "range": window,
        "generated_at": storage.utcnow(),
        "kpis": {
            "total_requests": total,
            "cache_hits": cache_hits,
            "cache_hit_rate": round(hit_rate, 4),
            "avg_latency_ms": round(totals["avg_latency_ms"] or 0.0, 1),
            "p50_latency_ms": _percentile(latencies, 0.50),
            "p95_latency_ms": _percentile(latencies, 0.95),
            "p99_latency_ms": _percentile(latencies, 0.99),
            "total_cost_usd": round(cost, 6),
            "baseline_cost_usd": round(baseline, 6),
            "total_saved_usd": round(saved, 6),
            "savings_pct": round(saved / baseline * 100, 1) if baseline > 0 else 0.0,
            "prompt_tokens": totals["prompt_tokens"] or 0,
            "completion_tokens": totals["completion_tokens"] or 0,
            "total_tokens": (totals["prompt_tokens"] or 0) + (totals["completion_tokens"] or 0),
            "tokens_saved": totals["tokens_saved"] or 0,
            "errors": totals["errors"] or 0,
            "error_rate": round((totals["errors"] or 0) / total, 4) if total else 0.0,
            "escalations": totals["escalations"] or 0,
            "models_used": totals["models_used"] or 0,
            "tenants": totals["tenants"] or 0,
            "avg_cost_per_request": round(cost / total, 6) if total else 0.0,
        },
        "deltas": {
            "total_requests": _pct_change(total, prior_total),
            "cache_hit_rate": _pct_change(hit_rate, prior_hit_rate),
            "total_cost_usd": _pct_change(cost, float(previous.get("cost_usd") or 0.0)),
            "total_saved_usd": _pct_change(saved, float(previous.get("saved_usd") or 0.0)),
            "avg_latency_ms": _pct_change(
                float(totals["avg_latency_ms"] or 0.0),
                float(previous.get("avg_latency_ms") or 0.0),
            ),
        },
        "runtime": registry.snapshot(),
    }


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    index = min(len(sorted_values) - 1, int(len(sorted_values) * q))
    return round(float(sorted_values[index]), 1)


# =========================================================================
#  Time series
# =========================================================================


@router.get("/timeseries")
async def timeseries(
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Bucketed request/cost/latency series for the trend charts."""
    start, bucket, label = _window(window)
    clause, params = _scope(start, tenant_id)

    rows = storage.query(
        f"""SELECT strftime('{bucket}', timestamp)        AS bucket,
                   COUNT(*)                               AS requests,
                   COALESCE(SUM(cache_hit), 0)            AS cache_hits,
                   COALESCE(SUM(cost_usd), 0)             AS cost_usd,
                   COALESCE(SUM(baseline_cost_usd), 0)    AS baseline_usd,
                   COALESCE(SUM(saved_usd), 0)            AS saved_usd,
                   AVG(latency_ms)                        AS avg_latency_ms,
                   COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens,
                   COALESCE(SUM(status <> 'success'), 0)  AS errors,
                   COALESCE(SUM(tier = 'simple'), 0)      AS tier_simple,
                   COALESCE(SUM(tier = 'balanced'), 0)    AS tier_balanced,
                   COALESCE(SUM(tier = 'complex'), 0)     AS tier_complex
              FROM history {clause}
             GROUP BY bucket ORDER BY bucket ASC""",
        params,
    )

    for row in rows:
        row["cache_misses"] = row["requests"] - row["cache_hits"]
        row["hit_rate"] = round(row["cache_hits"] / row["requests"], 4) if row["requests"] else 0.0
        row["avg_latency_ms"] = round(row["avg_latency_ms"] or 0.0, 1)
        for key in ("cost_usd", "baseline_usd", "saved_usd"):
            row[key] = round(row[key] or 0.0, 6)

    return {"range": window, "bucket": label, "points": rows}


# =========================================================================
#  Models
# =========================================================================


@router.get("/models")
async def models(
    request: Request,
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Per-model leaderboard joined with the catalog's static facts."""
    start, _, _ = _window(window)
    clause, params = _scope(start, tenant_id)

    rows = storage.query(
        f"""SELECT model_used                                       AS model,
                   provider,
                   COUNT(*)                                         AS requests,
                   COALESCE(SUM(cache_hit), 0)                      AS cache_hits,
                   COALESCE(SUM(prompt_tokens), 0)                  AS prompt_tokens,
                   COALESCE(SUM(completion_tokens), 0)              AS completion_tokens,
                   COALESCE(SUM(cost_usd), 0)                       AS cost_usd,
                   COALESCE(SUM(saved_usd), 0)                      AS saved_usd,
                   AVG(latency_ms)                                  AS avg_latency_ms,
                   AVG(feedback_score)                              AS avg_feedback,
                   COALESCE(SUM(status <> 'success'), 0)            AS errors
              FROM history {clause}
             GROUP BY model_used, provider
             ORDER BY requests DESC""",
        params,
    )

    catalog = getattr(request.app.state, "catalog", None)
    for row in rows:
        row["avg_latency_ms"] = round(row["avg_latency_ms"] or 0.0, 1)
        row["cost_usd"] = round(row["cost_usd"] or 0.0, 6)
        row["saved_usd"] = round(row["saved_usd"] or 0.0, 6)
        row["total_tokens"] = (row["prompt_tokens"] or 0) + (row["completion_tokens"] or 0)
        row["cost_per_1k_tokens"] = round(
            row["cost_usd"] / row["total_tokens"] * 1000, 6
        ) if row["total_tokens"] else 0.0
        row["error_rate"] = round(row["errors"] / row["requests"], 4) if row["requests"] else 0.0
        row["avg_feedback"] = (
            round(row["avg_feedback"], 3) if row["avg_feedback"] is not None else None
        )
        spec = catalog.get(row["model"]) if catalog else None
        row["catalog"] = spec.to_dict() if spec else None

    return {
        "range": window,
        "models": rows,
        "catalog": catalog.to_dict() if catalog else None,
    }


# =========================================================================
#  Router intelligence
# =========================================================================


@router.get("/router")
async def router_intelligence(
    request: Request,
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
) -> dict[str, Any]:
    """Everything about how the router is behaving and how well."""
    start, _, _ = _window(window)
    clause, params = _scope(start, None)

    tiers = storage.query(
        f"""SELECT tier, COUNT(*) AS requests,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd,
                   AVG(latency_ms) AS avg_latency_ms,
                   AVG(route_confidence) AS avg_confidence
              FROM history {clause} GROUP BY tier ORDER BY requests DESC""",
        params,
    )
    categories = storage.query(
        f"""SELECT category, COUNT(*) AS requests,
                   COALESCE(SUM(cost_usd), 0) AS cost_usd,
                   AVG(latency_ms) AS avg_latency_ms,
                   AVG(route_confidence) AS avg_confidence,
                   AVG(feedback_score) AS avg_feedback
              FROM history {clause} GROUP BY category ORDER BY requests DESC""",
        params,
    )
    sources = storage.query(
        f"""SELECT route_source AS source, COUNT(*) AS requests,
                   AVG(route_confidence) AS avg_confidence,
                   AVG(route_latency_ms) AS avg_decision_ms
              FROM history {clause} GROUP BY route_source ORDER BY requests DESC""",
        params,
    )
    confidence_rows = storage.query(
        f"""SELECT route_confidence AS c FROM history {clause}
             {'AND' if clause else 'WHERE'} route_confidence IS NOT NULL""",
        params,
    )
    histogram = Counter(
        min(9, int((row["c"] or 0) * 10)) for row in confidence_rows
    )
    confidence_histogram = [
        {"bucket": f"{i / 10:.1f}-{(i + 1) / 10:.1f}", "count": histogram.get(i, 0)}
        for i in range(10)
    ]

    escalations = storage.query(
        f"""SELECT escalated, COUNT(*) AS n FROM history {clause} GROUP BY escalated""",
        params,
    )
    escalated = sum(row["n"] for row in escalations if row["escalated"])
    total = sum(row["n"] for row in escalations)

    for group in (tiers, categories, sources):
        for row in group:
            for key in ("avg_latency_ms", "avg_confidence", "avg_decision_ms", "avg_feedback"):
                if key in row and row[key] is not None:
                    row[key] = round(row[key], 4)
            if "cost_usd" in row:
                row["cost_usd"] = round(row["cost_usd"] or 0.0, 6)

    smart_router = getattr(request.app.state, "router", None)
    info = smart_router.info() if hasattr(smart_router, "info") else {}

    metrics_path = Path(request.app.state.settings.router_metrics_path)
    training: dict[str, Any] = {}
    if metrics_path.exists():
        try:
            training = json.loads(metrics_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            training = {}

    bandit_events = storage.query(
        """SELECT arm, COUNT(*) AS pulls, AVG(reward) AS mean_reward,
                  AVG(cost_usd) AS avg_cost, AVG(latency_ms) AS avg_latency
             FROM router_events WHERE settled = 1
            GROUP BY arm ORDER BY pulls DESC"""
    )
    for row in bandit_events:
        for key in ("mean_reward", "avg_cost", "avg_latency"):
            if row[key] is not None:
                row[key] = round(row[key], 5)

    return {
        "range": window,
        "tiers": tiers,
        "categories": categories,
        "sources": sources,
        "confidence_histogram": confidence_histogram,
        "escalation": {
            "escalated": escalated,
            "total": total,
            "rate": round(escalated / total, 4) if total else 0.0,
        },
        "model_info": info.get("ml", {}),
        "bandit": info.get("bandit", {}),
        "bandit_observed": bandit_events,
        "catalog": info.get("catalog", {}),
        "training": training,
    }


# =========================================================================
#  Cache & pointers
# =========================================================================


@router.get("/cache")
async def cache_analytics(
    request: Request,
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
) -> dict[str, Any]:
    """Cache effectiveness plus the pointer-database view of what is stored."""
    start, _, _ = _window(window)
    clause, params = _scope(start, None)

    hits = storage.query(
        f"""SELECT COALESCE(SUM(cache_hit), 0) AS hits,
                   COUNT(*)                    AS total,
                   COALESCE(SUM(CASE WHEN cache_hit THEN saved_usd ELSE 0 END), 0) AS saved_usd,
                   AVG(CASE WHEN cache_hit THEN latency_ms END) AS hit_latency_ms,
                   AVG(CASE WHEN NOT cache_hit THEN latency_ms END) AS miss_latency_ms
              FROM history {clause}""",
        params,
    )[0]

    similarity_rows = storage.query(
        f"""SELECT similarity_score AS s FROM history {clause}
             {'AND' if clause else 'WHERE'} cache_hit = 1 AND similarity_score IS NOT NULL""",
        params,
    )
    buckets = Counter()
    for row in similarity_rows:
        buckets[round(min(0.99, max(0.0, row["s"])) * 20 // 1 / 20, 2)] += 1
    similarity_histogram = [
        {"similarity": f"{k:.2f}", "count": v} for k, v in sorted(buckets.items())
    ]

    cache = getattr(request.app.state, "cache", None)
    stats = await cache.stats() if cache is not None else {}

    total = hits["total"] or 0
    hit_count = hits["hits"] or 0
    hit_latency = hits["hit_latency_ms"]
    miss_latency = hits["miss_latency_ms"]

    return {
        "range": window,
        "hit_rate": round(hit_count / total, 4) if total else 0.0,
        "hits": hit_count,
        "misses": total - hit_count,
        "saved_usd": round(hits["saved_usd"] or 0.0, 6),
        "avg_hit_latency_ms": round(hit_latency, 1) if hit_latency else 0.0,
        "avg_miss_latency_ms": round(miss_latency, 1) if miss_latency else 0.0,
        "latency_saved_ms": (
            round(miss_latency - hit_latency, 1)
            if hit_latency and miss_latency else 0.0
        ),
        "similarity_histogram": similarity_histogram,
        "store": stats,
    }


@router.get("/pointers")
async def pointers(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    state: str = Query("active"),
    search: str | None = None,
    model: str | None = None,
    sort: str = Query("hit_count"),
) -> dict[str, Any]:
    """Browse the pointer database - the cache's authoritative index."""
    page = storage.list_pointers(
        limit=limit, offset=offset, state=state, search=search, model=model, sort=sort
    )
    page["stats"] = storage.pointer_stats()
    return page


# =========================================================================
#  Savings, errors, health
# =========================================================================


@router.get("/savings")
async def savings(
    request: Request,
    window: str = Query("30d", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
    tenant_id: str | None = None,
) -> dict[str, Any]:
    """Where the money went, and where it didn't.

    Three savings streams, all denominated in dollars against one
    consistent baseline: what this traffic would have cost with no cache,
    no routing and no compression.

    The denominator has to include the compression stream. Compression
    removes tokens *before* the request is priced, so those tokens never
    appear in ``baseline_cost_usd`` - adding compression to the numerator
    while leaving it out of the denominator is what produced a "102.5%
    saved" reading, which is obviously impossible and was.
    """
    start, bucket, label = _window(window)
    clause, params = _scope(start, tenant_id)

    totals = storage.query(
        f"""SELECT COALESCE(SUM(cost_usd), 0)          AS actual_usd,
                   COALESCE(SUM(baseline_cost_usd), 0) AS baseline_usd,
                   COALESCE(SUM(CASE WHEN cache_hit THEN saved_usd ELSE 0 END), 0)
                                                       AS cache_saved_usd,
                   COALESCE(SUM(CASE WHEN NOT cache_hit THEN saved_usd ELSE 0 END), 0)
                                                       AS routing_saved_usd,
                   COALESCE(SUM(tokens_saved), 0)      AS tokens_saved,
                   COUNT(*)                            AS requests
              FROM history {clause}""",
        params,
    )[0]

    series = storage.query(
        f"""SELECT strftime('{bucket}', timestamp)     AS bucket,
                   COALESCE(SUM(cost_usd), 0)          AS actual_usd,
                   COALESCE(SUM(baseline_cost_usd), 0) AS baseline_usd,
                   COALESCE(SUM(saved_usd), 0)         AS saved_usd
              FROM history {clause} GROUP BY bucket ORDER BY bucket ASC""",
        params,
    )
    for row in series:
        for key in ("actual_usd", "baseline_usd", "saved_usd"):
            row[key] = round(row[key] or 0.0, 6)

    priced_baseline = float(totals["baseline_usd"] or 0.0)
    actual = float(totals["actual_usd"] or 0.0)
    cache_saved = float(totals["cache_saved_usd"] or 0.0)
    routing_saved = float(totals["routing_saved_usd"] or 0.0)

    # Compression savings are token-denominated. Price them at the baseline
    # model's *input* rate, taken from the catalog rather than hard-coded,
    # so a price correction flows through here too - compression removes
    # prompt tokens, which are billed at the input rate.
    tokens_saved = int(totals["tokens_saved"] or 0)
    catalog = getattr(request.app.state, "catalog", None)
    baseline_input_rate = 2.50
    if catalog is not None:
        baseline_spec = catalog.get(catalog.policy.baseline_model)
        if baseline_spec is not None:
            baseline_input_rate = baseline_spec.input_per_1m
    compression_saved = tokens_saved * baseline_input_rate / 1_000_000

    total_saved = cache_saved + routing_saved + compression_saved
    # The honest denominator: priced baseline plus the spend compression
    # removed before pricing. Bounded to <= 100% by construction.
    gross_baseline = priced_baseline + compression_saved

    return {
        "range": window,
        "bucket": label,
        "requests": totals["requests"] or 0,
        "actual_spend_usd": round(actual, 6),
        "baseline_spend_usd": round(priced_baseline, 6),
        "gross_baseline_usd": round(gross_baseline, 6),
        "cache_savings_usd": round(cache_saved, 6),
        "routing_savings_usd": round(routing_saved, 6),
        "compression_savings_usd": round(compression_saved, 6),
        "compression_rate_per_1m": baseline_input_rate,
        "total_savings_usd": round(total_saved, 6),
        "savings_pct": round(
            min(100.0, total_saved / gross_baseline * 100), 1
        ) if gross_baseline > 0 else 0.0,
        "tokens_saved": tokens_saved,
        "series": series,
        "breakdown": [
            {"source": "Semantic cache", "usd": round(cache_saved, 6)},
            {"source": "Smart routing", "usd": round(routing_saved, 6)},
            {"source": "Context compression", "usd": round(compression_saved, 6)},
        ],
    }


@router.get("/errors")
async def errors(
    window: str = Query("24h", alias="range",
                        pattern="^(1h|6h|24h|7d|30d|90d|all)$"),
) -> dict[str, Any]:
    start, bucket, _ = _window(window)
    clause, params = _scope(start, None)

    by_type = storage.query(
        f"""SELECT COALESCE(error_type, 'unknown') AS error_type,
                   COUNT(*) AS count,
                   MAX(timestamp) AS last_seen
              FROM history {clause}
             {'AND' if clause else 'WHERE'} status <> 'success'
             GROUP BY error_type ORDER BY count DESC""",
        params,
    )
    by_model = storage.query(
        f"""SELECT model_used AS model, COUNT(*) AS count
              FROM history {clause}
             {'AND' if clause else 'WHERE'} status <> 'success'
             GROUP BY model_used ORDER BY count DESC LIMIT 10""",
        params,
    )
    series = storage.query(
        f"""SELECT strftime('{bucket}', timestamp) AS bucket,
                   COALESCE(SUM(status <> 'success'), 0) AS errors,
                   COUNT(*) AS total
              FROM history {clause} GROUP BY bucket ORDER BY bucket ASC""",
        params,
    )
    recent = storage.query(
        f"""SELECT request_id, timestamp, model_used, status, status_code,
                   error_type, prompt_preview
              FROM history {clause}
             {'AND' if clause else 'WHERE'} status <> 'success'
             ORDER BY timestamp DESC LIMIT 25""",
        params,
    )
    return {
        "range": window,
        "by_type": by_type,
        "by_model": by_model,
        "series": series,
        "recent": recent,
    }


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    """One call for the dashboard's system-status panel."""
    app_state = request.app.state
    breaker = getattr(app_state, "breaker", None)
    vector_store = getattr(app_state, "vector_store", None)
    smart_router = getattr(app_state, "router", None)

    redis_ok = False
    redis_latency_ms = None
    redis_client = getattr(app_state, "redis", None)
    if redis_client is not None:
        import time as _time

        started = _time.perf_counter()
        try:
            await redis_client.ping()
            redis_ok = True
            redis_latency_ms = round((_time.perf_counter() - started) * 1000, 2)
        except Exception:  # noqa: BLE001
            redis_ok = False

    components = {
        "redis": {"ok": redis_ok, "latency_ms": redis_latency_ms},
        "database": {
            "ok": True,
            "size_bytes": storage.database_size_bytes(),
            "tables": storage.table_counts(),
            "schema": storage.schema_status(),
        },
        "deployment": {
            **(getattr(app_state, "replica", None) or {}),
            "single_replica_design": True,
        },
        "vector_index": vector_store.info() if vector_store else {"ok": False},
        "router": {
            "ml_ready": bool(
                smart_router and getattr(smart_router, "classifier", None)
                and smart_router.classifier.is_ready
            ),
            "version": getattr(
                getattr(smart_router, "classifier", None), "version", "unavailable"
            ),
        },
        "providers": breaker.snapshot() if breaker else [],
        "embedder": {
            "ok": getattr(app_state, "embedder", None) is not None,
            "dimension": getattr(getattr(app_state, "embedder", None), "dimension", None),
        },
    }
    degraded = [name for name, value in components.items()
                if isinstance(value, dict) and value.get("ok") is False]
    open_breakers = [p["provider"] for p in components["providers"] if p["state"] == "open"]

    return {
        "status": "degraded" if (degraded or open_breakers) else "healthy",
        "degraded_components": degraded,
        "open_circuits": open_breakers,
        "components": components,
        "metrics": registry.snapshot(),
        "generated_at": storage.utcnow(),
    }


@router.get("/activity")
async def activity(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
    """Newest requests, trimmed to what the live feed actually renders."""
    page = storage.get_history(limit=limit)
    slim = [
        {
            "request_id": r["request_id"],
            "timestamp": r["timestamp"],
            "model_used": r["model_used"],
            "tier": r["tier"],
            "category": r["category"],
            "cache_hit": bool(r["cache_hit"]),
            "latency_ms": r["latency_ms"],
            "cost_usd": r["cost_usd"],
            "saved_usd": r["saved_usd"],
            "status": r["status"],
            "prompt_preview": r["prompt_preview"],
            "route_source": r["route_source"],
            "confidence": r["route_confidence"],
        }
        for r in page["records"]
    ]
    return {"records": slim, "total": page["total"]}


@router.get("/tenants")
async def tenants(request: Request) -> dict[str, Any]:
    """Per-tenant usage and budget consumption."""
    guard = getattr(request.app.state, "budget_guard", None)
    rows = storage.list_tenants()
    usage = {
        row["tenant_id"]: row
        for row in storage.query(
            """SELECT tenant_id, COUNT(*) AS requests,
                      COALESCE(SUM(cost_usd), 0) AS cost_usd,
                      COALESCE(SUM(saved_usd), 0) AS saved_usd,
                      COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens,
                      MAX(timestamp) AS last_seen
                 FROM history GROUP BY tenant_id"""
        )
    }
    out = []
    for tenant in rows:
        stats = usage.get(tenant["tenant_id"], {})
        entry = {
            "tenant_id": tenant["tenant_id"],
            "name": tenant["name"],
            "plan": tenant["plan"],
            "enabled": bool(tenant["enabled"]),
            "has_key": bool(tenant["api_key_hash"]),
            "rpm_limit": tenant["rpm_limit"],
            "tpm_limit": tenant["tpm_limit"],
            "created_at": tenant["created_at"],
            "requests": stats.get("requests", 0),
            "cost_usd": round(stats.get("cost_usd", 0.0) or 0.0, 6),
            "saved_usd": round(stats.get("saved_usd", 0.0) or 0.0, 6),
            "tokens": stats.get("tokens", 0),
            "last_seen": stats.get("last_seen"),
        }
        if guard is not None:
            entry["budget"] = guard.status(tenant).to_dict()
        out.append(entry)
    return {"tenants": out}


__all__ = ["router"]
