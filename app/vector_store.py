"""FAISS-backed vector store with stable ids and real deletes.

What changed from the original flat-index implementation, and why:

* **``IndexIDMap2`` wrapper** - every vector carries an explicit,
  monotonically increasing id issued by the pointer database instead of
  being addressed by its position in the index.  Positions shift on
  delete; ids do not.  The old design stored the mapping in a JSON
  side-car that could drift out of sync with the index after a crash, and
  deleting one entry meant rebuilding the whole index (O(n) per delete).
  Now the id -> cache-key mapping lives in SQLite next to the rest of the
  cache metadata.

* **Deletes differ by index type**, because FAISS does.  Flat indexes
  support ``remove_ids`` directly.  HNSW does not - a graph index cannot
  cheaply excise a node without breaking the connectivity its neighbours
  rely on - so deletes there are *tombstoned*: recorded, filtered out of
  every search, and physically dropped when the index is compacted.
  Compaction runs automatically once tombstones pass 20% of the corpus,
  and unconditionally on ``persist()`` so nothing tombstoned reaches disk.
  Without this, cache eviction and TTL sweeps would silently stop
  reclaiming space at exactly the corpus size HNSW exists to serve.

* **HNSW promotion** - exact ``IndexFlatIP`` scans every vector, which is
  the right choice while the corpus is small and quietly becomes the
  latency floor once it isn't.  Past ``vector_hnsw_threshold`` the store
  rebuilds itself as ``IndexHNSWFlat`` (Malkov & Yashunin, 2016): a
  navigable small-world graph giving ~logarithmic search at >95% recall
  for these settings.  ``auto`` does the promotion in place; operators can
  also pin ``flat`` or ``hnsw`` explicitly.

* **Crash-safe persistence** - the index is written to a temp file and
  atomically renamed, so an interrupted save leaves the previous good
  index intact rather than a truncated one.

Cosine similarity throughout: vectors are L2-normalised on entry and the
metric is inner product, which makes the two equivalent.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import faiss
import numpy as np
import structlog

from app import storage

logger = structlog.get_logger()


class VectorStore:
    """Thread-safe ANN index over normalised embeddings."""

    # Compact the HNSW graph once tombstones reach this share of the corpus.
    # 20% trades a little wasted memory for far fewer O(n) rebuilds.
    COMPACT_RATIO = 0.20
    # ...but never rebuild for a handful of deletes on a small index.
    COMPACT_MIN = 64

    def __init__(
        self,
        dimension: int,
        index_path: str = "./data/faiss.index",
        *,
        kind: str = "auto",
        hnsw_threshold: int = 50000,
        hnsw_m: int = 32,
        hnsw_ef_search: int = 64,
    ) -> None:
        self._dimension = dimension
        self._index_path = index_path
        self._legacy_id_map_path = index_path + ".idmap"
        self._lock = threading.RLock()

        self._configured_kind = kind
        self._hnsw_threshold = hnsw_threshold
        # Deleted-but-still-present ids, for HNSW where FAISS cannot remove.
        self._tombstones: set[int] = set()
        self._hnsw_m = hnsw_m
        self._hnsw_ef_search = hnsw_ef_search
        self.kind = "flat"

        self._index = self._load_or_create()

    # -- construction -----------------------------------------------------

    def _build_index(self, kind: str) -> faiss.Index:
        if kind == "hnsw":
            base = faiss.IndexHNSWFlat(self._dimension, self._hnsw_m, faiss.METRIC_INNER_PRODUCT)
            base.hnsw.efSearch = self._hnsw_ef_search
            # efConstruction trades index build time for graph quality; 2x M
            # is the widely used default and is plenty at this scale.
            base.hnsw.efConstruction = self._hnsw_m * 2
        else:
            base = faiss.IndexFlatIP(self._dimension)
        self.kind = kind
        return faiss.IndexIDMap2(base)

    def _load_or_create(self) -> faiss.Index:
        if os.path.exists(self._index_path):
            try:
                index = faiss.read_index(self._index_path)
                if not isinstance(index, faiss.IndexIDMap2):
                    # Upgrade path from the old positional flat index: the
                    # vectors are still good, they just need explicit ids.
                    index = self._migrate_legacy(index)
                self.kind = "hnsw" if "HNSW" in type(
                    faiss.downcast_index(index.index)
                ).__name__ else "flat"
                logger.info(
                    "vector_store.loaded",
                    path=self._index_path, vectors=index.ntotal, kind=self.kind,
                )
                return index
            except Exception as exc:  # noqa: BLE001 - a corrupt index is
                # recoverable: the cache is derived data, so rebuild empty.
                logger.warning("vector_store.load_failed", error=str(exc))

        kind = "hnsw" if self._configured_kind == "hnsw" else "flat"
        logger.info("vector_store.created", dimension=self._dimension, kind=kind)
        return self._build_index(kind)

    def _migrate_legacy(self, old: faiss.Index) -> faiss.Index:
        """Re-key an old positional index against the pointer database."""
        logger.info("vector_store.migrating_legacy", vectors=old.ntotal)
        index = self._build_index("flat")
        if old.ntotal == 0:
            return index

        vectors = old.reconstruct_n(0, old.ntotal).astype(np.float32)
        legacy_keys: list[str] = []
        if os.path.exists(self._legacy_id_map_path):
            import json

            try:
                with open(self._legacy_id_map_path, encoding="utf-8") as handle:
                    legacy_keys = json.load(handle)
            except Exception:  # noqa: BLE001
                legacy_keys = []

        ids = []
        for position in range(old.ntotal):
            vector_id = storage.next_faiss_id()
            ids.append(vector_id)
            if position < len(legacy_keys):
                storage.upsert_pointer({
                    "cache_key": legacy_keys[position],
                    "faiss_id": vector_id,
                    "index_kind": "flat",
                    "vector_dim": self._dimension,
                    "prompt_preview": "(migrated from legacy index)",
                    "created_at": storage.utcnow(),
                })
        index.add_with_ids(vectors, np.asarray(ids, dtype=np.int64))

        try:
            os.remove(self._legacy_id_map_path)
        except OSError:
            pass
        logger.info("vector_store.migrated", vectors=index.ntotal)
        return index

    # -- properties -------------------------------------------------------

    @property
    def size(self) -> int:
        """Live vectors. Tombstoned entries are deleted and not searchable."""
        return int(self._index.ntotal) - len(self._tombstones)

    @property
    def raw_size(self) -> int:
        """Physical vectors including tombstones, for capacity planning."""
        return int(self._index.ntotal)

    @property
    def dimension(self) -> int:
        return self._dimension

    def info(self) -> dict[str, object]:
        return {
            "vectors": self.size,
            "raw_vectors": self.raw_size,
            "tombstones": len(self._tombstones),
            "dimension": self._dimension,
            "index_kind": self.kind,
            "configured_kind": self._configured_kind,
            "hnsw_threshold": self._hnsw_threshold,
            "path": self._index_path,
            "disk_bytes": (
                Path(self._index_path).stat().st_size
                if os.path.exists(self._index_path) else 0
            ),
        }

    # -- write ------------------------------------------------------------

    @staticmethod
    def _normalise(vector: np.ndarray) -> np.ndarray:
        vector = np.asarray(vector, dtype=np.float32).reshape(1, -1)
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm > 0 else vector

    def add(self, vector: np.ndarray, cache_key: str, vector_id: int | None = None) -> int:
        """Insert a vector, returning the id the pointer database should store."""
        with self._lock:
            if vector_id is None:
                vector_id = storage.next_faiss_id()
            self._index.add_with_ids(
                self._normalise(vector), np.asarray([vector_id], dtype=np.int64)
            )
            self._maybe_promote()
            return vector_id

    def remove(self, vector_id: int) -> bool:
        """Delete one vector by id."""
        return self.remove_many([vector_id]) > 0

    def remove_many(self, vector_ids: list[int]) -> int:
        """Delete vectors by id.

        FAISS implements ``remove_ids`` for flat indexes but **not** for
        HNSW - a graph index cannot cheaply excise a node without breaking
        the connectivity its neighbours rely on. Calling it there raises,
        which is how cache eviction and TTL sweeps would have silently
        stopped reclaiming space at exactly the corpus size the HNSW
        promotion exists to serve.

        HNSW deletes are therefore tombstoned: the id is recorded, search
        filters it out, and the index is compacted - rebuilt without the
        tombstoned vectors - once they exceed ``COMPACT_RATIO`` of the
        corpus. That is the standard approach for graph indexes, and it
        keeps a delete O(1) with an occasional amortised rebuild.
        """
        if not vector_ids:
            return 0

        with self._lock:
            if self.kind != "hnsw":
                try:
                    selector = faiss.IDSelectorBatch(np.asarray(vector_ids, dtype=np.int64))
                    return int(self._index.remove_ids(selector))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("vector_store.remove_failed", error=str(exc))
                    return 0

            live = self._live_ids()
            removed = 0
            for vector_id in vector_ids:
                if int(vector_id) in live and int(vector_id) not in self._tombstones:
                    self._tombstones.add(int(vector_id))
                    removed += 1

            if removed:
                logger.debug("vector_store.tombstoned",
                             count=removed, total=len(self._tombstones))
                self._maybe_compact()
            return removed

    def _live_ids(self) -> set[int]:
        """Every id physically present in the index, tombstones included."""
        try:
            return set(faiss.vector_to_array(self._index.id_map).astype(np.int64).tolist())
        except Exception:  # noqa: BLE001
            return set()

    def _maybe_compact(self) -> None:
        """Rebuild without tombstoned vectors once enough have accumulated."""
        total = self._index.ntotal
        if total == 0 or len(self._tombstones) < self.COMPACT_MIN:
            return
        if len(self._tombstones) / total < self.COMPACT_RATIO:
            return
        self._compact()

    def _compact(self) -> None:
        """Rebuild the HNSW graph, dropping tombstoned vectors."""
        if not self._tombstones:
            return
        try:
            ids = faiss.vector_to_array(self._index.id_map).astype(np.int64)
            vectors = self._index.index.reconstruct_n(0, self._index.ntotal).astype(np.float32)
            keep = np.array([int(i) not in self._tombstones for i in ids], dtype=bool)

            rebuilt = self._build_index("hnsw")
            if keep.any():
                rebuilt.add_with_ids(
                    np.ascontiguousarray(vectors[keep]),
                    np.ascontiguousarray(ids[keep]),
                )
            dropped = len(self._tombstones)
            self._index = rebuilt
            self._tombstones.clear()
            logger.info("vector_store.compacted", dropped=dropped, remaining=rebuilt.ntotal)
        except Exception as exc:  # noqa: BLE001 - a failed compaction leaves
            # the tombstones in place, and search still filters them, so the
            # only cost is memory that a later attempt can reclaim.
            logger.warning("vector_store.compaction_failed", error=str(exc))

    def compact(self) -> dict[str, int]:
        """Force a compaction now, regardless of the ratio."""
        with self._lock:
            before = int(self._index.ntotal)
            pending = len(self._tombstones)
            self._compact()
            return {
                "vectors_before": before,
                "vectors_after": int(self._index.ntotal),
                "tombstones_cleared": pending,
            }

    # -- read -------------------------------------------------------------

    def search(self, vector: np.ndarray, k: int = 1) -> list[tuple[int, float]]:
        """Return up to ``k`` ``(vector_id, cosine_similarity)`` pairs.

        Tombstoned ids are filtered out, so a deleted entry is never
        returned even before the index has been compacted. The search
        over-fetches to compensate: without that, a cluster of tombstones
        near the query would return fewer than ``k`` live results.
        """
        with self._lock:
            if self._index.ntotal == 0:
                return []
            if self._tombstones:
                want = min(k + len(self._tombstones), self._index.ntotal)
            else:
                want = min(k, self._index.ntotal)
            scores, ids = self._index.search(self._normalise(vector), want)
            tombstones = set(self._tombstones)

        results: list[tuple[int, float]] = []
        for score, vector_id in zip(scores[0], ids[0]):
            if vector_id == -1 or int(vector_id) in tombstones:
                continue
            results.append((int(vector_id), float(score)))
            if len(results) >= k:
                break
        return results

    # -- maintenance ------------------------------------------------------

    def _maybe_promote(self) -> None:
        """Rebuild as HNSW once the corpus outgrows an exact scan."""
        if self._configured_kind != "auto" or self.kind == "hnsw":
            return
        if self._index.ntotal < self._hnsw_threshold:
            return

        logger.info("vector_store.promoting_to_hnsw", vectors=self._index.ntotal)
        try:
            ids = faiss.vector_to_array(self._index.id_map).astype(np.int64)
            vectors = self._index.index.reconstruct_n(0, self._index.ntotal).astype(np.float32)
            promoted = self._build_index("hnsw")
            promoted.add_with_ids(vectors, ids)
            self._index = promoted
            self._tombstones.clear()
            logger.info("vector_store.promoted", vectors=promoted.ntotal)
        except Exception as exc:  # noqa: BLE001 - staying on flat is a
            # performance regression, not a correctness one.
            logger.warning("vector_store.promotion_failed", error=str(exc))

    def persist(self) -> None:
        """Atomically write the index to disk.

        Compacts first, so the persisted index contains no tombstoned
        vectors and a reload starts with a clean slate. If the process dies
        before a persist, the reloaded index still holds vectors whose
        pointers were deleted - the cache self-heals on the next search,
        because a vector with no active pointer row is removed on sight.
        """
        with self._lock:
            self._compact()
            Path(self._index_path).parent.mkdir(parents=True, exist_ok=True)
            temp_path = f"{self._index_path}.tmp"
            try:
                faiss.write_index(self._index, temp_path)
                os.replace(temp_path, self._index_path)
                logger.info(
                    "vector_store.persisted", path=self._index_path, vectors=self._index.ntotal
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("vector_store.persist_failed", error=str(exc))
                if os.path.exists(temp_path):
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass

    def reset(self) -> None:
        """Clear the in-memory index (used by tests)."""
        with self._lock:
            self._index = self._build_index(
                "hnsw" if self._configured_kind == "hnsw" else "flat"
            )
            self._tombstones.clear()

    def flush(self) -> int:
        """Clear the index and delete it from disk."""
        with self._lock:
            count = self.size
            self.reset()
            for path in (self._index_path, self._legacy_id_map_path):
                if os.path.exists(path):
                    try:
                        os.remove(path)
                    except OSError as exc:
                        logger.warning("vector_store.flush_unlink_failed",
                                       path=path, error=str(exc))
            logger.info("vector_store.flushed", vectors_cleared=count)
            return int(count)

    # -- compatibility ----------------------------------------------------

    def remove_by_key(self, cache_key: str) -> bool:
        """Delete by cache key, resolving the vector id through the pointers."""
        pointer = storage.get_pointer(cache_key)
        if not pointer or pointer.get("faiss_id") is None:
            return False
        return self.remove(int(pointer["faiss_id"]))


__all__ = ["VectorStore"]
