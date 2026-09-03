# The Console

> Live operations UI for AegisProxy, served at `/dashboard`.

Everything on these pages is read from the running gateway. There is no mock data and no
build step — it is vanilla JS, one vendored copy of Chart.js, and the analytics API.

```
http://localhost:8000/dashboard
```

---

## Pages

### Overview

Six KPI tiles with period-over-period deltas and sparklines: requests served (cache hits
included), cache hit rate, spend, saved, p95 latency, errors.

Below them a switchable timeline — **Requests** (hits vs upstream calls, stacked), **Cost**
(actual against the no-routing baseline), **Latency**, **Tokens** — plus a live activity feed,
tier and model mix donuts, a savings breakdown, and the ten most recent requests.

### Live Traffic

Continuously refreshed request stream, newest first, with the routing source and calibrated
confidence for each row. Click any row for the full decision.

### History

The durable record: searchable across prompts, responses and request ids, filterable by
model, tier, category, cache outcome and status, paginated, and exportable to CSV.

Clicking a row opens the drill-down: the routing decision (tier, category, confidence, who
decided, decision time, whether it escalated and why), the economics (tokens, cost, baseline,
saved), performance including time-to-first-token, the cache and compression outcome, the
redacted prompt and response previews, and 👍/👎 buttons that feed the bandit directly.

### Router IQ

The most information-dense page.

**Model card** — artifact version, training date, encoder, input dimensions, training rows,
test accuracy, the keyword-rule baseline on the same split, the lift between them,
calibration temperature, expected calibration error, category-head accuracy, kNN exemplar
count, and a colour-scaled confusion matrix with per-class F1.

**Routing playground** — paste a prompt, see how it would be routed. Dry run: no provider is
called and nothing is billed. Returns the tier, category, confidence, chosen model, projected
cost, the difficulty terms, the structural features that moved the decision, and the nearest
labelled training prompts as evidence.

**Distributions** — tier mix, task categories, calibrated-confidence spread.

**Bandit arms** — pulls, mean reward, average cost and latency per model, so you can see the
online policy converging.

**Decision sources** — how many requests each path decided (`ml`, `ml+bandit`, `ml+rules`,
`override`), with average confidence and decision latency.

**Model catalog** — the candidate pool with pricing, context windows, quality priors and
availability. Models without a configured credential show as *no key*.

Actions: **Reload model** (pick up a newly trained artifact) and **Retrain** (fit on the
labelled set plus collected feedback, then hot-reload).

### Cache & Pointers

Hit rate, cached entries, **reuse rate** (what fraction of entries were ever hit again — low
reuse means the cache is storing prompts nobody asks twice), spend avoided, latency avoided,
payload stored.

A histogram of hit similarity shows how close the matches actually were, which is the
signal for tuning `SIMILARITY_THRESHOLD`.

The **pointer database** explorer lists every cached entry — prompt, model, vector id, hits,
savings, size, age, TTL, state — searchable and sortable, with per-row eviction.

Actions: **Sweep expired**, **Persist index**, **Flush all** (confirmed).

### Cost & Budgets

Actual spend against the baseline (every request on the frontier model, no cache), with the
gap shown as the saving, split three ways: cache, routing and compression.

Per-model economics: requests, cache hits, tokens, spend, cost per 1k tokens, average
latency, error rate and mean feedback score.

Per-tenant table with budget meters that turn amber at 80% and red at the cap.

### System

Component health cards (Redis with ping latency, database with row counts, vector index,
ML router, runtime), provider circuit-breaker states with error rates, error breakdown by
type, latency percentiles, and storage usage.

### Settings

Runtime configuration applied without a restart, each field with an explanation of what it
does. Also holds your admin API key (stored in this browser only, sent as `X-API-Key`) and
console preferences.

A banner appears whenever `ADMIN_API_KEY` is unset, because an unlocked control plane should
be visible rather than silent.

---

## Interaction

| Key | Action |
| :-- | :-- |
| `Ctrl`/`⌘` + `K` or `/` | Command palette — jump to a page, run any action |
| `1`–`8` | Jump to page |
| `R` | Refresh now |
| `T` | Cycle theme |
| `A` | Toggle auto-refresh |
| `Esc` | Close modal, palette or sidebar |

The time range (1h / 24h / 7d / 30d / All) applies to every page and persists.

Auto-refresh defaults to 10 seconds and pauses automatically while the tab is backgrounded
or a modal is open, then refreshes on focus so the console is never showing stale numbers
without saying so.

Light and dark are both first-class and follow the OS by default; the toggle overrides it.
Preferences are stored in `localStorage` and every access is guarded, so a private window or
blocked site data degrades to defaults rather than breaking the page.

---

## Design notes

**Empty states explain themselves.** A fresh gateway has no traffic. Every panel says what
would populate it and how to make that happen, rather than rendering an empty axis.

**Prompt text is escaped everywhere.** Previews are user-controlled text; they are redacted
server-side and HTML-escaped client-side before interpolation.

**Charts read the CSS custom properties**, so a theme switch repaints them with no second
palette to maintain. They are also observed with a `ResizeObserver` — Chart.js measures its
container once at construction, and a late web font or a settling grid would otherwise leave
a doughnut rendered as a sliver.

**Failure is local.** Each panel fetches what it needs; one failing endpoint shows an error in
that card while the rest of the page renders. If the gateway is unreachable entirely, the boot
screen says so, names the URL it tried, and offers a retry.

**Mutating actions are guarded.** A `401` produces "admin credentials required — set your key
in Settings" rather than a silent no-op.

---

## Populating it for a demo

```bash
docker compose exec app python -m scripts.seed_demo --days 7 --requests 1200
docker compose exec app python -m scripts.seed_demo --purge
```

Synthetic rows are tagged with a `demo-` tenant prefix and a `[demo]` prompt marker, so
`--purge` removes all of them and nothing else. The seeder writes only to SQLite — Redis and
the vector index are untouched.

---

## Serving it elsewhere

The console is static. It can be served from any host; it resolves the gateway as:

1. Same origin when served from `/dashboard`
2. `localhost:8000` when opened as a `file://`
3. `localStorage['aegis.apiBase']` otherwise

Set `CORS_ALLOW_ORIGINS` on the gateway if you host it on a different origin, and set
`DASHBOARD_ENABLED=false` to stop the gateway serving it at all.
