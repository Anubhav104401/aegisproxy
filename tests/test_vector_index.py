"""Vector index behaviour: HNSW promotion, persistence, migration.

The promotion path had no coverage because the production threshold is
50,000 vectors and a 384-d corpus that size is ~75 MB. These tests use a
small dimension and a low threshold, which exercises exactly the same code
path in well under a second.
"""

from __future__ import annotations

import os
import tempfile

import numpy as np
import pytest

from app.vector_store import VectorStore


@pytest.fixture
def db(monkeypatch):
    """Throwaway database — the store allocates vector ids from it."""
    from app import storage
    from app.config import get_settings

    path = os.path.join(tempfile.mkdtemp(), "vec.db")
    monkeypatch.setenv("SQLITE_DB_PATH", path)
    get_settings.cache_clear()
    storage._initialised_paths.discard(path)
    storage.init_storage(path)
    yield storage
    get_settings.cache_clear()


def unit_vectors(count: int, dim: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    vectors = rng.normal(size=(count, dim)).astype(np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


@pytest.fixture
def index_path(tmp_path):
    return str(tmp_path / "test.index")


# ═══════════════════════════════════════════════════════════════════════
#  HNSW promotion
# ═══════════════════════════════════════════════════════════════════════


class TestHnswPromotion:
    def test_starts_flat_below_the_threshold(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=50)
        for vector in unit_vectors(10, 16):
            store.add(vector, "k")
        assert store.kind == "flat"

    def test_promotes_once_the_threshold_is_crossed(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=25)
        vectors = unit_vectors(30, 16)
        for vector in vectors[:20]:
            store.add(vector, "k")
        assert store.kind == "flat", "should not promote early"

        for vector in vectors[20:]:
            store.add(vector, "k")
        assert store.kind == "hnsw"
        assert store.size == 30, "no vectors lost in the rebuild"

    def test_promotion_preserves_ids_and_recall(self, db, index_path):
        """A rebuild that renumbered vectors would silently corrupt the cache."""
        store = VectorStore(dimension=32, index_path=index_path,
                            kind="auto", hnsw_threshold=40)
        vectors = unit_vectors(60, 32, seed=3)
        ids = [store.add(v, f"key_{i}") for i, v in enumerate(vectors)]

        assert store.kind == "hnsw"
        assert len(set(ids)) == 60

        # Every original vector must still find itself, under its own id.
        hits = 0
        for expected_id, vector in zip(ids, vectors):
            results = store.search(vector, k=1)
            if results and results[0][0] == expected_id:
                hits += 1
        # HNSW is approximate; anything below ~90% self-recall means the
        # graph parameters are wrong, not that approximation is at work.
        assert hits / len(ids) >= 0.9, f"self-recall {hits}/{len(ids)}"

    def test_explicit_hnsw_skips_the_flat_stage(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path, kind="hnsw")
        assert store.kind == "hnsw"
        store.add(unit_vectors(1, 16)[0], "k")
        assert store.size == 1

    def test_explicit_flat_never_promotes(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="flat", hnsw_threshold=5)
        for vector in unit_vectors(20, 16):
            store.add(vector, "k")
        assert store.kind == "flat", "an explicit choice must be honoured"

    def test_deletes_work_after_promotion(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=20)
        ids = [store.add(v, "k") for v in unit_vectors(30, 16)]
        assert store.kind == "hnsw"

        assert store.remove(ids[5]) is True
        assert store.size == 29
        assert store.remove(ids[5]) is False, "already removed"

    def test_search_returns_similarity_not_distance(self, db, index_path):
        """Cosine similarity: a vector against itself is ~1.0, not ~0."""
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=20)
        vectors = unit_vectors(30, 16)
        for vector in vectors:
            store.add(vector, "k")
        assert store.kind == "hnsw"

        score = store.search(vectors[0], k=1)[0][1]
        assert 0.95 <= score <= 1.01, f"similarity {score} looks like a distance"


# ═══════════════════════════════════════════════════════════════════════
#  Persistence
# ═══════════════════════════════════════════════════════════════════════


class TestPersistence:
    def test_flat_index_round_trips(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        vectors = unit_vectors(10, 16)
        ids = [store.add(v, f"k{i}") for i, v in enumerate(vectors)]
        store.persist()

        reopened = VectorStore(dimension=16, index_path=index_path, kind="flat")
        assert reopened.size == 10
        assert reopened.search(vectors[0], k=1)[0][0] == ids[0]

    def test_hnsw_index_round_trips(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=10)
        vectors = unit_vectors(20, 16)
        ids = [store.add(v, f"k{i}") for i, v in enumerate(vectors)]
        assert store.kind == "hnsw"
        store.persist()

        reopened = VectorStore(dimension=16, index_path=index_path, kind="auto")
        assert reopened.kind == "hnsw", "index type must survive a restart"
        assert reopened.size == 20
        assert reopened.search(vectors[0], k=1)[0][0] == ids[0]

    def test_persist_is_atomic(self, db, index_path):
        """An interrupted save must not leave a truncated index behind."""
        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        for vector in unit_vectors(5, 16):
            store.add(vector, "k")
        store.persist()
        good_size = os.path.getsize(index_path)

        for vector in unit_vectors(5, 16, seed=9):
            store.add(vector, "k")
        store.persist()

        assert os.path.getsize(index_path) >= good_size
        assert not os.path.exists(index_path + ".tmp"), "temp file left behind"

    def test_corrupt_index_does_not_prevent_startup(self, db, index_path):
        """The cache is derived data - a corrupt index rebuilds empty."""
        with open(index_path, "wb") as handle:
            handle.write(b"this is not a faiss index")

        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        assert store.size == 0
        store.add(unit_vectors(1, 16)[0], "k")
        assert store.size == 1

    def test_flush_removes_the_file(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        for vector in unit_vectors(3, 16):
            store.add(vector, "k")
        store.persist()
        assert os.path.exists(index_path)

        assert store.flush() == 3
        assert store.size == 0
        assert not os.path.exists(index_path)


# ═══════════════════════════════════════════════════════════════════════
#  Reporting
# ═══════════════════════════════════════════════════════════════════════


class TestIndexInfo:
    def test_info_reports_the_live_index_type(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=15)
        info = store.info()
        assert info["index_kind"] == "flat"
        assert info["configured_kind"] == "auto"
        assert info["hnsw_threshold"] == 15

        for vector in unit_vectors(20, 16):
            store.add(vector, "k")
        assert store.info()["index_kind"] == "hnsw"

    def test_disk_bytes_zero_before_persist(self, db, index_path):
        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        assert store.info()["disk_bytes"] == 0
        store.add(unit_vectors(1, 16)[0], "k")
        store.persist()
        assert store.info()["disk_bytes"] > 0


# ═══════════════════════════════════════════════════════════════════════
#  HNSW deletes — FAISS has no remove_ids for graph indexes
# ═══════════════════════════════════════════════════════════════════════


class TestHnswDeletes:
    """HNSW cannot remove a node, so deletes are tombstoned.

    Before this, `remove_ids` raised on HNSW and the store logged a warning
    and returned False — meaning cache eviction and TTL sweeps silently
    stopped reclaiming space at exactly the corpus size HNSW exists for.
    """

    def _hnsw_store(self, index_path, count=40, dim=16):
        store = VectorStore(dimension=dim, index_path=index_path,
                            kind="auto", hnsw_threshold=20)
        vectors = unit_vectors(count, dim, seed=7)
        ids = [store.add(v, f"k{i}") for i, v in enumerate(vectors)]
        assert store.kind == "hnsw"
        return store, vectors, ids

    def test_delete_reports_success(self, db, index_path):
        store, _, ids = self._hnsw_store(index_path)
        assert store.remove(ids[3]) is True

    def test_deleted_vector_is_not_returned_by_search(self, db, index_path):
        store, vectors, ids = self._hnsw_store(index_path)
        assert store.search(vectors[3], k=1)[0][0] == ids[3]

        store.remove(ids[3])
        found = [vid for vid, _ in store.search(vectors[3], k=5)]
        assert ids[3] not in found, "a deleted vector must never be searchable"

    def test_size_excludes_tombstones(self, db, index_path):
        store, _, ids = self._hnsw_store(index_path, count=40)
        assert store.size == 40
        store.remove_many(ids[:5])
        assert store.size == 35
        assert store.raw_size == 40, "still physically present until compaction"

    def test_double_delete_is_reported_once(self, db, index_path):
        store, _, ids = self._hnsw_store(index_path)
        assert store.remove(ids[1]) is True
        assert store.remove(ids[1]) is False

    def test_unknown_id_is_not_tombstoned(self, db, index_path):
        store, _, _ = self._hnsw_store(index_path)
        assert store.remove(999999) is False
        assert store.info()["tombstones"] == 0

    def test_search_still_returns_k_live_results(self, db, index_path):
        """Over-fetching compensates for tombstones near the query."""
        store, vectors, ids = self._hnsw_store(index_path, count=40)
        store.remove_many(ids[:10])
        results = store.search(vectors[20], k=5)
        assert len(results) == 5
        assert not (set(ids[:10]) & {vid for vid, _ in results})

    def test_compaction_physically_drops_tombstones(self, db, index_path):
        store, _, ids = self._hnsw_store(index_path, count=40)
        store.remove_many(ids[:10])
        assert store.raw_size == 40

        result = store.compact()
        assert result["tombstones_cleared"] == 10
        assert store.raw_size == 30
        assert store.size == 30
        assert store.info()["tombstones"] == 0

    def test_compaction_preserves_surviving_vectors(self, db, index_path):
        store, vectors, ids = self._hnsw_store(index_path, count=40)
        store.remove_many(ids[:10])
        store.compact()

        survivor = store.search(vectors[25], k=1)
        assert survivor and survivor[0][0] == ids[25]

    def test_automatic_compaction_above_the_ratio(self, db, index_path):
        """Enough deletes should trigger a rebuild without an explicit call."""
        store = VectorStore(dimension=16, index_path=index_path,
                            kind="auto", hnsw_threshold=50)
        vectors = unit_vectors(400, 16, seed=11)
        ids = [store.add(v, "k") for v in vectors]
        assert store.kind == "hnsw"

        # 20% of 400 is 80; also above COMPACT_MIN.
        store.remove_many(ids[:100])
        assert store.info()["tombstones"] == 0, "should have compacted automatically"
        assert store.raw_size == 300

    def test_persist_drops_tombstones(self, db, index_path):
        store, _, ids = self._hnsw_store(index_path, count=40)
        store.remove_many(ids[:8])
        store.persist()

        reopened = VectorStore(dimension=16, index_path=index_path, kind="auto")
        assert reopened.raw_size == 32, "tombstoned vectors must not reach disk"
        assert reopened.info()["tombstones"] == 0

    def test_flat_deletes_are_still_physical(self, db, index_path):
        """Flat indexes support remove_ids, so nothing is tombstoned there."""
        store = VectorStore(dimension=16, index_path=index_path, kind="flat")
        ids = [store.add(v, "k") for v in unit_vectors(10, 16)]
        assert store.remove(ids[0]) is True
        assert store.raw_size == 9
        assert store.info()["tombstones"] == 0
