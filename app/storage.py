"""Unified SQLite storage layer for AegisProxy.

Owns every durable table the proxy needs and keeps them behind one
migration-managed connection factory:

===================  ====================================================
Table                Purpose
===================  ====================================================
``schema_version``   Migration bookkeeping.
``history``          **History database** - one row per proxied request
                     with the full routing decision, economics and
                     quality signals.  Drives the dashboard timeline,
                     drill-downs, exports and router retraining.
``pointers``         **Pointer database** - authoritative registry that
                     maps a semantic-cache key to its ANN vector id and
                     Redis payload.  Replaces the fragile ``.idmap`` JSON
                     side-car and makes eviction, TTL sweeps and cache
                     introspection exact.
``feedback``         Human/agent quality signal per request (reward).
``tenants``          Multi-tenant registry: API keys, budgets, limits.
``router_events``    Online-learning ledger for the contextual bandit.
``provider_health``  Circuit-breaker state per upstream provider.
===================  ====================================================

Legacy ``telemetry``, ``request_log`` and ``threshold_history`` tables are
still created here so :mod:`app.telemetry` and :mod:`app.adaptive` keep
working unchanged.

Every write is best-effort: storage must never take the proxy down, so
writers swallow and log their exceptions instead of propagating them.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import structlog

from app.config import get_settings

logger = structlog.get_logger()

# Single writer lock - SQLite handles concurrent readers, but serialising
# writers avoids "database is locked" under the async event loop.
_write_lock = threading.RLock()

SCHEMA_VERSION = 6

# Database paths whose schema has already been created this process.
_initialised_paths: set[str] = set()


def _db_path() -> str:
    return get_settings().sqlite_db_path


def utcnow() -> str:
    """Return an ISO-8601 UTC timestamp (sortable as a string)."""
    return datetime.now(timezone.utc).isoformat()


def _ensure_dir(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def connect(path: str | None = None, *, _bootstrap: bool = False) -> Iterator[sqlite3.Connection]:
    """Yield a configured SQLite connection and commit on clean exit.

    The schema is created lazily on first use of each database path, so any
    entry point works standalone - a unit test that constructs a VectorStore,
    a CLI that reads history, the app itself - without a separate init step
    and without an import-order constraint.
    """
    target = path or _db_path()
    if not _bootstrap and target not in _initialised_paths:
        init_storage(target)
    _ensure_dir(target)
    conn = sqlite3.connect(target, timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


# =========================================================================
#  Schema
# =========================================================================

_SCHEMA: tuple[str, ...] = (
    # -- migration bookkeeping --------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS schema_version (
        version    INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL
    )
    """,
    # -- monotonic counters -----------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS sequences (
        name  TEXT PRIMARY KEY,
        value INTEGER NOT NULL
    )
    """,
    # -- history database -------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS history (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id        TEXT    UNIQUE NOT NULL,
        timestamp         TEXT    NOT NULL,
        tenant_id         TEXT    DEFAULT 'default',
        user_id           TEXT,
        session_id        TEXT,
        endpoint          TEXT    DEFAULT '/v1/chat/completions',

        model_requested   TEXT,
        model_used        TEXT,
        routed_model      TEXT,
        provider          TEXT,
        tier              TEXT,
        category          TEXT,
        route_source      TEXT,
        route_reason      TEXT,
        route_confidence  REAL,
        route_latency_ms  REAL,
        escalated         INTEGER DEFAULT 0,

        prompt_hash       TEXT,
        prompt_preview    TEXT,
        response_preview  TEXT,
        message_count     INTEGER DEFAULT 0,

        prompt_tokens     INTEGER DEFAULT 0,
        completion_tokens INTEGER DEFAULT 0,
        cost_usd          REAL    DEFAULT 0.0,
        baseline_cost_usd REAL    DEFAULT 0.0,
        saved_usd         REAL    DEFAULT 0.0,

        latency_ms        REAL,
        ttft_ms           REAL,
        streamed          INTEGER DEFAULT 0,

        cache_hit         INTEGER DEFAULT 0,
        cache_key         TEXT,
        similarity_score  REAL,
        compressed        INTEGER DEFAULT 0,
        compression_ratio REAL    DEFAULT 1.0,
        tokens_saved      INTEGER DEFAULT 0,

        status            TEXT    DEFAULT 'success',
        status_code       INTEGER DEFAULT 200,
        error_type        TEXT,
        feedback_score    REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hist_ts        ON history(timestamp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_hist_tenant_ts ON history(tenant_id, timestamp DESC)",
    "CREATE INDEX IF NOT EXISTS idx_hist_model     ON history(model_used)",
    "CREATE INDEX IF NOT EXISTS idx_hist_tier      ON history(tier)",
    "CREATE INDEX IF NOT EXISTS idx_hist_status    ON history(status)",
    "CREATE INDEX IF NOT EXISTS idx_hist_cache     ON history(cache_hit)",
    "CREATE INDEX IF NOT EXISTS idx_hist_hash      ON history(prompt_hash)",
    # -- pointer database -------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS pointers (
        cache_key         TEXT PRIMARY KEY,
        faiss_id          INTEGER UNIQUE,
        index_kind        TEXT    DEFAULT 'flat',
        vector_dim        INTEGER,
        tenant_id         TEXT    DEFAULT 'default',
        namespace         TEXT    DEFAULT 'default',
        model             TEXT,
        prompt_hash       TEXT,
        prompt_preview    TEXT,
        response_preview  TEXT,
        payload_bytes     INTEGER DEFAULT 0,
        prompt_tokens     INTEGER DEFAULT 0,
        completion_tokens INTEGER DEFAULT 0,
        origin_cost_usd   REAL    DEFAULT 0.0,
        created_at        TEXT    NOT NULL,
        expires_at        TEXT,
        last_hit_at       TEXT,
        hit_count         INTEGER DEFAULT 0,
        saved_usd         REAL    DEFAULT 0.0,
        state             TEXT    DEFAULT 'active',
        source_request_id TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ptr_state   ON pointers(state)",
    "CREATE INDEX IF NOT EXISTS idx_ptr_expires ON pointers(expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_ptr_hits    ON pointers(hit_count DESC)",
    "CREATE INDEX IF NOT EXISTS idx_ptr_tenant  ON pointers(tenant_id, namespace)",
    "CREATE INDEX IF NOT EXISTS idx_ptr_faiss   ON pointers(faiss_id)",
    # -- feedback ---------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS feedback (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT NOT NULL,
        score      REAL NOT NULL,
        label      TEXT,
        comment    TEXT,
        source     TEXT DEFAULT 'api',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_fb_request ON feedback(request_id)",
    # -- tenants ----------------------------------------------------------
    """
    CREATE TABLE IF NOT EXISTS tenants (
        tenant_id          TEXT PRIMARY KEY,
        name               TEXT NOT NULL,
        api_key_hash       TEXT UNIQUE,
        plan               TEXT    DEFAULT 'free',
        daily_budget_usd   REAL    DEFAULT 0.0,
        monthly_budget_usd REAL    DEFAULT 0.0,
        rpm_limit          INTEGER DEFAULT 0,
        tpm_limit          INTEGER DEFAULT 0,
        allowed_models     TEXT,
        enabled            INTEGER DEFAULT 1,
        created_at         TEXT NOT NULL
    )
    """,
    # -- router online-learning ledger ------------------------------------
    """
    CREATE TABLE IF NOT EXISTS router_events (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id   TEXT,
        created_at   TEXT NOT NULL,
        arm          TEXT NOT NULL,
        tier         TEXT,
        category     TEXT,
        source       TEXT,
        confidence   REAL,
        features     TEXT,
        reward       REAL,
        cost_usd     REAL,
        latency_ms   REAL,
        quality      REAL,
        settled      INTEGER DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_re_created ON router_events(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_re_arm     ON router_events(arm)",
    "CREATE INDEX IF NOT EXISTS idx_re_request ON router_events(request_id)",
    # -- provider circuit-breaker state -----------------------------------
    """
    CREATE TABLE IF NOT EXISTS provider_health (
        provider             TEXT PRIMARY KEY,
        state                TEXT    DEFAULT 'closed',
        failure_count        INTEGER DEFAULT 0,
        success_count        INTEGER DEFAULT 0,
        consecutive_failures INTEGER DEFAULT 0,
        opened_at            TEXT,
        last_error           TEXT,
        last_checked_at      TEXT,
        avg_latency_ms       REAL    DEFAULT 0.0
    )
    """,
    # -- legacy tables (kept for app.telemetry / app.adaptive) -------------
    """
    CREATE TABLE IF NOT EXISTS telemetry (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id TEXT UNIQUE,
        timestamp DATETIME,
        model_requested TEXT,
        model_used TEXT,
        cache_hit BOOLEAN,
        similarity_score REAL,
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        estimated_cost_usd REAL,
        latency_ms REAL,
        compressed BOOLEAN,
        compression_ratio REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS request_log (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id        TEXT    UNIQUE,
        timestamp         DATETIME NOT NULL,
        model             TEXT,
        provider          TEXT,
        prompt_tokens     INTEGER DEFAULT 0,
        completion_tokens INTEGER DEFAULT 0,
        total_cost        REAL    DEFAULT 0.0,
        user_id           TEXT,
        latency_ms        REAL,
        status            TEXT    DEFAULT 'success'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rl_timestamp ON request_log(timestamp)",
    "CREATE INDEX IF NOT EXISTS idx_rl_model     ON request_log(model)",
    """
    CREATE TABLE IF NOT EXISTS threshold_history (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        threshold      REAL NOT NULL,
        cache_hit_rate REAL NOT NULL,
        evaluated_at   TEXT NOT NULL
    )
    """,
)

# Version at which the `_SCHEMA` statements above are complete. Anything
# beyond this is expressed as a migration in app.migrations, because
# CREATE TABLE IF NOT EXISTS cannot evolve an existing table.
BASELINE_VERSION = 4


def init_storage(path: str | None = None) -> dict[str, Any]:
    """Create the schema, then bring it up to the latest version.

    Two distinct jobs:

    1. ``_SCHEMA`` creates everything from scratch on a fresh database.
    2. :mod:`app.migrations` evolves an existing one. ``CREATE TABLE IF NOT
       EXISTS`` silently does nothing when a table already exists with the
       wrong shape, so an upgrade over an old database needs real
       ``ALTER TABLE`` steps.

    Idempotent and safe to call repeatedly.
    """
    from app import migrations

    target = path or _db_path()
    with _write_lock:
        if target in _initialised_paths:
            return {"already_initialised": True}

        with connect(target, _bootstrap=True) as conn:
            fresh = not migrations.table_exists(conn, "history")

            for statement in _SCHEMA:
                conn.execute(statement)

            # A fresh database is created at the baseline and then migrated
            # forward, so it follows exactly the same path an upgrade does -
            # which is the only way migrations get exercised in practice.
            if fresh or migrations.current_version(conn) == 0:
                conn.execute(
                    "INSERT OR REPLACE INTO schema_version (version, applied_at) "
                    "VALUES (?, ?)",
                    (BASELINE_VERSION, utcnow()),
                )

            _ensure_default_tenant(conn)
            _seed_sequences(conn)

        with connect(target, _bootstrap=True) as conn:
            result = migrations.run(conn, db_path=target, backup=not fresh)

        _initialised_paths.add(target)

    logger.info(
        "storage.initialised",
        version=result.get("to_version", SCHEMA_VERSION),
        migrations_applied=len(result.get("applied", [])),
        path=target,
    )
    return result


def register_replica(replica_id: str) -> dict[str, Any]:
    """Record this process against the database and report co-tenants.

    AegisProxy is a single-replica design: the SQLite metadata, the ANN
    index and the bandit weights are per-process. Pointing several replicas
    at one database volume is not *incorrect* - the pointer table
    self-heals when a replica meets a vector it does not hold - but each
    replica keeps its own cache index, so the hit rate falls and the
    indexes churn against each other.

    Rather than let that be discovered as a mysterious drop in cache
    performance, detect it and say so.
    """
    stamp = utcnow()
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS replicas ("
                "  replica_id TEXT PRIMARY KEY,"
                "  first_seen TEXT NOT NULL,"
                "  last_seen  TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO replicas (replica_id, first_seen, last_seen) VALUES (?, ?, ?) "
                "ON CONFLICT(replica_id) DO UPDATE SET last_seen = excluded.last_seen",
                (replica_id, stamp, stamp),
            )
            # Anything seen in the last five minutes is plausibly live.
            cutoff = (
                datetime.now(timezone.utc) - timedelta(minutes=5)
            ).isoformat()
            rows = conn.execute(
                "SELECT replica_id, last_seen FROM replicas WHERE last_seen >= ?",
                (cutoff,),
            ).fetchall()
        peers = [dict(r) for r in rows if r["replica_id"] != replica_id]
    except Exception as exc:  # noqa: BLE001
        logger.debug("storage.replica_register_failed", error=str(exc))
        return {"replica_id": replica_id, "peers": [], "shared": False}

    if peers:
        logger.warning(
            "storage.multiple_replicas_detected",
            replica_id=replica_id,
            peers=[p["replica_id"] for p in peers],
            impact="each replica keeps its own vector index and bandit state; "
                   "cache hit rate will be lower than a single replica",
            guidance="run one replica per data volume, or move storage to a "
                     "shared service - see docs/ARCHITECTURE.md#scaling",
        )
    return {"replica_id": replica_id, "peers": peers, "shared": bool(peers)}


def schema_status() -> dict[str, Any]:
    """Current schema version and anything still pending."""
    from app import migrations

    with connect() as conn:
        return migrations.status(conn)


def _ensure_default_tenant(conn: sqlite3.Connection) -> None:
    row = conn.execute("SELECT 1 FROM tenants WHERE tenant_id = 'default'").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO tenants (tenant_id, name, api_key_hash, plan, created_at) "
            "VALUES ('default', 'Default Workspace', NULL, 'unlimited', ?)",
            (utcnow(),),
        )


def _seed_sequences(conn: sqlite3.Connection) -> None:
    """Start the vector-id counter above any id already in use.

    Matters on upgrade: an existing pointers table may already hold ids,
    and re-issuing one would silently alias a new vector onto an old
    cache key.
    """
    row = conn.execute("SELECT COALESCE(MAX(faiss_id), -1) AS m FROM pointers").fetchone()
    highest = int(row["m"]) if row else -1
    conn.execute(
        "INSERT INTO sequences (name, value) VALUES ('faiss_id', ?) "
        "ON CONFLICT(name) DO UPDATE SET value = MAX(sequences.value, excluded.value)",
        (highest,),
    )


def ensure_initialised() -> None:
    """Explicit bootstrap.  Rarely needed - ``connect()`` self-initialises."""
    init_storage()


# =========================================================================
#  Helpers
# =========================================================================


def prompt_fingerprint(text: str) -> str:
    """Stable short hash used to group repeated prompts in the history DB."""
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:32]


def preview(text: str | None, limit: int = 240) -> str:
    """Collapse whitespace and truncate for safe storage/display."""
    if not text:
        return ""
    flat = " ".join(str(text).split())
    return flat[:limit] + ("…" if len(flat) > limit else "")


def _insert(table: str, record: dict[str, Any], *, replace: bool = False) -> int | None:
    """Insert a dict as a row.  Best effort: logs and returns None on failure."""
    if not record:
        return None
    cols = ", ".join(record)
    marks = ", ".join(f":{c}" for c in record)
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    try:
        with _write_lock, connect() as conn:
            cur = conn.execute(f"{verb} INTO {table} ({cols}) VALUES ({marks})", record)
            return cur.lastrowid
    except Exception as exc:  # noqa: BLE001 - storage must never break the proxy
        logger.warning("storage.insert_failed", table=table, error=str(exc))
        return None


# =========================================================================
#  History database
# =========================================================================

_HISTORY_COLUMNS = (
    "request_id", "timestamp", "tenant_id", "user_id", "session_id", "endpoint",
    "model_requested", "model_used", "routed_model", "provider", "tier", "category",
    "route_source", "route_reason", "route_confidence", "route_latency_ms", "escalated",
    "prompt_hash", "prompt_preview", "response_preview", "message_count",
    "prompt_tokens", "completion_tokens", "cost_usd", "baseline_cost_usd", "saved_usd",
    "latency_ms", "ttft_ms", "streamed",
    "cache_hit", "cache_key", "similarity_score", "compressed", "compression_ratio",
    "tokens_saved", "status", "status_code", "error_type", "feedback_score",
)


def record_history(record: dict[str, Any]) -> None:
    """Append one request to the history database."""
    row = {k: record.get(k) for k in _HISTORY_COLUMNS if k in record}
    row.setdefault("timestamp", utcnow())
    for flag in ("cache_hit", "compressed", "streamed", "escalated"):
        if flag in row:
            row[flag] = int(bool(row[flag]))
    _insert("history", row)


def get_history(
    limit: int = 50,
    offset: int = 0,
    *,
    tenant_id: str | None = None,
    model: str | None = None,
    tier: str | None = None,
    category: str | None = None,
    status: str | None = None,
    cache_hit: bool | None = None,
    search: str | None = None,
    start: str | None = None,
    end: str | None = None,
    order: str = "desc",
) -> dict[str, Any]:
    """Filtered, paginated slice of the history DB plus a total row count."""
    where: list[str] = []
    params: list[Any] = []

    def add(clause: str, value: Any) -> None:
        where.append(clause)
        params.append(value)

    if tenant_id:
        add("tenant_id = ?", tenant_id)
    if model:
        add("model_used = ?", model)
    if tier:
        add("tier = ?", tier)
    if category:
        add("category = ?", category)
    if status:
        add("status = ?", status)
    if cache_hit is not None:
        add("cache_hit = ?", int(cache_hit))
    if start:
        add("timestamp >= ?", start)
    if end:
        add("timestamp <= ?", end)
    if search:
        where.append("(prompt_preview LIKE ? OR response_preview LIKE ? OR request_id LIKE ?)")
        params.extend([f"%{search}%"] * 3)

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    direction = "ASC" if order.lower() == "asc" else "DESC"

    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM history {clause}", params).fetchone()["n"]
        rows = conn.execute(
            f"SELECT * FROM history {clause} ORDER BY timestamp {direction}, id {direction} "
            f"LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()

    return {
        "records": [dict(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }


def get_history_record(request_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM history WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        record = dict(row)
        fb = conn.execute(
            "SELECT score, label, comment, created_at FROM feedback "
            "WHERE request_id = ? ORDER BY id DESC",
            (request_id,),
        ).fetchall()
    record["feedback"] = [dict(f) for f in fb]
    return record


def purge_history(older_than_days: int) -> int:
    """Delete history rows older than N days (retention policy)."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
    with _write_lock, connect() as conn:
        cur = conn.execute("DELETE FROM history WHERE timestamp < ?", (cutoff,))
        return cur.rowcount


# =========================================================================
#  Pointer database
# =========================================================================


def upsert_pointer(record: dict[str, Any]) -> None:
    """Register (or refresh) a cache-key -> vector-id pointer."""
    record.setdefault("created_at", utcnow())
    record.setdefault("state", "active")
    cols = ", ".join(record)
    marks = ", ".join(f":{c}" for c in record)
    updates = ", ".join(f"{c}=excluded.{c}" for c in record if c != "cache_key")
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                f"INSERT INTO pointers ({cols}) VALUES ({marks}) "
                f"ON CONFLICT(cache_key) DO UPDATE SET {updates}",
                record,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.pointer_upsert_failed", error=str(exc))


def touch_pointer(cache_key: str, saved_usd: float = 0.0) -> None:
    """Record a cache hit against a pointer."""
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                "UPDATE pointers SET hit_count = hit_count + 1, last_hit_at = ?, "
                "saved_usd = saved_usd + ? WHERE cache_key = ?",
                (utcnow(), round(saved_usd, 8), cache_key),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.pointer_touch_failed", error=str(exc))


def get_pointer(cache_key: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM pointers WHERE cache_key = ?", (cache_key,)).fetchone()
    return dict(row) if row else None


_POINTER_SORTS = {"hit_count", "created_at", "last_hit_at", "saved_usd", "payload_bytes"}


def list_pointers(
    limit: int = 100,
    offset: int = 0,
    *,
    state: str | None = "active",
    search: str | None = None,
    model: str | None = None,
    sort: str = "hit_count",
) -> dict[str, Any]:
    """Browse the pointer registry - powers the dashboard cache explorer."""
    where: list[str] = []
    params: list[Any] = []
    if state and state != "all":
        where.append("state = ?")
        params.append(state)
    if model:
        where.append("model = ?")
        params.append(model)
    if search:
        where.append("(prompt_preview LIKE ? OR cache_key LIKE ?)")
        params.extend([f"%{search}%"] * 2)

    clause = ("WHERE " + " AND ".join(where)) if where else ""
    sort_col = sort if sort in _POINTER_SORTS else "hit_count"

    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM pointers {clause}", params).fetchone()["n"]
        rows = conn.execute(
            f"SELECT * FROM pointers {clause} ORDER BY {sort_col} DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return {"records": [dict(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def mark_pointer(cache_key: str, state: str) -> bool:
    with _write_lock, connect() as conn:
        cur = conn.execute("UPDATE pointers SET state = ? WHERE cache_key = ?", (state, cache_key))
        return cur.rowcount > 0


def delete_pointer(cache_key: str) -> bool:
    with _write_lock, connect() as conn:
        cur = conn.execute("DELETE FROM pointers WHERE cache_key = ?", (cache_key,))
        return cur.rowcount > 0


def clear_pointers() -> int:
    with _write_lock, connect() as conn:
        cur = conn.execute("DELETE FROM pointers")
        return cur.rowcount


def expired_pointers(now: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    """Pointers whose TTL has elapsed - the sweeper turns these into deletes."""
    stamp = now or utcnow()
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM pointers WHERE state = 'active' AND expires_at IS NOT NULL "
            "AND expires_at < ? ORDER BY expires_at ASC LIMIT ?",
            (stamp, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def next_faiss_id() -> int:
    """Allocate the next vector id.

    Drawn from a dedicated counter rather than ``MAX(pointers.faiss_id)``.
    The pointer row is written *after* the vector is added to the index, so
    deriving the id from that table would hand the same id to two concurrent
    writers in the window between the two operations - and would reuse the
    ids of deleted entries, letting a stale search result alias a new one.
    The increment and read happen in one transaction under the writer lock,
    so the counter is monotonic across threads and processes.
    """
    with _write_lock, connect() as conn:
        conn.execute("INSERT OR IGNORE INTO sequences (name, value) VALUES ('faiss_id', -1)")
        conn.execute("UPDATE sequences SET value = value + 1 WHERE name = 'faiss_id'")
        row = conn.execute("SELECT value FROM sequences WHERE name = 'faiss_id'").fetchone()
        return int(row["value"])


def pointer_stats() -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total, "
            "SUM(state = 'active') AS active, "
            "SUM(state = 'expired') AS expired, "
            "SUM(state = 'evicted') AS evicted, "
            "COALESCE(SUM(hit_count), 0) AS total_hits, "
            "COALESCE(SUM(payload_bytes), 0) AS bytes_stored, "
            "COALESCE(SUM(saved_usd), 0) AS saved_usd, "
            "COALESCE(AVG(NULLIF(hit_count, 0)), 0) AS avg_hits_per_used_entry "
            "FROM pointers"
        ).fetchone()
        top = conn.execute(
            "SELECT cache_key, prompt_preview, model, hit_count, saved_usd, created_at "
            "FROM pointers WHERE state = 'active' ORDER BY hit_count DESC LIMIT 10"
        ).fetchall()
        cold = conn.execute(
            "SELECT COUNT(*) AS n FROM pointers WHERE state = 'active' AND hit_count = 0"
        ).fetchone()["n"]
    stats = {k: (v if v is not None else 0) for k, v in dict(row).items()}
    stats["cold_entries"] = cold
    active = stats.get("active") or 0
    stats["reuse_rate"] = round((active - cold) / active, 4) if active else 0.0
    stats["top_entries"] = [dict(t) for t in top]
    return stats


# =========================================================================
#  Feedback
# =========================================================================


def record_feedback(
    request_id: str,
    score: float,
    label: str | None = None,
    comment: str | None = None,
    source: str = "api",
) -> None:
    clamped = max(-1.0, min(1.0, float(score)))
    _insert("feedback", {
        "request_id": request_id,
        "score": clamped,
        "label": label,
        "comment": preview(comment, 500),
        "source": source,
        "created_at": utcnow(),
    })
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                "UPDATE history SET feedback_score = ? WHERE request_id = ?",
                (clamped, request_id),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.feedback_link_failed", error=str(exc))


def feedback_training_rows(limit: int = 5000) -> list[dict[str, Any]]:
    """Human-corrected examples usable as extra router training data."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT h.prompt_preview AS prompt, f.label AS label, f.score AS score "
            "FROM feedback f JOIN history h ON h.request_id = f.request_id "
            "WHERE f.label IS NOT NULL AND h.prompt_preview <> '' "
            "ORDER BY f.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


# =========================================================================
#  Tenants
# =========================================================================


def upsert_tenant(record: dict[str, Any]) -> None:
    record.setdefault("created_at", utcnow())
    if isinstance(record.get("allowed_models"), (list, tuple)):
        record["allowed_models"] = json.dumps(list(record["allowed_models"]))
    cols = ", ".join(record)
    marks = ", ".join(f":{c}" for c in record)
    updates = ", ".join(f"{c}=excluded.{c}" for c in record if c != "tenant_id")
    with _write_lock, connect() as conn:
        conn.execute(
            f"INSERT INTO tenants ({cols}) VALUES ({marks}) "
            f"ON CONFLICT(tenant_id) DO UPDATE SET {updates}",
            record,
        )


def get_tenant(tenant_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM tenants WHERE tenant_id = ?", (tenant_id,)).fetchone()
    return dict(row) if row else None


def get_tenant_by_key_hash(key_hash: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM tenants WHERE api_key_hash = ? AND enabled = 1", (key_hash,)
        ).fetchone()
    return dict(row) if row else None


def list_tenants() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM tenants ORDER BY created_at").fetchall()
    return [dict(r) for r in rows]


def delete_tenant(tenant_id: str) -> bool:
    if tenant_id == "default":
        return False
    with _write_lock, connect() as conn:
        cur = conn.execute("DELETE FROM tenants WHERE tenant_id = ?", (tenant_id,))
        return cur.rowcount > 0


def tenant_spend(tenant_id: str, since: str) -> float:
    with connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS spend FROM history "
            "WHERE tenant_id = ? AND timestamp >= ?",
            (tenant_id, since),
        ).fetchone()
    return float(row["spend"] or 0.0)


# =========================================================================
#  Router events (contextual bandit ledger)
# =========================================================================


def record_router_event(record: dict[str, Any]) -> int | None:
    record.setdefault("created_at", utcnow())
    if isinstance(record.get("features"), (list, tuple)):
        record["features"] = json.dumps([round(float(x), 5) for x in record["features"]])
    return _insert("router_events", record)


def settle_router_event(
    request_id: str,
    reward: float,
    *,
    cost_usd: float = 0.0,
    latency_ms: float = 0.0,
    quality: float | None = None,
) -> None:
    """Attach the realised reward once the upstream call has completed."""
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                "UPDATE router_events SET reward = ?, cost_usd = ?, latency_ms = ?, "
                "quality = ?, settled = 1 WHERE request_id = ? AND settled = 0",
                (round(float(reward), 6), cost_usd, latency_ms, quality, request_id),
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.router_settle_failed", error=str(exc))


def recent_router_events(limit: int = 2000, only_settled: bool = True) -> list[dict[str, Any]]:
    clause = "WHERE settled = 1" if only_settled else ""
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM router_events {clause} ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# =========================================================================
#  Provider health / circuit breaker
# =========================================================================


def save_provider_health(provider: str, record: dict[str, Any]) -> None:
    record = {"provider": provider, "last_checked_at": utcnow(), **record}
    cols = ", ".join(record)
    marks = ", ".join(f":{c}" for c in record)
    updates = ", ".join(f"{c}=excluded.{c}" for c in record if c != "provider")
    try:
        with _write_lock, connect() as conn:
            conn.execute(
                f"INSERT INTO provider_health ({cols}) VALUES ({marks}) "
                f"ON CONFLICT(provider) DO UPDATE SET {updates}",
                record,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.provider_health_failed", error=str(exc))


def list_provider_health() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM provider_health ORDER BY provider").fetchall()
    return [dict(r) for r in rows]


# =========================================================================
#  Maintenance
# =========================================================================


def vacuum() -> None:
    try:
        with connect() as conn:
            conn.execute("VACUUM")
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage.vacuum_failed", error=str(exc))


def database_size_bytes() -> int:
    path = Path(_db_path())
    return path.stat().st_size if path.exists() else 0


def table_counts() -> dict[str, int]:
    tables = ("history", "pointers", "feedback", "tenants", "router_events",
              "telemetry", "request_log", "threshold_history")  # sequences is
    # a counter, not data, so it is deliberately not surfaced as a row count
    counts: dict[str, int] = {}
    with connect() as conn:
        for table in tables:
            try:
                counts[table] = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            except sqlite3.Error:
                counts[table] = 0
    return counts


def query(sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    """Read-only helper used by the analytics layer."""
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


__all__ = [
    "BASELINE_VERSION", "SCHEMA_VERSION", "connect", "init_storage",
    "ensure_initialised", "schema_status", "utcnow",
    "prompt_fingerprint", "preview", "query",
    "record_history", "get_history", "get_history_record", "purge_history",
    "upsert_pointer", "touch_pointer", "get_pointer", "list_pointers", "mark_pointer",
    "delete_pointer", "clear_pointers", "expired_pointers", "next_faiss_id", "pointer_stats",
    "record_feedback", "feedback_training_rows",
    "upsert_tenant", "get_tenant", "get_tenant_by_key_hash", "list_tenants",
    "delete_tenant", "tenant_spend",
    "record_router_event", "settle_router_event", "recent_router_events",
    "save_provider_health", "list_provider_health",
    "vacuum", "database_size_bytes", "table_counts",
]
