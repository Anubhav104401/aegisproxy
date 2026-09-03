<div align="center">

# 🛡️ AegisProxy

### **An enterprise LLM gateway that decides — with a trained model — which model should answer.**

[![Tests](https://img.shields.io/badge/tests-413_passing-2ea44f?style=for-the-badge&logo=pytest&logoColor=white)](#-testing)
[![Router lift](https://img.shields.io/badge/router_lift_vs_rules-%2B5.9_pts-2ea44f?style=for-the-badge)](#-the-router-is-a-model-not-a-regex)
[![Docker](https://img.shields.io/badge/deploy-docker_only-2496ED?style=for-the-badge&logo=docker&logoColor=white)](#-quick-start)

[![Python](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](#)
[![LiteLLM](https://img.shields.io/badge/providers-100%2B-orange)](#)
[![FAISS](https://img.shields.io/badge/vector-FAISS_HNSW-4B8BBE)](#)
[![License](https://img.shields.io/badge/license-MIT-yellow)](https://opensource.org/licenses/MIT)

**Semantic caching · Learned routing · Context compression · Per-tenant governance · Full-fidelity telemetry**

</div>

---

```python
client = OpenAI(base_url="http://localhost:8000/v1", api_key="...")   # that's the whole integration
```

One line. Everything below happens automatically.

```
                    ┌──────────────────────────────────────────────────┐
   your app  ─────▶ │  auth → rate limit → budget → embed (once)       │
                    │    → route (ML) → compress → cache lookup        │
                    └───────────────┬──────────────────┬───────────────┘
                                    │ HIT              │ MISS
                              ~60 ms, $0        route to the cheapest
                                    │           model that can do the job
                                    ▼                  ▼
                              your app  ◀────  OpenAI · Anthropic · Gemini
                                                Groq · Mistral · Ollama · …
```

---

## 🚨 Read this first

<table>
<tr><td width="40">🔑</td><td>

**Set `ADMIN_API_KEY` before exposing this anywhere.** One key gates both the control plane *and* the observability data — and request history carries redacted prompt text. Left unset, both are open to anyone who can reach the port. The console shows a banner while it is unset, and `/v1/control/status` reports it.

</td></tr>
<tr><td>📊</td><td>

**The router's 99.3% accuracy is a benchmark number, not a production one.** The bundled labelled set is templated: median 7 words, max 13, no multi-turn prompts, 46% sharing 20 three-word prefixes. **The +5.9 point lift over the keyword baseline is the durable claim** — both policies saw the same easy data. [Full caveat ↓](#%EF%B8%8F-read-these-numbers-narrowly)

</td></tr>
<tr><td>💵</td><td>

**Verify the pricing for your own account.** Rates were checked against provider pages on **2026-09-03** and each catalog entry records `price_checked` + `price_source`. `groq/llama-3.3-70b-versatile` is marked **`unverified`** — Groq no longer publishes a per-token rate for it — and the dashboard flags every figure that depends on it. Enterprise and regional rates differ from list prices.

</td></tr>
<tr><td>🖥️</td><td>

**Single-replica by design.** Redis-backed state (payloads, rate limits) is shared; the vector index and SQLite metadata are per-process. Several replicas on one volume is *safe but degraded* — mainly a lower semantic cache hit rate. The gateway detects it and reports it under `deployment` in `/v1/analytics/health`. [What to replace to scale out ↓](docs/ARCHITECTURE.md#scaling)

</td></tr>
<tr><td>🔌</td><td>

**Models you have no key for are invisible — by design.** The catalog filters itself by configured credentials, so an unset `ANTHROPIC_API_KEY` simply removes the Claude tier from every candidate list: no errors, no dead fallbacks. Add the key and `POST /v1/router/reload`, and the tier appears with no code change. If a provider *rejects* a call — expired key, exhausted credits — LiteLLM fails over cross-provider and **`X-Model-Served`** tells you who actually answered, which is also what the cost is attributed to.

</td></tr>
</table>

---

## ⚡ What makes v2 different

The v1 router was a keyword list. It worked, and it was also the ceiling: every new prompt shape meant another `if`, and it had no idea whether it was right.

<div align="center">

| | v1 | **v2** |
| :-- | :-- | :-- |
| **Routing** | keyword rules | **MiniLM embedding + 32 structural features → calibrated softmax → LinUCB bandit** |
| **Accuracy** | 93.4% | **99.3%** (+5.9 pts) — *on the bundled benchmark, [which is easy](#%EF%B8%8F-read-these-numbers-narrowly)* |
| **Tiers** | simple / complex | **simple / balanced / complex**, from a continuous difficulty score |
| **Learns from use** | ✗ | ✅ every request's cost, latency and 👍/👎 updates the policy |
| **Survives a deploy** | ✗ | ✅ bandit warm-starts by replaying recorded outcomes |
| **Cache index** | flat scan, JSON side-car, O(n) deletes | **ID-mapped ANN, HNSW promotion, O(1) deletes, tombstone + compaction** |
| **Request record** | 12 columns | **full history DB**: routing decision, economics, quality, outcome |
| **Governance** | none | **API keys, budgets, RPM+TPM limits, circuit breakers, PII redaction** |
| **Schema upgrades** | `CREATE TABLE IF NOT EXISTS` | **versioned, transactional, backed-up migrations** |
| **Dashboard** | mock data | **live, 8 pages, with a routing playground** |
| **Tests** | 149 | **413**, incl. a full-pipeline suite that costs nothing to run |

</div>

---

## 🧠 The router is a model, not a regex

```
prompt
  │
  ├─ MiniLM sentence embedding (384-d)  ← already computed for the cache, so routing is free
  ├─ 32 structural features (length, code density, reasoning markers, constraint count, …)
  │
  ▼  416-d input
  ├──► complexity head ──► P(complex), temperature-calibrated
  └──► category head   ──► one of 8 task classes
  │
  ▼
  difficulty score ──► tier ──► candidate models ──► LinUCB bandit ──► chosen model
```

<div align="center">

| Metric | Value |
| :-- | :--: |
| Complexity accuracy | **99.3%** (151/152) |
| Keyword-rule baseline, same split | 93.4% |
| **Lift over rules** | **+5.9 points** |
| Expected calibration error | **0.0058** |
| Task-category accuracy (8 classes) | 99.3% |
| Confusion matrix | `[[75, 1], [0, 76]]` |
| Routing decision latency | **~1–6 ms** |

</div>

> ### ⚠️ Read these numbers narrowly
>
> **The benchmark set is templated, and it is not production traffic.** Measured properties of `benchmarks/prompts_labeled.json`:
>
> - **Median 7 words, maximum 13.** Nothing longer.
> - **Zero multi-line, multi-turn or multi-part prompts.** No code blocks, no pasted stack traces, no conversations.
> - **46% of the set shares one of just 20 three-word prefixes** — `"Debug why my"` (×61), `"What is the"` (×53), `"Implement a simple"` (×42).
> - Perfectly balanced by construction: 500/500 labels, 125 per category.
>
> So 99.3% means *"the model separates these templates almost perfectly."* It is **not** evidence of 99.3% accuracy on real traffic, and the keyword baseline reaching 93.4% on the same data corroborates how separable it is.
>
> Two concrete consequences:
>
> 1. **The lift (+5.9 pts) is the meaningful figure.** Both models saw the same easy data, so the comparison is fair even though the level is inflated.
> 2. **Several structural features are untrained in practice.** `log_tokens_est`, `has_system_msg`, `assistant_turn_ratio`, `code_fence_blocks` and the difficulty score's length term (which saturates at 3,000 tokens) never saw a prompt above 13 words. On long or multi-turn traffic the router is extrapolating, and the **confidence gate — not the classifier — is what keeps that safe**.
>
> **To get a number you can trust, retrain on your own traffic.** The history database exists for exactly this: label real requests through `POST /v1/feedback`, then `python -m app.ml.train --with-feedback`. The trainer re-scores the rule baseline on every run, so the lift stays honest as the data improves.

<details>
<summary><b>Three design choices worth calling out</b></summary>

<br>

**Calibration is load-bearing.** The router escalates when unsure, so "unsure" has to mean something. Temperature scaling (Guo et al., 2017) is fitted on a validation split; the ECE of 0.0058 says the reported confidence tracks reality. A miscalibrated model would silently over- or under-spend.

**The middle tier comes from a score, not the classifier.** The labelled data is binary, so the classifier is binary — asking it for three tiers would be asking for information it does not have. Instead `P(complex)` *anchors* a difficulty score that a per-category prior, prompt length and reasoning-marker density push up or down. That is what lets a short single-constraint coding question land on `balanced` while the same verdict on a long multi-part analysis reaches `complex`. Across a 250-prompt sample: **52% simple / 24% balanced / 24% complex**, projecting to **~46% lower spend** than the frontier tier — a projection from list prices on short prompts, not realised spend.

**Disagreement escalates, never de-escalates.** Below the confidence floor the keyword engine is consulted, and if the two disagree the request goes to the *more* capable tier. Under-routing a hard prompt produces a bad answer the user reads; over-routing costs a fraction of a cent.

</details>

<details>
<summary><b>The bandit — how it keeps learning</b></summary>

<br>

The classifier answers *how hard is this prompt*. It cannot answer *which of my models is currently the best value for this kind of prompt* — that depends on live pricing, provider latency and observed quality, all of which drift.

**Disjoint LinUCB** (Li et al., WWW 2010), Sherman–Morrison rank-1 updates, ~2 µs per observation:

```
score(arm) = θ_arm · x  +  α · √(xᵀ A_arm⁻¹ x)
             └ exploit ┘    └───── explore ─────┘

reward = quality − w_cost · tanh(cost/ref) − w_latency · tanh(latency/ref)
```

`quality` starts at 1.0 for a successful call and is overwritten by real feedback from `POST /v1/feedback` — a thumbs-down on a cheap model teaches it to stop picking that model for that kind of prompt. `tanh` squashing means one 60-second timeout cannot swamp a thousand normal observations.

**It survives deploys.** A cold bandit re-explores from scratch, so on a service that restarts each release that is most of its life. On startup it replays `router_events` (exact — the stored context vectors) and falls back to `history` (intercept-only) for older rows.

</details>

---

## 🏗️ Architecture

```mermaid
flowchart TB
    APP["Your app<br/>(OpenAI SDK)"] --> AUTH

    subgraph GATE["🛡️ AegisProxy"]
        direction TB
        AUTH["Auth · rate limit · budget<br/><i>security.py · governance.py</i>"]
        EMB["Embed once<br/><i>embedder.py</i>"]
        ROUTE["Intelligent router<br/><i>ml_router.py · ml/</i>"]
        COMP["Context compressor<br/><i>compressor.py</i>"]
        CACHE["Semantic cache<br/><i>cache.py</i>"]
        FWD["Upstream forward<br/><i>proxy.py</i>"]

        AUTH --> EMB --> ROUTE --> COMP --> CACHE
        CACHE -- miss --> FWD
    end

    subgraph STORE["💾 State"]
        direction LR
        ANN[("ANN index<br/>flat → HNSW")]
        PTR[("Pointer DB")]
        HIST[("History DB")]
        REDIS[("Redis<br/>payloads")]
    end

    subgraph UP["🌐 100+ providers via LiteLLM"]
        direction LR
        OA["OpenAI"]
        AN["Anthropic"]
        GE["Gemini"]
        GR["Groq · Mistral"]
    end

    CACHE <--> ANN
    CACHE <--> PTR
    CACHE <--> REDIS
    ROUTE --> HIST
    FWD --> OA & AN & GE & GR
    FWD -- "cost · latency · feedback" --> ROUTE

    CACHE -- hit --> APP
    FWD --> APP
```

> **One embedding per request.** The cache needs a vector and so does the router, so it is computed once and shared. The ML router costs **no extra encoder passes** — only a 416-d matmul.

---

## 🗄️ Two databases that make the rest possible

<table>
<tr><th width="50%">📜 History database</th><th width="50%">📍 Pointer database</th></tr>
<tr valign="top"><td>

One row per request — **cache hits included**, because a cached answer is still an answer and any hit-rate that excludes them is wrong in the direction that flatters the product.

Each row carries:
- the **routing decision** — tier, category, calibrated confidence, who decided, whether it escalated and why
- the **economics** — tokens, actual cost, baseline cost, saved
- the **performance** — latency, time-to-first-token, streamed
- the **cache outcome** — hit kind, similarity, compression ratio
- the **result** — status, error class, feedback score

It powers the dashboard, the CSV export, the budget ledger — **and it is the training set the router retrains on.**

</td><td>

The authoritative registry mapping each cache key to its ANN vector id and Redis payload, with TTL, hit count, realised savings, tenant, size and state.

v1 kept this in a JSON side-car that could drift from the index after a crash, and deleting one entry meant rebuilding the whole index.

Now vector ids come from an **atomic SQLite sequence**, deletes are `remove_ids` (or tombstone + compaction on HNSW), expired entries are swept on a schedule, and the cache is **browsable and evictable from the console**.

</td></tr>
</table>

---

## 🚀 Quick Start

> **Docker is the only supported way to run AegisProxy.** No virtualenv, and nothing to download at first boot — the sentence-transformer weights **and** the trained router are baked into the image, so a cold container serves its first request with the ML router already active.

```bash
git clone https://github.com/Anubhav104401/aegisproxy.git && cd aegisproxy
cp .env.example .env          # add at least one provider API key
docker compose up --build
```

Then open **<http://localhost:8000/dashboard>** 🎉

<details>
<summary><b>Verify it came up correctly</b></summary>

<br>

```bash
curl localhost:8000/health     # {"status":"ok","version":"2.0.0"}
curl localhost:8000/ready      # per-dependency readiness
curl localhost:8000/metrics    # Prometheus exposition

# Confirm the ML router loaded (ml.ready should be true, version router-v2)
curl -s localhost:8000/v1/router/info | python -m json.tool
```

</details>

### 🎯 See the router think — without spending anything

```bash
curl -s localhost:8000/v1/router/explain \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Analyze the time complexity of this quicksort and prove the average case."}'
```

```json
{
  "tier": "complex",
  "category": "analytical",
  "confidence": 1.0,
  "model_selected": "openai/gpt-4o",
  "source": "ml+bandit",
  "estimated_cost_usd": 0.013645,
  "explanation": {
    "difficulty": { "score": 0.8821,
      "terms": { "probability": 0.48, "category": 0.2296, "length": 0.0727, "reasoning": 0.11 } },
    "prediction": { "neighbour_agreement": 1.0, "top_signals": ["max_sentence_words", "…"] }
  }
}
```

**No provider is called and nothing is billed.** The dashboard's routing playground is this endpoint with a text box.

### 🎨 Populate the dashboard for a demo

```bash
docker compose exec app python -m scripts.seed_demo --days 7 --requests 1200
docker compose exec app python -m scripts.seed_demo --purge     # remove it again
```

Synthetic rows are tagged, so `--purge` removes all of them without touching real traffic.

---

## 📊 The console

Eight live pages at `/dashboard`. No mock data — everything is read from the running gateway.

<div align="center">

| Page | What it answers |
| :-- | :-- |
| 📈 **Overview** | KPIs with period-over-period deltas and sparklines, traffic/cost/latency/token timeline, tier and model mix, savings breakdown, live feed |
| ⚡ **Live Traffic** | Continuously refreshed request stream with routing source and confidence |
| 🕐 **History** | Full searchable, filterable, paginated record with per-request drill-down and CSV export |
| 🧠 **Router IQ** | Model card (accuracy, calibration, confusion matrix, lift over rules), distributions, bandit arm table, catalog — **and the routing playground** |
| 💾 **Cache & Pointers** | Hit rate, reuse rate, latency avoided, similarity histogram, ANN index state, browsable/evictable pointer explorer |
| 💵 **Cost & Budgets** | Actual spend against the no-routing baseline, per-model economics, per-tenant budget meters |
| 🩺 **System** | Component health, provider circuit breakers, error breakdown, latency percentiles, storage |
| ⚙️ **Settings** | Runtime configuration, applied without a restart |

</div>

**Keyboard:** `Ctrl/⌘+K` command palette · `1`–`8` jump to page · `R` refresh · `T` theme · `A` auto-refresh

Click any request row for the full decision: the probabilities, the structural features that moved the logit, the nearest labelled training prompts as kNN evidence, and 👍/👎 buttons that feed straight back into the bandit. Light and dark are both first-class and follow the OS by default.

---

## 🔐 Enterprise controls

<div align="center">

| Control | Behaviour |
| :-- | :-- |
| 🔑 **API keys & tenants** | Stored only as SHA-256 hashes, compared in constant time. `POST /v1/tenants`; the plaintext is shown exactly once. |
| 👁️ **Observability access** | `ADMIN_API_KEY` gates reads as well as writes — history carries redacted prompt text. `/health`, `/ready`, `/metrics` and the static console stay open; the console prompts for the key. |
| 💰 **Budgets** | Per-tenant daily/monthly caps, soft warning at 80%, hard `402` at the limit. |
| 🚦 **Rate limits** | Redis token bucket (atomic Lua, shared across replicas). **RPM *and* TPM** — tokens charged pre-flight against an estimate, reconciled against real usage, never refunded. |
| 🔌 **Circuit breakers** | Per-provider, consulted at *routing* time — a dead provider costs zero request latency instead of a full timeout on every call. |
| 🕵️ **PII redaction** | Emails, Luhn-checked cards, API keys, JWTs, AWS keys, SSNs, IPs, phone numbers — replaced before anything is persisted. |
| 🗂️ **Schema migrations** | Versioned, forward-only, transactional per step, with an automatic backup before running. |
| 📡 **Observability** | Prometheus `/metrics`, structured JSON logs, correlation ids on every response, optional OpenTelemetry. |

</div>

> **Everything degrades *open*.** If Redis is unreachable or the database is slow, traffic flows. A cache outage must not become a total outage.

---

## 📖 API

<details>
<summary><b>OpenAI-compatible</b></summary>

<br>

`POST /v1/chat/completions` — streaming and non-streaming.

| Response header | Meaning |
| :-- | :-- |
| `X-Cache` / `X-Cache-Kind` | `HIT`/`MISS`, and `exact` or `semantic` |
| `X-Model-Tier` | `simple` · `balanced` · `complex` |
| `X-Model-Selected` | what the router chose |
| `X-Model-Served` | **what actually answered** — differs on failover, and is what cost is attributed to |
| `X-Route-Source` / `X-Route-Confidence` | which policy decided, and how sure it was |
| `X-Cost-USD` / `X-Saved-USD` | this call, and what it avoided |
| `X-Request-ID` | correlation id; matches the history row |

Per-request overrides: `X-AegisProxy-Model-Override`, `X-AegisProxy-No-Compress`.

</details>

<details>
<summary><b>Analytics · Control · Ops</b></summary>

<br>

**Analytics** — `/v1/analytics/{overview,timeseries,models,router,cache,pointers,savings,errors,health,activity,tenants}`

**Control** — `/v1/history`, `/v1/history/{id}`, `/v1/history.csv`, `/v1/feedback`, `/v1/router/{explain,info,reload,train}`, `/v1/cache/{sweep,persist}`, `/v1/tenants`, `/v1/config`, `/v1/breaker/reset`

**Ops** — `/health`, `/ready`, `/metrics`, `/docs`

Full reference: [`docs/API.md`](docs/API.md)

</details>

---

## ⚙️ Configuration

Everything is environment-driven — see [`.env.example`](.env.example) and [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

<div align="center">

| Variable | Default | Purpose |
| :-- | :--: | :-- |
| `ROUTER_ML_ENABLED` | `true` | Use the trained classifier; off falls back to keyword rules |
| `ROUTER_BANDIT_ENABLED` | `true` | Let the bandit choose among candidates and keep learning |
| `ROUTER_BANDIT_WARM_START` | `true` | Replay recorded outcomes into a cold bandit at startup |
| `SIMILARITY_THRESHOLD` | `0.92` | Semantic cache hit threshold (auto-tuned when adaptive is on) |
| `VECTOR_INDEX_KIND` | `auto` | `flat`, `hnsw`, or auto-promote past the threshold |
| `ADMIN_API_KEY` | *(unset)* | **Gates the control plane *and* observability reads** |
| `REDACT_PII` | `true` | Redact before persisting |
| `TEST_MODE` | `false` | Pin every request to the cheapest available model |

</div>

> **Models live in [`config/model_catalog.yaml`](config/model_catalog.yaml).** Adding a provider is a YAML edit: the router picks it up as a candidate, LiteLLM registers it for failover, and the dashboard shows it — no code change. Models whose credential is unset are filtered out of every candidate list automatically.

---

## 🔁 Retraining

The router improves as you use it. Feedback collected through the console (or `POST /v1/feedback` with a corrected `label`) becomes gold training data:

```bash
docker compose exec app python -m app.ml.train --with-feedback
curl -X POST localhost:8000/v1/router/reload
```

Or from the console: **Router IQ → Retrain**. Training runs in a worker thread, the artifact hot-reloads, and the model card updates with the new accuracy and its lift over the rule baseline. The split is stratified and seeded, so re-running on unchanged data reproduces the same numbers — an accuracy change is attributable to a data or code change, not split luck.

---

## 🧪 Testing

```bash
# Unit + integration — no credentials, no cost
docker compose run --rm app python -m pytest tests/ -q

# Everything, including the live-provider suite
docker compose exec app python -m pytest tests/ -q
```

**413 pass with credentials; 391 pass without** (the live suite self-skips). Three layers:

<div align="center">

| Suite | Proves | Cost |
| :-- | :-- | :--: |
| **Unit** | Every module in isolation | free |
| **Integration** (`test_integration.py`) | The whole pipeline through a real HTTP boundary against an OpenAI-compatible **stub upstream** | free |
| **Live** (`test_e2e.py`) | That a real provider's API still behaves as expected | 💵 self-skips without a key |

</div>

The stub is the important one: LiteLLM connects to it over a real socket and cannot tell the difference, so everything below the transport runs exactly as in production. Before it, the integration path was only verified by a suite that needed paid credits and was therefore almost always skipped.

<details>
<summary><b>Tests that exist because they caught real bugs</b></summary>

<br>

- **`test_ids_are_unique_under_concurrency`** — vector ids were derived from `MAX(pointers.faiss_id)`, but the pointer row is written *after* the vector is indexed. Two concurrent writers got the same id, aliasing one cache entry onto another.
- **`test_learns_a_context_free_reward_gap`** — LinUCB without an intercept cannot represent a constant reward offset: with zero-mean contexts `θ·x` averages to zero for every arm, so a 9× reward gap was invisible and the bandit sat at 50/50.
- **`TestHnswDeletes`** — FAISS has no `remove_ids` for graph indexes, so deletes raised and were swallowed. Cache eviction silently stopped reclaiming space at exactly the corpus size HNSW exists to serve.
- **`TestEmbeddingHandoff`** — `cache_result.embedding or embedding` evaluates a NumPy array's truthiness and raises. The mocked cache returns `None`, so it looked fine in tests and broke **every live cache miss**.
- **`TestFailoverAttribution`** — cost was priced against the routed model rather than the one that answered after a cross-provider failover.
- **`test_pointer_hit_count_increments`** — exact-match hits never credited the pointer, making every repeated prompt look like it was never reused.
- **`TestFixtureIsolation`** — mocked tests inherited real state from the live suite via the shared `app` singleton. The first fix popped from `app.state.__dict__`, which Starlette's `State` does not use, so it silently did nothing.

</details>

---

## 📂 Layout

```
app/
├── main.py            # FastAPI app + request pipeline
├── ml_router.py       # the routing brain
├── ml/
│   ├── features.py    # 32 structural features
│   ├── linear.py      # NumPy softmax regression: AdamW, class balance, temperature scaling
│   ├── classifier.py  # composite model + kNN evidence + explainability
│   ├── bandit.py      # LinUCB / Thompson, Sherman-Morrison updates
│   ├── replay.py      # bandit warm-start from recorded history
│   └── train.py       # training CLI
├── catalog.py         # model catalog + routing policy
├── storage.py         # history DB, pointer DB, tenants, router ledger
├── migrations.py      # versioned schema migrations
├── cache.py           # semantic cache orchestration
├── vector_store.py    # ID-mapped ANN, HNSW promotion, tombstone + compaction
├── governance.py      # rate limits, budgets, circuit breakers
├── security.py        # auth + PII redaction
├── metrics.py         # Prometheus exposition
├── proxy.py           # LiteLLM forwarding + failover
└── api/               # admin, analytics, control routers

config/model_catalog.yaml   # models, pricing, routing policy  ← edit this
docs/dashboard/             # the console
benchmarks/compression.py   # measure whether compression pays
scripts/seed_demo.py        # synthetic data for demos
```

---

## 🛠️ Engineering decisions

<details>
<summary><b>Why a hand-rolled NumPy model instead of scikit-learn</b></summary>

<br>

The router needs a linear head on a frozen encoder — one matmul and a softmax at serving time. Implementing it directly keeps another heavyweight dependency out of the image, makes inference ~20 µs, and turns the model into a plain `.npz` that is diffable and versionable. The training loop is still a real one: AdamW with decoupled weight decay, inverse-frequency class weights, label smoothing, early stopping on a held-out split, and post-hoc temperature calibration.

</details>

<details>
<summary><b>Why the keyword router still exists</b></summary>

<br>

It is the cold-start policy when no artifact is present, and the tiebreak when the ML head is below its confidence floor. Deleting it would mean a fresh deployment has no routing at all.

</details>

<details>
<summary><b>Why the model is trained at image build time</b></summary>

<br>

Routing quality becomes a property of the build — reproducible, reviewable in CI, identical across replicas. The artifact lives *outside* the data volume, because an existing volume would shadow anything the image baked in underneath it.

</details>

<details>
<summary><b>Why cache hits count as requests</b></summary>

<br>

They are requests, and they are the ones the product is proudest of. Excluding them would misreport both the hit rate's denominator and the latency distribution.

</details>

<details>
<summary><b>Why compression is measured, not assumed</b></summary>

<br>

It trades an extra summarisation call for a smaller prompt, so whether it pays is an empirical question. `benchmarks/compression.py` measures it: **67% median token reduction, net-positive at ~2.1× return** — but only when each side is priced at its own model. Price the summariser at the primary model's rate and it looks permanently unprofitable, which is a mistake worth not making.

</details>

More in [`DECISIONS.md`](DECISIONS.md) and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## ❓ FAQ

<details>
<summary><b>Does the ML router add latency?</b></summary>
<br>~1–6 ms. The embedding is shared with the cache, so the router itself is one 416-d matmul.
</details>

<details>
<summary><b>What if the model artifact is missing or corrupt?</b></summary>
<br>The router logs a warning and falls back to the keyword engine. The gateway starts and serves either way.
</details>

<details>
<summary><b>Does it work with streaming?</b></summary>
<br>Yes, and streamed requests are fully instrumented — usage, time-to-first-token and cost are recorded when the stream closes, including on client disconnect, because the provider billed for those tokens regardless.
</details>

<details>
<summary><b>Is my prompt data sent anywhere?</b></summary>
<br>No. Embeddings are computed locally with MiniLM; only the final upstream call leaves the machine. Stored previews are redacted, and <code>STORE_PROMPT_PREVIEWS=false</code> stores metadata only.
</details>

<details>
<summary><b>Can I run it without Docker?</b></summary>
<br>It is a normal Python app, but Docker is what is supported and tested — it is what pins the Python version, the model weights and the trained router together.
</details>

---

<div align="center">

### 📚 More

[Architecture](docs/ARCHITECTURE.md) · [Routing](docs/ROUTING.md) · [Dashboard](docs/DASHBOARD.md) · [API](docs/API.md) · [Configuration](docs/CONFIGURATION.md) · [Setup](docs/SETUP.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

[Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Decisions](DECISIONS.md)

**MIT licensed**

</div>
