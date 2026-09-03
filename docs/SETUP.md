# Setup

> Getting AegisProxy running, and working on it.

**Docker is the only supported way to run AegisProxy.** There is no virtualenv to create
and nothing to download at first boot: the `all-MiniLM-L6-v2` embedding weights *and* the
trained router artifact are both baked into the image, so a cold container serves its first
request with the ML router already active. The image is also what pins the Python version,
the model weights and the router together — which is what makes a build reproducible and
identical across replicas.

---

## Prerequisites

| Tool | Version | Check |
|------|---------|-------|
| Docker | 24+ (with Compose v2) | `docker --version` |
| Git | Any recent | `git --version` |

That is the whole list. Python is not required on the host.

---

## 1. Clone

```bash
git clone https://github.com/Anubhav104401/aegisproxy.git
cd aegisproxy
```

## 2. Configure

```bash
cp .env.example .env
```

Open `.env` and add at least one provider key:

```bash
OPENAI_API_KEY=sk-your-key-here
# ANTHROPIC_API_KEY=...
# GEMINI_API_KEY=...
# GROQ_API_KEY=...
```

Models whose credential is unset are filtered out of every routing candidate list
automatically, so you can start with one provider and add more later without touching code.

For the full list of variables, see [CONFIGURATION.md](CONFIGURATION.md).

> You do **not** need an API key to run the unit test suite — it uses mocked fixtures. Only
> the live end-to-end suite needs a real key, and it self-skips without one.

## 3. Start

```bash
docker compose up --build
```

The first build takes a few minutes: it installs dependencies, downloads the embedding
model, and trains the router classifier on the 1,000-prompt labelled set. Subsequent builds
reuse those layers.

This starts two services:

| Service | Purpose |
|---------|---------|
| `app` | The gateway, on `localhost:8000` |
| `redis` | Cached response payloads (not published to the host — reachable only on the Compose network) |

## 4. Verify

```bash
curl http://localhost:8000/health     # {"status":"ok","version":"2.0.0"}
curl http://localhost:8000/ready      # per-dependency readiness
```

Then open **<http://localhost:8000/dashboard>**.

Confirm the ML router loaded:

```bash
curl -s localhost:8000/v1/router/info | python -m json.tool
```

`ml.ready` should be `true` and `ml.version` should read `router-v2`. If it is `false`, the
gateway is running on the keyword fallback — see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## 5. Send a request

```bash
curl localhost:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"auto","messages":[{"role":"user","content":"What is the capital of France?"}]}' -i
```

The response headers tell you what happened: `X-Cache`, `X-Model-Tier`, `X-Model-Selected`
(what the router chose), `X-Model-Served` (what actually answered — these differ when a
provider fails over), `X-Route-Source`, `X-Route-Confidence`, `X-Cost-USD`, `X-Saved-USD`.

To see routing decisions without spending anything, use the dry-run endpoint instead:

```bash
curl -s localhost:8000/v1/router/explain \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Refactor this service and explain the trade-offs."}'
```

---

## Populating the dashboard for a demo

An empty gateway shows empty states. To see every panel filled in without making real API
calls:

```bash
docker compose exec app python -m scripts.seed_demo --days 7 --requests 1200
docker compose exec app python -m scripts.seed_demo --purge     # remove it again
```

Every synthetic row is tagged, so `--purge` removes all of it without touching real traffic.

---

## Working on the code

Run everything inside the container:

```bash
docker compose exec app python -m pytest tests/ -q       # 289 passed, 22 skipped
docker compose exec app python -m ruff check app/ tests/
```

To iterate on `app/` without rebuilding the image each time, mount your working copy:

```bash
docker compose run --rm -v "$PWD:/src" -w /src app python -m pytest tests/ -q
```

Changes to `app/`, `config/` or `docs/dashboard/` need a rebuild to reach the running
service:

```bash
docker compose up -d --build
```

### Retraining the router

```bash
docker compose exec app python -m app.ml.train --with-feedback
curl -X POST localhost:8000/v1/router/reload
```

Or use **Router IQ → Retrain** in the console. The training report is written to
`data/models/router_metrics.json` and rendered on the model card.

---

## Persistent state

Two named volumes survive `docker compose down`:

| Volume | Contents |
|--------|----------|
| `app-data` | SQLite (history, pointers, tenants, router ledger), the ANN index, the bandit's learned weights |
| `redis-data` | Cached response payloads |

To start completely clean:

```bash
docker compose down -v
```

---

## Troubleshooting

See [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

---

## Test layers

```bash
# Unit + integration — no credentials, no cost
docker compose run --rm app python -m pytest tests/ -q

# Just the free full-pipeline suite
docker compose run --rm app python -m pytest tests/test_integration.py -q

# Everything, including the live-provider suite (needs credits)
docker compose exec app python -m pytest tests/ -q
```

| Suite | Proves | Needs |
|-------|--------|-------|
| Unit | Each module in isolation | nothing |
| `test_integration.py` | The whole pipeline through a real HTTP boundary, against an OpenAI-compatible stub | Redis (compose provides it) |
| `test_e2e.py` | That a real provider still behaves as expected | `OPENAI_API_KEY` + credits; self-skips without |

The integration suite starts a stub upstream on a real socket. LiteLLM connects to it and
cannot tell the difference, so routing, compression, the cache, the pointer database,
history, metrics, streaming and failure handling are all exercised for free.

## Schema migrations

The schema is versioned and migrated forward automatically at startup. A fresh database is
created at the baseline and then migrated, so the upgrade path runs on every install
rather than only on upgrades.

```bash
curl -s localhost:8000/v1/analytics/health | python -m json.tool   # components.database.schema
```

Migrations take a backup (`telemetry.db.pre-migration-<timestamp>.bak`) before running, and
are forward-only: rolling a schema back under a running service is how data gets lost, so
the backup is the rollback plan.

## Measuring compression

Compression trades an extra summarisation call for a smaller prompt. Whether that pays is
workload-dependent, so measure it rather than assuming:

```bash
docker compose run --rm app python -m benchmarks.compression          # free, stubbed summariser
docker compose run --rm app python -m benchmarks.compression --live   # real provider
```

It reports token reduction, the summarisation cost, the net position, and tells you to
raise `COMPRESS_THRESHOLD` or pick a cheaper `COMPRESS_SUMMARY_MODEL` if the trade is
losing money.
