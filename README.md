<div align="center">

```
        ╔═══════════════════════════════════════════════════════════╗
        ║                                                           ║
        ║      █▀▀█ █▀▀ █▀▀▀ ▀█▀ █▀▀   █▀▀█ █▀▀█ █▀▀█ █ █ █▀▀█      ║
        ║      █▄▄█ █▀▀ █ ▀█  █  ▀▀█   █▄▄█ █▄▄▀ █  █ ▄▀▄ █▄▄█      ║
        ║      ▀  ▀ ▀▀▀ ▀▀▀▀ ▀▀▀ ▀▀▀   ▀    ▀ ▀▀ ▀▀▀▀ ▀ ▀ ▀  ▀      ║
        ║                                                           ║
        ║        the gateway that decides — with a trained          ║
        ║           model — which model should answer               ║
        ║                                                           ║
        ╚═══════════════════════════════════════════════════════════╝
```

[![Tests](https://img.shields.io/badge/tests-389_passing-2ea44f?style=for-the-badge&logo=pytest&logoColor=white)](#-testing)
[![Router lift](https://img.shields.io/badge/router_lift_vs_rules-%2B5.9_pts-2ea44f?style=for-the-badge)](#-the-router-is-a-model-not-a-regex)
[![Models](https://img.shields.io/badge/models-13_probed_live-0969da?style=for-the-badge)](#-the-model-roster)
[![Docker](https://img.shields.io/badge/deploy-docker_only-2496ED?style=for-the-badge&logo=docker&logoColor=white)](#-quick-start)

[![Python](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)](#)
[![FastAPI](https://img.shields.io/badge/FastAPI-async-009688?logo=fastapi&logoColor=white)](#)
[![LiteLLM](https://img.shields.io/badge/providers-100%2B-orange)](#)
[![FAISS](https://img.shields.io/badge/vector-FAISS_HNSW-4B8BBE)](#)
[![Calibration](https://img.shields.io/badge/ECE-0.0058-8b5cf6)](#calibration-is-load-bearing)
[![License](https://img.shields.io/badge/license-MIT-yellow)](https://opensource.org/licenses/MIT)

**Semantic caching · Learned routing · Reasoning-aware · Per-tenant governance · Full-fidelity telemetry**

</div>

---

## One line to adopt it

```python
client = OpenAI(base_url="http://localhost:8000/v1", api_key="...")   # that is the entire integration
```

Your app still thinks it is talking to OpenAI. Everything below happens on the way through.

```
   your app
      │
      │  POST /v1/chat/completions        ← ordinary OpenAI JSON
      ▼
 ┌────────────────────────────────────────────────────────────────────┐
 │  ①  authenticate  ②  rate limit  ③  budget                         │
 │  ④  embed ONCE ──────────────┬──────────────────┐                  │
 │                              │                  │                  │
 │                    ⑤ ROUTE (ML + bandit)   ⑥ CACHE LOOKUP          │
 │                              │                  │                  │
 │                              │            ┌─────┴─────┐            │
 │                              │          HIT         MISS           │
 │                              │           │            │            │
 │                              │      ~60 ms, $0        │            │
 │                              └────────────┼───────────┘            │
 │                                           ▼                        │
 │                          ⑦ cheapest model that can do the job      │
 └────────────────────────────────────────────────────────────────────┘
      │
      ▼
   Gemini · Groq · Mistral · OpenAI · Anthropic · Ollama · 100+ more
```

<div align="center">

**One embedding. Two consumers. Zero extra encoder passes.**
The cache needed a vector; the router borrows it. That is why intelligent routing costs ~20 µs, not 5 ms.

</div>

---

## 🚨 Read this first

<table>
<tr><td width="42" align="center">🔑</td><td>

**Set `ADMIN_API_KEY` before exposing this anywhere.** One key gates both the control plane *and* the observability data — and request history carries redacted prompt text. Left unset, both are open to anyone who can reach the port. The console shows a banner while it is unset, and `/v1/control/status` reports it as a warning.

</td></tr>
<tr><td align="center">💸</td><td>

**Ten of thirteen prices are `unverified`.** Groq publishes no public per-token rate; the Gemini and Mistral figures were not confirmed against a provider page. Only the three OpenAI entries carry a checked date. **Every cost and savings number involving the other ten is indicative**, and the dashboard says so in three separate places. Set `price_checked` once you confirm your own rates — [why this matters ↓](#-the-money-maths)

</td></tr>
<tr><td align="center">📊</td><td>

**The 99.3% accuracy is a benchmark number, not a production one.** The bundled labelled set is templated: median 7 words, max 13, no multi-turn prompts, 46% sharing 20 three-word prefixes. **The +5.9 point lift over the keyword baseline is the durable claim** — both policies saw the same easy data. [Full caveat ↓](#-read-these-numbers-narrowly)

</td></tr>
<tr><td align="center">🧠</td><td>

**Some models are `reasoning: true` — they can return an empty answer with a 200 status.** They spend the completion budget thinking before emitting text, so a small `max_tokens` yields *nothing visible*. The catalog flags them, and the console explains it instead of showing a blank box. This is not a bug in the gateway; it is a property of the model. [How it is handled ↓](#-reasoning-models-the-trap-that-looks-like-a-bug)

</td></tr>
<tr><td align="center">🖥️</td><td>

**Single-replica by design.** Redis-backed state (payloads, rate limits) is shared; the vector index and SQLite metadata are per-process. Several replicas on one volume is *safe but degraded* — mainly a lower cache hit rate. The gateway detects it at startup and reports it under `deployment` in `/v1/analytics/health`.

</td></tr>
<tr><td align="center">🔌</td><td>

**Models you have no key for are invisible — by design.** The catalog self-filters on configured credentials, so an unset `ANTHROPIC_API_KEY` simply removes the Claude tier from every candidate list: no errors, no dead fallbacks. Add the key, `POST /v1/router/reload`, and the tier appears with no code change.

</td></tr>
</table>

---

## 💰 The problem, in three wastes

You are building on an LLM. Your users ask:

```
  "hi"                          ← 1 token of thought required
  "what's the capital of France?"  ← 2 tokens of thought required
  "Analyse this 400-line function, find the race condition,
   prove why it happens, and propose three fixes with trade-offs."
                                ← genuinely hard
```

Send all three to a frontier model and you pay frontier prices for all three.

<div align="center">

| Waste | What it looks like | What it costs |
| :-- | :-- | :-- |
| **Over-powered models** | `gpt-4o` answering *"hi"* | Frontier price for a 2-token answer |
| **Answering the same thing twice** | An agent loop asking the same question 400×/day | You pay 400 times |
| **Re-sending the conversation** | Turn 30 ships turns 1–29 again | You pay for turn 1 thirty times |

</div>

And underneath all three: **you cannot see any of it.** The provider's bill is one number at the end of the month.

### What AegisProxy does about it

<div align="center">

| Waste | Mechanism | Where |
| :-- | :-- | :-- |
| Over-powered models | **ML router** — a trained classifier judges difficulty; a contextual bandit picks the cheapest capable model | [`app/ml_router.py`](app/ml_router.py) |
| Repeated questions | **Semantic cache** — matches on *meaning*, not on bytes | [`app/cache.py`](app/cache.py) |
| Long conversations | **Context compressor** — summarises old turns, keeps recent ones verbatim | [`app/compressor.py`](app/compressor.py) |
| No visibility | **History database + 8-page live console** | [`app/storage.py`](app/storage.py) |
| Runaway spend | **Per-tenant budgets, RPM+TPM limits, circuit breakers** | [`app/governance.py`](app/governance.py) |
| Provider outages | **Cross-provider failover with correct cost attribution** | [`app/proxy.py`](app/proxy.py) |

</div>

---

## 🧠 The router is a model, not a regex

v1 routed with a keyword list. It worked, and it was also the ceiling: every new phrasing meant another `if`, it had no idea whether it was right, and it could only ever say two things.

```
                    "Debug why my auth middleware drops the session cookie"
                                          │
              ┌───────────────────────────┴───────────────────────────┐
              ▼                                                       ▼
  ┌───────────────────────┐                          ┌────────────────────────────┐
  │  MiniLM encoder       │                          │  32 structural features    │
  │  FROZEN · 384-d       │                          │  pure Python + NumPy       │
  │  captures MEANING     │                          │  captures EFFORT IMPLIED   │
  └───────────┬───────────┘                          └──────────────┬─────────────┘
              └──────────────────────┬───────────────────────────────┘
                                     ▼
                      ╔══════════════════════════════╗
                      ║   416-number input vector    ║
                      ╚══════════════┬═══════════════╝
                     ┌───────────────┴───────────────┐
                     ▼                               ▼
        ┌─────────────────────────┐    ┌──────────────────────────┐
        │  COMPLEXITY HEAD        │    │  CATEGORY HEAD           │
        │  softmax · 2 classes    │    │  softmax · 8 classes     │
        │  temperature-calibrated │    │  analytical, code, …     │
        └───────────┬─────────────┘    └────────────┬─────────────┘
                    └──────────────┬────────────────┘
                                   ▼
                  ┌────────────────────────────────────┐
                  │   DIFFICULTY SCORE   ∈ [0, 1]      │
                  │   probability (anchor, not a term) │
                  │ + category prior                   │
                  │ + normalised log tokens            │
                  │ + reasoning-marker density         │
                  └────────────────┬───────────────────┘
                                   ▼
        < 0.32 ─── simple ───│─── 0.32–0.72 balanced ───│─── ≥ 0.72 complex
                                   ▼
                    candidate models from the catalog
                    (credentials · tier · tools · vision ·
                     context window · circuit breakers)
                                   ▼
                  ┌────────────────────────────────────┐
                  │   LinUCB CONTEXTUAL BANDIT         │
                  │   learns from realised cost,       │
                  │   latency and 👍/👎 feedback        │
                  └────────────────┬───────────────────┘
                                   ▼
                            CHOSEN MODEL
```

### Measured

<div align="center">

| Metric | Value |
| :-- | :--: |
| Complexity accuracy | **99.3%** (151/152) |
| Keyword-rule baseline, same split | 93.4% |
| **Lift over rules** | **+5.9 points** |
| Expected calibration error | **0.0058** |
| Calibration temperature | 0.3797 |
| Task-category accuracy (8 classes) | 99.3% |
| Confusion matrix | `[[75, 1], [0, 76]]` |
| Input dimensions | 416 (384 embedding + 32 structural) |
| kNN evidence exemplars | 600 |
| Decision latency | **~1–6 ms** |

</div>

> The single error in that confusion matrix is **in the safe direction** — one `simple` prompt called `complex`. Zero hard prompts were under-routed. That asymmetry is designed, not lucky: see [the confidence gate](#three-design-choices-worth-calling-out).

---

### ⚠️ Read these numbers narrowly

**The benchmark set is templated, and it is not production traffic.** Measured properties of `benchmarks/prompts_labeled.json`:

- **Median 7 words, maximum 13.** Nothing longer.
- **Zero multi-line, multi-turn or multi-part prompts.** No code blocks, no pasted stack traces.
- **46% of the set shares one of just 20 three-word prefixes** — `"Debug why my"` (×61), `"What is the"` (×53), `"Implement a simple"` (×42).
- Perfectly balanced by construction: 500/500 labels, 125 per category.

So 99.3% means *"the model separates these templates almost perfectly."* It is **not** evidence of 99.3% accuracy on real traffic, and the keyword baseline reaching 93.4% on the same data corroborates how separable it is.

Two concrete consequences:

1. **The lift (+5.9 pts) is the meaningful figure.** Both models saw the same easy data, so the comparison is fair even though the level is inflated.
2. **Several structural features are untrained in practice.** `log_tokens_est`, `has_system_msg`, `assistant_turn_ratio`, `code_fence_blocks` and the difficulty score's length term (which saturates at 3,000 tokens) never saw a prompt above 13 words. On long or multi-turn traffic the router is extrapolating, and the **confidence gate — not the classifier — is what keeps that safe**.

**To get a number you can trust, retrain on your own traffic.** The history database exists for exactly this: label real requests through `POST /v1/feedback`, then `python -m app.ml.train --with-feedback`. The trainer re-scores the rule baseline on every run, so the lift stays honest as the data improves.

---

## 🔬 How a decision is actually made

Two prompts, traced end to end. Every number below is what the code computes.

<table>
<tr><th width="50%">🟢 "hi there, thanks!"</th><th width="50%">🔴 "Analyse the trade-offs between event sourcing and CRUD, step by step, and prove the consistency guarantees."</th></tr>
<tr valign="top"><td>

```
P(complex)         0.01
category           conversational (0.05)
tokens             6
reasoning markers  0
```

| Term | Calculation | Value |
| :-- | :-- | --: |
| floor | — | 0.080 |
| probability | 0.40 × 0.01 | 0.004 |
| category | 0.28 × 0.05 | 0.014 |
| length | 0.16 × log(6)/log(3001) | 0.036 |
| reasoning | 0.11 × 0 | 0.000 |
| **TOTAL** | | **0.134** |

```
0.134  <  0.32   →   ★ SIMPLE
```

→ routed to `groq/qwen/qwen3.8-27b`
→ answered in **0.4 s**

</td><td>

```
P(complex)         0.99
category           analytical (0.82)
tokens             24
reasoning markers  3  ("trade-off",
                       "step by step",
                       "prove that")
```

| Term | Calculation | Value |
| :-- | :-- | --: |
| floor | — | 0.080 |
| probability | 0.40 × 0.99 | 0.396 |
| category | 0.28 × 0.82 | 0.230 |
| length | 0.16 × log(24)/log(3001) | 0.064 |
| reasoning | 0.11 × min(1, 3/3) | 0.110 |
| **TOTAL** | | **0.880** |

```
0.880  ≥  0.72   →   ★ COMPLEX
```

→ routed to `groq/openai/gpt-oss-120b`
→ 7,587-character analysis

</td></tr>
</table>

<div align="center">

**`difficulty()` returns the score *and* the per-term breakdown**, which is what the console renders — so you can see exactly which signal pushed a prompt over a threshold.

</div>

<details>
<summary><b>Three design choices worth calling out</b></summary>

<br>

**Calibration is load-bearing.** The router escalates when unsure, so "unsure" has to mean something. Temperature scaling (Guo et al., 2017) is fitted on a validation split; the measured ECE of **0.0058** says the reported confidence tracks reality to within about half a percentage point. A miscalibrated model would silently over- or under-spend. This is the piece most projects skip.

**The middle tier comes from a score, not the classifier.** The labelled data is binary, so the classifier is binary — asking it for three tiers would be asking for information it does not have. Instead `P(complex)` *anchors* a difficulty score that a per-category prior, prompt length and reasoning-marker density push up or down.

Why an anchor rather than a linear term? A well-fitted binary classifier on separable data pins its output near 0 or 1. Used linearly it would just reproduce the binary split and **the middle tier would never fire**. As a floor, a "simple" verdict starts at 0.08 and a "complex" verdict starts at 0.48 — *inside* the balanced band — and the other three terms decide whether it climbs.

**Disagreement escalates, never de-escalates.** Below the confidence floor (`min_confidence: 0.62`) the keyword engine is consulted, and if the two disagree the request goes to the *more* capable tier. Under-routing a hard prompt produces a bad answer the user reads; over-routing costs a fraction of a cent.

</details>

<details>
<summary><b>The bandit — how it keeps learning after deployment</b></summary>

<br>

The classifier answers *how hard is this prompt*. It cannot answer *which of my models is currently the best value for this kind of prompt* — that depends on live pricing, provider latency and observed quality, all of which drift.

**Disjoint LinUCB** (Li et al., WWW 2010), Sherman–Morrison rank-1 updates, ~2 µs per observation:

```
score(arm) = θ_arm · x  +  α · √(xᵀ A_arm⁻¹ x)
             └ exploit ┘    └───── explore ─────┘

reward = quality − w_cost · tanh(cost/ref) − w_latency · tanh(latency/ref)
```

`quality` starts at 1.0 for a successful call and is overwritten by real feedback from `POST /v1/feedback` — a thumbs-down on a cheap model teaches it to stop picking that model for that kind of prompt. `tanh` squashing means one 60-second timeout cannot swamp a thousand normal observations.

**Bootstrap — play each arm once.** On a cold bandit every untried arm's `A⁻¹` is the *same* scaled identity, so `√(xᵀA⁻¹x)` is **bit-identical** across arms and every score ties exactly. `max()` then resolves that tie by dict insertion order — which traces back to the order models appear in a YAML file. A config file's line ordering was deciding live routing. Bootstrapping removes that, and is the condition under which LinUCB's regret bound is actually stated.

**It survives deploys.** A cold bandit re-explores from scratch, so on a service that restarts each release that is most of its life. On startup it replays `router_events` (exact — the stored context vectors) and falls back to `history` (intercept-only) for older rows.

**Why not Thompson sampling?** It is implemented and one config value away. LinUCB is the default because it is *deterministic* — the same prompt routes the same way twice, which is far easier to debug and to explain to a customer.

</details>

<details>
<summary><b>The 32 structural features, in full</b></summary>

<br>

The embedding captures **what the prompt is about**. These capture **how much work it implies** — signals that stay meaningful for prompts semantically unlike anything in the training set, which is exactly where a pure-embedding classifier degrades.

| # | Feature | Signals |
| --: | :-- | :-- |
| 1–3 | `log_chars`, `log_words`, `log_tokens_est` | Raw size |
| 4–6 | `avg_word_len`, `log_sentences`, `max_sentence_words` | Density and structure |
| 7–9 | `question_marks`, `has_question_word`, `starts_with_question_word` | Interrogative shape |
| 10–11 | `heavy_verb_count`, `heavy_verb_leading` | analyse, debug, refactor, prove, optimise… (30 verbs) |
| 12 | `light_marker_hits` | greetings, thanks, "what is the capital" |
| 13 | `reasoning_marker_hits` | **feeds the difficulty score directly** — "step by step", "trade-off", "big O", "prove that" |
| 14 | `constraint_marker_hits` | "and also", "make sure", "requirements:" |
| 15–18 | `code_fence_blocks`, `inline_code_spans`, `code_symbol_ratio`, `identifier_hits` | Real code vs prose about code |
| 19–21 | `digit_ratio`, `upper_ratio`, `punct_ratio` | Character composition |
| 22–24 | `log_newlines`, `bullet_items`, `numbered_items` | Enumerated, multi-part requests |
| 25 | `url_count` | External references |
| 26–27 | `lexical_diversity`, `stopword_ratio` | Information density |
| 28 | `char_entropy` | Shannon entropy — boilerplate is low, code and dense prose are high |
| 29–31 | `log_turns`, `has_system_msg`, `assistant_turn_ratio` | Conversation shape |
| 32 | `long_word_ratio` | Technical vocabulary |

🔑 **The order of `FEATURE_NAMES` is load-bearing.** It defines the column layout of the structural block; reordering it without retraining silently corrupts every prediction. The trainer stores the list *inside* the artifact for exactly that reason.

</details>

---

## 🗂️ The model roster

**Every entry below was probed with a real completion on 2026-09-04.** A dead entry is worse than a missing one: it burns a retry and a timeout before failing over to something that works.

<div align="center">

### 🟢 simple — short factual answers, greetings, classification

| Model | Provider | $/1M in · out | Latency | Price |
| :-- | :-- | --: | --: | :-- |
| **`qwen/qwen3.8-27b`** ⚡ | Groq | 0.15 · 0.60 | 250 ms | ⚠️ unverified |
| `groq/compound-mini` | Groq | 0.20 · 0.80 | 350 ms | ⚠️ unverified |
| `gemini-3.1-flash-lite` | Gemini | 0.10 · 0.40 | 500 ms | ⚠️ unverified |
| `ministral-3b-latest` | Mistral | 0.04 · 0.04 | 400 ms | ⚠️ unverified |
| `ministral-8b-latest` | Mistral | 0.10 · 0.10 | 600 ms | ⚠️ unverified |
| `gemini-3.5-flash` 🧠 | Gemini | 0.30 · 2.50 | 900 ms | ⚠️ unverified |
| `gpt-4o-mini` | OpenAI | 0.15 · 0.60 | 600 ms | ✅ 2026-09-03 |
| `gpt-3.5-turbo` | OpenAI | 0.50 · 1.50 | 500 ms | ✅ 2026-09-03 |
| `ollama/llama3.2` | local | 0 · 0 | 1200 ms | opt-in |

### 🔵 balanced — everyday work: drafting, moderate code, summarisation

| Model | Provider | $/1M in · out | Latency | Price |
| :-- | :-- | --: | --: | :-- |
| **`groq/compound-mini`** ⚡ | Groq | 0.20 · 0.80 | 350 ms | ⚠️ unverified |
| `openai/gpt-oss-120b` 🧠 | Groq | 0.60 · 2.40 | 700 ms | ⚠️ unverified |
| `ministral-8b-latest` | Mistral | 0.10 · 0.10 | 600 ms | ⚠️ unverified |
| `mistral-medium-latest` | Mistral | 0.40 · 2.00 | 1500 ms | ⚠️ unverified |
| `gemini-3.5-flash` 🧠 | Gemini | 0.30 · 2.50 | 900 ms | ⚠️ unverified |
| `gemini-flash-latest` 🧠 | Gemini | 0.30 · 2.50 | 1100 ms | ⚠️ unverified |
| `gpt-4o-mini` | OpenAI | 0.15 · 0.60 | 600 ms | ✅ 2026-09-03 |
| `gpt-4o` | OpenAI | 2.50 · 10.00 | 2100 ms | ✅ 2026-09-03 |

### 🟠 complex — multi-step reasoning, architecture, hard debugging

| Model | Provider | $/1M in · out | Latency | Price |
| :-- | :-- | --: | --: | :-- |
| **`openai/gpt-oss-120b`** ⚡🧠 | Groq | 0.60 · 2.40 | 700 ms | ⚠️ unverified |
| `mistral-medium-latest` | Mistral | 0.40 · 2.00 | 1500 ms | ⚠️ unverified |
| `gemini-pro-latest` 🧠 | Gemini | 1.25 · 10.00 | 2400 ms | ⚠️ unverified |
| `gemini-3.5-flash` 🧠 | Gemini | 0.30 · 2.50 | 900 ms | ⚠️ unverified |
| `gpt-4o` | OpenAI | 2.50 · 10.00 | 2100 ms | ✅ 2026-09-03 |

**⚡ fastest in tier · 🧠 reasoning model · ⚠️ price not confirmed against a provider page**

</div>

> **Adding a provider is a YAML edit.** The router picks it up as a candidate, LiteLLM registers it for failover, and the dashboard shows it — **no code change**. See [`config/model_catalog.yaml`](config/model_catalog.yaml).

<details>
<summary><b>Models deliberately excluded, and why</b></summary>

<br>

| Model | Excluded because |
| :-- | :-- |
| `qwen/qwen3.6-27b` (Groq) | **Leaks raw `<think>…` into `content`** instead of separating it into reasoning tokens. That text would land verbatim in the user's answer *and in the semantic cache*. |
| `llama-3.3-70b-versatile` (Groq) | Genuinely retired — 404 "model does not exist" |
| `gemini-2.5-flash` / `gemini-2.5-pro` | 404 — *"no longer available to new users"* |
| `mistral-large-latest` | *"This model is not available in your tier"* |
| `mistral-small-latest` | 429 under load on this tier |
| `anthropic/*` | No key configured — filtered out automatically, which is correct behaviour |

</details>

---

## 🧠 Reasoning models: the trap that looks like a bug

Some modern models emit **internal reasoning tokens before any visible text.** Ask one a question with a modest `max_tokens` and you get this:

```
max_tokens=64  →  content: ''
                  completion_tokens: 61
                  reasoning_tokens: 61        ← the entire budget
                  text_tokens: 0              ← nothing left for you
```

**The provider returns HTTP 200 with an empty string.** Every layer behaves correctly — routed, forwarded, priced, recorded — and the user sees nothing. A success status with no content is indistinguishable from a broken UI unless something inspects the token breakdown.

AegisProxy handles it in two places:

<div align="center">

| Layer | Behaviour |
| :-- | :-- |
| **Catalog** | `reasoning: true` on affected models, surfaced as a 🧠 badge in the catalog table |
| **Console** | Reads `usage.completion_tokens_details.reasoning_tokens` and **explains** rather than rendering a blank box |

</div>

> *"The model returned no visible text. It spent all 61 completion tokens on internal reasoning — this is a reasoning model, and the answer was truncated before any output was produced. Raise `max_tokens`, or route to a non-reasoning model for short answers."*

---

## 🏗️ Architecture

```mermaid
flowchart TB
    APP["Your app<br/>(OpenAI SDK)"] --> AUTH

    subgraph GATE["🛡️ AegisProxy · port 8000"]
        direction TB
        AUTH["Auth · rate limit · budget<br/><i>security.py · governance.py</i>"]
        EMB["Embed once<br/><i>embedder.py — MiniLM 384-d</i>"]
        ROUTE["Intelligent router<br/><i>ml_router.py · ml/</i>"]
        COMP["Context compressor<br/><i>compressor.py</i>"]
        CACHE["Semantic cache<br/><i>cache.py</i>"]
        FWD["Upstream forward<br/><i>proxy.py — LiteLLM Router</i>"]

        AUTH --> EMB --> ROUTE --> COMP --> CACHE
        CACHE -- miss --> FWD
    end

    subgraph STORE["💾 State"]
        direction LR
        ANN[("ANN index<br/>flat → HNSW")]
        PTR[("Pointer DB")]
        HIST[("History DB")]
        REDIS[("Redis :6379<br/>payloads")]
    end

    subgraph UP["🌐 Providers"]
        direction LR
        GR["Groq"]
        GE["Gemini"]
        MI["Mistral"]
        OA["OpenAI"]
    end

    CACHE <--> ANN
    CACHE <--> PTR
    CACHE <--> REDIS
    ROUTE --> HIST
    FWD --> GR & GE & MI & OA
    FWD -- "cost · latency · feedback" --> ROUTE

    CACHE -- hit --> APP
    FWD --> APP
```

---

## 🗄️ Two databases that make the rest possible

<table>
<tr><th width="50%">📜 History database</th><th width="50%">📍 Pointer database</th></tr>
<tr valign="top"><td>

One row per request — **cache hits included**, because a cached answer is still an answer and any hit-rate that excludes them is wrong in the direction that flatters the product.

39 columns in four groups:

- **the routing decision** — tier, category, calibrated confidence, who decided, whether it escalated and why
- **the economics** — tokens, actual cost, baseline cost, saved
- **the performance** — latency, time-to-first-token, streamed
- **the result** — status, error class, feedback score

It powers the dashboard, the CSV export, the budget ledger — **and it is the training set the router retrains on.** That is why it stores the decision alongside the outcome.

</td><td>

The authoritative registry mapping each cache key to its ANN vector id and Redis payload, with TTL, hit count, realised savings, tenant, size and state.

v1 kept this in a JSON side-car that could drift from the index after a crash, and deleting one entry meant rebuilding the whole index.

Now vector ids come from an **atomic SQLite sequence**, deletes are `remove_ids` (or tombstone + compaction on HNSW), expired entries are swept on a schedule, and the cache is **browsable and evictable from the console**.

</td></tr>
</table>

---

## 🚀 Quick start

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
```

Confirm the ML router loaded — `ml.ready` should be `true`, version `router-v2`:

```bash
curl -s localhost:8000/v1/router/info | python -m json.tool
```

</details>

<details>
<summary><b>⚠️ Two Docker gotchas that will cost you an hour</b></summary>

<br>

**1. `docker compose restart` does not re-read `.env`.** Compose injects environment variables at container **creation**, not restart. After editing `.env`:

```bash
docker compose up -d --force-recreate app
```

A plain restart silently leaves the old values in place.

**2. Source edits need a rebuild, not a copy.** `docker compose cp` writes to the container's *writable layer*, which survives a restart but **not** a recreate. To make a change permanent:

```bash
docker compose build app && docker compose up -d --force-recreate app
```

</details>

### 🎯 See the router think — for free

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
  "model_selected": "groq/openai/gpt-oss-120b",
  "source": "ml+bandit",
  "explanation": {
    "difficulty": { "score": 0.8821,
      "terms": { "probability": 0.48, "category": 0.2296, "length": 0.0727, "reasoning": 0.11 } },
    "prediction": { "neighbour_agreement": 1.0, "top_signals": ["max_sentence_words", "…"] }
  }
}
```

**No provider is called and nothing is billed.**

### 🎨 Populate the dashboard for a demo

```bash
docker compose exec app python -m scripts.seed_demo --days 7 --requests 1200
docker compose exec app python -m scripts.seed_demo --purge     # remove it again
```

Synthetic rows are tagged twice — `tenant_id` prefix *and* prompt marker — so `--purge` removes all of them without touching real traffic. Nothing is written to Redis or the vector index, so the live cache is untouched.

---

## 📊 The console

Eight live pages at `/dashboard`. No mock data — everything is read from the running gateway.

<div align="center">

| Page | What it answers |
| :-- | :-- |
| 📈 **Overview** | KPIs with period-over-period deltas and sparklines, traffic/cost/latency/token timeline, tier and model mix, savings breakdown, live feed |
| ⚡ **Live Traffic** | Continuously refreshed request stream with routing source and confidence |
| 🕐 **History** | Full searchable, filterable, paginated record with per-request drill-down and CSV export |
| 🧠 **Router IQ** | Model card (accuracy, calibration, confusion matrix, lift over rules), distributions, bandit arm table, catalog — **and the live playground** |
| 💾 **Cache & Pointers** | Hit rate, reuse rate, latency avoided, similarity histogram, ANN index state, browsable/evictable pointer explorer |
| 💵 **Cost & Budgets** | Actual spend against the no-routing baseline, per-model economics, per-tenant budget meters |
| 🩺 **System** | Component health, provider circuit breakers, error breakdown, latency percentiles, storage |
| ⚙️ **Settings** | Runtime configuration, applied without a restart |

</div>

**Keyboard:** `Ctrl/⌘+K` command palette · `1`–`8` jump to page · `R` refresh · `T` theme · `A` auto-refresh

### 🎮 The playground sends real traffic

> **This changed, and it matters.** The playground used to call the dry-run endpoint only. That meant the console could display a confident routing decision — tier, calibrated confidence, cost estimate — for a model that could not actually be reached. **A completely broken gateway looked identical to a healthy one.**

<div align="center">

| Button | What it does |
| :-- | :-- |
| **Send through gateway** | `POST /v1/chat/completions` on port 8000 — a **real** provider call. Shows the answer, the model that actually served it, measured cost, cache result and latency. Written to history with a request id. |
| **Dry run only** | The classifier alone. Calls no provider, bills nothing. |

</div>

Click any request row for the full decision: the probabilities, the structural features that moved the logit, the nearest labelled training prompts as kNN evidence, and 👍/👎 buttons that feed straight back into the bandit.

---

## 💵 The money maths

<div align="center">

```
  ┌─────────────────────────────────────────────────────────────┐
  │  RECEIPT — one request                                      │
  ├─────────────────────────────────────────────────────────────┤
  │  prompt      "Write a Python function that parses a CSV"    │
  │  tier        balanced                                       │
  │  routed      groq/groq/compound-mini                        │
  │  served      groq/groq/compound-mini                        │
  │  cache       MISS                                           │
  │                                                             │
  │  cost                                        $0.000919      │
  │  baseline (gpt-4o, no routing, no cache)     $0.0135        │
  │  ───────────────────────────────────────────────────────    │
  │  saved                                       $0.0126  (93%) │
  └─────────────────────────────────────────────────────────────┘
```

</div>

**Baseline** = what this exact call would have cost on `policy.baseline_model` with no routing and no cache. The gap is the saving.

### Three savings streams

| Stream | Definition |
| :-- | :-- |
| **Cache** | Requests served with no upstream call at all — cost $0, saved = full baseline |
| **Routing** | baseline − actual, for requests that went upstream to a cheaper model |
| **Compression** | Tokens trimmed from the prompt × the baseline model's input rate |

<details>
<summary><b>The 102.5% bug — why the denominator matters</b></summary>

<br>

Reported savings once exceeded 100%, which is arithmetically impossible.

**Cause:** compression savings were added to the numerator but not the denominator, and were priced at a hardcoded rate rather than the catalog's.

**Fix:**

```
gross_baseline = priced_baseline + compression_saved
savings_pct    = total_saved / gross_baseline
```

If compression saved you tokens, those tokens must appear in *what you would have spent* as well as in *what you saved*. Now bounded by construction, and clamped defensively on top.

</details>

<details>
<summary><b>Why an unknown model is priced expensively</b></summary>

<br>

```python
DEFAULT_PER_1M = (5.00, 25.00)
```

> *An unpriced model must never be mistaken for a cheap one in a budget check, because that is the direction that lets spend escape a cap.*

Fail expensive, not cheap.

</details>

---

## 🔐 Enterprise controls

<div align="center">

| Control | Behaviour |
| :-- | :-- |
| 🔑 **API keys & tenants** | Stored only as SHA-256 hashes, compared in constant time. `POST /v1/tenants`; the plaintext is shown exactly once. |
| 👁️ **Observability access** | `ADMIN_API_KEY` gates reads as well as writes — history carries redacted prompt text. `/health`, `/ready`, `/metrics` and the static console stay open; the console prompts for the key. |
| 💰 **Budgets** | Per-tenant daily/monthly caps, soft warning at 80%, hard `402` at the limit. |
| 🚦 **Rate limits** | Redis token bucket (atomic Lua, shared across replicas). **RPM *and* TPM** — tokens charged pre-flight against an estimate, reconciled against real usage, **never refunded**. |
| 🔌 **Circuit breakers** | Per-provider, consulted at *routing* time — a dead provider costs zero request latency instead of a full timeout on every call. |
| 🕵️ **PII redaction** | Emails, **Luhn-checked** cards, API keys, JWTs, AWS keys, SSNs, IPs, phone numbers — replaced before anything is persisted. |
| 🗂️ **Schema migrations** | Versioned, forward-only, transactional per step, with an automatic backup before running. |
| 📡 **Observability** | Prometheus `/metrics`, structured JSON logs, correlation ids on every response, optional OpenTelemetry. |

</div>

> **Everything degrades *open*.** If Redis is unreachable or the database is slow, traffic flows. A cache outage must not become a total outage.

---

## 🔬 Field notes

Seven bugs that shaped this codebase. Each has a regression test named after it.

<details>
<summary><b>1. The NumPy array that was never true</b></summary>

<br>

```python
store_embedding = cache_result.embedding or embedding     # ← raises
```

`or` on a NumPy array evaluates the array's truthiness and throws `ValueError: The truth value of an array with more than one element is ambiguous`.

It passed every test, because the **mocked cache returned `None`** — and `None or embedding` is perfectly legal. It broke **every live cache miss**.

```python
store_embedding = (
    cache_result.embedding if cache_result.embedding is not None else embedding
)
```

→ `TestEmbeddingHandoff`

</details>

<details>
<summary><b>2. FAISS cannot delete from a graph</b></summary>

<br>

FAISS implements `remove_ids` for flat indexes but **not** for HNSW — a graph index cannot cheaply excise a node without breaking the connectivity its neighbours rely on. The call raised, and the exception was swallowed.

The result: **cache eviction and TTL sweeps silently stopped reclaiming space at exactly the corpus size HNSW exists to serve.**

Fixed with tombstoning: deletes are O(1) and recorded, search filters them out and **over-fetches** to compensate, and the graph is rebuilt once tombstones exceed 20% of the corpus. `persist()` always compacts first, so nothing tombstoned reaches disk.

→ `TestHnswDeletes` (11 tests)

</details>

<details>
<summary><b>3. Two writers, one vector id</b></summary>

<br>

Vector ids were derived from `MAX(pointers.faiss_id) + 1`. But **the pointer row is written *after* the vector is indexed**, so two concurrent writers both read the same maximum and both got the same id — silently aliasing one cache entry onto another.

Fixed with an atomic SQLite `sequences` table: increment and read in one transaction under the writer lock.

→ `test_ids_are_unique_under_concurrency`

</details>

<details>
<summary><b>4. A bandit that could not learn</b></summary>

<br>

A ridge model through the origin **cannot represent a constant reward offset**. With zero-mean contexts, `θ · x` averages to zero for every arm — so an arm that is uniformly better looks identical to one that is uniformly worse.

The symptom: a probe with a deliberate 9× reward gap produced a **202/198 split**. Almost exactly random.

Appending a constant `1` to the context gives each arm an intercept to learn. The same probe then produced **593/7**.

→ `test_learns_a_context_free_reward_gap`

</details>

<details>
<summary><b>5. The cost went to the wrong model</b></summary>

<br>

LiteLLM fails over across providers. When it does, **the model that answered is not the one the router chose** — and pricing against the routed model silently misprices every failover.

The response's own `model` field is authoritative. `_served_model()` also normalises the bare name providers return (`mistral-large-latest`) back to the catalog's prefixed form.

Now: `X-Model-Selected` = what the router chose, `X-Model-Served` = **what actually answered and was billed**.

→ `TestFailoverAttribution`

</details>

<details>
<summary><b>6. A bug inside the test suite</b></summary>

<br>

17 mocked tests inherited real state from the live suite via the module-level `app` singleton — they passed in isolation and failed in a full run.

The first fix:

```python
app.state.__dict__.pop(key, None)      # silently does nothing
```

**Starlette's `State` keeps its values in an internal `_state` dict, not in `__dict__`.** The pop looked right and had no effect whatsoever.

```python
delattr(app.state, key)      # goes through State.__delattr__
```

→ `test_starlette_state_needs_delattr_not_dict_pop`

</details>

<details>
<summary><b>7. A diagnosis made with the wrong instrument</b></summary>

<br>

A provider was declared dead after `urllib` probes returned 403. It wasn't. The error body was `error code: 1010` — a **Cloudflare** code, not the provider's. Cloudflare was rejecting the probe's `Python-urllib/3.11` User-Agent before the request ever reached the API.

The same credential worked perfectly through **httpx**, which is what LiteLLM — and therefore the gateway — actually uses.

**The lesson:** a diagnostic that does not use the same client as the real code path can produce a confidently false result. The reasoning was fine; the measurement was not.

</details>

---

## ⚖️ Honest limitations

Every one of these is stated in the product itself — dashboard, docs, or a startup log line — not only here.

<div align="center">

| # | Limitation | Detail |
| --: | :-- | :-- |
| 1 | **The benchmark is easy** | Templated, median 7 words. The **lift** is the durable claim, not the level. |
| 2 | **10 of 13 prices unverified** | Groq publishes no public rate; Gemini and Mistral not confirmed. Flagged in three places in the UI. |
| 3 | **Single replica** | The vector index and SQLite are per-process. Detected and reported at runtime, not papered over. |
| 4 | **Tier distribution is a projection** | 52/24/24 and ~46% saving come from a 250-prompt sample at list prices — not realised spend. |
| 5 | **The bandit needs traffic** | The algorithm is correct and tested; its arm estimates rest on very few observations until real traffic arrives. |
| 6 | **Streaming skips cache and compression** | Fully instrumented, but buffering a stream to cache it would defeat the point of streaming. |
| 7 | **Runtime config does not persist** | `PATCH /v1/config` mutates the live object. Permanent values go in the environment. The page says so. |
| 8 | **No startup provider health check** | The gap that let a total outage look healthy. One probe per provider on boot — *using the real client* — would close it. |

</div>

---

## 🧪 Testing

```bash
# Unit + integration — no credentials, no cost
docker compose run --rm app python -m pytest tests/ -q

# Everything, including the live-provider suite
docker compose exec app python -m pytest tests/ -q
```

**389 pass, 9 skipped, 0 failed.** Three layers:

<div align="center">

| Suite | Proves | Cost |
| :-- | :-- | :--: |
| **Unit** | Every module in isolation | free |
| **Integration** (`test_integration.py`) | The whole pipeline through a real HTTP boundary against an OpenAI-compatible **stub upstream** | free |
| **Live** (`test_e2e.py`) | That a real provider's API still behaves as expected | 💵 self-skips without a key |

</div>

The stub is the important one: LiteLLM connects to it over a real socket and cannot tell the difference, so everything below the transport runs exactly as in production. Before it, the integration path was only verified by a suite that needed paid credits and was therefore almost always skipped — which is precisely how bugs 1 and 5 above survived a "passing" test suite.

There is also a class of tests that assert on **configuration correctness**, not code — `TestPriceProvenance` checks that every model declares provenance, that the savings baseline is never priced from a guess, and that retired models stay out of the catalog.

---

## 📖 API

<details>
<summary><b>OpenAI-compatible</b></summary>

<br>

`POST /v1/chat/completions` — streaming and non-streaming.

| Response header | Meaning |
| :-- | :-- |
| `X-Cache` / `X-Cache-Kind` | `HIT`/`MISS`, and `exact` or `semantic` |
| `X-Similarity` | Cosine similarity of a semantic hit |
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

</details>

---

## ⚙️ Configuration

Everything is environment-driven — see [`.env.example`](.env.example), which is **verified in sync with `app/config.py`**: no phantom settings, no undocumented ones.

<div align="center">

| Variable | Default | Purpose |
| :-- | :--: | :-- |
| `ROUTER_ML_ENABLED` | `true` | Use the trained classifier; off falls back to keyword rules |
| `ROUTER_BANDIT_ENABLED` | `true` | Let the bandit choose among candidates and keep learning |
| `ROUTER_BANDIT_ALPHA` | `0.35` | Exploration strength. 0 = pure exploitation |
| `ROUTER_BANDIT_WARM_START` | `true` | Replay recorded outcomes into a cold bandit at startup |
| `SIMILARITY_THRESHOLD` | `0.92` | Semantic cache hit threshold (auto-tuned when adaptive is on) |
| `VECTOR_INDEX_KIND` | `auto` | `flat`, `hnsw`, or auto-promote past the threshold |
| `ADMIN_API_KEY` | *(unset)* | **Gates the control plane *and* observability reads** |
| `REDACT_PII` | `true` | Redact before persisting |
| `TEST_MODE` | `false` | Pin every request to the cheapest available model |

</div>

---

## 🔁 Retraining

The router improves as you use it. Feedback collected through the console (or `POST /v1/feedback` with a corrected `label`) becomes gold training data:

```bash
docker compose exec app python -m app.ml.train --with-feedback
curl -X POST localhost:8000/v1/router/reload
```

Or from the console: **Router IQ → Retrain**. Training runs in a worker thread, the artifact hot-reloads, and the model card updates with the new accuracy and its lift over the rule baseline.

The split is stratified and seeded, so re-running on unchanged data reproduces the same numbers — an accuracy change is attributable to a data or code change, **not split luck**.

> ⚠️ **One caveat worth knowing:** feedback training rows come from `prompt_preview`, which is **redacted and truncated to 240 characters**. That is a deliberate privacy design, but it means the feedback loop trains on a systematically different distribution than production sees.

---

## 🛠️ Engineering decisions

<details>
<summary><b>Why a hand-rolled NumPy model instead of scikit-learn</b></summary>

<br>

The router needs a linear head on a frozen encoder — one matmul and a softmax at serving time. Implementing it directly keeps another heavyweight dependency out of the image, makes inference ~20 µs, and turns the model into a plain `.npz` that is diffable and versionable.

The training loop is still a real one: AdamW with **decoupled** weight decay, inverse-frequency class weights, label smoothing, early stopping with best-weight restoration, and post-hoc temperature calibration.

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
<summary><b>Why no frontend framework</b></summary>

<br>

Zero build step, ships inside the Python image, nothing to keep up to date, no supply-chain surface. The interactivity is: switch pages, fetch data, draw charts, open a modal. React earns its complexity with deep component trees and intricate shared state; this has neither.

The cost, honestly: HTML is built by string concatenation, so escaping user text is a manual discipline (`UI.esc()` — used everywhere it must be).

</details>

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
<summary><b>Why did my answer come back empty?</b></summary>
<br>Almost certainly a reasoning model with too small a <code>max_tokens</code>. The console will tell you explicitly, including how many tokens went to reasoning. See <a href="#-reasoning-models-the-trap-that-looks-like-a-bug">above</a>.
</details>

<details>
<summary><b>Is my prompt data sent anywhere?</b></summary>
<br>No. Embeddings are computed locally with MiniLM; only the final upstream call leaves the machine. Stored previews are redacted, and <code>STORE_PROMPT_PREVIEWS=false</code> stores metadata only.
</details>

<details>
<summary><b>Can I run it without Docker?</b></summary>
<br>It is a normal Python app, but Docker is what is supported and tested — it pins the Python version, the model weights and the trained router together. Note that <code>faiss-cpu</code> and <code>torch</code> have no wheels for Python 3.14; use 3.10 or 3.11 if you must run it bare.
</details>

---

<div align="center">

### 📚 Documentation

**[`AEGISPROXY_COMPLETE.md`](AEGISPROXY_COMPLETE.md)** — the complete reference in one file
*9,805 lines · 738 sections · every line of the project documented*

[Architecture](docs/ARCHITECTURE.md) · [Routing](docs/ROUTING.md) · [Dashboard](docs/DASHBOARD.md) · [API](docs/API.md) · [Configuration](docs/CONFIGURATION.md) · [Setup](docs/SETUP.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

[Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Decisions](DECISIONS.md)

---

**MIT licensed**

<sub>Every number in this README was measured against a running instance on 2026-09-04.<br>
Where a figure is a projection or an estimate, it says so.</sub>

</div>
