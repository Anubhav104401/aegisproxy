# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/).

---

## [v2.0.0] — 2026-09-03

The router stops being a keyword list and becomes a trained model. Everything else
in this release exists to support that decision, observe it, or govern it.

### Added — Machine-learned routing

- **`app/ml/`** — a full ML subsystem replacing the rule-based classifier:
  - `features.py`: 32 hand-crafted structural features (length, code density, reasoning
    markers, constraint count, lexical diversity, character entropy, conversation shape).
  - `linear.py`: NumPy-native multinomial logistic regression with AdamW (decoupled weight
    decay), inverse-frequency class weights, label smoothing, early stopping, and
    post-hoc temperature calibration (Guo et al., 2017).
  - `classifier.py`: composite model — MiniLM embedding ⊕ structural features → complexity
    head + 8-class task-category head, plus a kNN exemplar set for explainability.
  - `bandit.py`: disjoint LinUCB (Li et al., WWW 2010) with Sherman-Morrison rank-1
    updates, an optional Thompson-sampling head, and a Johnson–Lindenstrauss context
    projection.
  - `train.py`: seeded, stratified training pipeline that also scores the keyword baseline
    on the same split for a like-for-like comparison.
- **`app/ml_router.py`** — the routing brain: override → classify → difficulty score → tier
  → confidence gate → safety escalation → candidate filter → bandit selection, with the
  full rationale attached to every decision.
- **`app/catalog.py` + `config/model_catalog.yaml`** — models, pricing, tiers, capabilities
  and the routing policy in one editable file. Adding a provider is a YAML edit.
- **Three-tier routing** (`simple` / `balanced` / `complex`) driven by a continuous
  difficulty score rather than the binary classifier, so the middle tier sees real traffic.
- **Online learning**: realised cost, latency and `POST /v1/feedback` scores update the
  bandit's per-arm estimates continuously.
- **Model training at image build time**, so routing quality is a reproducible property of
  the build and identical across replicas.

Measured on a held-out stratified split: **99.3% complexity accuracy** (vs 93.4% for the
keyword baseline, **+5.9 points**), **ECE 0.0058**, 99.3% category accuracy, ~1–6 ms
decision latency.

### Added — Storage

- **History database** — one row per request with the routing decision, economics,
  performance, cache outcome and result. Powers the console, the CSV export, the budget
  ledger and router retraining.
- **Pointer database** — authoritative cache-key → vector-id → payload registry with TTL,
  hit counts, realised savings, tenant and state. Replaces the `.idmap` JSON side-car.
- Tenants, feedback, router-event and provider-health tables; lazy per-path schema
  creation so every entry point works standalone.

### Added — Enterprise controls

- API keys (SHA-256 hashed, constant-time compared) and multi-tenancy.
- Per-tenant daily/monthly budgets with a warning band and a hard `402`.
- Redis token-bucket rate limiting (atomic via Lua) with an in-process fallback.
- Per-provider circuit breakers consulted at routing time.
- PII redaction (emails, Luhn-checked cards, API keys, JWTs, AWS keys, SSNs, IPs, phones).
- Prometheus `/metrics`, `/ready`, correlation ids on every response.

### Added — Console

Complete rewrite of `docs/dashboard/`. Eight live pages replacing the mock-data prototype:
Overview, Live Traffic, History, Router IQ, Cache & Pointers, Cost & Budgets, System,
Settings. Includes a routing playground (dry-run, nothing billed), per-request drill-down
with kNN evidence and feedback buttons, a command palette, keyboard shortcuts, and
first-class light/dark themes.

### Changed

- **Vector store**: `IndexFlatIP` → `IndexIDMap2`, with automatic HNSW promotion past a
  configurable threshold, O(1) `remove_ids` deletes, and atomic index persistence.
- **Semantic cache**: exact-match lookup before semantic, tenant-namespaced keys with
  cross-tenant rejection, self-healing on orphaned vectors, scheduled TTL sweeps.
- **Streaming is now instrumented** — usage, TTFT and cost are recorded when the stream
  closes, including on client disconnect. Streamed traffic was previously invisible in
  every cost and latency figure.
- **Correlation ids are minted before the handler runs**, so the id in the response header
  is the one the history row and router ledger reference.
- **Docker is now the only supported deployment.** The virtualenv was removed; the image
  pins the Python version, embedding weights and trained router together.
- Redis is no longer published to the host by Compose — it is reachable only on the
  Compose network.
- Anthropic pricing corrected to first-party API list prices; catalog is now the primary
  price source with the static table as fallback.

### Added — maturity pass

- **Versioned schema migrations** (`app/migrations.py`). `CREATE TABLE IF NOT EXISTS`
  builds a schema but cannot evolve one - it silently does nothing when a table exists
  with the wrong shape, so an upgrade over an existing database kept the old columns.
  Migrations are numbered, forward-only, transactional per step, idempotent, and take a
  backup before running. A fresh database is created at the baseline and migrated
  forward, so the upgrade path is exercised on every install.
- **Bandit warm-start** (`app/ml/replay.py`). A cold bandit re-explored from scratch on
  every deploy. It now replays `router_events` (exact - the stored context vectors) and
  falls back to `history` (intercept-only) for older rows, so a restart keeps what the
  previous process learned. This also largely resolves bandit divergence across replicas:
  each replays the same shared ledger.
- **Credit-free integration suite** (`tests/test_integration.py`, `tests/stub_provider.py`).
  A real OpenAI-compatible stub served over a real socket. LiteLLM connects to it and
  cannot tell the difference, so the whole pipeline - routing, compression, cache, pointer
  DB, history, metrics, streaming, failure handling - is verified end to end for free.
  23 tests. The live suite still exists for provider-contract questions.
- **HNSW promotion coverage** (`tests/test_vector_index.py`), 25 tests using a small
  dimension and a low threshold to exercise the identical code path in under a second.
- **Compression measurement** (`benchmarks/compression.py`). Compression was carried into
  v2 unmeasured. Measured: 67% median token reduction and net-positive economics
  (~2.1x return on the summarisation call) once each side is priced at its own model.
- **Replica detection.** The gateway records itself against the database and warns when
  it finds peers, because a second replica silently halves the semantic cache hit rate.
  Reported under `deployment` in `/v1/analytics/health`.
- **`OPENAI_BASE_URL` now reaches the LiteLLM Router.** It was a documented setting that
  did nothing; wiring it enables Azure OpenAI, corporate gateways, local vLLM servers and
  the stub upstream above.
- `history.routed_model` records what the router chose, so a failover is a column
  comparison rather than a substring search in `route_reason`.

### Fixed — maturity pass

- **FAISS cannot `remove_ids` on an HNSW index.** Deletes raised and were swallowed as a
  warning, so cache eviction and TTL sweeps silently stopped reclaiming space at exactly
  the corpus size the HNSW promotion exists to serve. Deletes are now tombstoned, filtered
  from every search, and compacted away once they pass 20% of the corpus - and always
  before `persist()`, so nothing tombstoned reaches disk.
- **Exact-match cache hits never incremented the pointer hit count**, so every
  exactly-repeated prompt looked like an entry that was stored and never reused - which is
  precisely the population the cache page's reuse rate exists to identify as waste.
- **`app/telemetry.py` bound the database path at import time**, so any later change to
  `SQLITE_DB_PATH` was ignored: telemetry wrote to one file while `app/storage.py`
  correctly followed the new one. Two writers, two files, rows that appeared to vanish.
- **The live E2E fixture used `os.environ.setdefault`**, which loses to the runtime
  image's own `SQLITE_DB_PATH`, so the app and the assertions read different databases.
- **Mocked tests inherited real state from the live suite.** `app` is a module-level
  singleton; any suite that runs it under a real lifespan leaves a live catalog, breaker
  and rate limiter behind. Seventeen tests passed in isolation and failed in a full run.
  The fixture now clears state before and after - and the first attempt at that popped
  from `app.state.__dict__`, which Starlette's `State` does not use, so it silently did
  nothing. `delattr` is required, and a test pins that.

### Fixed — accuracy and access (post-review pass)

- **Catalog pricing was materially wrong**, and pricing drives every cost and savings
  figure the product reports. Verified against provider pages on 2026-09-03:
  `gpt-4o` was listed at $5/$15 and is $2.50/$10 — and it is the savings baseline, so
  every reported saving was inflated ~2x. `mistral-large` was 4x too high ($2/$6 vs
  $0.50/$1.50). `gemini-1.5-pro` and `gemini-2.0-flash` are **retired** — the former
  returned a live `404 NOT_FOUND`, and a dead model in a fallback chain burns a retry
  before failing over to something that works; both replaced with the 2.5 series.
  Every entry now carries `price_checked` / `price_source`, `groq/llama-3.3-70b` is
  marked `unverified` (Groq no longer publishes a rate for it), and the dashboard flags
  any figure resting on an unverified price.
- **Savings could exceed 100%.** Compression savings were added to the numerator while
  the tokens they removed were never in the baseline denominator, and were priced at a
  hard-coded rate unrelated to the baseline model. A demo window read "102.5% saved".
  The denominator now includes the compression stream and the rate comes from the
  catalog.
- **Observability data was readable with no credentials.** `ADMIN_API_KEY` gated writes
  only, so anyone who could reach the port could read request history including redacted
  prompt text. Reads are now gated by the same key; `/health`, `/ready`, `/metrics` and
  the static console stay open, and the console prompts for the key on a 401.
- **`TPM_LIMIT` was declared but never enforced** — a setting, a database column and an
  API field that did nothing. Now charged pre-flight against an estimate and reconciled
  against real usage, never refunded.
- **`ADMIN_API_KEY=… docker compose up` silently did nothing** — Compose does not forward
  shell variables that the file never references. Security-critical variables are now
  passed through by name, without an unset shell variable clobbering `.env`.
- Router accuracy claims re-framed against the benchmark's measured properties (median 7
  words, max 13, no multi-turn prompts, 46% sharing 20 three-word prefixes). The lift over
  the rule baseline is now presented as the durable figure; the caveat travels with the
  number in the README, the routing docs and the dashboard model card.
- A cost test that hard-coded `0.0125` encoded gpt-4o's old price and failed only when the
  rate was corrected; it now derives the expectation from the rate table.

### Fixed

- **Vector id collision under concurrency.** Ids were derived from
  `MAX(pointers.faiss_id)`, but the pointer row is written *after* the vector is indexed.
  Two concurrent writers could receive the same id and alias one cache entry onto another.
  Now an atomic SQLite sequence, seeded above any existing id on upgrade.
- **LinUCB could not learn a context-free reward gap.** Without an intercept, `θ·x` averages
  to zero for every arm under zero-mean contexts, so a uniformly better model was
  indistinguishable from a uniformly worse one. The intercept now belongs to the bandit.
- **Incompatible persisted bandit state 500'd every routed request.** A changed feature
  layout is now detected on load and the state is discarded with a warning; bandit failures
  degrade to the deterministic policy rather than failing the request.
- **Provider exhaustion was reported as `500`.** LiteLLM raises a bare exception when every
  deployment for a model group is in cooldown; that is now `503` (and timeouts `504`,
  credential failures `401`), so clients retry instead of paging.
- **`range` query parameter shadowed the `range()` builtin** in the analytics module,
  making one endpoint fail at runtime. Now bound to `window` with `alias="range"`.
- **Charts measured their container before layout settled**, rendering doughnuts as
  slivers. Now observed with a `ResizeObserver`.
- **Cost was attributed to the routed model, not the one that answered.** LiteLLM fails
  over across providers transparently; pricing the call against the requested model
  silently misprices every failover. `X-Model-Selected` keeps its meaning (what the router
  chose) and a new `X-Model-Served` header reports what actually answered, which is what
  the cost and the history row are now keyed to.
- **`cache_result.embedding or embedding` raised on the cache-miss path.** `A or B`
  evaluates a NumPy array's truthiness. The mocked cache returns `embedding=None`, so this
  looked fine in tests and failed the moment a real encoder produced an array — every live
  cache miss returned `500`. Found by running the gateway against a real provider.
- Redis `INFO` failure no longer discards a successful cache key count.
- Circuit-breaker time is now injectable, removing a sleep-based flaky test.

---

## [v1.0.1] — 2026-04-10

### Fixed
- **`datetime.utcnow()` deprecation**: Replaced all `datetime.utcnow()` calls with `datetime.now(timezone.utc)` in `app/adaptive.py`, `app/middleware.py`, and `benchmarks/run_benchmark.py` to resolve Python 3.12+ `DeprecationWarning`.
- **FAISS `remove_by_key` correctness**: `IndexFlatIP` does not support `remove_ids()`. `VectorStore.remove_by_key()` now rebuilds the index from remaining vectors (O(n), correct for cache sizes < 100k).
- **FAISS flush atomicity**: `VectorStore.flush()` now removes both the `.index` and `.idmap` files together to prevent on-disk inconsistency.

### Updated
- **Gemini model versions**: Default Gemini routing updated from `gemini-1.5-flash` (simple tier) and `gemini-1.5-pro` (complex tier) to `gemini-2.0-flash` and `gemini-2.5-pro-preview-03-25` respectively.
- **pytest config**: Added `asyncio_default_fixture_loop_scope = "function"` to `pyproject.toml` to suppress pytest-asyncio deprecation warnings.

### Documentation
- Full documentation audit: corrected all stale test counts (84 → 149), fixed response header names (`X-Cache-Hit` → `X-Cache: HIT/MISS`), corrected pipeline order (routing before compression), fixed broken environment variable names in `CONFIGURATION.md` (`CONTEXT_COMPRESSION_THRESHOLD_TOKENS` → `COMPRESS_THRESHOLD`), fixed wrong GitHub URL in `DEPLOYMENT.md`, updated supported version in `SECURITY.md` (0.7.x → 1.0.x), added missing env vars (`COHERE_API_KEY`, `XAI_API_KEY`, `COMPRESS_KEEP_RECENT`, `COMPRESS_SUMMARY_MODEL`, `TEST_MODE`, `ENABLE_OTEL`, etc.), and added internal-doc notices to `PHASES.md`, `PHASE_STUDY_BREAKDOWN.md`, and `STUDY_PREP_PLAN.md`.

---

## [v1.0.0] — 2026-04-07

### Added — Full Multi-Provider Release
- **LiteLLM Gateway integration**: All upstream calls now route through LiteLLM, enabling support for 100+ LLM providers with a single unified interface.
- **Multi-provider model routing**: Users can now specify provider-prefixed models directly in requests (e.g., `groq/llama3-8b-8192`, `gemini/gemini-1.5-pro`, `mistral/mistral-small`, `ollama/llama3`).
- **New environment variables**: `GEMINI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `SIMPLE_MODEL`, `COMPLEX_MODEL` for flexible provider/model configuration.
- **Automatic failover routing**: LiteLLM handles retries and fallback across providers transparently.
- **Universal tool-use support**: Tool/function-call schema translation across all providers via `app/proxy.py`.
- **Failover test suite** (`tests/test_failover.py`) and **tool-use test suite** (`tests/test_tool_use.py`) added.
- **Contributor recognition**: Added Anubhav (@Anubhav104401) as Multi-Provider Integration contributor; updated all team roles.
- **Documentation overhaul**: README, ARCHITECTURE.md, CONFIGURATION.md, and API.md fully updated to reflect LiteLLM gateway, multi-provider flow, and new env vars.
- **Team handoff**: Final project state documented with 149 tests passing and ruff clean.

---

## [v0.8.0] — 2026-03-29

### Added — Phase 8–9: Dashboard & Documentation
- Modular dashboard rebuild: monolithic `dashboard.html` replaced with `docs/dashboard/` containing:
  - `index.html` — page shell with sidebar, header, and 6 page sections
  - `css/style.css` — complete dark-theme design system
  - `js/app.js` — page navigation, API data loading, normalization layer
  - `js/charts.js` — 6 Chart.js charts (requests, models, similarity, latency, cost, hit rate)
  - `js/tables.js` — table rendering with pagination, search, and filters
  - `js/data.js` — mock data and API connection detection
  - `js/ui.js` — toast, modal, sidebar, formatters, clipboard
- Dashboard auto-detects backend at `http://localhost:8000` and falls back to mock data
- `normalizeRequest(r)` function for backend-to-frontend field mapping
- 19 required element IDs for test automation (documented in DASHBOARD.md)
- New documentation:
  - `docs/SETUP.md` — local development setup guide
  - `docs/DASHBOARD.md` — dashboard architecture, pages, element IDs, dev guide
  - `docs/TROUBLESHOOTING.md` — common issues and fixes
- Updated documentation:
  - `README.md` — fixed dashboard references, updated roadmap (all phases complete), new docs table
  - `docs/ARCHITECTURE.md` — added dashboard architecture section, updated build status
  - `docs/API.md` — fixed dashboard endpoint reference
  - `docs/HANDOFF.md` — updated version, fixed dashboard gotcha, updated What's Next
  - `CHANGELOG.md` — added v0.8.0 entry
- Dashboard screenshots added to `docs/assets/`

---

## [v0.7.0] — 2026-03-27

### Added — Phase 7: Testing & Benchmarking Harness
- E2E benchmark runner (`benchmarks/run_benchmark.py`) with three benchmarks:
  - **Cache hit rate**: 50 prompts + paraphrased replays, measures hit rate and speedup factor
  - **Routing accuracy**: All 1000 labeled prompts, measures accuracy ≥85% with confusion matrix
  - **Latency**: 100 requests, measures p50/p95/p99/min/max
- `--dry-run` mode for CI (synthetic fixture data, no live server required)
- Benchmark utility module (`benchmarks/benchmark_utils.py`) with testable functions:
  - `paraphrase()` — synonym-based text paraphrasing
  - `compute_latency_stats()` — p50/p95/p99 percentile computation
  - `compute_routing_accuracy()` — accuracy + confusion matrix calculation
  - `BenchmarkResult` — JSON-serializable results dataclass
- Benchmark results saved to `benchmarks/results/benchmark_YYYYMMDD_HHMMSS.json`
- Output formatting with `rich` (if installed) or plain text fallback
- Hard failure assertions: routing accuracy ≥85%, p95 ≤5000ms, cache hit rate ≥40%
- 15 new benchmark tests (`tests/test_benchmarks.py`)
- CI `benchmark-dry-run` job in GitHub Actions
- Benchmark documentation (`benchmarks/README.md`)

---

## [v0.6.0] — 2026-03-27

### Added — Phase 6: Adaptive Thresholds & Cache Invalidation
- Adaptive similarity threshold auto-tuning based on telemetry cache hit rates (`app/adaptive.py`)
  - `ThresholdManager` class with SQLite-backed `threshold_history` table
  - Hit rate > 60% → raise threshold by 0.01 (cap at 0.98)
  - Hit rate < 20% → lower threshold by 0.01 (floor at 0.70)
  - `get_active_threshold()` helper for runtime threshold resolution
- `GET /v1/threshold` endpoint — returns current threshold, baseline, and last evaluation time
- `POST /v1/threshold/evaluate` endpoint — manually triggers threshold evaluation
- Cache invalidation API:
  - `DELETE /v1/cache` — flush entire cache (FAISS vectors + Redis keys), idempotent
  - `DELETE /v1/cache/{key}` — invalidate a specific cached entry
  - `GET /v1/cache/stats` — returns vector count, Redis key count, and active similarity threshold
- `VectorStore.flush()` method — resets index, clears id_map, removes persisted files
- `VectorStore.remove_by_key()` method — targeted vector removal via FAISS `remove_ids`
- `SemanticCache.invalidate()`, `SemanticCache.flush()`, and `SemanticCache.stats()` methods
- Optional `threshold` parameter on `SemanticCache.lookup()` for adaptive override
- 4 new config settings: `ADAPTIVE_THRESHOLD_ENABLED`, `ADAPTIVE_THRESHOLD_WINDOW`, `ADAPTIVE_THRESHOLD_MIN`, `ADAPTIVE_THRESHOLD_MAX`
- 15 new tests: 8 adaptive threshold tests + 7 cache invalidation tests (69 total)

---

## [v0.5.0] — 2026-03-27

### Added — Phase 5: Telemetry Layer
- SQLite-based per-request telemetry with WAL mode for concurrent writes
- `GET /v1/telemetry` endpoint with pagination (limit, offset)
- `GET /v1/telemetry/summary` endpoint with aggregated stats (cache hit rate, avg latency, total cost, p95 latency)
- Per-model cost estimation via `app/costs.py`
- Request middleware (`app/middleware.py`) for telemetry state tracking
- `TelemetryDB` class and `TelemetryRecord` dataclass for OOP usage
- 5 telemetry tests: write/read, summary, cost estimation, dedup, total requests

### Fixed
- Config property aliases for `context_compression_threshold_tokens` and `compression_min_turns`
- 9 lint errors fixed (import sorting, trailing newlines across multiple files)

---

## [v0.4.0] — 2026-03-27

### Added — Phase 4: Context Compressor
- Context compression for long conversations via LLM summarization (`app/compressor.py`)
- `count_tokens()` function using tiktoken for model-specific token counting
- `should_compress()` convenience function for threshold checking
- `compress_context()` async function that summarizes older turns while preserving system messages and recent turns
- `X-AegisProxy-No-Compress` request header to skip compression
- `X-Compressed` and `X-Compression-Ratio` response headers
- Configurable thresholds: `CONTEXT_COMPRESSION_THRESHOLD_TOKENS` (default: 2000) and `COMPRESSION_MIN_TURNS` (default: 6)
- Silent fallback to uncompressed messages on any compression error
- Compression test conversation fixtures (`tests/fixtures/compression_test_conversations.json`)
- 5 compressor tests: token counting, thresholds, fallback, system message preservation

---

## [v0.3.0] — 2025-03-25

### Added — Phase 3: Model Router
- Rule-based complexity classifier using tiktoken token counting and keyword signals
- Model tier routing: SIMPLE → gpt-3.5-turbo, COMPLEX → gpt-4o (OpenAI)
- Anthropic support: SIMPLE → claude-3-haiku, COMPLEX → claude-3-opus
- `X-AegisProxy-Model-Override` request header to force a specific model
- `X-Model-Tier` and `X-Model-Selected` response headers
- Routing configuration via `config/routing_rules.yaml`
- 1000-prompt labeled benchmark dataset (`benchmarks/prompts_labeled.json`)
- OpenAI response fixture files for success and error scenarios
- 18 router tests including ≥85% accuracy validation on labeled set

### Fixed
- `get_settings()` now uses `@lru_cache` (was re-reading .env on every call)
- `VectorStore._id_map` now persisted alongside FAISS index as `.idmap` file
- `HealthResponse.version` updated from `0.1.0` to `0.3.0`
- `.env.example` now includes `OPENAI_BASE_URL`
- CI workflow now sets `OPENAI_API_KEY` env var for test execution
- Added `numpy` as explicit dependency in `requirements.txt`

---

## [v0.2.0] — 2025-03-25

### Added — Phase 2: Semantic Cache
- Embedding service using all-MiniLM-L6-v2 (loaded at startup via FastAPI lifespan)
- FAISS IndexFlatIP for cosine similarity search on normalized vectors
- Redis-backed cache store with configurable TTL (default: 24 hours)
- Semantic cache orchestrator: cache lookup → cache hit/miss → cache store
- Thread-safe FAISS index writes via `threading.Lock`
- FAISS/Redis sync handling (expired Redis entries don't cause KeyError)
- Configurable similarity threshold (default: 0.92, from `.env`)
- Cache bypass for streaming requests
- `X-Cache-Hit` response header
- 14 cache tests covering VectorStore, SemanticCache, and endpoint integration

---

## [v0.1.0] — 2025-03-25

### Added — Phase 1: Core Proxy (Passthrough)
- `POST /v1/chat/completions` endpoint with OpenAI-compatible schema
- Pydantic request/response models matching the OpenAI API spec
- Upstream forwarding to OpenAI via openai-python SDK
- Streaming SSE passthrough for `stream=True` requests
- Error propagation: upstream 4xx/5xx errors surface correctly to the caller
- `GET /health` endpoint returning `{"status":"ok","version":"..."}`
- 12 proxy tests covering health, completions, streaming, and error scenarios

---

## [v0.0.1] — 2025-03-25

### Added — Phase 0: Architecture & Repository Setup
- Repository skeleton with project structure
- `docs/ARCHITECTURE.md` — system design and component diagram
- `DECISIONS.md` — Architecture Decision Records (ADR-001 through ADR-004)
- `.env.example` with all configuration variables
- `docker-compose.yml` with app and Redis services
- `Dockerfile` for Python 3.11 slim container
- GitHub Actions CI pipeline (`ci.yml`) — ruff lint + pytest
- `CONTRIBUTING.md` — development setup and PR guidelines
- `pyproject.toml` — ruff configuration (line length 120)
- Stub files for future phases: compressor, telemetry, middleware
