"""Versioned schema migrations.

``CREATE TABLE IF NOT EXISTS`` creates a schema; it does not *evolve* one.
It silently does nothing when a table already exists with the wrong shape,
so a deployment that upgrades over an existing database gets the old
columns and fails at the first query that needs a new one.

This module closes that gap. Migrations are numbered, forward-only, applied
in order, and recorded in ``schema_version`` so each runs exactly once.

Design constraints, all driven by SQLite:

* **Additive by default.** SQLite's ``ALTER TABLE`` supports adding a column
  and little else. Every migration here is an add, an index, or a
  table rebuild done explicitly.
* **Idempotent within a migration.** Each step checks before it acts, so a
  half-applied migration (process killed mid-run) re-runs cleanly.
* **One transaction per migration.** SQLite gives us transactional DDL, so
  a failure rolls the whole step back rather than leaving a partial schema.
* **Forward-only.** There are no down-migrations: rolling back a schema
  under a running service is how data gets lost. Restore from a backup
  instead, which is why :func:`backup_database` exists.

Adding a migration: append to ``MIGRATIONS`` with the next version number
and bump ``storage.SCHEMA_VERSION`` to match. Never renumber or edit a
migration that has shipped - a deployment that already ran it will not run
it again, and the two databases will diverge.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import structlog

logger = structlog.get_logger()

Migration = Callable[[sqlite3.Connection], None]


# =========================================================================
#  Helpers used by migrations
# =========================================================================


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row is not None


def column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    if not table_exists(conn, table):
        return False
    return any(r["name"] == column for r in conn.execute(f"PRAGMA table_info({table})"))


def add_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> bool:
    """Add a column if it is missing.  Returns True when it was added.

    The DDL is a fragment like ``"TEXT DEFAULT 'x'"``. SQLite requires a
    constant default on ``ADD COLUMN`` - a non-constant one (``CURRENT_TIMESTAMP``)
    is rejected, so backfill in a second statement instead.
    """
    if column_exists(conn, table, column):
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    logger.info("migration.column_added", table=table, column=column)
    return True


def create_index(conn: sqlite3.Connection, name: str, table: str, columns: str) -> None:
    if not table_exists(conn, table):
        return
    conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}({columns})")


# =========================================================================
#  Migrations
# =========================================================================
#
#  Version 4 is the baseline: it is what `_SCHEMA` in app.storage creates
#  from scratch. Databases created before migrations existed are stamped at
#  their recorded version and picked up from there.


def _m5_price_provenance_and_indexes(conn: sqlite3.Connection) -> None:
    """v5 - columns the analytics layer grew to depend on.

    ``model_used`` records what actually answered, which after a provider
    failover is not what the router picked - and cost is attributed to the
    former. ``routed_model`` records the latter, so "did this fail over?"
    is a column comparison rather than a substring search in
    ``route_reason``.

    Older rows predate failover tracking, where the two were by definition
    the same, so they backfill from ``model_used``.
    """
    if add_column(conn, "history", "routed_model", "TEXT"):
        conn.execute(
            "UPDATE history SET routed_model = model_used WHERE routed_model IS NULL"
        )

    # Estimated vs realised spend, so a price correction can be audited
    # against what was actually charged.
    add_column(conn, "history", "estimated_cost_usd", "REAL DEFAULT 0.0")

    # Cost queries scan by provider on the Cost page; unindexed it is a
    # full table scan once history passes a few hundred thousand rows.
    create_index(conn, "idx_hist_provider", "history", "provider")
    create_index(conn, "idx_hist_category", "history", "category")
    create_index(conn, "idx_hist_source", "history", "route_source")
    create_index(conn, "idx_hist_routed", "history", "routed_model")

    # Pointer sweeps filter on (state, expires_at) together.
    create_index(conn, "idx_ptr_state_expires", "pointers", "state, expires_at")


def _m6_tenant_and_feedback_hardening(conn: sqlite3.Connection) -> None:
    """v6 - multi-tenancy and feedback fields added after the first release."""
    add_column(conn, "tenants", "notes", "TEXT")
    add_column(conn, "tenants", "updated_at", "TEXT")
    conn.execute(
        "UPDATE tenants SET updated_at = created_at WHERE updated_at IS NULL"
    )

    # Distinguish a human thumbs-down from an automated quality signal, so
    # retraining can weight them differently.
    add_column(conn, "feedback", "weight", "REAL DEFAULT 1.0")
    create_index(conn, "idx_fb_created", "feedback", "created_at DESC")

    # The bandit replays settled events in time order during warm-start.
    create_index(conn, "idx_re_settled", "router_events", "settled, created_at")


MIGRATIONS: dict[int, tuple[str, Migration]] = {
    5: ("routed-model tracking, price provenance, analytics indexes",
        _m5_price_provenance_and_indexes),
    6: ("tenant/feedback hardening and replay indexes",
        _m6_tenant_and_feedback_hardening),
}

LATEST_VERSION = max(MIGRATIONS) if MIGRATIONS else 4


# =========================================================================
#  Runner
# =========================================================================


def current_version(conn: sqlite3.Connection) -> int:
    """Highest version recorded as applied, or 0 for a fresh database."""
    if not table_exists(conn, "schema_version"):
        return 0
    row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    return int(row["v"]) if row and row["v"] is not None else 0


def applied_versions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    if not table_exists(conn, "schema_version"):
        return []
    return [
        dict(r) for r in conn.execute(
            "SELECT version, applied_at FROM schema_version ORDER BY version"
        )
    ]


def pending(conn: sqlite3.Connection) -> list[int]:
    have = current_version(conn)
    return sorted(v for v in MIGRATIONS if v > have)


def backup_database(path: str) -> str | None:
    """Copy the database aside before a schema change.

    Forward-only migrations mean the backup *is* the rollback plan. Cheap
    insurance: these files are megabytes, and the alternative to having one
    is discovering you needed it.
    """
    source = Path(path)
    if not source.exists() or source.stat().st_size == 0:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    target = source.with_name(f"{source.name}.pre-migration-{stamp}.bak")
    try:
        shutil.copy2(source, target)
        logger.info("migration.backup_created", path=str(target))
        return str(target)
    except OSError as exc:
        logger.warning("migration.backup_failed", error=str(exc))
        return None


def run(conn: sqlite3.Connection, *, db_path: str | None = None,
        backup: bool = True) -> dict[str, Any]:
    """Apply every pending migration in order.

    Returns a summary the health endpoint can surface, so an operator can
    see the schema state without shelling into the container.
    """
    have = current_version(conn)
    todo = pending(conn)

    if not todo:
        return {"from_version": have, "to_version": have, "applied": [], "backup": None}

    backup_path = backup_database(db_path) if (backup and db_path) else None
    logger.info("migration.starting", from_version=have, pending=todo)

    applied: list[dict[str, Any]] = []
    for version in todo:
        description, migrate = MIGRATIONS[version]
        try:
            # One transaction per migration: SQLite has transactional DDL,
            # so a failure leaves the schema exactly as it was.
            conn.execute("BEGIN")
            migrate(conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, datetime.now(timezone.utc).isoformat()),
            )
            conn.execute("COMMIT")
            applied.append({"version": version, "description": description})
            logger.info("migration.applied", version=version, description=description)
        except Exception as exc:
            conn.execute("ROLLBACK")
            logger.error(
                "migration.failed", version=version, description=description,
                error=str(exc), backup=backup_path,
            )
            # Stop rather than skipping ahead: later migrations may assume
            # this one landed, and a half-migrated schema is worse than an
            # old one that a rollback can restore.
            raise RuntimeError(
                f"migration {version} ({description}) failed: {exc}"
                + (f" - database backed up to {backup_path}" if backup_path else "")
            ) from exc

    return {
        "from_version": have,
        "to_version": current_version(conn),
        "applied": applied,
        "backup": backup_path,
    }


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        "current_version": current_version(conn),
        "latest_version": LATEST_VERSION,
        "pending": pending(conn),
        "up_to_date": not pending(conn),
        "history": applied_versions(conn),
    }


__all__ = [
    "LATEST_VERSION",
    "MIGRATIONS",
    "add_column",
    "applied_versions",
    "backup_database",
    "column_exists",
    "create_index",
    "current_version",
    "pending",
    "run",
    "status",
    "table_exists",
]
