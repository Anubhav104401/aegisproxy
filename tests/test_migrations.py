"""Schema migration tests.

``CREATE TABLE IF NOT EXISTS`` builds a schema; it does not evolve one. It
silently does nothing when the table exists with the wrong shape, so an
upgrade over an existing database keeps the old columns and fails at the
first query needing a new one. These tests exercise that upgrade path
directly, by building an old-shaped database and migrating it.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile

import pytest

from app import migrations


@pytest.fixture
def db_path():
    return os.path.join(tempfile.mkdtemp(), "m.db")


@pytest.fixture
def conn(db_path):
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


def baseline_schema(conn: sqlite3.Connection) -> None:
    """A v4-shaped database — what shipped before migrations existed."""
    conn.executescript(
        """
        CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
        CREATE TABLE history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id TEXT UNIQUE NOT NULL,
            timestamp TEXT NOT NULL,
            model_used TEXT,
            provider TEXT,
            category TEXT,
            route_source TEXT,
            cost_usd REAL DEFAULT 0.0
        );
        CREATE TABLE pointers (
            cache_key TEXT PRIMARY KEY, state TEXT DEFAULT 'active', expires_at TEXT
        );
        CREATE TABLE tenants (
            tenant_id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL,
            score REAL NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE router_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, arm TEXT NOT NULL,
            created_at TEXT NOT NULL, settled INTEGER DEFAULT 0
        );
        INSERT INTO schema_version VALUES (4, '2026-01-01T00:00:00+00:00');
        """
    )
    conn.commit()


class TestVersionTracking:
    def test_empty_database_is_version_zero(self, conn):
        assert migrations.current_version(conn) == 0

    def test_baseline_reports_four(self, conn):
        baseline_schema(conn)
        assert migrations.current_version(conn) == 4

    def test_pending_lists_everything_newer(self, conn):
        baseline_schema(conn)
        assert migrations.pending(conn) == sorted(migrations.MIGRATIONS)

    def test_nothing_pending_once_applied(self, conn):
        baseline_schema(conn)
        migrations.run(conn, backup=False)
        assert migrations.pending(conn) == []
        assert migrations.status(conn)["up_to_date"] is True


class TestUpgrade:
    def test_adds_the_missing_columns(self, conn):
        baseline_schema(conn)
        assert not migrations.column_exists(conn, "history", "routed_model")

        migrations.run(conn, backup=False)

        assert migrations.column_exists(conn, "history", "routed_model")
        assert migrations.column_exists(conn, "history", "estimated_cost_usd")
        assert migrations.column_exists(conn, "tenants", "updated_at")
        assert migrations.column_exists(conn, "feedback", "weight")

    def test_existing_rows_survive(self, conn):
        baseline_schema(conn)
        conn.execute(
            "INSERT INTO history (request_id, timestamp, model_used, cost_usd) "
            "VALUES ('r1', '2026-01-01T00:00:00+00:00', 'openai/gpt-4o', 0.01)"
        )
        conn.commit()

        migrations.run(conn, backup=False)

        row = conn.execute("SELECT * FROM history WHERE request_id = 'r1'").fetchone()
        assert row["model_used"] == "openai/gpt-4o"
        assert row["cost_usd"] == 0.01

    def test_routed_model_is_backfilled(self, conn):
        """Rows predating failover tracking had one model, not two."""
        baseline_schema(conn)
        conn.execute(
            "INSERT INTO history (request_id, timestamp, model_used) "
            "VALUES ('r2', '2026-01-01T00:00:00+00:00', 'openai/gpt-4o-mini')"
        )
        conn.commit()

        migrations.run(conn, backup=False)

        row = conn.execute(
            "SELECT routed_model FROM history WHERE request_id='r2'").fetchone()
        assert row["routed_model"] == "openai/gpt-4o-mini"

    def test_indexes_are_created(self, conn):
        baseline_schema(conn)
        migrations.run(conn, backup=False)
        names = {
            r["name"] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_hist_provider" in names
        assert "idx_ptr_state_expires" in names

    def test_running_twice_is_a_no_op(self, conn):
        baseline_schema(conn)
        first = migrations.run(conn, backup=False)
        second = migrations.run(conn, backup=False)

        assert len(first["applied"]) == len(migrations.MIGRATIONS)
        assert second["applied"] == []
        assert second["from_version"] == second["to_version"]

    def test_a_partially_applied_migration_reruns_cleanly(self, conn):
        """Each step checks before it acts, so an interrupted run recovers."""
        baseline_schema(conn)
        # Simulate a crash after one column landed but before the version
        # was recorded.
        conn.execute("ALTER TABLE history ADD COLUMN routed_model TEXT")
        conn.commit()

        result = migrations.run(conn, backup=False)
        assert len(result["applied"]) == len(migrations.MIGRATIONS)
        assert migrations.column_exists(conn, "history", "estimated_cost_usd")


class TestFailureHandling:
    def test_a_failing_migration_rolls_back_and_stops(self, conn, monkeypatch):
        baseline_schema(conn)

        def boom(_conn):
            raise RuntimeError("simulated failure")

        monkeypatch.setitem(migrations.MIGRATIONS, 5, ("broken", boom))

        with pytest.raises(RuntimeError, match="migration 5"):
            migrations.run(conn, backup=False)

        # Nothing recorded, so a fixed migration re-runs from the same point.
        assert migrations.current_version(conn) == 4

    def test_later_migrations_do_not_run_after_a_failure(self, conn, monkeypatch):
        baseline_schema(conn)
        ran: list[int] = []

        def boom(_conn):
            raise RuntimeError("nope")

        def later(_conn):
            ran.append(6)

        monkeypatch.setitem(migrations.MIGRATIONS, 5, ("broken", boom))
        monkeypatch.setitem(migrations.MIGRATIONS, 6, ("later", later))

        with pytest.raises(RuntimeError):
            migrations.run(conn, backup=False)
        assert ran == [], "a later migration may assume the failed one landed"


class TestBackup:
    def test_backup_is_written_before_migrating(self, conn, db_path):
        baseline_schema(conn)
        conn.execute(
            "INSERT INTO history (request_id, timestamp) VALUES ('r', '2026-01-01T00:00:00')"
        )
        conn.commit()

        result = migrations.run(conn, db_path=db_path, backup=True)
        assert result["backup"] is not None
        assert os.path.exists(result["backup"])

    def test_no_backup_for_an_empty_database(self, tmp_path):
        assert migrations.backup_database(str(tmp_path / "absent.db")) is None


class TestIntegrationWithStorage:
    def test_fresh_database_ends_up_fully_migrated(self, monkeypatch):
        """A fresh install follows the same path an upgrade does."""
        from app import storage
        from app.config import get_settings

        path = os.path.join(tempfile.mkdtemp(), "fresh.db")
        monkeypatch.setenv("SQLITE_DB_PATH", path)
        get_settings.cache_clear()
        storage._initialised_paths.discard(path)

        storage.init_storage(path)
        status = storage.schema_status()

        assert status["up_to_date"] is True
        assert status["current_version"] == migrations.LATEST_VERSION
        get_settings.cache_clear()

    def test_schema_version_constant_matches_the_migrations(self):
        """A migration added without bumping the constant would mislead."""
        from app import storage

        assert storage.SCHEMA_VERSION == migrations.LATEST_VERSION
