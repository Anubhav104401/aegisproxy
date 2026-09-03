"""Warm-start the contextual bandit from recorded history.

A freshly deployed bandit knows nothing. It explores from scratch, which
means the first few hundred requests after every deploy are partly spent
re-learning what the previous process already knew. On a service that
restarts on each release, that is most of its life.

The information is already on disk. ``router_events`` stores the context
vector and the realised reward for every settled decision, and ``history``
stores the cost, latency and feedback for every request. Replaying those
in time order reconstructs the same posterior the online updates would
have produced - LinUCB's update is order-independent for the ridge
estimate, so a replay converges to the same place a live run would.

Two entry points:

* :func:`replay_events` - exact: uses the stored context vectors, so the
  reconstruction is identical to the original online sequence.
* :func:`replay_history` - approximate: for rows that predate the event
  ledger, or where the context was not stored. It can only update the
  intercept, which still captures "this model tends to be worth it",
  the single most useful thing a cold bandit is missing.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import structlog

from app import storage
from app.ml.bandit import LinUCBBandit, compute_reward

logger = structlog.get_logger()


def _parse_context(raw: Any, expected_dim: int) -> np.ndarray | None:
    """Decode a stored feature vector, rejecting anything the wrong shape.

    A context of the wrong width means the feature layout changed since the
    row was written. Those weights refer to different quantities, so the
    row is skipped rather than silently corrupting the posterior.
    """
    if not raw:
        return None
    try:
        values = json.loads(raw) if isinstance(raw, str) else list(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(values, list) or len(values) != expected_dim:
        return None
    vector = np.asarray(values, dtype=np.float32)
    return vector if np.isfinite(vector).all() else None


def replay_events(
    bandit: LinUCBBandit,
    *,
    limit: int = 20000,
    arms: set[str] | None = None,
) -> dict[str, Any]:
    """Rebuild bandit state from settled router events.

    Replays oldest-first so the reconstruction follows the order the
    online updates happened in.
    """
    events = storage.recent_router_events(limit=limit, only_settled=True)
    events.reverse()  # recent_router_events returns newest-first

    applied = skipped_context = skipped_arm = skipped_reward = 0
    per_arm: dict[str, int] = {}

    for event in events:
        arm = event.get("arm")
        if not arm or (arms is not None and arm not in arms):
            skipped_arm += 1
            continue

        reward = event.get("reward")
        if reward is None:
            skipped_reward += 1
            continue

        context = _parse_context(event.get("features"), bandit.context_dim)
        if context is None:
            skipped_context += 1
            continue

        bandit.update(arm, context, float(reward))
        per_arm[arm] = per_arm.get(arm, 0) + 1
        applied += 1

    return {
        "source": "router_events",
        "events_read": len(events),
        "applied": applied,
        "skipped_wrong_context_dim": skipped_context,
        "skipped_unknown_arm": skipped_arm,
        "skipped_unsettled": skipped_reward,
        "per_arm": per_arm,
    }


def replay_history(
    bandit: LinUCBBandit,
    policy: Any,
    *,
    limit: int = 20000,
    arms: set[str] | None = None,
    skip_request_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Approximate warm-start from the history table.

    For requests with no stored context vector. The reward is recomputed
    from what the row does record - success, cost, latency and any human
    feedback - and applied against a zero context, which with the bandit's
    appended intercept moves only that intercept.

    That is deliberately limited: a context-free observation cannot teach
    the model *which kinds of prompt* suit an arm, only whether the arm is
    generally worth its price. Claiming more would be laundering an
    approximation as a measurement.
    """
    rows = storage.query(
        """SELECT request_id, model_used, routed_model, status, cost_usd,
                  latency_ms, feedback_score, cache_hit
             FROM history
            WHERE cache_hit = 0 AND model_used IS NOT NULL
            ORDER BY timestamp ASC
            LIMIT ?""",
        (limit,),
    )

    applied = skipped = 0
    per_arm: dict[str, int] = {}
    context = np.zeros(bandit.context_dim, dtype=np.float32)

    for row in rows:
        if skip_request_ids and row["request_id"] in skip_request_ids:
            skipped += 1
            continue

        # Attribute to whatever actually answered - `model_used`. After a
        # failover that is not `routed_model`, and crediting the router's
        # choice would teach the bandit the opposite of the truth.
        arm = row.get("model_used")
        if not arm or (arms is not None and arm not in arms):
            skipped += 1
            continue

        reward = compute_reward(
            success=row.get("status") == "success",
            cost_usd=float(row.get("cost_usd") or 0.0),
            latency_ms=float(row.get("latency_ms") or 0.0),
            quality=row.get("feedback_score"),
            reference_cost_usd=getattr(policy, "reference_cost_usd", 0.02),
            reference_latency_ms=getattr(policy, "reference_latency_ms", 2000.0),
            w_quality=getattr(policy, "w_quality", 1.0),
            w_cost=getattr(policy, "w_cost", 0.5),
            w_latency=getattr(policy, "w_latency", 0.2),
        )
        bandit.update(arm, context, reward)
        per_arm[arm] = per_arm.get(arm, 0) + 1
        applied += 1

    return {
        "source": "history",
        "rows_read": len(rows),
        "applied": applied,
        "skipped": skipped,
        "per_arm": per_arm,
        "note": "context-free: updates the per-arm intercept only",
    }


def warm_start(
    bandit: LinUCBBandit,
    policy: Any,
    *,
    available_arms: set[str] | None = None,
    limit: int = 20000,
) -> dict[str, Any]:
    """Replay events first, then fall back to history for the rest.

    Exact reconstruction where the context was stored; an intercept-only
    approximation for everything older. Rows already covered by the event
    replay are excluded so no observation is counted twice.
    """
    events = replay_events(bandit, limit=limit, arms=available_arms)

    covered = {
        row["request_id"]
        for row in storage.query(
            "SELECT DISTINCT request_id FROM router_events "
            "WHERE settled = 1 AND request_id IS NOT NULL"
        )
        if row.get("request_id")
    }
    history = replay_history(
        bandit, policy, limit=limit, arms=available_arms, skip_request_ids=covered
    )

    total = events["applied"] + history["applied"]
    logger.info(
        "bandit.warm_started",
        from_events=events["applied"],
        from_history=history["applied"],
        total=total,
        arms=len(bandit.arms),
    )
    return {
        "total_observations": total,
        "events": events,
        "history": history,
        "arms": bandit.stats(),
    }


__all__ = ["replay_events", "replay_history", "warm_start"]
