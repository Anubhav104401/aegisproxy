"""Populate the history and pointer databases with synthetic traffic.

For demos, screenshots and dashboard development - so you can see every
panel populated without spending a cent on real provider calls.

    python -m scripts.seed_demo --days 7 --requests 1200
    python -m scripts.seed_demo --purge          # remove it again

Every synthetic row is tagged ``tenant_id`` starting with ``demo-`` and
carries a ``[demo]`` prompt prefix, so ``--purge`` can remove all of it
without touching a single real request. Nothing here writes to Redis or
the vector index, so the live cache is untouched too.
"""

from __future__ import annotations

import argparse
import random
import uuid
from datetime import datetime, timedelta, timezone

from app import storage
from app.catalog import ModelCatalog
from app.config import get_settings

DEMO_PREFIX = "demo-"
DEMO_TAG = "[demo]"

# (category, tier, weight, sample prompts)
WORKLOAD = [
    ("conversational", "simple", 18, [
        "hi there", "thanks, that helped", "good morning", "can you help me?",
    ]),
    ("qa", "simple", 22, [
        "what is the capital of France?", "who wrote Dune?",
        "when was TLS 1.3 published?", "what does CAP stand for?",
    ]),
    ("summarization", "simple", 12, [
        "summarise this meeting note in two sentences",
        "give me a one-line summary of the changelog",
    ]),
    ("creative", "simple", 8, [
        "write a short poem about the sea", "suggest three product names",
    ]),
    ("code", "balanced", 16, [
        "write a python function that parses a CSV into a dict",
        "add pagination to this express route",
        "convert this callback code to async/await",
    ]),
    ("comparison", "balanced", 8, [
        "compare REST and GraphQL for a mobile backend",
        "postgres vs dynamodb for an event log",
    ]),
    ("debug", "complex", 8, [
        "debug this stack trace: NullPointerException at OrderService line 42",
        "our p99 latency tripled after the last deploy, help me find the cause",
    ]),
    ("analytical", "complex", 8, [
        "analyse the time and space complexity of this quicksort and prove the average case",
        "design a multi-region event pipeline with exactly-once delivery and justify the trade-offs",
    ]),
]

CACHED_PROMPTS = [
    "what is the capital of France?",
    "write a python function that parses a CSV into a dict",
    "summarise this meeting note in two sentences",
    "compare REST and GraphQL for a mobile backend",
    "hi there",
]


def _pick_model(catalog: ModelCatalog, tier: str, rng: random.Random):
    candidates = catalog.candidates(tier) or catalog.available_models()
    if not candidates:
        # No credentials configured at all - fall back to catalog entries so
        # the demo still renders a realistic model mix.
        candidates = list(catalog.models.values())
    return rng.choice(candidates) if candidates else None


def seed(days: int, requests: int, tenants: int, seed_value: int = 7) -> dict[str, int]:
    rng = random.Random(seed_value)
    settings = get_settings()
    catalog = ModelCatalog(settings.model_catalog_path, settings)
    storage.init_storage()

    tenant_ids = [f"{DEMO_PREFIX}acme", f"{DEMO_PREFIX}globex", f"{DEMO_PREFIX}initech"][:tenants]
    for i, tenant_id in enumerate(tenant_ids):
        storage.upsert_tenant({
            "tenant_id": tenant_id,
            "name": tenant_id.replace(DEMO_PREFIX, "").title() + " (demo)",
            "plan": ["free", "team", "enterprise"][i % 3],
            "daily_budget_usd": [1.0, 10.0, 0.0][i % 3],
            "monthly_budget_usd": [20.0, 200.0, 0.0][i % 3],
            "rpm_limit": [30, 300, 0][i % 3],
        })

    weights = [w for _, _, w, _ in WORKLOAD]
    now = datetime.now(timezone.utc)
    written = 0
    pointers = 0

    for _ in range(requests):
        category, tier, _, prompts = rng.choices(WORKLOAD, weights=weights)[0]
        prompt = rng.choice(prompts)
        spec = _pick_model(catalog, tier, rng)
        if spec is None:
            continue

        # Traffic is heavier during working hours, so the timeline looks
        # like a real service rather than uniform noise.
        age_hours = rng.random() ** 1.6 * days * 24
        stamp = now - timedelta(hours=age_hours)
        hour_weight = 1.0 if 8 <= stamp.hour <= 20 else 0.35
        if rng.random() > hour_weight:
            continue

        cache_hit = prompt in CACHED_PROMPTS and rng.random() < 0.45
        prompt_tokens = rng.randint(40, 900) if tier != "complex" else rng.randint(400, 3000)
        completion_tokens = rng.randint(30, 400) if tier != "complex" else rng.randint(200, 1200)

        baseline = catalog.baseline_cost(prompt_tokens, completion_tokens)
        if cache_hit:
            cost, saved = 0.0, baseline
            latency = rng.uniform(6, 40)
            prompt_tokens = completion_tokens = 0
        else:
            cost = spec.cost(prompt_tokens, completion_tokens)
            saved = max(0.0, baseline - cost)
            latency = rng.gauss(spec.typical_latency_ms, spec.typical_latency_ms * 0.35)
            latency = max(60.0, latency)

        failed = rng.random() < 0.012
        confidence = rng.uniform(0.62, 0.99) if tier != "simple" else rng.uniform(0.8, 1.0)

        storage.record_history({
            "request_id": str(uuid.uuid4()),
            "timestamp": stamp.isoformat(),
            "tenant_id": rng.choice(tenant_ids),
            "model_requested": "auto",
            "model_used": spec.id,
            "provider": spec.provider,
            "tier": tier,
            "category": category,
            "route_source": rng.choice(["ml", "ml+bandit", "ml+rules"]),
            "route_reason": f"ml:{tier}@{confidence:.2f}",
            "route_confidence": confidence,
            "route_latency_ms": rng.uniform(1.5, 12.0),
            "escalated": rng.random() < 0.06,
            "prompt_hash": storage.prompt_fingerprint(prompt),
            "prompt_preview": f"{DEMO_TAG} {prompt}",
            "response_preview": f"{DEMO_TAG} synthetic response",
            "message_count": rng.randint(1, 6),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_usd": 0.0 if failed else cost,
            "baseline_cost_usd": baseline,
            "saved_usd": 0.0 if failed else saved,
            "latency_ms": latency,
            "cache_hit": cache_hit,
            "cache_key": f"{DEMO_PREFIX}key:{storage.prompt_fingerprint(prompt)[:12]}"
                         if cache_hit else None,
            "similarity_score": rng.uniform(0.88, 0.999) if cache_hit else None,
            "compressed": rng.random() < 0.15,
            "compression_ratio": round(rng.uniform(0.45, 0.95), 2),
            "tokens_saved": rng.randint(0, 800),
            "status": "error" if failed else "success",
            "status_code": 503 if failed else 200,
            "error_type": "upstream_error" if failed else None,
        })
        written += 1

    # A handful of pointer rows so the cache explorer has something to show.
    for prompt in CACHED_PROMPTS:
        spec = _pick_model(catalog, "simple", rng)
        if spec is None:
            break
        storage.upsert_pointer({
            "cache_key": f"{DEMO_PREFIX}key:{storage.prompt_fingerprint(prompt)[:12]}",
            "faiss_id": storage.next_faiss_id(),
            "index_kind": "flat",
            "vector_dim": 384,
            "tenant_id": rng.choice(tenant_ids),
            "model": spec.id,
            "prompt_hash": storage.prompt_fingerprint(prompt),
            "prompt_preview": f"{DEMO_TAG} {prompt}",
            "response_preview": f"{DEMO_TAG} cached response",
            "payload_bytes": rng.randint(600, 18000),
            "prompt_tokens": rng.randint(20, 400),
            "completion_tokens": rng.randint(20, 300),
            "origin_cost_usd": round(rng.uniform(0.0005, 0.02), 6),
            "created_at": (now - timedelta(hours=rng.uniform(1, 60))).isoformat(),
            "expires_at": (now + timedelta(hours=rng.uniform(1, 24))).isoformat(),
            "hit_count": rng.randint(0, 60),
            "saved_usd": round(rng.uniform(0, 0.6), 6),
        })
        pointers += 1

    return {"history_rows": written, "pointers": pointers, "tenants": len(tenant_ids)}


def purge() -> dict[str, int]:
    """Remove every synthetic row, leaving real traffic untouched."""
    storage.init_storage()
    with storage._write_lock, storage.connect() as conn:
        history = conn.execute(
            "DELETE FROM history WHERE tenant_id LIKE ? OR prompt_preview LIKE ?",
            (f"{DEMO_PREFIX}%", f"{DEMO_TAG}%"),
        ).rowcount
        pointers = conn.execute(
            "DELETE FROM pointers WHERE cache_key LIKE ?", (f"{DEMO_PREFIX}%",)
        ).rowcount
        tenants = conn.execute(
            "DELETE FROM tenants WHERE tenant_id LIKE ?", (f"{DEMO_PREFIX}%",)
        ).rowcount
    return {"history_rows": history, "pointers": pointers, "tenants": tenants}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=7, help="how far back to spread traffic")
    parser.add_argument("--requests", type=int, default=1200, help="rows to generate")
    parser.add_argument("--tenants", type=int, default=3, choices=[1, 2, 3])
    parser.add_argument("--seed", type=int, default=7, help="RNG seed (reproducible)")
    parser.add_argument("--purge", action="store_true", help="delete all demo data instead")
    args = parser.parse_args()

    if args.purge:
        print("Purged demo data:", purge())
        return

    print(f"Seeding {args.requests} synthetic requests across {args.days} days…")
    print("Seeded:", seed(args.days, args.requests, args.tenants, args.seed))
    print("\nOpen http://localhost:8000/dashboard to view it.")
    print("Remove it later with:  python -m scripts.seed_demo --purge")


if __name__ == "__main__":
    main()
