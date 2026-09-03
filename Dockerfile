# =====================================================================
#  AegisProxy - multi-stage production image
# =====================================================================
#  Docker is the only supported way to run this project. There is no
#  virtualenv to create and no model to download at first boot: both the
#  sentence-transformer weights and the trained router model are baked
#  into the image, so a cold container serves its first request with the
#  ML router already active.
# =====================================================================

# --- Stage 1: builder -------------------------------------------------
FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# Install the CPU-only PyTorch build first. sentence-transformers depends on
# torch, and pip's default Linux wheel bundles the CUDA runtime this gateway
# never calls - the embedder runs on CPU either way. Resolving torch from the
# CPU index before the main install takes the package from ~2.4 GB to 773 MB
# and the shipped image from 3.53 GB to 2.85 GB, with no behavioural change.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch

RUN pip install --no-cache-dir -r requirements.txt

# Pre-download the embedding model so it is cached in the image layer
# rather than fetched over the network on every container start.
RUN python -c "from sentence_transformers import SentenceTransformer; \
    SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"


# --- Stage 2: model training -----------------------------------------
# Train the router classifier at build time. The resulting .npz is a few
# hundred KB and ships with the image, so routing quality is a property
# of the build - reproducible, reviewable, and identical across replicas.
FROM builder AS trainer

WORKDIR /train
COPY app/ ./app/
COPY config/ ./config/
COPY benchmarks/prompts_labeled.json ./benchmarks/prompts_labeled.json

RUN python -m app.ml.train --quiet \
      --data benchmarks/prompts_labeled.json \
      --out /train/models/router.npz \
      --metrics /train/models/router_metrics.json


# --- Stage 3: runtime -------------------------------------------------
FROM python:3.11-slim AS runtime

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -r -s /bin/bash appuser

COPY --from=builder /usr/local/lib/python3.11/site-packages /usr/local/lib/python3.11/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY --from=builder /root/.cache /home/appuser/.cache

COPY app/ ./app/
COPY config/ ./config/
COPY scripts/ ./scripts/
COPY docs/dashboard/ ./docs/dashboard/
COPY benchmarks/prompts_labeled.json ./benchmarks/prompts_labeled.json

# The pre-trained router artifact from the trainer stage. It lives OUTSIDE
# /app/data on purpose: /app/data is a named volume, and an existing volume
# would shadow anything the image baked in underneath it.
COPY --from=trainer /train/models/ ./models/

RUN mkdir -p /app/data/models \
    && chown -R appuser:appuser /app /home/appuser/.cache

USER appuser

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/home/appuser/.cache/huggingface \
    ROUTER_MODEL_PATH=/app/models/router.npz \
    ROUTER_METRICS_PATH=/app/models/router_metrics.json \
    ROUTER_BANDIT_PATH=/app/data/models/bandit.npz \
    SQLITE_DB_PATH=/app/data/telemetry.db \
    FAISS_INDEX_PATH=/app/data/faiss.index

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=10s --start-period=45s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
