# The Intelligent Router

> How AegisProxy decides which model answers a prompt, and how to change its mind.

---

## Why this isn't a rule engine

v1 classified prompts with a keyword list. It reached 93.4% on the labelled set, which
sounds fine until you notice three things:

1. **It could not improve.** Every new prompt shape meant another `if`. The rules had no
   mechanism to learn from being wrong.
2. **It had no confidence.** A keyword match is binary. There was no way to say "I am not
   sure about this one, spend a bit more."
3. **It could not see structure.** "Write a function" and "Write a function that handles
   retries, backoff, idempotency and partial failure, and explain the trade-offs" match the
   same keyword and are not the same job.

v2 keeps that engine — as the cold-start policy and the tiebreak — and puts a trained,
calibrated model in front of it.

---

## The pipeline

```
prompt
  │
  ├─ (1) override header? ──────────────────► done. Operators keep the last word.
  │
  ├─ (2) classify
  │      MiniLM embedding (384-d, shared with the cache — zero extra cost)
  │      ⊕ 32 structural features
  │      → complexity head: P(complex), temperature-calibrated
  │      → category head: one of 8 task classes
  │      → kNN over 600 labelled exemplars (evidence + agreement score)
  │
  ├─ (3) difficulty score ──► tier
  │
  ├─ (4) confidence gate — below the floor, consult the rules; disagreement escalates
  │
  ├─ (5) safety escalation — security / medical / legal / financial / incident → complex
  │
  └─ (6) candidate filter → bandit → chosen model
```

### (2) The features

The embedding captures *what the prompt is about*. The 32 structural features capture *how
much work it implies* — the intent being that they keep working on prompts semantically
unlike anything in the training set, which is where a pure-embedding classifier degrades.

That is the design rationale, not a measured result: the bundled benchmark contains no
prompt longer than 13 words, so the size and conversation-shape features have never been
validated against the traffic they exist for. See [Benchmark caveats](#benchmark-caveats).

| Group | Features |
| :-- | :-- |
| Size | char/word/token counts (log), sentence count, longest sentence |
| Interrogative | question marks, question words, leading question word |
| Effort | heavy-verb count and position, light-marker hits, reasoning markers, constraint markers |
| Code | fenced blocks, inline spans, symbol ratio, camelCase/snake_case identifiers |
| Texture | digit/upper/punctuation ratios, newlines, bullets, numbered items, URLs |
| Language | lexical diversity, stopword ratio, character entropy, long-word ratio |
| Shape | turn count, system-message presence, assistant-turn ratio |

They are pure Python + NumPy, computed identically at training and serving time — the usual
source of train/serve skew, closed by construction.

### (3) The difficulty score

The labelled data is binary, so the classifier is binary. Asking it for three tiers would be
asking for information it does not have. Instead:

```
difficulty = probability_floor + w_probability · P(complex)   ← anchor
           + w_category  · category_difficulty[category]
           + w_length    · normalised_log_tokens
           + w_reasoning · reasoning_marker_density
```

`P(complex)` is an **anchor, not a linear term**. A well-fitted binary classifier on
separable data pins its output near 0 or 1; used linearly it would just reproduce the binary
split and the middle tier would never fire. As an anchor it sets the floor — a "simple"
verdict starts near zero, a "complex" verdict starts inside the balanced band — and the
other three terms decide whether the score climbs into `complex`.

Cut at `tier_thresholds`, this produces a real three-way split. On a 250-prompt sample:

| Tier | Share | Typical categories |
| :-- | :-- | :-- |
| simple | 52% | conversational, qa, creative, summarization |
| balanced | 24% | code, comparison |
| complex | 24% | analytical, debug, anything long or reasoning-dense |

Every term's contribution is returned in the decision, so the console can show exactly which
signal pushed a prompt over a threshold.

### (4) The confidence gate

Below `policy.min_confidence` (default 0.62) the ML verdict is not trusted alone. The rule
engine is consulted, and **if the two disagree the request escalates to the more capable
tier**.

That asymmetry is deliberate. Under-routing a hard prompt produces a bad answer the user
reads; over-routing costs a fraction of a cent.

This only works if the confidence is honest, which is why the model is temperature-calibrated
on a validation split. The measured expected calibration error is 0.0058 — on the benchmark
set, when it says 90% it is right about 90% of the time.

> Calibration is measured on the same templated benchmark as the accuracy (see
> [Benchmark caveats](#benchmark-caveats)). On traffic unlike that set the model is
> extrapolating, and its confidence has not been validated there. The gate is still the
> right mechanism — an over-confident model escalates too rarely, which is the failure
> mode to watch for when you first put real traffic through it.

### (6) The bandit

The classifier answers *how hard is this prompt*. It cannot answer *which of my available
models is currently the best value for this kind of prompt* — that depends on live pricing,
provider latency and observed answer quality, all of which drift. A model retrained nightly
is the wrong tool; a bandit that learns from every request is the right one.

**Disjoint LinUCB.** Each arm keeps a ridge estimate of expected reward given the context,
plus an uncertainty bonus:

```
score(arm) = θ_arm · x  +  α · √(xᵀ A_arm⁻¹ x)
             └─ exploit ┘   └────── explore ──────┘
```

`A⁻¹` is maintained with Sherman–Morrison rank-1 updates — O(d²) per observation rather than
an O(d³) re-inversion, roughly 2 µs at d=49.

**The reward** blends the three things an operator actually cares about:

```
reward = w_quality · quality − w_cost · tanh(cost/ref) − w_latency · tanh(latency/ref)
```

`quality` defaults to 1.0 for a successful call and is overwritten by real feedback from
`POST /v1/feedback`. The `tanh` squashing means one 60-second timeout cannot swamp a thousand
normal observations.

**The intercept matters.** With zero-mean contexts, `θ·x` averages to zero for every arm — so
a model that is uniformly better looks identical to one that is uniformly worse, and the
bandit never converges. LinUCB here appends its own constant term, so exactly one component
owns that invariant. (This was a real bug; `test_learns_a_context_free_reward_gap` guards it.)

Turning the bandit off does not change what "good" means — the same reward function is then
evaluated deterministically, so an operator can disable exploration without the routing
behaviour lurching.

---

## Benchmark caveats

The accuracy, calibration and category figures above are all measured on
`benchmarks/prompts_labeled.json`, which ships with the project. Its measured properties:

| Property | Value |
| :-- | :-- |
| Rows | 1,000 (999 unique) |
| Prompt length | median **7 words**, mean 6.7, **max 13** |
| Multi-line / multi-turn / multi-part prompts | **0** |
| Prompts over 30 words | **0** |
| 3-word prefix concentration | top 20 prefixes cover **46%** of the set |
| Balance | 500/500 labels, exactly 125 per category |

It is a **generated, templated set** — useful for regression-testing the pipeline and for a
like-for-like comparison against the keyword engine, and not a sample of production traffic.

What follows from that:

- **99.3% is the ceiling on easy data, not a production estimate.** The keyword baseline
  reaching 93.4% on the same split shows how separable it is.
- **The +5.9 point lift is the durable claim.** Both policies saw identical data, so the
  comparison holds even though the absolute level is inflated.
- **The long-context and conversation-shape features are effectively untrained.**
  `log_tokens_est`, `log_chars`, `has_system_msg`, `assistant_turn_ratio`,
  `code_fence_blocks` and the difficulty score's length term (saturating at 3,000 tokens)
  never saw a prompt longer than 13 words. They are computed correctly and are
  well-motivated, but no data has confirmed their weights.

**Fix it with your own traffic.** Label real requests via `POST /v1/feedback` with a
corrected `label`, then retrain with `--with-feedback`. The trainer re-scores the keyword
baseline on every run, so the lift number stays meaningful as the data gets more realistic.
Until then, treat the confidence gate — not the classifier's accuracy — as the thing keeping
hard prompts off cheap models.

---

## Inspecting a decision

```bash
curl -s localhost:8000/v1/router/explain \
  -H 'Content-Type: application/json' -d '{"prompt":"…"}'
```

No provider is called and nothing is billed. The response carries the tier, the category, the
calibrated probabilities, the difficulty terms, the nearest labelled training prompts with
their similarity and agreement score, the structural features that moved the logit, the
candidate pool, the bandit's per-arm scores, and the projected cost against the baseline.

The console's **Router IQ → routing playground** is this endpoint with a text box.

---

## Changing its mind

### Edit the policy — no code, no retrain

`config/model_catalog.yaml`:

```yaml
policy:
  min_confidence: 0.62          # raise to escalate more readily
  tier_thresholds:
    balanced: 0.32
    complex: 0.72               # raise to push more traffic to the cheaper middle tier
  category_difficulty:
    code: 0.62                  # raise to send coding work to stronger models
  safety_escalation_patterns:   # regex classes that always get the top tier
    - "\\b(sql\\s*injection|xss|csrf|rce)\\b"
  reward:
    w_cost: 0.5                 # raise to make the bandit more cost-sensitive
    w_latency: 0.2
```

Then `POST /v1/router/reload` (or **Router IQ → Reload model**).

### Add a model

Append to `models:` in the same file. The router picks it up as a candidate, LiteLLM
registers it as a deployment with cross-provider fallbacks, and the dashboard shows it.
Models whose `requires:` credential is unset are filtered out automatically.

### Retrain

Feedback with a corrected `label` becomes gold training data:

```bash
curl -X POST localhost:8000/v1/feedback \
  -H 'Content-Type: application/json' \
  -d '{"request_id":"…","score":-1,"label":"complex","comment":"needed deeper reasoning"}'

docker compose exec app python -m app.ml.train --with-feedback
curl -X POST localhost:8000/v1/router/reload
```

The split is stratified by (tier, category) and seeded, so re-running on unchanged data
reproduces the same numbers — an accuracy change is attributable to a data or code change,
not split luck. The trainer also scores the keyword baseline on the same split, so the model
card can report a like-for-like lift.

### Override per request

```bash
curl localhost:8000/v1/chat/completions \
  -H 'X-AegisProxy-Model-Override: anthropic/claude-opus-5' ...
```

---

## Failure behaviour

| Situation | Behaviour |
| :-- | :-- |
| No trained artifact | Keyword engine; `ml.ready` reports `false` |
| Corrupt artifact | Logged, keyword engine; the gateway still starts |
| Embedding unavailable | Keyword engine for that request |
| Bandit state incompatible after a feature change | Discarded with a warning; relearns from scratch |
| Bandit raises for any reason | Deterministic scoring for that request |
| Every candidate's provider circuit is open | Breaker ignored rather than failing — a degraded provider beats no answer |
| No models configured at all | Falls back to `SIMPLE_MODEL` / `COMPLEX_MODEL` and lets the upstream error speak |

The router is never a hard dependency for serving a request.

---

## Artifacts

| File | Contents |
| :-- | :-- |
| `data/models/router.npz` (image: `/app/models/`) | Weights, scaler, calibration temperature, class names, kNN exemplars, metrics |
| `data/models/router_metrics.json` | Full evaluation report rendered on the model card |
| `data/models/bandit.npz` | Per-arm `A⁻¹` and `b`, pull counts, cumulative reward |

The classifier artifact is built into the image (routing quality is a property of the build).
The bandit artifact is learned state and lives in the data volume.
