# 🛡️ AegisProxy

> **A drop-in intelligent gateway that shields your application from LLM cost and latency.**

[![Tests](https://img.shields.io/badge/tests-149%20passed-brightgreen.svg)](#testing--benchmarks)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![LiteLLM](https://img.shields.io/badge/providers-100%2B-orange.svg)](#)
[![Docker Ready](https://img.shields.io/badge/docker-ready-blue.svg)](#quick-start)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

*AegisProxy* is a production-ready, locally hosted middleware layer that sits between your app and upstream LLM providers (OpenAI, Anthropic, Gemini, Groq, etc.). It intercepts OpenAI-compatible API calls and applies **semantic caching**, **context compression**, and **smart routing** before securely forwarding the request to the optimal model.

Built as a drop-in replacement, you change zero code in your application: just point your SDK's base URL to AegisProxy. Originally a proof-of-concept, this repository has been completely rebuilt from the ground up for high concurrency, adaptive auto-tuning, and robust observability.

---

## ⚡ The 30-Second Pitch

Large Language Models are expensive and slow. Naive caching doesn't work for natural language, and routing every request to GPT-4o is overkill for simple tasks. **AegisProxy** fixes this. By analyzing your prompts on the fly, it answers repetitive questions instantly from a local vector cache (FAISS), summarizes older conversation turns to save tokens, and routes simple tasks to cheaper, faster models—all while maintaining the exact same OpenAI SDK interface you already use.

---

## 🤔 Why AegisProxy?

| Capability | Without AegisProxy (Direct API) | With AegisProxy |
| :--- | :--- | :--- |
| **Caching** | None. Pay for every request. | **Semantic FAISS Cache**. Similar prompts return instantly for free. |
| **Model Selection** | Hardcoded. Wastes GPT-4o on trivial tasks. | **Smart Router**. Routes simple tasks to cheaper models automatically. |
| **Context Window** | Grows infinitely. Costs explode over time. | **Context Compressor**. Auto-summarizes older turns, keeping context small. |
| **Vendor Lock-in** | Locked to one provider's SDK. | **100+ Providers**. LiteLLM gateway routes anywhere via OpenAI schema. |
| **Observability** | Blind to actual costs and hit rates. | **Local SQLite Telemetry** with a beautiful built-in dashboard. |

---

## 🏗️ Architecture

AegisProxy is designed for speed and reliability, keeping the critical path as lean as possible.

```mermaid
%%{init: {'theme':'base'}}%%
flowchart TB
    subgraph CLIENT["Client Layer"]
        APP["Your App (OpenAI SDK)"]
    end
    subgraph GATEWAY["AegisProxy Gateway - app/main.py"]
        MW["middleware.py"]
        RT["router.py + routing_rules.yaml"]
        CP["compressor.py"]
        CA["cache.py"]
        EM["embedder.py (all-MiniLM-L6-v2)"]
        VS["vector_store.py (FAISS IndexFlatIP)"]
        AD["adaptive.py (threshold tuner)"]
        TL["telemetry.py"]
        CO["costs.py"]
        ADM["api/admin.py"]
    end
    subgraph DATA["Data Layer"]
        REDIS[(Redis 7)]
        SQLITE[(SQLite, WAL mode)]
    end
    subgraph UPSTREAM["LiteLLM Gateway - proxy.py"]
        LL["LiteLLM"]
        PROV["OpenAI, Anthropic, Gemini, Groq, Mistral, Ollama, 100+"]
    end
    subgraph OBS["Observability"]
        DASH["docs/dashboard"]
        BENCH["benchmarks/"]
    end
    APP -->|"POST /v1/chat/completions"| MW --> RT --> CP --> CA
    CA --> EM --> VS
    VS <--> REDIS
    AD <--> VS
    CA -->|"MISS"| LL --> PROV
    LL --> TL
    CA -->|"HIT"| TL
    CO -.-> TL
    TL --> SQLITE
    ADM --> SQLITE
    DASH --> ADM
    TL --> APP
```

---

## 🔄 Request Workflow

The system optimizes non-streaming requests aggressively, but correctly bypasses optimization layers for `stream=True` requests to ensure zero latency overhead on generative streams.

```mermaid
sequenceDiagram
    autonumber
    participant App as Client
    participant GW as Gateway
    participant RT as Router
    participant CP as Compressor
    participant SC as Semantic Cache
    participant LL as LiteLLM
    participant UP as Provider
    participant TL as Telemetry

    App->>GW: POST /v1/chat/completions
    GW->>RT: classify prompt
    RT-->>GW: model tier (simple/complex)

    alt stream = true
        Note over GW,LL: bypasses compression and cache entirely
        GW->>LL: forward (streamed)
        LL->>UP: call provider
        UP-->>App: token stream
    else stream = false
        opt over token/turn threshold
            GW->>CP: summarize older turns
            CP-->>GW: compacted context
        end
        GW->>SC: embed + search FAISS (adaptive threshold)
        alt similarity above threshold
            SC-->>GW: cached response
            GW->>TL: log cache HIT
        else cache miss
            GW->>LL: forward request
            LL->>UP: call provider
            UP-->>LL: completion
            LL-->>GW: response
            GW->>SC: store new embedding
            GW->>TL: log cache MISS, cost, latency
        end
        GW-->>App: response + X-Cache / X-Model-Tier / X-Similarity headers
    end
```

---

## ✨ Features

1. 🎯 **Semantic Cache:** Uses `sentence-transformers/all-MiniLM-L6-v2` and FAISS to understand the *meaning* of a prompt. Asking "How do I reverse a string in Python?" and "Python string reversal?" hits the same cache entry.
2. 🎛️ **Adaptive Threshold Manager:** *One of AegisProxy's most powerful features.* The cache similarity threshold isn't static. `app/adaptive.py` continuously monitors live telemetry; if the cache hit rate drops, it gently lowers the threshold. If the hit rate spikes (indicating potential false positives), it tightens it, keeping accuracy high automatically.
3. 🔀 **Smart Router:** Rule-based heuristics classify prompt complexity in milliseconds, routing simple factual questions to `gpt-3.5-turbo` or `haiku`, and complex reasoning to `gpt-4o` or `opus`.
4. 🗜️ **Context Compressor:** Long conversation threads are automatically summarized using cheap, fast models (like `llama3`), retaining the system prompt and the most recent N turns perfectly intact to save massive token costs.
5. 🌐 **Multi-Provider Gateway:** Powered by LiteLLM, offering unified access to OpenAI, Anthropic, Gemini, Groq, Mistral, Ollama, and over 100+ others, with automatic failover and retry logic.

---

## 🚀 Quick Start

### Option 1: Docker (Recommended)
The easiest way to get AegisProxy running, complete with its Redis backend.

```bash
# 1. Clone the repository
git clone https://github.com/Anubhav104401/aegisproxy.git
cd aegisproxy

# 2. Configure environment variables
cp .env.example .env
# Edit .env and add your API keys (OPENAI_API_KEY, GEMINI_API_KEY, etc.)

# 3. Bring the stack up
docker compose up --build -d
```
AegisProxy is now running on `http://localhost:8000`.

### Option 2: Local Python Environment
If you prefer running natively (requires Redis running locally or via Docker):

```bash
# 1. Start a local Redis instance
docker run -d -p 6379:6379 redis:7-alpine

# 2. Setup the virtual environment
python -m venv venv
source venv/bin/activate  # Or `venv\Scripts\activate` on Windows

# 3. Install dependencies and run
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

---

## 🎮 Live Demo

Change your application's base URL to `http://localhost:8000/v1` and you are done. Here is what happens under the hood.

**1. First Request (Cache MISS, Routed to Simple Model):**
```bash
curl -i http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-..." \
  -d '{"model": "gpt-4o", "messages": [{"role": "user", "content": "What is the capital of France?"}]}'

# HTTP/1.1 200 OK
# X-Cache: MISS
# X-Model-Tier: SIMPLE
# X-Model-Selected: gpt-3.5-turbo
```
*Notice how AegisProxy automatically downgraded the model from `gpt-4o` to `gpt-3.5-turbo` because the question was simple.*

**2. Second Request (Semantic Cache HIT):**
```bash
# Asking the exact same question, but phrased differently
curl -i http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-..." \
  -d '{"model": "gpt-4o", "messages": [{"role": "user", "content": "Tell me the French capital city."}]}'

# HTTP/1.1 200 OK
# X-Cache: HIT
# X-Similarity: 0.941
# X-Model-Tier: SIMPLE
```
*Zero latency. Zero API cost. AegisProxy recognized the semantic similarity and returned the cached answer.*

---

## 📊 Dashboard

AegisProxy ships with a fully static, dark-themed dashboard to monitor your telemetry, savings, and cache performance in real-time. Simply open `docs/dashboard/index.html` in your browser.

![Dashboard Preview](./docs/assets/dashboard-preview.png)

---

## 🔍 Peek Under the Hood

Here is how the core optimizations actually work in code.

**Bypassing Cache on Streaming** (`app/main.py:183`)
```python
        # Streaming bypasses cache and compression
        if body.stream:
            return StreamingResponse(
                proxy_client.forward_stream(body, model_override=routing.model_selected),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Model-Tier": routing.tier.value,
                    "X-Model-Selected": routing.model_selected,
                },
            )
```

**Router Tier Selection** (`app/router.py:100`)
```python
        if any(kw in text for kw in rules.get("complex_keywords", [])):
            return self.complex_model, RoutingTier.COMPLEX

        # If it's very short, it's a simple query
        if total_tokens < rules.get("simple_threshold_tokens", 50):
            return self.simple_model, RoutingTier.SIMPLE
```

**Adaptive Cache Thresholding** (`app/adaptive.py:65`)
```python
        # Increase threshold if hit rate is too high (prevent false positives)
        if hit_rate > 0.60:
            new_threshold = min(self.max_threshold, current + 0.01)
        # Decrease threshold if hit rate is too low (allow more hits)
        elif hit_rate < 0.20:
            new_threshold = max(self.min_threshold, current - 0.01)
```

**FAISS Vector Lookup** (`app/cache.py:84`)
```python
        # Embed the prompt using all-MiniLM-L6-v2
        vector = self.embedder.embed(prompt_text)
        
        # Search FAISS index for nearest neighbors
        results = self.vector_store.search(vector, k=1)
        if not results:
            return CacheResult(hit=False)
```

---

## 🛠️ Engineering Decisions

Technical choices were driven by the need for a local-first, high-performance, and easily deployable architecture. (Read the full ADRs in `DECISIONS.md`).

1. **FAISS over Qdrant (ADR-001):** We chose Facebook's FAISS (Flat Index) instead of a dedicated vector database. It runs completely in-process, requires zero infrastructure, and is blisteringly fast for sub-100K cached vectors. When scaling beyond 100K, the `VectorStore` interface allows for a drop-in Qdrant replacement.
2. **Rule-Based Router over ML (ADR-002):** Instead of waiting to train a complex ML classifier, AegisProxy uses tiktoken counting and keyword heuristics. This ships faster, is completely transparent, and captures >85% of routing decisions accurately.
3. **SQLite over Postgres (ADR-003):** Telemetry is persisted in a local SQLite file using WAL (Write-Ahead Logging) mode. This removes the need for a heavy database server while still supporting the concurrency needed for a proxy node.
4. **all-MiniLM-L6-v2 (ADR-004):** The embedding model had to be small and fast. At 80MB, it runs purely on the CPU, taking only ~14ms to embed a prompt, ensuring the semantic cache lookup never becomes a bottleneck.

---

## ⚙️ Configuration & API Reference

AegisProxy is highly configurable via environment variables (`.env`).

<details>
<summary><strong>View Environment Variables</strong></summary>

| Variable | Description | Default |
| :--- | :--- | :--- |
| `OPENAI_API_KEY` | Your OpenAI API key | - |
| `GEMINI_API_KEY` | Your Google Gemini API key | - |
| `SIMPLE_MODEL` | The model to use for the simple routing tier | `gpt-3.5-turbo` |
| `COMPLEX_MODEL` | The model to use for the complex routing tier | `gpt-4o` |
| `REDIS_URL` | Redis connection string for the semantic cache | `redis://localhost:6379` |
| `SIMILARITY_THRESHOLD` | Base cosine similarity required for a cache hit | `0.92` |
| `ADAPTIVE_THRESHOLD_ENABLED`| Auto-tunes the similarity threshold based on hit rate | `true` |
| `COMPRESS_THRESHOLD` | Token count at which context compression kicks in | `2000` |
| `COMPRESS_MIN_TURNS` | Min conversation turns required before compressing | `6` |

</details>

<details>
<summary><strong>View API Routes</strong></summary>

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `POST` | `/v1/chat/completions` | OpenAI-compatible completions endpoint. |
| `GET`  | `/health` | Server health check. |
| `GET`  | `/v1/telemetry/summary`| Aggregated analytics (cache hits, latency, cost). |
| `GET`  | `/v1/threshold` | View the current adaptive similarity threshold. |
| `DELETE`| `/v1/cache` | Flush the entire semantic cache (FAISS + Redis). |

</details>

---

## 🧰 Tech Stack

![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=for-the-badge&logo=fastapi) ![LiteLLM](https://img.shields.io/badge/LiteLLM-1A1A1A?style=for-the-badge) ![FAISS](https://img.shields.io/badge/FAISS-4B8BBE?style=for-the-badge) ![Redis](https://img.shields.io/badge/redis-%23DD0031.svg?style=for-the-badge&logo=redis&logoColor=white) ![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white) ![Pytest](https://img.shields.io/badge/pytest-%23ffffff.svg?style=for-the-badge&logo=pytest&logoColor=2f9fe3)

---

## 🧪 Testing & Benchmarks

AegisProxy ships with a rigorous test harness. The claims in this README aren't marketing—they are enforced by the CI pipeline.

**Test Suite:**
- **149 passing tests** (0 failures) covering unit, integration, and E2E scenarios.

**Benchmark Harness (`benchmarks/run_benchmark.py`):**
Our internal benchmark on 1000 labeled prompts enforces strict performance assertions:
- **Routing Accuracy:** `87.70%` (Assertion requires ≥85%)
- **Cache Hit Rate:** `52.00%` (Assertion requires ≥40%)
- **p95 Latency:** `729.2 ms` (Assertion requires ≤5000ms)
- **Speedup Factor:** `18.0x` faster on cached hits.

---

## 📂 Project Structure & Roadmap

All planned phases are **100% Complete**.

| Phase | Description | Status |
| :--- | :--- | :--- |
| **0** | Architecture, ADRs, Docker & Repository Setup | ✅ Complete |
| **1** | Core API Gateway, OpenAI Schema, Streaming Passthrough | ✅ Complete |
| **2** | Multi-Provider Proxy (LiteLLM) & Failover | ✅ Complete |
| **3** | Semantic Cache (FAISS + Redis) & Model Router | ✅ Complete |
| **4** | Telemetry, Cost Tracking (SQLite WAL) | ✅ Complete |
| **5** | Cache Invalidation API & Namespace Management | ✅ Complete |
| **6** | Static Dashboard Frontend (Real-time charts) | ✅ Complete |
| **7** | Benchmarking Harness & Latency Percentiles | ✅ Complete |
| **8** | Portfolio-Grade Documentation | ✅ Complete |
| **9** | Docker Orchestration & CI/CD Pipelines | ✅ Complete |

---

## ❓ FAQ

**What happens when the FAISS index gets too large?**
FAISS Flat indexing is fast up to ~100K vectors. Beyond that, memory usage and search time will grow linearly. You can use the `DELETE /v1/cache` endpoint to flush the cache, or migrate to Qdrant (see ADR-001).

**Does any of my data leave my machine?**
Only the final forwarded prompt is sent to your selected upstream LLM provider (e.g., OpenAI). All telemetry, SQLite data, Redis caches, and FAISS embeddings are generated and stored 100% locally on your hardware.

**Why did my cache miss on the exact same question?**
AegisProxy's Adaptive Threshold Manager might have temporarily tightened the similarity threshold due to a spike in false positives, causing a near-match to be rejected. Check the active threshold via `GET /v1/threshold`.

**Does this work with streaming?**
Yes! If you set `stream=True` in your API call, AegisProxy correctly bypasses context compression and the semantic cache, creating a direct SSE tunnel to the provider for zero-latency generative output.

---

## 📚 Meta

- **Documentation Hub:** Explore the `docs/` folder for deep dives into [Architecture](./docs/ARCHITECTURE.md), [Deployment](./docs/DEPLOYMENT.md), and [Troubleshooting](./docs/TROUBLESHOOTING.md).
- **Contributing:** See [CONTRIBUTING.md](./CONTRIBUTING.md).
- **License:** MIT License. See [LICENSE](./LICENSE) for details.

---
*Built with ❤️ utilizing FastAPI, LiteLLM, FAISS, and sentence-transformers.*
*AegisProxy — Your intelligent shield for the LLM era.*
