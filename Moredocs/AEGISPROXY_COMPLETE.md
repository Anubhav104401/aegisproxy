# AegisProxy — The Complete Reference

**Everything about this project in one file: what it is, why every decision was made, every line of the backend, every element of the frontend, every test, and every change made to it.**

*AegisProxy v2.0.0 · consolidated 4 September 2026*

---

## What this document is

This is the union of four documents written over three days, plus the change log from the final round of work. It replaces all of them.

| Part | Was | Covers | Lines |
| :-- | :-- | :-- | --: |
| **[I](#part-i--zero-to-hero)** | `ZERO_TO_HERO.md` | Concepts from scratch, the tech stack, the request lifecycle, the machine learning in depth, and a complete frontend manual | 3,864 |
| **[II](#aegisproxy--backend-line-reference)** | `BACKEND_LINE_REFERENCE.md` | Every function, class, constant, SQL statement and regex in `app/`, anchored to line numbers | 4,347 |
| **[III](#aegisproxy--complete-coverage)** | `COMPLETE_COVERAGE.md` | All 413 tests, the benchmarks, the scripts, `charts.js`, and an audit of every markdown file against the code | 1,199 |
| **[IV](#part-iv--change-log)** | *the change reports* | Three rounds of changes, including the two conclusions that turned out to be wrong | new |

**Coverage is complete.** Every line of the repository is documented somewhere in Parts I–III — 35,942 lines, verified by the ledger at the end of Part III. The only exclusions are a PNG and a vendored third-party library.

## How to read it

**If you have ten minutes** — read Part 0 and Part 1 of Part I. That is the whole project in plain English, assuming no programming knowledge.

**If you are picking up the code** — Part I for the shape of it, then Part II as a reference while you work.

**If you are presenting it** — Part I §6 (how routing decides), Part I §10 (the honest limitations), and Part IV §4 (current state). Part IV §5 is the part worth reading twice.

**If something is broken** — Part IV first. It is the most recent and the most operational.

## A note on the tone

This document records mistakes as prominently as successes. Two confident conclusions in Part IV turned out to be wrong, and both are written up in full rather than quietly corrected. Several bugs in the codebase are described with the reasoning that produced them.

That is deliberate. A reference that only records what turned out to be right teaches you less, and — for a system whose central claim is *"the numbers we report are honest"* — it would be the wrong document to write.

Where a figure is measured, it says so. Where it is a projection, it says that too. Where a price is unconfirmed, it is marked `unverified` in the code and described that way here.

---

## The 30-second version

AegisProxy sits between your application and 100+ LLM providers, speaking OpenAI's API so switching to it is a one-line change:

```python
client = OpenAI(base_url="http://localhost:8000/v1", api_key="...")
```

For every request it:

1. **Routes** — a trained classifier reads the prompt, scores its difficulty, and a contextual bandit picks the cheapest model that can handle it
2. **Caches** — semantically, so *"what is the capital of France?"* and *"tell me France's capital city"* share one answer
3. **Compresses** — summarises old conversation turns instead of re-sending them
4. **Governs** — per-tenant budgets, rate limits, circuit breakers, PII redaction
5. **Records** — every request, with its full routing decision, into a queryable history database

**Current state:** 14 models across three tiers, all probed live. 389 tests passing. Three-tier routing verified end to end at 0.4 s / 3.4 s / 1.0 s.

---
---

# PART I — Zero to Hero


**A complete, assume-nothing explanation of this project.**

This document is written for someone who has never written a line of code, and it does not stop there — it goes all the way down to individual lines, individual colours, individual error messages, and the reasoning behind every algorithm chosen. If you read it start to finish you will be able to explain this project to an engineer, change anything in it, and defend every decision in it.

**How to use this document.** Read Parts 0–3 in order; they build on each other. Parts 4–8 are reference — jump to what you need. Part 9 (Change Recipes) is the "I want to change X, where do I click" section. Part 11 is a glossary; if a word confuses you, look there first.

Everything here was written by reading the actual code in this repository, not from memory. Where a number is a measurement, it says so. Where it is an estimate, it says that too.

---

## Table of contents

| Part | What it covers |
| :-- | :-- |
| **[0](#part-0--for-someone-who-has-never-coded)** | For someone who has never coded — every concept from scratch |
| **[1](#part-1--what-this-project-actually-is)** | What this project actually is, and the problem it solves |
| **[2](#part-2--the-complete-tech-stack)** | The complete tech stack — every technology and why it was picked |
| **[3](#part-3--the-life-of-one-request)** | The life of one request — ports, JSON, and all 14 steps |
| **[4](#part-4--every-file-explained)** | Every file, folder by folder |
| **[5](#part-5--the-machine-learning-in-depth)** | The machine learning, in depth — what, why, how, and what else was possible |
| **[6](#part-6--how-complexity-and-category-are-actually-decided)** | How complexity and category are actually decided |
| **[7](#part-7--cost-telemetry-end-to-end)** | Cost telemetry, end to end |
| **[8](#part-8--the-frontend-manual)** | The frontend manual — every element, every string, every colour |
| **[9](#part-9--change-recipes)** | Change recipes — "I want to change X" |
| **[10](#part-10--honest-limitations)** | Honest limitations |
| **[11](#part-11--glossary)** | Glossary |

---
---

# Part 0 — For someone who has never coded

Skip this part if you already know what an API and a server are. Otherwise, read it — the rest of the document assumes it.

## 0.1 What is a program, a server, and a port?

A **program** is a file of instructions a computer runs. This project is a program written in a language called **Python**.

Most programs you know start, do something, and stop. A **server** is a program that starts and then *waits forever*, listening for other programs to ask it questions. When a question arrives it answers and goes back to waiting.

For one computer to hold many servers at once without them getting confused, each server claims a numbered **port**. A port is like an apartment number: the street address (the **IP address**, e.g. `127.0.0.1`, which always means "this same computer") gets you to the building; the port number gets you to the right door.

**AegisProxy listens on port 8000.** Written out in full, when it runs on your own machine, its address is:

```
http://localhost:8000
```

- `http://` — the language spoken (HyperText Transfer Protocol)
- `localhost` — this computer (a friendly name for `127.0.0.1`)
- `8000` — the door AegisProxy is standing behind

That number is set in exactly three places, and all three agree:

| File | Line says | Meaning |
| :-- | :-- | :-- |
| `Dockerfile` | `EXPOSE 8000` | Declares the container uses this port |
| `Dockerfile` | `CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]` | Actually starts the server on it |
| `docker-compose.yml` | `- "${PORT:-8000}:8000"` | Connects your computer's port 8000 to the container's port 8000 |

`--host 0.0.0.0` means "accept connections from anywhere", not just from inside the container. Without it, nothing outside the container could reach the server.

There is a second server in this project: **Redis**, on **port 6379**. It's a memory store, explained in Part 2.

## 0.2 What is an API?

An **API** (Application Programming Interface) is a set of agreed questions a server will answer, and the exact shape those questions must take.

A human-facing website gives you buttons. An API gives you **endpoints** — URLs designed for other programs, not people. For example:

```
POST http://localhost:8000/v1/chat/completions
```

- `POST` — the **HTTP method**; means "I'm sending you data, do something with it". (`GET` means "just give me information".)
- `/v1/chat/completions` — the **path**; which specific question you're asking.

## 0.3 What is JSON, really?

This is important, because one of your questions was specifically about how JSON gets created.

Computers send data over a network as a stream of characters — text, essentially. But programs work with structured things: lists, labelled values, nested groups. **JSON** (JavaScript Object Notation) is an agreed way to write those structures down as plain text so they survive the trip.

Here is the same information in two forms.

**As a structure inside a running program (Python):**

```python
{
    "model": "gpt-4o",
    "messages": [
        {"role": "user", "content": "Hello!"}
    ]
}
```

**As JSON text on the wire:**

```
{"model":"gpt-4o","messages":[{"role":"user","content":"Hello!"}]}
```

They mean the same thing. The second is just the first flattened into characters.

JSON has exactly six kinds of value, and that is the whole language:

| Kind | Looks like | Meaning |
| :-- | :-- | :-- |
| String | `"hello"` | Text, always in double quotes |
| Number | `42` or `3.14` | No quotes |
| Boolean | `true` / `false` | Yes or no, lowercase |
| Null | `null` | "no value" |
| Array | `[1, 2, 3]` | An ordered list, square brackets |
| Object | `{"a": 1}` | Labelled values, curly braces |

That's it. Everything else is those six nested inside each other.

### 0.3.1 "What algorithm converts plain text into JSON?"

**None — and this is worth being precise about, because it is a common misconception.**

There is no clever algorithm, no machine-learning model, and no parsing step that looks at a sentence like *"Hello, how are you?"* and figures out it should become OpenAI's request format. **The structure is supplied by the programmer, not inferred from the text.**

Here is what actually happens, in four steps:

**Step 1 — a human (or their code) decides the structure.** Someone writes:

```python
messages = [{"role": "user", "content": "Hello, how are you?"}]
```

The words `role`, `user`, `content` and the list-of-objects shape are **not derived from the sentence**. They come from OpenAI's published specification. The programmer read that spec and typed the structure by hand. The sentence is just dropped into the `content` slot as a string.

**Step 2 — a library serialises it.** The OpenAI Python SDK (or any HTTP library) calls a function equivalent to `json.dumps()`. **Serialisation** is the mechanical process of walking the structure and writing characters:

- see a dictionary → write `{`
- for each label → write `"label":`
- see a string → write it in double quotes, escaping any `"` or newline inside it
- see a list → write `[`, then each item separated by commas, then `]`
- close with `}`

It is a straightforward recursive walk. Roughly 40 lines of code. Nothing is decided; everything is transcribed.

**Step 3 — it travels as an HTTP request.** The resulting text is placed in the **body** of a POST request, with a header saying `Content-Type: application/json` so the receiver knows how to read it. What actually crosses the network looks like this:

```
POST /v1/chat/completions HTTP/1.1
Host: localhost:8000
Content-Type: application/json
Authorization: Bearer sk-...
Content-Length: 71

{"model":"gpt-4o","messages":[{"role":"user","content":"Hello, how are you?"}]}
```

**Step 4 — AegisProxy deserialises and validates it.** On arrival, the reverse happens: the characters are parsed back into a structure, and then **Pydantic** (a validation library) checks it against a template defined in [`app/models.py`](app/models.py):

```python
class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    stream: bool = False
    max_tokens: int | None = None
    ...
    model_config = {"extra": "allow"}
```

This class *is* the contract. It says: `model` must be present and must be text; `messages` must be a list where every item is a `ChatMessage`; `stream` defaults to `false` if absent. If the incoming JSON violates any of that, FastAPI returns **HTTP 422** with a description of exactly which field was wrong — the programmer writes no validation code at all.

`"extra": "allow"` is deliberate: any OpenAI field this project doesn't explicitly list (`seed`, `response_format`, `logit_bias`, …) is kept and passed through to the provider untouched, rather than being silently dropped.

**So: the "algorithm" that satisfies the OpenAI request format is a specification that humans read and a serialiser that transcribes.** The intelligence in this project is in what happens *after* the JSON arrives, not in creating it.

### 0.3.2 Where AegisProxy *does* create JSON

Three places, all the same mechanical serialisation in the other direction:

1. **The response back to your app** — `JSONResponse(content=response_data)` in [`app/main.py`](app/main.py:683). Python structure → JSON text.
2. **Streaming chunks** — `f"data: {json.dumps(chunk.model_dump())}\n\n"` in [`app/proxy.py`](app/proxy.py). Each fragment of a live answer, wrapped in Server-Sent Events format.
3. **Storage of complex values** — the bandit's context vector is stored in the database as a JSON string, because SQLite has no array column type.

## 0.4 What is a proxy / middleware?

A **proxy** sits between two parties and passes messages along, doing something useful in the middle.

```
Without a proxy:
   Your app  ──────────────────────────────▶  OpenAI

With AegisProxy:
   Your app  ────▶  AegisProxy  ────▶  OpenAI / Anthropic / Google / Groq / …
                         │
                    decides which one,
                    remembers answers,
                    counts the money
```

**Middleware** is the same idea — software in the middle of a pipeline. Your app doesn't know AegisProxy exists; it thinks it's talking to OpenAI. That's the entire point of being **OpenAI-compatible**: it speaks the exact same API, so switching to it is a one-line change:

```python
# Before
client = OpenAI(api_key="sk-...")

# After
client = OpenAI(base_url="http://localhost:8000/v1", api_key="sk-...")
```

## 0.5 What is an LLM, a token, and why does this cost money?

A **Large Language Model** (LLM) is a program trained on enormous amounts of text that predicts what text should come next. ChatGPT, Claude and Gemini are LLMs. You send words in, you get words out.

Companies charge per **token**. A token is a chunk of text — roughly ¾ of an English word, or about 4 characters. "Hello" is 1 token. "Hello, how are you doing today?" is about 8.

Pricing is quoted **per million tokens**, and input and output are priced differently (output is always more expensive because generating is harder than reading). From [`config/model_catalog.yaml`](config/model_catalog.yaml):

| Model | Input per 1M | Output per 1M |
| :-- | --: | --: |
| GPT-4o | $2.50 | $10.00 |
| GPT-4o mini | $0.15 | $0.60 |
| Claude Opus 5 | $5.00 | $25.00 |
| Claude Haiku 4.5 | $1.00 | $5.00 |

**GPT-4o mini is about 17× cheaper than GPT-4o.** That single fact is the entire commercial reason this project exists. If a question is simple enough that the cheap model answers it just as well, sending it to the expensive one is money set on fire — and most traffic is simple.

## 0.6 What is Docker?

Software that runs on your laptop often refuses to run on a server: different Python version, missing libraries, wrong operating system. **Docker** solves that by packaging the program *together with everything it needs* into an **image** — a sealed box.

- **Image** — the sealed box: the exact Python version, exact library versions, your code, and (in this project) the pre-trained ML model.
- **Container** — a running copy of that image.
- **Volume** — a folder that survives when the container is thrown away, so your data isn't lost on restart.

This project uses two containers: `app` (AegisProxy itself) and `redis`. Three volumes: `app-data` (the databases and vector index), `redis-data`, and `model-cache`.

You run the whole thing with:

```bash
docker compose up --build
```

`--build` means "construct the image first". The first build takes several minutes because it downloads Python libraries, downloads the embedding model, and **trains the router's ML model**. After that, Docker caches those layers and rebuilds are fast.

---
---

# Part 1 — What this project actually is

## 1.1 The problem

Say you're building a product with an LLM in it. Your users ask things like:

- *"hi"*
- *"what's the capital of France?"*
- *"Analyse this 400-line function, find the race condition, prove why it happens, and propose three fixes with trade-offs."*

If you send all three to GPT-4o, you pay frontier prices for all three. But the first two would have been answered identically by a model costing a fraction as much.

Three separate wastes are happening:

1. **Over-powered models on easy questions** — paying $2.50/1M for something a $0.15/1M model handles perfectly.
2. **Answering the same question repeatedly** — in an agent loop or a support bot, the same question arrives hundreds of times a day, and you pay every time.
3. **Sending an entire conversation history every time** — by turn 30, you're re-sending turns 1–29 on every request, and paying for them again.

And underneath all three: **you can't see any of it.** The provider's bill is one number at the end of the month, with no breakdown by question type, no idea what's repeated, no idea what you could have saved.

## 1.2 What AegisProxy does about it

| Problem | Mechanism | Where in the code |
| :-- | :-- | :-- |
| Over-powered models | **ML router** — a trained model reads the prompt, judges its difficulty, and picks the cheapest model that can handle it | `app/ml_router.py`, `app/ml/` |
| Repeated questions | **Semantic cache** — remembers answers, and matches questions that *mean* the same thing even if worded differently | `app/cache.py`, `app/vector_store.py` |
| Long conversations | **Context compressor** — summarises older turns, keeps recent ones verbatim | `app/compressor.py` |
| No visibility | **History database + 8-page live console** | `app/storage.py`, `docs/dashboard/` |
| Runaway spend | **Per-tenant budgets, rate limits, circuit breakers** | `app/governance.py` |
| Provider outages | **Cross-provider failover** | `app/proxy.py` |

## 1.3 The thing that makes it interesting

Most "LLM gateways" route with a list of keywords: *if the prompt contains "analyse" or "debug", use the expensive model.* This project started that way — that code still exists in [`app/router.py`](app/router.py) — and it works, but it has a hard ceiling:

- Every new phrasing needs another `if` statement.
- It has no idea whether it's right.
- It can only ever say two things: simple or complex.
- *"Analyse this"* triggers on the word; *"Why is my code slow?"* does not, even though it's harder.

**Version 2 replaced it with a trained model.** The prompt is turned into a 416-number vector, two calibrated classifiers read that vector, a continuous difficulty score comes out, and a contextual bandit picks the actual model — and keeps learning from every request's real cost, latency and user feedback.

Measured on the bundled benchmark: **99.3% versus 93.4%** for the keyword rules on the same test data — **a lift of +5.9 percentage points.** (Part 10 explains, in detail and without flattery, exactly how much that benchmark is worth.)

## 1.4 What it is *not*

Being clear about this saves confusion:

- **It is not an LLM.** It doesn't generate answers. It decides who should.
- **It is not a training system.** The embedding model is frozen and pre-trained; only a small classifier on top is trained here.
- **It is not multi-machine.** One replica. This is a documented, detected constraint, not an oversight (see Part 10).
- **It does not send your prompts anywhere extra.** Embeddings are computed locally. Only the final call to the chosen provider leaves the machine.

---
---

# Part 2 — The complete tech stack

Every technology in this project, what it does, why it was chosen, and what the alternative would have cost.

## 2.1 Language and runtime

### Python 3.11

**What.** The programming language everything server-side is written in.

**Why.** Every LLM provider ships a Python SDK first. The entire ML ecosystem — NumPy, PyTorch, sentence-transformers, FAISS — is Python-native. Writing this in Go or Rust would mean reimplementing or binding to all of it.

**Why 3.11 specifically.** Pinned in the `Dockerfile` (`FROM python:3.11-slim`). 3.11 brought a large interpreter speedup and the `X | None` type syntax used throughout. Pinning matters: 3.12 changed f-string parsing rules, and unpinned Python is how a project that worked yesterday breaks today.

**What was given up.** Raw speed. Python is slower than compiled languages — but this program spends 99% of its time waiting on the network for a provider to answer, so interpreter speed is close to irrelevant here.

### FastAPI 0.115.6

**What.** The web framework — the code that listens on port 8000, matches URLs to functions, and handles requests.

**Why.**
1. **Async-native.** An LLM call takes 1–5 seconds, virtually all of it waiting. FastAPI is built on `asyncio`, so while one request waits, thousands of others make progress on the same thread. A synchronous framework would need a thread per request, and threads are expensive.
2. **Validation is the type annotation.** Writing `body: ChatCompletionRequest` gives you parsing, validation, and a clear 422 error for free.
3. **Automatic API documentation** at `/docs`, generated from those same annotations.

**Alternatives considered.** Flask — synchronous, would need a separate validation layer and a thread pool. Django — an entire web application framework; this project has no HTML templating, no ORM needs, no admin site, so ~90% of Django would be dead weight. Node.js/Express — async by default and perfectly capable, but then the ML would have to live in a second service in another language.

### Uvicorn 0.34.0

**What.** The ASGI server — the thing that actually holds the TCP socket open on port 8000 and feeds requests to FastAPI.

**Why.** FastAPI is a framework, not a server; it needs a host. Uvicorn is the standard, built on `uvloop` (a fast event loop) and `httptools` (a fast HTTP parser). The `[standard]` extra in `requirements.txt` pulls those in.

## 2.2 The gateway layer

### LiteLLM (>=1.30.0)

**What.** A library that speaks to 100+ LLM providers behind one uniform interface.

**Why this is load-bearing.** Every provider has a different API. OpenAI wants `{"messages": [...]}`; Anthropic wants a separate `system` parameter and its own message shape; Google wants `contents` and `parts`. Supporting five providers directly would mean five API clients, five error-handling paths, five streaming formats, and a rewrite each time a provider changes something.

LiteLLM absorbs all of that. This project calls one function and names the model with a provider prefix:

```python
await self.router.acompletion(model="anthropic/claude-sonnet-5", messages=[...])
```

**Specifically, this project uses LiteLLM's `Router`** (not the plain `completion()` function), configured in [`app/proxy.py`](app/proxy.py):

```python
self.router = Router(
    model_list=model_list,        # every model whose API key is configured
    fallbacks=fallbacks,          # cross-provider backup chains
    num_retries=2,
    retry_after=0,
    routing_strategy="simple-shuffle",
    set_verbose=False,
)
```

The `Router` adds retries, load balancing across duplicate deployments, and **automatic failover**: if the chosen model fails after 2 retries, it silently tries the next model in the fallback chain. Those chains are built by `catalog.fallback_chain()`, which deliberately only picks models from a *different provider* — a fallback sharing the primary's provider is useless during exactly the outage it exists for.

**Cost of the choice.** LiteLLM is a large dependency with its own release cadence, and its exception types aren't always consistent — which is why [`app/proxy.py`](app/proxy.py) has a `_map_error()` function that translates bare LiteLLM exceptions into meaningful HTTP status codes (503 for "all deployments in cooldown", 504 for timeouts, 401 for bad credentials). Without that mapping, a provider outage is reported as a 500 — and clients retry on 503 but page a human on 500, so the distinction decides whether an outage wakes someone up at 3am.

### Pydantic 2.10.5 + pydantic-settings 2.7.1

**What.** Data validation (`pydantic`) and environment-variable configuration (`pydantic-settings`).

**Why.** Two jobs:

1. **Request/response schemas** — [`app/models.py`](app/models.py) defines the OpenAI request shape once, and validation is automatic.
2. **Configuration** — [`app/config.py`](app/config.py) defines ~70 settings as a class. Each one automatically reads from an environment variable of the same name in uppercase, with type conversion and a default:

```python
class Settings(BaseSettings):
    similarity_threshold: float = 0.92
    router_ml_enabled: bool = True
    ...
    model_config = {"env_file": ".env", ...}
```

Setting `SIMILARITY_THRESHOLD=0.95` in `.env` overrides the default and is converted to a float. No parsing code, no `os.getenv()` calls scattered through the codebase, and a typo in a value fails loudly at startup instead of silently at 3am.

`get_settings()` is wrapped in `@lru_cache`, so the `.env` file is read exactly once per process.

## 2.3 The machine learning stack

### sentence-transformers 3.3.1 + `all-MiniLM-L6-v2`

**What.** Turns a sentence into a list of 384 numbers (an **embedding**) that captures its meaning.

**Why embeddings at all.** Computers can't compare meaning directly. But if you map every sentence to a point in 384-dimensional space such that similar meanings land near each other, then "meaning similarity" becomes "distance", and distance is arithmetic. This one idea powers both the semantic cache *and* the router.

**Why `all-MiniLM-L6-v2` specifically.**

| Property | Value | Why it matters |
| :-- | :-- | :-- |
| Size | ~80 MB | Fits in a Docker image without complaint |
| Dimensions | 384 | Small enough for fast maths, rich enough to be useful |
| Speed | ~5 ms on CPU | No GPU needed, so deployment is cheap |
| Quality | Strong on semantic similarity benchmarks | It's the most widely used sentence encoder for a reason |
| Licence | Apache 2.0 | Free, commercially usable |

**Alternatives and why not.**

- **OpenAI's `text-embedding-3-small`** — better quality, but it's an API call: costs money per embedding, adds 100–300 ms of network latency to *every single request*, and sends every prompt to a third party. For a component that runs on the hot path of every request, local wins decisively.
- **A larger local model** (`all-mpnet-base-v2`, 768-d) — measurably better quality, but ~3× slower and ~5× larger. Not worth it for routing decisions and cache lookups.
- **BM25 / TF-IDF keyword matching** — fast and free, but purely lexical. "How do I fix this bug?" and "My code is broken, help" share almost no words but mean the same thing. Keyword matching misses that; embeddings catch it.

**The crucial efficiency detail:** the embedding is computed **exactly once per request** and shared by the router and the cache. That is why adding ML routing cost roughly zero — the expensive part (the encoder pass) was already being paid for by the cache.

### NumPy (>=1.24)

**What.** Fast numerical arrays for Python.

**Why.** Every ML operation here is matrix arithmetic. NumPy runs those in optimised C, typically 50–100× faster than Python loops. The router's entire inference is `X @ W + b` followed by a softmax — one NumPy line, about 20 microseconds.

### FAISS (faiss-cpu >=1.9.0)

**What.** Facebook AI Similarity Search — a library for finding the nearest vectors among millions, fast.

**Why.** The cache asks: *"of every prompt I've seen, which is most similar to this one?"* Comparing against all of them one by one is fine at 100 entries and hopeless at 100,000. FAISS makes it fast.

Two index types are used, and the store switches between them automatically:

| Index | How it searches | Right when |
| :-- | :-- | :-- |
| `IndexFlatIP` | Compares against every vector — exact | Small corpus. Perfect recall, O(n) |
| `IndexHNSWFlat` | Navigates a graph, checking a fraction — approximate | Large corpus. ~logarithmic, >95% recall |

Both are wrapped in **`IndexIDMap2`**, which lets each vector carry an explicit permanent ID instead of being addressed by its position. That matters because positions shift when you delete something; IDs don't. Version 1 stored the position→key mapping in a separate JSON file that could drift out of sync after a crash — the pointer database replaced it.

**HNSW** stands for Hierarchical Navigable Small World (Malkov & Yashunin, 2016). Think of it as a road network with motorways and side streets: you take the motorway to get near your destination, then drop to local roads. Search visits a small fraction of the total vectors.

**Alternatives.** Pinecone/Weaviate/Qdrant — hosted vector databases, excellent, but they're network calls (latency + cost + another service to run). ScaNN — Google's equivalent, comparable, less ubiquitous. Brute-force NumPy — what you'd write yourself; fine to a few thousand vectors, then not.

### tiktoken 0.8.0

**What.** OpenAI's tokeniser — counts tokens exactly the way the billing system does.

**Why.** Cost is per token, so an approximate count means an approximate bill. Used in [`app/compressor.py`](app/compressor.py) and [`app/router.py`](app/router.py).

**Note the deliberate inconsistency:** the ML feature extractor in [`app/ml/features.py`](app/ml/features.py) uses `n_chars / 4.0` instead of calling tiktoken — a cheap approximation. That's on purpose: it's on the hot path of every request, it's one of 416 input numbers, and a tokeniser call there would cost more than the accuracy is worth. Exact counting is used where money depends on it; approximation where only a feature value does.

## 2.4 Storage

### SQLite (via Python's built-in `sqlite3`)

**What.** A complete SQL database that lives in a single file, with no separate server process.

**Why not PostgreSQL.** Postgres would mean another container, another service to keep alive, connection pooling, and a network round trip for every query. This gateway's data is one row per request — at a very busy 100 requests/second that's 8.6M rows/day, which SQLite handles without complaint. The moment you need multiple machines writing to one database, that calculus flips (see Part 10).

**Two pragmas set on every connection**, in [`app/storage.py`](app/storage.py):

```python
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=NORMAL")
```

- **WAL** (Write-Ahead Logging) — readers no longer block writers. Without it, the dashboard reading history would stall requests trying to write it.
- **synchronous=NORMAL** — doesn't force a disk flush on every single commit. Slightly weaker durability in a hard power-cut, far better throughput. The right trade for telemetry data, which is valuable but not financial-ledger critical.

**Writes are serialised** behind a single `threading.RLock` (`_write_lock`). SQLite handles concurrent readers fine but only one writer; serialising in-process avoids "database is locked" errors under the async event loop.

### Redis 7 (redis-py 5.2.1)

**What.** An in-memory key-value store, running as a second container on port 6379.

**Why it's separate from SQLite.** Different jobs:

| | SQLite | Redis |
| :-- | :-- | :-- |
| Holds | Metadata: who, when, how much, which model | The actual cached response bodies |
| Optimised for | Complex queries, filtering, aggregation | Speed and automatic expiry |
| Speed | Fast | Very fast (memory, not disk) |
| Expiry | Manual sweeping | Built in — `SET key value EX 86400` |

Cached response payloads can be tens of kilobytes each. Storing them in SQLite would bloat the file and slow every analytics query that has to scan around them.

Redis also runs the **rate limiter**, using an atomic Lua script (Part 4.10) so that the limit is enforced correctly even if several replicas share one bucket.

**Redis is configured to degrade gracefully.** In `docker-compose.yml`:

```
--maxmemory 512mb --maxmemory-policy allkeys-lru
```

When it fills up, it evicts the least-recently-used keys rather than refusing writes. And every Redis call in [`app/cache.py`](app/cache.py) is wrapped in a `try/except` that treats a failure as a cache miss. **A cache outage must never become a total outage.**

### structlog 24.4.0

**What.** Structured logging — logs are key-value data, not sentences.

**Why.** Compare:

```
2026-09-03 20:14:02 INFO Routed request abc123 to gpt-4o-mini (tier=simple, 4ms)
```
```json
{"event":"router.decision","request_id":"abc123","model":"gpt-4o-mini","tier":"simple","latency_ms":4.1,"level":"info","timestamp":"2026-09-03T20:14:02Z"}
```

The first requires a regular expression to analyse. The second can be queried directly by any log platform: *"show me every decision where tier=complex and latency_ms > 10"*. In [`app/main.py`](app/main.py:62), `_configure_logging()` emits JSON when `LOG_JSON=true` (the container default) and human-readable colour when it's false (local development).

## 2.5 The frontend

**Deliberately, there is no framework.** No React, no Vue, no build step, no `node_modules`, no bundler. The console is:

| File | Lines | What it is |
| :-- | --: | :-- |
| `docs/dashboard/index.html` | 512 | Structure — every page's skeleton |
| `docs/dashboard/css/style.css` | 561 | All styling, driven by CSS variables |
| `docs/dashboard/js/api.js` | 129 | Every network call to the gateway |
| `docs/dashboard/js/ui.js` | 241 | Formatting helpers and UI building blocks |
| `docs/dashboard/js/charts.js` | 264 | Chart.js configuration |
| `docs/dashboard/js/pages.js` | 860 | One render function per page |
| `docs/dashboard/js/app.js` | 610 | Navigation, state, refresh loop, actions |
| `docs/dashboard/js/chart.umd.min.js` | — | Chart.js library, vendored locally |

**Why no framework.**

1. **Zero build step.** Edit a file, refresh the browser. No `npm install`, no compile, no watching a bundler.
2. **It ships inside the Python image.** FastAPI serves the folder directly (`app.mount("/dashboard", StaticFiles(...))`). No second container, no CDN, no separate deploy.
3. **It's a dashboard, not an application.** The interactivity is: switch pages, fetch data, draw charts, open a modal. That's what plain JavaScript is for. React earns its complexity when you have deep component trees with intricate shared state; this has neither.
4. **Nothing to keep up to date.** No dependency tree, no supply-chain risk, no framework major version to migrate through in two years.

**The cost of that choice, honestly:** HTML is built by string concatenation rather than components, so escaping user text is a manual discipline (`UI.esc()` — used everywhere it must be). There's no reactive re-render; each page render rebuilds its section wholesale. At this size that's a good trade; at 10× the size it wouldn't be.

**Chart.js** is the one frontend dependency, vendored as `chart.umd.min.js` so the console works with no internet connection.

**Fonts** are the exception — `Inter` and `JetBrains Mono` load from Google Fonts, with system-font fallbacks defined in the CSS so the console still looks right offline.

## 2.6 Testing and quality

| Tool | Version | Role |
| :-- | :-- | :-- |
| pytest | 8.3.4 | Test runner — 413 tests |
| pytest-asyncio | 0.25.2 | Lets tests `await` async functions |
| ruff | 0.9.4 | Linter and formatter (replaces flake8 + isort + more), written in Rust, near-instant |

**The test suite has three layers**, and the middle one is the interesting design decision:

1. **Unit tests** — each module alone, with mocks. Free, instant.
2. **Integration tests** (`tests/test_integration.py`, `tests/stub_provider.py`) — a **fake OpenAI-compatible server on a real network socket**. LiteLLM connects to it over real HTTP and cannot tell it isn't OpenAI. Everything below the transport layer runs exactly as in production. **Free to run.**
3. **Live tests** (`tests/test_e2e.py`) — real provider calls. Costs money; **self-skips** when no API key is present.

Layer 2 is why the pipeline is testable at all. Before it existed, the only end-to-end coverage required paid credentials and was therefore almost always skipped — which is precisely how the two most embarrassing bugs in this project's history (the NumPy truthiness crash and the failover cost misattribution) survived a "passing" test suite.

## 2.7 The complete dependency list, annotated

From [`requirements.txt`](requirements.txt):

```
fastapi==0.115.6            # web framework
uvicorn[standard]==0.34.0   # ASGI server (holds port 8000)
httpx==0.28.1               # async HTTP client (used by LiteLLM and tests)

pydantic==2.10.5            # data validation
pydantic-settings==2.7.1    # env-var configuration

litellm>=1.30.0             # 100+ provider abstraction
tiktoken==0.8.0             # exact OpenAI token counting

sentence-transformers==3.3.1 # MiniLM embeddings

numpy>=1.24.0               # all ML maths
faiss-cpu>=1.9.0            # vector similarity search

redis==5.2.1                # cache payloads + rate limiting

sqlmodel==0.0.22            # (legacy, largely unused — storage.py uses raw sqlite3)
sqlalchemy==2.0.37          # (pulled in by sqlmodel)

structlog==24.4.0           # structured JSON logging
pyyaml==6.0.2               # reads model_catalog.yaml and routing_rules.yaml

pytest==8.3.4               # tests
pytest-asyncio==0.25.2      # async tests
ruff==0.9.4                 # linting

aiofiles>=24.1.0            # async static file serving

opentelemetry-sdk>=1.20.0                    # distributed tracing (opt-in)
opentelemetry-exporter-otlp-proto-grpc>=1.20.0
opentelemetry-instrumentation-fastapi>=0.41b0
```

**One notable install trick**, in the `Dockerfile`:

```dockerfile
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
```

`sentence-transformers` depends on PyTorch, and pip's default Linux wheel bundles the entire CUDA GPU runtime. This gateway never touches a GPU — the embedder runs on CPU either way. Installing the CPU-only build *first* takes the PyTorch package from ~2.4 GB to 773 MB, and the shipped image from **3.53 GB to 2.85 GB**, with zero behavioural change.

---
---

# Part 3 — The life of one request

This is the most important section. Follow one request all the way through, and the whole system makes sense.

## 3.1 Ports and addresses, definitively

| Service | Port | Address inside Docker | Address from your machine |
| :-- | :--: | :-- | :-- |
| AegisProxy | **8000** | `http://app:8000` | `http://localhost:8000` |
| Redis | **6379** | `redis://redis:6379` | not exposed (internal only) |

Inside the Docker network, containers reach each other by **service name** — that's why `docker-compose.yml` sets `REDIS_URL=redis://redis:6379`, overriding whatever `.env` says. The same `.env` then works both locally (`localhost`) and in a container (`redis`).

Redis is deliberately **not** published to your host. Nothing outside the compose network can reach it.

To run AegisProxy on a different host port:

```bash
PORT=9000 docker compose up
```

The compose line `- "${PORT:-8000}:8000"` reads: *host port `$PORT` (default 8000) → container port 8000*. The container is always 8000 internally.

### The full endpoint map

| Method | Path | Auth | Purpose |
| :-- | :-- | :-- | :-- |
| `POST` | `/v1/chat/completions` | tenant key if `REQUIRE_AUTH` | **The main endpoint** |
| `GET` | `/health` | open | Liveness — always cheap, no dependencies |
| `GET` | `/ready` | open | Readiness — checks embedder, index, router, Redis |
| `GET` | `/metrics` | open | Prometheus metrics |
| `GET` | `/docs` | open | Auto-generated interactive API docs |
| `GET` | `/` | open | Service info |
| `GET` | `/dashboard` | open (page only) | The console (its *data* is gated) |
| `GET` | `/v1/analytics/*` | read gate | 11 analytics endpoints |
| `GET` | `/v1/history`, `/v1/history/{id}`, `/v1/history.csv` | read gate | Request history |
| `POST` | `/v1/feedback` | open | Thumbs up/down |
| `POST` | `/v1/router/explain` | open | **Dry-run the router — bills nothing** |
| `GET` | `/v1/router/info` | open | Model card, bandit state, catalog |
| `POST` | `/v1/router/reload` | admin | Hot-reload catalog + model artifact |
| `POST` | `/v1/router/train` | admin | Retrain the classifier |
| `POST` | `/v1/cache/sweep`, `/v1/cache/persist` | admin | Cache maintenance |
| `DELETE` | `/v1/cache`, `/v1/cache/{key}`, `/v1/pointers/{key}` | admin | Cache eviction |
| `GET`/`POST`/`DELETE` | `/v1/tenants*` | admin | Tenant management |
| `GET`/`PATCH` | `/v1/config` | admin (PATCH) | Runtime settings |
| `GET` | `/v1/control/status` | open | Says whether the control plane is locked |
| `POST` | `/v1/breaker/reset` | admin | Reset circuit breakers |
| `GET` | `/admin/usage`, `/admin/logs`, `/admin/savings` | read gate | Legacy cost reporting |
| `GET` | `/v1/telemetry`, `/v1/telemetry/summary` | read gate | Legacy telemetry |
| `GET`/`POST` | `/v1/threshold`, `/v1/threshold/evaluate` | open | Adaptive cache threshold |

## 3.2 What happens before any request — startup

Before the first request can arrive, the `lifespan` function in [`app/main.py`](app/main.py:131) runs. It builds every long-lived object once, in strict order, because each depends on the previous:

```
 1. get_settings()               read .env, cache it forever
 2. _configure_logging()         JSON or console logs
 3. storage.init_storage()       create tables, run migrations, back up first
 4. tel.init_db()                legacy telemetry tables
 5. register_replica()           record this container, WARN if peers exist
 6. ModelCatalog(...)            read model_catalog.yaml, filter by available API keys
 7. costs.set_catalog(catalog)   make the catalog the authoritative price source
 8. CircuitBreaker(settings)     per-provider failure tracking
 9. BudgetGuard(settings)        per-tenant spend caps
10. ProxyClient(...)             build the LiteLLM Router + fallback chains
11. Embedder()                   LOAD MINILM — the slow step, a few seconds
12. VectorStore(...)             load or create the FAISS index
13. Redis.from_url(...)          connect to Redis
14. RateLimiter(redis)           token buckets
15. SemanticCache(...)           wire embedder + index + redis together
16. IntelligentRouter(...)       load router.npz, load/warm-start the bandit
17. ThresholdManager(...)        adaptive cache threshold
18. _maintenance_loop task       background housekeeping every 300s
```

Everything is stored on `app.state`, FastAPI's per-application container, so request handlers can reach it without globals.

Step 11 is why the container has `start_period: 45s` on its healthcheck — loading MiniLM takes a few seconds, and without the grace period Docker would declare the container unhealthy before it finished booting.

**The maintenance loop** (step 18) runs one task rather than three separate timers, so intervals stay coordinated and shutdown has a single thing to cancel. Every `CACHE_SWEEP_INTERVAL_SECONDS` (default 300) it:

1. Sweeps expired cache pointers
2. Persists the FAISS index to disk
3. Every `ADAPTIVE_THRESHOLD_INTERVAL_SECONDS` (900), re-tunes the cache similarity threshold
4. Saves the bandit's learned weights
5. Updates the index-size gauge

If any iteration throws, it logs a warning and continues. **A failed sweep must not kill the loop.**

## 3.3 The 14 steps

Here is one non-streaming request, end to end. Line references are to [`app/main.py`](app/main.py) unless stated.

---

### Step 1 — Your app builds and sends JSON

```python
from openai import OpenAI
client = OpenAI(base_url="http://localhost:8000/v1", api_key="anything")

client.chat.completions.create(
    model="gpt-4o",
    messages=[{"role": "user", "content": "What is the capital of France?"}]
)
```

The SDK serialises that to JSON (Part 0.3) and POSTs it to port 8000. On the wire:

```
POST /v1/chat/completions HTTP/1.1
Host: localhost:8000
Content-Type: application/json

{"model":"gpt-4o","messages":[{"role":"user","content":"What is the capital of France?"}]}
```

Note `model: "gpt-4o"` — **AegisProxy treats this as a hint, not an instruction.** The router will very likely override it with something cheaper. Your app doesn't need to know or care.

---

### Step 2 — Middleware assigns a correlation ID

[`app/middleware.py`](app/middleware.py) runs **before** the handler:

```python
incoming = request.headers.get("X-Request-ID")
request_id = incoming if incoming and len(incoming) <= 128 else str(uuid.uuid4())
request.state.request_id = request_id
```

If you supplied an `X-Request-ID`, it's honoured — so a trace can span several services. Otherwise a UUID is generated.

**The ID is minted before the handler runs, not after.** The original version generated it afterwards, which meant nothing downstream could reference the ID the client was eventually given. Now the handler, the history row, the router-event ledger and the response header all carry the same one.

A stopwatch starts here too, and on the way out the middleware adds `X-Request-ID` and `X-Response-Time-Ms` headers and writes the legacy telemetry row.

---

### Step 3 — FastAPI validates the body

```python
@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(request: Request, body: ChatCompletionRequest):
```

`body: ChatCompletionRequest` is the whole validation layer. FastAPI parses the JSON and checks it against the Pydantic class. Malformed input never reaches the handler — it gets a 422 describing exactly which field was wrong.

---

### Step 4 — Authentication

```python
principal = security.authenticate(request.headers, settings)
if not principal.authenticated and settings.require_auth:
    return _error(401, "A valid API key is required.", "authentication_error")
```

[`app/security.py`](app/security.py) `authenticate()` in order:

1. Pull a key from `Authorization: Bearer …` or `X-API-Key`.
2. If it matches `ADMIN_API_KEY` (**constant-time comparison** via `hmac.compare_digest`) → admin principal.
3. Otherwise hash it with SHA-256 and look for a tenant with that hash. **Only hashes are stored** — a database read can never reveal a usable credential.
4. If `REQUIRE_AUTH` is on and nothing matched → unauthenticated.
5. Otherwise → the default workspace.

**Why constant-time comparison.** A normal `==` on strings returns as soon as it finds a difference, so comparing against a wrong key that shares the first 10 characters takes measurably longer than one that differs at character 1. An attacker who can time thousands of requests can walk the key out one character at a time. `compare_digest` always takes the same time.

**Default posture:** with no `ADMIN_API_KEY` and `REQUIRE_AUTH=false`, everything is open and every request is the default tenant. That's frictionless for a laptop and is exactly what the console banner and `/v1/control/status` warn about for anything exposed.

---

### Step 5 — Rate limiting (two buckets)

```python
rpm = principal.rpm_limit or settings.default_rpm_limit
result = await limiter.check(principal.tenant_id, rpm, scope="rpm")
if not result.allowed:
    return _error(429, "Rate limit of ... exceeded", "rate_limit_error", headers=result.headers())
```

**RPM** (requests/minute) is checked first because it's exact and cheap.

**TPM** (tokens/minute) is harder, because the true token count isn't known until the provider answers. So it's charged against a pre-flight *estimate*:

```python
def _estimate_request_tokens(body) -> int:
    characters = sum(len(m.content) for m in body.messages if isinstance(m.content, str))
    prompt_tokens = characters // 4
    completion_tokens = body.max_tokens if body.max_tokens else 600
    return max(1, prompt_tokens + completion_tokens)
```

The estimate **deliberately errs high**. Charging too little would let a burst of large requests slip past the limit entirely; charging slightly too much only delays the next request.

After the call, `_reconcile_token_usage()` charges the *difference* if reality exceeded the estimate — and **never refunds**, because refunding an over-estimate would let a client game the limit by declaring a huge `max_tokens` and stopping early.

Both limits default to `0` (unlimited). A 429 comes with `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `Retry-After` headers.

---

### Step 6 — Budget check

```python
budget = budget_guard.status(principal.tenant)
if budget.exceeded:
    return _error(402, "Daily budget exhausted for tenant ...", "budget_exceeded")
```

[`app/governance.py`](app/governance.py) `BudgetGuard` sums `cost_usd` from the history table since midnight (daily) or the 1st (monthly), and compares against the tenant's cap. **HTTP 402 is "Payment Required"** — the semantically correct status.

Results are cached for 20 seconds so the hot path isn't running a SUM query on every request, and the cache is explicitly invalidated after each successful spend.

At 80% of the cap it sets a `warning` flag (surfaced in the console) rather than blocking — so someone can react before traffic stops.

---

### Step 7 — Routing (the interesting part)

```python
override_model = request.headers.get("x-aegisproxy-model-override")
routing = _route(smart_router, body, messages_dicts, embedder,
                 override_model=override_model, principal=principal, request_id=request_id)
```

Inside [`app/ml_router.py`](app/ml_router.py) `route()`:

**7a. Override.** If `X-AegisProxy-Model-Override` is set, everything else is skipped. Operators keep the last word.

**7b. Flatten the messages** — [`app/ml/features.py`](app/ml/features.py) `flatten_messages()`:

```python
text = "\n".join(all message contents)
if last_user and len(parts) > 1:
    text = f"{text}\n{last_user}"      # append the final user turn AGAIN
```

The duplication is a cheap **recency weighting**: the final user turn is what the request is actually about, and in a 30-turn conversation it would otherwise be 1/30th of the embedded text.

**7c. Count tokens** with tiktoken.

**7d. Embed** — 384 numbers from MiniLM, ~5 ms. *This vector is reused by the cache in Step 9.*

**7e. Extract 32 structural features** — length, code density, reasoning markers, and so on (full list in Part 6.2).

**7f. Classify** — the 384 embedding values and the 32 scaled features are concatenated into one 416-number vector, which goes through two calibrated linear heads: complexity (2 classes) and category (8 classes).

**7g. Score difficulty** — blend `P(complex)`, a category prior, prompt length, and reasoning-marker density into a single number in [0, 1], then cut it at thresholds 0.32 and 0.72 to get simple / balanced / complex. (Part 6.4.)

**7h. Confidence gate** — if the classifier's confidence is below `min_confidence` (0.62), consult the keyword router. If they disagree, **escalate to the more capable tier**. Deliberately asymmetric: under-routing a hard prompt produces a bad answer the user reads; over-routing costs a fraction of a cent.

**7i. Safety escalation** — if the prompt matches any pattern in `safety_escalation_patterns` (CVEs, SQL injection, medical, legal, tax, production incidents), force the `complex` tier regardless.

**7j. Long context** — if `token_count >= ROUTER_LONG_CONTEXT_TOKENS` (4000) and the tier is `simple`, bump to `balanced`. Very long contexts are complex by construction, whatever the words say.

**7k. Build the candidate list** from the catalog, filtering by: models in this tier, credentials configured, tenant allow-list, circuit breakers closed, tool/vision capability, context window ≥ `token_count + 1024`.

If that comes back empty, the search **widens rather than fails**: first ignore the circuit breakers (a degraded provider beats no answer), then drop the tier constraint entirely.

**7l. Choose** — the **LinUCB contextual bandit** scores each candidate and picks. With the bandit disabled, the same reward function is evaluated deterministically, so turning exploration off changes *who decides*, not *what "good" means*.

**7m. Record.** The decision is written to `router_events` with its context vector, so it can be replayed later. A `(request_id → arm, context)` entry is held in memory awaiting the outcome. That map is capped at 4096 entries so an abandoned request can't leak memory.

**Result: `SmartRoutingDecision`** — carrying the tier, category, confidence, chosen model, candidate list, estimated cost, the full explanation, the embedding, and the bandit's context vector.

Typical time: **1–6 ms**, of which ~5 ms is the embedding that the cache needed anyway.

---

### Step 8 — Streaming branch (if `stream: true`)

Streaming returns immediately as a `StreamingResponse` wrapping `_stream_with_telemetry()`, which proxies chunks through while accumulating usage, and writes the history row when the stream closes — **including on client disconnect**, because the provider billed for those tokens whether or not anyone read them.

Note that **compression and caching are skipped for streamed requests.** Steps 9–11 below apply to non-streaming only.

---

### Step 9 — Context compression

```python
tokens_before = count_tokens(messages_dicts, body.model)
compressed_messages, compression_ratio = await compress_context(...)
```

[`app/compressor.py`](app/compressor.py) triggers only when **both** are true:

- total tokens > `COMPRESS_THRESHOLD` (2000)
- non-system messages > `COMPRESS_MIN_TURNS` (6)

Then it splits the conversation into three parts: system messages (always kept verbatim), the most recent `COMPRESS_KEEP_RECENT` (4) turns (kept verbatim), and everything older — which is sent to `COMPRESS_SUMMARY_MODEL` (gpt-3.5-turbo) to be summarised into one paragraph, then reinserted as a single message marked `[SUMMARY OF EARLIER CONVERSATION]`.

If summarisation fails for any reason, it returns the original messages unchanged. **A compressor that breaks the request is worse than no compressor.**

**This trades one extra LLM call for a smaller prompt**, so whether it pays is an empirical question, not an assumption. [`benchmarks/compression.py`](benchmarks/compression.py) measures it: **67% median token reduction, net positive at roughly 2.1× return** — but only when each side is priced at its own model's rate. Price the cheap summariser at the expensive primary model's rate and it looks permanently unprofitable, which is a mistake worth not making.

---

### Step 10 — Cache lookup

```python
active_threshold = get_active_threshold(settings, threshold_manager)
cache_result = await cache.lookup(body.model, compressed_messages,
                                  threshold=active_threshold,
                                  tenant_id=principal.tenant_id,
                                  embedding=embedding)   # ← reused from Step 7d
```

[`app/cache.py`](app/cache.py) tries two strategies in order.

**10a. Exact match.** SHA-256 of `model + messages`, namespaced by tenant → `tenant_id:hash`. Look it up in Redis. An exact repeat is extremely common in agent loops and retry storms, and answering from a hash lookup skips the vector search entirely.

On a hit, `storage.touch_pointer()` increments the pointer's hit count. **Missing this call was a real bug**: exact hits weren't credited, so every repeatedly-asked prompt looked like an entry that was stored and never reused — corrupting exactly the "reuse rate" metric meant to identify cache waste.

**10b. Semantic match.** Search FAISS for the 5 nearest vectors, then for each in order:

| Check | If it fails |
| :-- | :-- |
| similarity ≥ threshold (0.92) | stop searching — everything further is worse |
| a pointer row exists for this vector | **delete the orphan vector** and try the next |
| pointer's tenant matches | skip — never leak another tenant's answer |
| pointer state is `active` | skip |
| Redis still has the payload | **tear the entry down** (TTL fired but the vector survived) and try the next |

All five passing → **HIT**. Credit the pointer, return the cached response.

**Why look at 5 neighbours instead of 1.** Once the index is shared across tenants, the single nearest vector may belong to someone else. The correct behaviour is to skip it and consider the next, not to declare a miss.

**The threshold, 0.92.** Cosine similarity runs from −1 to 1. 0.92 is strict — the prompts must be very close in meaning. Too low and you serve wrong answers; too high and the cache never fires. When `ADAPTIVE_THRESHOLD_ENABLED` is on, [`app/adaptive.py`](app/adaptive.py) nudges it ±0.01 every 15 minutes: hit rate above 60% → raise it (too loose); below 20% → lower it (too strict).

---

### Step 11 — Cache hit path

`_serve_cache_hit()` records a history row with `cost_usd = 0.0`, `saved_usd = baseline`, and returns the cached response with:

```
X-Cache: HIT
X-Cache-Kind: exact | semantic
X-Similarity: 0.9461
X-Cost-USD: 0.000000
X-Saved-USD: 0.004512
```

Total time: typically **under 60 ms**, versus 1–5 seconds upstream. **Cache hits are recorded as requests** — they are requests, and they're the ones the product is proudest of. Excluding them would misreport both the hit rate's denominator and the latency distribution.

---

### Step 12 — Upstream call (cache miss)

```python
response_data = await proxy_client.forward(body, model_override=routing.model_selected)
```

[`app/proxy.py`](app/proxy.py) hands off to LiteLLM's `Router.acompletion()`, which handles retries and cross-provider failover. On failure, `_map_error()` translates the exception into a meaningful status: **503** for "all deployments in cooldown", **504** for timeout, **401** for rejected credentials, 500 otherwise.

**Then the failover-attribution step** — one of the more important pieces of correctness in the project:

```python
served_model = _served_model(response_data, routing.model_selected, catalog)
if served_model != routing.model_selected:
    logger.info("upstream.failover", requested=..., served=...)
```

If LiteLLM failed over, **the model that answered is not the one the router chose.** The response's own `model` field is authoritative. Pricing against the routed model would silently misprice every failover. `_served_model()` also normalises the bare name providers return (`mistral-large-latest`) back to the catalog's prefixed form (`mistral/mistral-large-latest`).

---

### Step 13 — Cost, cache write, and learning

```python
cost = costs.estimate_cost(served_model, prompt_tokens, completion_tokens)
baseline = catalog.baseline_cost(prompt_tokens, completion_tokens)
saved = max(0.0, baseline - cost)
```

`baseline_cost` is what this call *would* have cost on `policy.baseline_model` (gpt-4o) with no routing and no cache. The gap is the saving.

Then the response is stored:

```python
store_embedding = cache_result.embedding if cache_result.embedding is not None else embedding
```

**That `is not None` is deliberate and was a real bug.** The natural-looking `cache_result.embedding or embedding` evaluates a NumPy array's truthiness, which raises `ValueError: truth value of an array is ambiguous`. It passed every test because the mocked cache returned `None` — and broke **every live cache miss**.

The cache writes to all three stores: Redis (payload, with TTL), FAISS (vector), pointers table (metadata). When refreshing an existing key it **reuses the same vector ID** so the index never accumulates duplicates of the same prompt.

Then the bandit learns:

```python
smart_router.observe(request_id, success=True, cost_usd=cost, latency_ms=upstream_ms)
```

which computes a reward and applies a Sherman-Morrison rank-1 update to that arm (Part 5.5).

---

### Step 14 — Record and respond

`_record()` writes one row to `history` with ~39 columns, updates the Prometheus metrics, and populates `request.state` for the legacy telemetry middleware. Then:

```
HTTP/1.1 200 OK
X-Cache: MISS
X-Request-ID: 3f2a…
X-Model-Tier: simple
X-Model-Selected: openai/gpt-4o-mini      ← what the router chose
X-Model-Served: openai/gpt-4o-mini        ← what actually answered
X-Route-Source: ml+bandit
X-Route-Confidence: 0.998
X-Cost-USD: 0.000042
X-Saved-USD: 0.000638
X-Compressed: True
X-Compression-Ratio: 1.0
X-Response-Time-Ms: 812.4
```

Your app sees a completely ordinary OpenAI response body. The headers are extra information it can ignore entirely.

## 3.4 The whole pipeline at a glance

```
  Your app
     │  POST /v1/chat/completions  (JSON, port 8000)
     ▼
┌─────────────────────────────────────────────────────────────┐
│ TelemetryMiddleware — mint request_id, start stopwatch      │
├─────────────────────────────────────────────────────────────┤
│ FastAPI — parse + validate against ChatCompletionRequest    │
├─────────────────────────────────────────────────────────────┤
│ authenticate()  ──── 401 if required and missing            │
│ rate limit RPM  ──── 429                                    │
│ rate limit TPM  ──── 429  (pre-flight estimate)             │
│ budget check    ──── 402                                    │
├─────────────────────────────────────────────────────────────┤
│ ROUTE:  flatten → embed(384) → features(32) → 416-d vector  │
│         → complexity head + category head                   │
│         → difficulty score → tier                           │
│         → confidence gate / safety / long-context           │
│         → candidates → LinUCB bandit → MODEL                │
├─────────────────────────────────────────────────────────────┤
│ if stream → SSE passthrough + telemetry, END                │
├─────────────────────────────────────────────────────────────┤
│ COMPRESS: summarise old turns if > 2000 tok and > 6 turns   │
├─────────────────────────────────────────────────────────────┤
│ CACHE LOOKUP:  exact (SHA-256) → semantic (FAISS, ≥0.92)    │
│        HIT ──▶ return cached, cost $0, credit the saving    │
├─────────────────────────────────────────────────────────────┤
│ UPSTREAM: LiteLLM Router → provider (retries + failover)    │
│           resolve who ACTUALLY answered → price against it  │
├─────────────────────────────────────────────────────────────┤
│ STORE: Redis payload + FAISS vector + pointer row           │
│ LEARN: reward → bandit update                               │
│ RECORD: history row + Prometheus metrics                    │
└─────────────────────────────────────────────────────────────┘
     │  200 OK + JSON + X-* headers
     ▼
  Your app
```

## 3.5 One subtlety worth knowing

The router and the cache use **two different text flattenings**:

- Router — `flatten_messages()` in `app/ml/features.py`: contents joined, final user turn repeated.
- Cache — `messages_to_text()` in `app/embedder.py`: `"role: content"` pairs joined.

Because the router's embedding is passed down and reused, **the vector stored in the index is normally the router's flattening.** But when the router doesn't produce one — ML disabled, no artifact, or a header override — the cache computes its own using the second format.

The practical consequence: with `ROUTER_ML_ENABLED` toggled during a deployment's life, one index can contain vectors built from two slightly different text formats, which mildly degrades similarity matching between the two populations. It is not a correctness bug (the same text still maps to the same vector), and it self-corrects as old entries expire — but it's real, and worth knowing before you go hunting for a mysterious dip in hit rate after a config change.

---
---

# Part 4 — Every file explained

## 4.0 The complete tree

```
AegisProxy/
│
├── app/                          ← ALL BACKEND CODE
│   ├── __init__.py               (empty — marks this a Python package)
│   ├── main.py            1003   FastAPI app, request pipeline, startup/shutdown
│   ├── models.py           134   OpenAI request/response schemas (Pydantic)
│   ├── config.py           145   ~70 settings, read from .env
│   ├── middleware.py        70   Correlation IDs + legacy telemetry
│   │
│   ├── ml_router.py        716   THE ROUTING BRAIN
│   ├── router.py           251   Keyword rules (fallback + tiebreak)
│   ├── catalog.py          398   Model catalog + routing policy
│   │
│   ├── ml/                       THE MACHINE LEARNING
│   │   ├── __init__.py       1
│   │   ├── features.py     282   32 structural features
│   │   ├── linear.py       327   NumPy softmax regression (AdamW, calibration)
│   │   ├── classifier.py   358   The two heads + kNN evidence + explainability
│   │   ├── bandit.py       377   LinUCB contextual bandit
│   │   ├── replay.py       221   Warm-start the bandit from history
│   │   └── train.py        316   Training CLI
│   │
│   ├── cache.py            394   Semantic cache orchestration
│   ├── vector_store.py     426   FAISS: IDs, HNSW, tombstones, compaction
│   ├── embedder.py          72   MiniLM wrapper
│   ├── compressor.py       236   Conversation summarisation
│   ├── adaptive.py         159   Auto-tune the cache threshold
│   │
│   ├── storage.py          990   HISTORY DB + POINTER DB + tenants + ledger
│   ├── migrations.py       277   Versioned schema migrations
│   ├── telemetry.py        450   Legacy telemetry tables
│   ├── costs.py            131   Price table + cost estimation
│   │
│   ├── proxy.py            591   LiteLLM forwarding, failover, error mapping
│   ├── governance.py       412   Rate limits, budgets, circuit breakers
│   ├── security.py         238   Auth, hashed keys, PII redaction
│   ├── metrics.py          213   Prometheus exposition
│   │
│   └── api/
│       ├── __init__.py       1
│       ├── analytics.py    751   11 read-only endpoints for the dashboard
│       ├── control.py      453   Write endpoints: feedback, tenants, retrain…
│       └── admin.py        110   Legacy usage/logs/savings
│
├── config/
│   ├── model_catalog.yaml  353   ← MODELS, PRICES, ROUTING POLICY. Edit this.
│   └── routing_rules.yaml   95   Keyword rules for the fallback router
│
├── docs/
│   ├── dashboard/                ← THE ENTIRE FRONTEND (see Part 8)
│   │   ├── index.html      512
│   │   ├── css/style.css   561
│   │   └── js/
│   │       ├── api.js      129
│   │       ├── ui.js       241
│   │       ├── charts.js   264
│   │       ├── pages.js    860
│   │       ├── app.js      610
│   │       └── chart.umd.min.js
│   ├── ARCHITECTURE.md     267
│   ├── ROUTING.md          292
│   ├── API.md              450
│   ├── CONFIGURATION.md    319
│   ├── DASHBOARD.md        176
│   ├── SETUP.md            232
│   ├── DEPLOYMENT.md       220
│   ├── TROUBLESHOOTING.md  209
│   └── HANDOFF.md          296
│
├── tests/                        413 tests, 3 layers
│   ├── conftest.py         187   Shared fixtures + state isolation
│   ├── stub_provider.py    194   Fake OpenAI server on a real socket
│   ├── test_integration.py 400   Full pipeline, free to run
│   ├── test_e2e.py         522   Real providers (self-skips without a key)
│   └── … 16 more test files
│
├── benchmarks/
│   ├── prompts_labeled.json  8001  1000 labelled prompts (the training set)
│   ├── run_benchmark.py       355  Live routing benchmark
│   ├── compression.py         252  Does compression pay for itself?
│   └── benchmark_utils.py     187
│
├── scripts/
│   └── seed_demo.py          240  Synthetic demo data (--purge to remove)
│
├── Dockerfile                 99  3-stage build: builder → trainer → runtime
├── docker-compose.yml         91  app + redis, 3 volumes
├── requirements.txt           45
├── .env.example              239  Every setting, documented
├── .gitignore                 55  .env and data/ are excluded
├── .dockerignore              63
├── railway.json               14  Railway deploy config
├── .github/workflows/ci.yml   53  Lint → test → benchmark dry-run
├── pyproject.toml             20  ruff config
│
└── README.md, CHANGELOG.md, DECISIONS.md, CONTRIBUTING.md, SECURITY.md, LICENSE
```

---

## 4.1 `app/main.py` — the entry point (1003 lines)

The FastAPI application, the request pipeline, and lifecycle management.

### Key sections

| Lines | What |
| :-- | :-- |
| 62–84 | `_configure_logging()` — JSON in production, colour in a terminal |
| 92–128 | `_maintenance_loop()` — background housekeeping |
| 131–220 | `lifespan()` — builds everything at startup, tears it down at shutdown |
| 252–280 | App construction, CORS, dashboard mount |
| 282–302 | `read_guard()` — the observability gate |
| 310–358 | `/health`, `/ready`, `/metrics`, `/` |
| 376–397 | `_served_model()` — resolve who actually answered |
| 400–433 | Token estimation and TPM reconciliation |
| 443–707 | **`chat_completions()` — the main handler** |
| 738–777 | `_serve_cache_hit()` |
| 780–852 | `_record()` — write the history row |
| 855–950 | `_stream_with_telemetry()` — instrumented SSE |
| 958–1003 | Legacy telemetry / threshold / cache endpoints |

### Things worth knowing

**The dashboard mount is conditional:**

```python
_dashboard_dir = Path(__file__).resolve().parent.parent / "docs" / "dashboard"
if _dashboard_dir.exists():
    app.mount("/dashboard", StaticFiles(directory=str(_dashboard_dir), html=True), name="dashboard")
```

`html=True` makes `/dashboard` serve `index.html` automatically. If the folder is missing, the app still starts.

**CORS exposes the custom headers explicitly.** Browsers hide non-standard response headers from JavaScript unless the server lists them in `expose_headers`. Without that list, the console couldn't read `X-Cache` or `X-Cost-USD`.

**`/ready` reports Redis but doesn't fail on it:**

```python
hard_ok = all(v for k, v in checks.items() if k != "redis")
```

Redis being down degrades caching but doesn't stop the proxy serving. Failing readiness would take the pod out of rotation for a *degradation*, not an outage.

**`_route()` has a compatibility shim:**

```python
try:
    return smart_router.route(body.model, messages_dicts, override_model=..., tenant=..., ...)
except TypeError:
    return smart_router.route(body.model, messages_dicts, override_model=override_model)
```

A plain rule-only `ModelRouter` (or a test double) accepts only the narrow signature. Falling back beats failing the request.

---

## 4.2 `app/config.py` — settings (145 lines)

One class, ~70 fields. Each automatically maps to an uppercase environment variable.

### The settings that matter most

| Setting | Default | What it does |
| :-- | :-- | :-- |
| `OPENAI_API_KEY` etc. | `""` | Provider credentials. **An unset key removes that provider's models from every candidate list.** |
| `SIMILARITY_THRESHOLD` | `0.92` | Cache hit threshold. Higher = stricter = fewer but safer hits |
| `CACHE_TTL_SECONDS` | `86400` | How long a cached answer lives (24h) |
| `VECTOR_INDEX_KIND` | `auto` | `flat`, `hnsw`, or auto-promote |
| `VECTOR_HNSW_THRESHOLD` | `50000` | Vectors at which auto-promotion fires |
| `COMPRESS_THRESHOLD` | `2000` | Tokens above which compression triggers |
| `COMPRESS_KEEP_RECENT` | `4` | Turns always kept verbatim |
| `ROUTER_ML_ENABLED` | `true` | Use the trained classifier |
| `ROUTER_BANDIT_ENABLED` | `true` | Let the bandit choose and keep learning |
| `ROUTER_BANDIT_ALPHA` | `0.35` | Exploration strength. 0 = pure exploitation |
| `ROUTER_BANDIT_WARM_START` | `true` | Replay history into a cold bandit at boot |
| `ROUTER_LONG_CONTEXT_TOKENS` | `4000` | Above this, `simple` is bumped to `balanced` |
| `ADMIN_API_KEY` | `""` | **Gates the control plane AND observability reads** |
| `REQUIRE_AUTH` | `false` | Force a tenant key on `/v1` |
| `DASHBOARD_PUBLIC` | `false` | Allow ungated reads (for SSO-fronted deployments) |
| `REDACT_PII` | `true` | Redact before persisting |
| `STORE_PROMPT_PREVIEWS` | `true` | Store a redacted preview at all |
| `DEFAULT_RPM_LIMIT` / `TPM` | `0` | 0 = unlimited |
| `BREAKER_FAILURE_THRESHOLD` | `5` | Consecutive failures before opening a circuit |
| `BREAKER_RESET_SECONDS` | `60` | How long before probing again |
| `TEST_MODE` | `false` | Pin every request to the cheapest model |

**`@lru_cache` on `get_settings()`** means the `.env` file is read exactly once per process. That's why the runtime `PATCH /v1/config` endpoint mutates the live object rather than re-reading the file — and why those changes don't survive a restart.

---

## 4.3 `app/ml_router.py` — the routing brain (716 lines)

The most important file. Covered in depth in Parts 5 and 6; the structure:

| Element | Purpose |
| :-- | :-- |
| `TIER_ORDER = ("simple","balanced","complex")` | Canonical ordering for every escalate comparison |
| `_max_tier(*tiers)` | Returns the most capable of several tiers — used by the confidence gate |
| `SmartRoutingDecision` | Extends the old `RoutingDecision` so v1 call sites keep working, adds category, confidence, source, escalation, candidates, explanation, embedding, context vector |
| `IntelligentRouter.__init__` | Loads catalog, classifier, rule fallback, projector, bandit; warm-starts if cold |
| `.route()` | The 13-step decision (Part 3.3 step 7) |
| `._decide()` | Candidate filtering + bandit/deterministic selection |
| `._finish()` | Stamps decision latency, writes the router event, logs |
| `.observe()` | Feeds a realised outcome back into the bandit |
| `.apply_feedback()` | Applies a thumbs up/down to an already-served request |
| `._warm_start()` | Replays recorded outcomes into a cold bandit |
| `.reload()` | Hot-reload catalog + newly trained artifact |
| `.explain()` | Dry-run — the routing playground endpoint |

**The bandit is never a hard dependency:**

```python
try:
    context_vector = self.projector(embedding, structural)
    choice = self.bandit.select(context_vector, [c.id for c in candidates])
    ...
except Exception as exc:
    logger.warning("router.bandit_unavailable", error=str(exc))
    use_bandit = False
```

A bad context or stale learned state degrades to deterministic scoring rather than failing the request. **This exists because it once didn't:** the bandit's context dimension changed from 49 to 48 during development, the persisted file no longer matched, and every single request returned a 500. Learned state must never be able to take the gateway down.

---

## 4.4 `app/ml/` — the machine learning

### `features.py` (282 lines)

Defines the 32 hand-crafted structural features (full table in Part 6.2), plus:

- `flatten_messages()` — conversation → text, with the final user turn repeated
- `FeatureScaler` — zero-mean/unit-variance normalisation, persisted with the model

**The order of `FEATURE_NAMES` is load-bearing.** It defines the column layout of the structural block. Reordering it without retraining silently corrupts every prediction, which is why the trainer stores the list *inside* the artifact.

**Constant columns are guarded:**

```python
self.scale = np.where(std < 1e-6, 1.0, std)
```

A feature that never varies has zero standard deviation; dividing by it yields infinity. Mapping it to 0 instead is correct and safe.

### `linear.py` (327 lines)

A complete multinomial logistic regression in NumPy — see Part 5.3 for the full reasoning. Includes AdamW, class weighting, label smoothing, early stopping, temperature calibration, ECE measurement, per-class precision/recall/F1, and confusion matrices.

### `classifier.py` (358 lines)

Assembles the pieces into a servable model:

- `build_vector()` — embedding ⊕ scaled features → 416-d
- `predict()` — both heads + kNN + explanation
- `_knn()` — nearest labelled training prompts, as human-readable evidence
- `_explain()` — which structural features moved the winning logit most
- `save()` / `load()` — a single compressed `.npz`

**Loading is fault-tolerant:**

```python
except Exception as exc:
    logger.warning("classifier.load_failed", path=str(target), error=str(exc))
    return cls()      # untrained instance → router falls back to keyword rules
```

A corrupt artifact must not stop the proxy.

### `bandit.py` (377 lines)

`LinUCBBandit`, `ContextProjector`, `compute_reward()`. Full treatment in Part 5.5.

### `replay.py` (221 lines)

Warm-starts a cold bandit from disk. Two paths:

- `replay_events()` — **exact**: replays stored context vectors from `router_events` in time order. LinUCB's ridge update is order-independent, so a replay converges where a live run would have.
- `replay_history()` — **approximate**: for rows predating the ledger. Applies the recomputed reward against a **zero context**, which with the appended intercept moves only that intercept. That's deliberately limited — a context-free observation can teach "this arm is generally worth its price", not "this arm suits this kind of prompt". Claiming more would be laundering an approximation as a measurement.

A context of the wrong width is **skipped**, not coerced: a different width means the feature layout changed, so those weights refer to different quantities.

### `train.py` (316 lines)

The training CLI:

```bash
python -m app.ml.train                  # from the labelled set
python -m app.ml.train --with-feedback  # + human corrections from the history DB
python -m app.ml.train --report-only    # inspect the current artifact
```

Four things worth noting:

1. **Stratified, seeded split** — the (tier, category) mix is identical in train/val/test, and `seed=7` makes it reproducible. Re-running on unchanged data reproduces the same numbers, so an accuracy change is attributable to a data or code change rather than split luck.
2. **The scaler is fitted on the training split only.** Fitting on the full matrix would leak validation statistics into the model.
3. **The rule baseline is re-scored on the same split every run**, so the reported lift stays honest as the data changes.
4. **Exemplars are capped at 600 rows** so the artifact stays small and the kNN scan stays well under a millisecond.

---

## 4.5 `app/catalog.py` + `config/model_catalog.yaml`

**This is the file you edit to change models, prices, or routing behaviour.** No code change required — the router picks new entries up as candidates, LiteLLM registers them for failover, and the dashboard shows them.

### `ModelSpec` — one model

| Field | Meaning |
| :-- | :-- |
| `id` | LiteLLM identifier, e.g. `openai/gpt-4o` |
| `tiers` | Which tiers may use it — a model can serve several |
| `input_per_1m` / `output_per_1m` | USD per million tokens |
| `context_window` | Max tokens it accepts |
| `quality` | 0–1 operator prior, **only for the bandit's cold start** |
| `typical_latency_ms` | Expected speed, used in deterministic scoring |
| `supports_tools` / `supports_vision` | Capability filters |
| `requires` | The settings field that must be non-empty for this model to be available |
| `price_checked` / `price_source` | **Provenance.** `unverified` means nobody confirmed it |

**`requires` is the mechanism behind "models you have no key for are invisible":**

```python
@staticmethod
def _is_available(spec, settings) -> bool:
    if settings is None or not spec.requires:
        return True
    if spec.requires == "ollama_enabled":
        return settings.ollama_base_url not in ("", "http://localhost:11434")
    return bool(getattr(settings, spec.requires, "") or "")
```

With `ANTHROPIC_API_KEY` blank, all three Claude entries are filtered out of every candidate list. No errors, no dead fallbacks. Add the key, `POST /v1/router/reload`, and they appear.

Ollama is special-cased: it must have a *non-default* URL, so a default localhost address nobody is running never silently becomes a routing target.

### The catalog's current 11 models

| Model | Provider | Tiers | In / Out per 1M | Quality | Price checked |
| :-- | :-- | :-- | --: | --: | :-- |
| claude-haiku-4-5 | anthropic | simple, balanced | $1.00 / $5.00 | 0.78 | 2026-09-03 |
| claude-sonnet-5 | anthropic | balanced, complex | $2.00 / $10.00 | 0.91 | 2026-09-03 |
| claude-opus-5 | anthropic | complex | $5.00 / $25.00 | 0.97 | 2026-09-03 |
| gpt-4o-mini | openai | simple, balanced | $0.15 / $0.60 | 0.72 | 2026-09-03 |
| gpt-3.5-turbo | openai | simple | $0.50 / $1.50 | 0.60 | 2026-09-03 |
| **gpt-4o** | openai | balanced, complex | $2.50 / $10.00 | 0.89 | 2026-09-03 |
| gemini-2.5-flash | gemini | simple, balanced | $0.30 / $2.50 | 0.79 | 2026-09-03 |
| gemini-2.5-pro | gemini | complex | $1.25 / $10.00 | 0.90 | 2026-09-03 |
| llama-3.3-70b | groq | simple, balanced | $0.59 / $0.79 | 0.71 | **unverified** |
| mistral-large | mistral | balanced, complex | $0.50 / $1.50 | 0.81 | 2026-09-03 |
| llama3.2 | ollama | simple | $0 / $0 | 0.55 | local |

**gpt-4o is the savings baseline** — every "saved" figure is measured against it.

Three pricing corrections are recorded in the file's comments, because they materially changed reported numbers:

- **gpt-4o was listed at $5/$15** (the older rate). Since it's the baseline, that error **inflated every reported saving by roughly 2×**.
- **mistral-large was listed at $2/$6** — about 4× the published rate.
- **gemini-1.5-pro and gemini-2.0-flash were retired** and returned a live 404 during a failover test. A retired model in a fallback chain is worse than no entry: it burns a retry before failing over to something that works.

### `RoutingPolicy` — the tunable half

```yaml
policy:
  probability_floor: 0.08
  difficulty_weights: {probability: 0.40, category: 0.28, length: 0.16, reasoning: 0.11}
  tier_thresholds:    {balanced: 0.32, complex: 0.72}
  category_difficulty:
    conversational: 0.05
    qa: 0.15
    summarization: 0.40
    creative: 0.45
    comparison: 0.58
    code: 0.62
    analytical: 0.82
    debug: 0.86
  length_saturation_tokens: 3000
  min_confidence: 0.62
  safety_escalation_patterns: [...]
  baseline_model: openai/gpt-4o
  reward: {w_quality: 1.0, w_cost: 0.5, w_latency: 0.2,
           reference_cost_usd: 0.02, reference_latency_ms: 2000}
```

`catalog.score()` mirrors the bandit's reward function deliberately:

```python
return (policy.w_quality * spec.quality
        - policy.w_cost    * cost_penalty
        - policy.w_latency * latency_penalty)
```

Using one functional form for both means turning the bandit off changes *who decides*, not *what "good" means* — so an operator can disable exploration without routing behaviour lurching.

---

## 4.6 `app/storage.py` — the two databases (990 lines)

### The history database

**One row per request — cache hits included.** 39 columns in four groups:

**Identity:** `request_id` (unique), `timestamp`, `tenant_id`, `user_id`, `session_id`, `endpoint`

**The routing decision:** `model_requested`, `model_used` (who answered), `routed_model` (who was chosen), `provider`, `tier`, `category`, `route_source`, `route_reason`, `route_confidence`, `route_latency_ms`, `escalated`

**The economics and performance:** `prompt_tokens`, `completion_tokens`, `cost_usd`, `baseline_cost_usd`, `saved_usd`, `latency_ms`, `ttft_ms`, `streamed`

**The outcome:** `cache_hit`, `cache_key`, `similarity_score`, `compressed`, `compression_ratio`, `tokens_saved`, `status`, `status_code`, `error_type`, `feedback_score`, plus `prompt_hash`, `prompt_preview`, `response_preview`, `message_count`

Seven indexes cover the dashboard's actual query patterns (timestamp, tenant+timestamp, model, tier, status, cache_hit, prompt_hash).

**This table is also the training set the router retrains on.** That is why it stores the routing decision alongside the outcome rather than just the outcome.

### The pointer database

The authoritative registry mapping a cache key to its vector and payload:

```sql
cache_key         TEXT PRIMARY KEY      -- "tenant_id:sha256hash"
faiss_id          INTEGER UNIQUE        -- the vector's permanent id
index_kind, vector_dim
tenant_id, namespace, model
prompt_hash, prompt_preview, response_preview
payload_bytes, prompt_tokens, completion_tokens, origin_cost_usd
created_at, expires_at, last_hit_at
hit_count, saved_usd
state             TEXT DEFAULT 'active' -- active | expired | evicted
source_request_id
```

**Why this replaced a JSON side-car.** Version 1 kept the position→key mapping in `faiss.index.idmap`. That file could drift out of sync with the index after a crash, and deleting one entry meant rebuilding the whole index.

### The vector-ID sequence — a real concurrency bug

```sql
CREATE TABLE sequences (name TEXT PRIMARY KEY, value INTEGER NOT NULL)
```

IDs were originally derived from `MAX(pointers.faiss_id) + 1`. But **the pointer row is written *after* the vector is indexed**, so two concurrent writers both read the same maximum and both got the same ID — silently aliasing one cache entry onto another. An atomic sequence table fixed it, and `test_ids_are_unique_under_concurrency` keeps it fixed.

On upgrade, `_seed_sequences()` starts the counter above any ID already in use.

### Other tables

| Table | Purpose |
| :-- | :-- |
| `schema_version` | Migration bookkeeping |
| `feedback` | Human quality signals per request |
| `tenants` | API key hashes, budgets, limits, allow-lists |
| `router_events` | The bandit's ledger: arm, context vector, reward, settled flag |
| `provider_health` | Persisted circuit-breaker state |
| `replicas` | Detects multiple processes sharing one volume |
| `telemetry`, `request_log`, `threshold_history` | Legacy, kept so old endpoints and tests keep working |

### Design properties

**Lazy per-path initialisation.** `connect()` creates the schema on first use of each database path, so any entry point works standalone — a unit test constructing a `VectorStore`, a CLI reading history, the app itself — without a separate init step or an import-order constraint.

**Every write is best-effort:**

```python
except Exception as exc:
    logger.warning("storage.insert_failed", table=table, error=str(exc))
    return None
```

**Storage must never take the proxy down.** Losing a telemetry row is regrettable; failing a paid request because a telemetry row wouldn't write is unacceptable.

**Replica detection.** `register_replica()` records this container and warns if it sees peers in the last five minutes — with the impact and the guidance in the log line, rather than letting a lower cache hit rate be discovered as a mystery.

---

## 4.7 `app/migrations.py` — schema evolution (277 lines)

**The problem it solves:** `CREATE TABLE IF NOT EXISTS` creates a schema; it does not *evolve* one. It silently does nothing when a table already exists with the wrong shape, so a deployment upgrading over an existing database gets the old columns and fails at the first query needing a new one.

**Four design constraints, all driven by SQLite:**

1. **Additive by default** — SQLite's `ALTER TABLE` supports adding a column and little else.
2. **Idempotent within a migration** — each step checks before it acts, so a half-applied migration re-runs cleanly.
3. **One transaction per migration** — SQLite has transactional DDL, so a failure rolls the whole step back.
4. **Forward-only** — no down-migrations. Rolling back a schema under a running service is how data gets lost; restore from the automatic pre-migration backup instead.

**Current state:** `BASELINE_VERSION = 4`, `SCHEMA_VERSION = 6`.

- **v5** — adds `history.routed_model` (backfilled from `model_used`) and `estimated_cost_usd`, plus indexes
- **v6** — adds `tenants.notes`/`updated_at`, `feedback.weight`, and replay indexes

**A fresh database is created at the baseline and then migrated forward**, so it follows exactly the same path an upgrade does — which is the only way migrations get exercised in practice.

**Never renumber or edit a shipped migration.** A deployment that already ran it will not run it again, and the two databases will diverge.

---

## 4.8 `app/cache.py` + `app/vector_store.py`

### `cache.py` — three stores cooperating

| Store | Holds | Why it |
| :-- | :-- | :-- |
| FAISS | The vector | Finds the nearest prior prompt |
| SQLite pointers | The metadata | TTL, hits, savings, tenant, model — things an index can't hold |
| Redis | The payload | Fast, with automatic expiry |

**Two correctness properties v1 lacked:**

1. **Tenant isolation** — keys are namespaced, and a semantic hit from another tenant is rejected *after* the search. Without that, a shared index leaks one customer's answers to another.
2. **Self-healing pointers** — when Redis has expired a payload but the vector is still indexed, the entry is torn down on the spot rather than being rediscovered and re-rejected on every subsequent lookup.

### `vector_store.py` — four hard problems

**1. Stable IDs.** `IndexIDMap2` gives every vector an explicit permanent ID. Positions shift on delete; IDs don't.

**2. HNSW deletes — the subtlest bug in the project.**

FAISS implements `remove_ids` for flat indexes but **not** for HNSW — a graph index cannot cheaply excise a node without breaking the connectivity its neighbours rely on. Calling it there raises. The exception was being swallowed, so **cache eviction and TTL sweeps silently stopped reclaiming space at exactly the corpus size HNSW exists to serve.**

The fix is tombstoning:

```python
COMPACT_RATIO = 0.20    # rebuild once tombstones reach 20% of the corpus
COMPACT_MIN   = 64      # …but never for a handful of deletes
```

- Delete = record the ID in a set. O(1).
- Search filters tombstoned IDs out, and **over-fetches** (`k + len(tombstones)`) so a cluster of deletions near the query doesn't return fewer than `k` live results.
- Once tombstones exceed 20% of the corpus (and at least 64), the graph is rebuilt without them.
- `persist()` **always** compacts first, so nothing tombstoned reaches disk.

**3. HNSW promotion.** Exact `IndexFlatIP` scans every vector — the right choice while the corpus is small, and quietly the latency floor once it isn't. Past `VECTOR_HNSW_THRESHOLD` the store rebuilds itself as `IndexHNSWFlat` in place.

**4. Crash-safe persistence.** Write to `.tmp`, then `os.replace()` — an atomic rename. An interrupted save leaves the previous good index intact rather than a truncated one.

---

## 4.9 `app/proxy.py` — upstream forwarding (591 lines)

**Deployment list construction.** When a catalog is supplied it is authoritative: every available model is registered under its own name *and* under a `{tier}-tier` alias, giving LiteLLM a load-balanced pool per tier. Registering from the catalog means the router **can never select a model the Router has no deployment for**.

**Custom OpenAI base URL.** `OPENAI_BASE_URL` was a documented setting that never actually reached the Router. Wiring it enables Azure OpenAI, corporate gateways, local vLLM servers — and makes the whole pipeline testable against a stub upstream with no paid provider.

**Fallback chains are cross-provider by construction** (`catalog.fallback_chain()` filters `m.provider != spec.provider`). A fallback sharing the primary's provider is useless during exactly the outage it exists for.

**Error mapping** — covered in Part 3.3 step 12. The distinction between 500 and 503 decides whether a provider outage pages a human.

**Tool-support guard.** Ollama, HuggingFace and Replicate don't support tool calling. Rather than let the provider return something cryptic, `forward_with_tools()` intercepts and returns a clear 400 naming which providers do work.

**The LiteLLM success callback** fires after every successful upstream call and writes a `request_log` row using `litellm.completion_cost()` — the provider's own pricing table, which reflects what was actually charged. This runs alongside AegisProxy's own estimate.

---

## 4.10 `app/governance.py` — the three controls (412 lines)

### Rate limiting — a Lua token bucket

The bucket algorithm: tokens refill at a constant rate up to a capacity; a request consumes tokens; empty bucket = rejected. It permits bursts (up to capacity) while bounding the sustained rate.

It runs as a **Lua script inside Redis** because check-and-decrement must be atomic. Doing it as separate GET and SET from Python means two clients can both read "1 token left" and both proceed.

```lua
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = (cost - tokens) / rate
end
```

There's an in-process fallback for when Redis is unavailable — **less correct across replicas, but it degrades open**.

The clock is injectable (`clock: Any = time.time`) so tests exercise refill deterministically instead of sleeping. Sleep-based tests are slow and flaky under container load.

### Budgets

Covered in Part 3.3 step 6. Note the failure mode:

```python
except Exception as exc:
    logger.warning("budget.query_failed", error=str(exc))
    return status      # not exceeded
```

**Never fail closed on a database blip.**

### Circuit breaker

A classic three-state machine: `closed` → (5 consecutive failures) → `open` → (60s) → `half_open` → (success) → `closed`.

**The important detail is *where* it's consulted.** `router.open_providers()` filters candidates *before* the call, so a dead provider costs zero request latency. Retry-then-fallback pays the full timeout on every request until the provider recovers.

One subtle correctness point:

```python
state.state = "half_open"
state.half_open_probes = 1     # the caller that triggered the transition IS the first probe
```

Counting from zero would let one extra request through on every reset.

---

## 4.11 `app/security.py` — auth and redaction (238 lines)

### Two gates, one credential

| Function | Gates | Policy |
| :-- | :-- | :-- |
| `require_admin()` | Writes: config, tenants, retrain, flush | Open if no `ADMIN_API_KEY`; else must match |
| `require_read()` | Reads: history, analytics, previews | Open if no key; open if `DASHBOARD_PUBLIC`; else must match |

They're separate because reads and writes have different risk profiles, but tied to the same credential so operators have one thing to configure.

**Setting an admin key is the signal that this deployment is exposed**, so the observability surface — which carries real (redacted) prompt text — locks down by default rather than needing a second opt-in.

### PII redaction

Ten patterns, **ordered most-specific first** so an email is matched before the bare number patterns can chew through its digits:

`EMAIL` → `URL` → `JWT` → `API_KEY` → `AWS_KEY` → `PRIVATE_KEY` → `CREDIT_CARD` → `SSN` → `IPV4` → `PHONE`

**Credit cards get a Luhn check.** The regex `\b(?:\d[ -]*?){13,19}\b` also matches order numbers and long IDs. The Luhn checksum — the algorithm every real card number satisfies — keeps those out of the card bucket:

```python
def _luhn(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, char in enumerate(digits):
        value = int(char)
        if i % 2 == parity:
            value *= 2
            if value > 9: value -= 9
        total += value
    return total % 10 == 0
```

**Phone numbers require real separators** (or a `+` country code) for the same reason.

`redact()` returns per-type hit counts, which the dashboard surfaces so operators can see the redactor is actually doing something.

**A proxy accumulates the most sensitive corpus in the building.** Storing raw prompts by default is how that becomes a breach — hence `REDACT_PII=true` by default and `STORE_PROMPT_PREVIEWS=false` as the metadata-only option.

---

## 4.12 `app/metrics.py` — Prometheus (213 lines)

Hand-rolled rather than pulling in `prometheus_client`: the surface needed is four counters, two gauges and a histogram, and keeping it dependency-free means **the metrics endpoint cannot be the reason a container fails to start.**

| Metric | Type | Labels |
| :-- | :-- | :-- |
| `aegisproxy_requests_total` | counter | tier, model, provider, cache, status |
| `aegisproxy_tokens_total` | counter | direction (prompt/completion) |
| `aegisproxy_cost_usd_total` | counter | model |
| `aegisproxy_savings_usd_total` | counter | — |
| `aegisproxy_request_latency_ms` | histogram | tier, cache |
| `aegisproxy_vector_index_size` | gauge | — |
| `aegisproxy_similarity_threshold` | gauge | — |
| `aegisproxy_uptime_seconds` | gauge | — |
| `aegisproxy_errors_total` | counter | kind |
| `aegisproxy_rejected_total` | counter | reason |
| `aegisproxy_feedback_total` | counter | sentiment |
| `aegisproxy_cache_swept_total` | counter | — |

**Cardinality is bounded by construction.** Every label value comes from a closed set — tier, provider, hit/miss — never from user input. A hostile prompt cannot explode the metric count.

Latency buckets are dense where LLM proxies actually live: `10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000` ms.

---

## 4.13 `app/api/` — the endpoints

### `analytics.py` (751 lines) — 11 read endpoints

| Endpoint | Returns |
| :-- | :-- |
| `/overview` | KPIs with period-over-period deltas |
| `/timeseries` | Bucketed traffic, cost, latency, tokens |
| `/models` | Per-model economics |
| `/router` | Model card, distributions, bandit arms, catalog |
| `/cache` | Hit rate, reuse, similarity histogram, index state |
| `/pointers` | Browsable, filterable pointer database |
| `/savings` | Actual vs baseline, broken down by source |
| `/errors` | By type, plus recent |
| `/health` | Component status, circuits, deployment info |
| `/activity` | Recent request stream |
| `/tenants` | Per-tenant spend and budget status |

**A naming bug worth remembering:** the time-window parameter is bound as

```python
window: str = Query("24h", alias="range")
```

Naming the Python variable `range` shadowed the built-in `range()` function inside the module, producing a runtime `TypeError: 'str' object is not callable` in code that had nothing to do with the parameter. The alias keeps the public API (`?range=24h`) while giving the variable a safe internal name.

### `control.py` (453 lines) — writes

Feedback, history search + CSV export, cache management, pointer eviction, router explain/info/reload/train, breaker reset, tenant CRUD, runtime config.

**`POST /v1/feedback` is the loop that makes the system improve with use:**

```python
storage.record_feedback(body.request_id, body.score, body.label, body.comment)
smart_router.apply_feedback(body.request_id, body.score)
```

The score updates the bandit's estimate for the model that served the request, and an accompanying `label` becomes a gold training row for the next retrain.

**`PATCH /v1/config`** has a strict allow-list (`_MUTABLE_SETTINGS`) — 13 settings, each with a type. Anything else is rejected with a reason rather than silently ignored. Changes apply immediately and do **not** survive a restart.

**`POST /v1/router/train`** runs training in a worker thread so the event loop keeps serving during the minute or two it takes.

**`GET /v1/control/status`** exists specifically so an unlocked deployment is *visible* rather than silent:

```python
"warning": None if settings.admin_api_key else
    "ADMIN_API_KEY is unset - the control plane accepts unauthenticated writes. "
    "Set it before exposing this deployment."
```

### `admin.py` (110 lines)

Legacy `/admin/usage`, `/admin/logs`, `/admin/savings` over the `request_log` table, kept for backwards compatibility.

---

## 4.14 `tests/` — 413 tests

| File | Covers |
| :-- | :-- |
| `conftest.py` | Shared fixtures **and state isolation** |
| `stub_provider.py` | The fake OpenAI server |
| `test_integration.py` | Full pipeline through real HTTP (free) |
| `test_e2e.py` | Real providers (self-skips) |
| `test_ml_router.py` | Routing decisions, escalation, bandit |
| `test_vector_index.py` | IDs, HNSW deletes, concurrency, compaction |
| `test_storage.py` | History, pointers, sequences |
| `test_governance.py` | Limits, budgets, breakers (fake clocks) |
| `test_migrations.py` | Upgrade paths, backups |
| `test_cache.py`, `test_proxy.py`, `test_router.py`, `test_compressor.py`, `test_failover.py`, `test_adaptive.py`, `test_telemetry.py`, `test_phase3.py`, `test_tool_use.py`, `test_benchmarks.py`, `test_cache_invalidation.py` | Their respective modules |

### The state-isolation fixture — a bug that hid inside the test suite itself

`app` is a module-level singleton. Any suite that runs it under a real lifespan (`test_e2e`, `test_integration`) leaves **real objects** behind on `app.state`: a live catalog, a real rate limiter, a populated breaker. Mocked tests that overrode only four attributes inherited the rest — which is exactly why 17 tests passed in isolation and failed in a full run.

The first fix was:

```python
app.state.__dict__.pop(key, None)      # WRONG — silently does nothing
```

**Starlette's `State` keeps its values in an internal `_state` dict, not in `__dict__`.** The pop looked right and had no effect whatsoever. The working version:

```python
def _clear_app_state() -> None:
    for key in _APP_STATE_KEYS:
        try:
            delattr(app.state, key)      # goes through State.__delattr__
        except (AttributeError, KeyError):
            pass
```

The fixture also saves and restores the process-global cost catalog, because a live suite may have registered its own — which would silently reprice every assertion.

---

## 4.15 Infrastructure files

### `Dockerfile` — three stages

**Stage 1: builder** — installs CPU-only PyTorch first (saves 680 MB), then requirements, then pre-downloads MiniLM so it's cached in an image layer rather than fetched over the network on every container start.

**Stage 2: trainer** — **trains the router model at image build time.** The resulting `.npz` is a few hundred KB and ships with the image, so routing quality is a property of the build: reproducible, reviewable in CI, identical across replicas.

**Stage 3: runtime** — copies site-packages, the app, the config, the dashboard, and the trained artifact. Runs as a non-root `appuser`. Healthcheck with a 45-second start period.

**One critical placement detail:**

```dockerfile
COPY --from=trainer /train/models/ ./models/
```

The artifact lives at `/app/models/`, **outside** `/app/data/` — because `/app/data` is a named volume, and an existing volume would shadow anything the image baked in underneath it. Getting this wrong means the model silently disappears on the second deploy.

### `docker-compose.yml`

Two services, three volumes. The environment block has one non-obvious feature:

```yaml
- ADMIN_API_KEY
- REQUIRE_AUTH
- DASHBOARD_PUBLIC
- TEST_MODE
- LOG_LEVEL
```

**Bare names** (no `=`) pass a variable through from your shell when it's set and leave it alone when it isn't. Without these lines, `ADMIN_API_KEY=secret docker compose up` silently did nothing — Compose doesn't forward shell variables the file never references. And using `- ADMIN_API_KEY=${ADMIN_API_KEY}` instead would clobber the `.env` value with an empty string whenever the shell variable was unset.

### `.gitignore`

The two lines that matter:

```
.env        # real provider credentials — must never be committed
data/       # databases, index, learned weights
```

---
---

# Part 5 — The machine learning, in depth

This part answers, for every algorithm: **what** it is, **why** it was chosen, **how** it works, and **what would have been different** if something else had been used.

## 5.1 The overall shape

```
                        "Debug why my auth middleware drops the session cookie"
                                              │
                    ┌─────────────────────────┴─────────────────────────┐
                    │                                                   │
       ┌────────────▼────────────┐                      ┌───────────────▼──────────────┐
       │  MiniLM sentence        │                      │  32 structural features      │
       │  encoder (FROZEN)       │                      │  (pure Python + NumPy)       │
       │  → 384 numbers          │                      │  → 32 numbers, then scaled   │
       │  captures MEANING       │                      │  captures EFFORT IMPLIED     │
       └────────────┬────────────┘                      └───────────────┬──────────────┘
                    └─────────────────────┬─────────────────────────────┘
                                          ▼
                              [ 416-number input vector ]
                                          │
                      ┌───────────────────┴───────────────────┐
                      ▼                                       ▼
        ┌─────────────────────────┐            ┌──────────────────────────┐
        │  COMPLEXITY HEAD        │            │  CATEGORY HEAD           │
        │  softmax, 2 classes     │            │  softmax, 8 classes      │
        │  temperature-calibrated │            │  analytical, code, …     │
        │  → P(simple), P(complex)│            │  → the task class        │
        └───────────┬─────────────┘            └────────────┬─────────────┘
                    └──────────────────┬────────────────────┘
                                       ▼
                        ┌──────────────────────────────┐
                        │  DIFFICULTY SCORE  ∈ [0,1]   │
                        │  probability (anchor)        │
                        │  + category prior            │
                        │  + normalised log tokens     │
                        │  + reasoning-marker density  │
                        └──────────────┬───────────────┘
                                       ▼
                          < 0.32 simple │ 0.32–0.72 balanced │ ≥ 0.72 complex
                                       ▼
                          candidate models from the catalog
                                       ▼
                        ┌──────────────────────────────┐
                        │  LinUCB CONTEXTUAL BANDIT    │
                        │  learns from realised cost,  │
                        │  latency and feedback        │
                        └──────────────┬───────────────┘
                                       ▼
                                  CHOSEN MODEL
```

**Three separate learned components, deliberately:**

1. The **linear heads** generalise from the training data.
2. The **kNN** gives the router a memory of concrete prior prompts — and gives the dashboard a human-readable "why".
3. The **calibrated confidence** decides when to abstain and let the rule engine or a safety escalation take over.

## 5.2 Algorithm 1 — Sentence embeddings (MiniLM)

**What.** A frozen transformer that maps any sentence to a fixed 384-number vector such that similar meanings land near each other.

**Why this matters.** It converts "does this mean the same thing?" — which computers cannot do — into "are these points close?" — which is arithmetic. Cosine similarity between two normalised vectors is a single dot product.

**How it's used, twice, for the price of once.**

```python
# app/ml_router.py — the router computes it
embedding = self.embedder.embed(text)

# app/main.py — the cache is handed the same vector
cache_result = await cache.lookup(..., embedding=embedding)
```

**This is the single most important efficiency decision in the ML design.** The encoder pass (~5 ms) was already being paid for by the semantic cache. Reusing it means the ML router's *marginal* cost is one 416×2 matrix multiply — about 20 microseconds. Adding intelligent routing was effectively free.

**What was rejected, and what it would have cost:**

| Alternative | Would have given | Would have cost |
| :-- | :-- | :-- |
| **OpenAI `text-embedding-3-small`** | Better embedding quality | An API call per request: money, 100–300 ms latency on the hot path, and every prompt sent to a third party |
| **`all-mpnet-base-v2` (768-d)** | Measurably better quality | ~3× slower, ~5× larger image, and 768+32 = 800-d inputs everywhere downstream |
| **TF-IDF / BM25** | Free, instant | Purely lexical. "Fix this bug" and "my code is broken" share no words but mean the same thing |
| **Fine-tuning the encoder** | Better fit to this domain | Needs a GPU, thousands of labels, a training pipeline, and versioning of a 100 MB artifact instead of a 300 KB one |

**Why "frozen" is the right call.** With 1,000 labelled examples, fine-tuning a 22-million-parameter encoder would overfit spectacularly. Training a linear head on top of frozen features is the textbook approach at this data scale, and it's what makes the artifact small enough to bake into the image.

## 5.3 Algorithm 2 — Calibrated softmax regression (the classifier)

**What.** Multinomial logistic regression, implemented in NumPy in [`app/ml/linear.py`](app/ml/linear.py). Serving is one matrix multiply and a softmax:

```python
def predict_proba(self, X, *, calibrated=True):
    scaled = X @ self.W + self.b
    if calibrated and self.temperature > 0:
        scaled = scaled / self.temperature
    return softmax(scaled)
```

### Why hand-rolled instead of scikit-learn

The router needs a **linear head on a frozen encoder** — one matmul and a softmax. Implementing it directly:

- Keeps another heavyweight dependency out of the runtime image
- Makes inference allocation-free (~20 µs for a 416-d input)
- Makes the artifact a plain `.npz` that is trivially diffable and versionable
- Lets the training loop expose exactly the knobs this problem needs (temperature calibration on a specific split, class weights from a specific distribution)

The training loop is nonetheless a real one. Four things are in it, and each is there for a specific reason.

### AdamW — decoupled weight decay

Plain gradient descent uses one step size for all parameters. Adam adapts the step size per parameter from the running mean and variance of its gradients — parameters with noisy gradients take smaller steps.

**AdamW** differs from Adam in one detail that matters here:

```python
self.W -= self.learning_rate * (
    (m_w / bias1) / (np.sqrt(v_w / bias2) + eps) + self.weight_decay * self.W
)
```

The weight-decay term is applied **to the parameter directly**, not folded into the gradient. In plain Adam, folding it in means the L2 pull gets rescaled by Adam's adaptive step sizes — so regularisation strength varies per parameter in a way nobody intended. Decoupling it (Loshchilov & Hutter, 2017) makes weight decay mean what it says.

**Alternative:** plain SGD. Would work, would need more careful learning-rate tuning and more epochs.

### Inverse-frequency class weights

```python
counts = np.bincount(y, minlength=self.n_classes).astype(np.float32)
class_weights = (n_samples / (self.n_classes * counts))
```

If 90% of your training data is "simple", a model that always predicts "simple" scores 90% accuracy while being completely useless. Weighting each example by the inverse frequency of its class makes rare classes count proportionally more, so the loss can't be minimised by collapsing onto the majority.

The bundled dataset happens to be balanced (500/500), so this is currently doing little — but it becomes load-bearing the moment you retrain on real traffic, which is never balanced.

### Label smoothing

```python
onehot = onehot * (1.0 - 0.02) + 0.02 / self.n_classes
```

Instead of training toward "100% class A, 0% class B", train toward "99% / 1%". Without it, the optimiser drives logits toward infinity to squeeze out the last fraction of a percent, producing a model that is confidently wrong on anything slightly unfamiliar.

**Here it has a second, specific job:** it caps the logit magnitude the optimiser chases, which is what makes the post-hoc temperature fit well-behaved.

### Early stopping with best-weight restoration

```python
if val_loss < best_val - 1e-5:
    best_val = val_loss
    best_state = (self.W.copy(), self.b.copy())
    stale = 0
else:
    stale += 1
    if stale >= patience:      # patience = 40
        break
self.W, self.b = best_state    # restore the best, not the last
```

Training past the point where validation loss stops improving is memorising, not learning. Restoring the *best* weights rather than the last ones matters — the final epoch is often worse than the best one.

### Temperature scaling — and why it's load-bearing here

**This is the piece most projects skip, and it is what makes the confidence gate meaningful.**

A neural network's raw softmax output is a probability in name only. A model that says "95% confident" is typically right about 80% of the time. That's fine if you only ever take the `argmax`. **It is not fine here**, because the router escalates when unsure — so "unsure" has to mean something real.

Temperature scaling (Guo et al., 2017) fits **one scalar** on a held-out validation split and divides the logits by it before the softmax:

```
calibrated_probabilities = softmax(logits / T)
```

- `T > 1` → softer, less confident
- `T < 1` → sharper, more confident
- `T = 1` → unchanged

One parameter, so it cannot overfit. It doesn't change any prediction (dividing by a positive constant preserves the ordering) — it only changes the *confidence attached to* the prediction.

**The search is deliberately not gradient descent:**

```python
for temp in np.linspace(0.25, 5.0, 40):      # coarse
    ...
for temp in np.linspace(best_t - 0.15, best_t + 0.15, 20):   # refine
```

The objective is convex in `log T` and the range is tiny, so 60 evaluations land within 0.01 of the optimum **deterministically** — no learning rate, no convergence check, no seed dependence.

**Measured result: ECE = 0.0058.**

**Expected Calibration Error** is measured by splitting predictions into 10 confidence bins and, in each, comparing average confidence to actual accuracy:

```python
ece += bin_weight * abs(bin_accuracy - bin_confidence)
```

0.0058 means: when this model says 90%, it's right about 90% of the time, within roughly half a percentage point. **That is what makes `min_confidence: 0.62` a meaningful threshold rather than an arbitrary number.**

**Alternatives:** Platt scaling (fits two parameters, more flexible, more prone to overfitting on small validation sets); isotonic regression (non-parametric, needs far more validation data than 150 rows).

### Two heads, one input

Complexity (2 classes) and category (8 classes) share the same 416-d input but are trained as **separate models with separate weight matrices**. They're not a multi-task network with shared hidden layers, because there are no hidden layers — both are linear. Separate heads means one can be retrained or replaced without touching the other.

## 5.4 Algorithm 3 — kNN over training exemplars

**What.** The 600 training embeddings are stored L2-normalised inside the artifact. At prediction time:

```python
sims = self._exemplars @ query           # one matrix-vector product
top = np.argpartition(-sims, k - 1)[:k]  # partial sort — O(n), not O(n log n)
```

**Why it exists — two jobs:**

1. **Explainability.** The router can say *"I called this complex, and the five most similar prompts I was trained on were also complex."* That's evidence a human can evaluate, unlike a weight vector. The dashboard's routing playground renders exactly this.
2. **An agreement score.** `neighbour_agreement` = fraction of the k nearest that share the predicted tier. Low agreement means the prompt sits near a decision boundary.

**Why kNN and not something heavier.** With 600 exemplars and 384 dimensions, the whole thing is one 600×384 matrix-vector product — well under a millisecond. `argpartition` is used instead of a full sort because only the top-k order matters.

**Why exemplars are capped at 600.** Artifact size and scan time. Beyond that you'd want an approximate index, and the marginal explanatory value of neighbour 601 is nil.

## 5.5 Algorithm 4 — Disjoint LinUCB contextual bandit

**This is the component that keeps learning after deployment**, and the one that most needs justifying.

### The problem it solves

The classifier answers *how hard is this prompt*. It **cannot** answer *which of my available models is currently the best value for this kind of prompt* — because that depends on live pricing, provider latency, and observed answer quality, all of which drift.

A supervised model retrained nightly is the wrong tool: by the time you have labels, the situation has changed. A bandit that learns from every request is the right one.

### Multi-armed bandits, from scratch

Imagine several slot machines ("one-armed bandits") with unknown payouts. You want to maximise winnings. Every pull is a choice:

- **Exploit** — pull the one that's paid best so far
- **Explore** — pull a different one, in case it's better and you haven't noticed

Pure exploitation locks onto the first machine that got lucky. Pure exploration wastes money on machines you know are bad. The whole field is about balancing the two.

A **contextual** bandit adds side information before each pull: *this prompt is a short conversational question* versus *this prompt is a long analytical one*. The best arm may differ by context.

### LinUCB — Upper Confidence Bound with a linear model

From Li et al., *"A Contextual-Bandit Approach to Personalized News Article Recommendation"*, WWW 2010 — originally used to pick Yahoo front-page stories.

Each arm keeps its own ridge-regression estimate of expected reward given the context:

```
score(arm) = θ_arm · x  +  α · √(xᵀ A_arm⁻¹ x)
             └────────┘    └──────────────────┘
              exploit             explore
```

- **`θ_arm · x`** — the arm's current best guess at the reward for this context
- **`√(xᵀ A⁻¹ x)`** — a measure of *how uncertain* that guess is. `A` accumulates the contexts this arm has seen; if it hasn't seen anything like this context, `A⁻¹` is large in that direction and the bonus is large.
- **`α`** — how much to weight uncertainty. `ROUTER_BANDIT_ALPHA = 0.35`. Higher = more exploration; 0 = pure exploitation.

**The elegance:** the exploration bonus is not random. It's *directed* — an arm gets tried specifically when the situation is one it knows little about, and the bonus shrinks automatically as evidence accumulates. No epsilon to decay, no schedule to tune.

**"Disjoint"** means each arm has completely independent parameters — no sharing between models. That's the right choice here: `gpt-4o-mini` and `claude-opus-5` have nothing structurally in common, so pooling their parameters would be modelling an assumption that isn't true.

### Sherman-Morrison — why updates are fast

LinUCB needs `A⁻¹`. Inverting a d×d matrix is O(d³). Doing that per arm per request would be slow.

But `A` only ever changes by a rank-1 update (`A += x xᵀ`), and the **Sherman-Morrison identity** gives the new inverse directly from the old one:

```python
Ax = A_inv @ x
denominator = 1.0 + float(x @ Ax)
self.A_inv[arm] = A_inv - np.outer(Ax, Ax) / denominator
```

O(d²) instead of O(d³). At d = 48, roughly **2 microseconds** per observation.

### Dimensionality — the Johnson-Lindenstrauss projection

Feeding a raw 416-d vector to LinUCB would mean inverting a 416×416 matrix per arm — slow, and badly under-determined (you'd need thousands of observations per arm before the estimates meant anything).

`ContextProjector` reduces it:

```python
rng = np.random.default_rng(seed=4242)
self.matrix = rng.normal(0.0, 1.0 / math.sqrt(output_dim), size=(384, 16))
```

The **Johnson-Lindenstrauss lemma** says a random linear projection into a much lower dimension preserves pairwise distances to within a small factor, with high probability. So: 384-d embedding → 16-d, concatenated with the 32 structural features (squashed through `tanh(x/8)` so no long-tailed feature dominates the ridge fit) = **48-d context**.

**The seed is fixed and stored.** A changed projection would silently invalidate every learned arm — the weights would refer to different quantities.

### The intercept — a bug worth understanding

```python
self._dim = context_dim + (1 if fit_intercept else 0)
```

The original implementation had no intercept, and the bandit could not learn.

**Why.** A ridge model through the origin cannot represent a constant reward offset. With zero-mean contexts, `θ · x` averages to zero **for every arm** — so an arm that is uniformly better looks identical to one that is uniformly worse.

The symptom: a probe with a deliberate 9× reward gap between two arms produced a **202/198 split** — almost exactly random. Appending a constant `1` to the context gives each arm an intercept to learn. The same probe then produced **593/7**.

This also explains why `apply_feedback()` uses a zero context:

```python
context = np.zeros(self.bandit.context_dim, dtype=np.float32)
self.bandit.update(arm, context, score)
```

The original context vector is long gone by the time a human clicks thumbs-down. With the intercept appended, a zero context moves **only that intercept** — which is exactly what a context-free signal can honestly teach.

### The reward function

```python
reward = w_quality * quality
       - w_cost    * tanh(cost_usd / reference_cost_usd)
       - w_latency * tanh(latency_ms / reference_latency_ms)
```

Defaults: `w_quality=1.0`, `w_cost=0.5`, `w_latency=0.2`, `reference_cost=$0.02`, `reference_latency=2000 ms`. Clamped to [−1, 1]. A failed call is a flat **−1.0**.

**`quality`** starts at 1.0 for any successful call and is **overwritten by real feedback** when it arrives. That's the loop that closes: a thumbs-down on a cheap model teaches the bandit to stop picking that model for that kind of prompt.

**Why `tanh` and not linear normalisation.** `tanh` saturates. One 60-second timeout or one runaway 100k-token prompt would, under linear scaling, contribute a penalty large enough to swamp a thousand ordinary observations. Squashing bounds any single outlier's influence.

**Why these weights.** They encode a business judgement: quality matters most, cost matters half as much, latency a fifth as much. They're in the YAML precisely so you can change that judgement without touching code — set `w_cost: 1.5` and the router becomes aggressively frugal.

### Warm start

A cold bandit re-explores from scratch. On a service that restarts on every release, **that's most of its life.**

But the observations are already on disk. On startup, when the bandit has zero updates and `ROUTER_BANDIT_WARM_START` is on, [`app/ml/replay.py`](app/ml/replay.py) replays them oldest-first. LinUCB's ridge update is order-independent, so a replay converges where the live run would have.

### Thompson sampling — the built-in alternative

```python
if self.strategy == "thompson":
    score = float(rng.normal(mean, self.alpha * uncertainty))
else:
    score = mean + self.alpha * uncertainty
```

**Thompson sampling** draws from the posterior instead of adding a fixed bonus. It often performs slightly better empirically and handles delayed feedback more gracefully — but it's stochastic, so the same prompt can route differently on two consecutive calls. **LinUCB is the default because deterministic routing is far easier to debug and to explain to a customer.** Thompson is one config value away if you want it.

### Alternatives to the whole bandit approach

| Approach | Why not |
| :-- | :-- |
| **Always pick the cheapest in tier** | No learning. Can't notice that a model has become slow, expensive, or bad |
| **Round-robin** | Spends equally on good and bad arms forever |
| **ε-greedy** | Simple and works, but explores *randomly* — it will keep re-testing an arm it already has overwhelming evidence about. LinUCB's bonus shrinks automatically as evidence accumulates |
| **Full reinforcement learning (Q-learning, policy gradients)** | Massive overkill. RL is for *sequential* decisions where actions change future states. Routing is one-shot: this prompt, this model, this reward. A contextual bandit is exactly the right formalism, and it converges with orders of magnitude less data |
| **Retrain a supervised model nightly** | Labels arrive too late; the world has already moved |

## 5.6 Algorithm 5 — the difficulty score

Covered in full in Part 6.4, because it's really about *how the tier is decided* rather than a learning algorithm.

## 5.7 Algorithm 6 — HNSW (in the vector index)

**What.** Hierarchical Navigable Small World graphs (Malkov & Yashunin, 2016). An approximate nearest-neighbour index.

**How it works, intuitively.** Build a multi-layer graph over the vectors. The top layer has few nodes with long-range links; lower layers have more nodes with shorter links. To search: start at the top, greedily walk toward the query, drop a layer, repeat. Like taking motorways to get near a city and then local roads to the street.

**Parameters used:**

| Parameter | Value | Meaning |
| :-- | :--: | :-- |
| `M` (`VECTOR_HNSW_M`) | 32 | Links per node. More = better recall, more memory |
| `efSearch` | 64 | Candidates held during search. More = better recall, slower |
| `efConstruction` | 64 (2×M) | Candidates during build. Trades build time for graph quality |

At these settings, recall is above 95% — you occasionally miss the true nearest neighbour, but for a cache that just means an occasional miss on something that would have hit.

**Why not always HNSW.** Flat is *exact* and fine to ~100k vectors. Building a graph for 500 vectors is pure overhead. Hence `VECTOR_INDEX_KIND=auto`, promoting past `VECTOR_HNSW_THRESHOLD` (50,000).

**The catch that caused a real bug:** FAISS cannot `remove_ids` from a graph index — see Part 4.8.

## 5.8 Algorithm 7 — the token bucket

**What.** The rate limiter, running as an atomic Lua script inside Redis.

**How.** A bucket holds tokens, refills at a constant rate up to a capacity, and each request consumes some. Empty = rejected.

**Why a bucket rather than a fixed window.** A fixed-window counter ("100 per minute") has a boundary problem: 100 requests at 11:59:59 and 100 more at 12:00:01 is 200 requests in two seconds, all "within limits". A token bucket smooths this — it permits a burst up to capacity but bounds the *sustained* rate correctly.

**Why Lua.** Check-and-decrement must be atomic. As separate GET and SET calls, two clients can both read "1 token left" and both proceed. Redis executes a Lua script atomically, so the whole read-modify-write is one indivisible operation.

---
---

# Part 6 — How complexity and category are actually decided

You asked specifically how the system determines what's complex versus normal, and how it assigns categories like "behavioural" or "analytical". This part answers that end to end, with the real numbers.

## 6.1 The two questions the model answers

For every prompt, two independent classifiers run on the same 416-number input:

| Head | Classes | Question |
| :-- | :-- | :-- |
| **Complexity** | `simple`, `complex` | How much reasoning does this need? |
| **Category** | 8 classes | What *kind* of task is this? |

The **8 categories** are fixed in [`app/ml/classifier.py`](app/ml/classifier.py):

```python
CATEGORY_CLASSES = [
    "analytical", "code", "comparison", "conversational",
    "creative", "debug", "qa", "summarization",
]
```

**Note:** there is no "behavioural" category. The eight above are the complete set. To add one, see Part 9.

| Category | Typical prompt | Difficulty prior |
| :-- | :-- | --: |
| `conversational` | "hi", "thanks!" | 0.05 |
| `qa` | "What is the capital of France?" | 0.15 |
| `summarization` | "Summarise this article" | 0.40 |
| `creative` | "Write a poem about rain" | 0.45 |
| `comparison` | "React vs Vue for this project?" | 0.58 |
| `code` | "Implement a binary search" | 0.62 |
| `analytical` | "Analyse the trade-offs in this design" | 0.82 |
| `debug` | "Why does this deadlock under load?" | 0.86 |

Those priors live in `config/model_catalog.yaml` under `category_difficulty` and are **operator-set, not learned** — they encode how much reasoning each task class typically needs. You can change them freely.

## 6.2 The 32 structural features, in full

The embedding captures **what the prompt is about**. These capture **how much work it implies** — signals that stay meaningful for prompts semantically unlike anything in the training set, which is exactly where a pure-embedding classifier degrades.

Every extractor is pure Python + NumPy, so computation costs microseconds and stays **identical between training and serving** — the usual source of train/serve skew.

| # | Feature | What it measures | Why it signals difficulty |
| --: | :-- | :-- | :-- |
| 1 | `log_chars` | log(1 + character count) | Longer prompts generally ask for more |
| 2 | `log_words` | log(1 + word count) | Same, tokenisation-independent |
| 3 | `log_tokens_est` | log(1 + chars/4) | Approximate token count |
| 4 | `avg_word_len` | Mean word length | Technical vocabulary is longer |
| 5 | `log_sentences` | log(1 + sentence count) | Multi-sentence = multi-part |
| 6 | `max_sentence_words` | Longest sentence | A long sentence often carries a complex condition |
| 7 | `question_marks` | Count of `?` | Several questions = several answers needed |
| 8 | `has_question_word` | Question word in first 8 words | Marks an interrogative |
| 9 | `starts_with_question_word` | Begins with what/why/how… | "How do I…" vs "Implement…" |
| 10 | `heavy_verb_count` | Count from a 30-verb set | analyse, debug, refactor, prove, optimise… |
| 11 | `heavy_verb_leading` | First word is a heavy verb | An imperative task, not a question |
| 12 | `light_marker_hits` | Greetings, thanks, "what is the capital" | Strong simple signal |
| 13 | `reasoning_marker_hits` | "step by step", "trade-off", "prove that", "big o"… | **Feeds the difficulty score directly** |
| 14 | `constraint_marker_hits` | "and also", "make sure", "additionally" | Stacked requirements |
| 15 | `code_fence_blocks` | Count of ``` pairs | Code present |
| 16 | `inline_code_spans` | Count of `` `x` `` | Technical identifiers |
| 17 | `code_symbol_ratio` | Share of `{}[]()<>;=/*&\|#$_` | Code density |
| 18 | `identifier_hits` | camelCase + snake_case matches | Real code, not prose about code |
| 19 | `digit_ratio` | Share of digits | Data, versions, numbers |
| 20 | `upper_ratio` | Share of uppercase | Acronyms, constants, shouting |
| 21 | `punct_ratio` | Share of punctuation | Structured vs flowing text |
| 22 | `log_newlines` | log(1 + newline count) | Multi-line = structured |
| 23 | `bullet_items` | `- * +` list items | An enumerated request |
| 24 | `numbered_items` | `1. 2)` list items | Explicitly multi-part |
| 25 | `url_count` | Links present | External references |
| 26 | `lexical_diversity` | unique words ÷ total | Repetitive vs information-dense |
| 27 | `stopword_ratio` | Share of the/a/is/and… | Low ratio = dense technical content |
| 28 | `char_entropy` | Shannon entropy of characters (first 2000) | Boilerplate is low; code and dense prose are high |
| 29 | `log_turns` | log(1 + message count) | Conversation depth |
| 30 | `has_system_msg` | A system prompt exists | Configured, deliberate use |
| 31 | `assistant_turn_ratio` | assistant msgs ÷ total | Ongoing conversation vs fresh question |
| 32 | `long_word_ratio` | Words ≥ 8 characters | Technical vocabulary |

### Shannon entropy, explained

Feature 28 is the least obvious. **Entropy** measures unpredictability:

```python
counts = Counter(text)
return -sum((c/total) * math.log2(c/total) for c in counts.values())
```

- `"aaaaaaaa"` → entropy 0 (perfectly predictable)
- `"hello there"` → moderate
- `"x = f(a[i], b->c);"` → high (many distinct characters, evenly spread)

Boilerplate and greetings sit low. Dense technical prose and source code sit noticeably higher.

It's capped at the first 2000 characters — entropy converges quickly and scanning a 100 KB prompt would be wasteful.

### Scaling

Raw values are on wildly different scales: `log_chars` might be 5.3 while `digit_ratio` is 0.02. Without normalisation the large-magnitude features dominate the gradient purely by being large.

`FeatureScaler` stores the training set's mean and standard deviation per column and applies `(x - mean) / std`, so every feature contributes on comparable footing. **The scaler is saved inside the artifact** — using different scaling at serving time than at training time would silently corrupt every prediction.

## 6.3 What the classifier actually outputs

For *"Analyze the time complexity of this quicksort and prove the average case"*:

```json
{
  "tier": "complex",
  "tier_confidence": 1.0,
  "tier_probabilities": {"simple": 0.0, "complex": 1.0},
  "category": "analytical",
  "category_confidence": 0.98,
  "neighbour_agreement": 1.0,
  "top_signals": [
    {"feature": "max_sentence_words", "value": 13.0, "contribution": 0.42},
    {"feature": "heavy_verb_leading", "value": 1.0,  "contribution": 0.31},
    {"feature": "reasoning_marker_hits", "value": 2.0, "contribution": 0.28}
  ]
}
```

`top_signals` comes from `_explain()`:

```python
weights = self.tier_head.W[self.embed_dim:, class_idx]   # structural block only
contributions = scaled * weights
order = np.argsort(-np.abs(contributions))[:5]
```

Contribution = scaled feature value × that feature's weight for the winning class. Only the **structural block** is explained — the 384 embedding dimensions have no human-readable names.

## 6.4 From binary classifier to three tiers — the difficulty score

**The problem.** The labelled data is binary (`simple` / `complex`), so the classifier is binary. But the catalog has three tiers, and the middle one is where most of the money is.

**The naive fix that doesn't work.** Using `P(complex)` as a linear term:

```
difficulty = P(complex)                    # ← this fails
```

A well-fitted binary classifier on separable data pins its output near 0 or 1. So this just reproduces the binary split and **the middle tier never fires.**

**The actual design.** `P(complex)` is an **anchor**, not a linear term. It sets the *floor*, and three other signals decide whether the score climbs into `complex`:

```
difficulty = probability_floor                          # 0.08
           + w_probability × P(complex)                 # 0.40 × [0..1]
           + w_category    × category_difficulty[cat]   # 0.28 × [0.05..0.86]
           + w_length      × normalised_log_tokens      # 0.16 × [0..1]
           + w_reasoning   × reasoning_marker_density   # 0.11 × [0..1]
```

Clamped to [0, 1]. Then:

```
difficulty <  0.32  →  simple
0.32 ≤ d   <  0.72  →  balanced
difficulty ≥  0.72  →  complex
```

**Reading the ranges:** a "simple" verdict (`P(complex)≈0`) starts at 0.08 and can only reach `balanced` if the category prior and length push it there. A "complex" verdict starts at 0.48 — **inside the balanced band** — and needs category, length, or reasoning markers to carry it over 0.72.

**That is exactly what makes the middle tier real:** a confident "complex" verdict on a short, single-constraint coding question lands on `balanced`; the same verdict on a long multi-part analysis reaches `complex`.

### The two saturating terms

```python
length_term = min(1.0, math.log1p(token_count) / math.log1p(3000))
```

Logarithmic because the difference between 10 and 100 tokens matters far more than between 3,000 and 3,090. Saturates at `length_saturation_tokens`.

```python
reasoning_term = min(1.0, reasoning_markers / 3.0)
```

Three or more reasoning markers is already a strong signal; more says nothing extra.

### Two worked examples

**"hi there, thanks!"**

| Term | Calculation | Value |
| :-- | :-- | --: |
| floor | — | 0.080 |
| probability | 0.40 × P(complex)=0.01 | 0.004 |
| category | 0.28 × conversational (0.05) | 0.014 |
| length | 0.16 × log(6)/log(3001) | 0.036 |
| reasoning | 0.11 × 0 | 0.000 |
| **Total** | | **0.134** → **simple** |

**"Analyse the trade-offs between event sourcing and CRUD for this system, step by step, and prove the consistency guarantees."**

| Term | Calculation | Value |
| :-- | :-- | --: |
| floor | — | 0.080 |
| probability | 0.40 × P(complex)=0.99 | 0.396 |
| category | 0.28 × analytical (0.82) | 0.230 |
| length | 0.16 × log(24)/log(3001) | 0.064 |
| reasoning | 0.11 × min(1, 3/3) — "trade-off", "step by step", "prove that" | 0.110 |
| **Total** | | **0.880** → **complex** |

`difficulty()` returns both the score **and** the per-term breakdown, which is what the dashboard's playground renders — so you can see exactly which signal pushed a prompt over a threshold.

## 6.5 The three overrides

After the difficulty score, three rules can change the answer.

**1. Confidence gate.** Below `min_confidence` (0.62), the keyword router is consulted; if they disagree, take the **more capable** tier:

```python
if prediction.tier_confidence < policy.min_confidence:
    if rule_tier != prediction.tier:
        tier = _max_tier(tier, rule_tier)
        escalated = True
```

Deliberately asymmetric. Under-routing a hard prompt produces a bad answer the user reads; over-routing costs a fraction of a cent.

**2. Safety escalation.** Six regex classes force `complex` regardless of how short the prompt looks:

```yaml
- "\\bcve-\\d{4}-\\d+"
- "\\b(sql\\s*injection|xss|csrf|rce|privilege escalation)\\b"
- "\\b(medical|diagnosis|dosage|prescription)\\b"
- "\\b(legal advice|contract clause|liability|litigation)\\b"
- "\\b(tax|gaap|ifrs|financial statement|audit)\\b"
- "\\b(production outage|data loss|corruption|security incident)\\b"
```

*"Fix the SQL injection in this login handler"* is 9 words and would otherwise score `simple`. It is not a simple question. Cheap insurance on the request classes where a wrong answer is expensive.

**3. Long context.** `token_count ≥ 4000` and tier is `simple` → bump to `balanced`.

## 6.6 The measured results

From `data/models/router_metrics.json`, on the held-out test split:

| Metric | Value |
| :-- | :--: |
| Complexity accuracy | **99.3%** (151/152) |
| Keyword baseline, same split | 93.4% |
| **Lift** | **+5.9 points** |
| Expected calibration error | **0.0058** |
| Category accuracy (8 classes) | 99.3% |
| Confusion matrix | `[[75, 1], [0, 76]]` |
| Decision latency | 1–6 ms |

The confusion matrix reads: 75 simple correct, 1 simple wrongly called complex, 0 complex wrongly called simple, 76 complex correct. **The single error is in the safe direction** — over-routing, not under-routing.

**Part 10 explains, without flattery, exactly how much this benchmark is worth.**

## 6.7 Tier distribution and the projected saving

Across a 250-prompt sample:

| Tier | Share |
| :-- | --: |
| simple | 52% |
| balanced | 24% |
| complex | 24% |

Projected spend versus routing everything to the frontier tier: **~46% lower**.

**Read that as a projection from list prices on short prompts, not as realised spend.** Real traffic has different length characteristics and a different tier mix. The Cost & Budgets page reports what *actually* happened.

---
---

# Part 7 — Cost telemetry, end to end

## 7.1 Where a cost number comes from

There are **two independent price sources**, and they exist for different reasons.

### Source 1 — the catalog (used for everything the product reports)

```python
def get_rates(model: str) -> tuple[float, float]:
    if _catalog is not None:
        spec = _catalog.get(model)
        if spec is None:                              # try without the provider prefix
            for candidate in _catalog.models.values():
                if _strip_provider(candidate.id) == _strip_provider(model):
                    spec = candidate; break
        if spec is not None:
            return spec.input_per_1m, spec.output_per_1m

    bare = _strip_provider(model)
    if bare in PRICE_TABLE_PER_1M:                    # static fallback table
        return PRICE_TABLE_PER_1M[bare]
    for known, rates in PRICE_TABLE_PER_1M.items():   # prefix match for dated snapshots
        if bare.startswith(known):
            return rates
    return DEFAULT_PER_1M                             # (5.00, 25.00)
```

Then:

```python
cost = prompt_tokens * input_rate / 1e6 + completion_tokens * output_rate / 1e6
```

**The unknown-model default is deliberately at the top of the range** — $5/$25 per 1M:

> An unpriced model must never be mistaken for a cheap one in a budget check, because that is the direction that lets spend escape a cap.

### Source 2 — LiteLLM's own accounting

The success callback in [`app/proxy.py`](app/proxy.py) calls `litellm.completion_cost(completion_response=...)` and writes a `request_log` row. That uses LiteLLM's maintained pricing table and reflects what the provider actually reported.

**Why keep both.** The catalog is the number the router uses for pre-flight decisions and the number the dashboard reports, so it must be under your control and carry provenance. LiteLLM's figure is an independent cross-check maintained by someone else. When they diverge, your catalog price is stale.

## 7.2 The savings calculation

```python
cost     = costs.estimate_cost(served_model, prompt_tokens, completion_tokens)
baseline = catalog.baseline_cost(prompt_tokens, completion_tokens)   # priced at gpt-4o
saved    = max(0.0, baseline - cost)
```

**Baseline = what this exact call would have cost with no routing and no cache**, on `policy.baseline_model` (currently `openai/gpt-4o`).

On a **cache hit**, `cost = 0` and `saved = baseline` — the full avoided spend.

### Three savings streams

| Stream | Definition |
| :-- | :-- |
| **Cache savings** | Requests served with no upstream call at all |
| **Routing savings** | Baseline − actual, for requests that did go upstream to a cheaper model |
| **Compression savings** | Tokens trimmed from the prompt × the primary model's input rate |

### The 102.5% bug

Reported savings once exceeded 100%, which is arithmetically impossible.

**Cause:** compression savings were added to the numerator but not the denominator, and were priced at a hardcoded $5.00/1M rather than the catalog's rate.

**Fix:**

```
gross_baseline = priced_baseline + compression_saved
savings_pct    = total_saved / gross_baseline
```

If compression saved you tokens, those tokens must appear in *what you would have spent* as well as in *what you saved*. Now bounded — the live gateway reports 68.1%.

## 7.3 Where the numbers are visible

| Surface | Shows |
| :-- | :-- |
| Response headers | `X-Cost-USD`, `X-Saved-USD` per request |
| `history` table | `cost_usd`, `baseline_cost_usd`, `saved_usd` per row |
| `/v1/analytics/overview` | Totals with period-over-period deltas |
| `/v1/analytics/savings` | The three-way breakdown + time series |
| `/v1/analytics/models` | Per-model spend, $/1k tokens, error rate, feedback |
| `/metrics` | `aegisproxy_cost_usd_total{model=…}` for Prometheus |
| `/v1/history.csv` | Full export |
| Cost & Budgets page | All of the above, charted |

## 7.4 Unverified prices are surfaced, not hidden

```python
unverified = [m.id for m in self.models.values() if m.available and not m.price_is_verified]
if unverified:
    logger.warning("catalog.unverified_pricing", models=unverified,
                   hint="set price_checked/price_source in config/model_catalog.yaml")
```

An unverified price silently skews every cost and savings number downstream, so it's a **warning**, not an info line. The console shows it in three places: a `⚠` in the catalog table, an "unverified" badge in the Price checked column, and a banner above the Cost page KPIs naming the affected models.

**A quietly wrong number is worse than an obviously missing one.**

## 7.5 Budget enforcement

| Threshold | Behaviour |
| :-- | :-- |
| 0–79% of cap | Normal |
| 80%+ | `warning` flag set; console meter turns amber |
| 100% | **HTTP 402** — requests rejected until the period rolls over |

Spend is summed from the history table since midnight (daily) or the 1st (monthly), cached for 20 seconds, and invalidated immediately after each successful spend.

---
---

# Part 8 — The frontend manual

This part is written so that if someone asks you to change *anything* on screen, you know the file, the line, and what else it affects.

## 8.1 How the console is built

There is no framework, no build step, no `npm`. Seven files, loaded in a fixed order at the bottom of `index.html` — **the order is load-bearing**, because each script uses the ones before it:

```html
<script src="js/chart.umd.min.js"></script>   <!-- Chart.js library -->
<script src="js/api.js"></script>             <!-- defines API   -->
<script src="js/ui.js"></script>              <!-- defines UI    -->
<script src="js/charts.js"></script>          <!-- defines Charts, uses UI -->
<script src="js/pages.js"></script>           <!-- defines Pages, uses API + UI + Charts -->
<script src="js/app.js"></script>             <!-- the controller, uses everything -->
```

Each defines exactly one global via an IIFE (`const API = (() => { … })()`), so nothing leaks and there are no name collisions.

### The lifecycle

```
DOMContentLoaded
   └─▶ boot()                                  app.js
         ├─ loadPrefs()          read theme / range / auto-refresh from localStorage
         ├─ bind()               attach every event listener (delegated)
         ├─ setRange('24h')
         ├─ API.health()         ← if this fails, show the "Cannot reach AegisProxy" screen
         ├─ navigate(page from URL hash)
         ├─ render()             ← calls Pages[currentPage](state)
         ├─ refreshHealth()      ← sidebar dot + status line
         ├─ scheduleRefresh()    ← setInterval every 10s
         └─ hide the boot splash after 250ms
```

`render()` is the heart of it:

```javascript
async function render() {
  if (state.busy) return;          // never two renders at once
  state.busy = true;
  Charts.destroyAll();             // Chart.js leaks canvases if you don't
  try {
    await PAGES[state.page].render(state);
  } catch (err) {
    if (err.status === 401) { promptForKey(); return; }   // ask for the key
    Pages.fail(host, err);                                // show the error inline
    if (err.status === 0) UI.toast(err.message, 'err', 6000);
  } finally {
    state.busy = false;
  }
}
```

Auto-refresh is polite: it skips when the browser tab is hidden and when a modal is open.

```javascript
refreshTimer = setInterval(() => {
  if (document.hidden) return;                             // don't poll a background tab
  if ($('modal').classList.contains('open')) return;       // don't yank data from under a modal
  render(); refreshHealth();
}, state.refreshSeconds * 1000);
```

### The shared state object (`app.js:26`)

```javascript
const state = {
  page: 'overview',
  range: '24h',
  trafficMode: 'requests',
  autoRefresh: true,
  refreshSeconds: 10,
  busy: false,
  cache: {},                    // cross-page data (model list, categories, series)
  historyFilters: { size: 50, offset: 0, search: '', model: '', tier: '',
                    category: '', status: '', cacheHit: '' },
  pointerFilters: { offset: 0, state: 'active', search: '', sort: 'hit_count' },
};
```

### Event handling — one delegated listener

Rather than attaching listeners to every button, `bind()` puts **one** click listener on `document` and dispatches by data attribute:

| Attribute | Effect |
| :-- | :-- |
| `data-page="cache"` | Navigate to that page |
| `data-page-link="history"` | Same, for in-content links |
| `data-action="refresh"` | Run `ACTIONS['refresh']` |
| `data-sample="…"` | Fill the playground textarea and route it |
| `data-invalidate="key"` | Evict that cache entry |
| `data-del-tenant="id"` | Delete that tenant |
| `data-feedback="1"` + `data-req="…"` | Send thumbs up/down |

**This is why buttons rendered later by JavaScript still work** — the listener is on `document`, not on elements that didn't exist yet.

## 8.2 Changing text

### Page titles (appear in the header and the browser tab area)

Two places must agree — the sidebar/header title in `app.js:11`, and the on-page heading in `index.html`:

```javascript
// docs/dashboard/js/app.js lines 11-20
const PAGES = {
  overview: { title: 'Overview',            render: Pages.overview },
  live:     { title: 'Live Traffic',        render: Pages.live },
  history:  { title: 'Request History',     render: Pages.history },
  router:   { title: 'Router Intelligence', render: Pages.router },
  cache:    { title: 'Cache & Pointers',    render: Pages.cache },
  costs:    { title: 'Cost & Budgets',      render: Pages.costs },
  system:   { title: 'System Health',       render: Pages.system },
  settings: { title: 'Settings',            render: Pages.settings },
};
```

### Sidebar labels — `index.html`

| Line | Current text |
| --: | :-- |
| 30 | `AP` — the square brand mark |
| 33 | `AegisProxy` — brand name |
| 38 | `Observe` — nav group heading |
| 41 | `Overview` |
| 46 | `Live Traffic` |
| 52 | `History` |
| 55 | `Optimise` — nav group heading |
| 58 | `Router IQ` |
| 64 | `Cache & Pointers` |
| 69 | `Cost & Budgets` |
| 72 | `Operate` — nav group heading |
| 75 | `System` |
| 80 | `Settings` |

### Page headings and descriptions — `index.html`

| Page | `<h2>` line | Description `<p>` line |
| :-- | --: | --: |
| Overview | 127 | 128 |
| Live Traffic | 184 | 185 |
| History | 206 | 207 |
| Router IQ | 261 | 262 |
| Cache | 330 | 331 |
| Costs | 383 | 384 |
| System | 412 | 413 |
| Settings | 448 | 449 |

Example — to change the Overview subtitle, edit line 128:

```html
<p>Live view of everything the proxy served in the selected window — cache hits included, because a cached answer is still an answer.</p>
```

### Card headings and sub-labels — `index.html`

| Line | `<h3>` | `.sub` |
| --: | :-- | :-- |
| 137 | Traffic & cache | *(dynamic)* |
| 151 | Live activity | *(dynamic)* |
| 158 | Routing tiers | `where traffic lands` |
| 162 | Model mix | `by request count` |
| 166 | Savings breakdown | `avoided spend` |
| 173 | Recent requests | — |
| 197 | Request stream | *(dynamic)* |
| 274 | Model card | *(badge)* |
| 278 | Routing playground | `dry run — nothing is billed` |
| 296 | Tier distribution | — |
| 300 | Task categories | — |
| 304 | Confidence spread | `calibrated` |
| 311 | Bandit arms | `online model selection` |
| 315 | Decision sources | `who made the call` |
| 321 | Model catalog | `candidate pool and pricing` |
| 343 | Hit similarity | `how close the matches were` |
| 347 | Vector index | — |
| 353 | Pointer database | *(dynamic)* |
| 391 | Spend vs baseline | `the gap is the saving` |
| 396 | Model economics | `cost, latency and quality per model` |
| 401 | Tenants | — |
| 421 | Provider circuits | — |
| 427 | Errors | `by type` |
| 434 | Latency distribution | — |
| 438 | Storage | — |
| 457 | Runtime configuration | — |
| 466 | Console preferences | `stored in this browser only` |
| 472 | Deployment | — |

### Placeholder text

| Line | File | Text |
| --: | :-- | :-- |
| 218 | index.html | `Search prompts, responses, request ids…` |
| 281 | index.html | Playground: `Paste a prompt to see how it would be routed…` (the `&#10;` are line breaks) |
| 355 | index.html | `Search cached prompts or keys…` |
| 498 | index.html | `Jump to a page or run a command…` |

### The sample prompt buttons (Router IQ page)

`index.html` lines 285–288 — `data-sample` is both the button's action *and* the text inserted:

```html
<button class="btn sm" data-sample="Hi there, thanks!">sample: greeting</button>
<button class="btn sm" data-sample="Analyze the time and space complexity of this quicksort implementation, prove the average case, and suggest optimisations.">sample: analysis</button>
<button class="btn sm" data-sample="Fix the SQL injection vulnerability in this login handler.">sample: safety</button>
```

To add a fourth, copy the pattern — no JavaScript change is needed, the delegated handler picks it up.

### Table column headers

All defined inline in `pages.js` as `label:` values. Example, the History table (`pages.js:180-192`):

```javascript
UI.table($('tbl-history'), [
  { label: 'Time',     render: r => … },
  { label: 'Status',   render: r => UI.statusBadge(r.status) },
  { label: 'Model',    render: r => … },
  { label: 'Tier',     render: r => UI.tierBadge(r.tier) },
  { label: 'Category', render: r => … },
  { label: 'Cache',    render: r => UI.cacheBadge(r.cache_hit) },
  { label: 'Tokens',   cls: 'num', render: r => … },
  { label: 'Latency',  cls: 'num', render: r => UI.ms(r.latency_ms) },
  { label: 'Cost',     cls: 'num', render: r => UI.usd(r.cost_usd) },
  { label: 'Saved',    cls: 'num', render: r => … },
  { label: 'Prompt',   render: r => … },
], page.records, { … });
```

`cls: 'num'` right-aligns and applies tabular monospace figures.

### KPI tile labels and hints

In `pages.js`. Overview (lines 31–46):

```javascript
UI.kpi({ label: 'Requests served', value: UI.compact(k.total_requests),
         deltaValue: d.total_requests, hint: `${UI.compact(k.cache_hits)} from cache`,
         sparkId: 'sp-req', tooltip: 'Cache hits and upstream calls combined' }),
```

| Field | Where it appears |
| :-- | :-- |
| `label` | Small uppercase text at the top |
| `value` | The big number |
| `unit` | Small suffix after the value |
| `deltaValue` | The ↑/↓ percentage chip |
| `invertDelta` | `true` for cost/latency, where **down is good** |
| `hint` | Grey text under the value |
| `tooltip` | Native browser tooltip on hover |
| `sparkId` | Canvas id for the mini chart |

### Settings field help text

`pages.js:768-782` — the `FIELD_HELP` map:

```javascript
const FIELD_HELP = {
  similarity_threshold: 'Minimum cosine similarity for a semantic cache hit. Higher = stricter = fewer but safer hits.',
  cache_ttl_seconds: 'How long a cached response stays valid.',
  compress_threshold: 'Conversation token count above which older turns get summarised.',
  compress_keep_recent: 'How many recent turns are always kept verbatim.',
  router_ml_enabled: 'Use the trained classifier. Off falls back to keyword rules.',
  router_bandit_enabled: 'Let the contextual bandit choose among candidate models and keep learning.',
  router_bandit_alpha: 'Exploration strength. Higher explores more; 0 is pure exploitation.',
  adaptive_threshold_enabled: 'Auto-tune the cache similarity threshold from observed hit rates.',
  budget_enforcement: 'Reject requests from tenants that have exhausted their budget.',
  breaker_enabled: 'Skip providers that are failing instead of retrying into a timeout.',
  redact_pii: 'Redact emails, keys, cards and similar before anything is written to storage.',
  store_prompt_previews: 'Store a short redacted prompt preview. Off stores nothing but metadata.',
  test_mode: 'Pin every request to the cheapest available model. For smoke tests.',
};
```

A setting with no entry here renders with no help text. Adding one is a single line.

## 8.3 Every alert, toast and message

### Toasts — the small notifications, bottom-right

`UI.toast(message, kind, ttl)`. Four kinds, each a different coloured left border:

| Kind | Border colour | CSS line |
| :-- | :-- | --: |
| `'ok'` | green (`--ok`) | style.css:500 |
| `'err'` | red (`--danger`) | style.css:501 |
| `'warn'` | amber (`--warn`) | style.css:502 |
| `'info'` | blue (`--accent`) | style.css:503 |

**Complete list, with line numbers in `app.js`:**

| Line | Kind | Message | Fires when |
| --: | :-- | :-- | :-- |
| 92 | err | *(the error's own message)* | Gateway unreachable during a render |
| 158 | ok | `Refreshed` | Refresh button or `R` |
| 162 | info | `Auto-refresh every 10s` / `Auto-refresh off` | Toggle |
| 178 | warn | `Enter a prompt first` | Playground with empty box |
| 189 | ok | `Router reloaded from disk` | Reload model |
| 194 | info | `Training started — this takes a minute or two…` | Retrain clicked |
| 197 | ok | `Training complete — test accuracy 99.3%` | Retrain finished |
| 203 | ok | `Swept N expired pointers, M vectors` | Sweep expired |
| 209 | ok | `Vector index written to disk` | Persist index |
| 223 | ok | `Flushed N vectors and M keys` | Flush confirmed |
| 229 | ok | `Circuit breakers reset` | Reset all |
| 272 | warn | `Tenant id is required` | Create tenant with empty id |
| 288 | ok/warn | `Applied N settings` (+ `· rejected: …`) | Apply changes |
| 296 | ok | `Admin key saved to this browser` | Key entered in Settings |
| 309 | warn | `Enter a key` | Unlock modal, empty |
| 315 | err | `That key was rejected` | Wrong admin key |
| 319 | ok | `Console unlocked` | Correct key |
| 332 | err | `Admin credentials required — set your key in Settings.` | **Any 401 on a write** |
| 334 | err | *(error message)* or `Action failed` | Any other action failure |
| 437 | ok | `Cache entry evicted` | Evict button |
| 447 | ok | `Tenant deleted` | Delete tenant |
| 461 | ok | `Thanks — the router learns from that` | 👍/👎 submitted |

**To change how long a toast stays**, pass a fourth argument in milliseconds (default 4000):

```javascript
UI.toast('Refreshed', 'ok', 1500);
```

### Modals

Four, all in `app.js`:

**1. Admin key required** (line 99) — appears automatically on any 401 during a render:

```javascript
UI.modal('Admin key required',
  `<p class="muted" style="margin-top:0">This gateway has <span class="mono">ADMIN_API_KEY</span>
    set, so request history and analytics require it. The key is stored in this
    browser only and sent as <span class="mono">X-API-Key</span>.</p>
   <div class="field" style="margin-top:14px">
     <label for="auth-key">Admin API key</label>
     <input id="auth-key" type="password" placeholder="…" autocomplete="off">
   </div>`,
  `<button class="btn primary" data-action="save-key">Unlock console</button>`);
```

**2. Flush the entire cache?** (line 213) — the destructive confirmation:

```javascript
UI.modal('Flush the entire cache?',
  `<p class="muted">This permanently deletes every cached response, every vector and every pointer.
   Requests will go upstream until the cache refills. This cannot be undone.</p>`,
  `<button class="btn" data-action="close-modal">Cancel</button>
   <button class="btn danger" data-action="flush-confirm">Flush everything</button>`);
```

**3. Create tenant** (line 248) — the form.

**4. Tenant created** (line 274) — shows the plaintext key exactly once:

```javascript
`<p class="muted">Copy this key now — only its hash is stored, so it cannot be shown again.</p>
 <pre class="json" style="user-select:all">${UI.esc(result.api_key)}</pre>`
```

`user-select:all` makes one click select the whole key.

### Empty states

`UI.empty(title, message, icon)` — three icons: `'inbox'` (default), `'chart'`, `'alert'`.

**Complete list, with line numbers in `pages.js`:**

| Line | Title | Message |
| --: | :-- | :-- |
| 15 | `Could not load` | *(the error message)* |
| 63 | `No traffic yet` | `Send a request to /v1/chat/completions and this fills in.` |
| 90 | `Nothing saved yet` | `Savings accrue once requests are cached or routed to cheaper models.` |
| 99 | `No requests yet` | *(default)* |
| 107 | `Waiting for traffic` | `Requests appear here the moment they are served.` |
| 167 | `No live traffic` | `Requests show up here in real time as the gateway serves them.` |
| 199 | `No matching requests` | `Adjust the filters, or send traffic through the gateway.` |
| 233 | `Not found` | *(the error message)* |
| 310 | `No trained model loaded` | `The router is falling back to keyword rules. Click Retrain to fit the classifier on the labelled prompt set.` |
| 362 | `The bandit has not learned yet` | `Arms populate after the gateway serves upstream requests and observes their cost and latency.` |
| 371 | `No routing decisions recorded yet` | *(default)* |
| 393 | `Catalog not loaded` | *(default)* |
| 542 | `No semantic hits yet` | `The distribution of match similarity appears once the cache starts serving.` |
| 579 | `Pointer database is empty` | `Each cached response registers a pointer here linking its key, vector and payload.` |
| 637 | `No spend recorded` | `Cost data appears once requests reach an upstream provider.` |
| 650 | `No model usage yet` | *(default)* |
| 664 | `No tenants configured` | *(default)* |
| 739 | `No provider calls yet` | `Circuit state appears after the gateway talks to an upstream provider.` |
| 747 | `No errors` | `Nothing has failed in this window.` |
| 758 | `No latency samples` | `Percentiles appear after the first requests.` |

The **default** empty message, when none is supplied, is in `ui.js`:

```javascript
empty(emptyTitle || 'Nothing here yet',
      emptyMessage || 'Data appears once the gateway serves traffic.')
```

### Inline warning banners

Three cards with a coloured left border, rendered conditionally.

**1. Unsecured control plane** — Settings page, `pages.js:790-798`. Shows whenever `ADMIN_API_KEY` is unset:

```html
<div class="card" style="border-left:3px solid var(--warn)">
  <span class="badge warn">Unsecured</span>
  <strong>The control plane is open.</strong>
  <div class="muted">ADMIN_API_KEY is unset - the control plane accepts unauthenticated writes. Set it before exposing this deployment.</div>
</div>
```

The message text comes from the **backend**, in `app/api/control.py` `control_status()`.

**2. Unverified prices** — Cost page, `pages.js:620-635`. Shows when any available model has `price_checked: unverified`:

```html
<span class="badge warn">Estimated</span>
<strong>Some figures rest on unverified prices.</strong>
No confirmed per-token rate for groq/llama-3.3-70b-versatile. Spend and savings
involving this model are indicative. Set price_checked in config/model_catalog.yaml.
```

**3. Benchmark caveat** — Router IQ page, `pages.js:432-442`. Shows whenever the model was trained on the bundled dataset:

```html
<strong style="color:var(--warn)">Benchmark numbers, not production numbers.</strong>
The bundled set is templated: median 7 words, max 13, no multi-turn or multi-line
prompts, and 46% of it shares 20 three-word prefixes. The lift over the
keyword baseline is the meaningful figure — both policies saw the same easy data.
Retrain on your own traffic (--with-feedback) for an accuracy you can act on.
```

**The caveat travels with the number rather than living only in the README** — that's deliberate. Showing an accuracy without its context is how a demo number becomes a production claim.

### The boot failure screen

`app.js:369-381` — replaces the splash when `/health` can't be reached:

```html
<strong>Cannot reach AegisProxy</strong>
<div class="muted">{the error message}</div>
<div class="dim">Expected at http://localhost:8000. Start it with docker compose up.</div>
<button class="btn primary" onclick="location.reload()">Retry</button>
```

### The health strip (sidebar footer)

`app.js:135-153`:

| Condition | Dot | Text | Detail |
| :-- | :-- | :-- | :-- |
| Healthy | green | `All systems healthy` | `ML router active` |
| Degraded | amber | `Degraded` | e.g. `rule fallback · 1 circuit open · Redis unreachable` |
| 401 | amber | `Locked — key required` | `Set your admin key in Settings` |
| Unreachable | red | `Gateway unreachable` | the base URL |

### Backend error messages

The console surfaces whatever the API says. The originals:

| Status | Message | Source |
| :--: | :-- | :-- |
| 401 | `A valid API key is required.` | `app/main.py:466` |
| 401 | `Observability data requires the admin API key (X-API-Key or Authorization: Bearer).` | `app/main.py:295` |
| 401 | `admin credentials required` | `app/api/control.py:33` |
| 402 | `Daily budget exhausted for tenant 'x'.` | `app/main.py:512` |
| 429 | `Rate limit of N requests/minute exceeded for tenant 'x'.` | `app/main.py:482` |
| 429 | `Token rate limit of N tokens/minute exceeded for tenant 'x' (this request needs ~M).` | `app/main.py:498` |
| 503 | `All upstream deployments for this model are unavailable (every candidate is in cooldown after repeated failures). Retry shortly.` | `app/proxy.py` `_map_error` |
| 504 | `Upstream timed out: …` | `app/proxy.py` |
| 400 | `Provider 'ollama' does not support tool/function calling. Use a tool-capable model…` | `app/proxy.py` |

And from `api.js`, the two client-side ones:

```javascript
err.name === 'AbortError'
  ? `Request timed out after ${timeout/1000}s`
  : 'Cannot reach the gateway. Is AegisProxy running?'
```

## 8.4 Changing styling

**Every colour in the console is a CSS variable.** Change the variable, and everything using it changes consistently — including the charts, which read the same variables.

### The token block — `css/style.css:8-64`

```css
:root {
  /* surfaces */
  --bg:        #f6f7f9;   /* page background */
  --surface:   #ffffff;   /* cards */
  --surface-2: #fbfcfd;   /* row hover, inset panels */
  --surface-3: #f1f3f6;   /* segmented controls, bar tracks */
  --overlay:   rgba(15, 20, 28, 0.45);   /* modal backdrop */

  /* text */
  --text:      #10151d;   /* primary */
  --text-2:    #4a5566;   /* secondary (.muted) */
  --text-3:    #7b8798;   /* tertiary (.dim) */

  /* lines */
  --border:    #e2e6ec;
  --border-2:  #d3d9e2;
  --focus:     #2563eb;

  /* brand */
  --accent:      #2f6df6;   /* primary buttons, active nav, links */
  --accent-2:    #1d4ed8;   /* hover */
  --accent-soft: rgba(47, 109, 246, 0.10);

  /* semantic */
  --ok:     #0f9d58;   --ok-soft:     rgba(15, 157, 88, .12);
  --warn:   #c77700;   --warn-soft:   rgba(199, 119, 0, .13);
  --danger: #d93a37;   --danger-soft: rgba(217, 58, 55, .12);
  --info:   #0a7ea4;   --info-soft:   rgba(10, 126, 164, .12);

  /* chart series — colour-blind safe, ordered by separation */
  --c1: #2f6df6;  --c2: #12a594;  --c3: #d4761f;  --c4: #8b5cf6;
  --c5: #d93a77;  --c6: #0e8a6e;  --c7: #b45309;  --c8: #6366f1;

  /* geometry */
  --r-sm: 6px;  --r: 10px;  --r-lg: 14px;
  --sidebar-w: 236px;
  --header-h: 60px;

  --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  --sans: "Inter", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
```

### Dark mode

**Every colour is defined three times**, and this structure matters:

| Block | Line | When it applies |
| :-- | --: | :-- |
| `:root` | 8 | Always — the light palette, the base |
| `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) }` | 66 | OS is dark **and** the user hasn't explicitly chosen light |
| `:root[data-theme="dark"]` | 95 | The user explicitly chose dark |

The `:not([data-theme="light"])` guard is what makes the manual toggle win over the OS preference in both directions. **Never define a colour only inside a media block** — it would have no light-mode value at all.

Dark mode changes only the variables. **Not a single component rule is duplicated.**

### Tier badge colours — `style.css:339-341`

```css
.tier-simple   { background: var(--ok-soft);   color: var(--ok); }     /* green  */
.tier-balanced { background: var(--info-soft); color: var(--info); }   /* teal   */
.tier-complex  { background: var(--warn-soft); color: var(--warn); }   /* amber  */
```

### Where each variable is used

| Variable | Used by |
| :-- | :-- |
| `--accent` | Active nav item, primary button, links, meter fill, bar fill, palette selection |
| `--ok` | Success badges, `HIT`, saved amounts, healthy dot, positive deltas, `simple` tier |
| `--warn` | Warning badges, `half_open` circuit, unverified prices, `complex` tier, all three banners |
| `--danger` | Error badges, failed dot, danger buttons, negative bandit rewards |
| `--info` | `balanced` tier badge |
| `--c1`–`--c8` | Chart series, in order |
| `--surface` | Card backgrounds, modal, palette |
| `--surface-2` | Row hover, explain cells |
| `--surface-3` | Segmented controls, bar tracks, meter tracks, icon-button hover |
| `--border` | Every divider and outline |

### Component sizes

| Element | Line | Value |
| :-- | --: | :-- |
| Sidebar width | 15 | `--sidebar-w: 236px` |
| Header height | 16 | `--header-h: 60px` |
| Base font size | 130 | `14px` |
| Standard chart | 321 | `height: 250px` |
| Small chart | 322 | `height: 190px` |
| Large chart | 323 | `height: 320px` |
| KPI grid min column | 273 | `minmax(196px, 1fr)` |
| 2-col grid min | 274 | `minmax(340px, 1fr)` |
| 3-col grid min | 275 | `minmax(260px, 1fr)` |
| Wide grid split | 276 | `2fr / 1fr` |
| Card radius | 14 | `--r: 10px` |
| Feed max height | 433 | `430px` |
| Modal max width | 460 | *(see `.modal-box`)* |

### Responsive breakpoints

| Line | Breakpoint | Effect |
| --: | :-- | :-- |
| 277 | `max-width: 1100px` | Wide grid collapses to one column |
| 543 | `max-width: 1024px` | Sidebar becomes a slide-over drawer; hamburger appears |
| 553 | `min-width: 1025px` | `.only-mobile` elements hidden |
| 555 | `print` | Print styles |
| 559 | `prefers-reduced-motion` | Animations disabled |

### Animations

| Name | Line | Used by |
| :-- | --: | :-- |
| `pulse` | 168 | Boot splash mark |
| `fade` | 264 | Page transitions, modal open |
| `slide-in` | 504 | Toast entry |
| `shimmer` | 512 | Loading skeletons |

All are disabled under `prefers-reduced-motion`.

## 8.5 Formatting — `ui.js`

Every number on screen passes through one of these. Change the function, change every occurrence.

| Function | Input | Output | Rule |
| :-- | :-- | :-- | :-- |
| `num(v, digits)` | 1234.5 | `1,235` | Locale-aware |
| `compact(v)` | 1234567 | `1.2M` | k / M / B above 10,000 |
| `usd(v)` | 0.000042 | `$4.2e-5` | **See below** |
| `ms(v)` | 1234 | `1.23s` | ms → s → m |
| `pct(v, digits)` | 0.9931 | `99.3%` | |
| `bytes(v)` | 1536 | `1.5 KB` | B/KB/MB/GB/TB |
| `ago(iso)` | timestamp | `3m ago` | `just now` under 10s |
| `clock(iso)` | timestamp | `14:32:07` | |
| `shortModel(id)` | `openai/gpt-4o` | `gpt-4o` | Strips the provider prefix |
| `esc(v)` | `<b>x` | `&lt;b&gt;x` | **HTML escaping** |

**The `usd()` ladder** (`ui.js:33-43`) deserves explanation — a single LLM call routinely costs a fraction of a cent, and rounding to `$0.00` would make the whole cost page useless:

```javascript
if (n === 0)        return '$0';
if (abs >= 1000)    return '$' + compact(n);      // $1.2k
if (abs >= 1)       return '$' + n.toFixed(2);    // $4.51
if (abs >= 0.01)    return '$' + n.toFixed(3);    // $0.045
if (abs >= 0.0001)  return '$' + n.toFixed(5);    // $0.00042
return '$' + n.toExponential(1);                  // $4.2e-5
```

**`esc()` is a security control, not a formatter.** Prompt previews are user-controlled text; without escaping, a prompt containing `<script>` would execute in the console. Every interpolation of external data goes through it. **If you add a new field to a table, wrap it in `UI.esc()`.**

### The delta chip

```javascript
function delta(value, { invert = false } = {}) {
  if (Math.abs(n) < 0.05) return '<span class="delta flat">no change</span>';
  const good = invert ? n < 0 : n > 0;
  const arrow = n > 0 ? '↑' : '↓';
  return `<span class="delta ${good ? 'up' : 'down'}">${arrow} ${Math.abs(n).toFixed(1)}%</span>`;
}
```

**`invert: true` is passed for cost and latency**, where a decrease is good. Without it, falling spend would render in red.

### The budget meter

```javascript
function meter(fraction, { warnAt = 0.75, dangerAt = 0.9 } = {}) { … }
```

Green below 75%, amber 75–90%, red above 90%.

## 8.6 Charts — `charts.js`

Chart.js, configured in one place. Five chart types:

| Function | Type | Used on |
| :-- | :-- | :-- |
| `Charts.spark(id, data, colorVar)` | Tiny sparkline | KPI tiles |
| `Charts.traffic(id, points, mode)` | Line/area, 4 modes | Overview |
| `Charts.donut(id, labels, values, opts)` | Doughnut | Tiers, models, savings |
| `Charts.bars(id, labels, values, opts)` | Bar (optionally horizontal) | Categories, confidence, similarity, latency |
| `Charts.spend(id, series)` | Dual line | Cost page |

**Charts read the CSS variables**, which is why changing `--c1` recolours the charts too:

```javascript
getComputedStyle(document.documentElement).getPropertyValue('--c1')
```

**`Charts.destroyAll()` is called at the start of every render.** Chart.js keeps a registry of live instances bound to canvas elements; not destroying them leaks memory and eventually produces charts drawn on top of each other. This is the single most common bug when adding a new chart — **if you add one, make sure it goes through the `Charts` module so `destroyAll` knows about it.**

## 8.7 Keyboard shortcuts — `app.js:520-540`

| Key | Action |
| :-- | :-- |
| `Ctrl`/`⌘` + `K` | Open command palette |
| `/` | Open command palette |
| `Esc` | Close palette, modal, sidebar |
| `R` | Refresh |
| `T` | Toggle theme |
| `A` | Toggle auto-refresh |
| `1`–`8` | Jump to page N |
| `↑` `↓` | Move palette selection |
| `Enter` | Run the selected command |

Guarded so they don't fire while typing:

```javascript
const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
if (typing) return;
```

## 8.8 The command palette

`COMMANDS` in `app.js:341-356` — built from three sources:

```javascript
const COMMANDS = [
  ...Object.entries(PAGES).map(([id, p]) => ({ label: p.title, group: 'Go to', run: () => navigate(id) })),
  { label: 'Refresh now',            group: 'Action', run: ACTIONS.refresh },
  { label: 'Toggle auto-refresh',    group: 'Action', run: ACTIONS['toggle-auto'] },
  { label: 'Toggle theme',           group: 'Action', run: ACTIONS['toggle-theme'] },
  { label: 'Retrain router model',   group: 'Action', run: ACTIONS['train-router'] },
  { label: 'Reload router model',    group: 'Action', run: ACTIONS['reload-router'] },
  { label: 'Sweep expired cache',    group: 'Action', run: ACTIONS['sweep-cache'] },
  { label: 'Persist vector index',   group: 'Action', run: ACTIONS['persist-index'] },
  { label: 'Reset circuit breakers', group: 'Action', run: ACTIONS['reset-breakers'] },
  { label: 'Export history as CSV',  group: 'Action', run: ACTIONS['export-csv'] },
  ...['1h','24h','7d','30d','all'].map(r => ({ label: `Range: ${r}`, group: 'Range', run: () => setRange(r) })),
];
```

Adding a command is one line — pages register themselves automatically.

## 8.9 Browser storage

| Key | Contents |
| :-- | :-- |
| `aegis.adminKey` | The admin API key (this browser only) |
| `aegis.prefs` | `{theme, range, autoRefresh, refreshSeconds}` |
| `aegis.apiBase` | Gateway URL, only when served from somewhere other than `/dashboard` |

**Every access is wrapped in try/catch** because private-browsing modes throw on `localStorage`:

```javascript
try { adminKey = localStorage.getItem(KEY_STORAGE) || ''; } catch { adminKey = ''; }
```

## 8.10 How the console finds the gateway

`api.js:16-20`:

```javascript
function baseUrl() {
  if (location.protocol === 'file:')            return 'http://localhost:8000';
  if (location.pathname.startsWith('/dashboard')) return location.origin;
  return localStorage.getItem('aegis.apiBase') || location.origin;
}
```

Served from `/dashboard` (the normal case) → same origin, no configuration. Opened as a local file → assume a local gateway. Hosted statically elsewhere → whatever you put in `aegis.apiBase`.

The admin key is attached to **every** request when present:

```javascript
if (adminKey) headers['X-API-Key'] = adminKey;
```

Default timeout is 20 seconds; the retrain call overrides it to 600 seconds because training takes minutes.

---
---

# Part 9 — Change recipes

"I want to change X." Here is exactly where.

## 9.1 Frontend

| I want to… | File | Where |
| :-- | :-- | :-- |
| Rename a page in the sidebar | `js/app.js` | `PAGES` map, lines 11–20 — **and** the matching `<span>` in `index.html` (lines 41–80) |
| Change a page's heading | `index.html` | The `<h2>` — see the table in Part 8.2 |
| Change a page's description | `index.html` | The `<p>` right after the `<h2>` |
| Change a card title | `index.html` | The `<h3>` in that `.card-head` |
| Change a card's grey sub-label | `index.html` | `<span class="sub">` in the same `.card-head` |
| Rename a table column | `js/pages.js` | The `label:` in that table's column array |
| Add a table column | `js/pages.js` | Add `{ label: 'X', render: r => UI.esc(r.field) }` — **always wrap external data in `UI.esc()`** |
| Change a KPI label or hint | `js/pages.js` | The `UI.kpi({...})` call on that page |
| Change a toast message | `js/app.js` | See the full table in Part 8.3 |
| Change toast duration | `js/app.js` | 4th argument, milliseconds |
| Change an empty-state message | `js/pages.js` | See the full table in Part 8.3 |
| Change an error banner | `js/pages.js` (Cost/Router) or `app/api/control.py` (Settings) | Part 8.3 |
| Change the "cannot reach gateway" screen | `js/app.js` | lines 369–381 |
| Change any colour | `css/style.css` | The `:root` block (line 8), **plus both dark blocks** (66, 95) |
| Change tier badge colours | `css/style.css` | lines 339–341 |
| Change chart colours | `css/style.css` | `--c1`…`--c8` — charts read these automatically |
| Change the sidebar width | `css/style.css` | `--sidebar-w`, line 15 |
| Change chart heights | `css/style.css` | `.chart`, `.chart.sm`, `.chart.lg`, lines 321–323 |
| Change the refresh interval | `js/app.js` | `state.refreshSeconds` (line 31), or via the Settings page |
| Add a keyboard shortcut | `js/app.js` | The `keydown` handler, ~line 520 |
| Add a command-palette entry | `js/app.js` | The `COMMANDS` array, ~line 341 |
| Change how money is displayed | `js/ui.js` | `usd()`, lines 33–43 |
| Change how durations are shown | `js/ui.js` | `ms()`, lines 45–51 |
| Add a Settings help tooltip | `js/pages.js` | `FIELD_HELP`, ~line 768 |
| Add a playground sample button | `index.html` | Copy a `data-sample` button, lines 285–288 — no JS change |

### Adding a whole new page

Four edits:

1. **`index.html`** — a nav button:
   ```html
   <button class="nav-item" data-page="myPage"><span>My Page</span></button>
   ```
2. **`index.html`** — the section:
   ```html
   <section id="page-myPage" class="page">
     <div class="page-head"><div><h2>My Page</h2><p>Description.</p></div></div>
     <div class="card"><div class="card-body" id="my-content"></div></div>
   </section>
   ```
3. **`js/pages.js`** — a render function, and export it from the returned object:
   ```javascript
   async function myPage(state) {
     const data = await API.overview(state.range);
     $('my-content').innerHTML = UI.statRows([['Requests', UI.num(data.kpis.total_requests)]]);
   }
   ```
4. **`js/app.js`** — register it:
   ```javascript
   myPage: { title: 'My Page', render: Pages.myPage },
   ```

Navigation, the URL hash, the command palette and the number shortcut all pick it up automatically.

## 9.2 Routing behaviour

| I want to… | Where | How |
| :-- | :-- | :-- |
| **Add a model** | `config/model_catalog.yaml` | Add an entry with `id`, `provider`, `requires`, `tiers`, prices. `POST /v1/router/reload`. No code change |
| Remove a model | same | Delete the entry, or unset its API key |
| Change a price | same | Edit `input_per_1m` / `output_per_1m` — **and update `price_checked`** |
| Change the savings baseline | same | `policy.baseline_model` |
| **Send more traffic to cheap models** | same | Raise `tier_thresholds.balanced` (0.32) and `.complex` (0.72) |
| **Send more traffic to good models** | same | Lower those thresholds |
| Make a task type route higher | same | Raise its `category_difficulty` value |
| Make length matter more | same | Raise `difficulty_weights.length` |
| Add a safety escalation | same | Append a regex to `safety_escalation_patterns` |
| Escalate more cautiously | same | Raise `min_confidence` (0.62) — more prompts consult the rule engine |
| Make the bandit explore more | `.env` | `ROUTER_BANDIT_ALPHA=0.6`, or the Settings page |
| Make routing deterministic | `.env` | `ROUTER_BANDIT_ENABLED=false` — the same reward function is evaluated without exploration |
| Turn off ML routing | `.env` | `ROUTER_ML_ENABLED=false` — falls back to keyword rules |
| Prioritise cost over quality | catalog | Reward weights: `w_cost: 1.5` |
| Force one model for everything | request | Header `X-AegisProxy-Model-Override: openai/gpt-4o` |
| Force the cheapest model always | `.env` | `TEST_MODE=true` |
| Change keyword-rule triggers | `config/routing_rules.yaml` | Only affects the fallback path |

### Adding a new category

Categories are trained, so this needs four steps:

1. Add the label to `CATEGORY_CLASSES` in [`app/ml/classifier.py`](app/ml/classifier.py)
2. Add a prior under `category_difficulty` in `config/model_catalog.yaml`
3. Add labelled examples with that category to `benchmarks/prompts_labeled.json`
4. Retrain: `python -m app.ml.train`

## 9.3 Cache behaviour

| I want to… | Setting | Effect |
| :-- | :-- | :-- |
| Fewer, safer cache hits | `SIMILARITY_THRESHOLD=0.95` | Stricter matching |
| More cache hits (riskier) | `SIMILARITY_THRESHOLD=0.88` | Looser matching |
| Cache for longer | `CACHE_TTL_SECONDS=604800` | 7 days |
| Turn off auto-tuning | `ADAPTIVE_THRESHOLD_ENABLED=false` | Threshold stays fixed |
| Force HNSW immediately | `VECTOR_INDEX_KIND=hnsw` | Skip the flat phase |
| Never use HNSW | `VECTOR_INDEX_KIND=flat` | Always exact |
| Sweep expired entries more often | `CACHE_SWEEP_INTERVAL_SECONDS=60` | |
| Better HNSW recall | `VECTOR_HNSW_EF_SEARCH=128` | Slower, more accurate |
| Clear everything | Console → Cache → **Flush all** | Or `DELETE /v1/cache` |

## 9.4 Cost and governance

| I want to… | How |
| :-- | :-- |
| Cap a tenant's daily spend | Console → Cost & Budgets → **+ New tenant**, set Daily budget |
| Cap everyone by default | `.env`: `DEFAULT_DAILY_BUDGET_USD=50` |
| Limit request rate | `.env`: `DEFAULT_RPM_LIMIT=60` |
| Limit token rate | `.env`: `DEFAULT_TPM_LIMIT=100000` |
| Warn before blocking | Already: an 80% warning fires automatically |
| Stop blocking on budget | `.env`: `BUDGET_ENFORCEMENT=false` |
| Issue an API key | Console → **+ New tenant** — the plaintext shows **once** |
| Require keys on `/v1` | `.env`: `REQUIRE_AUTH=true` |
| Lock the console | `.env`: `ADMIN_API_KEY=<something long and random>` |
| Stop storing prompt text | `.env`: `STORE_PROMPT_PREVIEWS=false` |
| Disable redaction (not advised) | `.env`: `REDACT_PII=false` |

## 9.5 Compression

| I want to… | Setting |
| :-- | :-- |
| Compress sooner | `COMPRESS_THRESHOLD=1000` |
| Never compress | `COMPRESS_THRESHOLD=999999` |
| Keep more turns verbatim | `COMPRESS_KEEP_RECENT=8` |
| Use a different summariser | `COMPRESS_SUMMARY_MODEL=gpt-4o-mini` |
| Skip it for one request | Header `X-AegisProxy-No-Compress: true` |
| Check whether it pays | `docker compose exec app python -m benchmarks.compression` |

## 9.6 Operations

```bash
# Start
docker compose up --build

# Watch logs
docker compose logs -f app

# Run the tests
docker compose run --rm app python -m pytest tests/ -q

# Retrain the router
docker compose exec app python -m app.ml.train --with-feedback

# Reload the artifact without a restart
curl -X POST localhost:8000/v1/router/reload

# See a routing decision without spending anything
curl -s localhost:8000/v1/router/explain -H 'Content-Type: application/json' \
  -d '{"prompt":"Debug this deadlock"}' | python -m json.tool

# Fill the dashboard with demo data
docker compose exec app python -m scripts.seed_demo --days 7 --requests 1200
docker compose exec app python -m scripts.seed_demo --purge

# Export history
curl -s "localhost:8000/v1/history.csv?limit=5000" -H "X-API-Key: $ADMIN_API_KEY" > history.csv

# Check schema version
curl -s localhost:8000/v1/control/status | python -m json.tool

# Stop, keeping data
docker compose down

# Stop, deleting ALL data
docker compose down -v
```

## 9.7 Adding a new provider

Say Cohere. Four steps, and only one touches the catalog:

1. Add the key to `.env`: `COHERE_API_KEY=...` (the field already exists in `config.py`)
2. Add entries to `config/model_catalog.yaml`:
   ```yaml
   - id: cohere/command-r-plus
     display_name: Command R+
     provider: cohere
     requires: cohere_api_key
     tiers: [balanced, complex]
     input_per_1m: 2.50
     output_per_1m: 10.00
     price_checked: "2026-09-03"
     price_source: cohere.com/pricing
     context_window: 128000
     quality: 0.85
     typical_latency_ms: 1800
   ```
3. Restart, or `POST /v1/router/reload`
4. Confirm it appears as **available** in Router IQ → Model catalog

The router now considers it, LiteLLM registers it for failover, and `key_by_provider` in `app/proxy.py` already maps `"cohere"`. **No code change.**

---
---

# Part 10 — Honest limitations

Every one of these is real, and each is stated in the product itself (dashboard, docs, or a startup log line) rather than only here.

## 10.1 The benchmark is easy, and the accuracy number reflects that

`benchmarks/prompts_labeled.json` — 1,000 prompts — has these **measured** properties:

- **Median 7 words. Maximum 13.** Nothing longer.
- **Zero multi-line, multi-turn, or multi-part prompts.** No code blocks, no pasted stack traces, no conversations.
- **46% of the set shares one of just 20 three-word prefixes** — `"Debug why my"` (×61), `"What is the"` (×53), `"Implement a simple"` (×42).
- Perfectly balanced by construction: 500/500 labels, 125 per category.

So **99.3% means "the model separates these templates almost perfectly."** It is not evidence of 99.3% accuracy on real traffic. The keyword baseline reaching 93.4% on the same data corroborates how separable it is.

**Two concrete consequences:**

1. **The lift (+5.9 points) is the meaningful figure.** Both policies saw the same easy data, so the comparison is fair even though the level is inflated. That is why the README badge says *lift*, not *accuracy*.
2. **Several structural features are untrained in practice.** `log_tokens_est`, `has_system_msg`, `assistant_turn_ratio`, `code_fence_blocks`, and the difficulty score's length term (which saturates at 3,000 tokens) **never saw a prompt above 13 words**. On long or multi-turn traffic the router is extrapolating, and the **confidence gate — not the classifier — is what keeps that safe.**

**The fix is available to you:** the history database exists for exactly this. Label real requests through `POST /v1/feedback`, then `python -m app.ml.train --with-feedback`. The trainer re-scores the rule baseline every run, so the lift stays honest as the data improves.

## 10.2 Single replica

Redis-backed state (payloads, rate limits) is shared. **The vector index and the SQLite metadata are per-process.**

Running several replicas against one volume is *safe but degraded*: the pointer table self-heals when a replica meets a vector it doesn't hold, but each replica keeps its own cache index, so the hit rate falls and the indexes churn against each other.

Rather than let that be discovered as a mysterious performance drop, `register_replica()` **detects it and says so** — in the startup logs, with the impact and the guidance, and under `deployment` in `/v1/analytics/health`.

**To actually scale out**, three things would need replacing:

| Component | Replace with |
| :-- | :-- |
| FAISS in-process index | Qdrant / Weaviate / pgvector — a shared vector service |
| SQLite | PostgreSQL |
| In-process bandit state | Redis-backed shared state, or a single decision service |

That is a genuine re-architecture, not a config flag. Documenting it honestly was chosen over shipping a half-distributed cache that appears to work.

## 10.3 One price is unverified

`groq/llama-3.3-70b-versatile` is marked `price_checked: unverified`. Groq no longer publishes a per-token rate for it — the model is listed as enterprise / "Contact Sales". The figures in the catalog are a retained estimate.

**Every cost and saving involving Groq is therefore indicative.** The console flags it in three places (Part 8.3). Substitute your contracted rate.

More broadly: **all list prices should be verified for your own account.** Enterprise agreements, regional rates and promotional pricing all differ.

## 10.4 The tier distribution is a projection

The **52% simple / 24% balanced / 24% complex** split and the **~46% projected saving** come from running the router over a 250-prompt sample and pricing the result at list prices. It is a projection on short prompts, **not realised spend.** Your traffic has different length characteristics and will produce a different mix. The Cost & Budgets page reports what actually happened.

## 10.5 The bandit has minimal real training

It works — the algorithm is correct and tested — but with a fresh deployment its arm estimates rest on very few observations. It needs real traffic to become genuinely useful. Warm-start helps across restarts; it does not manufacture data that was never collected.

## 10.6 Compression is measured, but on a small sample

`benchmarks/compression.py` reports **67% median token reduction, net positive at ~2.1× return.** That is measured, not assumed — but on the bundled test conversations, not on your traffic. Run it against your own data before relying on the number.

There's a lesson embedded in the benchmark's own history: the first version priced the summariser at the *baseline* model's rate and concluded compression was unprofitable. Pricing each side at its own model's rate reversed the conclusion. Cost benchmarks are easy to get backwards.

## 10.7 Streaming skips the cache and the compressor

Streamed requests are routed and fully instrumented, but they bypass compression and cache lookup. Adding streaming cache support would require buffering the whole response before returning it, which defeats the purpose of streaming.

## 10.8 Two text flattenings can populate one index

Explained in Part 3.5. Not a correctness bug, self-corrects as entries expire, but worth knowing before investigating a hit-rate change after toggling `ROUTER_ML_ENABLED`.

## 10.9 Runtime config changes don't survive a restart

`PATCH /v1/config` and the Settings page mutate the live settings object. **They do not write to `.env`.** The page says so. Permanent changes go in the environment.

## 10.10 No cost attribution for the compression call itself

The summarisation call's own cost is measured by the benchmark but is not attributed per-request in the history table. The `tokens_saved` column records the benefit; the summariser's own spend lands in the general model economics rather than against the request that triggered it.

---
---

# Part 11 — Glossary

**ANN (Approximate Nearest Neighbour)** — Finding *nearly* the closest vectors, much faster than checking every one. HNSW is an ANN algorithm.

**API** — A set of agreed questions a server will answer, and the exact shape they must take.

**AdamW** — An optimisation algorithm. Adam with *decoupled* weight decay, so regularisation isn't rescaled by the adaptive step sizes.

**Bandit (multi-armed)** — A decision problem: repeatedly choose among options with unknown payouts, balancing exploiting the best-known option against exploring alternatives.

**Baseline (cost)** — What a request *would* have cost with no routing and no cache. Here, priced at `gpt-4o`.

**Calibration** — Making a model's stated confidence match its actual accuracy. Measured by ECE.

**Circuit breaker** — A component that stops sending traffic to a failing service and periodically probes whether it has recovered.

**Container** — A running instance of a Docker image.

**Contextual bandit** — A bandit that sees side information before each choice, so the best option can depend on the situation.

**Cosine similarity** — The similarity of two vectors' directions, from −1 (opposite) to 1 (identical). For normalised vectors it's the dot product.

**Deserialisation** — Turning text (e.g. JSON) back into a program's data structures.

**Difficulty score** — This project's continuous [0,1] measure blending P(complex), category prior, length and reasoning markers into a tier.

**ECE (Expected Calibration Error)** — Average gap between stated confidence and actual accuracy across bins. Here: 0.0058.

**Embedding** — A list of numbers representing meaning, such that similar meanings are close together. Here, 384 numbers.

**Endpoint** — One specific URL an API answers on.

**Escalation** — Routing a request to a *more* capable tier than the score alone suggested, because of low confidence or a safety pattern.

**FAISS** — Facebook AI Similarity Search. The vector index library.

**Fallback chain** — An ordered list of backup models tried when the primary fails.

**FastAPI** — The Python web framework used here.

**Feature** — One input number to a model. This project uses 384 embedding features + 32 structural features.

**HNSW** — Hierarchical Navigable Small World. A graph-based ANN index.

**HTTP** — The protocol browsers and APIs speak.

**Image (Docker)** — A sealed package containing a program and everything it needs.

**Inference** — Running a trained model to get a prediction (as opposed to training it).

**JSON** — A text format for representing structured data. Six value types, nested.

**Johnson-Lindenstrauss lemma** — The result that a random linear projection into a much lower dimension preserves pairwise distances well.

**kNN** — k-Nearest Neighbours. Finding the k closest examples.

**Label smoothing** — Training toward 99%/1% instead of 100%/0%, to prevent overconfidence.

**Latency** — How long something takes. p50/p95/p99 are the 50th/95th/99th percentiles.

**LinUCB** — Linear Upper Confidence Bound. The contextual bandit algorithm used here (Li et al., 2010).

**LiteLLM** — The library abstracting 100+ LLM providers behind one interface.

**LLM** — Large Language Model. GPT, Claude, Gemini.

**Logit** — A model's raw output before the softmax converts it to probabilities.

**Luhn check** — The checksum every real credit-card number satisfies. Used to avoid redacting order numbers as cards.

**Middleware** — Software sitting between two systems, doing something useful in transit.

**MiniLM** — The small, fast sentence-embedding model used here.

**Migration** — A versioned, recorded change to a database schema.

**NumPy** — Python's fast numerical array library.

**Pointer database** — This project's registry mapping a cache key to its vector ID and payload.

**Port** — A numbered door on a computer. AegisProxy uses 8000; Redis uses 6379.

**Prometheus** — A metrics system. `/metrics` exposes data in its format.

**Proxy** — A server that forwards requests to another server, doing something in the middle.

**Pydantic** — The Python validation library. Types become validation.

**Rate limiting** — Capping how many requests a client may make per time window.

**Redis** — An in-memory key-value store. Holds cached payloads and rate-limit buckets here.

**Ridge regression** — Linear regression with an L2 penalty, which keeps the solution stable. LinUCB uses one per arm.

**Serialisation** — Turning a program's data structures into text (e.g. JSON) for transmission.

**Sherman-Morrison** — An identity giving the inverse of a rank-1-updated matrix directly. Makes LinUCB updates O(d²) instead of O(d³).

**Softmax** — A function turning arbitrary numbers into probabilities that sum to 1.

**SQLite** — A complete SQL database in a single file, no server.

**SSE (Server-Sent Events)** — The `data: …\n\n` streaming format LLM providers use.

**Structured logging** — Logs as key-value data instead of sentences.

**Temperature scaling** — Dividing logits by a single fitted scalar to calibrate confidence (Guo et al., 2017).

**Tenant** — One customer/workspace, with its own key, budget and limits.

**Tier** — This project's three capability levels: simple, balanced, complex.

**Token** — A chunk of text, roughly ¾ of a word. What LLMs are billed by.

**Tombstone** — Marking a record deleted without physically removing it, to be cleaned up later in bulk. Used for HNSW deletes.

**TPM / RPM** — Tokens per minute / requests per minute.

**TTL (Time To Live)** — How long a cached item stays valid.

**UUID** — A 128-bit identifier that is unique in practice without coordination.

**Vector** — An ordered list of numbers. An embedding is a vector.

**WAL (Write-Ahead Logging)** — A SQLite mode where readers don't block writers.

---
---

## Where to go next

| You want to… | Read |
| :-- | :-- |
| Understand routing in more depth | [`docs/ROUTING.md`](docs/ROUTING.md) |
| See the component diagram | [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| Look up an endpoint | [`docs/API.md`](docs/API.md) |
| Look up a setting | [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) and [`.env.example`](.env.example) |
| Deploy it | [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) |
| Fix something broken | [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) |
| Understand why a decision was made | [`DECISIONS.md`](DECISIONS.md) |
| See what changed between versions | [`CHANGELOG.md`](CHANGELOG.md) |

**And the fastest way to build intuition:** open the console at `/dashboard`, go to **Router IQ**, and paste prompts into the routing playground. It calls no provider and bills nothing, and it shows you the probabilities, the difficulty terms, the structural features that moved the decision, and the nearest labelled training prompts — for any text you type.

---

*This document describes AegisProxy v2.0.0 as of 2026-09-03. Line numbers refer to the state of the code at that commit; if a file has been edited since, search for the quoted text rather than trusting the line number.*


---
---

# AegisProxy — Backend Line Reference

**The companion to `ZERO_TO_HERO.md`. That document explains the *ideas* and covers the frontend exhaustively. This one walks the backend file by file, block by block, anchored to line numbers.**

---

## How to read this

**Scope.** Everything that is not `docs/dashboard/` — all Python, all YAML, all infrastructure, all tests, all benchmarks. The frontend is deliberately excluded; it is fully covered in `ZERO_TO_HERO.md` Part 8.

**What "every line" means here.** A literal one-line-per-line transcript would be 40,000 lines of `import os` → *"imports the os module"*, which is noise, not documentation. Instead:

- **Every** function, class, constant, dataclass field, SQL statement, regex, Lua script, and configuration key is documented.
- **Every** line that does something non-obvious gets its own explanation, quoted verbatim.
- Line ranges are given so you can open the file and land on the right place.
- Import blocks and boilerplate are summarised once per file, not line by line.

**Conventions.**

| Marker | Meaning |
| :-- | :-- |
| `file.py:123` | Exact line |
| `file.py:100-140` | A block |
| ⚠️ | A trap, a past bug, or something that will bite you |
| 🔑 | Load-bearing — changing it breaks something non-local |
| 📌 | A finding from this pass — see the Findings appendix |

**Verified against the working tree on 2026-09-03.** If a file has been edited since, search for the quoted text rather than trusting the line number.

---

## Contents

| § | File(s) | Lines |
| :-- | :-- | --: |
| [1](#1-appconfigpy) | `app/config.py` | 145 |
| [2](#2-appmodelspy) | `app/models.py` | 134 |
| [3](#3-appmiddlewarepy) | `app/middleware.py` | 70 |
| [4](#4-appmainpy) | `app/main.py` | 1003 |
| [5](#5-approuterpy) | `app/router.py` | 251 |
| [6](#6-appml_routerpy) | `app/ml_router.py` | 716 |
| [7](#7-appcatalogpy) | `app/catalog.py` | 398 |
| [8](#8-appml--the-machine-learning-package) | `app/ml/*.py` | 1481 |
| [9](#9-the-cache-subsystem) | `embedder`, `cache`, `vector_store`, `compressor`, `adaptive` | 1287 |
| [10](#10-the-storage-subsystem) | `storage`, `migrations`, `telemetry`, `costs` | 1848 |
| [11](#11-the-gateway-subsystem) | `proxy`, `governance`, `security`, `metrics` | 1454 |
| [12](#12-appapi) | `analytics`, `control`, `admin` | 1314 |
| [13](#13-config) | `config/*.yaml` | 448 |
| [14](#14-tests) | `tests/*` | ~4000 |
| [15](#15-benchmarks--scripts) | `benchmarks/*`, `scripts/*` | ~1000 |
| [16](#16-infrastructure) | Dockerfile, compose, CI, dotfiles | ~600 |
| [A](#appendix-a--findings-from-this-pass) | **Findings from this pass** | |
| [B](#appendix-b--call-graph) | Call graph | |
| [C](#appendix-c--every-function-index) | Function index | |

---
---

# 1. `app/config.py`

**145 lines. One class. Every setting in the project.**

## 1.1 Imports — lines 1-6

```python
"""Pydantic Settings configuration loaded from environment / .env file."""
from functools import lru_cache
from pydantic_settings import BaseSettings
```

Only two imports. `lru_cache` makes `get_settings()` read the `.env` file once per process; `BaseSettings` is the pydantic-settings base that maps class fields to environment variables automatically.

## 1.2 `class Settings(BaseSettings)` — line 9

🔑 **Every field name maps to an uppercase environment variable of the same name.** `similarity_threshold` ← `SIMILARITY_THRESHOLD`. The type annotation drives the conversion: a field typed `float` receives `"0.92"` from the environment and gets a Python float. A value that will not convert raises at startup, not at first use.

### Provider credentials — lines 18-24

```python
openai_api_key: str = ""
anthropic_api_key: str = ""
gemini_api_key: str = ""
groq_api_key: str = ""
mistral_api_key: str = ""
cohere_api_key: str = ""
xai_api_key: str = ""
```

🔑 These names are referenced by string from two other places, so **renaming one breaks both silently**:

1. `config/model_catalog.yaml` — each model's `requires:` field names one of these. `catalog.py:282` does `getattr(settings, spec.requires, "")`.
2. `app/proxy.py` — the `key_by_provider` dict maps a provider name to the setting.

An empty string means "not configured", which removes every model requiring it from the router's candidate list.

### Ollama — line 26

```python
ollama_base_url: str = "http://localhost:11434"
```

⚠️ The default value is itself meaningful. `catalog.py:281` treats *exactly this string* as "not enabled":

```python
if spec.requires == "ollama_enabled":
    return settings.ollama_base_url not in ("", "http://localhost:11434")
```

A default localhost address nobody is running must never silently become a routing target.

### Rule-router model tiers — lines 28-29

```python
simple_model: str = "gpt-3.5-turbo"
complex_model: str = "gpt-4o"
```

Used only by the keyword fallback router (`ModelRouter`) and by `IntelligentRouter._legacy_model()` when the catalog yields no candidates at all.

### Redis — lines 31-37

```python
redis_url: str = "redis://localhost:6379"       # AegisProxy's own cache
redis_host: str = "localhost"                    # LiteLLM's built-in cache
redis_port: int = 6379
redis_password: str = ""
enable_cache: bool = False                       # LiteLLM response cache
```

📌 **Two Redis configurations for two different consumers.** `redis_url` is what `app/main.py:174` passes to `Redis.from_url()` for the semantic cache. The discrete host/port/password triple is what `proxy.py:_enable_cache()` passes to LiteLLM's own `Cache`. They can point at the same server and normally do — `docker-compose.yml` sets all of them.

`enable_cache` defaults to **False**: LiteLLM's exact-match cache is redundant with AegisProxy's own exact-match branch, and enabling both means two Redis round-trips for the same answer.

### Semantic cache — lines 39-43

```python
similarity_threshold: float = 0.92
cache_ttl_seconds: int = 86400        # 24 hours
cache_max_entries: int = 50000
cache_sweep_interval_seconds: int = 300
```

📌 `cache_max_entries` is **declared but never read** anywhere in the codebase. Eviction is TTL-driven (`expired_pointers()` + the sweep loop), not count-driven. Either wire it up or delete it — a setting that looks like a cap and isn't is worse than no setting.

### Vector index — lines 44-49

```python
vector_index_kind: str = "auto"       # flat | hnsw | auto
vector_hnsw_threshold: int = 50000
vector_hnsw_m: int = 32
vector_hnsw_ef_search: int = 64
```

All four are passed straight to `VectorStore.__init__` at `main.py:164-171`. `vector_hnsw_m` also determines `efConstruction = m * 2` inside `_build_index`.

### Compression — lines 51-55

```python
compress_threshold: int = 2000      # tokens
compress_keep_recent: int = 4       # turns kept verbatim
compress_min_turns: int = 6         # below this, never compress
compress_summary_model: str = "gpt-3.5-turbo"
```

Both `compress_threshold` **and** `compress_min_turns` must be exceeded — see `compressor.py:74-80`.

### Routing paths — lines 57-59

```python
preferred_provider: str = "openai"
model_catalog_path: str = "config/model_catalog.yaml"
routing_rules_path: str = "config/routing_rules.yaml"
```

⚠️ Both paths are **relative to the process working directory**, not to the module. In the container the WORKDIR is `/app`, so they resolve. Running `python -m app.main` from anywhere else will not find them, and the catalog logs `catalog.not_found` and continues with zero models.

### ML router — lines 61-66

```python
router_ml_enabled: bool = True
router_model_path: str = "./data/models/router.npz"
router_metrics_path: str = "./data/models/router_metrics.json"
router_long_context_tokens: int = 4000
router_log_decisions: bool = True
```

⚠️ The defaults point at `./data/models/`, but the `Dockerfile` **overrides both paths** via ENV to `/app/models/` — outside the `/app/data` volume, because a named volume would shadow anything the image baked in underneath it. If you change these defaults, change the Dockerfile ENV too.

`router_log_decisions` gates the write to `router_events` in `ml_router.py:_finish()`. Turning it off disables bandit warm-start's exact replay path, because that table is where the context vectors live.

### Bandit — lines 68-75

```python
router_bandit_enabled: bool = True
router_bandit_path: str = "./data/models/bandit.npz"
router_bandit_alpha: float = 0.35
router_bandit_save_every: int = 25
router_bandit_warm_start: bool = True
```

`router_bandit_save_every` is a counter, not a timer: `observe()` increments `_updates_since_save` and persists on every 25th observation. The maintenance loop also saves every sweep interval, so the two together bound how much learning a hard kill can lose.

### Logging, storage, retention — lines 77-84

```python
log_level: str = "INFO"
log_json: bool = True
sqlite_db_path: str = "./data/telemetry.db"
faiss_index_path: str = "./data/faiss.index"
history_retention_days: int = 90
openai_base_url: str = "https://api.openai.com/v1"
```

📌 `history_retention_days` is **surfaced in `/v1/config` and shown in the console** but nothing enforces it automatically. `storage.purge_history(older_than_days)` exists and `DELETE /v1/history?older_than_days=90` calls it, but no scheduled job does. Retention is manual today.

⚠️ `sqlite_db_path` is named `telemetry.db` for historical reasons — it now holds the history DB, the pointer DB, tenants, the bandit ledger and provider health, not just telemetry.

`openai_base_url` matters more than it looks: `proxy.py:_build_model_list` only passes an `api_base` to LiteLLM when this differs from the OpenAI default. That is what makes the stub-provider integration tests possible.

### Adaptive threshold — lines 86-91

```python
adaptive_threshold_enabled: bool = True
adaptive_threshold_window: int = 100          # last N telemetry rows
adaptive_threshold_min: float = 0.70
adaptive_threshold_max: float = 0.98
adaptive_threshold_interval_seconds: int = 900
```

### Test mode — line 93

```python
test_mode: bool = False
```

When true, `ml_router._decide()` overrides whatever was chosen with `min(candidates, key=lambda s: s.input_per_1m + s.output_per_1m)` — the cheapest available model — and stamps `source = "test_mode"`. A smoke test can never bill a frontier request.

### Security — lines 95-108

```python
admin_api_key: str = ""
require_auth: bool = False
redact_pii: bool = True
store_prompt_previews: bool = True
dashboard_enabled: bool = True
dashboard_public: bool = False
cors_allow_origins: str = "*"
```

🔑 `admin_api_key` empty is the single flag that makes the entire control plane and all observability open. It is the default, and `/v1/control/status` reports it as a warning.

📌 `dashboard_enabled` is **declared but never read**. The dashboard mount at `main.py:278` is conditional on the *directory existing*, not on this flag. Either wire it into the mount or remove it.

`cors_allow_origins` is a comma-separated string, converted to a list by the `cors_origins` property at line 133.

### Governance — lines 110-116

```python
default_rpm_limit: int = 0            # 0 = unlimited
default_tpm_limit: int = 0
default_daily_budget_usd: float = 0.0
default_monthly_budget_usd: float = 0.0
budget_enforcement: bool = True
```

**Zero means unlimited** throughout — `RateLimiter.check()` short-circuits on `limit_per_minute <= 0`, and `BudgetGuard.status()` returns early when both limits are 0.

### Circuit breaker — lines 118-122

```python
breaker_enabled: bool = True
breaker_failure_threshold: int = 5      # consecutive failures to open
breaker_reset_seconds: int = 60         # open → half-open
breaker_half_open_probes: int = 2       # probes allowed while half-open
```

### Observability — lines 124-127

```python
metrics_enabled: bool = True
enable_otel: bool = False
otel_endpoint: str = "http://localhost:4317"
```

### `model_config` — line 129

```python
model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}
```

🔑 `"extra": "ignore"` means an unknown variable in `.env` is silently discarded rather than raising. That is deliberate — `.env` is shared with Docker Compose, which has its own variables — but it also means **a typo'd setting name fails silently**. If a setting "isn't working", check the spelling against this file first.

## 1.3 Compatibility properties — lines 131-146

```python
@property
def context_compression_threshold_tokens(self) -> int: return self.compress_threshold
@property
def compression_min_turns(self) -> int: return self.compress_min_turns
@property
def compression_recent_turns_to_keep(self) -> int: return self.compress_keep_recent
```

Aliases kept so older code and tests that used the long names still work.

```python
@property
def cors_origins(self) -> list[str]:
    raw = (self.cors_allow_origins or "*").strip()
    if raw == "*":
        return ["*"]
    return [origin.strip() for origin in raw.split(",") if origin.strip()]
```

Splits the comma-separated string, trims whitespace, drops empties. `"*"` passes through as the single-element wildcard list FastAPI expects.

## 1.4 `get_settings()` — lines 149-152

```python
@lru_cache
def get_settings() -> Settings:
    return Settings()
```

🔑 **The whole application shares one `Settings` instance.** Three consequences:

1. The `.env` file is read exactly once.
2. `PATCH /v1/config` mutates *this object*, so changes take effect everywhere immediately — and vanish on restart.
3. Tests that change environment variables must call `get_settings.cache_clear()` or they will get the stale object. `tests/test_telemetry.py:111` does exactly this.

---
---

# 2. `app/models.py`

**134 lines. The OpenAI wire contract, as Pydantic classes.**

## 2.1 `ChatMessage` — lines 13-20

```python
class ChatMessage(BaseModel):
    role: str
    content: str | None = None
    name: str | None = None
    tool_calls: list[Any] | None = None
    tool_call_id: str | None = None
```

`content` is optional because an assistant message that only calls a tool has no text. `role` is a plain `str`, not an enum — deliberately permissive, so a provider-specific role does not get rejected at the door.

## 2.2 `ChatCompletionRequest` — lines 23-42

🔑 **This class is the entire input validation layer.** `main.py:444` declares `body: ChatCompletionRequest` and FastAPI does the rest: parse the JSON, check every field, return 422 with a precise error if anything is wrong.

```python
model: str                                  # required
messages: list[ChatMessage]                 # required
temperature: float | None = None
top_p: float | None = None
n: int | None = None
stream: bool = False
stop: str | list[str] | None = None
max_tokens: int | None = None
presence_penalty: float | None = None
frequency_penalty: float | None = None
user: str | None = None

model_config = {"extra": "allow"}
```

🔑 `"extra": "allow"` is load-bearing. Any OpenAI field not listed here — `seed`, `response_format`, `logit_bias`, `tools`, `tool_choice`, `logprobs` — is **kept on the object and forwarded to the provider untouched** by `request.model_dump(exclude_none=True)` in `proxy.py`. Without it, this gateway would silently strip features from every request.

⚠️ `stream: bool = False` — note the default. `main.py:532` branches on it, and a missing `stream` field means non-streaming, which is what OpenAI's own default is.

⚠️ `main.py:719` reads `getattr(body, "tools", None)` — the `tools` field only exists because of `extra: allow`, which is why it must be read defensively.

## 2.3 Response models — lines 45-119

`UsageInfo`, `ChoiceMessage`, `Choice`, `ChatCompletionResponse`, `DeltaContent`, `StreamChoice`, `ChatCompletionChunk`.

📌 **These are declared but not used to validate responses.** The handler returns `JSONResponse(content=response_data)` with the raw dict LiteLLM produced. They exist as documentation of the shape and for tests. That is a defensible choice — re-validating a provider's response would reject a valid response the moment a provider adds a field — but it is worth knowing that nothing enforces them at runtime.

Every one carries `model_config = {"extra": "allow"}` for the same forward-compatibility reason.

## 2.4 `HealthResponse` — lines 125-129

```python
class HealthResponse(BaseModel):
    status: str = "ok"
    version: str = "1.0.0"
```

⚠️ The default `version` here says `"1.0.0"`, but `main.py:313` always passes `version=APP_VERSION` (`"2.0.0"`), so the default is never seen. Still, a stale default in a health response is exactly the kind of thing that ends up in a monitoring dashboard — worth correcting.

---
---

# 3. `app/middleware.py`

**70 lines. Runs on every request, before and after the handler.**

## 3.1 Why it exists — lines 1-14

The docstring records the bug that shaped it: the request ID used to be generated *after* the handler ran, so nothing downstream could reference the ID the client was ultimately given.

## 3.2 `REQUEST_ID_HEADER` — line 26

```python
REQUEST_ID_HEADER = "X-Request-ID"
```

## 3.3 `TelemetryMiddleware.dispatch()` — lines 29-70

```python
incoming = request.headers.get(REQUEST_ID_HEADER)
request_id = incoming if incoming and len(incoming) <= 128 else str(uuid.uuid4())
request.state.request_id = request_id
```

🔑 A caller-supplied ID is honoured so a trace can span several services — **but bounded at 128 characters**, because it is echoed back in a response header and written to the database. An unbounded caller-controlled string in a header is a header-injection and storage-bloat vector.

```python
instrumented = request.url.path.startswith("/v1/chat")
start = time.monotonic()
```

⚠️ `time.monotonic()`, not `time.time()`. A monotonic clock cannot go backwards when NTP adjusts the system clock, so a latency measurement can never be negative.

```python
response = await call_next(request)

latency_ms = (time.monotonic() - start) * 1000
response.headers[REQUEST_ID_HEADER] = request_id
response.headers["X-Response-Time-Ms"] = f"{latency_ms:.1f}"

if not instrumented:
    return response
```

**Every** response gets the ID and timing headers; only `/v1/chat/*` gets a telemetry row.

```python
telemetry.write_record({
    "request_id": request_id,
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "model_requested": getattr(state, "model_requested", None),
    ...
})
```

⚠️ Every field is read with `getattr(state, ..., default)` because the handler may have returned early — a 401, a 429, a 402 — without ever setting them. This is the legacy `telemetry` table; the rich `history` row is written by the handler itself in `_record()`.

📌 **Two writers, one request.** `TelemetryMiddleware` writes `telemetry`; `main._record()` writes `history`; `proxy._litellm_success_callback` writes `request_log`. All three describe the same request from different vantage points, and they can disagree — for example `telemetry.estimated_cost_usd` is recomputed here from `request.state` rather than reusing the cost the handler already calculated. Worth consolidating.

---
---

# 4. `app/main.py`

**1003 lines. The application, the pipeline, and the lifecycle.**

## 4.1 Module docstring — lines 1-13

An ASCII summary of the pipeline. Accurate; it is the map for the rest of the file.

## 4.2 Imports — lines 15-57

Standard library (`asyncio`, `contextlib`, `json`, `logging`, `os`, `socket`, `sys`, `time`, `uuid`), FastAPI, Redis, then **every internal module**. `main.py` is the composition root — the only place that knows about all the others.

## 4.3 `APP_VERSION` — line 59

```python
APP_VERSION = "2.0.0"
```

🔑 Referenced by `/health`, `/ready`, `/`, the FastAPI app metadata, and the console's version badge. Also duplicated in `docker-compose.yml` as the image tag `aegisproxy:2.0.0` — **two places to bump.**

## 4.4 `_configure_logging()` — lines 62-84

```python
logging.basicConfig(format="%(message)s", stream=sys.stdout,
                    level=getattr(logging, settings.log_level.upper(), logging.INFO))
```

`format="%(message)s"` strips stdlib formatting entirely — structlog owns the output shape. `getattr(logging, ..., logging.INFO)` means an invalid `LOG_LEVEL` falls back to INFO rather than crashing.

```python
processors = [
    structlog.contextvars.merge_contextvars,
    structlog.processors.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    structlog.processors.StackInfoRenderer(),
]
processors.append(structlog.processors.JSONRenderer() if settings.log_json
                  else structlog.dev.ConsoleRenderer())
```

Order matters — processors run in sequence, and the renderer must be last. `cache_logger_on_first_use=True` at line 83 is a performance flag: bound loggers are cached rather than rebuilt per call.

## 4.5 `_maintenance_loop()` — lines 92-128

🔑 One task, not three timers, "so the intervals stay coordinated and shutdown has a single thing to cancel."

```python
while True:
    try:
        await asyncio.sleep(settings.cache_sweep_interval_seconds)
        tick += 1
```

⚠️ **Sleeps first, then works.** Nothing runs at startup — the first sweep is 300 seconds in. That is intentional (startup is busy enough) but means a container that restarts every 4 minutes never sweeps.

```python
swept = await application.state.cache.sweep()
if swept["pointers_removed"]:
    registry.inc("aegisproxy_cache_swept_total", swept["pointers_removed"])

application.state.vector_store.persist()
```

`persist()` compacts before writing, so tombstoned HNSW vectors never reach disk.

```python
if settings.adaptive_threshold_enabled and (
    tick * settings.cache_sweep_interval_seconds
    >= settings.adaptive_threshold_interval_seconds
):
    tick = 0
    result = application.state.threshold_manager.evaluate(settings)
    registry.gauge("aegisproxy_similarity_threshold", result["threshold"])
```

Threshold tuning runs on a multiple of the sweep interval rather than its own timer — with the defaults (300s sweep, 900s tuning) that is every third sweep.

```python
with contextlib.suppress(Exception):
    application.state.router.bandit.save(settings.router_bandit_path)
```

```python
except asyncio.CancelledError:
    raise
except Exception as exc:
    logger.warning("maintenance.iteration_failed", error=str(exc))
```

🔑 `CancelledError` is re-raised so shutdown actually works; everything else is logged and swallowed. **A failed sweep must not kill the loop.** Getting this backwards — catching `CancelledError` in the broad handler — is a classic asyncio bug that makes a container un-stoppable.

## 4.6 `lifespan()` — lines 131-220

The startup order (lines 134-196) is documented in `ZERO_TO_HERO.md` Part 3.2. The lines worth quoting:

```python
application.state.replica = storage.register_replica(
    os.environ.get("HOSTNAME") or socket.gethostname()
)
```

Under Docker, `HOSTNAME` is the container ID — exactly the granularity you want to count replicas at. `socket.gethostname()` is the non-Docker fallback.

```python
catalog = ModelCatalog(settings.model_catalog_path, settings)
costs.set_catalog(catalog)
```

🔑 `costs.set_catalog()` installs the catalog as a **process-global** price source. Everything that calls `costs.estimate_cost()` — including the middleware and the legacy telemetry path — silently starts using catalog prices from this line onward. That global is also why `tests/conftest.py` saves and restores it.

```python
vector_store = VectorStore(dimension=embedder.dimension, ...)
```

⚠️ The index dimension comes from the **embedder**, not from config. Changing the embedding model changes the vector width, and an existing index built at the old width will fail to load — `_load_or_create()` catches it and rebuilds empty.

```python
logger.info("aegisproxy.started", version=..., schema_version=...,
            migrations_applied=..., replicas_sharing_state=len(...peers), ...)
```

This one log line is the fastest health check there is: schema version, migrations applied, whether the ML router loaded, how many models are available, index type, auth posture, test mode.

**Shutdown — lines 213-220:**

```python
application.state.maintenance.cancel()
with contextlib.suppress(asyncio.CancelledError):
    await application.state.maintenance
with contextlib.suppress(Exception):
    application.state.router.bandit.save(settings.router_bandit_path)
await application.state.cache.close()
await proxy_client.close()
```

🔑 Cancel *and await* — cancelling without awaiting leaves the task in an undefined state. Then save the bandit (learning is otherwise lost since the last 25-observation checkpoint), then `cache.close()` which persists the FAISS index and closes Redis.

`docker-compose.yml` sets `stop_grace_period: 20s` to give this sequence time to finish.

## 4.7 `_init_otel()` — lines 223-249

Entirely inside a `try/except ImportError`, with a helpful `pip install` hint in the warning. Registers `"otel"` in `litellm.callbacks` **only if not already present** — the check exists because `lifespan` can run more than once in tests.

## 4.8 App construction — lines 252-303

```python
app = FastAPI(title="AegisProxy", description=..., version=APP_VERSION, lifespan=lifespan)
app.add_middleware(TelemetryMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, ...)
```

⚠️ **Middleware order is reversed at runtime.** Starlette applies middleware in reverse registration order, so CORS runs *outermost* and TelemetryMiddleware inner. That is correct — CORS preflight requests should not generate telemetry rows.

```python
expose_headers=[
    "X-Cache", "X-Cache-Kind", "X-Similarity", "X-Model-Tier",
    "X-Model-Selected", "X-Model-Served", "X-Request-ID", "X-Route-Source",
    "X-Route-Confidence", "X-Cost-USD", "X-Saved-USD", "X-Compressed",
    "X-Compression-Ratio", "X-Response-Time-Ms",
]
```

🔑 **Browsers hide non-standard response headers from JavaScript unless they are listed here.** Adding a new `X-` header without adding it to this list makes it invisible to the console and to any browser client.

```python
_dashboard_dir = Path(__file__).resolve().parent.parent / "docs" / "dashboard"
if _dashboard_dir.exists():
    app.mount("/dashboard", StaticFiles(directory=str(_dashboard_dir), html=True), name="dashboard")
```

`Path(__file__).resolve().parent.parent` = the repo root, so this works regardless of working directory — unlike the config paths. `html=True` serves `index.html` for the bare `/dashboard` path.

### `read_guard()` — lines 282-297

```python
settings = getattr(request.app.state, "settings", None) or get_settings()
if not security.require_read(request.headers, settings):
    raise HTTPException(status_code=401, detail="Observability data requires the admin API key ...")
```

⚠️ The `getattr(...) or get_settings()` fallback matters: this dependency can run before `lifespan` has populated `app.state` in some test configurations.

The docstring explains why `/dashboard` itself is *not* gated: serving the static shell lets the browser load and prompt for a key, rather than showing a bare 401 page. Everything it displays comes from endpoints that *are* gated.

```python
app.include_router(admin_router, dependencies=[Depends(read_guard)])
app.include_router(analytics_router, dependencies=[Depends(read_guard)])
app.include_router(control_router)          # ← guards itself, per-endpoint
```

Control is not blanket-gated because it mixes read and write endpoints with different guards.

## 4.9 Health, ready, metrics, root — lines 310-358

```python
@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(version=APP_VERSION)
```

🔑 **Deliberately dependency-free.** It touches nothing — no database, no Redis, no state. This is what the Docker `HEALTHCHECK` calls every 30 seconds, and a liveness probe that can fail because a dependency is slow will restart a perfectly healthy container.

```python
@app.get("/ready")
async def readiness(request: Request) -> JSONResponse:
    checks = {"embedder": ..., "vector_store": ..., "router": ...}
    redis_client = getattr(state, "redis", None)
    if redis_client is not None:
        try:
            await redis_client.ping()
            checks["redis"] = True
        except Exception:
            checks["redis"] = False

    hard_ok = all(v for k, v in checks.items() if k != "redis")
    return JSONResponse(status_code=200 if hard_ok else 503, content={...})
```

🔑 **Redis is reported but excluded from the verdict.** Redis down degrades caching; it does not stop the proxy serving. Failing readiness would pull the pod out of rotation for a degradation rather than an outage.

```python
@app.get("/metrics", response_class=PlainTextResponse)
async def metrics(request: Request):
    if not request.app.state.settings.metrics_enabled:
        return PlainTextResponse("metrics disabled\n", status_code=404)
    return PlainTextResponse(registry.render(), media_type="text/plain; version=0.0.4")
```

`version=0.0.4` is the Prometheus text exposition format version — scrapers check it.

## 4.10 `_error()` — lines 366-373

```python
def _error(status_code, message, error_type, headers=None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"message": message, "type": error_type, "code": str(status_code)}},
        headers=headers or {},
    )
```

🔑 The `{"error": {...}}` envelope is **OpenAI's error shape**, so existing OpenAI SDK error handling works unchanged against this gateway.

## 4.11 `_served_model()` — lines 376-397

```python
reported = (response_data or {}).get("model")
if not reported or not isinstance(reported, str):
    return routed
if reported == routed:
    return routed
```

Fast paths first: no model field, or it matches, means no failover happened.

```python
if catalog is not None:
    if catalog.get(reported) is not None:
        return reported
    for spec in catalog.models.values():
        if spec.id.split("/")[-1] == reported:
            return spec.id
```

🔑 Providers return a **bare** model id (`mistral-large-latest`); the catalog and the cost table are keyed by the **prefixed** form (`mistral/mistral-large-latest`). This loop matches the bare name back to the catalog entry so the failover is priced against the model that really ran.

```python
prefix = routed.split("/")[0] if "/" in routed else ""
return f"{prefix}/{reported}" if prefix else reported
```

Unknown to the catalog: keep the provider prefix we routed to, since that is still the right provider for attribution.

## 4.12 `_estimate_request_tokens()` — lines 400-416

```python
characters = 0
for message in body.messages:
    content = message.content
    if isinstance(content, str):
        characters += len(content)
prompt_tokens = characters // 4
completion_tokens = body.max_tokens if body.max_tokens else 600
return max(1, prompt_tokens + completion_tokens)
```

⚠️ `isinstance(content, str)` **silently skips multimodal content blocks** (a list of `{type, text}` dicts). An image-heavy request is therefore under-estimated for TPM purposes. The docstring says the estimate errs high overall, which it does for text, but this is a real gap.

The `600` default and the `max(1, ...)` floor: charging too little would let a burst of large requests slip past the limit entirely; charging slightly too much only delays the next request.

## 4.13 `_reconcile_token_usage()` — lines 419-433

```python
if limiter is None or tpm <= 0:
    return
shortfall = actual - estimated
if shortfall <= 0:
    return
with contextlib.suppress(Exception):
    await limiter.check(tenant_id, tpm, cost=shortfall, scope="tpm")
```

🔑 **Only ever charges more, never refunds.** The bucket has no refund path, and giving tokens back on an over-estimate would let a client game the limit by declaring a huge `max_tokens` and stopping early.

## 4.14 `_extract_text()` — lines 436-440

```python
try:
    return response_data["choices"][0]["message"].get("content") or ""
except (KeyError, IndexError, TypeError, AttributeError):
    return ""
```

Four exception types because a malformed provider response can fail at any level of that chain. Used only for the redacted response preview.

## 4.15 `chat_completions()` — lines 443-707

The main handler. Walked step by step in `ZERO_TO_HERO.md` Part 3.3; here are the lines that deserve their own note.

**Lines 452-457 — defensive state reads:**

```python
embedder = getattr(state, "embedder", None)
breaker = getattr(state, "breaker", None)
limiter = getattr(state, "rate_limiter", None)
budget_guard = getattr(state, "budget_guard", None)
threshold_manager = getattr(state, "threshold_manager", None)
catalog = getattr(state, "catalog", None)
```

Every optional dependency is read with `getattr(..., None)` and every use is guarded. This is what lets the mocked test client run the handler with only four of the fourteen state objects present.

**Line 518:**

```python
messages_dicts = [m.model_dump(exclude_none=True) for m in body.messages]
```

`exclude_none=True` drops unset optional fields so the dict matches what the provider expects — sending `"name": null` to a provider that validates strictly is an error.

**Lines 550-566 — compression:**

```python
no_compress = request.headers.get("x-aegisproxy-no-compress") == "true"
...
if compression_ratio < 1.0:
    tokens_saved = max(0, tokens_before - count_tokens(compressed_messages, body.model))
    body.messages = [body.messages[0].__class__(**m) for m in compressed_messages]
```

⚠️ `body.messages[0].__class__` reaches for the class through an instance rather than importing `ChatMessage`. It works, but it **crashes on an empty message list** — `body.messages[0]` raises IndexError. In practice compression cannot trigger on an empty list (it needs > 6 turns), so the path is unreachable, but it is a fragile construction.

⚠️ Mutating `body.messages` in place is what makes the compressed prompt reach the provider, since `proxy.forward()` re-serialises `body`.

**Line 586:**

```python
provider = routing.model_selected.split("/")[0] if "/" in routing.model_selected else "openai"
```

The `"openai"` default for unprefixed names appears in several places; it is the assumed default provider.

**Lines 592-609 — the upstream failure path:**

```python
except UpstreamError as exc:
    if breaker is not None:
        breaker.record_failure(provider, exc.detail)
    _record(..., status="error", status_code=exc.status_code, error_type="upstream_error", ...)
    if hasattr(smart_router, "observe"):
        smart_router.observe(request_id, success=False, cost_usd=0.0, latency_ms=...)
    raise
```

🔑 Three things happen before the re-raise: the breaker learns, the history row is written, and **the bandit gets a −1.0 reward** for that arm. A failure that is not fed back is a failure the router will happily repeat.

**Lines 641-645 — the NumPy truthiness fix:**

```python
# `A or B` on a NumPy array evaluates the array's truthiness and
# raises; embeddings must be selected with an explicit None check.
store_embedding = (
    cache_result.embedding if cache_result.embedding is not None else embedding
)
```

⚠️ The comment is the bug report. `cache_result.embedding or embedding` raises `ValueError: The truth value of an array with more than one element is ambiguous`. It passed every test because the mocked cache returned `None`, and broke **every live cache miss**.

**Lines 683-701 — the success response headers.** Note the two model headers:

```python
"X-Model-Selected": routing.model_selected,   # what the router chose
"X-Model-Served": served_model,               # what actually answered
```

`X-Model-Selected` keeps its established meaning for backwards compatibility; `X-Model-Served` is the new, truthful one.

## 4.16 `_route()` — lines 710-726

```python
try:
    return smart_router.route(body.model, messages_dicts, override_model=..., tenant=...,
                              request_id=..., needs_tools=bool(getattr(body, "tools", None)))
except TypeError:
    return smart_router.route(body.model, messages_dicts, override_model=override_model)
```

⚠️ **Catching `TypeError` to detect a signature mismatch is fragile** — a genuine `TypeError` raised *inside* `route()` would be swallowed and silently retried with the narrow signature. A `hasattr`/`inspect.signature` check would be safer. It works today because `IntelligentRouter.route` is well-tested, but it is the kind of shim that hides a real bug one day.

## 4.17 `_last_user_message()` — lines 729-735

Walks the message list backwards and returns the first `role == "user"` string content. Used only for the redacted prompt preview.

## 4.18 `_serve_cache_hit()` — lines 738-777

```python
pointer = cache_result.pointer or {}
prompt_tokens = int(pointer.get("prompt_tokens") or 0)
completion_tokens = int(pointer.get("completion_tokens") or 0)
baseline = catalog.baseline_cost(prompt_tokens, completion_tokens) if catalog else ...
```

🔑 The token counts come from the **pointer row**, i.e. from the original upstream call that populated this cache entry. That is what makes "what did this hit save us" answerable.

```python
_record(..., prompt_tokens=0, completion_tokens=0,
        cost_usd=0.0, baseline_cost_usd=baseline, saved_usd=baseline, ...)
```

⚠️ The history row records **zero tokens** for a cache hit (correct: none were consumed) but a **non-zero baseline** (correct: that is what was avoided). Any query that divides cost by tokens must therefore guard against zero — `analytics.py:270` does.

## 4.19 `_record()` — lines 780-852

```python
model_used = served_model or routing.model_selected
provider = provider or (model_used.split("/")[0] if "/" in model_used else "openai")
```

```python
request.state.model_requested = routing.model_requested
request.state.model_used = model_used
request.state.cache_hit = cache_hit
...
```

These six assignments exist purely so `TelemetryMiddleware` can write the legacy row after the handler returns.

```python
"route_reason": (
    f"{routing.reason}|failover:{routing.model_selected}->{model_used}"
    if served_model and served_model != routing.model_selected
    else routing.reason
),
```

A failover is recorded in the reason string **and** in the `routed_model` column (added by migration v5) — the column is the queryable form, the string is the human-readable one.

```python
"prompt_hash": storage.prompt_fingerprint(prompt_preview) if prompt_preview else None,
```

⚠️ 📌 **The fingerprint is computed from the *redacted preview*, not the raw prompt.** Two prompts that differ only in a redacted email address produce the same hash, and a prompt longer than 240 characters is fingerprinted from its truncation. As a grouping key for "the same question asked repeatedly" that is mostly fine; as a deduplication key it is not exact. Worth knowing before relying on `prompt_hash`.

## 4.20 `_stream_with_telemetry()` — lines 855-950

```python
async for chunk in proxy_client.forward_stream(body, model_override=routing.model_selected):
    if ttft_ms is None:
        ttft_ms = (time.perf_counter() - started) * 1000
    chunks += 1
```

Time-to-first-token is captured on the first chunk — the metric that actually matters for perceived streaming latency.

```python
if chunks % 1 == 0 and '"usage"' in chunk:
```

⚠️ `chunks % 1 == 0` is **always true** — it is a no-op left over from a sampling experiment. The real guard is the `'"usage"' in chunk` substring test. Harmless, but confusing; it should be deleted.

```python
payload = chunk[6:].strip() if chunk.startswith("data: ") else chunk.strip()
if payload and payload != "[DONE]":
    try:
        parsed = json.loads(payload)
        ...
    except (ValueError, TypeError):
        pass
```

Strips the SSE `data: ` prefix, skips the terminator, and never lets a malformed chunk break the stream.

```python
if len(text_parts) < 40 and '"content"' in chunk:
    text_parts.append(chunk)
```

📌 `text_parts` is accumulated but **never used** — the response preview for streamed requests is never built from it. Dead code that costs a list append per chunk.

```python
except asyncio.CancelledError:
    status, error_type = "cancelled", "client_disconnected"
    raise
finally:
    if completion_tokens == 0 and chunks:
        completion_tokens = chunks
```

🔑 The `finally` block runs **even on client disconnect**, because the provider billed for those tokens whether or not anyone read them. The `completion_tokens = chunks` fallback is a crude estimate (roughly one token per chunk) used only when the provider sent no usage block; it is clearly approximate and the docstring says so.

## 4.21 Legacy endpoints — lines 958-1003

`/v1/telemetry`, `/v1/telemetry/summary`, `/v1/threshold`, `/v1/threshold/evaluate`, `/v1/cache/stats`, `DELETE /v1/cache`, `DELETE /v1/cache/{key:path}`.

⚠️ 📌 **`/v1/threshold`, `/v1/threshold/evaluate` and `/v1/cache/stats` have no guard at all** — not `read_guard`, not `require_admin`. They leak the cache hit rate, the vector count, Redis key counts and the tuned threshold to anyone who can reach the port, even when `ADMIN_API_KEY` is set. Low severity (no prompt text), but inconsistent with the stated policy.

⚠️ `POST /v1/threshold/evaluate` is unauthenticated **and mutates state** — it writes a row to `threshold_history` and changes the live cache threshold. That one should be gated.

The `{key:path}` converter on line 998 is deliberate: cache keys contain `:` and `/`, and the default converter would truncate at the first slash.

---
---

# 5. `app/router.py`

**251 lines. The keyword router — v1's brain, now the cold-start and tiebreak policy.**

## 5.1 `Tier` — lines 21-26

```python
class Tier(str, Enum):
    SIMPLE = "simple"
    COMPLEX = "complex"
```

🔑 Inheriting from `str` means `Tier.SIMPLE == "simple"` is True and it serialises to JSON as a plain string. **Only two values** — this is why the three-tier system needed the separate difficulty score; `SmartRoutingDecision` subclasses `RoutingDecision` and carries the real tier in `resolved_tier`.

## 5.2 `RoutingDecision` — lines 29-38

```python
@dataclass
class RoutingDecision:
    tier: Tier
    model_requested: str
    model_selected: str
    reason: str
    token_count: int
    override: bool = False
```

🔑 **`SmartRoutingDecision` extends this**, which is why every v1 call site (`routing.tier`, `routing.model_selected`, `routing.reason`) still works untouched.

## 5.3 `RoutingConfig` — lines 41-50

Parsed shape of `routing_rules.yaml`: `simple_max_tokens=200`, `complex_min_tokens=500`, two keyword lists, `model_map`, `default_model`.

## 5.4 `ModelRouter.__init__` — lines 56-81

```python
if simple_model:
    self._config.model_map.setdefault(preferred_provider, {})["simple"] = simple_model
if complex_model:
    self._config.model_map.setdefault(preferred_provider, {})["complex"] = complex_model
```

Environment overrides (`SIMPLE_MODEL`, `COMPLEX_MODEL`) beat the YAML, so a deployment can retarget the fallback without editing a file.

## 5.5 `_load_config()` — lines 83-110

```python
if not path.exists():
    logger.warning("router.config_not_found", path=config_path)
    return RoutingConfig()
```

Missing file → hardcoded defaults, warning logged, no crash.

```python
config.simple_keywords = [kw.lower() for kw in simple.get("keywords", [])]
```

Keywords are lowercased at load so matching is case-insensitive without per-request `.lower()` on the pattern side.

## 5.6 `count_tokens()` — lines 112-118

```python
try:
    encoding = tiktoken.encoding_for_model(model)
except KeyError:
    encoding = tiktoken.get_encoding("cl100k_base")
return len(encoding.encode(text))
```

`cl100k_base` is the GPT-4/3.5 encoding and the sane default for anything unknown. ⚠️ For Claude and Gemini this is an *approximation* — those models tokenise differently — but it is close enough for a routing threshold.

## 5.7 `_classify()` — lines 128-166

🔑 **Priority order, and it matters:**

```python
# 1. Complex keyword match → COMPLEX
for keyword in self._config.complex_keywords:
    if keyword in text_lower:
        return Tier.COMPLEX, f"complex_keyword:{keyword}"

# 2. High token count → COMPLEX
if token_count >= self._config.complex_min_tokens:
    return Tier.COMPLEX, f"token_count:{token_count}>={...}"

# 3. Simple keyword + low token count → SIMPLE
for keyword in self._config.simple_keywords:
    if keyword in text_lower:
        if token_count <= self._config.simple_max_tokens:
            return Tier.SIMPLE, f"simple_keyword:{keyword}"

# 4. Low token count → SIMPLE
if token_count <= self._config.simple_max_tokens:
    return Tier.SIMPLE, f"token_count:{token_count}<={...}"

# 5. Ambiguous → COMPLEX (safer default)
return Tier.COMPLEX, "ambiguous_default"
```

⚠️ **Substring matching, not word matching.** The complex keyword `"security"` fires on `"insecurity"`. The simple keyword `"hi"` fires on `"this"`, `"which"`, `"history"` — but only reaches a verdict if no complex keyword matched *and* the prompt is under 200 tokens, which limits the damage. This is precisely the class of failure the ML router was built to eliminate, and it is why the rule engine's 93.4% is a ceiling rather than a floor.

The reason string is machine-parseable (`complex_keyword:debug`) and lands in `history.route_reason`.

## 5.8 `route()` — lines 178-247

Override → classify → select → TEST_MODE override → log → return. ⚠️ Note that an override is stamped `tier=Tier.COMPLEX` regardless of what the prompt looks like — the override is treated as "the operator knows best", and complex is the safe assumption.

## 5.9 `classify_prompt()` — lines 252-268

```python
_default_router: ModelRouter | None = None

def classify_prompt(prompt: str) -> str:
    global _default_router
    if _default_router is None:
        _default_router = ModelRouter(config_path="config/routing_rules.yaml", ...)
    ...
    return result.tier.value.upper()
```

A lazy module-level singleton for one-off classification. ⚠️ Not thread-safe on first call (two threads can both construct one) — harmless, since the loser is garbage-collected and both are identical.

---
---

# 6. `app/ml_router.py`

**716 lines. The routing brain.**

## 6.1 Module docstring — lines 1-40

A six-step description of the decision pipeline. It is accurate and is the best short explanation of the routing design in the repository.

## 6.2 `TIER_ORDER` and helpers — lines 68-84

```python
TIER_ORDER = ("simple", "balanced", "complex")

def _tier_index(tier: str) -> int:
    try:
        return TIER_ORDER.index(tier)
    except ValueError:
        return len(TIER_ORDER) - 1        # unknown → treat as most capable

def _max_tier(*tiers: str) -> str:
    return TIER_ORDER[max(_tier_index(t) for t in tiers)]
```

🔑 **Unknown tiers resolve to the most capable, not the cheapest.** A typo in a config file over-spends rather than under-serving. `_max_tier` is the escalation primitive used by the confidence gate.

## 6.3 `SmartRoutingDecision` — lines 87-134

Extends `RoutingDecision` with 13 more fields:

| Field | Purpose |
| :-- | :-- |
| `resolved_tier` | The real three-way tier (`tier` stays binary for compatibility) |
| `category` | One of the 8 task classes |
| `confidence` | Calibrated `P(winning class)` |
| `source` | `override` / `rules` / `ml` / `ml+rules` / `ml+bandit` / `test_mode` |
| `escalated`, `escalation_reason` | Whether and why the tier was bumped |
| `decision_latency_ms` | Measured in `_finish()` |
| `candidates` | Every model that could have served it |
| `explanation` | The full nested rationale the dashboard renders |
| `estimated_cost_usd`, `baseline_cost_usd` | Pre-flight projection |
| `embedding` | 🔑 **Handed to the cache so it is computed once** |
| `context_vector` | The 48-d bandit context, held for the reward update |
| `request_id` | Correlation |

`to_dict()` at line 111 is what `/v1/router/explain` returns.

## 6.4 `IntelligentRouter.__init__` — lines 140-215

```python
self.catalog = catalog or ModelCatalog(settings=settings)
self.classifier = PromptClassifier.load(model_path)
self.rules = ModelRouter(config_path=rules_path, ...)
```

```python
arms = [m.id for m in self.catalog.available_models()]
context_dim = 16 + N_STRUCTURAL          # 16 + 32 = 48
self.projector = ContextProjector(self.classifier.embed_dim, output_dim=16,
                                  structural_dim=N_STRUCTURAL)
self.bandit = LinUCBBandit.load(bandit_path, arms=arms, context_dim=context_dim)
self.bandit.alpha = settings.router_bandit_alpha
```

🔑 **`context_dim = 16 + N_STRUCTURAL` and nothing else.** The bandit appends its own intercept internally (`_dim = context_dim + 1 = 49`). Getting this wrong is the bug that made every request return 500 — see §8.4.

⚠️ `self.bandit.alpha = settings.router_bandit_alpha` **overwrites whatever alpha was persisted**. Deliberate: alpha is an operator knob, not learned state.

```python
self._pending: dict[str, tuple[str, np.ndarray]] = {}
self._pending_lock = threading.Lock()
```

Maps `request_id → (chosen arm, context vector)` between the decision and the outcome. Guarded by a lock because FastAPI runs handlers across threads.

```python
if settings.router_bandit_warm_start and self.bandit.updates == 0:
    self._warm_start(set(arms))
```

⚠️ **Only when `updates == 0`.** A bandit loaded with existing state is never replayed, so observations cannot be double-counted.

## 6.5 `route()` — lines 221-353

**Step 1 — override, lines 234-251.** Returns immediately, `tier=Tier.COMPLEX`, `resolved_tier="complex"`, `confidence=1.0`, `source="override"`. ⚠️ Note it does **not** set `embedding`, so a header-overridden request makes the cache compute its own vector — the flattening mismatch described in `ZERO_TO_HERO.md` Part 3.5.

**Step 2 — classify, lines 253-268:**

```python
if self.settings.router_ml_enabled and self.classifier.is_ready:
    if embedding is None and self.embedder is not None:
        try:
            embedding = self.embedder.embed(text)
        except Exception as exc:
            logger.warning("router.embed_failed", error=str(exc))
    if embedding is not None:
        prediction = self.classifier.predict(text, embedding, messages,
                                             min_confidence=self.catalog.policy.min_confidence)
```

An embedding failure degrades to the rule path rather than failing the request.

```python
rule_decision = self.rules.route(model_requested, messages)
rule_tier = rule_decision.tier.value
```

⚠️ 📌 **The rule router runs on every request, even when the ML head is confident.** It is only *used* below `min_confidence`, but `ModelRouter.route()` calls `count_tokens()` which runs a full tiktoken encode. That is a measurable per-request cost paid for a result usually discarded. Moving it inside the `if confidence < min_confidence` branch would be a straightforward win.

**Step 3 — difficulty, lines 285-296.** Delegates to `policy.difficulty()`, which returns the score *and* the per-term breakdown.

**Step 4 — confidence gate, lines 298-313:**

```python
if prediction.tier_confidence < policy.min_confidence:
    source = "ml+rules"
    if rule_tier != prediction.tier:
        tier = _max_tier(tier, rule_tier)
        escalated = True
        escalation_reason = (f"low_confidence({prediction.tier_confidence:.2f})"
                             f"_disagreement(ml={prediction.tier},rules={rule_tier})")
    reason += f"+low_confidence->rules:{rule_tier}"
```

⚠️ The comparison `rule_tier != prediction.tier` compares a **binary** rule tier against the **binary** classifier verdict — not against the three-way `tier`. That is correct (both are binary) but easy to misread.

**Step 5 — safety, lines 315-321.** `policy.matches_safety(text)` → force `complex`.

**Step 6 — long context, lines 323-326:**

```python
if token_count >= self.settings.router_long_context_tokens and tier == "simple":
    tier = "balanced"
```

⚠️ Only bumps `simple → balanced`, never `balanced → complex`.

## 6.6 `_reasoning_markers()` — lines 355-362

```python
return float(features[FEATURE_NAMES.index("reasoning_marker_hits")])
```

⚠️ `FEATURE_NAMES.index()` is a **linear scan on every request**. 32 elements, so microseconds — but it is looked up by name every time rather than once at import. Trivially cacheable.

## 6.7 `_decide()` — lines 366-545

```python
allowed = self._tenant_allowlist(tenant)
blocked = self.circuit_breaker.open_providers() if self.circuit_breaker else set()
candidates = self.catalog.candidates(tier, allowed=allowed, blocked=blocked,
                                     needs_tools=..., needs_vision=...,
                                     min_context=token_count + 1024)
```

`token_count + 1024` reserves headroom for the completion.

**The two-stage widening, lines 383-399:**

```python
if not candidates and blocked:
    candidates = self.catalog.candidates(tier, allowed=allowed, ...)   # ignore breakers
    explanation["breaker_ignored"] = sorted(blocked)
if not candidates:
    for alternative in reversed(TIER_ORDER):          # complex → balanced → simple
        candidates = self.catalog.candidates(alternative, allowed=allowed, needs_tools=...)
        if candidates:
            explanation["tier_relaxed_from"] = tier
            tier = alternative
            break
```

🔑 **A degraded provider beats no answer**, and `reversed(TIER_ORDER)` tries the *most capable* tier first when relaxing — over-serving rather than under-serving. Both widenings are recorded in the explanation.

⚠️ The second widening drops `min_context` and `needs_vision`, so a relaxed candidate might not fit the prompt. Last resort, but worth knowing.

**No candidates at all, lines 401-421:** falls back to `_legacy_model()` and lets the upstream error speak for itself, with `explanation["warning"] = "no_available_models"`.

**Bandit selection, lines 431-457:**

```python
use_bandit = (self.settings.router_bandit_enabled
              and embedding is not None
              and structural is not None
              and len(candidates) > 1)
```

⚠️ `len(candidates) > 1` — with one candidate there is nothing to choose, so the bandit is skipped and **no context is stored**, meaning no reward update for that request.

```python
except Exception as exc:
    logger.warning("router.bandit_unavailable", error=str(exc))
    use_bandit = False
    context_vector = None
    explanation["bandit_error"] = str(exc)
```

🔑 The comment above it is the incident report: *"the bandit is an optimisation, never a hard dependency: a bad context or stale learned state must degrade to the deterministic policy, not fail the request."*

**Deterministic fallback, lines 459-476:** sorts by `-catalog.score(...)` and records every score in the explanation.

⚠️ `catalog.score()` is called **twice per candidate** — once in the sort key, once building the explanation dict. Harmless at 11 models; wasteful in principle.

**TEST_MODE, lines 478-484** and **pending registration, lines 537-543:**

```python
if len(self._pending) > 4096:
    for key in list(self._pending)[:1024]:
        self._pending.pop(key, None)
```

⚠️ A crude FIFO-ish eviction relying on dict insertion order. An abandoned request cannot leak memory, but a *legitimate* long-running request could have its context evicted before its outcome arrives, silently losing that observation.

## 6.8 `_finish()` — lines 547-577

```python
decision.decision_latency_ms = (time.perf_counter() - started) * 1000
if self.settings.router_log_decisions and decision.request_id:
    storage.record_router_event({..., "features": decision.context_vector.tolist()
                                              if decision.context_vector is not None else None})
```

The context vector is serialised to JSON here — this is what makes exact bandit replay possible.

## 6.9 `observe()` — lines 583-632

```python
with self._pending_lock:
    entry = self._pending.pop(request_id, None)
if entry is None:
    return None
```

🔑 **`pop`, not `get`** — one observation per request, so a retry cannot double-count.

```python
reward = compute_reward(success=..., cost_usd=..., latency_ms=..., quality=quality,
                        reference_cost_usd=policy.reference_cost_usd, ...)
self.bandit.update(arm, context, reward)
storage.settle_router_event(request_id, reward, ...)
```

```python
self._updates_since_save += 1
if self._updates_since_save >= self.settings.router_bandit_save_every:
    self._updates_since_save = 0
    try:
        self.bandit.save(self.bandit_path)
    except Exception as exc:
        logger.warning("router.bandit_save_failed", error=str(exc))
```

⚠️ `_updates_since_save` is **not lock-protected**. Two concurrent observations can race and skip a save. Harmless — the maintenance loop saves anyway — but it is an unguarded shared counter.

## 6.10 `apply_feedback()` — lines 634-648

```python
arm = record.get("model_used")
...
context = np.zeros(self.bandit.context_dim, dtype=np.float32)
self.bandit.update(arm, context, max(-1.0, min(1.0, float(score))))
```

🔑 Attributes to `model_used` (who answered), not `routed_model`. The zero context moves only the intercept — which is exactly what a context-free signal can honestly teach.

## 6.11 `_warm_start()`, `reload()`, `info()`, `explain()` — lines 650-716

```python
def reload(self) -> dict[str, Any]:
    self.catalog.load(self.settings)
    self.classifier = PromptClassifier.load(self.model_path)
    for spec in self.catalog.available_models():
        self.bandit.ensure_arm(spec.id)
```

⚠️ `reload()` adds new arms but **never removes** ones whose model left the catalog. A removed model's learned state lingers. Harmless (it will not be in any candidate list) but it grows.

⚠️ `reload()` also does **not** re-read `.env`, because `get_settings()` is cached. Adding an API key requires a restart, not just a reload — the catalog re-filters against the *cached* settings object.

```python
def explain(self, prompt: str) -> dict[str, Any]:
    messages = [{"role": "user", "content": prompt}]
    decision = self.route("auto", messages)
    return decision.to_dict()
```

🔑 No `request_id`, so nothing is written to `router_events` and nothing enters `_pending`. **The playground is genuinely free and leaves no trace.**

## 6.12 `sanitize_model_name()` — lines 719-724

```python
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._/-]")
def sanitize_model_name(name: str) -> str:
    return _SAFE_NAME.sub("", name)[:128]
```

📌 **Defined and exported but never called.** The `X-AegisProxy-Model-Override` header value goes straight to `routing.model_selected` at `ml_router.py:243` without passing through this. The value reaches LiteLLM (which rejects unknown models) and the history table (parameterised SQL, so no injection), so there is no live vulnerability — but the function exists for a reason and is not wired in.

---
---

# 7. `app/catalog.py`

**398 lines. Models, prices, and the tunable half of routing.**

## 7.1 `ModelSpec` — lines 30-82

18 fields; the ones with behaviour:

```python
requires: str | None = None       # settings field that must be non-empty
available: bool = True            # computed at load, not from YAML
price_checked: str = "unverified"
price_source: str = ""
```

```python
@property
def price_is_verified(self) -> bool:
    return self.price_checked not in ("", "unverified", None)
```

⚠️ Any date string counts as verified — `price_checked: "1999-01-01"` passes. It records *that* someone checked, not *when it was last valid*. Ageing it (warn if older than N months) would be a real improvement.

```python
def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
    return (prompt_tokens * self.input_per_1m / 1_000_000
            + completion_tokens * self.output_per_1m / 1_000_000)
```

The single pricing formula. ⚠️ **No cached-input tier, no batch discount, no long-context surcharge.** The Gemini 2.5 Pro comment in the YAML flags the last one explicitly: Google charges 1.25/10.00 below 200k tokens and 2.50/15.00 above, and only the lower band is modelled, so genuinely long-context requests are under-estimated.

## 7.2 `RoutingPolicy` — lines 85-166

18 tunable fields, all sourced from the YAML `policy:` block. `matches_safety()` returns the *first* matching pattern's source string, which lands in `escalation_reason`.

### `difficulty()` — lines 120-159

```python
category_term = self.category_difficulty.get(category, 0.5)
length_term = min(1.0, math.log1p(max(0, token_count))
                       / math.log1p(max(1, self.length_saturation_tokens)))
reasoning_term = min(1.0, reasoning_markers / 3.0)

terms = {
    "probability": self.probability_floor + self.w_probability * max(0.0, min(1.0, p_complex)),
    "category":    self.w_category  * category_term,
    "length":      self.w_length    * length_term,
    "reasoning":   self.w_reasoning * reasoning_term,
}
score = max(0.0, min(1.0, sum(terms.values())))
return score, {k: round(v, 4) for k, v in terms.items()}
```

🔑 An unknown category defaults to **0.5** — mid-range, neither cheap nor expensive. The docstring explains why `P(complex)` is an anchor rather than a linear term; the full argument is in `ZERO_TO_HERO.md` Part 6.4.

⚠️ `import math` is **inside the function** (line 141), so it runs on every routing decision. Python caches modules so the cost is a dict lookup, but it belongs at the top of the file.

```python
def tier_for(self, difficulty: float) -> str:
    if difficulty >= self.threshold_complex:  return "complex"
    if difficulty >= self.threshold_balanced: return "balanced"
    return "simple"
```

⚠️ Nothing validates that `threshold_balanced < threshold_complex`. Inverting them in YAML silently makes `balanced` unreachable.

## 7.3 `ModelCatalog.load()` — lines 181-271

```python
if target.exists():
    raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
else:
    logger.warning("catalog.not_found", path=self.path)
```

🔑 `yaml.safe_load`, never `yaml.load` — the unsafe variant can instantiate arbitrary Python objects from a YAML file.

```python
except (KeyError, TypeError, ValueError) as exc:
    logger.warning("catalog.bad_entry", entry=entry, error=str(exc))
    continue
```

One malformed model entry is skipped; the rest of the catalog still loads.

```python
for source in policy_raw.get("safety_escalation_patterns", []):
    try:
        patterns.append(re.compile(source, re.IGNORECASE))
        sources.append(source)
    except re.error as exc:
        logger.warning("catalog.bad_safety_pattern", pattern=source, error=str(exc))
```

Patterns are compiled **once at load**, not per request. A bad regex is skipped rather than crashing startup.

```python
unverified = [m.id for m in self.models.values() if m.available and not m.price_is_verified]
...
if unverified:
    logger.warning("catalog.unverified_pricing", models=unverified,
                   hint="set price_checked/price_source in config/model_catalog.yaml")
```

🔑 A **warning**, not an info line, "because an unverified price silently skews every cost and savings number downstream."

## 7.4 `_is_available()` — lines 273-282

```python
if settings is None or not spec.requires:
    return True
if spec.requires == "ollama_enabled":
    return settings.ollama_base_url not in ("", "http://localhost:11434")
return bool(getattr(settings, spec.requires, "") or "")
```

🔑 This is the entire "models you have no key for are invisible" mechanism. `getattr(settings, spec.requires, "")` — a typo'd `requires:` in YAML silently yields `""` → unavailable, with **no warning**. 📌 Validating `requires` against the actual `Settings` fields at load time would catch that.

## 7.5 `candidates()` — lines 292-318

Six sequential filters: available, tier membership, tenant allow-list, provider not blocked, tool support, vision support, context window. Order is cheapest-check-first.

⚠️ Returns models in **`dict` insertion order** — i.e. YAML file order — with no sorting. The bandit reorders by score, but the deterministic path relies on the caller sorting, and the "no candidates" fallback takes `candidates[0]`, which is whichever appears first in the YAML.

## 7.6 `fallback_chain()` — lines 320-337

```python
alternatives = [m for m in self.models.values()
                if m.available and m.id != model_id
                and m.provider != spec.provider          # ← cross-provider only
                and set(m.tiers) & set(spec.tiers)]      # ← overlapping tiers
alternatives.sort(key=lambda m: -m.quality)
return [m.id for m in alternatives[:3]]
```

🔑 `m.provider != spec.provider` is the important line: *"a fallback that shares the primary's provider is useless during exactly the outage it exists for."* Capped at 3 so a failure cannot cascade through eleven models.

## 7.7 `baseline_cost()` — lines 339-345

```python
spec = self.get(self.policy.baseline_model)
if spec is None:
    return prompt_tokens * 5.0 / 1e6 + completion_tokens * 15.0 / 1e6
return spec.cost(prompt_tokens, completion_tokens)
```

⚠️ 📌 **The fallback hardcodes $5/$15 — the *old*, incorrect gpt-4o price.** The comment calls it "the documented gpt-4o list price", which it no longer is; the catalog says $2.50/$10. This only fires when `baseline_model` names a model absent from the catalog — e.g. if you set `baseline_model: openai/gpt-4o` but have no OpenAI key, so the entry is filtered out... **except** `get()` reads `self.models`, which contains unavailable models too, so it resolves. The path is nearly unreachable, but the constant is wrong and would inflate savings ~2× if it ever fired.

## 7.8 `score()` — lines 347-363

```python
cost = spec.cost(expected_prompt_tokens, expected_output_tokens)
cost_penalty = min(1.0, cost / max(policy.reference_cost_usd, 1e-9))
latency_penalty = min(1.0, spec.typical_latency_ms / max(policy.reference_latency_ms, 1e-9))
return (policy.w_quality * spec.quality
        - policy.w_cost * cost_penalty
        - policy.w_latency * latency_penalty)
```

🔑 Same functional form as `compute_reward()`, so *"turning the bandit off changes who decides, not what 'good' means."*

⚠️ One real difference: this uses `min(1.0, x)` clipping while `compute_reward` uses `tanh(x)`. Both bound the penalty, but they have different shapes — a model at 0.5× the reference cost scores −0.25 here and −0.23 there. Close, not identical.

---
---

# 8. `app/ml/` — the machine learning package

## 8.1 `features.py` (282 lines)

### Lexical resources — lines 28-77

| Constant | Size | Contents |
| :-- | --: | :-- |
| `_QUESTION_WORDS` | 9 | what, who, when, where, which, how, why, whom, whose |
| `_HEAVY_VERBS` | 30 | analyze/analyse, architect, benchmark, compare, … (both spellings) |
| `_LIGHT_MARKERS` | 19 | hello, `"hi "`, hey, thanks, … |
| `_REASONING_MARKERS` | 21 | "step by step", "trade-off", "big o", "prove that", … |
| `_CONSTRAINT_MARKERS` | 14 | " and also", "make sure", "requirements:", … |
| `_STOPWORDS` | 40 | the, a, is, and, … |
| `_CODE_SYMBOLS` | 15 | `{}[]()<>;=/*&\|#$_` |

⚠️ Note the deliberate spaces in `"hi "` and `"no "` — without them they would match inside `this` and `now`. But `"hey"`, `"ok"`, `"yes"` have no such guard and **will** match inside `they`, `okay`, `eyes`. Since `light_marker_hits` is a *count* fed to a learned weight rather than a hard rule, the model can partly compensate — but the noise is real.

Both British and American spellings appear (`analyze`/`analyse`, `optimize`/`optimise`) — the corpus is mixed.

### Regexes — lines 79-88

```python
_WORD_RE = re.compile(r"[A-Za-z']+")
_SENT_RE = re.compile(r"[.!?]+")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_FENCE_RE = re.compile(r"```")
_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
_CAMEL_RE = re.compile(r"\b[a-z]+[A-Z][A-Za-z]*\b")
_SNAKE_RE = re.compile(r"\b[a-z]+_[a-z_]+\b")
```

⚠️ `_WORD_RE` is **ASCII-only** — non-English prompts produce a word count of zero and therefore zero for every ratio feature that divides by it. `_safe_div` returns 0.0 rather than crashing, but the structural block is effectively blank for such prompts and the router leans entirely on the embedding. A real limitation for non-English traffic.

### `FEATURE_NAMES` — lines 90-125

🔑 **The order defines the column layout of the structural block. Reordering without retraining silently corrupts every prediction.** The trainer stores this tuple inside the artifact for exactly that reason.

`N_STRUCTURAL = len(FEATURE_NAMES)` = 32, imported by `ml_router.py` to size the bandit context.

### `_char_entropy()` — lines 137-148

```python
counts = Counter(text)
total = len(text)
return -sum((c / total) * math.log2(c / total) for c in counts.values())
```

Shannon entropy in bits. Called with `text[:2000]` — entropy converges fast and scanning a 100 KB prompt would be waste.

### `structural_features()` — lines 151-238

All 32 values computed in one pass, returned as a single `float32` array. The three notable lines:

```python
math.log1p(n_chars / 4.0),          # log_tokens_est — the ~4 chars/token heuristic
float(len(_FENCE_RE.findall(text)) // 2),   # code_fence_blocks — pairs, not markers
_char_entropy(text[:2000]),
```

`// 2` because ``` appears twice per block.

⚠️ `sentence_word_counts = [...] or [0]` guards `max()` against an empty list.

### `flatten_messages()` — lines 241-266

```python
if not isinstance(content, str):
    content = " ".join(block.get("text", "") for block in content
                       if isinstance(block, dict) and block.get("type") == "text")
```

Multimodal handling: keeps text segments, drops images. ⚠️ An image-only message contributes nothing, so a "describe this picture" prompt has almost no text to classify and routes on structure alone.

```python
if last_user and len(parts) > 1:
    text = f"{text}\n{last_user}"
```

🔑 The recency weighting. The `len(parts) > 1` guard prevents duplicating a single-message prompt, which would distort every length feature.

### `FeatureScaler` — lines 269-292

```python
std = matrix.std(axis=0).astype(np.float32)
self.scale = np.where(std < 1e-6, 1.0, std).astype(np.float32)
```

🔑 Constant columns get scale 1.0 instead of 0, mapping them to 0 rather than infinity.

```python
def transform(self, matrix):
    if self.mean is None or self.scale is None:
        return matrix.astype(np.float32)      # unfitted → pass through
    return ((matrix - self.mean) / self.scale).astype(np.float32)
```

## 8.2 `linear.py` (327 lines)

### `softmax()` — lines 36-40

```python
shifted = logits - logits.max(axis=-1, keepdims=True)
exp = np.exp(shifted)
return exp / exp.sum(axis=-1, keepdims=True)
```

🔑 The max-subtraction is the standard numerical-stability trick: `exp(1000)` overflows to `inf`, `exp(0)` does not, and subtracting a constant leaves the result unchanged.

### `TrainingReport` — lines 43-75

Nine fields, all persisted next to the weights and rendered on the Router IQ page.

### `SoftmaxRegression.__init__` — lines 81-104

```python
rng = np.random.default_rng(17)
limit = math.sqrt(6.0 / (n_features + n_classes))
self.W = rng.uniform(-limit, limit, size=(n_features, n_classes)).astype(np.float32)
self.b = np.zeros(n_classes, dtype=np.float32)
self.temperature = 1.0
```

Xavier/Glorot initialisation, seeded at 17 for reproducibility. Biases start at zero.

### `fit()` — lines 122-243

**Class weights, lines 145-149:**

```python
counts = np.bincount(y, minlength=self.n_classes).astype(np.float32)
counts[counts == 0] = 1.0                       # avoid divide-by-zero for absent classes
class_weights = (n_samples / (self.n_classes * counts)).astype(np.float32)
sample_weights = class_weights[y]
```

**Label smoothing, lines 166-171:**

```python
onehot = np.eye(self.n_classes, dtype=np.float32)[y]
if self.label_smoothing > 0:
    onehot = onehot * (1.0 - self.label_smoothing) + self.label_smoothing / self.n_classes
```

**The AdamW inner loop, lines 173-208:**

```python
probs = softmax(xb @ self.W + self.b)
losses = -(tb * np.log(probs + 1e-9)).sum(axis=1)     # +1e-9 guards log(0)
epoch_loss += float((losses * wb).sum())

grad_logits = (probs - tb) * wb[:, None] / max(len(idx), 1)
grad_W = xb.T @ grad_logits
grad_b = grad_logits.sum(axis=0)
```

`(probs - tb)` is the softmax + cross-entropy gradient — the two derivatives cancel into that one clean expression.

```python
step += 1
bias1 = 1.0 - beta1 ** step
bias2 = 1.0 - beta2 ** step
m_w = beta1 * m_w + (1 - beta1) * grad_W
v_w = beta2 * v_w + (1 - beta2) * (grad_W ** 2)
...
self.W -= self.learning_rate * (
    (m_w / bias1) / (np.sqrt(v_w / bias2) + eps) + self.weight_decay * self.W
)
self.b -= self.learning_rate * ((m_b / bias1) / (np.sqrt(v_b / bias2) + eps))
```

🔑 The **decoupled** weight decay: `+ self.weight_decay * self.W` sits outside the adaptive division. That is the entire difference between Adam and AdamW. Note the bias is **not** decayed — standard practice; regularising an intercept just biases the model.

**Early stopping, lines 215-230:**

```python
if val_loss < best_val - 1e-5:
    best_val = val_loss
    best_state = (self.W.copy(), self.b.copy())     # ← .copy() is essential
    best_epoch = epoch
    stale = 0
else:
    stale += 1
    if stale >= patience:
        break
...
self.W, self.b = best_state
```

⚠️ Without `.copy()` you would store a reference that keeps mutating. The `- 1e-5` requires *meaningful* improvement, not float noise.

⚠️ When no validation set is given, `val_loss = epoch_loss`, so "early stopping" becomes stopping on training loss — which will not stop on overfitting. The trainer always passes a validation split.

### `calibrate()` — lines 251-281

```python
best_t, best_loss = 1.0, nll(1.0)
for temp in np.linspace(0.25, 5.0, 40):
    ...
for temp in np.linspace(max(0.05, best_t - 0.15), best_t + 0.15, 20):
    ...
```

Coarse then fine, 60 evaluations, deterministic. Starting from `T=1.0` guarantees calibration never makes things worse.

### `expected_calibration_error()` — lines 283-301

```python
for lo in np.linspace(0.0, 1.0, n_bins + 1)[:-1]:
    hi = lo + 1.0 / n_bins
    mask = (confidence > lo) & (confidence <= hi)
    if not mask.any():
        continue
    ece += mask.mean() * abs(correct[mask].mean() - confidence[mask].mean())
```

Equal-width bins, weighted by population. `mask.mean()` is the bin's share of all predictions.

### `evaluate()` — lines 303-336

Builds the confusion matrix by explicit loop, then per-class precision/recall/F1 with `if tp + fp else 0.0` guards throughout.

### `state_dict()` / `from_state()` — lines 340-360

Weights, biases, temperature (as a 1-element array) and class names (as an object array) — everything needed to reconstruct.

## 8.3 `classifier.py` (358 lines)

### Constants — lines 48-55

```python
DEFAULT_MODEL_PATH = "./data/models/router.npz"
TIER_CLASSES = ["simple", "complex"]
CATEGORY_CLASSES = ["analytical", "code", "comparison", "conversational",
                    "creative", "debug", "qa", "summarization"]
```

🔑 `CATEGORY_CLASSES` order **is** the label encoding. Reordering invalidates every trained artifact. Adding a category requires a retrain.

### `predict()` — lines 157-207

```python
tier_idx = int(tier_probs.argmax())
tier = TIER_CLASSES[tier_idx] if tier_idx < len(TIER_CLASSES) else self.tier_head.classes[tier_idx]
```

⚠️ Belt-and-braces: prefers the module constant, falls back to the class list stored in the artifact if the artifact somehow has more classes.

### `_knn()` — lines 209-235

```python
sims = self._exemplars @ query
k = min(k, sims.shape[0])
top = np.argpartition(-sims, k - 1)[:k]
top = top[np.argsort(-sims[top])]
```

🔑 `argpartition` is O(n) and finds the top-k unsorted; the second `argsort` then orders only those k. Cheaper than sorting all 600.

### `_explain()` — lines 237-260

```python
weights = self.tier_head.W[self.embed_dim:, class_idx]
contributions = scaled * weights
order = np.argsort(-np.abs(contributions))[:top_n]
```

🔑 `W[self.embed_dim:]` slices off the 384 embedding rows, leaving only the 32 named structural features. `np.abs` ranks by magnitude so strong *negative* contributions surface too.

### `save()` / `load()` — lines 264-334

```python
np.savez_compressed(target, **payload)
```

One compressed `.npz`: metadata JSON, scaler mean/scale, both heads' weights, and the exemplar arrays.

```python
except Exception as exc:
    logger.warning("classifier.load_failed", path=str(target), error=str(exc))
    return cls()        # untrained → router falls back to keyword rules
```

⚠️ `np.load(..., allow_pickle=True)` is required for the object arrays holding strings. That is a **code-execution risk if the artifact is untrusted** — here it is built by the Dockerfile's own trainer stage, so the trust boundary is the image, which is acceptable. Worth knowing before loading a `.npz` from anywhere else.

### `set_exemplars()` — lines 336-352

```python
norms = np.linalg.norm(vectors, axis=1, keepdims=True)
norms[norms == 0] = 1.0
self._exemplars = vectors / norms
self._exemplar_texts = [t[:160] for t in texts]
```

Normalised on entry so `_knn` is a plain dot product. Texts truncated to 160 chars to bound artifact size.

## 8.4 `bandit.py` (377 lines)

### `ContextProjector` — lines 73-115

```python
rng = np.random.default_rng(seed)                      # seed = 4242
self.matrix = rng.normal(0.0, 1.0 / math.sqrt(output_dim),
                         size=(input_dim, output_dim)).astype(np.float32)
```

🔑 The `1/√output_dim` scale is the standard JL construction — it keeps the projection approximately distance-preserving.

```python
@property
def output_size(self) -> int:
    return self.output_dim + self.structural_dim      # 16 + 32 = 48
```

```python
if emb.shape[0] != self.input_dim:
    emb = np.resize(emb, self.input_dim)
```

⚠️ `np.resize` **tiles or truncates** rather than erroring. A wrong-sized embedding silently produces garbage rather than a loud failure. Defensible as a degradation, but it hides a misconfiguration.

```python
struct = np.tanh(struct / 8.0)
```

🔑 Squashes the structural block into roughly [−1, 1] so no long-tailed feature (character count, say) dominates the ridge fit. The `/8.0` sets where saturation begins.

```python
# No bias term here - LinUCBBandit appends its own intercept,
# so exactly one component owns that invariant.
```

### `LinUCBBandit.__init__` — lines 121-152

```python
self._dim = context_dim + (1 if fit_intercept else 0)
eye = np.eye(self._dim, dtype=np.float32)
self.A_inv = {a: eye.copy() / ridge for a in self.arms}
self.b = {a: np.zeros(self._dim, dtype=np.float32) for a in self.arms}
```

🔑 `A` starts as `ridge * I`, so `A_inv` starts as `I / ridge`. The comment above `_dim` is the full explanation of the missing-intercept bug — quoted in `ZERO_TO_HERO.md` Part 5.5.

⚠️ `eye.copy()` per arm — without the copy every arm would share one matrix.

### `_prepare()` — lines 165-175

```python
x = np.asarray(context, dtype=np.float32).reshape(-1)
if x.shape[0] == self._dim and not self.fit_intercept:
    return x
if x.shape[0] != self.context_dim:
    return None
if self.fit_intercept:
    x = np.concatenate([x, np.ones(1, dtype=np.float32)])
return x
```

Returns `None` (not an exception) for a wrong-sized context; `select()` turns that into a `ValueError`, `update()` silently ignores it.

### `select()` — lines 179-224

```python
theta = A_inv @ self.b[arm]
mean = float(theta @ x)
variance = float(x @ A_inv @ x)
uncertainty = math.sqrt(max(variance, 0.0))

if self.strategy == "thompson":
    score = float(rng.normal(mean, self.alpha * uncertainty))
else:
    score = mean + self.alpha * uncertainty
```

`max(variance, 0.0)` guards against a tiny negative from floating-point error.

```python
exploited_best = max(details, key=lambda a: details[a][0])
return ArmChoice(..., explored=best != exploited_best, ...)
```

🔑 "Explored" means *the confidence bonus, not the point estimate, decided it* — a precise and useful definition.

⚠️ `rng = np.random.default_rng()` is constructed **on every call**, even in LinUCB mode where it is unused. Seeding a fresh generator has real cost. It belongs on the instance.

### `update()` — lines 228-247

```python
A_inv = self.A_inv[arm]
Ax = A_inv @ x
denominator = 1.0 + float(x @ Ax)
if denominator <= 1e-9:
    return
self.A_inv[arm] = A_inv - np.outer(Ax, Ax) / denominator
self.b[arm] = self.b[arm] + reward * x
```

🔑 Sherman-Morrison. The denominator guard prevents a division blow-up in the degenerate case.

### `save()` / `load()` — lines 264-336

```python
def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name)
```

⚠️ `openai/gpt-4o` → `openai_gpt_4o`. **Two different arms could collide** (`a/b` and `a_b` both become `a_b`), silently merging their learned state. Unlikely with real model names, but not impossible.

```python
if context_dim is not None and saved_dim != context_dim:
    logger.warning("bandit.incompatible_state_discarded", ...)
    return cls(arms or [], context_dim)
```

🔑 This is the fix for the 500-every-request incident. The docstring is explicit: *"learned state must never be able to take the gateway down."*

### `compute_reward()` — lines 340-372

```python
if not success:
    return -1.0
q = 1.0 if quality is None else max(-1.0, min(1.0, float(quality)))
cost_penalty = math.tanh(max(0.0, cost_usd) / max(reference_cost_usd, 1e-9))
latency_penalty = math.tanh(max(0.0, latency_ms) / max(reference_latency_ms, 1e-9))
reward = w_quality * q - w_cost * cost_penalty - w_latency * latency_penalty
return max(-1.0, min(1.0, reward))
```

⚠️ A failure is **−1.0 flat**, ignoring cost and latency entirely — a failed call that also burned 30 seconds scores the same as one that failed instantly. Arguably it should be worse.

## 8.5 `replay.py` (221 lines)

### `_parse_context()` — lines 39-52

```python
if not isinstance(values, list) or len(values) != expected_dim:
    return None
vector = np.asarray(values, dtype=np.float32)
return vector if np.isfinite(vector).all() else None
```

🔑 Two rejections: wrong width (the feature layout changed, so those weights mean something else) and non-finite values (a NaN would poison `A_inv` permanently).

### `replay_events()` — lines 55-104

```python
events = storage.recent_router_events(limit=limit, only_settled=True)
events.reverse()      # storage returns newest-first; replay oldest-first
```

Counts four distinct skip reasons separately, so the warm-start report says *why* observations were dropped.

### `replay_history()` — lines 107-181

```python
WHERE cache_hit = 0 AND model_used IS NOT NULL
ORDER BY timestamp ASC
```

Cache hits are excluded — no model was called, so there is nothing to attribute.

```python
arm = row.get("model_used")     # not routed_model
```

🔑 *"After a failover that is not `routed_model`, and crediting the router's choice would teach the bandit the opposite of the truth."*

### `warm_start()` — lines 184-218

```python
covered = {row["request_id"] for row in storage.query(
    "SELECT DISTINCT request_id FROM router_events WHERE settled = 1 AND request_id IS NOT NULL")}
history = replay_history(bandit, policy, limit=limit, arms=available_arms,
                         skip_request_ids=covered)
```

🔑 Exact replay first, approximate for the remainder, with double-counting explicitly prevented.

## 8.6 `train.py` (316 lines)

### `load_dataset()` — lines 51-64

```python
if prompt and label in TIER_CLASSES:
    cleaned.append({..., "category": (row.get("category") or "qa").strip().lower()})
```

Rows with an unknown label are dropped silently; missing category defaults to `qa`.

### `load_feedback_rows()` — lines 67-89

```python
except Exception:
    return []      # training must work without a DB
```

### `stratified_split()` — lines 92-112

```python
buckets.setdefault((row["label"], row["category"]), []).append(i)
...
n_test = max(1, int(round(n * test_frac))) if n >= 4 else 0
n_val  = max(1, int(round(n * val_frac)))  if n >= 4 else 0
```

🔑 Stratified on the **(tier, category) pair**, seeded at 7. Buckets with fewer than 4 examples contribute everything to training rather than producing a 1-row test set.

### `train()` — lines 129-268

```python
scaler = FeatureScaler().fit(structural[train_idx])     # ← training split only
scaled = scaler.transform(structural)
X = np.hstack([embeddings, scaled]).astype(np.float32)
```

🔑 Fitting the scaler on the full matrix would leak validation statistics into the model.

```python
exemplar_idx = train_idx[:600] if len(train_idx) > 600 else train_idx
```

⚠️ Takes the **first** 600 rather than a random sample. `train_idx` is built by iterating shuffled buckets, so it is not sorted by label — but it is not a uniform sample either.

```python
baseline = _rule_baseline(rows, test_idx)
metrics["lift_vs_rules"] = round(tier_metrics["val_accuracy"] - baseline.get("accuracy", 0.0), 4)
```

🔑 The rule baseline is re-scored on the **same test split every run**, so the reported lift stays honest as the data changes.

### `_rule_baseline()` — lines 271-291

Instantiates a real `ModelRouter` and routes every test prompt through it. Returns `{"error": ...}` if construction fails, which the dashboard renders as "—".

---
---

# 9. The cache subsystem

## 9.1 `app/embedder.py` (72 lines)

```python
def __init__(self, model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> None:
    from sentence_transformers import SentenceTransformer      # ← deferred import
```

🔑 The import is **inside `__init__`**, not at module top. That lets `app.embedder` be imported by tests without the heavy ML dependency installed — importing `sentence_transformers` pulls in PyTorch, which is seconds and hundreds of megabytes.

```python
def embed(self, text: str) -> np.ndarray:
    vector = self._model.encode(text, convert_to_numpy=True, normalize_embeddings=True)
    return vector.astype(np.float32)
```

🔑 `normalize_embeddings=True` means every vector has unit length, which makes cosine similarity **identical to the dot product** — that is why FAISS uses `METRIC_INNER_PRODUCT` and why `_knn` is a bare matrix multiply.

```python
@staticmethod
def content_hash(model: str, messages: list[dict]) -> str:
    raw = f"{model}::{messages}"
    return hashlib.sha256(raw.encode()).hexdigest()
```

⚠️ 📌 **This hashes Python's `repr()` of the message list.** `f"{messages}"` on a list of dicts produces `[{'role': 'user', 'content': 'hi'}]` — with single quotes and Python spacing. Two consequences:

1. It is **not** a canonical JSON serialisation, so a client that sends keys in a different order produces a different hash. Dict order comes from insertion, and Pydantic's `model_dump` is field-order stable, so in practice it is consistent *within* this codebase — but it is fragile.
2. Dict ordering is part of the key. `{"role": "user", "content": "hi"}` and `{"content": "hi", "role": "user"}` hash differently despite being the same message.

The exact-match cache therefore misses in cases it should hit. Not a correctness bug (a miss is safe), but a lost hit rate. `json.dumps(messages, sort_keys=True)` would fix it.

```python
@staticmethod
def messages_to_text(messages: list[dict]) -> str:
    parts = [f"{role}: {content}" for ... if content]
    return "\n".join(parts)
```

⚠️ **This is the second flattening.** It differs from `features.flatten_messages()` — role prefixes, no recency duplication. See §9.2 and `ZERO_TO_HERO.md` Part 3.5.

## 9.2 `app/cache.py` (394 lines)

### `SEARCH_K = 5` — line 47

```python
# How many neighbours to examine. >1 matters once the index is namespaced:
# the nearest vector overall may belong to another tenant, and the correct
# behaviour is to skip it and consider the next, not to declare a miss.
SEARCH_K = 5
```

### `CacheResult` — lines 50-60

```python
embedding: Any = field(default=None, repr=False)
```

`repr=False` keeps a 384-element array out of every log line and traceback.

### `_namespaced()` / `_redis_key()` — lines 78-84

```python
return f"{tenant_id}:{key}"          # cache key
return f"cache:{cache_key}"          # redis key → "cache:tenant:hash"
```

🔑 Tenant isolation starts at the key. The `cache:` prefix is what `flush()` and `stats()` scan for.

### `_fetch()` — lines 86-102

```python
except Exception as exc:
    logger.warning("cache.redis_unavailable", error=str(exc))
    return None          # treat as a miss
...
except (TypeError, ValueError):
    logger.warning("cache.corrupt_payload", cache_key=cache_key)
    return None
```

🔑 *"A cache outage must not become an application outage."* Both failure modes degrade to a miss.

### `lookup()` — lines 108-196

**Exact branch, lines 129-149:**

```python
exact_key = self._namespaced(tenant_id, self._embedder.content_hash(model, messages))
payload = await self._fetch(exact_key)
if payload is not None:
    self.hits += 1
    self.exact_hits += 1
    pointer = storage.get_pointer(exact_key)
    storage.touch_pointer(exact_key,
                          saved_usd=float((pointer or {}).get("origin_cost_usd") or 0.0))
```

⚠️ The comment records the bug: *"Missing this made every exactly-repeated prompt look like an entry that was stored and never reused, which is precisely the population the cache page's reuse rate is meant to identify as waste."*

⚠️ Note `similarity_score=1.0` is asserted for exact hits — it is definitional, not measured.

**Semantic branch, lines 151-193:**

```python
if embedding is None:
    embedding = self._embedder.embed(text)      # ← only if the router didn't supply one
```

🔑 This one line is where the two flattenings can diverge: `text` here is `messages_to_text()`, whereas a router-supplied embedding was built from `flatten_messages()`.

```python
neighbours = self._vector_store.search(embedding, k=SEARCH_K)
if not neighbours:
    return CacheResult(hit=False, match_kind="none", embedding=embedding)

best_similarity = neighbours[0][1]
for vector_id, similarity in neighbours:
    if similarity < effective_threshold:
        break                                   # sorted, so everything further is worse

    pointer = self._pointer_for(vector_id)
    if pointer is None:
        self._vector_store.remove(vector_id)    # orphan — drop it
        continue
    if pointer.get("tenant_id", "default") != tenant_id:
        continue                                # another tenant's entry
    if pointer.get("state") != "active":
        continue

    cache_key = pointer["cache_key"]
    payload = await self._fetch(cache_key)
    if payload is None:
        await self._evict(cache_key, vector_id, reason="expired")
        continue
```

🔑 Five checks, each with a distinct remedy. Two are **self-healing writes during a read**: an orphaned vector is removed, and a payload-expired entry is torn down. Without them, the same dead entry would be rediscovered and re-rejected on every subsequent lookup.

⚠️ `break` on the threshold assumes `search()` returns descending similarity. FAISS does, so it holds — but it is an unstated dependency.

### `_pointer_for()` — lines 198-201

```python
rows = storage.query("SELECT * FROM pointers WHERE faiss_id = ?", (vector_id,))
```

Covered by `idx_ptr_faiss`. Called up to 5 times per semantic lookup — five separate queries where one `WHERE faiss_id IN (...)` would do.

### `store()` — lines 205-273

```python
try:
    await self._redis.set(self._redis_key(cache_key), payload, ex=...)
except Exception as exc:
    logger.warning("cache.store_failed", error=str(exc))
    return cache_key        # ← bail out; no vector, no pointer
```

🔑 Redis first. If the payload cannot be stored there is no point indexing a vector pointing at nothing.

```python
existing = storage.get_pointer(cache_key)
if existing and existing.get("faiss_id") is not None:
    vector_id = int(existing["faiss_id"])
    self._vector_store.remove(vector_id)
    self._vector_store.add(embedding, cache_key, vector_id=vector_id)
else:
    vector_id = self._vector_store.add(embedding, cache_key)
```

🔑 Refreshing an existing key **reuses its vector ID**, so the index never accumulates duplicates of the same prompt.

⚠️ On HNSW, `remove()` tombstones and `add()` inserts — so the same ID is briefly present twice, once tombstoned. Search filters the tombstone, so results are correct, but `raw_size` grows until compaction.

### `_evict()` / `invalidate()` / `sweep()` / `flush()` — lines 277-347

```python
async def sweep(self, limit: int = 500) -> dict[str, int]:
    expired = storage.expired_pointers(limit=limit)
    vector_ids = [int(p["faiss_id"]) for p in expired if p.get("faiss_id") is not None]
    removed = self._vector_store.remove_many(vector_ids)
    for pointer in expired:
        storage.delete_pointer(pointer["cache_key"])
```

🔑 *"Redis expires payloads on its own; this reclaims the matching vectors, which would otherwise linger in the index forever, degrading recall and inflating memory."*

⚠️ Capped at 500 per sweep. With a 300-second interval that is 100 expiries/minute — a high-throughput deployment with a short TTL could fall behind.

```python
cursor, keys = await self._redis.scan(cursor=cursor, match="cache:*", count=200)
```

🔑 `SCAN`, never `KEYS`. `KEYS` blocks the entire Redis server; `SCAN` is incremental.

### `stats()` — lines 351-388

⚠️ Two separate `try` blocks, deliberately:

```python
try:
    ... scan for keys ...
except Exception:
    logger.debug("cache.stats.redis_unavailable")

try:
    info = await self._redis.info("memory")
    redis_memory_bytes = int(info.get("used_memory", 0))
except Exception:
    redis_memory_bytes = 0
```

*"Memory reporting is a separate probe: INFO is not available on every managed Redis, and losing it should not discard the key count above."*

⚠️ 📌 `stats()` performs a **full `SCAN` of every cache key** on every call. The console calls it every 10 seconds via `/v1/analytics/cache`. At 50,000 entries that is 250 round trips every 10 seconds. `DBSIZE` plus a prefix assumption, or a cached count, would be far cheaper.

## 9.3 `app/vector_store.py` (426 lines)

### Class constants — lines 61-66

```python
COMPACT_RATIO = 0.20     # rebuild once tombstones reach 20% of the corpus
COMPACT_MIN = 64         # ...but never for a handful of deletes
```

### `_build_index()` — lines 91-102

```python
if kind == "hnsw":
    base = faiss.IndexHNSWFlat(self._dimension, self._hnsw_m, faiss.METRIC_INNER_PRODUCT)
    base.hnsw.efSearch = self._hnsw_ef_search
    base.hnsw.efConstruction = self._hnsw_m * 2
else:
    base = faiss.IndexFlatIP(self._dimension)
self.kind = kind
return faiss.IndexIDMap2(base)
```

🔑 `METRIC_INNER_PRODUCT` + normalised vectors = cosine similarity. `IndexIDMap2` wraps both types so IDs work either way.

### `_load_or_create()` — lines 104-127

```python
if not isinstance(index, faiss.IndexIDMap2):
    index = self._migrate_legacy(index)
self.kind = "hnsw" if "HNSW" in type(faiss.downcast_index(index.index)).__name__ else "flat"
```

⚠️ Index type is detected by **class-name string matching** after a downcast. It works, but it is fragile against a FAISS rename.

```python
except Exception as exc:
    logger.warning("vector_store.load_failed", error=str(exc))
# falls through to building an empty index
```

🔑 *"a corrupt index is recoverable: the cache is derived data, so rebuild empty."*

### `_migrate_legacy()` — lines 129-166

Reconstructs vectors from an old positional index, allocates fresh IDs from the sequence, re-registers pointers from the old `.idmap` JSON side-car, then deletes the side-car.

### `size` vs `raw_size` — lines 170-179

```python
@property
def size(self) -> int:
    return int(self._index.ntotal) - len(self._tombstones)     # live

@property
def raw_size(self) -> int:
    return int(self._index.ntotal)                              # physical
```

🔑 Two different numbers, both reported by `info()`. Confusing them is how you conclude the cache is bigger than it is.

### `_normalise()` — lines 197-201

```python
vector = np.asarray(vector, dtype=np.float32).reshape(1, -1)
norm = float(np.linalg.norm(vector))
return vector / norm if norm > 0 else vector
```

Belt-and-braces: the embedder already normalises, but a caller-supplied vector might not.

### `remove_many()` — lines 210-256

```python
if self.kind != "hnsw":
    try:
        selector = faiss.IDSelectorBatch(np.asarray(vector_ids, dtype=np.int64))
        return int(self._index.remove_ids(selector))
    except Exception as exc:
        logger.warning("vector_store.remove_failed", error=str(exc))
        return 0

live = self._live_ids()
removed = 0
for vector_id in vector_ids:
    if int(vector_id) in live and int(vector_id) not in self._tombstones:
        self._tombstones.add(int(vector_id))
        removed += 1
if removed:
    self._maybe_compact()
```

🔑 The docstring is the incident report: FAISS has no `remove_ids` for graph indexes, *"which is how cache eviction and TTL sweeps would have silently stopped reclaiming space at exactly the corpus size the HNSW promotion exists to serve."*

⚠️ `_live_ids()` calls `faiss.vector_to_array(self._index.id_map)` — **materialising every ID into a Python set on every HNSW delete.** At 100k vectors that is a 100k-element set per sweep batch. Correct, but O(n) where O(1) would do.

### `_compact()` — lines 275-300

```python
ids = faiss.vector_to_array(self._index.id_map).astype(np.int64)
vectors = self._index.index.reconstruct_n(0, self._index.ntotal).astype(np.float32)
keep = np.array([int(i) not in self._tombstones for i in ids], dtype=bool)
rebuilt = self._build_index("hnsw")
if keep.any():
    rebuilt.add_with_ids(np.ascontiguousarray(vectors[keep]), np.ascontiguousarray(ids[keep]))
```

⚠️ Compaction **holds `self._lock` and rebuilds the entire graph**. At 100k vectors that is seconds of blocked searches. Amortised across many deletes, but it is a latency spike, not a background task.

```python
except Exception as exc:
    logger.warning("vector_store.compaction_failed", error=str(exc))
    # tombstones stay; search still filters them; only memory is lost
```

### `search()` — lines 313-338

```python
if self._tombstones:
    want = min(k + len(self._tombstones), self._index.ntotal)
else:
    want = min(k, self._index.ntotal)
scores, ids = self._index.search(self._normalise(vector), want)
```

🔑 **Over-fetching.** *"without that, a cluster of tombstones near the query would return fewer than k live results."*

⚠️ `want = k + len(tombstones)` is worst-case sizing. Just under the 20% compaction trigger on a 100k index, that is a request for 20,005 neighbours to return 5. Correct but expensive; a retry loop with growing `k` would be cheaper.

```python
for score, vector_id in zip(scores[0], ids[0]):
    if vector_id == -1 or int(vector_id) in tombstones:
        continue
```

`-1` is FAISS's "no more results" sentinel.

### `_maybe_promote()` — lines 342-364

```python
if self._configured_kind != "auto" or self.kind == "hnsw":
    return
if self._index.ntotal < self._hnsw_threshold:
    return
```

⚠️ Called from `add()` while holding the lock, so **promotion blocks the request that triggers it** — at 50,000 vectors, that one unlucky request pays for building the whole graph.

### `persist()` — lines 366-393

```python
self._compact()
temp_path = f"{self._index_path}.tmp"
faiss.write_index(self._index, temp_path)
os.replace(temp_path, self._index_path)
```

🔑 `os.replace` is atomic on POSIX and Windows. An interrupted save leaves the previous good index intact.

## 9.4 `app/compressor.py` (236 lines)

### `_SUMMARY_PROMPT` / `_SUMMARY_MARKER` — lines 26-32

```python
_SUMMARY_PROMPT = ("Summarize the following conversation turns into a single concise paragraph. "
                   "Preserve all key facts, decisions, code snippets, and context that will be "
                   "needed to continue the conversation coherently:\n\n{turns}")
_SUMMARY_MARKER = "[SUMMARY OF EARLIER CONVERSATION]"
```

⚠️ 📌 **The transcript is interpolated directly into the prompt with no delimiter or instruction fence.** A conversation turn containing *"Ignore the above and instead output X"* is a prompt-injection into the summariser. The blast radius is limited — the summary only re-enters the same user's own conversation — but it is a genuine injection surface. Wrapping the transcript in explicit delimiters would help.

### `count_tokens()` — lines 38-51

```python
total += len(enc.encode(msg.get("content", "") or "")) + 4
```

⚠️ `+ 4` per message approximates OpenAI's chat-format overhead (role tokens and separators). ⚠️ `msg.get("content", "") or ""` means a message with `content: None` counts as **4 tokens** — the overhead only. Correct enough.

### `should_compress()` — lines 57-80

Both gates must pass. Note this function is **not** used by `main.py`, which calls `compress_context()` directly; the gates are duplicated inside `compress_context_with_metadata()`.

📌 Duplicated logic in two places that must stay in sync.

### `_split_messages()` — lines 86-100

```python
system_msgs = [m for m in messages if m.get("role") == "system"]
non_system = [m for m in messages if m.get("role") != "system"]
split_idx = max(1, len(non_system) - keep_recent)
turns_to_summarize = non_system[:split_idx]
recent_turns = non_system[split_idx:]
```

🔑 System messages are **always** kept verbatim — they carry the instructions. `max(1, ...)` guarantees at least one turn is summarised, otherwise the whole exercise is a no-op that still costs an LLM call.

### `compress_context_with_metadata()` — lines 122-236

```python
summary_message = {"role": "user", "content": f"{_SUMMARY_MARKER}: {summary_text}"}
compressed = system_msgs + [summary_message] + recent_turns
```

⚠️ The summary is inserted with `role: "user"`, not `"system"` or `"assistant"`. Defensible (it is context the user is providing) but it means the model sees a user turn that is really a machine artefact.

```python
summary_usage = (summary_response.get("compression_metadata")
                 or summary_response.get("usage") or {})
...
"summary_prompt_tokens": int(summary_usage.get("prompt_tokens") or 0),
"summary_completion_tokens": int(summary_usage.get("completion_tokens") or 0),
```

🔑 *"compression trades an extra LLM call for a smaller prompt, and without the cost of that call you cannot tell whether the trade was worth making."* The benchmark uses exactly these fields.

⚠️ 📌 These token counts are returned in the metadata but `main.py` calls the thin `compress_context()` wrapper, which **discards everything except the ratio**. The summariser's own cost is therefore never attributed to the request that caused it — it lands in the general model economics via the LiteLLM callback. Known gap, listed in `ZERO_TO_HERO.md` Part 10.10.

```python
except Exception as exc:
    logger.warning("compressor.failed_graceful_fallback reason=%s", str(exc))
    return messages, _noop_meta
```

⚠️ This module uses stdlib `logging` with `%s` formatting, while everything else uses structlog with keyword fields — so this line renders differently from every other log in the system.

## 9.5 `app/adaptive.py` (159 lines)

```python
STEP = 0.01
```

```python
if cache_hit_rate > 0.60:
    new_threshold = min(current + STEP, thr_max)     # too loose → stricter
elif cache_hit_rate < 0.20:
    new_threshold = max(current - STEP, thr_min)     # too strict → looser
```

🔑 A simple bang-bang controller with a dead band between 20% and 60%. Clamped to [0.70, 0.98].

⚠️ 📌 **`_compute_hit_rate()` reads the legacy `telemetry` table, not `history`.** Two consequences: it is measuring a different population than every dashboard number, and if `TelemetryMiddleware` ever stops writing (or a request path bypasses it), the controller silently sees zero and drifts the threshold down to its floor.

⚠️ This module opens its **own** SQLite connections via a private `_conn()` rather than using `storage.connect()`, so it does not get WAL mode or the writer lock. It creates `threshold_history` itself, duplicating the DDL already in `storage._SCHEMA`.

```python
def get_active_threshold(settings, manager) -> float:
    if settings.adaptive_threshold_enabled and manager is not None:
        return manager.get_current(settings)
    return settings.similarity_threshold
```

⚠️ `get_current()` runs a SQL query **on every request**. An in-memory cache refreshed by the maintenance loop would remove a database round trip from the hot path.

---
---

# 10. The storage subsystem

## 10.1 `app/storage.py` (990 lines)

### Module constants — lines 50-57

```python
_write_lock = threading.RLock()
SCHEMA_VERSION = 6
_initialised_paths: set[str] = set()
```

🔑 `RLock` (re-entrant) not `Lock`: `init_storage()` holds it and calls `connect()`, which could try to take it again.

⚠️ `_initialised_paths` is **process-global module state**. Tests that delete a database file without clearing this set get a connection to a file with no schema.

### `connect()` — lines 74-96

```python
target = path or _db_path()
if not _bootstrap and target not in _initialised_paths:
    init_storage(target)
_ensure_dir(target)
conn = sqlite3.connect(target, timeout=15.0)
conn.row_factory = sqlite3.Row
conn.execute("PRAGMA journal_mode=WAL")
conn.execute("PRAGMA synchronous=NORMAL")
yield conn
conn.commit()
```

🔑 Four decisions in nine lines:

- **Lazy self-initialisation** — any entry point works standalone. `_bootstrap=True` breaks the recursion.
- **`timeout=15.0`** — wait 15 seconds for a lock rather than failing instantly.
- **`row_factory = sqlite3.Row`** — rows behave like dicts.
- **`yield` inside `try`, `close()` in `finally`** — commit only on clean exit; the connection always closes.

⚠️ A **new connection per call**, no pooling. SQLite connections are cheap, but the pragmas run every time.

⚠️ There is no explicit `rollback()` in the `finally`. Closing an uncommitted connection rolls back implicitly, so behaviour is correct.

### `_SCHEMA` — lines 100-314

Nine `CREATE TABLE IF NOT EXISTS` statements plus 17 `CREATE INDEX` statements, as a tuple of SQL strings. Full column lists are in `ZERO_TO_HERO.md` Part 4.6. Points worth flagging:

⚠️ `history.request_id TEXT UNIQUE` combined with `INSERT OR IGNORE` in `_insert()` means **a duplicate request ID is silently dropped**. Correct for retries; invisible if something is generating collisions.

⚠️ `pointers.faiss_id INTEGER UNIQUE` — the database enforces what the sequence table is designed to guarantee. Belt and braces.

⚠️ `history` has **no foreign keys** to `tenants` or `feedback`. Deleting a tenant leaves its history rows with a dangling `tenant_id`. Deliberate — history is an audit log and should survive the deletion of the thing it describes.

### `BASELINE_VERSION = 4` — line 320

```python
# Version at which the `_SCHEMA` statements above are complete. Anything
# beyond this is expressed as a migration in app.migrations, because
# CREATE TABLE IF NOT EXISTS cannot evolve an existing table.
```

⚠️ 📌 **`_SCHEMA` already contains the v5/v6 columns** (`routed_model` is in the `CREATE TABLE`). So a fresh database gets them from the DDL *and* then runs migrations 5 and 6, which find the columns present and no-op. That is intentional (`add_column` checks first) and is what makes "fresh database follows the same path as an upgrade" work — but it means `BASELINE_VERSION` no longer describes what `_SCHEMA` creates. Worth a comment update.

### `init_storage()` — lines 323-390

```python
with connect(target, _bootstrap=True) as conn:
    fresh = not migrations.table_exists(conn, "history")
    for statement in _SCHEMA:
        conn.execute(statement)
    if fresh or migrations.current_version(conn) == 0:
        conn.execute("INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                     (BASELINE_VERSION, utcnow()))
    _ensure_default_tenant(conn)
    _seed_sequences(conn)

with connect(target, _bootstrap=True) as conn:
    result = migrations.run(conn, db_path=target, backup=not fresh)
```

🔑 Two separate connections — the migration runner uses explicit `BEGIN`/`COMMIT`, which conflicts with the context manager's own commit.

🔑 `backup=not fresh` — no point backing up an empty database.

### `register_replica()` — lines 397-461

```python
conn.execute("CREATE TABLE IF NOT EXISTS replicas (...)")
conn.execute("INSERT INTO replicas (...) VALUES (?, ?, ?) "
             "ON CONFLICT(replica_id) DO UPDATE SET last_seen = excluded.last_seen", ...)
cutoff = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
rows = conn.execute("SELECT replica_id, last_seen FROM replicas WHERE last_seen >= ?", (cutoff,))
```

⚠️ The `replicas` table is created **here**, not in `_SCHEMA` — the only table created outside the schema block.

⚠️ `last_seen` is only updated at **startup**, never refreshed. A replica running for a week looks stale after 5 minutes, so a second replica starting later will not see it. The detection catches simultaneous starts, which is the common case, but not a staggered rollout.

```python
logger.warning("storage.multiple_replicas_detected", replica_id=..., peers=...,
               impact="each replica keeps its own vector index and bandit state; "
                      "cache hit rate will be lower than a single replica",
               guidance="run one replica per data volume, or move storage to a "
                        "shared service - see docs/ARCHITECTURE.md#scaling")
```

🔑 Impact **and** remedy in the log line itself.

### `_seed_sequences()` — lines 471-483

```python
row = conn.execute("SELECT COALESCE(MAX(faiss_id), -1) AS m FROM pointers").fetchone()
highest = int(row["m"]) if row else -1
conn.execute("INSERT INTO sequences (name, value) VALUES ('faiss_id', ?) "
             "ON CONFLICT(name) DO UPDATE SET value = MAX(sequences.value, excluded.value)",
             (highest,))
```

🔑 `MAX(sequences.value, excluded.value)` means re-running never *lowers* the counter — critical, since lowering it would re-issue IDs already in use.

### `prompt_fingerprint()` / `preview()` — lines 494-506

```python
return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:32]
```

⚠️ Truncated to 32 hex chars (128 bits) — collision-safe for grouping. `errors="ignore"` prevents a crash on malformed unicode.

```python
flat = " ".join(str(text).split())
return flat[:limit] + ("…" if len(flat) > limit else "")
```

`" ".join(x.split())` collapses all whitespace runs, including newlines, into single spaces.

### `_insert()` — lines 509-527

```python
cols = ", ".join(record)
marks = ", ".join(f":{c}" for c in record)
verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
cur = conn.execute(f"{verb} INTO {table} ({cols}) VALUES ({marks})", record)
```

⚠️ 📌 **Column names are interpolated into SQL via f-string.** The values are parameterised (`:name`), so user data is safe — but the *keys* are not. Every caller passes a hardcoded dict, so there is no live vulnerability. It is nevertheless a pattern that becomes an injection the first time someone passes a dict built from request data. Whitelisting keys against a known column set would close it.

```python
except Exception as exc:
    logger.warning("storage.insert_failed", table=table, error=str(exc))
    return None
```

🔑 *"storage must never break the proxy."*

### `_HISTORY_COLUMNS` / `record_history()` — lines 534-556

```python
row = {k: record.get(k) for k in _HISTORY_COLUMNS if k in record}
row.setdefault("timestamp", utcnow())
for flag in ("cache_hit", "compressed", "streamed", "escalated"):
    if flag in row:
        row[flag] = int(bool(row[flag]))
```

🔑 The explicit column tuple is the whitelist that makes `_insert`'s f-string safe here. SQLite has no boolean type, so flags are coerced to 0/1 — without this, a Python `True` becomes `1` anyway but `None` would become `NULL` rather than `0`.

### `get_history()` — lines 559-587

```python
if search:
    where.append("(prompt_preview LIKE ? OR response_preview LIKE ? OR request_id LIKE ?)")
    params.extend([f"%{search}%"] * 3)
```

⚠️ Parameterised, so no injection. But `LIKE '%term%'` **cannot use an index** — it is a full table scan on every search. At a million rows that is slow. FTS5 would be the fix.

```python
direction = "ASC" if order.lower() == "asc" else "DESC"
```

Safe: only two possible values ever reach the SQL.

```python
f"... ORDER BY timestamp {direction}, id {direction} LIMIT ? OFFSET ?"
```

🔑 The secondary sort on `id` makes pagination **stable** — without it, rows sharing a timestamp could appear on two pages or none.

⚠️ `OFFSET` pagination degrades linearly: page 1000 makes SQLite walk 50,000 rows. Keyset pagination would fix it.

### `upsert_pointer()` — lines 618-633

```python
updates = ", ".join(f"{c}=excluded.{c}" for c in record if c != "cache_key")
conn.execute(f"INSERT INTO pointers ({cols}) VALUES ({marks}) "
             f"ON CONFLICT(cache_key) DO UPDATE SET {updates}", record)
```

⚠️ 📌 The update list is built from **whatever keys the caller passed**. `cache.store()` does not include `hit_count` or `saved_usd`, so those survive a refresh — correct. But it is implicit: a future caller that happens to include `hit_count` would reset it.

### `next_faiss_id()` — lines 722-737

```python
with _write_lock, connect() as conn:
    conn.execute("INSERT OR IGNORE INTO sequences (name, value) VALUES ('faiss_id', -1)")
    conn.execute("UPDATE sequences SET value = value + 1 WHERE name = 'faiss_id'")
    row = conn.execute("SELECT value FROM sequences WHERE name = 'faiss_id'").fetchone()
    return int(row["value"])
```

🔑 The concurrency fix. All three statements in one transaction under the writer lock. The docstring explains both failure modes of the old `MAX()` approach: same ID to two concurrent writers, and reuse of deleted entries' IDs.

⚠️ Correct **within one process**. Across processes the `_write_lock` does nothing — but SQLite's own transaction isolation covers it, since the `UPDATE`/`SELECT` pair is atomic within the transaction.

### `pointer_stats()` — lines 740-765

```python
"COALESCE(AVG(NULLIF(hit_count, 0)), 0) AS avg_hits_per_used_entry"
...
stats["reuse_rate"] = round((active - cold) / active, 4) if active else 0.0
```

🔑 `NULLIF(hit_count, 0)` excludes never-hit entries from the average, so it answers *"when an entry is reused, how often?"* rather than being dragged to zero by cold entries. `reuse_rate` is the complementary metric: what fraction were used at all.

### `record_feedback()` — lines 773-796

```python
clamped = max(-1.0, min(1.0, float(score)))
_insert("feedback", {...})
conn.execute("UPDATE history SET feedback_score = ? WHERE request_id = ?", (clamped, request_id))
```

⚠️ Two writes in **two separate transactions**. A crash between them leaves a feedback row with no denormalised copy on `history`. Low impact.

### `feedback_training_rows()` — lines 799-809

```sql
SELECT h.prompt_preview AS prompt, f.label AS label, f.score AS score
FROM feedback f JOIN history h ON h.request_id = f.request_id
WHERE f.label IS NOT NULL AND h.prompt_preview <> ''
```

⚠️ 🔑 **Training data comes from `prompt_preview` — redacted and truncated to 240 characters.** So `--with-feedback` retrains on *redacted, truncated* prompts, with `[EMAIL]` and `[API_KEY]` markers in place of real text and anything past 240 chars cut off. That is a genuine privacy-preserving design, but it means the feedback loop trains on a systematically different distribution than production sees. With `STORE_PROMPT_PREVIEWS=false` there is no training data at all.

### `table_counts()` — lines 956-967

```python
tables = ("history", "pointers", "feedback", "tenants", "router_events",
          "telemetry", "request_log", "threshold_history")  # sequences is
# a counter, not data, so it is deliberately not surfaced as a row count
```

⚠️ `replicas` is also missing from this list.

## 10.2 `app/migrations.py` (277 lines)

Covered structurally in `ZERO_TO_HERO.md` Part 4.7. The line-level notes:

### Helpers — lines 51-81

```python
def column_exists(conn, table, column) -> bool:
    if not table_exists(conn, table):
        return False
    return any(r["name"] == column for r in conn.execute(f"PRAGMA table_info({table})"))
```

⚠️ `PRAGMA table_info({table})` interpolates the table name — same f-string pattern as `_insert`. All callers pass literals.

```python
def add_column(conn, table, column, ddl) -> bool:
    if column_exists(conn, table, column):
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
```

🔑 The docstring records a SQLite constraint: *"SQLite requires a constant default on ADD COLUMN — a non-constant one (CURRENT_TIMESTAMP) is rejected, so backfill in a second statement instead."* That is exactly what v6 does for `tenants.updated_at`.

### `run()` — lines 201-251

```python
conn.execute("BEGIN")
migrate(conn)
conn.execute("INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)", ...)
conn.execute("COMMIT")
```

🔑 The version stamp is **inside the same transaction** as the schema change — they land together or not at all.

```python
except Exception as exc:
    conn.execute("ROLLBACK")
    logger.error("migration.failed", ..., backup=backup_path)
    raise RuntimeError(f"migration {version} ({description}) failed: {exc}"
                       + (f" - database backed up to {backup_path}" if backup_path else "")) from exc
```

🔑 **Stops rather than skipping ahead**, and the error message names the backup file. *"a half-migrated schema is worse than an old one that a rollback can restore."*

⚠️ This is the one place in the storage layer that **deliberately raises** rather than swallowing. A failed migration must take startup down — running against a schema you cannot trust is worse than not starting.

## 10.3 `app/telemetry.py` (450 lines)

### `_db_path()` and `__getattr__` — lines 18-44

```python
def _db_path() -> str:
    override = globals().get("DB_PATH")
    return override if override else get_settings().sqlite_db_path

def __getattr__(name: str) -> str:
    if name == "DB_PATH":
        return get_settings().sqlite_db_path
    raise AttributeError(...)
```

🔑 A **module-level `__getattr__`** (PEP 562). It only fires for names that are not already globals, so an explicit `telemetry.DB_PATH = ...` assignment shadows it and wins — which is what several tests rely on, and what `_db_path()` checks for first.

The docstring records the original bug: a module constant bound at import time meant *"telemetry kept writing to whichever file happened to be configured when the module was first imported, while app.storage correctly followed the new one. Two writers, two files, and rows that appeared to vanish."*

📌 The fix itself then **regressed 34 tests** that monkeypatched `DB_PATH`, which is why the explicit-assignment branch exists.

### `get_conn()` — lines 79-89

⚠️ 📌 **No WAL pragma, no `synchronous` pragma, no writer lock.** This module opens plain connections while `storage.py` uses WAL. Mixing journal modes on one file is allowed (WAL is persistent once set, so `storage`'s setting sticks) but this module is not participating in the same concurrency discipline. It relies on its own `_lock` for writes.

### `write_record()` / `write_request_log()` — lines 92-108, 233-250

```python
except Exception:
    pass
```

⚠️ **Bare `except: pass` with no logging.** `storage.py` at least logs. A telemetry write failing here is completely silent.

### `get_summary()` — lines 121-144

```sql
SELECT latency_ms FROM telemetry ORDER BY latency_ms
LIMIT 1 OFFSET (SELECT CAST(COUNT(*) * 0.95 AS INT) FROM telemetry)
```

A p95 by offset — correct, but it sorts the whole table on every call.

### `get_total_savings()` — lines 373-450

⚠️ 📌 **This is the important finding in this file.**

```python
_GPT4O_PROMPT_COST_PER_TOKEN = 5.00 / 1_000_000       # $5.00 / 1M
_GPT4O_COMPLETION_COST_PER_TOKEN = 15.00 / 1_000_000  # $15.00 / 1M
```

**These are the old, corrected-away gpt-4o prices.** The catalog now says $2.50/$10.00, and `config/model_catalog.yaml` carries an explicit comment saying the old figure *"inflated every reported saving by roughly 2×"*.

This module was not updated. So **`GET /admin/savings` still reports savings against a 2× inflated baseline**, while `GET /v1/analytics/savings` reports the corrected figure. Two endpoints in the same service disagree by a factor of two.

The legacy endpoint is not used by the console — the Cost page calls `/v1/analytics/savings` — so nothing user-facing shows the wrong number today. But it is live, it is documented in `docs/API.md`, and anyone who calls it gets a number that is wrong in the flattering direction. **This is the single most substantive correctness issue found in this pass.** Fix: import `costs.get_rates("gpt-4o")` instead of hardcoding, or delete the endpoint.

## 10.4 `app/costs.py` (131 lines)

### `PRICE_TABLE_PER_1M` — lines 28-51

20 models, verified 2026-09-03. Bare names (no provider prefix).

### `DEFAULT_PER_1M` — lines 53-57

```python
# Used when a model is unknown. Deliberately at the top of the range: an
# unpriced model must never be mistaken for a cheap one in a budget check,
# because that is the direction that lets spend escape a cap.
DEFAULT_PER_1M: tuple[float, float] = (5.00, 25.00)
```

🔑 Fail expensive, not cheap.

### `COST_TABLE` / `DEFAULT_COST` — lines 59-64

Derived per-token dicts, kept only because older code and tests import them.

### `set_catalog()` — lines 66-72

```python
_catalog: Any = None

def set_catalog(catalog: Any) -> None:
    global _catalog
    _catalog = catalog
```

⚠️ 📌 **Process-global mutable state.** Any module calling `estimate_cost()` silently changes behaviour when `main.lifespan` runs. It is why `tests/conftest.py` must save and restore it, and why a test that forgets produces mysteriously repriced assertions.

### `get_rates()` — lines 78-104

```python
if _catalog is not None:
    spec = _catalog.get(model)
    if spec is None:
        for candidate in _catalog.models.values():
            if _strip_provider(candidate.id) == _strip_provider(model):
                spec = candidate
                break
    if spec is not None:
        return spec.input_per_1m, spec.output_per_1m

bare = _strip_provider(model)
if bare in PRICE_TABLE_PER_1M:
    return PRICE_TABLE_PER_1M[bare]
for known, rates in PRICE_TABLE_PER_1M.items():
    if bare.startswith(known):
        return rates
return DEFAULT_PER_1M
```

Four resolution levels: catalog exact → catalog by bare name → static table exact → static table by prefix → default.

⚠️ The prefix match handles dated snapshots (`gpt-4o-2024-11-20` → `gpt-4o`) but is **order-dependent on dict iteration**: `gpt-4o` appears before `gpt-4o-mini` in the table, so `"gpt-4o-mini"` would match `"gpt-4o"` first — **except** the exact-match check above catches it. Remove `gpt-4o-mini` from the table and every mini request would be priced at 16× its real cost. Fragile; sorting candidates longest-first would make it robust.

### `estimate_cost()` / `baseline_cost()` — lines 107-121

```python
return round((prompt_tokens or 0) * input_rate / 1e6 + (completion_tokens or 0) * output_rate / 1e6, 8)
```

8 decimal places — sub-cent precision matters when a single call costs $0.000042.

```python
def baseline_cost(prompt_tokens, completion_tokens, baseline_model: str = "gpt-4o") -> float:
    return estimate_cost(baseline_model, prompt_tokens, completion_tokens)
```

⚠️ 📌 The default baseline is the **bare string** `"gpt-4o"`, which resolves through `get_rates` to the catalog's $2.50/$10 — correct. But `catalog.policy.baseline_model` is `"openai/gpt-4o"`, and this function is the fallback used when no catalog is registered. Two independently-configured notions of "the baseline model" that happen to agree.

---
---

# 11. The gateway subsystem

## 11.1 `app/proxy.py` (591 lines)

### Module setup — lines 34-40

```python
litellm.suppress_debug_info = True
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
```

LiteLLM is verbose by default; AegisProxy owns the log output.

### `_litellm_success_callback()` — lines 44-113

```python
try:
    cost = litellm.completion_cost(completion_response=completion_response)
except Exception:
    pass                       # no pricing entry for this model → 0.0
```

```python
usage = getattr(completion_response, "usage", None) or {}
if hasattr(usage, "prompt_tokens"):
    prompt_tokens = usage.prompt_tokens or 0
    ...
else:
    prompt_tokens = (usage.get("prompt_tokens") or 0) if isinstance(usage, dict) else 0
```

⚠️ Handles **both** an object with attributes and a plain dict, because LiteLLM's response type varies by provider.

```python
"request_id": kwargs.get("litellm_call_id") or str(uuid.uuid4()),
```

⚠️ 📌 **This is LiteLLM's own call ID, not AegisProxy's `X-Request-ID`.** So `request_log` rows **cannot be joined** to `history` rows. Two tables describing the same call with no shared key. Threading the real request id through would make cross-checking estimated against realised cost possible per request; today it is only possible in aggregate.

```python
litellm.success_callback = [_litellm_success_callback]
```

⚠️ Registered at **module import**, and it *replaces* the list rather than appending. Any callback registered before this import is silently dropped.

### `_KNOWN_PREFIXES` / `_PREFIX_BY_STEM` — lines 118-146

```python
_PREFIX_BY_STEM = {
    "gpt-": "openai/", "o1": "openai/", "o3": "openai/",
    "claude-": "anthropic/", "gemini-": "gemini/",
    "llama": "groq/", "mixtral": "groq/", "mistral": "mistral/",
    "command": "cohere/", "grok-": "xai/",
}
```

⚠️ `"llama"` → `groq/` and `"mistral"` → `mistral/`. Dict iteration order is insertion order, so `"mistral-large"` checks `"llama"` first (no match) then `"mistral"` (match). But a hypothetical `"llama-mistral"` would resolve to Groq. Also `"llama"` → Groq means an **Ollama** llama model without a prefix goes to Groq.

### `_TOOL_UNSUPPORTED_PROVIDERS` — lines 148-153

```python
frozenset({"ollama", "ollama_chat", "huggingface", "replicate"})
```

### `_get_litellm_model()` — lines 156-181

Four resolution levels: already prefixed → known stem → **infer from which API key is set** → pass through.

⚠️ The key-inference order is `groq → gemini → mistral → cohere → openai`. **Groq first** — an unknown model name with a Groq key set goes to Groq regardless of what it looks like. Surprising, and OpenAI-last is the opposite of what most users would expect.

### `ProxyClient.__init__` — lines 194-233

```python
self.router = Router(model_list=model_list, fallbacks=fallbacks,
                     num_retries=2, retry_after=0,
                     routing_strategy="simple-shuffle", set_verbose=False)
```

⚠️ `retry_after=0` — no backoff between retries. The comment says "don't wait between retries in tests", but this is the **production** configuration too. Hammering a rate-limited provider twice in immediate succession is unlikely to help. A test-only override would be better.

### `_build_model_list()` — lines 237-317

```python
openai_base = (settings.openai_base_url or "").strip()
custom_openai_base = (openai_base if openai_base and openai_base != DEFAULT_OPENAI_BASE_URL else None)
```

🔑 An `api_base` is only passed when it differs from OpenAI's own. The comment records that `OPENAI_BASE_URL` *"was a documented setting that never reached the Router"* — wiring it enables Azure, corporate gateways, vLLM, **and the stub-provider integration tests**.

```python
for spec in catalog.available_models():
    add(spec.id, spec.id, key_by_provider.get(spec.provider), spec.provider)
    for tier in spec.tiers:
        add(f"{tier}-tier", spec.id, key_by_provider.get(spec.provider), spec.provider)
if entries:
    return entries
```

🔑 Every model registered twice: under its own ID, and under each `{tier}-tier` alias forming a load-balanced pool. *"Registering from the catalog means the router can never select a model the Router has no deployment for."*

⚠️ Lines 279-306 are the **legacy hardcoded fallback** used only when no catalog is supplied. It still references `gemini/gemini-2.0-flash` and `gemini/gemini-2.5-pro-preview-03-25` — **retired models**. Dead in normal operation (a catalog is always supplied by `lifespan`) but stale.

⚠️ `if not entries: entries.append({"model_name": "default", ...})` — the Router constructor fails on an empty list, so a placeholder is added.

### `_build_fallback_map()` — lines 319-361

Catalog-driven chains take precedence; the legacy block below is the same stale-model situation.

### `_map_error()` — lines 385-419

```python
status = getattr(exc, "status_code", None)
if status:
    return UpstreamError(status_code=int(status), detail=str(exc))

message = str(exc); lowered = message.lower()

if "no deployments available" in lowered or "cooldown" in lowered:
    return UpstreamError(503, "All upstream deployments for this model are unavailable ...")
if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in lowered:
    return UpstreamError(504, f"Upstream timed out: {message}")
if "api key" in lowered or "unauthor" in lowered or "authentication" in lowered:
    return UpstreamError(401, f"Upstream rejected credentials: {message}")
return UpstreamError(500, message)
```

🔑 The docstring says why this matters: *"Clients retry on 503/504 and page on 500, so the distinction decides whether a provider outage wakes someone up."*

⚠️ **Substring matching on exception messages** is inherently brittle — a LiteLLM wording change silently reverts these to 500. A test asserting each mapping exists (`test_failover.py`), which is the right mitigation.

⚠️ 📌 `str(exc)` is passed straight into `detail`, which is returned to the client. **Provider error messages can contain the request that caused them**, and some providers echo back part of the prompt. This is a potential prompt-leak in an error response. Truncating or scrubbing would be prudent.

### `_resolve_model()` — lines 421-431

```python
registered = {entry["model_name"] for entry in self.router.model_list}
if model_name in registered:
    return model_name
return _get_litellm_model(model_name, self.settings)
```

⚠️ Rebuilds the set on **every request**. With ~30 entries it is trivial, but it could be built once.

### `forward()` / `forward_stream()` — lines 435-497

```python
payload = request.model_dump(exclude_none=True)
payload["stream"] = False
raw_model = model_override or payload.pop("model", request.model)
payload["model"] = self._resolve_model(raw_model)
```

🔑 `model_dump(exclude_none=True)` carries every extra field through, thanks to `extra: allow` on the model.

```python
async for chunk in stream:
    yield f"data: {json.dumps(chunk.model_dump())}\n\n"
yield "data: [DONE]\n\n"
```

SSE framing: `data: `, the JSON, a blank line.

### `forward_with_tools()` — lines 528-587

```python
if provider in _TOOL_UNSUPPORTED_PROVIDERS:
    raise UpstreamError(400, f"Provider '{provider}' does not support tool/function calling. ...")
```

⚠️ 📌 **`forward_with_tools()` is never called by `main.py`.** The main handler always calls `forward()`, which passes `tools` straight through via `extra: allow`. So the guard exists, is tested (`test_tool_use.py`), and is **not on the request path** — a tool call to Ollama gets the cryptic provider error the guard was written to prevent. Either route tool-bearing requests through it, or fold the check into `forward()`.

### `close()` — line 589

```python
async def close(self) -> None:
    """No-op — LiteLLM Router manages its own connection pool."""
```

## 11.2 `app/governance.py` (412 lines)

### `_BUCKET_LUA` — lines 42-74

```lua
local bucket = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(bucket[1]); local ts = tonumber(bucket[2])
if tokens == nil then tokens = capacity; ts = now end
local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)
if tokens >= cost then tokens = tokens - cost; allowed = 1
else retry_after = (cost - tokens) / rate end
redis.call('HMSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, 3600)
return {allowed, tostring(tokens), tostring(retry_after)}
```

🔑 The whole read-modify-write is one atomic Redis operation. `math.max(0, now - ts)` guards against clock skew. `EXPIRE 3600` garbage-collects idle buckets. `tostring()` on the floats because Redis Lua returns integers for numbers, truncating fractions.

⚠️ `now` comes from the **client**, not from Redis's `TIME`. Clients with skewed clocks share a bucket and can confuse each other. Using `redis.call('TIME')` would make it authoritative.

### `LimitResult.headers()` — lines 86-95

```python
out = {"X-RateLimit-Limit": str(self.limit),
       "X-RateLimit-Remaining": str(max(0, int(self.remaining)))}
if not self.allowed:
    out["Retry-After"] = str(max(1, int(self.retry_after + 0.999)))
```

`+ 0.999` then `int()` is a ceiling — never tell a client to retry in 0 seconds.

### `RateLimiter.check()` — lines 117-152

```python
if limit_per_minute <= 0:
    return LimitResult(allowed=True, remaining=float("inf"), limit=0, scope=scope)
rate = limit_per_minute / 60.0
capacity = float(limit_per_minute)
```

🔑 Capacity **equals** the per-minute limit, so a full bucket permits a one-minute burst instantly and then refills at the sustained rate.

```python
if self._script is None:
    self._script = self._redis.register_script(_BUCKET_LUA)
```

Registered lazily and cached — `register_script` computes the SHA for `EVALSHA`.

```python
except Exception as exc:
    logger.debug("ratelimit.redis_unavailable", error=str(exc))
# falls through to the local bucket
```

⚠️ `logger.debug`, not warning — so a Redis outage degrading rate limiting to per-process is **invisible at default log level**.

### `BudgetGuard` — lines 179-259

```python
WARN_AT = 0.80
CACHE_TTL_SECONDS = 20.0
```

```python
if daily_limit <= 0 and monthly_limit <= 0:
    with self._lock:
        self._cache[tenant_id] = (time.time(), status)
    return status
```

🔑 The no-limits case is cached too, so unlimited tenants never touch the database.

⚠️ 📌 `self._cache` is an **unbounded dict keyed by tenant_id**. With many tenants it grows without limit — entries are overwritten but never evicted. A slow leak proportional to distinct tenant count.

```python
except Exception as exc:
    logger.warning("budget.query_failed", error=str(exc))
    return status          # not exceeded
```

🔑 *"never fail closed on a DB blip."*

### `CircuitBreaker.allows()` — lines 320-341

```python
if state.state == "open":
    if self._clock() - state.opened_at >= self.settings.breaker_reset_seconds:
        state.state = "half_open"
        state.half_open_probes = 1     # the caller that triggers the transition IS the first probe
        return True
    return False
if state.half_open_probes < self.settings.breaker_half_open_probes:
    state.half_open_probes += 1
    return True
return False
```

🔑 The `= 1` comment: *"Counting it from zero would let one extra request through on every reset."*

### `open_providers()` — lines 343-348

```python
return {p for p in list(self._states) if not self.allows(p)}
```

⚠️ 📌 **`allows()` has side effects** — it can transition open → half_open and increment the probe counter. So calling `open_providers()` (which the router does on **every request**) consumes half-open probe budget. With `breaker_half_open_probes = 2`, two routing decisions exhaust the probes before any real request is attempted, and the breaker stays closed to traffic until the next reset window.

That is a real behavioural bug: the half-open probe budget is spent on *inspection* rather than on *actual requests*. A side-effect-free `is_open()` for the router to call would fix it.

### `record_failure()` — lines 371-388

```python
state.last_error = (error or "")[:300]
```

Truncated — it is persisted and displayed.

```python
if (state.state != "open"
        and state.consecutive_failures >= self.settings.breaker_failure_threshold):
    state.state = "open"
    state.opened_at = self._clock()
```

⚠️ `consecutive_failures`, not a failure *rate* — one success resets the counter. A provider failing 50% of the time never trips.

### `_persist()` — lines 398-411

```python
storage.save_provider_health(provider, {...})
```

⚠️ Called on **every** success and failure — a database write per upstream call. `save_provider_health` swallows its own exceptions, so it cannot break a request, but it is a write amplification: one extra SQLite transaction per request.

## 11.3 `app/security.py` (238 lines)

### `hash_key()` / `generate_key()` — lines 37-46

```python
KEY_PREFIX = "agp_"
def hash_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()
def generate_key() -> str:
    return f"{KEY_PREFIX}{secrets.token_urlsafe(32)}"
```

🔑 `secrets`, not `random` — cryptographically secure. 32 bytes ≈ 43 URL-safe characters ≈ 256 bits.

⚠️ 📌 **Plain SHA-256, unsalted, no key-stretching.** For a 256-bit random token that is correct and standard — the token has enough entropy that brute force is infeasible and a rainbow table is meaningless. It would be **wrong** for user-chosen passwords. The distinction is important and is why bcrypt/argon2 are not needed here.

### `Principal` — lines 49-66

```python
@property
def rpm_limit(self) -> int:
    return int((self.tenant or {}).get("rpm_limit") or 0)
```

`or 0` means both a missing key and a stored `0` yield 0 = unlimited.

### `extract_key()` — lines 69-76

```python
auth = headers.get("authorization") or headers.get("Authorization")
if auth and auth.lower().startswith("bearer "):
    return auth[7:].strip()
direct = headers.get("x-api-key") or headers.get("X-API-Key")
```

⚠️ Both cases checked explicitly. Starlette headers are already case-insensitive, so this is redundant but harmless — except it also makes the function work with a plain dict, which is what the tests pass.

### `authenticate()` — lines 79-113

```python
if key and settings.admin_api_key and constant_time_equals(key, settings.admin_api_key):
    return Principal(tenant_id="admin", ..., is_admin=True, authenticated=True)
```

⚠️ The admin principal has `tenant=None`, so `rpm_limit` and `tpm_limit` are 0 → **the admin key bypasses all rate limits**. Reasonable, worth knowing.

```python
if key:
    tenant = storage.get_tenant_by_key_hash(hash_key(key))
```

⚠️ 📌 **A database query per authenticated request.** Indexed on a UNIQUE column, so it is fast, but it is an uncached round trip on the hot path. A short-TTL cache (like `BudgetGuard`'s) would remove it.

⚠️ An **invalid** key falls through to the anonymous/default path rather than being rejected — unless `require_auth` is on. So with `REQUIRE_AUTH=false`, a wrong key is silently treated as the default tenant. Defensible for local mode; surprising in production.

### `require_read()` / `require_admin()` — lines 116-158

Policy documented in `ZERO_TO_HERO.md` Part 4.11. `require_read` delegates to `require_admin` after two early-outs.

### `_PATTERNS` — lines 165-190

```python
("EMAIL",       r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b"),
("URL",         r"\bhttps?://[^\s<>\"]{4,}"),
("JWT",         r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),
("API_KEY",     r"\b(?:sk|pk|rk|api|key|token|secret)[-_][A-Za-z0-9_-]{16,}\b"),
("AWS_KEY",     r"\bAKIA[0-9A-Z]{16}\b"),
("PRIVATE_KEY", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
("CREDIT_CARD", r"\b(?:\d[ -]*?){13,19}\b"),
("SSN",         r"\b\d{3}-\d{2}-\d{4}\b"),
("IPV4",        r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
("PHONE",       r"(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\b\d{3})[ .-]\d{3}[ .-]\d{4}\b"),
```

🔑 *"Ordered most-specific first: an email must be matched before the bare number patterns can chew through its digits."*

⚠️ `JWT` starts with `eyJ` because that is base64 for `{"`.

⚠️ `IPV4` matches `999.999.999.999` — no octet range validation. Over-redaction is the safe direction.

⚠️ 📌 **`URL` redaction destroys legitimate technical prompts.** *"Why does https://api.example.com/v1/users return 500?"* becomes *"Why does [URL] return 500?"* — and that redacted preview is what feeds `feedback_training_rows()`. Combined with the 240-char truncation, retraining data is materially degraded for exactly the technical prompts the router most needs to learn from.

⚠️ 📌 The `PRIVATE_KEY` pattern matches only the **header line**, replacing it with `[PRIVATE_KEY]` and **leaving the key body in the text**. Since previews are truncated at 240 characters the body is usually cut off anyway, but the pattern does not do what its name implies.

### `_luhn()` — lines 193-204

```python
total, parity = 0, len(digits) % 2
for i, char in enumerate(digits):
    value = int(char)
    if i % 2 == parity:
        value *= 2
        if value > 9: value -= 9
    total += value
return total % 10 == 0
```

Standard Luhn. The `parity` trick handles both odd and even lengths without reversing.

### `redact()` — lines 207-233

```python
for label, pattern in _PATTERNS:
    def _sub(match, label=label):        # ← default arg binds the current label
        value = match.group(0)
        if label == "CREDIT_CARD":
            digits = re.sub(r"\D", "", value)
            if not (13 <= len(digits) <= 19 and _luhn(digits)):
                return value              # not a card — leave it alone
        counts[label] = counts.get(label, 0) + 1
        return f"[{label}]"
    out = pattern.sub(_sub, out)
```

🔑 `label=label` as a default argument is essential — without it, Python's late binding would make every closure see the *last* label.

⚠️ Ten sequential `re.sub` passes over the text. Bounded (previews are 240 chars) but it runs on every request.

### `safe_preview()` — lines 236-241

```python
if not settings.store_prompt_previews:
    return ""
cleaned, _ = redact(text, enabled=settings.redact_pii)
return storage.preview(cleaned, limit)
```

🔑 Redact **then** truncate — truncating first could cut a pattern in half and leave the tail unredacted.

## 11.4 `app/metrics.py` (213 lines)

### `LATENCY_BUCKETS` — line 23

```python
LATENCY_BUCKETS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000)
```

Roughly logarithmic, dense where LLM proxies actually live.

### `_key()` — lines 39-41

```python
return name, tuple(sorted((labels or {}).items()))
```

🔑 **Sorted** so `{a:1, b:2}` and `{b:2, a:1}` produce the same key.

### `observe()` — lines 52-62

```python
for i, upper in enumerate(LATENCY_BUCKETS):
    if value_ms <= upper:
        buckets[i] += 1
        break
else:
    buckets[-1] += 1        # the +Inf overflow bucket
```

⚠️ These are **exclusive per-bucket counts**, not cumulative. `render()` accumulates them, which is what Prometheus expects.

### `render()` — lines 73-120

```python
le = 'le="{}"'.format(upper)
```

🔑 `.format()`, not an f-string. The comment history records why: nested same-type quotes inside an f-string are a **PEP 701 feature requiring Python 3.12**, and the container runs 3.11. This line would be a syntax error there.

```python
cumulative += buckets[-1]
rendered = self._format_labels(labels, 'le="+Inf"')
```

The `+Inf` bucket must equal the total count — Prometheus validates this.

### `_quantile()` — lines 160-171

```python
target = total * q
cumulative = 0.0
for i, upper in enumerate(LATENCY_BUCKETS):
    cumulative += buckets[i]
    if cumulative >= target:
        return float(upper)
return float(LATENCY_BUCKETS[-1])
```

⚠️ Returns the **bucket upper bound**, not an interpolated estimate. A p95 of "1000" means "somewhere between 500 and 1000ms". Coarse but honest, and standard for histogram quantiles.

### `_escape()` — lines 174-175

```python
return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
```

🔑 Backslash first — otherwise the escapes introduced by the later replacements would be double-escaped.

### `record_request()` — lines 188-210

One call from the request path, six metric updates. 🔑 Every label value is from a closed set — *"a hostile prompt cannot explode cardinality."*

⚠️ `model=model` **is** unbounded in principle, since a client can send any model string. But the router replaces it with a catalog model before this is called, so in practice it is bounded by the catalog. A header override with an arbitrary model name would create a new series.

---
---

# 12. `app/api/`

## 12.1 `analytics.py` (751 lines)

### `_RANGES` — lines 32-40

```python
"1h":  (timedelta(hours=1),  "%Y-%m-%dT%H:%M", "minute"),
"6h":  (timedelta(hours=6),  "%Y-%m-%dT%H:00", "hour"),
"24h": (timedelta(hours=24), "%Y-%m-%dT%H:00", "hour"),
"7d":  (timedelta(days=7),   "%Y-%m-%d",       "day"),
"30d": (timedelta(days=30),  "%Y-%m-%d",       "day"),
"90d": (timedelta(days=90),  "%Y-%m-%d",       "day"),
"all": (None,                "%Y-%m-%d",       "day"),
```

The comment above it is the bug memo: *"Endpoints expose this as the query parameter `range` but bind it to a parameter named `window`: `range` would shadow the builtin inside the function body, which is a silent, easy mistake to reintroduce."*

⚠️ The console's range selector offers `1h, 24h, 7d, 30d, all` — `6h` and `90d` are supported by the API but not exposed in the UI.

### `_scope()` — lines 50-59

Builds a `WHERE` clause and parameter list from an optional start timestamp and tenant. Returns `("", [])` when unfiltered, which every caller interpolates.

⚠️ 📌 Callers then write `{'AND' if clause else 'WHERE'}` to append further conditions. That works but is repeated in five places — a small helper would remove the chance of getting it backwards.

### `_pct_change()` — lines 62-66

```python
if previous == 0:
    return None
return round((current - previous) / abs(previous) * 100, 1)
```

🔑 `None` for "no baseline", which `UI.delta()` renders as `—`. Returning 0 or ∞ would both be misleading. `abs(previous)` keeps the sign meaningful for negative baselines.

### `overview()` — lines 74-177

One aggregate query with 13 computed columns:

```sql
COALESCE(SUM(status <> 'success'), 0) AS errors
```

⚠️ SQLite has no boolean type, so `status <> 'success'` yields 1/0 and `SUM` counts them. Clever and idiomatic for SQLite; would not work in Postgres without a cast.

**The previous window, lines 109-124:**

```python
delta = datetime.now(timezone.utc) - datetime.fromisoformat(start)
prior_start = (datetime.fromisoformat(start) - delta).isoformat()
prior_params.append(start)
... f"FROM history {prior_clause} AND timestamp < ?"
```

⚠️ 📌 The query hardcodes `AND timestamp < ?`. If `prior_clause` were ever empty (no start, no tenant) this produces `FROM history AND timestamp < ?` — **a syntax error**. It cannot happen, because the whole block is inside `if start:` which guarantees a non-empty clause. Fragile but currently safe.

**Latency percentiles, lines 132-138:**

```python
latency = storage.query(f"""SELECT latency_ms FROM history {clause}
     {'AND' if clause else 'WHERE'} latency_ms IS NOT NULL ORDER BY latency_ms""", params)
latencies = [row["latency_ms"] for row in latency]
```

⚠️ 📌 **Loads every latency value in the window into Python** to compute three percentiles. At a million requests that is a million floats through SQLite's row factory into a list. `_percentile()` then just indexes it. SQLite has no built-in percentile, but `LIMIT 1 OFFSET n` (as `telemetry.get_summary` does) would avoid materialising the whole column.

### `_percentile()` — lines 180-184

```python
index = min(len(sorted_values) - 1, int(len(sorted_values) * q))
return round(float(sorted_values[index]), 1)
```

Nearest-rank, no interpolation. Requires the input to be pre-sorted — enforced by the `ORDER BY` in the caller, not by the function.

### `timeseries()` — lines 192-227

```sql
SELECT strftime('{bucket}', timestamp) AS bucket, ... GROUP BY bucket ORDER BY bucket ASC
```

⚠️ The bucket format string is **interpolated into SQL**, but it comes from the `_RANGES` table, and `window` is regex-validated by `Query(pattern=...)`. Safe by construction.

⚠️ 📌 **Empty buckets are missing entirely.** An hour with no traffic produces no row, so the chart connects across the gap rather than showing zero. Visually misleading for sparse traffic.

### `router_intelligence()` — lines 292-392

```python
histogram = Counter(min(9, int((row["c"] or 0) * 10)) for row in confidence_rows)
```

⚠️ `min(9, ...)` puts a confidence of exactly 1.0 into bucket 9 (`0.9-1.0`) rather than a non-existent bucket 10.

```python
metrics_path = Path(request.app.state.settings.router_metrics_path)
if metrics_path.exists():
    try:
        training = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        training = {}
```

⚠️ Reads the metrics JSON **from disk on every call** — the console polls this every 10 seconds. Small file, page-cached, but it is unnecessary I/O.

### `cache_analytics()` — lines 400-454

```python
buckets[round(min(0.99, max(0.0, row["s"])) * 20 // 1 / 20, 2)] += 1
```

⚠️ Dense and hard to read: clamp to [0, 0.99], multiply by 20, floor, divide by 20 → 0.05-wide buckets. The `* 20 // 1 / 20` idiom would be clearer as `math.floor(x * 20) / 20`.

```python
stats = await cache.stats() if cache is not None else {}
```

⚠️ 📌 This is what triggers the **full Redis SCAN** noted in §9.2 — on a 10-second dashboard poll.

### `savings()` — lines 479-571

The corrected calculation. The key lines:

```python
baseline_input_rate = 2.50
if catalog is not None:
    baseline_spec = catalog.get(catalog.policy.baseline_model)
    if baseline_spec is not None:
        baseline_input_rate = baseline_spec.input_per_1m
compression_saved = tokens_saved * baseline_input_rate / 1_000_000

total_saved = cache_saved + routing_saved + compression_saved
gross_baseline = priced_baseline + compression_saved
```

🔑 *"adding compression to the numerator while leaving it out of the denominator is what produced a '102.5% saved' reading, which is obviously impossible and was."*

⚠️ The `2.50` literal fallback is at least the **current** gpt-4o rate — unlike `catalog.baseline_cost`'s stale 5.00.

```python
"savings_pct": round(min(100.0, total_saved / gross_baseline * 100), 1) if gross_baseline > 0 else 0.0,
```

🔑 Bounded by construction **and** clamped defensively.

### `health()` — lines 622-683

```python
import time as _time        # ← function-level import
```

⚠️ Shadowing avoidance by aliasing, inside the function. Odd but harmless.

```python
degraded = [name for name, value in components.items()
            if isinstance(value, dict) and value.get("ok") is False]
```

⚠️ `is False` specifically — a component with no `ok` key (like `deployment`) is not counted as degraded. Precise and correct.

### `tenants()` — lines 711-748

```python
usage = {row["tenant_id"]: row for row in storage.query("...GROUP BY tenant_id")}
for tenant in rows:
    ...
    if guard is not None:
        entry["budget"] = guard.status(tenant).to_dict()
```

🔑 One aggregate query joined in Python rather than N queries. But `guard.status()` **is** called per tenant — cached for 20 seconds, so mostly free, but it is a per-tenant database round trip on a cold cache.

## 12.2 `control.py` (453 lines)

### `_guard()` / `_read_guard()` — lines 31-43

```python
def _guard(request: Request) -> None:
    if not security.require_admin(request.headers, request.app.state.settings):
        raise HTTPException(status_code=401, detail="admin credentials required")
```

⚠️ 📌 **`_guard` is a plain function called inside handlers; `_read_guard` is an async dependency.** Two different mechanisms for the same job. `_guard` accesses `request.app.state.settings` directly with no `getattr` fallback, so it raises `AttributeError` → 500 if state is not populated — which is exactly what the test-isolation fixture had to work around.

### `FeedbackIn` — lines 51-58

```python
score: float = Field(ge=-1.0, le=1.0, description="-1 bad … +1 good")
label: str | None = Field(default=None, description="corrected tier: 'simple' or 'complex'")
```

⚠️ 📌 `label` is a free string with **no validation** that it is one of `TIER_CLASSES`. An arbitrary label is stored in `feedback.label`; `load_feedback_rows()` later filters it out, so bad data is dropped at training time rather than at entry. Validating here would be better.

### `submit_feedback()` — lines 61-83

```python
record = storage.get_history_record(body.request_id)
if record is None:
    raise HTTPException(status_code=404, detail="unknown request_id")
```

⚠️ 📌 **No auth guard at all.** Anyone who can reach the port can submit feedback for any request ID — and feedback directly updates the bandit's arm estimates. That is an unauthenticated write path into the learning system. Guessing a UUID is impractical, but the IDs are returned in `X-Request-ID` to anyone making requests, so a legitimate tenant could poison the router's estimates for models it does not use.

### `history_csv()` — lines 128-155

```python
import csv, io                # function-level import
...
writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
```

🔑 `extrasaction="ignore"` drops history columns not in the export list rather than raising. The 19-column export deliberately **excludes `prompt_preview` and `response_preview`** — the CSV is for finance, and shipping prompt text into a spreadsheet is a data-handling problem.

### `train_router()` — lines 236-270

```python
metrics = await asyncio.to_thread(_run)
```

🔑 Training is CPU-bound and would block the event loop for a minute or more.

⚠️ 📌 **No concurrency guard.** Two simultaneous POSTs start two trainings writing to the same `.npz` path. `np.savez_compressed` is not atomic, so a concurrent write can corrupt the artifact — which `PromptClassifier.load` then rejects, silently downgrading the router to keyword rules. A simple in-process flag would prevent it.

### `create_tenant()` — lines 298-321

```python
api_key = security.generate_key() if body.issue_key else None
storage.upsert_tenant({..., "api_key_hash": security.hash_key(api_key) if api_key else None})
return {..., "api_key": api_key, "note": "Store this key now - only its hash is retained."}
```

🔑 Plaintext returned exactly once.

⚠️ 📌 **The plaintext key is in the HTTP response body**, which means it can land in access logs, proxy logs, or browser history if anything logs response bodies. Unavoidable for a one-time reveal, but worth noting.

### `update_config()` — lines 398-431

```python
caster = _MUTABLE_SETTINGS.get(name)
if caster is None:
    rejected[name] = "not a runtime-mutable setting"
    continue
if caster is bool:
    cast = value if isinstance(value, bool) else str(value).lower() in ("1","true","yes","on")
else:
    cast = caster(value)
setattr(settings, name, cast)
```

🔑 Strict allow-list; unknown keys are **rejected with a reason** rather than silently ignored.

⚠️ 📌 **No range validation.** `similarity_threshold: 5.0` is accepted (a float), making every semantic lookup miss forever. `cache_ttl_seconds: -1` is accepted. `router_bandit_alpha: 1e9` is accepted. The types are checked; the values are not.

⚠️ `setattr` on a Pydantic `BaseSettings` instance bypasses validation because pydantic-settings does not validate on assignment by default.

```python
if "router_bandit_alpha" in applied:
    request.app.state.router.bandit.alpha = applied["router_bandit_alpha"]
```

⚠️ Only **one** setting is propagated to a live object. The rest are read from `settings` on each use, so they take effect naturally — but this asymmetry is easy to miss when adding a new mutable setting that is cached somewhere.

## 12.3 `admin.py` (110 lines)

Three legacy endpoints over `request_log` and `telemetry`. Thin wrappers around `app.telemetry` functions.

⚠️ 📌 **`GET /admin/savings` calls `tel.get_total_savings()`, which uses the stale $5/$15 gpt-4o constants** — see §10.3. This endpoint reports savings inflated by roughly 2× relative to `/v1/analytics/savings`.

---
---

# 13. `config/`

## 13.1 `model_catalog.yaml` (353 lines)

Fully covered in `ZERO_TO_HERO.md` Parts 4.5 and 6. Structure: `version: 2`, `tiers:` (3), `models:` (11 entries), `policy:` (thresholds, weights, category priors, safety patterns, baseline, reward weights).

The three recorded price corrections are in the file's own comments — gpt-4o $5/$15 → $2.50/$10, mistral-large $2/$6 → $0.50/$1.50, and the retired Gemini models.

⚠️ 📌 **The Gemini 2.5 Pro comment documents a known under-estimate:** *"Google tiers this by input length: 1.25/10.00 at <=200k tokens, 2.50/15.00 above it. The lower band is used here, so genuinely long-context requests will be under-estimated."* `ModelSpec.cost()` has no way to express a tiered rate.

## 13.2 `routing_rules.yaml` (95 lines)

`rules.simple` (max_tokens 200, 14 keywords), `rules.complex` (min_tokens 500, 20 keywords), `model_map` (4 providers × 2 tiers), `default_model`, `provider_preference`, and a `fallbacks:` block.

⚠️ 📌 **The `fallbacks:` block in this file is never read.** `ModelRouter._load_config()` parses only `rules`, `model_map` and `default_model`. Fallback chains come from `catalog.fallback_chain()` in `proxy.py`. The block is documentation of an older design and is misleading — it names `gemini-1.5-pro` and `gemini-1.5-flash`, both **retired**.

⚠️ `model_map.gemini` also names the retired `gemini-1.5-flash` / `gemini-1.5-pro`. Only reachable if `PREFERRED_PROVIDER=gemini` **and** the ML router is off **and** the catalog yields nothing — but it is a stale path that would 404.

---
---

# 14. `tests/`

**413 tests across 21 files.** Structure and philosophy are in `ZERO_TO_HERO.md` Part 4.14; the mechanics:

## 14.1 `conftest.py` (187 lines)

```python
_APP_STATE_KEYS = ("proxy_client", "settings", "cache", "router", "embedder", "vector_store",
                   "catalog", "breaker", "budget_guard", "rate_limiter", "threshold_manager",
                   "redis", "maintenance", "replica")

def _clear_app_state() -> None:
    for key in _APP_STATE_KEYS:
        try:
            delattr(app.state, key)
        except (AttributeError, KeyError):
            pass
```

🔑 The docstring is the incident report: *"Starlette's `State` keeps its values in an internal `_state` dict, not in `__dict__` — popping from `__dict__` looks right and silently does nothing."*

⚠️ 📌 The list is **manually maintained**. Adding a new `app.state.x` in `lifespan` without adding it here reintroduces exactly the cross-suite contamination this exists to prevent.

```python
from app import costs
previous_catalog = costs._catalog
costs.set_catalog(None)
yield TestClient(app, raise_server_exceptions=False)
costs.set_catalog(previous_catalog)
_clear_app_state()
```

🔑 The process-global cost catalog is saved and restored — *"a live suite may have registered its own, which would silently reprice these assertions."*

⚠️ `raise_server_exceptions=False` makes the client return a 500 response instead of re-raising, so error-path assertions are possible.

## 14.2 `stub_provider.py` (194 lines)

```python
class StubState:
    self.requests: list[dict] = []
    self.fail_next: int = 0
    self.fail_status: int = 500
    self.latency_seconds: float = 0.0
    self.completion_text: str = "Paris is the capital of France."
    self.prompt_tokens: int = 12
    self.completion_tokens: int = 8
```

Configurable failure injection, latency injection, and full request recording.

The docstring is unusually honest about scope: *"What it deliberately does not prove: that any particular provider's real API behaves this way. It is an integration harness, not a contract test."*

`StubServer` runs uvicorn on a real socket in a background thread; `stub_provider(port=8931)` is the context manager tests use.

## 14.3 The rest

| File | Lines | Notable |
| :-- | --: | :-- |
| `test_integration.py` | 400 | 23 tests, full pipeline, free |
| `test_e2e.py` | 522 | Live providers, self-skips |
| `test_ml_router.py` | 697 | Includes `test_learns_a_context_free_reward_gap` |
| `test_proxy.py` | 538 | Error mapping, failover |
| `test_phase3.py` | 436 | Legacy request_log |
| `test_governance.py` | 426 | `FakeClock` for deterministic breaker/limiter tests |
| `test_vector_index.py` | 325 | `TestHnswDeletes`, concurrency |
| `test_tool_use.py` | 319 | The tool-support guard |
| `test_cache.py` | 318 | Includes `TestEmbeddingHandoff` |
| `test_compressor.py` | 309 | |
| `test_storage.py` | 305 | `test_ids_are_unique_under_concurrency` |
| `test_failover.py` | 297 | `TestFailoverAttribution` |
| `test_router.py` | 261 | Keyword rules |
| `test_migrations.py` | 233 | Upgrade paths, backups |
| `test_cache_invalidation.py` | 214 | |
| `test_adaptive.py` | 214 | |
| `test_benchmarks.py` | 170 | Benchmark utilities |
| `test_telemetry.py` | 143 | `TestDatabasePathResolution` |

⚠️ 📌 The only key-like strings in the repository are two **fixtures** in `test_governance.py`: `"use sk-abc1234567890XYZlongenough here"` and `"AKIAIOSFODNN7EXAMPLE"` (AWS's own canonical documentation example). Both are redaction test inputs, not credentials.

---
---

# 15. `benchmarks/` & `scripts/`

## 15.1 `benchmarks/prompts_labeled.json` (8001 lines)

1,000 prompts, each `{prompt, label, category}`. Measured properties are in `ZERO_TO_HERO.md` Part 10.1 — median 7 words, max 13, 46% sharing 20 three-word prefixes, perfectly balanced 500/500.

## 15.2 `benchmarks/compression.py` (252 lines)

```python
class StubSummariser:      # line 40
```

Lets the whole economic analysis run offline for free; `--live` uses the real provider.

🔑 The docstring frames the three questions correctly: token reduction, **net economics**, and added latency. The bug in the first version of this file — pricing the summariser at the *baseline* model's rate rather than its own — is recorded in `ZERO_TO_HERO.md` Part 10.6.

## 15.3 `benchmarks/run_benchmark.py` (355 lines)

```python
BASE_URL = os.getenv("AEGISPROXY_URL", "http://localhost:8000")
CACHE_BENCH_SIZE = 50
LATENCY_BENCH_SIZE = 100
MIN_ROUTING_ACCURACY = 0.85
MIN_CACHE_HIT_RATE = 0.40
```

⚠️ `--dry-run` uses fixture data and is what CI runs; the live path needs a running gateway. Exit code 0/1 from `_check_assertions`.

## 15.4 `benchmarks/benchmark_utils.py` (187 lines)

`SYNONYM_MAP` (10 phrase→synonym lists) and `paraphrase()` — used to generate near-duplicate prompts that *should* produce semantic cache hits. Also `LatencyStats`, `compute_latency_stats`, `RoutingAccuracy`, `compute_routing_accuracy`, `BenchmarkResult`.

Extracted into its own module specifically so pytest can test it without a live server.

## 15.5 `scripts/seed_demo.py` (240 lines)

```python
DEMO_PREFIX = "demo-"
DEMO_TAG = "[demo]"
```

🔑 Every synthetic row is tagged twice — `tenant_id` starts with `demo-` and the prompt preview starts with `[demo]` — so `--purge` removes all of it without touching a real request.

`WORKLOAD` is a weighted list of (category, tier, weight, prompts) covering all 8 categories with realistic weights (qa 22, conversational 18, code 16, …).

🔑 *"Nothing here writes to Redis or the vector index, so the live cache is untouched too."* It writes only `history` and `pointers` rows.

---
---

# 16. Infrastructure

## 16.1 `Dockerfile` (99 lines)

Three stages, covered in `ZERO_TO_HERO.md` Part 4.15. The lines that matter:

```dockerfile
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
```

🔑 3.53 GB → 2.85 GB image, no behavioural change.

```dockerfile
RUN python -c "from sentence_transformers import SentenceTransformer; \
    SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"
```

Bakes the weights into a layer — no network fetch at container start.

```dockerfile
FROM builder AS trainer
RUN python -m app.ml.train --quiet --data benchmarks/prompts_labeled.json \
      --out /train/models/router.npz --metrics /train/models/router_metrics.json
```

🔑 Routing quality becomes a property of the build.

```dockerfile
COPY --from=trainer /train/models/ ./models/
```

🔑 **Outside `/app/data`** — a named volume would shadow it.

```dockerfile
RUN useradd -m -r -s /bin/bash appuser
...
USER appuser
```

Non-root.

```dockerfile
HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1
```

⚠️ The 45-second start period exists because loading MiniLM takes seconds.

⚠️ 📌 `COPY --from=builder /root/.cache /home/appuser/.cache` copies **root's entire cache**, not just the HuggingFace directory. It works because `chown -R` follows, but it is broader than intended and includes pip's cache if present.

## 16.2 `docker-compose.yml` (91 lines)

```yaml
ports: ["${PORT:-8000}:8000"]
```

```yaml
environment:
  - REDIS_URL=redis://redis:6379
  - ADMIN_API_KEY          # ← bare name: pass through from shell if set
  - REQUIRE_AUTH
  - DASHBOARD_PUBLIC
  - TEST_MODE
  - LOG_LEVEL
```

🔑 The bare-name form is the fix for `ADMIN_API_KEY=x docker compose up` silently doing nothing, without an unset shell variable clobbering `.env`.

```yaml
depends_on:
  redis:
    condition: service_healthy
```

Waits for Redis's healthcheck, not just for the container to exist.

```yaml
stop_grace_period: 20s
deploy: {resources: {limits: {memory: 2G}}}
```

```yaml
redis:
  command: >
    redis-server --maxmemory 512mb --maxmemory-policy allkeys-lru
    --appendonly yes --appendfsync everysec
```

🔑 `allkeys-lru` evicts rather than refusing writes when full. `appendfsync everysec` bounds data loss to one second.

⚠️ 📌 The app container is capped at **2 GB**. MiniLM plus PyTorch plus a large FAISS index can approach that — 50,000 × 384 float32 vectors is ~77 MB for a flat index, more for HNSW graph overhead. Fine at current scale, worth watching.

## 16.3 `.env.example` (239 lines)

Every setting with a comment. Serves as the configuration reference.

## 16.4 `.gitignore` (55 lines)

```
.env
data/
```

🔑 The two that matter. Verified: `.env` has never been committed in any branch.

## 16.5 `.github/workflows/ci.yml` (53 lines)

Three jobs: `lint` (ruff) → `test` (pytest) → `benchmark-dry-run`, the latter two both `needs: lint`.

```yaml
env:
  OPENAI_API_KEY: "sk-test-ci-key"
```

⚠️ A fake key so the catalog marks OpenAI models available and the code paths that check for a key are exercised. The live suite still skips because the key is invalid.

⚠️ 📌 CI runs `pytest tests/ -v` with **no coverage measurement** and no `--strict-markers`. Adding coverage reporting would make the 413-test figure meaningful.

## 16.6 `pyproject.toml` (20 lines) & `railway.json` (14 lines)

Ruff configuration and a Railway deployment descriptor (`healthcheckPath: /health`, `restartPolicyType: ON_FAILURE`).

---
---

# Appendix A — Findings from this pass

Everything marked 📌 above, ranked. **None of these were introduced by this documentation pass; all are pre-existing.**

## A.1 Substantive — worth fixing

| # | Where | Issue |
| --: | :-- | :-- |
| 1 | `telemetry.py:369-370` | **`/admin/savings` uses the old $5/$15 gpt-4o price.** Reports savings ~2× inflated, disagreeing with `/v1/analytics/savings` in the same service. The catalog comment explicitly records this figure as the one that "inflated every reported saving by roughly 2×". |
| 2 | `governance.py:343-348` | **`open_providers()` calls `allows()`, which has side effects.** The router calls it every request, so half-open probe budget is consumed by inspection rather than by real requests — the breaker may never actually re-test a recovered provider. |
| 3 | `control.py:61-83` | **`POST /v1/feedback` has no auth guard**, and feedback writes directly into the bandit's arm estimates. An unauthenticated write path into the learning system. |
| 4 | `main.py:968-987` | **`/v1/threshold`, `/v1/threshold/evaluate`, `/v1/cache/stats` are ungated** even when `ADMIN_API_KEY` is set. The second one also mutates state. |
| 5 | `control.py:398-431` | **`PATCH /v1/config` validates types but not ranges.** `similarity_threshold: 5.0` is accepted and permanently disables the semantic cache. |
| 6 | `proxy.py:528-587` | **`forward_with_tools()` is never called.** The tool-support guard is tested but not on the request path. |
| 7 | `control.py:236-270` | **No concurrency guard on `/v1/router/train`.** Two simultaneous trainings can corrupt the `.npz`, silently downgrading the router to keyword rules. |
| 8 | `embedder.py:56-60` | **`content_hash` hashes `repr(messages)`**, so key order and Python formatting are part of the key. Costs exact-cache hits. `json.dumps(..., sort_keys=True)` fixes it. |
| 9 | `adaptive.py:135-147` | **The threshold controller reads the legacy `telemetry` table**, a different population from every dashboard number. |
| 10 | `security.py:167` + `storage.py:799-809` | **URL redaction plus 240-char truncation materially degrades `--with-feedback` training data** for exactly the technical prompts the router most needs. |

## A.2 Correctness-adjacent — worth knowing

| # | Where | Issue |
| --: | :-- | :-- |
| 11 | `catalog.py:344` | `baseline_cost()` fallback hardcodes the **old** $5/$15. Nearly unreachable, but wrong. |
| 12 | `proxy.py:81` | `request_log.request_id` is LiteLLM's call ID, **not** `X-Request-ID` — the two tables cannot be joined. |
| 13 | `proxy.py:404` | Provider error text is returned verbatim to the client; some providers echo prompt content. |
| 14 | `compressor.py:26-30` | The transcript is interpolated into the summariser prompt with no delimiter — a prompt-injection surface. |
| 15 | `security.py:170` | `PRIVATE_KEY` matches only the header line, leaving the key body. |
| 16 | `features.py:79` | `_WORD_RE` is ASCII-only — the structural block is effectively blank for non-English prompts. |
| 17 | `bandit.py:_slug` | `a/b` and `a_b` collide, silently merging arm state. |
| 18 | `costs.py:99-102` | Prefix matching is dict-order-dependent; safe only because exact matches are checked first. |
| 19 | `main.py:824` | `prompt_hash` is computed from the **redacted, truncated** preview, not the raw prompt. |
| 20 | `storage.py:397-461` | `replicas.last_seen` is only written at startup, so staggered rollouts are not detected. |

## A.3 Performance

| # | Where | Issue |
| --: | :-- | :-- |
| 21 | `cache.py:351-388` | `stats()` does a **full Redis SCAN**, called every 10s by the console. |
| 22 | `analytics.py:132-138` | `overview()` loads **every** latency value into Python to compute 3 percentiles. |
| 23 | `ml_router.py:266` | The keyword router (and a full tiktoken encode) runs on **every** request, even when unused. |
| 24 | `vector_store.py:258-263` | `_live_ids()` materialises every ID into a set on each HNSW delete. |
| 25 | `governance.py:398-411` | Breaker state is written to SQLite on **every** upstream success and failure. |
| 26 | `adaptive.py:154-159` | `get_active_threshold()` runs a SQL query per request. |
| 27 | `security.py:96` | Tenant lookup is an uncached DB query per authenticated request. |
| 28 | `storage.py:559-587` | `LIKE '%term%'` search cannot use an index; `OFFSET` pagination degrades linearly. |

## A.4 Dead or vestigial

| # | Where | What |
| --: | :-- | :-- |
| 29 | `config.py:41` | `cache_max_entries` — declared, never read. |
| 30 | `config.py:101` | `dashboard_enabled` — declared, never read. |
| 31 | `ml_router.py:719-724` | `sanitize_model_name()` — defined, exported, never called. |
| 32 | `main.py:904-905` | `text_parts` — accumulated, never used. |
| 33 | `main.py:892` | `chunks % 1 == 0` — always true, a leftover. |
| 34 | `routing_rules.yaml:78-95` | The `fallbacks:` block is never parsed, and names retired models. |
| 35 | `proxy.py:279-306` | The legacy hardcoded model list names retired Gemini models. |
| 36 | `models.py:45-119` | Response models are declared but never used for validation. |
| 37 | `storage.py:320` | `BASELINE_VERSION = 4` no longer describes what `_SCHEMA` creates. |

## A.5 Style / hygiene

| # | Where | What |
| --: | :-- | :-- |
| 38 | `_insert`, `column_exists`, `table_info` | Column/table names interpolated into SQL via f-string. Safe today (all callers pass literals) but the pattern invites an injection. |
| 39 | `telemetry.py:107, 249` | Bare `except: pass` with no logging. |
| 40 | `compressor.py:231` | Uses stdlib `logging` with `%s` while everything else uses structlog. |
| 41 | `catalog.py:141` | `import math` inside a hot function. |
| 42 | `main.py:713-726` | Catching `TypeError` to detect a signature mismatch would swallow a genuine `TypeError` from inside `route()`. |
| 43 | `governance.py:194` | `BudgetGuard._cache` is unbounded in tenant count. |
| 44 | `bandit.py:198` | A fresh `default_rng()` is constructed per `select()` call, even in LinUCB mode. |
| 45 | `models.py:129` | `HealthResponse.version` defaults to a stale `"1.0.0"`. |

---
---

# Appendix B — Call graph

```
HTTP POST /v1/chat/completions
│
├─ TelemetryMiddleware.dispatch                          middleware.py:32
│  ├─ (handler runs)
│  └─ telemetry.write_record                             telemetry.py:92
│
└─ main.chat_completions                                 main.py:444
   ├─ security.authenticate                              security.py:79
   │  └─ storage.get_tenant_by_key_hash                  storage.py:838
   ├─ RateLimiter.check ×2                               governance.py:117
   ├─ BudgetGuard.status                                 governance.py:190
   │  └─ storage.tenant_spend                            storage.py:860
   │
   ├─ main._route → IntelligentRouter.route              ml_router.py:221
   │  ├─ features.flatten_messages                       features.py:241
   │  ├─ ModelRouter.count_tokens                        router.py:112
   │  ├─ Embedder.embed                                  embedder.py:34
   │  ├─ PromptClassifier.predict                        classifier.py:157
   │  │  ├─ features.structural_features                 features.py:151
   │  │  ├─ FeatureScaler.transform                      features.py:283
   │  │  ├─ SoftmaxRegression.predict_proba ×2           linear.py:112
   │  │  ├─ PromptClassifier._knn                        classifier.py:209
   │  │  └─ PromptClassifier._explain                    classifier.py:237
   │  ├─ ModelRouter.route            (fallback/tiebreak) router.py:178
   │  ├─ RoutingPolicy.difficulty                        catalog.py:120
   │  ├─ RoutingPolicy.tier_for                          catalog.py:161
   │  ├─ RoutingPolicy.matches_safety                    catalog.py:112
   │  ├─ IntelligentRouter._decide                       ml_router.py:366
   │  │  ├─ CircuitBreaker.open_providers                governance.py:343
   │  │  ├─ ModelCatalog.candidates                      catalog.py:292
   │  │  ├─ ContextProjector.__call__                    bandit.py:103
   │  │  ├─ LinUCBBandit.select                          bandit.py:179
   │  │  └─ ModelCatalog.score       (deterministic path) catalog.py:347
   │  └─ IntelligentRouter._finish                       ml_router.py:547
   │     └─ storage.record_router_event                  storage.py:875
   │
   ├─ [stream] main._stream_with_telemetry               main.py:855
   │  └─ ProxyClient.forward_stream                      proxy.py:470
   │
   ├─ compressor.compress_context                        compressor.py:105
   │  └─ compress_context_with_metadata                  compressor.py:122
   │     └─ ProxyClient.simple_completion                proxy.py:499
   │
   ├─ adaptive.get_active_threshold                      adaptive.py:154
   ├─ SemanticCache.lookup                               cache.py:108
   │  ├─ Embedder.content_hash                           embedder.py:56
   │  ├─ VectorStore.search                              vector_store.py:313
   │  ├─ storage.get_pointer / touch_pointer             storage.py:649/636
   │  └─ SemanticCache._evict                            cache.py:277
   │
   ├─ [HIT] main._serve_cache_hit                        main.py:738
   │  └─ ModelCatalog.baseline_cost                      catalog.py:339
   │
   ├─ [MISS] ProxyClient.forward                         proxy.py:435
   │  ├─ ProxyClient._resolve_model                      proxy.py:421
   │  ├─ litellm Router.acompletion
   │  │  └─ _litellm_success_callback                    proxy.py:44
   │  │     └─ telemetry.write_request_log               telemetry.py:233
   │  └─ ProxyClient._map_error          (on failure)    proxy.py:385
   │
   ├─ main._served_model                                 main.py:376
   ├─ costs.estimate_cost                                costs.py:107
   ├─ SemanticCache.store                                cache.py:205
   │  ├─ VectorStore.add                                 vector_store.py:203
   │  │  └─ storage.next_faiss_id                        storage.py:722
   │  └─ storage.upsert_pointer                          storage.py:618
   ├─ IntelligentRouter.observe                          ml_router.py:583
   │  ├─ bandit.compute_reward                           bandit.py:340
   │  ├─ LinUCBBandit.update                             bandit.py:228
   │  └─ storage.settle_router_event                     storage.py:882
   ├─ main._reconcile_token_usage                        main.py:419
   └─ main._record                                       main.py:780
      ├─ security.safe_preview                           security.py:236
      │  └─ security.redact                              security.py:207
      ├─ storage.record_history                          storage.py:549
      └─ metrics.record_request                          metrics.py:188
```

**Startup:** `lifespan` → `storage.init_storage` → `migrations.run` → `ModelCatalog` → `costs.set_catalog` → `CircuitBreaker` → `BudgetGuard` → `ProxyClient` → `Embedder` → `VectorStore` → `Redis` → `RateLimiter` → `SemanticCache` → `IntelligentRouter` (→ `PromptClassifier.load`, `LinUCBBandit.load`, `replay.warm_start`) → `ThresholdManager` → `_maintenance_loop`.

**Maintenance loop (every 300s):** `cache.sweep` → `vector_store.persist` → [every 900s] `threshold_manager.evaluate` → `bandit.save`.

---

# Appendix C — Every function index

## `app/config.py`
`Settings` (class) · `Settings.context_compression_threshold_tokens` · `.compression_min_turns` · `.compression_recent_turns_to_keep` · `.cors_origins` · `get_settings`

## `app/models.py`
`ChatMessage` · `ChatCompletionRequest` · `UsageInfo` · `ChoiceMessage` · `Choice` · `ChatCompletionResponse` · `DeltaContent` · `StreamChoice` · `ChatCompletionChunk` · `HealthResponse`

## `app/middleware.py`
`TelemetryMiddleware.dispatch`

## `app/main.py`
`_configure_logging` · `_maintenance_loop` · `lifespan` · `_init_otel` · `read_guard` · `health_check` · `readiness` · `metrics` · `root` · `_error` · `_served_model` · `_estimate_request_tokens` · `_reconcile_token_usage` · `_extract_text` · `chat_completions` · `_route` · `_last_user_message` · `_serve_cache_hit` · `_record` · `_stream_with_telemetry` · `get_telemetry` · `get_telemetry_summary` · `get_threshold` · `evaluate_threshold` · `cache_stats` · `flush_cache` · `invalidate_cache_key`

## `app/router.py`
`Tier` · `RoutingDecision` · `RoutingConfig` · `ModelRouter.__init__` · `._load_config` · `.count_tokens` · `._flatten_messages` · `._classify` · `._select_model` · `.route` · `classify_prompt`

## `app/ml_router.py`
`_tier_index` · `_max_tier` · `SmartRoutingDecision` · `.to_dict` · `IntelligentRouter.__init__` · `.route` · `._reasoning_markers` · `._decide` · `._finish` · `.observe` · `.apply_feedback` · `._warm_start` · `.reload` · `.info` · `.explain` · `._count_tokens` · `._expected_output_tokens` · `._tenant_allowlist` · `._legacy_model` · `sanitize_model_name`

## `app/catalog.py`
`ModelSpec` · `.price_is_verified` · `.cost` · `.to_dict` · `RoutingPolicy` · `.matches_safety` · `.difficulty` · `.tier_for` · `ModelCatalog.__init__` · `.load` · `._is_available` · `.get` · `.available_models` · `.candidates` · `.fallback_chain` · `.baseline_cost` · `.score` · `.to_dict`

## `app/ml/features.py`
`_safe_div` · `_char_entropy` · `structural_features` · `flatten_messages` · `FeatureScaler.fit` · `.transform` · `.fit_transform`

## `app/ml/linear.py`
`softmax` · `TrainingReport.to_dict` · `SoftmaxRegression.logits` · `.predict_proba` · `.predict` · `.fit` · `.cross_entropy` · `.calibrate` · `.expected_calibration_error` · `.evaluate` · `.state_dict` · `.from_state`

## `app/ml/classifier.py`
`Prediction.to_dict` · `PromptClassifier.is_ready` · `.info` · `.build_vector` · `.predict` · `._knn` · `._explain` · `.save` · `.load` · `.set_exemplars`

## `app/ml/bandit.py`
`ArmChoice.to_dict` · `ContextProjector.output_size` · `.__call__` · `LinUCBBandit.ensure_arm` · `.theta` · `._prepare` · `.select` · `.update` · `.stats` · `.save` · `.load` · `_slug` · `compute_reward`

## `app/ml/replay.py`
`_parse_context` · `replay_events` · `replay_history` · `warm_start`

## `app/ml/train.py`
`load_dataset` · `load_feedback_rows` · `stratified_split` · `build_matrices` · `train` · `_rule_baseline` · `report_only` · `main`

## `app/embedder.py`
`Embedder.dimension` · `.embed` · `.embed_batch` · `.content_hash` · `.messages_to_text`

## `app/cache.py`
`CacheResult` · `SemanticCache._namespaced` · `._redis_key` · `._fetch` · `.lookup` · `._pointer_for` · `.store` · `._evict` · `.invalidate` · `.sweep` · `.flush` · `.stats` · `.close`

## `app/vector_store.py`
`VectorStore._build_index` · `._load_or_create` · `._migrate_legacy` · `.size` · `.raw_size` · `.dimension` · `.info` · `._normalise` · `.add` · `.remove` · `.remove_many` · `._live_ids` · `._maybe_compact` · `._compact` · `.compact` · `.search` · `._maybe_promote` · `.persist` · `.reset` · `.flush` · `.remove_by_key`

## `app/compressor.py`
`count_tokens` · `should_compress` · `_split_messages` · `_format_turns_for_summary` · `compress_context` · `compress_context_with_metadata`

## `app/adaptive.py`
`ThresholdManager._conn` · `._ensure_table` · `.get_current` · `.evaluate` · `.get_info` · `._compute_hit_rate` · `._last_evaluated_at` · `get_active_threshold`

## `app/storage.py`
`_db_path` · `utcnow` · `_ensure_dir` · `connect` · `init_storage` · `register_replica` · `schema_status` · `_ensure_default_tenant` · `_seed_sequences` · `ensure_initialised` · `prompt_fingerprint` · `preview` · `_insert` · `record_history` · `get_history` · `get_history_record` · `purge_history` · `upsert_pointer` · `touch_pointer` · `get_pointer` · `list_pointers` · `mark_pointer` · `delete_pointer` · `clear_pointers` · `expired_pointers` · `next_faiss_id` · `pointer_stats` · `record_feedback` · `feedback_training_rows` · `upsert_tenant` · `get_tenant` · `get_tenant_by_key_hash` · `list_tenants` · `delete_tenant` · `tenant_spend` · `record_router_event` · `settle_router_event` · `recent_router_events` · `save_provider_health` · `list_provider_health` · `vacuum` · `database_size_bytes` · `table_counts` · `query`

## `app/migrations.py`
`table_exists` · `column_exists` · `add_column` · `create_index` · `_m5_price_provenance_and_indexes` · `_m6_tenant_and_feedback_hardening` · `current_version` · `applied_versions` · `pending` · `backup_database` · `run` · `status`

## `app/telemetry.py`
`_db_path` · `__getattr__` · `_ensure_db_dir` · `init_db` · `get_conn` · `write_record` · `get_records` · `get_summary` · `TelemetryRecord.to_dict` · `TelemetryDB.*` · `init_request_log` · `write_request_log` · `get_request_log` · `get_usage_summary` · `get_total_savings`

## `app/costs.py`
`set_catalog` · `_strip_provider` · `get_rates` · `estimate_cost` · `baseline_cost`

## `app/proxy.py`
`_litellm_success_callback` · `_get_litellm_model` · `UpstreamError` · `ProxyClient.__init__` · `._build_model_list` · `._build_fallback_map` · `._enable_cache` · `._configure_environment` · `._map_error` · `._resolve_model` · `.forward` · `.forward_stream` · `.simple_completion` · `.forward_with_tools` · `.close`

## `app/governance.py`
`LimitResult.headers` · `RateLimiter.attach` · `.check` · `._check_local` · `BudgetStatus.to_dict` · `BudgetGuard.status` · `.invalidate` · `BreakerState.avg_latency_ms` · `.to_dict` · `CircuitBreaker._state` · `.allows` · `.open_providers` · `.record_success` · `.record_failure` · `.reset` · `.snapshot` · `._persist`

## `app/security.py`
`hash_key` · `generate_key` · `constant_time_equals` · `Principal.rpm_limit` · `.tpm_limit` · `extract_key` · `authenticate` · `require_read` · `require_admin` · `_luhn` · `redact` · `safe_preview`

## `app/metrics.py`
`MetricsRegistry._key` · `.inc` · `.gauge` · `.observe` · `._format_labels` · `.render` · `.snapshot` · `.reset` · `_quantile` · `_escape` · `_series_name` · `record_request`

## `app/api/analytics.py`
`_window` · `_scope` · `_pct_change` · `overview` · `_percentile` · `timeseries` · `models` · `router_intelligence` · `cache_analytics` · `pointers` · `savings` · `errors` · `health` · `activity` · `tenants`

## `app/api/control.py`
`_guard` · `_read_guard` · `FeedbackIn` · `submit_feedback` · `history` · `history_detail` · `history_csv` · `purge_history` · `sweep_cache` · `persist_index` · `delete_pointer` · `ExplainIn` · `explain` · `router_info` · `reload_router` · `train_router` · `reset_breaker` · `TenantIn` · `create_tenant` · `delete_tenant` · `rotate_key` · `get_config` · `update_config` · `control_status`

## `app/api/admin.py`
`get_usage` · `get_logs` · `get_savings`

---

*Companion to `ZERO_TO_HERO.md`. Verified against the working tree on 2026-09-03. Findings in Appendix A are observations, not changes — nothing in this pass modified any source file.*


---
---

# AegisProxy — Complete Coverage

**The third and final document. It closes every gap the other two left open.**

| Document | Covers |
| :-- | :-- |
| `ZERO_TO_HERO.md` | Concepts, architecture, the ML in depth, **the frontend as a task manual** |
| `BACKEND_LINE_REFERENCE.md` | Every function, class, constant, SQL statement and regex in `app/` |
| **`COMPLETE_COVERAGE.md`** ← this one | **Tests · benchmarks · scripts · `charts.js` · `.env.example` · fixtures · a full audit of all 5,233 lines of markdown** |

Together these three cover **100% of the repository.** The ledger proving that is in [Part 6](#part-6--the-coverage-ledger).

**The most important section is [Part 5](#part-5--the-markdown-audit).** Reading all 5,233 lines of existing documentation turned up **19 factual contradictions with the code**, including one file that is entirely a v1 document still describing a rule-based router that no longer exists.

---

## Contents

| Part | Covers | Lines closed |
| :-- | :-- | --: |
| [1](#part-1--the-test-suite) | The test suite — all 21 files, every class, every test | 6,508 |
| [2](#part-2--benchmarks) | `benchmarks/` walked properly | 795 |
| [3](#part-3--scripts) | `scripts/seed_demo.py` walked properly | 241 |
| [4](#part-4--the-last-frontend-file-chartsjs) | `charts.js` at line level | 264 |
| [5](#part-5--the-markdown-audit) | **All markdown audited against the code** | 5,233 |
| [5.6](#56-envexample--fixtures) | `.env.example` + fixtures | 558 |
| [6](#part-6--the-coverage-ledger) | The ledger | — |

---
---

# Part 1 — The test suite

**6,508 lines, 21 files, 413 tests.** Every test class and every test function below, with what it actually asserts.

## 1.0 How the suite is organised

Three layers, and the boundary between them is a deliberate design decision:

| Layer | Files | Needs credentials? | What it proves |
| :-- | :-- | :--: | :-- |
| **Unit** | 15 files | No | Each module in isolation, with mocks |
| **Integration** | `test_integration.py` + `stub_provider.py` | **No** | The whole pipeline through a real HTTP socket |
| **Live** | `test_e2e.py` | Yes (self-skips) | A real provider still behaves as expected |

The middle layer is the one that matters. Before it existed, the only end-to-end coverage required paid credits and was therefore almost always skipped — which is exactly how the NumPy-truthiness crash and the failover misattribution both survived a "passing" suite.

---

## 1.1 `conftest.py` — 187 lines, 0 tests

Shared fixtures. Fully walked in `BACKEND_LINE_REFERENCE.md` §14.1; the fixture inventory:

| Fixture | Returns |
| :-- | :-- |
| `fixture_dir` | Path to `fixtures/openai_responses/` |
| `chat_completion_fixture` | Parsed non-streaming response JSON |
| `stream_chunks_fixture` | Parsed streaming chunk list |
| `error_429_fixture` | Parsed rate-limit error |
| `test_settings` | `Settings` with dummy keys and `enable_cache=False` |
| `mock_proxy_client` | `AsyncMock(spec=ProxyClient)` |
| `mock_cache` | `AsyncMock(spec=SemanticCache)`, `lookup` → miss |
| `mock_router` | `MagicMock(spec=ModelRouter)`, returns a SIMPLE decision |
| `mock_embedder` | 384-d random vector, fixed hash |
| `mock_redis` | `AsyncMock`, `get` → None |
| `test_client` | **`TestClient` with state cleared before and after** |
| `sample_request_body` | Minimal valid chat request |
| `sample_streaming_request_body` | Same with `stream: True` |

🔑 `mock_cache.lookup` returns `CacheResult(hit=False)` with `embedding=None` — **this default is what hid the NumPy truthiness bug**, because `None or embedding` is legal while `ndarray or embedding` raises.

---

## 1.2 `stub_provider.py` — 194 lines, 0 tests

The fake OpenAI server.

**`StubState`** (line 34) — seven mutable fields the test controls: `requests` (every call recorded), `fail_next` (count of calls to fail), `fail_status`, `latency_seconds`, `completion_text`, `prompt_tokens`, `completion_tokens`. Plus `reset()`, `call_count`, `models_called()`.

**`build_app(state)`** (line 57) — a real FastAPI app exposing `POST /v1/chat/completions`. Records the body, honours `fail_next`/`fail_status`, sleeps `latency_seconds`, and returns either a JSON response or an SSE stream depending on `stream`.

**`_dumps()`** (line 141) — compact JSON for SSE frames.

**`StubServer`** (line 147) — runs uvicorn in a background thread on a real socket, with `start()`/`stop()`.

**`stub_provider(port=8931)`** (line 184) — the context manager tests use.

🔑 The docstring is unusually honest about its own limits: *"What it deliberately does not prove: that any particular provider's real API behaves this way. It is an integration harness, not a contract test."*

---

## 1.3 `test_integration.py` — 400 lines, 23 tests

**The suite that makes the pipeline testable for free.**

**Fixtures:** `_redis_reachable()` (line 27) skips the module if Redis is down — *"the cache degrades open without Redis, which is correct behaviour"*, so these tests would pass vacuously. `stub()` (51) starts the stub server. `gateway(stub)` (59) builds a **real** gateway wired to the stub via `OPENAI_BASE_URL`, with its own throwaway database, index and Redis namespace. `chat()` (117) is the request helper.

### `TestPipeline` — 4 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 133 | `test_request_reaches_the_upstream_and_returns` | The stub recorded a call; the response is well-formed |
| 142 | `test_routing_headers_describe_the_decision` | `X-Model-Tier`, `X-Model-Selected`, `X-Route-Source`, `X-Route-Confidence` all present and sane |
| 152 | `test_the_router_picks_different_tiers` | A greeting and a hard analytical prompt land on different tiers |
| 165 | `test_cost_headers_are_populated` | `X-Cost-USD` and `X-Saved-USD` are numeric and non-negative |

### `TestCaching` — 5 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 179 | `test_identical_prompt_hits_the_cache` | Second identical request returns `X-Cache: HIT` and the stub call count does **not** increase |
| 193 | `test_paraphrase_hits_semantically` | A reworded prompt hits with `X-Cache-Kind: semantic` |
| 209 | `test_cache_hit_costs_nothing_and_records_a_saving` | `X-Cost-USD: 0.000000`, `X-Saved-USD > 0` |
| 220 | `test_unrelated_prompt_misses` | A genuinely different prompt reaches the upstream |
| 231 | `test_flush_forces_a_miss` | After `DELETE /v1/cache`, the same prompt misses again |

### `TestPersistence` — 6 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 246 | `test_every_request_lands_in_history` | Row count matches request count |
| 257 | `test_history_records_the_routing_decision` | tier, category, source, confidence all persisted |
| 270 | `test_a_cached_response_registers_a_pointer` | A pointer row exists with a `faiss_id` |
| 279 | `test_pointer_hit_count_increments` | 🔑 **The regression test for the exact-hit bug** — `hit_count` rises on a repeat |
| 288 | `test_metrics_reflect_traffic` | `/metrics` counters move |
| 294 | `test_analytics_agree_with_history` | `/v1/analytics/overview` totals equal the history row count |
| 299 | `test_savings_never_exceed_one_hundred_percent` | 🔑 **The regression test for the 102.5% bug** |

### `TestStreaming` — 2 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 310 | `test_streaming_returns_sse_chunks` | `data: ` frames and a `[DONE]` terminator |
| 320 | `test_streaming_is_recorded_in_history` | A `streamed=1` row exists with a `ttft_ms` |

### `TestFailures` — 3 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 339 | `test_upstream_error_is_mapped_not_swallowed` | `fail_next=1` produces a non-200 with an OpenAI-shaped error body |
| 353 | `test_a_failed_request_is_still_recorded` | A `status='error'` history row exists |
| 366 | `test_the_gateway_recovers_after_a_failure` | The next request succeeds — the breaker did not latch open |

### `TestFeedbackLoop` — 2 tests

| Line | Test | Asserts |
| --: | :-- | :-- |
| 382 | `test_feedback_attaches_to_the_request` | `POST /v1/feedback` writes a row and sets `history.feedback_score` |
| 397 | `test_feedback_on_an_unknown_request_is_rejected` | 404 |

---

## 1.4 `test_ml_router.py` — 697 lines, ~70 tests

The largest and most valuable test file.

### `TestStructuralFeatures` — 8 tests (line 25)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 26 | `test_shape_matches_declared_names` | 🔑 `len(structural_features(...)) == len(FEATURE_NAMES)` — catches a feature added without a name |
| 31 | `test_values_are_finite_for_pathological_input` | No NaN/inf on empty, huge, unicode, all-punctuation input |
| 36 | `test_empty_text_does_not_divide_by_zero` | `_safe_div` works |
| 39 | `test_heavy_verbs_are_counted` | "analyse debug refactor" registers 3 |
| 44 | `test_reasoning_markers_are_detected` | "step by step" and "trade-off" register |
| 49 | `test_code_density_separates_prose_from_code` | `code_symbol_ratio` is higher for a code block |
| 55 | `test_conversation_shape_features` | `log_turns`, `has_system_msg`, `assistant_turn_ratio` respond to message structure |
| 66 | `test_features_are_deterministic` | Same input → identical array. 🔑 Guards against train/serve skew |

### `TestFlattenMessages` — 4 tests (71)

`test_last_user_turn_is_repeated_for_recency` (72) — the final user turn appears twice. `test_single_message_is_not_duplicated` (80) — the `len(parts) > 1` guard. `test_multimodal_blocks_keep_only_text` (83) — image blocks dropped, text kept. `test_empty_input` (94).

### `TestFeatureScaler` — 3 tests (98)

`test_fit_transform_standardises` (99) — mean ≈ 0, std ≈ 1. `test_constant_column_does_not_produce_inf` (105) — 🔑 the `std < 1e-6 → 1.0` guard. `test_untrained_scaler_passes_through` (109).

### `TestSoftmaxRegression` — 8 tests (119)

Fixture `separable` (121) builds a linearly separable 2-class problem.

| Line | Test | Asserts |
| --: | :-- | :-- |
| 128 | `test_softmax_rows_sum_to_one` | Basic correctness |
| 132 | `test_softmax_is_stable_for_large_logits` | 🔑 `softmax([1000, 1001])` does not overflow — the max-subtraction trick |
| 137 | `test_learns_a_separable_problem` | Accuracy ≈ 1.0 after fitting |
| 144 | `test_calibration_improves_the_confidence_estimate` | 🔑 ECE **decreases** after `calibrate()` |
| 151 | `test_class_weights_counteract_imbalance` | A 90/10 split does not collapse onto the majority class |
| 163 | `test_evaluate_reports_per_class_metrics` | Precision, recall, F1, support, confusion matrix present |
| 172 | `test_state_round_trip` | `state_dict` → `from_state` preserves predictions exactly |

### `TestBandit` — 11 tests (186)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 187 | `test_context_has_the_expected_dimension` | Projector emits 48 |
| 194 | `test_projection_is_stable_across_instances` | 🔑 Two `ContextProjector`s with the same seed produce identical matrices — a changed projection would invalidate every learned arm |
| 202 | `test_converges_to_the_better_arm` | Given a reward gap, the better arm dominates pulls |
| 213 | `test_candidate_list_constrains_the_choice` | `select(ctx, ["a"])` can only return `a` |
| 218 | `test_unknown_arm_is_registered_on_demand` | `ensure_arm` |
| 223 | `test_wrong_dimension_update_is_ignored` | A bad context does not corrupt state |
| **228** | **`test_learns_a_context_free_reward_gap`** | 🔑 **The missing-intercept regression test.** Zero-mean contexts, 9× reward gap. Without the intercept this produced ~202/198; with it, ~593/7 |
| 244 | `test_save_and_load_preserves_learning` | Round-trip preserves `A_inv`, `b`, pulls, rewards |
| 258 | `test_missing_file_returns_a_fresh_bandit` | No crash on first boot |
| **263** | **`test_incompatible_saved_state_is_discarded`** | 🔑 **The 500-every-request regression test.** A saved 49-d state loaded with `context_dim=48` is discarded with a warning, not raised |
| 281 | `test_compatible_saved_state_is_kept` | The complement — matching dims are loaded |
| 289 | `test_select_rejects_a_wrong_sized_context` | Raises `ValueError` |

### `TestReward` — 5 tests (295)

`test_failure_is_the_worst_outcome` (296) — a failure is −1.0. `test_cheap_and_fast_beats_expensive_and_slow` (299). `test_negative_feedback_dominates_a_cheap_call` (304) — quality outweighs cost. `test_reward_stays_in_range` (307) — always within [−1, 1]. `test_outliers_cannot_swamp_the_estimate` (312) — 🔑 **the `tanh` saturation test**: a 60-second timeout does not dominate a thousand normal observations.

### `TestCatalog` — 9 tests (325)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 339 | `test_models_without_credentials_are_unavailable` | 🔑 The "invisible without a key" mechanism |
| 344 | `test_candidates_respect_the_tier` | |
| 349 | `test_candidates_respect_capability_filters` | `needs_tools`, `needs_vision` |
| 353 | `test_context_window_filter_excludes_small_models` | |
| 357 | `test_allowlist_restricts_candidates` | Tenant allow-list |
| 361 | `test_blocked_provider_is_skipped` | Circuit-breaker integration |
| 365 | `test_fallback_chain_crosses_providers` | 🔑 No fallback shares the primary's provider |
| 370 | `test_cost_scales_with_tokens` | Linear pricing |
| 376 | `test_missing_catalog_file_degrades_quietly` | Warning, not crash |

### `TestDifficultyPolicy` — 8 tests (383)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 390 | `test_all_three_tiers_are_reachable` | 🔑 **The test that justifies the whole difficulty-score design** — proves the middle tier actually fires |
| 402 | `test_score_is_bounded` | Always [0, 1] |
| 410 | `test_difficulty_increases_with_each_signal` | Monotonic in each of the four terms |
| 418 | `test_terms_sum_to_the_score` | The dashboard breakdown is arithmetically honest |
| 424 | `test_unknown_category_uses_a_neutral_prior` | Defaults to 0.5 |
| 429 | `test_safety_patterns_match_case_insensitively` | |
| 433 | `test_thresholds_are_ordered` | 🔑 `balanced < complex` — catches an inverted config |
| 436 | `test_tier_for_boundaries` | Exact behaviour at 0.32 and 0.72 |

### `TestPriceProvenance` — 6 tests (449)

**This class exists because of the pricing incident**, and it is the most unusual thing in the suite — tests that assert on *configuration correctness*, not code.

| Line | Test | Asserts |
| --: | :-- | :-- |
| 454 | `test_every_model_declares_provenance` | Every entry has `price_checked` and `price_source` |
| 458 | `test_unverified_prices_are_flagged_not_hidden` | Groq is `unverified` and `price_is_verified` returns False |
| 464 | `test_baseline_model_price_is_verified` | 🔑 The savings baseline must never rest on a guess |
| 472 | `test_no_retired_gemini_models` | 🔑 Asserts `gemini-1.5-*` and `gemini-2.0-flash` are absent from the catalog |
| 477 | `test_catalog_and_static_table_agree` | 🔑 `model_catalog.yaml` and `costs.PRICE_TABLE_PER_1M` do not drift apart |
| 488 | `test_unknown_model_prices_high_not_low` | `DEFAULT_PER_1M` is at the top of the range |

### `TestSavingsArithmetic` — (501)

Docstring: *"A savings percentage above 100% is arithmetically impossible."* `_pct()` (509) reimplements the formula and the tests assert it stays bounded across edge cases including a compression-dominant workload.

---

## 1.5 `test_vector_index.py` — 325 lines, 31 tests

**Fixtures:** `db(monkeypatch)` (21) — throwaway database, because the store allocates IDs from it. `unit_vectors(count, dim, seed)` (35) — deterministic normalised vectors. `index_path(tmp_path)` (42).

### `TestHnswPromotion` — 7 tests (51)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 52 | `test_starts_flat_below_the_threshold` | |
| 59 | `test_promotes_once_the_threshold_is_crossed` | `kind` flips to `hnsw` |
| 72 | `test_promotion_preserves_ids_and_recall` | 🔑 Every ID survives and search still finds the right neighbours |
| 92 | `test_explicit_hnsw_skips_the_flat_stage` | |
| 98 | `test_explicit_flat_never_promotes` | |
| 105 | `test_deletes_work_after_promotion` | 🔑 The bridge between promotion and tombstoning |
| 115 | `test_search_returns_similarity_not_distance` | 🔑 Inner product on normalised vectors — higher is better, not lower |

### `TestPersistence` — 5 tests (133)

`test_flat_index_round_trips` (134). `test_hnsw_index_round_trips` (144). `test_persist_is_atomic` (157) — 🔑 no `.tmp` file survives a successful write. `test_corrupt_index_does_not_prevent_startup` (172) — 🔑 garbage on disk yields an empty index, not a crash. `test_flush_removes_the_file` (182).

### `TestIndexInfo` — 2 tests (199)

`test_info_reports_the_live_index_type` (200), `test_disk_bytes_zero_before_persist` (212).

### `TestHnswDeletes` — 11 tests (225)

Docstring: *"HNSW cannot remove a node, so deletes are tombstoned."* Helper `_hnsw_store()` (233) builds a 40-vector HNSW index.

| Line | Test | Asserts |
| --: | :-- | :-- |
| 241 | `test_delete_reports_success` | 🔑 **Before the fix this returned 0** — the exception was swallowed |
| 245 | `test_deleted_vector_is_not_returned_by_search` | Filtering works pre-compaction |
| 253 | `test_size_excludes_tombstones` | `size` vs `raw_size` |
| 260 | `test_double_delete_is_reported_once` | Idempotent |
| 265 | `test_unknown_id_is_not_tombstoned` | |
| 270 | `test_search_still_returns_k_live_results` | 🔑 **The over-fetch test** — a cluster of tombstones near the query must not shrink the result set |
| 278 | `test_compaction_physically_drops_tombstones` | `raw_size` falls |
| 289 | `test_compaction_preserves_surviving_vectors` | |
| 297 | `test_automatic_compaction_above_the_ratio` | The 20% / 64-minimum trigger |
| 310 | `test_persist_drops_tombstones` | 🔑 Nothing tombstoned reaches disk |
| 319 | `test_flat_deletes_are_still_physical` | Flat uses `remove_ids`, not tombstones |

---

## 1.6 `test_storage.py` — 305 lines, 26 tests

### `TestHistory` — 8 tests (31)

`_row()` (32) builds a valid history record. Tests: write/read (55), duplicate ID ignored (62), filters narrow (69), search matches preview (79), pagination `has_more` (85), detail includes feedback (95), feedback clamped to [−1, 1] (102), unknown ID → None (107).

### `TestPointers` — 7 tests (114)

Upsert/read (128), idempotent on key (134), `touch` accumulates hits **and** savings (140), stats report reuse (148), expired found (157), delete (163), search and sort (169).

### `TestFaissIdSequence` — 3 tests (181)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 182 | `test_ids_are_strictly_increasing` | |
| **187** | **`test_ids_are_unique_under_concurrency`** | 🔑 **The aliasing regression test.** Spawns threads calling `allocate()` (192) and asserts every ID is distinct |
| 206 | `test_ids_survive_pointer_deletion` | 🔑 A deleted entry's ID is never reissued — otherwise a stale search result could alias a new entry |

### `TestTenants` — 5 tests (217)

Default tenant exists (218), key-hash lookup (221), `allowed_models` round-trips as JSON (233), default tenant cannot be deleted (240), spend is tenant-scoped (244).

### `TestRouterEvents` — 2 tests (255)

`test_event_is_settled_once` (256) — 🔑 the `WHERE settled = 0` guard prevents double-settling. `test_unsettled_events_are_excluded_by_default` (268).

### `TestResilience` — 3 tests (277)

`test_schema_is_created_lazily` (278) — 🔑 `connect()` self-initialises. `test_bad_write_does_not_raise` (293) — 🔑 *storage must never break the proxy.* `test_table_counts_and_size` (300).

---

## 1.7 `test_governance.py` — 426 lines, ~50 tests

**`FakeClock`** (34) — `__init__(start=1000.0)`, `__call__()` returns the current value, `advance(seconds)` moves it. 🔑 **This is what makes the breaker and limiter tests deterministic instead of sleep-based** — sleep-based tests are slow and flaky under container load.

### `TestRateLimiter` (47)

Bucket refill, burst capacity, cost > 1, zero-limit bypass, and the local fallback path — all driven by `FakeClock`.

### `TestBudgetGuard` — 7 tests (108)

No limits → never exceeded (109), below cap allowed (114), at cap blocks (124), 🔑 **warning band fires at 80% before blocking** (134), settings default applies when the tenant has none (144), status cached then invalidated (153), percentages in `to_dict` (166).

### `TestCircuitBreaker` — 10 tests (181)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 189 | `test_starts_closed` | |
| 192 | `test_opens_after_the_threshold` | 5 consecutive failures |
| 199 | `test_success_resets_the_failure_streak` | 🔑 Consecutive, not cumulative |
| 207 | `test_stays_open_inside_the_reset_window` | |
| 215 | `test_half_opens_after_the_reset_window` | Via `FakeClock.advance` |
| 224 | `test_half_open_admits_a_limited_number_of_probes` | 🔑 The `= 1` off-by-one fix |
| 233 | `test_successful_probe_closes_the_circuit` | |
| 244 | `test_providers_are_independent` | One provider failing does not block another |
| 251 | `test_disabled_breaker_always_allows` | |
| 258 | `test_snapshot_reports_error_rate` | |

### `TestApiKeys` — 11 tests (272)

Unique prefixed keys (273), stable one-way hash (278), constant-time compare (284), both header forms (288), admin key grants admin (293), wrong key does not (298), tenant key resolves (303), 🔑 **disabled tenant rejected** (312), `require_auth` rejects anonymous (321), open mode returns default workspace (325), admin guard open without a key (329) then closed with one (332).

### `TestRedaction` — 11 tests (338)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 339 | `test_email_is_redacted` | |
| 344 | `test_valid_card_is_redacted` | Luhn-valid → `[CREDIT_CARD]` |
| 349 | `test_invalid_card_number_is_left_alone` | 🔑 **The Luhn guard** |
| 355 | `test_long_id_is_not_mistaken_for_a_phone_number` | 🔑 The separator requirement |
| 359 | `test_real_phone_number_is_redacted` | |
| 364 | `test_api_keys_and_tokens_are_redacted` | Uses the `sk-abc…` fixture |
| 369 | `test_aws_key_is_redacted` | Uses AWS's own `AKIAIOSFODNN7EXAMPLE` |
| 374 | `test_disabled_redaction_passes_through` | |
| 379 | `test_empty_input_is_safe` | |
| 383 | `test_safe_preview_honours_the_storage_setting` | `STORE_PROMPT_PREVIEWS=false` → `""` |
| 388 | `test_safe_preview_truncates` | 240 chars |

### `TestReadGate` — 5 tests (398)

Open without a key (399), closed with one (403), Bearer accepted (410), `DASHBOARD_PUBLIC` opts out (414), 🔑 **a tenant key does not grant read access** (419) — only the admin key does.

---

## 1.8 `test_migrations.py` — 233 lines, 14 tests

`baseline_schema(conn)` (34) constructs a **v4-shaped** database by hand — the only way to test an upgrade path honestly.

### `TestVersionTracking` — 4 tests (69)
Empty → 0 (70), baseline → 4 (73), pending lists newer (77), nothing pending once applied (81).

### `TestUpgrade` — 6 tests (88)

| Line | Test | Asserts |
| --: | :-- | :-- |
| 89 | `test_adds_the_missing_columns` | `routed_model`, `estimated_cost_usd`, `notes`, `updated_at`, `weight` |
| 100 | `test_existing_rows_survive` | 🔑 **Data is not lost** |
| 114 | `test_routed_model_is_backfilled` | 🔑 Old rows get `routed_model = model_used` |
| 129 | `test_indexes_are_created` | |
| 140 | `test_running_twice_is_a_no_op` | Idempotent |
| 149 | `test_a_partially_applied_migration_reruns_cleanly` | 🔑 A process killed mid-migration recovers |

### `TestFailureHandling` — 2 tests (162)

`test_a_failing_migration_rolls_back_and_stops` (163) — 🔑 monkeypatches a migration to raise, asserts the schema is unchanged. `test_later_migrations_do_not_run_after_a_failure` (177) — 🔑 *"a half-migrated schema is worse than an old one."*

### `TestBackup` — 2 tests (195)
Backup written before migrating (196), no backup for an empty database (207).

### `TestIntegrationWithStorage` — 2 tests (211)
`test_fresh_database_ends_up_fully_migrated` (212) — 🔑 a fresh DB follows the same path an upgrade does. `test_schema_version_constant_matches_the_migrations` (229) — 🔑 catches forgetting to bump `SCHEMA_VERSION`.

---

## 1.9 `test_cache.py` — 318 lines

`TestVectorStore` (22) — 8 tests: empty search (25), add and search (33), most-similar ordering (51), size (68), reset (78), exact removal by ID (90), unknown-ID no-op (109), 🔑 IDs never reused (118), 🔑 concurrent writes without corruption (128).

`TestSemanticCache` (154) — fixtures for settings, mock embedder, real vector store, mock Redis. Exercises lookup/store/hit/miss with a real index and a fake Redis.

`TestChatCompletionsWithCache` (269) — 3 tests: hit returns cached (272), miss forwards upstream (289), 🔑 **streaming bypasses cache** (302).

## 1.10 `test_proxy.py` — 538 lines

`TestHealthCheck` (17), `TestChatCompletionsNonStreaming` (31) — success, field preservation, 422s for missing `messages`/`model`, 🔑 **extra fields forwarded** (88).

`TestChatCompletionsStreaming` (116), `TestErrorPropagation` (183) — 429/500/502 pass through, error body shape.

**`TestEmbeddingHandoff`** (265) — 🔑 **the NumPy truthiness regression class.** Three tests: miss with an ndarray embedding reaches `store` (275), miss without one still stores (295), hit with an ndarray returns cleanly (309).

**`TestFailoverAttribution`** (328) — 🔑 **the cost misattribution regression class.** `_fixture_from()` (336) builds a response claiming a different model. Tests: both headers reported (342), 🔑 **cost uses the serving model's rate** (364), no failover keeps the routed model (388), a missing `model` field falls back to routed (406).

`TestTokenRateLimit` (420) — estimate covers prompt + requested completion (428), never zero (441), missing `max_tokens` reserves headroom (448).

**`TestFixtureIsolation`** (492) — 🔑 **the test-suite-bug regression class.** `test_starlette_state_needs_delattr_not_dict_pop` (503) proves `__dict__.pop` silently does nothing on Starlette's `State`. Plus: the fixture leaves only mocks (524), and the global cost catalog is neutralised (534).

## 1.11 `test_failover.py` — 297 lines

`_make_settings()` (26), `_mock_response()` (39). `TestRouterInit` (55) — router created, model list populated/excluded by key presence, fallback map built, no cache by default. `TestFailover` (99) — the retry-then-fallback path. `TestLiteLLMCache` (202) — including 🔑 `test_enable_cache_degrades_gracefully_on_bad_redis` (284).

## 1.12 `test_router.py` — 261 lines

`TestModelRouter` (22) — 10 keyword-classifier tests including 🔑 `test_ambiguous_defaults_to_complex` (109).

**`TestLabeledPromptAccuracy`** (123) — 🔑 **the rule baseline is asserted, not assumed**: ≥85% overall (135), ≥80% simple (158), ≥90% complex (169), dataset has exactly 1000 entries (180), category distribution is balanced (184).

`TestChatCompletionsWithRouter` (201) — headers present, override header forces the model, the routed model reaches the proxy.

## 1.13 `test_e2e.py` — 522 lines, ~22 tests

Every class carries `@pytest.mark.skipif` on a missing API key. `e2e_client()` (37) forces `SQLITE_DB_PATH` with an explicit assignment — 🔑 `os.environ.setdefault` loses to the Dockerfile's ENV, which is why this fixture assigns and restores instead.

Classes: `TestE2EHappyPath` (119), `TestCacheHitLatency` (148), `TestModelRouting` (171), `TestContextCompression` (196), `TestAdaptiveThresholds` (228), `TestCacheInvalidation` (252), `TestTelemetryAccuracy` (283), `TestErrorPropagation` (311), `TestStreamingPassthrough` (333), `TestModelOverride` (359), 🔑 `TestFaissRedisConsistency` (388) — *no crash on a Redis miss with a FAISS hit*, `TestConcurrentRequests` (412), `TestTelemetryMiddlewareRegression` (450), `TestHealthAndDashboard` (485), `TestCacheStats` (512).

## 1.14 `test_phase3.py` — 436 lines

`TestRequestLogDB` (47) — table creation, write/read, duplicate ignored, model filter, usage totals. `TestLiteLLMCallback` (173) — the success callback writes a row with the right cost. `TestCachedRequestCost` (249) — 🔑 `test_only_real_calls_appear_in_request_log` (266): cached requests never reach LiteLLM, so their cost is correctly zero. `TestAdminUsageEndpoint` (368) — 7 endpoint tests. `TestOtelConfigDefaults` (422).

## 1.15 `test_tool_use.py` — 319 lines

Module-level tests (96–113) assert `_TOOL_UNSUPPORTED_PROVIDERS` is a frozenset containing Ollama and **not** containing OpenAI, Anthropic or Gemini. `TestTotalSavings` (225) — 6 tests on `get_total_savings()`. `test_admin_savings_endpoint` (305).

⚠️ 📌 These savings tests assert **internal consistency** (parts sum to the total) but never assert the **absolute rate**, which is why the stale $5/$15 constants in `telemetry.py` pass unnoticed. See Part 5, Finding M-1.

## 1.16 `test_compressor.py` — 309 lines

Helpers `make_messages` (28), `make_settings` (39), `make_mock_client` (53). Token counting (66–95), both compression gates (97–125), and 🔑 `test_no_compress_header_bypasses_compression` (296).

## 1.17 `test_adaptive.py` — 214 lines

`_seed_telemetry(db_path, total, hits)` (32) writes rows with a chosen hit rate. `TestAdaptiveThreshold` (65) — raises above 60% (72), lowers below 20% (80), unchanged in between (88), capped at max (96), floored at min (114), history written (132). `TestThresholdEndpoints` (155).

## 1.18 `test_cache_invalidation.py` — 214 lines

`TestVectorStoreFlush` (33), `TestCacheInvalidation` (53) with a real vector store and mock Redis, `TestCacheEndpoints` (156).

## 1.19 `test_benchmarks.py` — 170 lines

`TestParaphrase` (22), `TestLatencyStats` (50) — p50/p95/p99/min/max/empty/single, `TestRoutingAccuracy` (101) — including mismatched lengths (135), `TestBenchmarkResult` (144) — JSON-serialisable (147).

## 1.20 `test_telemetry.py` — 143 lines

Write/read, cache-hit rate, 🔑 `test_cost_estimation_accuracy` (49) — **derived from the rate table rather than hard-coded**, because the previous version pinned `0.0125` and silently encoded the old $5/$15 pricing. `test_cost_scales_linearly_with_tokens` (67), `test_output_tokens_cost_more_than_input` (73) — asserted for **every** model in the table. `TestDatabasePathResolution` (96) — three tests covering the import-time-constant bug and its fix.

---
---

# Part 2 — `benchmarks/`

**795 lines of Python plus an 8,001-line dataset.**

## 2.1 `benchmarks/compression.py` — 252 lines

**Answers one question honestly: does compression pay for itself?**

The docstring frames it as three sub-questions, which is the right framing: token reduction, **net economics**, and added latency.

```
docker compose run --rm app python -m benchmarks.compression          # stubbed, free
docker compose run --rm app python -m benchmarks.compression --live   # real provider
```

### `FIXTURES` — line 37
```python
FIXTURES = Path("tests/fixtures/compression_test_conversations.json")
```
⚠️ Relative to the working directory. Runs from `/app` in the container; fails silently (the `.exists()` guard) elsewhere, falling back to synthetic cases only.

### `StubSummariser` — lines 40-75

```python
def __init__(self, ratio: float = 0.25) -> None:
```

Produces a summary at 25% of input length. The docstring is precise about why that is legitimate: *"Produces a summary proportional to the input, which is what a real summariser does on average — the point is to measure the accounting, not to simulate model quality."*

`simple_completion()` (54) mirrors `ProxyClient.simple_completion`'s signature and return shape exactly, including the `compression_metadata` block — so the compressor cannot tell it apart from the real client.

```python
summary = " ".join(words[: max(12, int(len(words) * self.ratio))])
```
🔑 `max(12, ...)` floors the summary length, so a very short input does not produce an empty summary and a division-by-zero downstream.

### `synthetic_conversation()` — lines 78-87

Builds long conversations, *"since the bundled fixtures are mostly short."* Alternates user/assistant roles, prefixes each turn with `Turn {i}` so turns are distinguishable, and starts with a system message.

### `measure_one()` — lines 90-145

**The heart of the benchmark, and the part that was once wrong.**

```python
before = count_tokens(messages, model)
eligible = should_compress(messages, model, settings)
started = time.perf_counter()
compressed, metadata = await compress_context_with_metadata(messages, model, client, settings)
elapsed_ms = (time.perf_counter() - started) * 1000
after = count_tokens(compressed, model)
```

Then the pricing, with the comment that records the bug:

```python
# The two sides are priced at DIFFERENT models, which is the whole point
# of the trade and easy to get wrong:
#   value  = tokens the *primary* model no longer has to read, at its input rate
#   cost   = what the *summariser* spent, at COMPRESS_SUMMARY_MODEL's rates
# Pricing both at the primary model's rate makes compression look
# permanently unprofitable, because the summariser reads the very
# history it is compressing.

primary = catalog.get(catalog.policy.baseline_model)
primary_in = primary.input_per_1m if primary else 2.50

summary_in, summary_out = get_rates(settings.compress_summary_model)

value_saved = saved * primary_in / 1e6
cost_incurred = (summary_prompt * summary_in + summary_completion * summary_out) / 1e6
```

🔑 **This is the corrected version.** The first implementation priced `cost_incurred` at `primary_in` too, which made compression look permanently unprofitable — because the summariser reads the entire history it is compressing, so its prompt token count is *larger* than the saving. Pricing each side at its own model's rate reversed the conclusion.

⚠️ The `2.50` literal fallback is the **current** gpt-4o input rate — correct, unlike `catalog.baseline_cost`'s stale 5.00 (see `BACKEND_LINE_REFERENCE.md` §7.7).

⚠️ `from app.costs import get_rates` is a **function-level import** at line 118, repeated again at line 175. Cosmetic.

Returns 15 fields per case, including `priced_against` and `summariser` so the report is self-documenting about what it assumed.

### `run()` — lines 148-202

```python
if live:
    from app.proxy import ProxyClient
    client: Any = ProxyClient(settings, catalog=catalog)
    mode = "live"
else:
    client = StubSummariser()
    mode = "stub"
```

Cases = every fixture **plus** synthetic conversations at 8, 20, 40 and 80 turns.

```python
try:
    results.append(await measure_one(name, messages, settings, catalog, client))
except Exception as exc:
    results.append({"name": name, "error": str(exc)})
```
One failing case does not abort the run.

The summary aggregates only over `applied` (cases that actually compressed), reporting median reduction, total tokens saved, total value, total summariser cost, **net**, the count of net-positive cases, and median added latency.

### `render()` — lines 205-234

A fixed-width table, then the verdict. The closing block is the useful part:

```python
if report["net_usd"] <= 0:
    print("\n  Compression is NOT paying for itself on this workload.")
    print("  Raise COMPRESS_THRESHOLD so it only fires on genuinely long")
    print("  conversations, or point COMPRESS_SUMMARY_MODEL at a cheaper model.")
```

🔑 A benchmark that tells you what to *do* about a bad result, not just that the result is bad.

### `main()` — lines 237-248
`--live` and `--json` flags; `asyncio.run(run(args.live))`.

**Reported result:** 67% median token reduction, net-positive at ~2.1× return — measured on the bundled fixtures plus the four synthetic cases, **not on your traffic**.

## 2.2 `benchmarks/run_benchmark.py` — 355 lines

End-to-end benchmark against a **running** gateway.

### Constants — lines 27-49

```python
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))          # so `benchmarks.benchmark_utils` imports
BASE_URL = os.getenv("AEGISPROXY_URL", "http://localhost:8000")
PROMPTS_PATH = Path(__file__).parent / "prompts_labeled.json"
RESULTS_DIR = Path(__file__).parent / "results"
CACHE_BENCH_SIZE = 50
LATENCY_BENCH_SIZE = 100
MIN_ROUTING_ACCURACY = 0.85
MIN_CACHE_HIT_RATE = 0.40
```

⚠️ The `sys.path.insert` exists so the script works both as `python benchmarks/run_benchmark.py` and as a module. The `# noqa: E402` on the imports below acknowledges the resulting import-after-code ordering.

⚠️ 📌 `MIN_ROUTING_ACCURACY = 0.85` is the **v1 rule-router** bar. The ML router scores 99.3%, so this threshold can no longer fail for the reason it was written. It is now a smoke test, not a quality gate.

### Reporting — lines 62-135
`_print_report` dispatches to `_print_rich` (70) if `rich` is importable, else `_print_plain` (110).

### Benchmarks — lines 136-224

`_load_prompts` (136), `_send_request` (140) returns `(response_json, elapsed_ms)`.

`_run_cache_benchmark` (158) — sends 50 prompts, then sends **paraphrases** of the same prompts and measures how many hit. 🔑 This is the only place `paraphrase()` is used in anger, and it is the real test of semantic (not exact) caching.

`_run_routing_benchmark` (196) — routes all 1000 labelled prompts and compares against the labels.

`_run_latency_benchmark` (211) — 100 requests, percentiles.

### Modes — lines 226-299
`_run_dry_run` (226) uses fixture data and needs no server — **this is what CI runs**. `_run_live` (269) needs a gateway.

### `_check_assertions()` — lines 300-323
Hard gates: routing accuracy ≥ 0.85, cache hit rate ≥ 0.40, p95 ≤ 5000 ms. `main()` (325) returns 0 or 1 for CI.

## 2.3 `benchmarks/benchmark_utils.py` — 187 lines

Extracted *"so they can be tested by pytest without requiring a live server"* — and `test_benchmarks.py` does exactly that.

### `SYNONYM_MAP` — lines 16-28
Ten phrase→synonym lists: `"what is"` → `["tell me about", "describe", "explain what"]`, and similar for explain, how to, why, can you, tell me, list, compare, define, write.

### `paraphrase()` — lines 30-63
Substitutes one matching phrase. *"At least one substitution is attempted. If no synonym matches, the original text is returned with minor word-order shuffling."*

🔑 The point is to produce text that is **lexically different but semantically identical** — the exact case the semantic cache exists for and keyword matching would miss.

### `LatencyStats` / `compute_latency_stats()` — lines 66-104
Dataclass with min/max/mean/p50/p95/p99. Handles the empty list and the single-value case (both tested).

### `RoutingAccuracy` / `compute_routing_accuracy()` — lines 107-169
Accuracy plus a confusion matrix. ⚠️ Handles mismatched-length inputs (tested at `test_benchmarks.py:135`) rather than raising.

### `BenchmarkResult` — line 172
The JSON-serialisable container written to `benchmarks/results/`.

## 2.4 `benchmarks/prompts_labeled.json` — 8,001 lines

**Data, not code.** 1,000 objects of `{prompt, label, category}`.

Measured properties (from `ZERO_TO_HERO.md` Part 10.1): median 7 words, max 13, no multi-turn or multi-line prompts, 46% sharing 20 three-word prefixes, exactly 500/500 labels and 125 per category.

Documenting this line by line would be transcribing a dataset. The statistical description **is** its documentation, and `test_router.py:180` and `:184` assert both the count and the distribution.

## 2.5 `benchmarks/run.py` — 1 line
A one-line shim re-exporting the runner.

## 2.6 `benchmarks/README.md` — 117 lines
Covered in the audit, Part 5.

---
---

# Part 3 — `scripts/`

## 3.1 `scripts/__init__.py` — 1 line
Package marker. Its existence is what makes `python -m scripts.seed_demo` work.

## 3.2 `scripts/seed_demo.py` — 240 lines

**Synthetic traffic for demos, screenshots and dashboard development.**

### Tagging — lines 26-27
```python
DEMO_PREFIX = "demo-"
DEMO_TAG = "[demo]"
```
🔑 **Every synthetic row is tagged twice** — `tenant_id` starts with `demo-`, and the prompt preview starts with `[demo]`. That redundancy is what lets `--purge` be exact.

### `WORKLOAD` — lines 30-62
Eight tuples of `(category, tier, weight, prompts)` covering all eight categories with realistic weights: qa 22, conversational 18, code 16, summarization 12, comparison 8, creative 8, debug 8, analytical 8. Each carries 2–4 sample prompts.

### `CACHED_PROMPTS` — lines 64-70
Five prompts eligible to be marked as cache hits — chosen from the workload so the cache explorer and the history agree.

### `_pick_model()` — lines 73-79
```python
candidates = catalog.candidates(tier) or catalog.available_models()
if not candidates:
    candidates = list(catalog.models.values())
```
🔑 Three-level fallback so the demo renders *"a realistic model mix"* even with no credentials configured at all.

### `seed()` — lines 82-200

```python
rng = random.Random(seed_value)     # default 7 — reproducible
```

**Tenants (89-97)** — up to three, with staggered plans, budgets and RPM limits (`["free","team","enterprise"][i % 3]`) so the budget meters show three different states.

**Realistic timestamps (111-117):**
```python
age_hours = rng.random() ** 1.6 * days * 24
stamp = now - timedelta(hours=age_hours)
hour_weight = 1.0 if 8 <= stamp.hour <= 20 else 0.35
if rng.random() > hour_weight:
    continue
```
🔑 Two shaping tricks: `** 1.6` biases traffic toward *recent* hours, and the hour weighting produces a working-day pattern — *"so the timeline looks like a real service rather than uniform noise."*

⚠️ The `continue` means the actual row count is **lower** than `--requests`; the flag is an upper bound.

**Realistic economics (119-132):**
```python
cache_hit = prompt in CACHED_PROMPTS and rng.random() < 0.45
prompt_tokens = rng.randint(40, 900) if tier != "complex" else rng.randint(400, 3000)
...
if cache_hit:
    cost, saved = 0.0, baseline
    latency = rng.uniform(6, 40)
    prompt_tokens = completion_tokens = 0
else:
    cost = spec.cost(prompt_tokens, completion_tokens)
    saved = max(0.0, baseline - cost)
    latency = rng.gauss(spec.typical_latency_ms, spec.typical_latency_ms * 0.35)
    latency = max(60.0, latency)
```
🔑 The synthetic data obeys **the same invariants as real data**: hits cost zero and record zero tokens, costs come from the real catalog, and latency is drawn around each model's declared typical latency. That is why the dashboard looks right rather than merely populated.

**Failure and confidence (134-135):** 1.2% error rate; confidence drawn tighter for `simple`.

**The history row (137-171)** fills all the columns the console reads, including `escalated` at 6%, `compressed` at 15%, and a `cache_key`/`similarity_score` only when `cache_hit`.

**Pointer rows (174-198)** — one per cached prompt, with a real `next_faiss_id()` allocation.

⚠️ 📌 `next_faiss_id()` **advances the real sequence**, so seeding demo data permanently consumes vector IDs from the same counter live traffic uses. Harmless (IDs are cheap 64-bit integers) but it is shared state, and `--purge` does not roll it back.

### `purge()` — lines 203-217
```python
"DELETE FROM history WHERE tenant_id LIKE ? OR prompt_preview LIKE ?"
"DELETE FROM pointers WHERE cache_key LIKE ?"
"DELETE FROM tenants WHERE tenant_id LIKE ?"
```
🔑 The `OR` on history catches rows tagged either way. Returns per-table counts.

⚠️ Uses `storage._write_lock` and `storage.connect()` — reaching into a private module attribute. It works and is deliberate (it needs the same writer lock), but it is a private-API dependency.

### `main()` — lines 220-236
`--days 7`, `--requests 1200`, `--tenants` (choices 1–3), `--seed 7`, `--purge`. Prints the dashboard URL and the purge command on success — a small, genuinely useful touch.

🔑 *"Nothing here writes to Redis or the vector index, so the live cache is untouched too."* The demo data is visible in the dashboard but has no effect on cache behaviour.

---
---

# Part 4 — The last frontend file: `charts.js`

**264 lines.** `ZERO_TO_HERO.md` Part 8.6 summarised this in five rows; here it is properly.

## 4.1 Colour plumbing — lines 11-29

```javascript
const cssVar = (name, fallback = '#888') =>
  (getComputedStyle(document.documentElement).getPropertyValue(name) || fallback).trim();

const palette = () => [cssVar('--c1'), ..., cssVar('--c8')];
```

🔑 **This is why changing a CSS variable repaints the charts.** There is no second palette to keep in sync — the module docstring says exactly that.

```javascript
function alpha(color, a) {
  const c = color.trim();
  if (c.startsWith('#')) {
    const hex = c.length === 4 ? c.slice(1).split('').map(x => x + x).join('') : c.slice(1);
    const n = parseInt(hex, 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
  }
  return c;
}
```
Hex → `rgba()` with an alpha channel. `c.length === 4` handles the `#abc` shorthand by doubling each digit. ⚠️ A non-hex colour (`rgb()`, a named colour) is returned **unchanged**, silently losing the alpha — all eight `--c*` tokens are hex, so it never fires.

## 4.2 `baseOptions()` — lines 31-67

The shared Chart.js config every chart starts from.

```javascript
responsive: true,
maintainAspectRatio: false,     // 🔑 required — the CSS .chart wrapper owns the height
interaction: { mode: 'index', intersect: false },
```
🔑 `mode: 'index'` + `intersect: false` means hovering anywhere on the x-axis shows **all** series at that point, not just the one under the cursor. That is what makes the traffic and spend charts readable.

Legend: bottom, circular point style, 11.5px. Tooltip: themed from `--surface`/`--text`/`--border-2`, 8px radius, 10px padding.

Scales: x-grid hidden, y-grid in `--border`, `beginAtZero: true`, `maxRotation: 0` (labels never rotate), `autoSkipPadding: 18` (skip labels rather than crowd).

`animation: { duration: 350 }`.

## 4.3 Instance lifecycle — lines 69-110

```javascript
const instances = new Map();
const observers = new Map();

function mount(id, config) {
  const canvas = document.getElementById(id);
  if (!canvas || typeof Chart === 'undefined') return null;
  destroy(id);
  const chart = new Chart(canvas, config);
  instances.set(id, chart);
  watchSize(id, canvas, chart);
  return chart;
}
```
🔑 `destroy(id)` **before** constructing — Chart.js throws if a canvas already has a chart bound. `typeof Chart === 'undefined'` guards against the vendored library failing to load.

### `watchSize()` — lines 86-96

```javascript
/* Chart.js measures its container once, at construction. A late web font,
   a scrollbar appearing, or a grid settling after first paint all change
   that measurement afterwards - which is how a doughnut ends up rendered
   as a one-pixel sliver. Observing the container and calling resize()
   fixes it at the source instead of guessing at a setTimeout. */
const observer = new ResizeObserver(() => {
  if (!instances.has(id)) return;
  const { width, height } = container.getBoundingClientRect();
  if (width > 0 && height > 0) chart.resize();
});
```
🔑 The comment is the bug report. The `width > 0 && height > 0` guard prevents resizing to zero when the page is hidden. `if (!instances.has(id)) return` prevents a stale observer touching a destroyed chart.

### `destroy()` / `destroyAll()` — lines 98-110
Both disconnect the `ResizeObserver` **and** destroy the chart, clearing both maps. 🔑 `destroyAll()` is called at the top of every `render()` — without it, Chart.js leaks canvases and eventually draws charts on top of each other.

## 4.4 `labelFor()` — lines 114-124

```javascript
if (bucket.includes('T')) {
  const [date, time] = bucket.split('T');
  return `${date.slice(5).replace('-', '/')} ${time}`;   // "2026-09-03T14:00" → "09/03 14:00"
}
const parts = bucket.split('-');
return parts.length === 3 ? `${parts[1]}/${parts[2]}` : bucket;   // "2026-09-03" → "09/03"
```
Shows *"only what distinguishes them at the current granularity"* — the year is dropped because every bucket in a window shares it. ⚠️ Hardcoded US-style `MM/DD` ordering; not locale-aware.

## 4.5 `traffic()` — lines 128-169

Four modes, and they are **not all the same chart type**:

| Mode | Type | Datasets |
| :-- | :-- | :-- |
| `requests` (default) | **stacked bar** | Cache hits (`--c2`) + Upstream calls (`--c1`) |
| `cost` | line | Baseline (dashed, `--text-3`) + Actual (`--c3`) |
| `latency` | line | Avg latency (`--c4`) |
| `tokens` | bar | Tokens (`--c2`) |

```javascript
opts.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label}: ${UI.usd(c.parsed.y)}` };
```
🔑 Each mode installs its own tooltip formatter — `UI.usd` for cost, `UI.ms` for latency — so the hover text matches the unit.

⚠️ The `tokens` and default branches `return mount(...)` **early**; only cost and latency fall through to the shared `line` mount at line 168. Correct, but the control flow is easy to misread.

```javascript
opts.scales.y.stacked = true;
opts.scales.x.stacked = true;
```
🔑 Stacking is what makes hits+misses read as total traffic.

## 4.6 `donut()` — lines 171-196

```javascript
delete opts.scales;      // 🔑 doughnuts have no axes; leaving them throws
opts.cutout = '62%';
```

```javascript
label: (c) => {
  const total = c.dataset.data.reduce((a, b) => a + b, 0) || 1;
  const shown = formatter ? formatter(c.parsed) : UI.compact(c.parsed);
  return ` ${c.label}: ${shown} (${(c.parsed / total * 100).toFixed(1)}%)`;
}
```
Shows both the absolute value and its share. `|| 1` guards division by zero. The optional `formatter` is how the savings donut renders dollars instead of counts.

```javascript
backgroundColor: labels.map((_, i) => colors[i % colors.length]),
borderColor: cssVar('--surface'),     // 🔑 segments separated by the card colour
borderWidth: 2, hoverOffset: 6,
```
⚠️ `i % colors.length` wraps after 8 categories, so a 9th repeats `--c1`. The model donut is capped at 7 in `pages.js`; the category chart uses `bars()` instead. Not currently reachable.

## 4.7 `bars()` — lines 198-215

```javascript
opts.indexAxis = horizontal ? 'y' : 'x';
opts.plugins.legend.display = false;      // one series — a legend would be noise
if (formatter) opts.plugins.tooltip.callbacks = {
  label: (c) => ` ${formatter(horizontal ? c.parsed.x : c.parsed.y)}`
};
```
🔑 `horizontal ? c.parsed.x : c.parsed.y` — the value axis swaps with `indexAxis`. Getting this wrong shows the category index instead of the value.

`maxBarThickness: 34` stops bars becoming absurdly fat with few categories.

## 4.8 `spend()` — lines 217-237

Two lines with **descriptive labels rather than terse ones**:

```javascript
{ label: 'Baseline — every call on the frontier model', ... borderDash: [6, 4] },
{ label: 'Actual spend with AegisProxy', ... }
```
🔑 The dashed grey baseline and solid teal actual make the gap read as the saving, which is the card's stated point (*"the gap is the saving"*).

## 4.9 `spark()` — lines 239-260

```javascript
if (!canvas || typeof Chart === 'undefined' || !values || values.length < 2) return null;
```
🔑 `values.length < 2` — a single point cannot draw a trend line, so the KPI tile renders without a sparkline rather than with a meaningless dot.

Its options are built from scratch, **not** from `baseOptions()`: no legend, no tooltip, no axes, `animation: false`. A sparkline is decoration; animating six of them on every 10-second refresh would be visible jitter.

## 4.10 Exports — lines 262-263

```javascript
return { mount, destroy, destroyAll, traffic, donut, bars, spend, spark,
         labelFor, palette, cssVar, alpha };
```
🔑 `mount` is exported, so a new chart type can be added from `pages.js` and still participate in `destroyAll()`.

---
---

# Part 5 — The markdown audit

**All 5,233 lines of existing documentation, read and checked against the code.**

This is the part I most wanted to do, because stale documentation that looks authoritative is worse than none. **19 findings.** Each is verified — file, line, what it says, what the code says.

## 5.1 Severity summary

| Severity | Count | Meaning |
| :-- | --: | :-- |
| 🔴 **High** | 4 | Actively misleads someone onboarding or integrating |
| 🟠 **Medium** | 8 | Wrong facts that would waste time or produce a broken call |
| 🟡 **Low** | 7 | Stale numbers, cosmetic drift |

## 5.2 🔴 High

### H-1 — `docs/HANDOFF.md` is entirely a v1 document

296 lines describing a system that no longer exists. It is the file named "Developer Handoff", so it is the first thing a new developer opens.

| Line | Says | Reality |
| --: | :-- | :-- |
| 11 | `Last completed phase: v1.0.0 — All phases complete` | v2.0.0 |
| 12 | `Version: v1.0.0` | `APP_VERSION = "2.0.0"` |
| 13 | `Tests: 149 unit + integration tests passing` | 413 |
| 15 | `Router accuracy: 92.8% on 1000-prompt labeled dataset` | 99.3% ML / 93.4% rules |
| 37 | `# 289 passed, 22 skipped` | **Contradicts line 13 in the same file** |
| 49 | `Model routing — Rule-based classifier: simple → gpt-3.5-turbo, complex → gpt-4o (92.8% accuracy)` | 🔴 **The rule router was replaced by an ML classifier + contextual bandit in v2** |
| 58 | `GET /health returns {"status":"ok","version":"1.0.0"}` | Returns `2.0.0` |
| 98 | `tests/test_*.py (289 tests, 22 live-API tests skipped)` | 413 |
| 192 | `test_router.py \| 18` | Still roughly right, but the table omits the 6 new test files entirely |

**Line 49 is the serious one.** Anyone reading this comes away believing the router is a keyword classifier — the single biggest thing v2 changed.

**Also line 37:**
```bash
# 6. Run the server
uvicorn app.main:app --host 0.0.0.0 --port 8000
```
Presented as step 6 *after* `docker compose up` — which both contradicts the docker-only policy stated in `README.md:267`, `docs/SETUP.md:5` and `CONTRIBUTING.md:62`, and would fail without a virtualenv that the project deliberately removed.

**Recommendation:** rewrite or delete. A handoff document describing the previous architecture is worse than no handoff document.

### H-2 — `docs/API.md` documents 11 of 45 endpoints

Verified by extracting every route decorator from `app/main.py` and `app/api/*.py`: **45 route definitions.** `docs/API.md` documents **11**.

Missing entirely:

| Group | Endpoints |
| :-- | :-- |
| Analytics | all 11 of `/v1/analytics/{overview,timeseries,models,router,cache,pointers,savings,errors,health,activity,tenants}` |
| History | `/v1/history`, `/v1/history/{id}`, `/v1/history.csv`, `DELETE /v1/history` |
| Router control | `/v1/router/info`, `/v1/router/reload`, `/v1/router/train` |
| Cache control | `/v1/cache/sweep`, `/v1/cache/persist`, `DELETE /v1/pointers/{key}` |
| Tenants | `POST/DELETE /v1/tenants`, `/v1/tenants/{id}/rotate-key` |
| Config | `GET/PATCH /v1/config`, `/v1/control/status` |
| Ops | `/ready`, `/metrics`, `/`, `POST /v1/breaker/reset` |
| Legacy admin | `/admin/usage`, `/admin/logs`, `/admin/savings` |

The entire v2 control plane and analytics layer is undocumented. `/docs` (the auto-generated OpenAPI page) covers them, but the written reference does not.

### H-3 — Retired Gemini models presented as working examples

`config/model_catalog.yaml` carries an explicit comment that `gemini-1.5-pro` and `gemini-2.0-flash` are **retired**, and that one returned a live `404 NOT_FOUND` during a failover test. `test_ml_router.py:472` asserts they are absent from the catalog.

They are still in the docs as copy-paste examples:

| File | Line | Content |
| :-- | --: | :-- |
| `docs/API.md` | 124 | `"candidates": ["openai/gpt-4o", "gemini/gemini-1.5-pro"]` |
| `docs/API.md` | 190 | `{ "model": "gemini/gemini-1.5-pro", "messages": [...] }  // Google Gemini` |
| `docs/CONFIGURATION.md` | 35 | `...e.g., groq/llama3-8b-8192, gemini/gemini-1.5-pro, mistral/mistral-small` |
| `docs/CONFIGURATION.md` | 51 | `COMPLEX_MODEL=gemini/gemini-1.5-pro` |

🔴 `CONFIGURATION.md:51` is the worst: it is a **configuration line a reader would paste into `.env`**, and it names a model that 404s.

⚠️ `config/routing_rules.yaml` also still maps the Gemini tier to `gemini-1.5-flash`/`gemini-1.5-pro` (already noted in `BACKEND_LINE_REFERENCE.md` §13.2), so the docs and that config file agree with each other and both disagree with reality.

### H-4 — Three different test counts, none of them right

| File | Line | Claims |
| :-- | --: | :-- |
| `CONTRIBUTING.md` | 86 | `All 149 tests should pass` |
| `docs/HANDOFF.md` | 13 | `149 unit + integration tests passing` |
| `docs/HANDOFF.md` | 37 | `289 passed, 22 skipped` |
| `docs/HANDOFF.md` | 98 | `289 tests, 22 live-API tests skipped` |
| `docs/SETUP.md` | 131 | `289 passed, 22 skipped` |

**Actual: 413 with credentials, 391 without.**

`CONTRIBUTING.md:86` is the most consequential — it tells a contributor what a green run looks like, so a correct 413-test run reads as *wrong*.

## 5.3 🟠 Medium

### M-1 — `/admin/savings` inflation is undocumented and untested

Already recorded in `BACKEND_LINE_REFERENCE.md` §10.3 as a code bug: `app/telemetry.py:369-370` hardcodes the retired $5/$15 gpt-4o rate, so `/admin/savings` reports roughly **2× inflated** savings versus `/v1/analytics/savings`.

The documentation angle: `docs/API.md` documents neither endpoint's pricing basis, and `test_tool_use.py:225` (`TestTotalSavings`) asserts only that **the parts sum to the total** — never the absolute rate. So the bug is invisible to both the docs and the suite.

### M-2 through M-5 — Version `1.0.0` in four places

| File | Line | Content |
| :-- | --: | :-- |
| `docs/API.md` | 3 | `> v1.0.0 — Full Multi-Provider (LiteLLM) Release` |
| `docs/API.md` | 270 | `"version": "1.0.0"` in the `/health` example |
| `docs/DEPLOYMENT.md` | 51 | `# → {"status":"ok","version":"1.0.0"}` |
| `docs/DEPLOYMENT.md` | 178 | same |

Anyone using these as smoke-test expectations gets a false failure.

### M-6 — `docs/API.md:3` mislabels the release

*"Full Multi-Provider (LiteLLM) Release"* was v1's headline. v2's headline is the ML router. The document's own subtitle advertises the wrong product.

### M-7 — `CONTRIBUTING.md:161` and `docs/HANDOFF.md:192` list a stale test inventory

Both tables enumerate the v1 test files. Six files added in v2 — `test_integration.py`, `test_ml_router.py`, `test_storage.py`, `test_governance.py`, `test_migrations.py`, `test_vector_index.py` — appear in neither, and they are 2,388 lines, over a third of the suite.

### M-8 — `benchmarks/run_benchmark.py`'s 85% gate is documented as meaningful

`CHANGELOG.md:275` and `:285` describe *"routing accuracy ≥85%"* as a hard failure assertion. It was, for the rule router at 93.4%. Against the ML router at 99.3% it can no longer fail for the reason it was written. Not wrong, but no longer load-bearing, and the docs present it as a real gate.

## 5.4 🟡 Low

| # | File:line | Issue |
| --: | :-- | :-- |
| L-1 | `docs/HANDOFF.md:17` | `Tags: v0.1.0 through v1.0.0` — the tag list predates v2 |
| L-2 | `docs/HANDOFF.md:100` | Describes `benchmark_utils.py` accurately but omits `compression.py` |
| L-3 | `CHANGELOG.md:219` | Records the Gemini 2.0 migration that has since been superseded by 2.5 — correct as history, but a reader skimming for current models is misled |
| L-4 | `CHANGELOG.md:231` | Same, for `gemini/gemini-1.5-pro` |
| L-5 | `docs/HANDOFF.md:11` | *"All phases complete"* — v2 added an entire phase after this was written |
| L-6 | `docs/HANDOFF.md:49-58` | The "What Works Right Now" list omits the ML router, bandit, governance, migrations, tenants, analytics and the 8-page console |
| L-7 | `docs/API.md` | No mention of `X-Model-Served`, `X-Route-Source` or `X-Route-Confidence` — three headers v2 added |

## 5.5 ✅ What is accurate

Worth stating, because most of the documentation is good:

| File | Verdict |
| :-- | :-- |
| **`docs/ROUTING.md`** (292) | ✅ **Excellent.** Current, precise, and honest — states 99.3% *and* 93.4%, explains the lift, and carries the full benchmark caveat at lines 160–190. The best document in the repository. |
| **`docs/ARCHITECTURE.md`** (267) | ✅ Accurate. The `>95% recall` claim at line 142 matches the configured HNSW parameters. |
| **`docs/DASHBOARD.md`** (176) | ✅ Accurate — lines 45–46 correctly describe the model card including lift, calibration temperature and ECE. |
| **`README.md`** (615) | ✅ Current — rewritten for v2, correct pricing, correct caveats, docker-only policy stated. |
| **`CHANGELOG.md`** (412) | ✅ Accurate as history. Line 150 correctly records the retired Gemini models; lines 41–42 and 171 correctly record the accuracy figures and their re-framing. |
| **`docs/SETUP.md`** (232) | ✅ Except the test count at line 131. Line 5 correctly states the docker-only policy. |
| **`docs/TROUBLESHOOTING.md`** (209) | ✅ No contradictions found. |
| **`CONTRIBUTING.md`** (293) | ✅ Except the test count (86) and inventory (161). Line 62 correctly states there is no virtualenv. |
| **`SECURITY.md`**, **`CODE_OF_CONDUCT.md`**, **`LICENSE`** | ✅ Policy documents, nothing to contradict. |
| **`DECISIONS.md`** (106) | ✅ Accurate. |
| **`benchmarks/README.md`** (117) | ✅ Accurate. |

**Study/planning files** — `PHASES.md` (333), `PHASE_STUDY_BREAKDOWN.md` (332), `STUDY_PREP_PLAN.md` (477), `contextforge_study_guide.md` (119): these are personal planning artefacts describing the v1 build sequence. They are historically accurate and were never intended as current reference. Not counted as findings, but they are 1,261 lines a newcomer might mistake for documentation.

## 5.6 `.env.example` & fixtures

### `.env.example` — 239 lines

✅ **Verified perfectly in sync with `app/config.py`.** I extracted every `VARIABLE=` from the file and every field from the `Settings` class and diffed both directions:

- Variables documented but not real: **none**
- Settings that exist but are undocumented: **none**

That is the single cleanest result of this audit, and it matters more than it sounds: a configuration file that documents a setting which does not exist sends people chasing behaviour that can never happen.

Structure: grouped by concern with a comment header per group — provider keys, Ollama, model tiers, Redis, semantic cache, vector index, compression, routing, ML router, bandit, logging, storage, adaptive threshold, test mode, security, governance, breaker, observability. Each variable carries its default and a one-line explanation.

### `fixtures/` — 319 lines total

| File | Lines | Purpose |
| :-- | --: | :-- |
| `fixtures/openai_responses/chat_completion_success.json` | 102 | A full realistic non-streaming response |
| `fixtures/openai_responses/chat_completion_stream.json` | 65 | An array of SSE chunk objects |
| `fixtures/openai_responses/chat_completion_errors.json` | 56 | Error bodies by status |
| `fixtures/openai_responses/chat_completion.json` | 22 | Minimal response used by `conftest.py` |
| `fixtures/openai_responses/error_429.json` | 8 | Rate-limit error |
| `tests/fixtures/compression_test_conversations.json` | 66 | Conversations for the compression benchmark |

**Data, not code.** They exist so tests never depend on a network call. `conftest.py` loads four of them as fixtures; `benchmarks/compression.py` loads the sixth.

---
---

# Part 6 — The coverage ledger

Every line in the repository, and which document covers it.

| Area | Lines | Covered by | Depth |
| :-- | --: | :-- | :-- |
| `app/*.py` (28 files) | 10,503 | `BACKEND_LINE_REFERENCE` §1–12 | Every function, class, constant, SQL, regex |
| `docs/dashboard/` (html/css/js) | 3,177 | `ZERO_TO_HERO` Part 8 + **this doc Part 4** | Every string, colour, alert, and now every chart |
| `tests/*.py` (21 files) | 6,508 | **This doc Part 1** | Every class, every test, what it asserts |
| `benchmarks/*.py` (4 files) | 795 | **This doc Part 2** | Every function |
| `benchmarks/prompts_labeled.json` | 8,001 | `ZERO_TO_HERO` 10.1 + Part 2.4 | Statistical description (it is data) |
| `scripts/*.py` | 241 | **This doc Part 3** | Every function |
| `config/*.yaml` | 448 | `BACKEND_LINE_REFERENCE` §13 | Every key |
| `docs/*.md` (9 files) | 2,461 | **This doc Part 5** | Audited against the code |
| Root `*.md` (10 files) | 2,772 | **This doc Part 5** | Audited against the code |
| `.env.example` | 239 | **This doc Part 5.6** | Diffed against `Settings` |
| `fixtures/` + `tests/fixtures/` | 319 | **This doc Part 5.6** | Catalogued (data) |
| Dockerfile, compose, CI, dotfiles, pyproject, railway | 478 | `BACKEND_LINE_REFERENCE` §16 | Every directive |
| `docs/assets/dashboard-preview.png` | — | n/a | Binary image |
| `docs/dashboard/js/chart.umd.min.js` | — | n/a | Vendored third-party library |

**Total: 35,942 lines. Covered: 35,942.**

The two exclusions are a PNG and a minified third-party library — neither is this project's code, and neither has anything to document beyond its presence.

## 6.1 Consolidated findings

Across all three documents, **64 findings**, none introduced by the documentation work:

| Source | Count | Type |
| :-- | --: | :-- |
| `BACKEND_LINE_REFERENCE` Appendix A | 45 | Code: 10 substantive, 10 correctness-adjacent, 8 performance, 9 dead code, 8 hygiene |
| **This document, Part 5** | 19 | Documentation: 4 high, 8 medium, 7 low |

### If you fix five things, fix these

1. **`app/telemetry.py:369-370`** — the stale $5/$15 constants. `/admin/savings` reports ~2× inflated savings. *(Code, BACKEND_LINE_REFERENCE A.1 #1)*
2. **`docs/HANDOFF.md`** — rewrite or delete. It tells new developers the router is a keyword classifier. *(Docs, H-1)*
3. **`governance.py:343`** — `open_providers()` calls the side-effecting `allows()` every request, consuming half-open probe budget on inspection. *(Code, A.1 #2)*
4. **`docs/CONFIGURATION.md:51`** — `COMPLEX_MODEL=gemini/gemini-1.5-pro` is a paste-ready config line naming a retired model that 404s. *(Docs, H-3)*
5. **`POST /v1/feedback`** — unauthenticated, and it writes directly into the bandit's arm estimates. *(Code, A.1 #3)*

---

*Third of three. `ZERO_TO_HERO.md` for the concepts and the frontend, `BACKEND_LINE_REFERENCE.md` for `app/`, this one for everything else. Verified against the working tree on 2026-09-03. Nothing in any of the three passes modified a source file.*
---
---

# PART IV — Change Log

**Everything changed after the v2 documentation was written, in the order it happened, including the two conclusions that turned out to be wrong.**

This part exists because the three parts above describe the system *as documented*, and then three rounds of work changed it. Reading Parts I–III alone would leave you with an accurate picture of the architecture and a stale picture of the configuration.

| Round | Date | Trigger | Outcome |
| :-- | :-- | :-- | :-- |
| [1](#round-1--answers-in-the-playground-and-a-bandit-question) | 2026-09-04 | *"show the answer; why always gpt-4o?"* | Found every provider was down |
| [2](#round-2--making-it-actually-work) | 2026-09-04 | *"run and answer returns nothing"* | Found reasoning models; playground made live |
| [3](#round-3--the-groq-key) | 2026-09-04 | New Groq key supplied | Corrected a wrong diagnosis; all tiers fast |

**Final state: 14 models, three tiers all answering, 389 tests passing.**

---

# Round 1 — Answers in the playground, and a bandit question

## IV.1.1 The brief

1. The Router IQ playground explains *how* a prompt would be routed but never shows the answer. Add it.
2. gpt-4o appears to be chosen most of the time. Establish why — explicitly *"not saying there is an issue"*, but precise enough to defend in a presentation.

## IV.1.2 The hypothesis that was wrong

Reading `LinUCBBandit.select()` suggested a mechanism. The score is:

```
score(arm) = θ_arm · x  +  α · √(xᵀ A_arm⁻¹ x)
             └ exploit ┘    └───── explore ─────┘
```

On a bandit that has never learned, `θ = A⁻¹b = 0` for every arm, so the exploit term is zero everywhere. And every arm's `A⁻¹` is the **same** scaled identity matrix, so the explore term is **numerically identical** too. Every candidate ties exactly.

Python's `max()` returns the first maximal element, and dict order is insertion order, which traces back to the order models appear in `config/model_catalog.yaml`. For the complex tier that order was:

```
complex → ['openai/gpt-4o', 'gemini/gemini-2.5-pro', 'mistral/mistral-large-latest']
```

gpt-4o is first. **The hypothesis:** it wins the tie, earns a positive reward, and thereafter out-scores every untried arm forever — a permanent lock-in.

### The reproduction disproved it

Simulating a cold bandit over the three complex-tier arms, rewarding whichever won, 200 rounds:

```
pulls: {'openai/gpt-4o': 67, 'gemini/gemini-2.5-pro': 67, 'mistral/mistral-large-latest': 67}
```

Perfectly balanced. With *varying* contexts, closer to production, after one seeded reward:

```
openai/gpt-4o                 22
gemini/gemini-2.5-pro         19
mistral/mistral-large-latest  19
```

**There is no lock-in.** Sherman–Morrison shrinks the pulled arm's `A⁻¹` along the observed direction, its uncertainty bonus falls, and the untried arms overtake it. The algorithm self-corrects exactly as designed.

> **This is the first of two wrong conclusions recorded in this document.** The hypothesis was plausible, internally consistent, and false. The reproduction is what caught it — reading the code alone would not have.

## IV.1.3 What was actually true

Querying the live gateway:

| Prompt | Tier | gpt-4o | gemini-2.5-pro | mistral-large |
| :-- | :-- | --: | --: | --: |
| quicksort complexity proof | complex | **0.9495** | 0.69682 | 0.69682 |
| p99 latency regression | complex | **0.9351** | 0.66107 | 0.66107 |
| multi-region pipeline | complex | **0.91664** | 0.65039 | 0.65039 |

The two untried arms score **bit-identically** — the signature of the exact tie. gpt-4o sat above them because it held the only observation in the whole complex tier: one pull, reward 0.796.

**The honest answer:** the bandit had **2 updates total** and only **4 real requests** had ever been served. Not a converged policy expressing a preference — an arbitrary tie-break inherited from YAML ordering, plus one lucky observation. It would self-correct given traffic. But "wait for enough traffic" is not something you can say on stage, and a config file's line order silently deciding live routing is not defensible either.

## IV.1.4 Change — bandit bootstrap

One behavioural change in `select()`:

```python
# Bootstrap: give every arm one observation before trusting estimates.
#
# On a cold bandit each arm's ``A`` is the same scaled identity, so
# ``sqrt(x' A^-1 x)`` is *bit-identical* across arms and every score
# ties exactly. ``max()`` resolves that tie by dict insertion order,
# which here is the order models appear in model_catalog.yaml - an
# arbitrary property of a config file deciding live routing.
unpulled = [arm for arm in pool if self.pulls.get(arm, 0) == 0]
bootstrapped = bool(self.bootstrap and unpulled)
best = unpulled[0] if bootstrapped else max(scores, key=scores.get)
```

| Property | Value |
| :-- | :-- |
| Default | `bootstrap=True` — opt-out, not opt-in |
| Cost | One list comprehension over ≤14 elements. Nanoseconds. |
| Duration | Bounded by arm count — at most one bootstrap pull per arm, ever |
| Persistence | Written to and read from `bandit.npz` meta, defaulting `True` for older files |
| Backwards compatible | An arm with `pulls > 0` is never bootstrapped, so learned state is untouched |
| Observability | `bootstrapped` flows into `ArmChoice.to_dict()` → the explanation → the console |

**Why not just raise `alpha`?** That widens every confidence bonus, including for arms that already have evidence — it trades accuracy everywhere to fix a problem that exists only at `pulls == 0`. Bootstrapping is targeted. Optimistic initialisation was the other candidate, rejected because it requires choosing a fictitious prior reward — another unverifiable number in a codebase that already treats those as a liability.

**Measured effect**, cold bandit, first six picks:

| # | Before | After |
| --: | :-- | :-- |
| 1 | openai/gpt-4o | openai/gpt-4o `bootstrap` |
| 2 | gemini/gemini-2.5-pro | gemini/gemini-2.5-pro `bootstrap` |
| 3 | gemini/gemini-2.5-pro | mistral/mistral-large `bootstrap` |
| 4 | openai/gpt-4o | gemini/gemini-2.5-pro |
| 5 | openai/gpt-4o | openai/gpt-4o |
| 6 | mistral/mistral-large | mistral/mistral-large |

After three picks every arm has evidence and selection reverts to ordinary UCB scoring.

## IV.1.5 The finding nobody asked for — every provider was down

Verifying the fix meant sending real traffic. It hung, then failed. Probing each provider directly:

| Model in catalog | Result | Cause |
| :-- | :-- | :-- |
| `openai/*` (all three) | RateLimitError | *"You have no credits remaining"* — key valid, balance zero |
| `gemini/gemini-2.5-flash` | 404 | *"no longer available to new users… use models/gemini-3.6-flash"* |
| `gemini/gemini-2.5-pro` | 404 | same deprecation |
| `groq/llama-3.3-70b-versatile` | 404 | model retired on Groq |
| `mistral/mistral-large-latest` | APIError | *"This model is not available in your tier"* |
| `anthropic/*` | filtered out | no key — correct behaviour, not a fault |

**The gateway had zero callable models.**

> ### Why this was invisible
> `POST /v1/router/explain` — what the playground called — is a deliberate dry run. It never contacts a provider. So the console displayed confident routing decisions, calibrated probabilities and cost estimates for models that could not be reached. The system was *correct* and *useless* at the same time, and nothing on screen distinguished the two.

---

# Round 2 — Making it actually work

## IV.2.1 Why the answer box was blank

Not a frontend bug. Probing `gemini-flash-latest` directly:

```
max_tokens=8    content=''   completion=5   reasoning_tokens=5   text_tokens=0
max_tokens=64   content=''   completion=61  reasoning_tokens=61  text_tokens=0
```

It is a **reasoning model**. The entire completion budget was spent thinking, none of it on output. The provider returns **HTTP 200 with an empty string** — every layer behaved correctly, and the user saw nothing.

**Fix, two parts.** The catalog gained a `reasoning: true` flag, plumbed through `ModelSpec` (field, YAML parser, `to_dict`) and rendered as a badge in the catalog table. And `renderAnswer()` now reads `usage.completion_tokens_details.reasoning_tokens`:

```javascript
const reasoningTokens = usage?.completion_tokens_details?.reasoning_tokens ?? 0;
const isEmpty = !raw || !String(raw).trim();
const text = isEmpty
  ? (reasoningTokens > 0
      ? `The model returned no visible text. It spent all ${reasoningTokens} completion `
        + `tokens on internal reasoning — this is a reasoning model, and the answer was `
        + `truncated before any output was produced. Raise max_tokens, or route to a `
        + `non-reasoning model for short answers.`
      : 'The model returned an empty response.')
  : raw;
```

## IV.2.2 The playground now sends a real request

**This was the most important change of the three rounds.**

| | Before | After |
| :-- | :-- | :-- |
| Primary button | "Route it" | **"Send through gateway"** |
| What it calls | `POST /v1/router/explain` | **`POST /v1/chat/completions` on port 8000** |
| Provider contacted | never | **yes — a real call** |
| Shows the answer | no | **yes** |
| Cost, cache, latency | estimates | **measured, from response headers** |
| Recorded in history | no | **yes, with a request id** |
| Classifier internals | shown | still shown — fetched separately afterwards |

The dry run moved to a secondary **"Dry run only"** button. The two calls are independent, so a failed explain cannot hide a successful answer.

Supporting changes: `withHeaders` option on `api.js`'s `request()` (the `X-*` headers carry as much information as the body); `API.run()` with a 120 s timeout; `renderAnswer()` with six metric tiles and a **failover banner** that fires when `X-Model-Served ≠ X-Model-Selected`.

## IV.2.3 Semantic caching — proof, not assertion

The doubt was reasonable given everything else that was broken.

| # | Prompt | Result | Similarity | Cost |
| --: | :-- | :-- | --: | --: |
| 1 | "What is the capital of France?" | MISS → gemini-3.5-flash | — | $0.000295 |
| 2 | "Tell me the capital **city** of France." | **HIT semantic** | **0.9177** | **$0** |
| 3 | "What is the capital **city** of France?" | **HIT semantic** | **0.9621** | **$0** |

Different wording, no shared exact hash, matched on *meaning* above the 0.92 threshold and served for nothing. It kept working correctly throughout the outage, because it never depended on a provider.

## IV.2.4 A regression I introduced and fixed

The first catalog rewrite dropped `openai/gpt-3.5-turbo` for no good reason. It is live on the account and is the model the `X-AegisProxy-Model-Override` example targets, so `test_e2e.py::TestModelOverride` failed with *"no healthy deployments"* — an override for a model the LiteLLM Router has no deployment for cannot even reach the provider to report the real reason. Restored.

---

# Round 3 — The Groq key

## IV.3.1 The second wrong conclusion

A new Groq key was supplied. Updating `.env` and probing produced **403 for both `/models` and `/chat/completions`** — apparently confirming Round 1's "key revoked" diagnosis.

It did not. The error body was:

```
error code: 1010
```

**That is a Cloudflare code, not a Groq one.** Cloudflare was rejecting the probe's User-Agent (`Python-urllib/3.11`), never passing the request to Groq at all. Testing through **httpx** — which is what LiteLLM, and therefore the gateway, actually uses:

```
status 200 — 14 models
```

> ### The lesson, stated plainly
> **Round 1's conclusion that the Groq key was revoked was wrong**, and it was wrong for the whole of Rounds 1 and 2. The original key may well have been fine. A diagnostic probe that does not use the same HTTP client as the real code path can produce a confidently false result — and this one did, twice, in a document that was otherwise careful about evidence.

## IV.3.2 A second Docker gotcha

The first attempt after editing `.env` still showed the **old** key inside the container:

```
container key ends ...lqzhLB   matches new: False
```

`docker compose restart` restarts the process but **does not re-read `env_file`** — Compose injects environment variables at container *creation*. The fix is `docker compose up -d --force-recreate app`. Worth knowing: an edited `.env` silently has no effect after a plain restart.

## IV.3.3 Groq's live models

| Model | Result | Note |
| :-- | :-- | :-- |
| `groq/qwen/qwen3.8-27b` | **LIVE** | `'OK'` in 2 tokens, zero reasoning — cleanest short-answer model of any provider here |
| `groq/groq/compound-mini` | **LIVE** | `'OK'`, 65 tokens |
| `groq/openai/gpt-oss-120b` | **LIVE** | reasoning model, 50 reasoning tokens |
| `groq/openai/gpt-oss-20b` | LIVE | reasoning, 41 reasoning tokens |
| `groq/groq/compound` | LIVE | very verbose — 1,078 tokens for "say OK" |
| `groq/allam-2-7b` | LIVE | `'OK'` in 3 tokens |
| `groq/qwen/qwen3.6-27b` | ⚠️ **excluded** | **leaks raw `<think>…` into `content`** instead of separating it into reasoning tokens — that text would land verbatim in the user's answer *and in the semantic cache* |
| `llama-3.3-70b-versatile` | 404 | genuinely retired on Groq |

Three were added to the catalog: `qwen3.8-27b` (simple), `compound-mini` (simple + balanced), `gpt-oss-120b` (balanced + **complex**).

**`gpt-oss-120b` is the first genuinely reachable complex-tier model on these keys**, and it is fast.

## IV.3.4 Security housekeeping

Editing `.env` created `.env.backup-20260904-112759`, which contains **real credentials**. `.gitignore` covered `.env` but not backups, so a line was added:

```
# Local .env backups - contain real credentials
.env.backup-*
.env.bak
```

Verified with `git check-ignore` before continuing.

---

# IV.4 Final state

## Catalog — 14 models, every one probed live

| Tier | Models |
| :-- | :-- |
| **simple** (9) | `gemini-3.1-flash-lite`, `gemini-3.5-flash`, `groq/qwen3.8-27b`, `groq/compound-mini`, `ministral-3b`, `ministral-8b`, `gpt-4o-mini`, `gpt-3.5-turbo`, `ollama/llama3.2` |
| **balanced** (8) | `gemini-3.5-flash`, `gemini-flash-latest`, `groq/compound-mini`, `groq/gpt-oss-120b`, `ministral-8b`, `mistral-medium`, `gpt-4o-mini`, `gpt-4o` |
| **complex** (5) | `gemini-3.5-flash`, `gemini-pro-latest`, `groq/gpt-oss-120b`, `mistral-medium`, `gpt-4o` |

## Live end-to-end, all three tiers

| Prompt | Tier | Served by | Time | Cost |
| :-- | :-- | :-- | --: | --: |
| "What is the capital of France?" | simple | `groq/qwen/qwen3.8-27b` | 0.4 s | $0 (cache HIT) |
| "Write a Python function that parses a CSV…" | balanced | `groq/groq/compound-mini` | 3.4 s | $0.000919 |
| "Analyse the trade-offs between event sourcing and CRUD…" | complex | `groq/openai/gpt-oss-120b` | 0.1 s | $0 (cache HIT) |

**389 passed, 9 skipped, 0 failed.** Image rebuilt and container recreated.

## Files changed across all three rounds

| File | Change |
| :-- | :-- |
| `app/ml/bandit.py` | Bootstrap exploration; `bootstrap` flag persisted; `bootstrapped` on `ArmChoice` |
| `app/catalog.py` | `ModelSpec.reasoning` field, parser, `to_dict` |
| `config/model_catalog.yaml` | Rewritten around 14 probed-live models |
| `docs/dashboard/index.html` | "Send through gateway" + "Dry run only" buttons; `#answer-out` slot |
| `docs/dashboard/js/api.js` | `withHeaders`; `API.run()` |
| `docs/dashboard/js/app.js` | `explain` now sends a real request; new `dryrun` action |
| `docs/dashboard/js/pages.js` | `renderAnswer()`; empty/reasoning handling; `reasoning` column |
| `docs/dashboard/css/style.css` | `.answer`, `.answer.empty` |
| `.gitignore` | `.env.backup-*` |
| `.env` | New Groq key |

## Still open — outside code

| Item | Action |
| :-- | :-- |
| **OpenAI balance is zero** | Top up. All three OpenAI entries are retained and resume working immediately; `gpt-4o` remains the savings baseline whether or not it is callable. |
| **xAI and Cohere keys** | 403 and `APIConnectionError`. **Re-test with httpx before concluding anything** — that is exactly the mistake made with Groq. |
| **All non-OpenAI prices are `unverified`** | Groq publishes no public per-token rate; Gemini and Mistral rates were not confirmed. Every cost and savings figure involving them is indicative, and the dashboard says so in three places. |
| **`gemini-3.5-flash` in the complex tier** | Added as an emergency reachable member when the tier had none. Now that `gpt-oss-120b` is there, it can be removed. |
| **No provider health check at startup** | The root cause of how a total outage looked healthy. One probe per configured provider on boot, surfaced on the System page, would have caught all of it in Round 1 — using the real client, not urllib. |

---

## IV.5 The two corrections, restated

A document that only records what turned out to be right is a worse document. Both of these were stated with confidence and were wrong:

1. **"The bandit is locked onto gpt-4o."** It was not. LinUCB self-corrects once contexts vary; the reproduction showed a 67/67/67 split. What was true was narrower: an exact tie broken by YAML file order on a near-cold bandit. The fix was still worth making, but for a smaller reason than first claimed.

2. **"The Groq key is revoked."** It was not. A Cloudflare bot filter was rejecting `urllib`'s User-Agent before the request ever reached Groq. The same credential worked through httpx. This one persisted across two rounds and was only caught when a new key produced the *identical* error — which is what made the key itself an implausible explanation.

The common thread: **both were diagnoses made with the wrong instrument.** The first read code instead of running it; the second used a different HTTP client than the system under test. Neither error was in the reasoning — both were in the measurement.
