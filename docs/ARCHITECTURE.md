# AegisProxy Architecture

> How the gateway is put together, and why each piece is where it is.

For the routing model specifically, see [ROUTING.md](ROUTING.md).

---

## Overview

AegisProxy is a single FastAPI process plus Redis. It speaks the OpenAI API, so an
application integrates by changing one base URL.

Between accepting a request and forwarding it, the gateway does five things: authorises and
governs it, decides which model should answer, shrinks the context, checks whether it has
answered this before, and records what happened in enough detail to learn from.

```mermaid
flowchart TB
    APP["Client (OpenAI SDK)"] --> MW

    subgraph PROC["AegisProxy process"]
        direction TB
        MW["TelemetryMiddleware<br/>correlation id · timing"]
        SEC["security.py<br/>auth · tenant resolution"]
        GOV["governance.py<br/>rate limit · budget"]
        EMB["embedder.py<br/>MiniLM 384-d — computed once"]
        RTR["ml_router.py + ml/<br/>classifier · difficulty · bandit"]
        CMP["compressor.py<br/>summarise older turns"]
        CCH["cache.py<br/>exact then semantic"]
        PRX["proxy.py<br/>LiteLLM Router · failover"]

        MW --> SEC --> GOV --> EMB --> RTR --> CMP --> CCH
        CCH -- miss --> PRX
    end

    subgraph STATE["State"]
        direction TB
        SQL[("SQLite<br/>history · pointers · tenants<br/>router events · provider health")]
        ANN[("ANN index<br/>IndexIDMap2 → HNSW")]
        RDS[("Redis<br/>payloads · rate-limit buckets")]
    end

    subgraph PROV["Providers"]
        direction LR
        P1["OpenAI"]
        P2["Anthropic"]
        P3["Gemini"]
        P4["Groq · Mistral · …"]
    end

    CCH <--> ANN
    CCH <--> RDS
    CCH <--> SQL
    RTR <--> SQL
    GOV <--> SQL
    GOV <--> RDS
    PRX --> P1 & P2 & P3 & P4
    PRX -- "cost · latency · outcome" --> RTR

    CCH -- hit --> APP
    PRX --> APP
```

---

## Request pipeline

| # | Stage | Module | Notes |
|---|-------|--------|-------|
| 1 | Correlation id | `middleware.py` | Minted **before** the handler, so the response header, the history row and the router ledger all reference the same id. Honours an inbound `X-Request-ID`. |
| 2 | Authentication | `security.py` | API key → SHA-256 → tenant. Open mode returns the default workspace so local development needs no setup. |
| 3 | Rate limit | `governance.py` | Redis token bucket, atomic via Lua so replicas share one budget. Falls back in-process. |
| 4 | Budget | `governance.py` | Per-tenant daily/monthly caps from the history DB, cached for 20 s. `402` at the cap. |
| 5 | Embed | `embedder.py` | **Once.** The vector is shared by the router and the cache. |
| 6 | Route | `ml_router.py` | Classifier → difficulty score → tier → confidence gate → safety escalation → candidate filter → bandit. |
| 7 | Compress | `compressor.py` | Summarises older turns when the conversation exceeds the threshold. |
| 8 | Cache lookup | `cache.py` | Exact-match hash first (free), then ANN search with tenant isolation. |
| 9 | Forward | `proxy.py` | LiteLLM Router with cross-provider fallbacks; failures feed the circuit breaker. |
| 10 | Record | `storage.py`, `metrics.py` | History row, legacy telemetry row, Prometheus counters, bandit reward. |

Streaming follows the same path through step 9, then wraps the generator so usage,
time-to-first-token and cost are recorded when the stream closes — including on client
disconnect, because the provider billed for those tokens regardless.

---

## Data model

### `history` — the request record

One row per proxied request, cache hits included. Cache hits *are* requests, and a hit-rate
that excludes them is wrong in the direction that flatters the product.

| Group | Columns |
|-------|---------|
| Identity | `request_id`, `timestamp`, `tenant_id`, `user_id`, `session_id`, `endpoint` |
| Decision | `model_requested`, `model_used`, `provider`, `tier`, `category`, `route_source`, `route_reason`, `route_confidence`, `route_latency_ms`, `escalated` |
| Content | `prompt_hash`, `prompt_preview`, `response_preview`, `message_count` (redacted) |
| Economics | `prompt_tokens`, `completion_tokens`, `cost_usd`, `baseline_cost_usd`, `saved_usd` |
| Performance | `latency_ms`, `ttft_ms`, `streamed` |
| Cache | `cache_hit`, `cache_key`, `similarity_score`, `compressed`, `compression_ratio`, `tokens_saved` |
| Outcome | `status`, `status_code`, `error_type`, `feedback_score` |

Indexed on timestamp, tenant+timestamp, model, tier, status, cache_hit and prompt hash.

### `pointers` — the cache registry

Maps each cache key to its ANN vector id and Redis payload, with TTL, hit count, realised
savings, tenant, size and state (`active` / `expired` / `evicted`).

v1 kept this in a JSON side-car that could drift from the index after a crash. Now it is the
authoritative source: the index holds vectors keyed by id, SQLite holds everything else, and
the two are reconciled by the sweeper.

### Supporting tables

`tenants` (keys, budgets, limits, model allow-lists) · `feedback` (quality signal, becomes
training data) · `router_events` (bandit ledger: arm, context, realised reward) ·
`provider_health` (circuit-breaker state) · `sequences` (atomic vector-id counter) · plus the
v1 `telemetry`, `request_log` and `threshold_history` tables, retained so the older endpoints
keep working.

Schema is created lazily per database path, so every entry point — the app, a unit test, a
CLI script — works standalone with no ordering constraint.

---

## The vector index

`IndexIDMap2` wrapping `IndexFlatIP`, promoted to `IndexHNSWFlat` past
`VECTOR_HNSW_THRESHOLD`.

Three properties this buys:

- **Stable ids.** Positions shift on delete; explicit ids do not. A search result can always
  be resolved through the pointer table.
- **O(1) deletes.** `remove_ids` instead of rebuilding the index, which v1 had to do because
  `IndexFlatIP` has no delete.
- **Logarithmic search at scale.** Exact scan is the right choice while the corpus is small
  and quietly becomes the latency floor once it isn't. HNSW (Malkov & Yashunin, 2016) gives
  ~logarithmic search at >95% recall at these settings.

Vectors are L2-normalised and the metric is inner product, so it is cosine similarity.
Persistence writes to a temp file and atomically renames, so an interrupted save leaves the
previous good index intact.

Ids come from an atomic SQLite sequence, never from `MAX(faiss_id)` — the pointer row is
written *after* the vector is indexed, so deriving ids from that table handed the same id to
concurrent writers.

---

## Layer responsibilities

| Layer | Modules | Owns |
|-------|---------|------|
| Transport | `main.py`, `middleware.py`, `models.py` | HTTP, correlation ids, OpenAI schema |
| Policy | `ml_router.py`, `ml/`, `catalog.py`, `router.py` | Which model answers, and why |
| Optimisation | `cache.py`, `vector_store.py`, `compressor.py`, `embedder.py` | Not paying twice |
| Governance | `security.py`, `governance.py` | Who may call, how much, how often |
| Egress | `proxy.py` | Provider abstraction, failover, cost attribution |
| Persistence | `storage.py`, `telemetry.py` | Durable state |
| Observability | `metrics.py`, `api/analytics.py` | What happened |
| Control | `api/control.py`, `api/admin.py` | Changing behaviour at runtime |

---

## Failure philosophy

Everything degrades **open**. A proxy in a request path that fails closed on an
infrastructure hiccup turns a cache outage into a total outage.

| Dependency down | Behaviour |
|-----------------|-----------|
| Redis | Cache misses, in-process rate limiting; requests still served |
| SQLite write fails | Logged, request unaffected — storage writers never propagate |
| Router artifact missing/corrupt | Keyword fallback |
| Bandit state incompatible | Discarded with a warning, relearns |
| A provider failing | Circuit opens; the router stops selecting it *before* the call |
| All providers for a tier down | Breaker ignored rather than refusing — degraded beats nothing |
| Every deployment in cooldown | `503` (retryable), not `500` |

---

## Technology choices

| Concern | Choice | Why |
|---------|--------|-----|
| Web | FastAPI + uvicorn | Async, OpenAPI for free, minimal ceremony |
| Providers | LiteLLM Router | 100+ providers behind one schema, with retries and fallbacks |
| Embeddings | `all-MiniLM-L6-v2` | 384-d, ~80 MB, fast on CPU, runs locally — prompts never leave the machine |
| ANN | FAISS | Mature, exact and approximate in one library |
| Classifier | NumPy | One matmul at serving time; no extra heavyweight dependency; the artifact is a diffable `.npz` |
| Online policy | LinUCB | Well-understood regret bounds, O(d²) updates, no training loop in the request path |
| Payloads | Redis | TTL eviction and shared state across replicas |
| Metadata | SQLite (WAL) | Zero-ops, transactional, good enough well past the point where you would want Postgres — and a clean migration when you do |
| Metrics | Hand-rolled Prometheus text | Four counters and a histogram do not justify a dependency that can stop the container booting |
| Console | Vanilla JS + Chart.js | No build step, no framework churn, loads instantly |

---

## Scaling notes

<a id="scaling"></a>

**AegisProxy is a single-replica design.** That is a real constraint, not a
tuning parameter, and it is worth being precise about what breaks and what does
not.

### What is shared, and what is not

| State | Location | Shared across replicas? |
|-------|----------|------------------------|
| Cached response payloads | Redis | **Yes** |
| Rate-limit buckets | Redis (atomic Lua) | **Yes** |
| History, pointers, tenants, router events | SQLite on the data volume | Only if the volume is shared |
| ANN vector index | Per-process, on the data volume | **No** — each replica builds its own |
| Bandit weights | Per-process `.npz` | **No** — but see below |

### Running several replicas anyway

It is not *incorrect*. The pointer table self-heals when a replica meets a
vector id it does not hold: no pointer row means the vector is dropped on
sight. Nothing returns a wrong answer.

It is *degraded*:

- **Cache hit rate falls.** A prompt cached by replica A is not in replica B's
  index, so B re-fetches it. With N replicas you get roughly 1/N of the
  semantic hit rate. (Exact-match hits still work, because those come from
  Redis.)
- **Indexes churn.** Both replicas write pointer rows for the same cache key;
  the loser's vector becomes unreferenced and is reclaimed on its next search.
- **SQLite has multiple writers.** WAL handles this on a local volume. It does
  **not** handle it safely over NFS or most network filesystems.

The gateway detects this at startup and logs
`storage.multiple_replicas_detected` with the peer list, and
`/v1/analytics/health` reports it under `deployment`. Silence there means one
replica.

The bandit is the exception that mostly resolves itself: every replica
warm-starts by replaying the shared `router_events` table, so they converge on
the same policy rather than each exploring independently.

### If you need to scale out

Scale **vertically first**. One process handles substantial traffic — the
embedding is the only CPU-heavy step and it is ~3 ms.

For genuine horizontal scale, two components need replacing, and the interfaces
are deliberately narrow enough that each is a module swap rather than a rewrite:

1. **`app/storage.py` → Postgres.** Every query goes through this module; it is
   parameterised SQL with no SQLite-specific syntax outside the schema and the
   `sequences` counter.
2. **`app/vector_store.py` → a shared vector service** (Qdrant, pgvector,
   Weaviate). The interface is four methods: `add`, `search`, `remove_many`,
   `persist`.

Until then, one replica per data volume is the supported configuration.

## Architecture decision records

See [`DECISIONS.md`](../DECISIONS.md) for the full log, and the *Engineering decisions*
section of the README for the ones that shaped v2.
