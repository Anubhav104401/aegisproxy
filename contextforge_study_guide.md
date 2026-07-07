# The AegisProxy Master Study Guide

Welcome! This guide is designed to take you from absolute zero to completely understanding everything about **AegisProxy**. It will prepare you for your interview by covering the technology, the thought process, and the exact step-by-step logic.

---

## 1. Docker Crash Course: What is it and why do we use it?

You mentioned you have zero knowledge of Docker. Let's break it down simply.

### What is Docker?
Imagine you write a piece of software on your laptop. It works perfectly. You send it to a friend, but they get an error because they have a different version of Python, or they are missing a specific database, or they are on a Mac while you are on Windows. This is the classic "It works on my machine!" problem.

**Docker** solves this by packaging your application along with **everything it needs to run** (Python, libraries, database connections, even a minimal operating system) into a single, standardized unit called a **Container**. 

### What does it do?
- **Images:** Think of an Image like a blueprint or a snapshot of your application.
- **Containers:** A Container is a running instance of that Image. 
- **Isolation:** Each container runs in its own isolated bubble. It doesn't matter what the host laptop is; the container has its own perfectly configured environment inside.

### What is Docker Compose?
Sometimes your app needs multiple pieces to work together. AegisProxy needs two pieces:
1. The **AegisProxy Python App** (the server).
2. A **Redis Database** (for caching data).

`docker-compose` is a tool that allows you to define both of these services in a single `docker-compose.yml` file and start them both up together with a single command. They are automatically put on the same virtual network so they can talk to each other.

### Have I (the AI) started Docker already?
**No, I cannot start Docker on your local laptop.** I only modified the configuration file (`docker-compose.yml`) to make sure it works correctly. You will need to start it yourself using the Docker Desktop app you installed.

### How to host and run it locally
Since you have Docker Desktop installed, follow these steps to run the project:

1. **Open Docker Desktop:** Make sure the Docker Desktop app is actually running in the background (you should see its icon in your taskbar).
2. **Open PowerShell/Terminal** in your project folder (`C:\Users\anubh\Projects\collab project pcl\aegisproxy`).
3. **Run this command:**
   ```powershell
   docker compose up --build -d
   ```
   *Note: `-d` means "detached", so it runs in the background and frees up your terminal.*
4. **View the App:** Open your browser and go to `http://localhost:8000/dashboard` to see the live telemetry dashboard. Your project is now locally hosted!

---

## 2. AegisProxy: What is it?

**AegisProxy** is an "OpenAI-compatible LLM Proxy Middleware".
Let's translate that:
- **LLM Proxy:** It sits between your user-facing application and the AI providers (like OpenAI, Google Gemini, Anthropic). 
- **OpenAI-compatible:** Your app talks to AegisProxy exactly the same way it would talk to OpenAI. You don't have to rewrite any code in your main app.
- **Middleware:** It intercepts the requests, does some highly intelligent optimizations, and then either answers immediately from memory or forwards the request to the AI providers.

### The 3 Main Goals (The "Thought Process")
Why was this built? To solve three massive problems with AI APIs:
1. **Cost & Latency:** AI APIs are expensive and slow. If 100 users ask "What is the capital of France?", AegisProxy caches the answer the first time and serves the other 99 instantly for free.
2. **Smart Routing:** Simple prompts like "Say hello" don't need a massive, expensive model like GPT-4o. AegisProxy analyzes the prompt's complexity and automatically routes simple prompts to cheap models, and complex prompts to smart models.
3. **Vendor Lock-in & Reliability:** If OpenAI goes down, AegisProxy automatically instantly fails over to Google Gemini or Anthropic without your app ever knowing there was an issue.

---

## 3. The Tech Stack

Here is every piece of technology used and *why* it was chosen:

| Technology | What it is | Why it was chosen |
| :--- | :--- | :--- |
| **Python 3.11** | Programming Language | The standard for AI/Data engineering. |
| **FastAPI** | Web Framework | Extremely fast, built-in async support, automatically generates API documentation. |
| **LiteLLM** | LLM Gateway Library | Allows the app to talk to 100+ different AI providers using the exact same format. |
| **all-MiniLM-L6-v2** | Embedding Model | Converts text sentences into arrays of numbers (vectors). It is small, fast, and runs purely on the CPU (no expensive GPU required). |
| **FAISS** | Vector Database (by Meta) | Lightning-fast search engine for vectors. Used to find "semantically similar" sentences in memory. |
| **Redis** | In-Memory Database | Stores the actual text answers to cached questions. Extremely fast. |
| **tiktoken** | Tokenizer | Counts how many "tokens" (word fragments) are in a prompt so we know exactly how much a request will cost. |
| **SQLite** | Local Database | Stores telemetry (logs, cost, latency data) locally without needing a heavy cloud database. |

---

## 4. The Core Workflow (Step-by-Step Architecture)

If an interviewer asks: *"Walk me through what happens when a request hits your API"* — this is exactly what you say.

**1. Telemetry Middleware (`app/middleware.py`)**
Before the request is even processed, a middleware intercepts it to start a timer. It prepares to record the latency, cost, and which model was used.

**2. Complexity Router (`app/router.py`)**
The request hits the `ModelRouter`. It counts the tokens and looks for keywords (like "analyze", "architect").
- If it's a short, simple prompt -> Routes to a cheap tier (e.g., `gpt-3.5-turbo`).
- If it's a complex coding prompt -> Routes to an expensive tier (e.g., `gpt-4o`).

**3. Context Compressor (`app/compressor.py`)**
If the user is submitting a massive conversation history, the compressor takes the oldest messages and asks a cheap, fast AI to summarize them into a few sentences. This drastically reduces the token count (saving money) before sending it to the expensive model.

**4. Semantic Cache Orchestrator (`app/cache.py`)**
This is the crown jewel of the project.
- It takes the user's prompt and runs it through the **Embedder**, turning the text into a dense vector (a list of 384 numbers).
- It searches the **FAISS Vector Store** to see if any past vector matches this new one with a similarity score of >= 92%. (This means "What's the capital of France?" will match "What is France's capital?").
- **Cache Hit:** If it matches, it grabs the stored answer from **Redis** and returns it to the user instantly (under 30ms) for $0.
- **Cache Miss:** If it doesn't match, we must ask the real AI. 

**5. Multi-Provider Fallback (`app/proxy.py`)**
If it's a Cache Miss, the proxy uses **LiteLLM** to call the AI provider. If OpenAI is down (returns a 500 server error), the failover mechanics instantly try the next provider in the chain (e.g., Anthropic Claude, then Google Gemini).

**6. Store & Return**
Once the real AI replies, the proxy saves the new prompt's vector in FAISS and the text answer in Redis. It finishes the timer in the telemetry middleware, saves the logs to SQLite, and returns the answer to the user.

---

## 5. High-Level Interview "Flexes"

These are the most impressive architectural decisions in this project. Memorize these thought processes:

### Why use TWO databases for caching (FAISS + Redis)?
**The Interview Answer:** "FAISS is incredible at performing mathematical vector similarity searches, but it's terrible at storing large strings of text. Redis is incredibly fast at retrieving text based on a key, but it cannot do semantic math. By combining them, I get the best of both worlds: FAISS finds the matching ID using math, and Redis instantly returns the long text associated with that ID."

### How do you handle cache staleness?
**The Interview Answer:** "Redis handles Time-To-Live (TTL) automatically. If an answer expires after 24 hours, Redis deletes it. If FAISS still has the vector, my code detects that Redis came up empty (a 'stale vector'), so it treats it as a cache miss, fetches a fresh answer from the LLM, and overwrites the stale cache."

### What is the Adaptive Threshold? (`app/adaptive.py`)
**The Interview Answer:** "Instead of hardcoding the cache similarity threshold to 92%, I built a closed-loop feedback controller. Every 100 requests, the system looks at the cache hit rate. If the hit rate is >60%, the cache is being too permissive, so it tightens the math threshold to 93%. If the hit rate is <20%, it's too strict, so it lowers the threshold to 90%. It tunes itself automatically."
