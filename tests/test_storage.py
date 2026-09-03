"""Tests for the unified storage layer: history DB, pointer DB, tenants."""

from __future__ import annotations

import os
import tempfile
import threading

import pytest


@pytest.fixture
def db(monkeypatch):
    """Point storage at a throwaway database for each test."""
    from app import storage
    from app.config import get_settings

    tmpdir = tempfile.mkdtemp()
    path = os.path.join(tmpdir, "t.db")
    monkeypatch.setenv("SQLITE_DB_PATH", path)
    get_settings.cache_clear()
    storage._initialised_paths.discard(path)
    storage.init_storage(path)
    yield storage
    get_settings.cache_clear()


# ─── History ─────────────────────────────────────────────────────────────


class TestHistory:
    def _row(self, storage, request_id="r1", **overrides):
        record = {
            "request_id": request_id,
            "timestamp": storage.utcnow(),
            "tenant_id": "default",
            "model_used": "openai/gpt-4o-mini",
            "tier": "simple",
            "category": "qa",
            "route_source": "ml",
            "route_confidence": 0.93,
            "cache_hit": False,
            "prompt_tokens": 120,
            "completion_tokens": 60,
            "cost_usd": 0.0002,
            "baseline_cost_usd": 0.0015,
            "saved_usd": 0.0013,
            "latency_ms": 380.0,
            "status": "success",
            "prompt_preview": "what is the capital of france",
        }
        record.update(overrides)
        return record

    def test_write_and_read_back(self, db):
        db.record_history(self._row(db))
        page = db.get_history()
        assert page["total"] == 1
        assert page["records"][0]["model_used"] == "openai/gpt-4o-mini"
        assert page["records"][0]["cache_hit"] == 0

    def test_duplicate_request_id_is_ignored(self, db):
        db.record_history(self._row(db))
        db.record_history(self._row(db, model_used="different"))
        page = db.get_history()
        assert page["total"] == 1, "request_id is unique; the second write must not duplicate"
        assert page["records"][0]["model_used"] == "openai/gpt-4o-mini"

    def test_filters_narrow_the_result(self, db):
        db.record_history(self._row(db, "a", tier="simple", cache_hit=False))
        db.record_history(self._row(db, "b", tier="complex", cache_hit=True))
        db.record_history(self._row(db, "c", tier="complex", status="error"))

        assert db.get_history(tier="complex")["total"] == 2
        assert db.get_history(cache_hit=True)["total"] == 1
        assert db.get_history(status="error")["total"] == 1
        assert db.get_history(model="nope")["total"] == 0

    def test_search_matches_prompt_preview(self, db):
        db.record_history(self._row(db, "a", prompt_preview="how do I sort a list"))
        db.record_history(self._row(db, "b", prompt_preview="capital of spain"))
        assert db.get_history(search="sort")["total"] == 1
        assert db.get_history(search="capital")["total"] == 1

    def test_pagination_reports_has_more(self, db):
        for i in range(25):
            db.record_history(self._row(db, f"r{i}"))
        first = db.get_history(limit=10, offset=0)
        assert len(first["records"]) == 10
        assert first["has_more"] is True
        last = db.get_history(limit=10, offset=20)
        assert len(last["records"]) == 5
        assert last["has_more"] is False

    def test_detail_includes_feedback(self, db):
        db.record_history(self._row(db, "fb1"))
        db.record_feedback("fb1", 1.0, label="simple", comment="good call")
        detail = db.get_history_record("fb1")
        assert detail["feedback_score"] == 1.0
        assert detail["feedback"][0]["label"] == "simple"

    def test_feedback_score_is_clamped(self, db):
        db.record_history(self._row(db, "clamp"))
        db.record_feedback("clamp", 42.0)
        assert db.get_history_record("clamp")["feedback_score"] == 1.0

    def test_unknown_request_returns_none(self, db):
        assert db.get_history_record("does-not-exist") is None


# ─── Pointer database ────────────────────────────────────────────────────


class TestPointers:
    def _pointer(self, storage, key="default:abc", **overrides):
        record = {
            "cache_key": key,
            "faiss_id": storage.next_faiss_id(),
            "model": "gpt-4o-mini",
            "prompt_preview": "hello world",
            "payload_bytes": 512,
            "origin_cost_usd": 0.002,
            "expires_at": "2999-01-01T00:00:00+00:00",
        }
        record.update(overrides)
        return record

    def test_upsert_then_read(self, db):
        db.upsert_pointer(self._pointer(db))
        pointer = db.get_pointer("default:abc")
        assert pointer["state"] == "active"
        assert pointer["payload_bytes"] == 512

    def test_upsert_is_idempotent_on_key(self, db):
        db.upsert_pointer(self._pointer(db))
        db.upsert_pointer(self._pointer(db, payload_bytes=999))
        assert db.list_pointers()["total"] == 1
        assert db.get_pointer("default:abc")["payload_bytes"] == 999

    def test_touch_accumulates_hits_and_savings(self, db):
        db.upsert_pointer(self._pointer(db))
        db.touch_pointer("default:abc", 0.002)
        db.touch_pointer("default:abc", 0.003)
        pointer = db.get_pointer("default:abc")
        assert pointer["hit_count"] == 2
        assert pointer["saved_usd"] == pytest.approx(0.005)

    def test_stats_report_reuse(self, db):
        db.upsert_pointer(self._pointer(db, "k1"))
        db.upsert_pointer(self._pointer(db, "k2"))
        db.touch_pointer("k1")
        stats = db.pointer_stats()
        assert stats["active"] == 2
        assert stats["cold_entries"] == 1
        assert stats["reuse_rate"] == 0.5

    def test_expired_pointers_are_found(self, db):
        db.upsert_pointer(self._pointer(db, "old", expires_at="2000-01-01T00:00:00+00:00"))
        db.upsert_pointer(self._pointer(db, "fresh"))
        expired = db.expired_pointers()
        assert [p["cache_key"] for p in expired] == ["old"]

    def test_delete_removes_the_row(self, db):
        db.upsert_pointer(self._pointer(db))
        assert db.delete_pointer("default:abc") is True
        assert db.get_pointer("default:abc") is None
        assert db.delete_pointer("default:abc") is False

    def test_search_and_sort(self, db):
        db.upsert_pointer(self._pointer(db, "k1", prompt_preview="alpha query"))
        db.upsert_pointer(self._pointer(db, "k2", prompt_preview="beta query"))
        db.touch_pointer("k2")
        assert db.list_pointers(search="alpha")["total"] == 1
        top = db.list_pointers(sort="hit_count")["records"][0]
        assert top["cache_key"] == "k2"


# ─── Vector id sequence ──────────────────────────────────────────────────


class TestFaissIdSequence:
    def test_ids_are_strictly_increasing(self, db):
        ids = [db.next_faiss_id() for _ in range(20)]
        assert ids == sorted(ids)
        assert len(set(ids)) == 20

    def test_ids_are_unique_under_concurrency(self, db):
        """The counter must not hand the same id to two threads."""
        seen: list[int] = []
        lock = threading.Lock()

        def allocate():
            value = db.next_faiss_id()
            with lock:
                seen.append(value)

        threads = [threading.Thread(target=allocate) for _ in range(30)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(seen) == 30
        assert len(set(seen)) == 30, "duplicate vector ids would alias cache entries"

    def test_ids_survive_pointer_deletion(self, db):
        """A deleted pointer's id is never re-issued."""
        first = db.next_faiss_id()
        db.upsert_pointer({"cache_key": "gone", "faiss_id": first, "created_at": db.utcnow()})
        db.delete_pointer("gone")
        assert db.next_faiss_id() > first


# ─── Tenants ─────────────────────────────────────────────────────────────


class TestTenants:
    def test_default_tenant_exists(self, db):
        assert db.get_tenant("default") is not None

    def test_upsert_and_lookup_by_key_hash(self, db):
        from app import security

        key = security.generate_key()
        db.upsert_tenant({
            "tenant_id": "acme", "name": "Acme",
            "api_key_hash": security.hash_key(key), "daily_budget_usd": 5.0,
        })
        found = db.get_tenant_by_key_hash(security.hash_key(key))
        assert found["tenant_id"] == "acme"
        assert db.get_tenant_by_key_hash("nonsense") is None

    def test_allowed_models_round_trip_as_json(self, db):
        db.upsert_tenant({
            "tenant_id": "limited", "name": "Limited",
            "allowed_models": ["openai/gpt-4o-mini"],
        })
        assert "gpt-4o-mini" in db.get_tenant("limited")["allowed_models"]

    def test_default_tenant_cannot_be_deleted(self, db):
        assert db.delete_tenant("default") is False
        assert db.get_tenant("default") is not None

    def test_spend_is_scoped_to_the_tenant(self, db):
        now = db.utcnow()
        db.record_history({"request_id": "s1", "timestamp": now, "tenant_id": "a", "cost_usd": 1.0})
        db.record_history({"request_id": "s2", "timestamp": now, "tenant_id": "b", "cost_usd": 2.0})
        assert db.tenant_spend("a", "2000-01-01T00:00:00+00:00") == pytest.approx(1.0)
        assert db.tenant_spend("b", "2000-01-01T00:00:00+00:00") == pytest.approx(2.0)


# ─── Router events ───────────────────────────────────────────────────────


class TestRouterEvents:
    def test_event_is_settled_once(self, db):
        db.record_router_event({
            "request_id": "e1", "arm": "openai/gpt-4o", "tier": "complex",
            "source": "ml+bandit", "features": [0.1, 0.2, 0.3],
        })
        db.settle_router_event("e1", 0.7, cost_usd=0.01, latency_ms=900)
        db.settle_router_event("e1", -0.9, cost_usd=99.0, latency_ms=1)

        events = db.recent_router_events()
        assert len(events) == 1
        assert events[0]["reward"] == pytest.approx(0.7), "a settled event must not be re-settled"

    def test_unsettled_events_are_excluded_by_default(self, db):
        db.record_router_event({"request_id": "e2", "arm": "m", "created_at": db.utcnow()})
        assert db.recent_router_events(only_settled=True) == []
        assert len(db.recent_router_events(only_settled=False)) == 1


# ─── Resilience ──────────────────────────────────────────────────────────


class TestResilience:
    def test_schema_is_created_lazily(self, monkeypatch):
        """Any entry point works without an explicit init call."""
        from app import storage
        from app.config import get_settings

        tmpdir = tempfile.mkdtemp()
        path = os.path.join(tmpdir, "lazy.db")
        monkeypatch.setenv("SQLITE_DB_PATH", path)
        get_settings.cache_clear()
        storage._initialised_paths.discard(path)

        # No init_storage() call — the read must still work.
        assert storage.get_history()["total"] == 0
        get_settings.cache_clear()

    def test_bad_write_does_not_raise(self, db):
        """Storage failures are logged, never propagated into the request path."""
        db.record_history({"request_id": "ok", "nonexistent_column": "boom"})
        db.upsert_pointer({"cache_key": "k", "created_at": db.utcnow()})
        db.touch_pointer("no-such-key")
        db.settle_router_event("no-such-request", 0.5)

    def test_table_counts_and_size(self, db):
        db.record_history({"request_id": "x", "timestamp": db.utcnow()})
        counts = db.table_counts()
        assert counts["history"] == 1
        assert counts["tenants"] >= 1
        assert db.database_size_bytes() > 0
