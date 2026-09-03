"""Semantic cache orchestrator.

Three stores cooperate, each doing the one thing it is good at:

* **ANN index** (:mod:`app.vector_store`) - finds the nearest prior prompt
  by cosine similarity and returns a stable vector id.
* **Pointer database** (:mod:`app.storage`) - resolves that id to a cache
  key and carries the metadata the index cannot hold: TTL, hit counts,
  realised savings, model, prompt preview, tenant.
* **Redis** - stores the response payload under the cache key, with a TTL.

Lookup order is exact-match first, then semantic.  An exact repeat is
common in agent loops and retry storms, and answering it from a hash
lookup skips the embedding entirely.

Two correctness properties the previous design lacked:

* **Tenant isolation** - the cache key is namespaced by tenant, and a
  semantic hit from another tenant's entry is rejected after the ANN
  search.  Without that, a shared index leaks one customer's answers to
  another.
* **Self-healing pointers** - when Redis has expired a payload but the
  vector is still indexed, the entry is torn down on the spot rather than
  being rediscovered and re-rejected on every subsequent lookup.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import structlog
from redis.asyncio import Redis

from app import storage
from app.config import Settings
from app.embedder import Embedder
from app.vector_store import VectorStore

logger = structlog.get_logger()

# How many neighbours to examine. >1 matters once the index is namespaced:
# the nearest vector overall may belong to another tenant, and the correct
# behaviour is to skip it and consider the next, not to declare a miss.
SEARCH_K = 5


@dataclass
class CacheResult:
    """Result of a cache lookup."""

    hit: bool
    response: dict | None = None
    similarity_score: float = 0.0
    cache_key: str = ""
    match_kind: str = "none"          # exact | semantic | none
    pointer: dict[str, Any] | None = None
    embedding: Any = field(default=None, repr=False)


class SemanticCache:
    """Orchestrates semantic cache lookups and stores."""

    def __init__(
        self,
        embedder: Embedder,
        vector_store: VectorStore,
        redis: Redis,
        settings: Settings,
    ) -> None:
        self._embedder = embedder
        self._vector_store = vector_store
        self._redis = redis
        self._settings = settings
        self.lookups = 0
        self.hits = 0
        self.exact_hits = 0
        self.semantic_hits = 0

    # -- helpers ----------------------------------------------------------

    @staticmethod
    def _namespaced(tenant_id: str, key: str) -> str:
        return f"{tenant_id}:{key}"

    def _redis_key(self, cache_key: str) -> str:
        return f"cache:{cache_key}"

    async def _fetch(self, cache_key: str) -> dict | None:
        try:
            raw = await self._redis.get(self._redis_key(cache_key))
        except Exception as exc:  # noqa: BLE001 - a cache outage must not
            # become an application outage; treat it as a miss.
            logger.warning("cache.redis_unavailable", error=str(exc))
            return None
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            logger.warning("cache.corrupt_payload", cache_key=cache_key)
            return None

    # -- read -------------------------------------------------------------

    async def lookup(
        self,
        model: str,
        messages: list[dict],
        *,
        threshold: float | None = None,
        tenant_id: str = "default",
        embedding: np.ndarray | None = None,
    ) -> CacheResult:
        """Find a cached response for an identical or near-identical prompt.

        ``embedding`` may be supplied by the caller so the router and the
        cache share a single encode per request rather than doing two.
        """
        self.lookups += 1
        effective_threshold = (
            threshold if threshold is not None else self._settings.similarity_threshold
        )
        text = self._embedder.messages_to_text(messages)

        # -- 1. exact match ----------------------------------------------
        exact_key = self._namespaced(tenant_id, self._embedder.content_hash(model, messages))
        payload = await self._fetch(exact_key)
        if payload is not None:
            self.hits += 1
            self.exact_hits += 1
            pointer = storage.get_pointer(exact_key)
            # Credit the pointer, exactly as the semantic path does. Missing
            # this made every exactly-repeated prompt look like an entry that
            # was stored and never reused, which is precisely the population
            # the cache page's reuse rate is meant to identify as waste.
            storage.touch_pointer(
                exact_key, saved_usd=float((pointer or {}).get("origin_cost_usd") or 0.0)
            )
            logger.info("cache.hit", kind="exact", cache_key=exact_key)
            return CacheResult(
                hit=True, response=payload, similarity_score=1.0,
                cache_key=exact_key, match_kind="exact", pointer=pointer,
                embedding=embedding,
            )

        # -- 2. semantic match -------------------------------------------
        if embedding is None:
            embedding = self._embedder.embed(text)

        neighbours = self._vector_store.search(embedding, k=SEARCH_K)
        if not neighbours:
            return CacheResult(hit=False, match_kind="none", embedding=embedding)

        best_similarity = neighbours[0][1]
        for vector_id, similarity in neighbours:
            if similarity < effective_threshold:
                break

            pointer = self._pointer_for(vector_id)
            if pointer is None:
                # Vector with no pointer row - orphaned by a crash between
                # the two writes. Drop it so it stops costing search slots.
                self._vector_store.remove(vector_id)
                continue
            if pointer.get("tenant_id", "default") != tenant_id:
                continue
            if pointer.get("state") != "active":
                continue

            cache_key = pointer["cache_key"]
            payload = await self._fetch(cache_key)
            if payload is None:
                # Redis TTL fired but the vector survived: tear the entry down.
                await self._evict(cache_key, vector_id, reason="expired")
                continue

            self.hits += 1
            self.semantic_hits += 1
            saved = float(pointer.get("origin_cost_usd") or 0.0)
            storage.touch_pointer(cache_key, saved_usd=saved)
            logger.info("cache.hit", kind="semantic", similarity=round(similarity, 4),
                        cache_key=cache_key)
            return CacheResult(
                hit=True, response=payload, similarity_score=similarity,
                cache_key=cache_key, match_kind="semantic", pointer=pointer,
                embedding=embedding,
            )

        logger.debug("cache.miss", best_similarity=round(best_similarity, 4),
                     threshold=effective_threshold)
        return CacheResult(
            hit=False, similarity_score=best_similarity, match_kind="none", embedding=embedding
        )

    @staticmethod
    def _pointer_for(vector_id: int) -> dict[str, Any] | None:
        rows = storage.query("SELECT * FROM pointers WHERE faiss_id = ?", (vector_id,))
        return rows[0] if rows else None

    # -- write ------------------------------------------------------------

    async def store(
        self,
        model: str,
        messages: list[dict],
        response: dict,
        *,
        tenant_id: str = "default",
        embedding: np.ndarray | None = None,
        prompt_preview: str = "",
        response_preview: str = "",
        cost_usd: float = 0.0,
        request_id: str | None = None,
    ) -> str:
        """Persist a response and register its pointer."""
        cache_key = self._namespaced(tenant_id, self._embedder.content_hash(model, messages))
        text = self._embedder.messages_to_text(messages)
        if embedding is None:
            embedding = self._embedder.embed(text)

        payload = json.dumps(response)
        try:
            await self._redis.set(
                self._redis_key(cache_key), payload, ex=self._settings.cache_ttl_seconds
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("cache.store_failed", error=str(exc))
            return cache_key

        existing = storage.get_pointer(cache_key)
        if existing and existing.get("faiss_id") is not None:
            # Refreshing an existing key: reuse its vector id so the index
            # never accumulates duplicates of the same prompt.
            vector_id = int(existing["faiss_id"])
            self._vector_store.remove(vector_id)
            self._vector_store.add(embedding, cache_key, vector_id=vector_id)
        else:
            vector_id = self._vector_store.add(embedding, cache_key)

        usage = response.get("usage") or {}
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(seconds=self._settings.cache_ttl_seconds)
        ).isoformat()

        storage.upsert_pointer({
            "cache_key": cache_key,
            "faiss_id": vector_id,
            "index_kind": self._vector_store.kind,
            "vector_dim": self._vector_store.dimension,
            "tenant_id": tenant_id,
            "model": model,
            "prompt_hash": storage.prompt_fingerprint(text),
            "prompt_preview": prompt_preview,
            "response_preview": response_preview,
            "payload_bytes": len(payload),
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "origin_cost_usd": round(float(cost_usd), 8),
            "expires_at": expires_at,
            "state": "active",
            "source_request_id": request_id,
        })

        logger.info("cache.stored", cache_key=cache_key, vector_id=vector_id)
        return cache_key

    # -- eviction ---------------------------------------------------------

    async def _evict(self, cache_key: str, vector_id: int | None, reason: str) -> None:
        if vector_id is not None:
            self._vector_store.remove(vector_id)
        try:
            await self._redis.delete(self._redis_key(cache_key))
        except Exception:  # noqa: BLE001
            pass
        storage.mark_pointer(cache_key, "expired" if reason == "expired" else "evicted")
        logger.debug("cache.evicted", cache_key=cache_key, reason=reason)

    async def invalidate(self, key: str) -> bool:
        """Remove one entry across all three stores."""
        pointer = storage.get_pointer(key)
        deleted = 0
        try:
            deleted = await self._redis.delete(self._redis_key(key))
        except Exception:  # noqa: BLE001
            logger.warning("cache.invalidate.redis_error", cache_key=key)

        vector_removed = False
        if pointer and pointer.get("faiss_id") is not None:
            vector_removed = self._vector_store.remove(int(pointer["faiss_id"]))
        storage.delete_pointer(key)

        logger.info("cache.invalidated", cache_key=key,
                    redis_deleted=deleted, vector_removed=vector_removed)
        return bool(deleted) or vector_removed or pointer is not None

    async def sweep(self, limit: int = 500) -> dict[str, int]:
        """Drop pointers whose TTL has elapsed.

        Redis expires payloads on its own; this reclaims the matching
        vectors, which would otherwise linger in the index forever,
        degrading recall and inflating memory.
        """
        expired = storage.expired_pointers(limit=limit)
        vector_ids = [
            int(p["faiss_id"]) for p in expired if p.get("faiss_id") is not None
        ]
        removed = self._vector_store.remove_many(vector_ids)
        for pointer in expired:
            storage.delete_pointer(pointer["cache_key"])
        if expired:
            logger.info("cache.swept", pointers=len(expired), vectors_removed=removed)
        return {"pointers_removed": len(expired), "vectors_removed": removed}

    async def flush(self) -> dict[str, int]:
        """Clear every cached entry, vector and pointer."""
        vectors_cleared = self._vector_store.flush()
        pointers_cleared = storage.clear_pointers()

        redis_keys_cleared = 0
        try:
            cursor = 0
            while True:
                cursor, keys = await self._redis.scan(cursor=cursor, match="cache:*", count=200)
                if keys:
                    redis_keys_cleared += len(keys)
                    await self._redis.delete(*keys)
                if cursor == 0:
                    break
        except Exception:  # noqa: BLE001
            logger.warning("cache.flush.redis_error")

        logger.info("cache.flushed", vectors_cleared=vectors_cleared,
                    redis_keys_cleared=redis_keys_cleared)
        return {
            "vectors_cleared": vectors_cleared,
            "redis_keys_cleared": redis_keys_cleared,
            "pointers_cleared": pointers_cleared,
        }

    # -- introspection ----------------------------------------------------

    async def stats(self) -> dict[str, Any]:
        redis_keys = 0
        redis_memory_bytes = 0
        try:
            cursor = 0
            while True:
                cursor, keys = await self._redis.scan(cursor=cursor, match="cache:*", count=200)
                redis_keys += len(keys)
                if cursor == 0:
                    break
        except Exception:  # noqa: BLE001
            logger.debug("cache.stats.redis_unavailable")

        # Memory reporting is a separate probe: INFO is not available on every
        # managed Redis, and losing it should not discard the key count above.
        try:
            info = await self._redis.info("memory")
            redis_memory_bytes = int(info.get("used_memory", 0))
        except Exception:  # noqa: BLE001
            redis_memory_bytes = 0

        pointers = storage.pointer_stats()
        return {
            "total_vectors": self._vector_store.size,
            "redis_keys": redis_keys,
            "redis_memory_bytes": redis_memory_bytes,
            "index": self._vector_store.info(),
            "pointers": pointers,
            "session": {
                "lookups": self.lookups,
                "hits": self.hits,
                "exact_hits": self.exact_hits,
                "semantic_hits": self.semantic_hits,
                "hit_rate": round(self.hits / self.lookups, 4) if self.lookups else 0.0,
            },
        }

    async def close(self) -> None:
        """Persist the index and close the Redis connection."""
        self._vector_store.persist()
        try:
            await self._redis.close()
        except Exception:  # noqa: BLE001
            pass


__all__ = ["CacheResult", "SemanticCache"]
