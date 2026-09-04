r"""Contextual bandit for online model selection.

The classifier answers *how hard is this prompt*.  It cannot answer *which
of my available models is currently the best value for this kind of
prompt* - that depends on live pricing, provider latency, and observed
answer quality, all of which drift.  A supervised model retrained nightly
is the wrong tool; a bandit that learns from every request is the right one.

Algorithm: **disjoint LinUCB** (Li et al., WWW 2010) with an optional
Thompson-sampling head.  Each arm (model) keeps its own ridge-regression
estimate of expected reward given the context, plus an uncertainty bonus:

    score(arm) = theta_arm . x  +  alpha * sqrt(x^T A_arm^-1 x)
                 \_____________/    \___________________________/
                    exploit                   explore

``A^-1`` is maintained incrementally with the Sherman-Morrison identity, so
an update is O(d^2) rather than an O(d^3) re-inversion - at d=48 that is
roughly 2 microseconds per request.

Reward blends the three things an operator actually cares about::

    reward = w_quality * quality
           - w_cost    * normalised_cost
           - w_latency * normalised_latency

Quality defaults to 1.0 for a successful call and is overwritten by real
user feedback when it arrives (see ``/v1/feedback``), which is what closes
the loop: thumbs-down on a cheap model teaches the bandit to stop picking
it for that kind of prompt.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import structlog

logger = structlog.get_logger()

DEFAULT_BANDIT_PATH = "./data/models/bandit.npz"


@dataclass
class ArmChoice:
    """A single bandit decision, with the numbers that produced it."""

    arm: str
    score: float
    expected_reward: float
    uncertainty: float
    explored: bool
    scores: dict[str, float]
    # True when the arm was picked because it had never been tried, not
    # because it scored highest. Surfaced so the console can say so rather
    # than showing a decision whose score column contradicts the winner.
    bootstrapped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "score": round(self.score, 5),
            "expected_reward": round(self.expected_reward, 5),
            "uncertainty": round(self.uncertainty, 5),
            "explored": self.explored,
            "bootstrapped": self.bootstrapped,
            "scores": {k: round(v, 5) for k, v in self.scores.items()},
        }


class ContextProjector:
    """Fixed Johnson-Lindenstrauss projection of the router feature vector.

    LinUCB inverts a d x d matrix per arm, so feeding it a raw 416-d vector
    would be both slow and badly under-determined.  A seeded Gaussian
    projection to 16 dimensions preserves pairwise distances well enough
    (JL lemma) while keeping the per-arm state at 48 x 48.  The seed is
    fixed and stored, so the projection is stable across restarts - a
    changed projection would silently invalidate every learned arm.
    """

    def __init__(self, input_dim: int, output_dim: int = 16, seed: int = 4242,
                 structural_dim: int = 32) -> None:
        self.input_dim = input_dim
        self.output_dim = output_dim
        self.structural_dim = structural_dim
        self.seed = seed
        rng = np.random.default_rng(seed)
        self.matrix = (
            rng.normal(0.0, 1.0 / math.sqrt(output_dim), size=(input_dim, output_dim))
        ).astype(np.float32)

    @property
    def output_size(self) -> int:
        """Dimension of the context this projector emits."""
        return self.output_dim + self.structural_dim

    def __call__(self, embedding: np.ndarray, structural: np.ndarray) -> np.ndarray:
        """Build the bandit context: projected embedding ++ structural.

        No bias term here - :class:`LinUCBBandit` appends its own intercept,
        so exactly one component owns that invariant.
        """
        emb = np.asarray(embedding, dtype=np.float32)
        if emb.shape[0] != self.input_dim:
            emb = np.resize(emb, self.input_dim)
        projected = emb @ self.matrix
        struct = np.asarray(structural, dtype=np.float32)
        # Squash structural features into a bounded range so no single
        # long-tailed feature (e.g. character count) dominates the ridge fit.
        struct = np.tanh(struct / 8.0)
        return np.concatenate([projected, struct]).astype(np.float32)


class LinUCBBandit:
    """Disjoint LinUCB over a fixed set of model arms."""

    def __init__(
        self,
        arms: list[str],
        context_dim: int,
        *,
        alpha: float = 0.35,
        ridge: float = 1.0,
        strategy: str = "linucb",
        fit_intercept: bool = True,
        bootstrap: bool = True,
    ) -> None:
        self.arms = list(arms)
        self.context_dim = context_dim
        self.alpha = alpha
        self.ridge = ridge
        self.strategy = strategy
        self.fit_intercept = fit_intercept
        # Play each arm once before ranking by score. See ``select``.
        self.bootstrap = bootstrap
        # A ridge model through the origin cannot represent a constant
        # reward offset: with zero-mean contexts, theta . x averages to zero
        # for every arm, so an arm that is uniformly better looks identical
        # to one that is uniformly worse and the bandit never converges.
        # Appending a constant 1 gives each arm an intercept to learn.
        self._dim = context_dim + (1 if fit_intercept else 0)

        eye = np.eye(self._dim, dtype=np.float32)
        self.A_inv: dict[str, np.ndarray] = {a: eye.copy() / ridge for a in self.arms}
        self.b: dict[str, np.ndarray] = {a: np.zeros(self._dim, dtype=np.float32) for a in self.arms}
        self.pulls: dict[str, int] = {a: 0 for a in self.arms}
        self.reward_sum: dict[str, float] = {a: 0.0 for a in self.arms}
        self.updates = 0

    # -- arm management ---------------------------------------------------

    def ensure_arm(self, arm: str) -> None:
        if arm in self.A_inv:
            return
        self.arms.append(arm)
        self.A_inv[arm] = np.eye(self._dim, dtype=np.float32) / self.ridge
        self.b[arm] = np.zeros(self._dim, dtype=np.float32)
        self.pulls[arm] = 0
        self.reward_sum[arm] = 0.0

    def theta(self, arm: str) -> np.ndarray:
        return self.A_inv[arm] @ self.b[arm]

    def _prepare(self, context: np.ndarray) -> np.ndarray | None:
        """Validate a context and append the intercept term."""
        x = np.asarray(context, dtype=np.float32).reshape(-1)
        if x.shape[0] == self._dim and not self.fit_intercept:
            return x
        if x.shape[0] != self.context_dim:
            return None
        if self.fit_intercept:
            x = np.concatenate([x, np.ones(1, dtype=np.float32)])
        return x

    # -- decision ---------------------------------------------------------

    def select(self, context: np.ndarray, candidates: list[str] | None = None) -> ArmChoice:
        """Pick the arm with the highest upper-confidence score."""
        pool = [a for a in (candidates or self.arms) if a in self.A_inv]
        if not pool:
            for arm in candidates or self.arms:
                self.ensure_arm(arm)
            pool = list(candidates or self.arms)

        x = self._prepare(context)
        if x is None:
            raise ValueError(
                f"context has {np.asarray(context).size} dims, expected {self.context_dim}"
            )
        scores: dict[str, float] = {}
        details: dict[str, tuple[float, float]] = {}

        rng = np.random.default_rng()
        for arm in pool:
            A_inv = self.A_inv[arm]
            theta = A_inv @ self.b[arm]
            mean = float(theta @ x)
            variance = float(x @ A_inv @ x)
            uncertainty = math.sqrt(max(variance, 0.0))

            if self.strategy == "thompson":
                # Sample from the posterior instead of adding a fixed bonus.
                score = float(rng.normal(mean, self.alpha * uncertainty))
            else:
                score = mean + self.alpha * uncertainty

            scores[arm] = score
            details[arm] = (mean, uncertainty)

        # Bootstrap: give every arm one observation before trusting estimates.
        #
        # On a cold bandit each arm's ``A`` is the same scaled identity, so
        # ``sqrt(x' A^-1 x)`` is *bit-identical* across arms and every score
        # ties exactly. ``max()`` resolves that tie by dict insertion order,
        # which here is the order models appear in model_catalog.yaml - an
        # arbitrary property of a config file deciding live routing.
        #
        # It does self-correct: once contexts vary, the pulled arm's
        # uncertainty decays and the others catch up. But "eventually, given
        # enough traffic" is not good enough for the first N requests of a
        # deployment, and it makes the policy look broken on a demo. Playing
        # each arm once first removes the arbitrary tie-break and is the
        # condition under which LinUCB's regret bound is stated.
        unpulled = [arm for arm in pool if self.pulls.get(arm, 0) == 0]
        bootstrapped = bool(self.bootstrap and unpulled)
        best = unpulled[0] if bootstrapped else max(scores, key=scores.get)

        mean, uncertainty = details[best]
        # "Explored" = something other than the point estimate decided it.
        exploited_best = max(details, key=lambda a: details[a][0])
        return ArmChoice(
            arm=best,
            score=scores[best],
            expected_reward=mean,
            uncertainty=uncertainty,
            explored=bootstrapped or best != exploited_best,
            bootstrapped=bootstrapped,
            scores=scores,
        )

    # -- learning ---------------------------------------------------------

    def update(self, arm: str, context: np.ndarray, reward: float) -> None:
        """Sherman-Morrison rank-1 update of the arm's ridge estimate."""
        self.ensure_arm(arm)
        x = self._prepare(context)
        if x is None:
            return

        A_inv = self.A_inv[arm]
        Ax = A_inv @ x
        denominator = 1.0 + float(x @ Ax)
        if denominator <= 1e-9:
            return
        self.A_inv[arm] = A_inv - np.outer(Ax, Ax) / denominator
        self.b[arm] = self.b[arm] + reward * x

        self.pulls[arm] += 1
        self.reward_sum[arm] += float(reward)
        self.updates += 1

    def stats(self) -> list[dict[str, Any]]:
        return [
            {
                "arm": arm,
                "pulls": self.pulls.get(arm, 0),
                "mean_reward": round(
                    self.reward_sum.get(arm, 0.0) / self.pulls[arm], 4
                ) if self.pulls.get(arm) else None,
                "total_reward": round(self.reward_sum.get(arm, 0.0), 4),
            }
            for arm in self.arms
        ]

    # -- persistence ------------------------------------------------------

    def save(self, path: str = DEFAULT_BANDIT_PATH) -> str:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "meta": np.asarray([json.dumps({
                "arms": self.arms,
                "context_dim": self.context_dim,
                "alpha": self.alpha,
                "ridge": self.ridge,
                "strategy": self.strategy,
                "fit_intercept": self.fit_intercept,
                "bootstrap": self.bootstrap,
                "pulls": self.pulls,
                "reward_sum": self.reward_sum,
                "updates": self.updates,
            })], dtype=object),
        }
        for arm in self.arms:
            key = _slug(arm)
            payload[f"A_{key}"] = self.A_inv[arm]
            payload[f"b_{key}"] = self.b[arm]
        np.savez_compressed(target, **payload)
        return str(target)

    @classmethod
    def load(cls, path: str = DEFAULT_BANDIT_PATH, *, arms: list[str] | None = None,
             context_dim: int | None = None) -> "LinUCBBandit":
        """Restore persisted arm state, or start fresh if it is incompatible.

        The context layout is part of the model: if the feature block or the
        projection changes, every learned weight refers to different
        quantities and reusing them is worse than starting over. When the
        caller states the ``context_dim`` it expects, a mismatch therefore
        discards the file with a warning rather than failing every request
        that touches the bandit - learned state must never be able to take
        the gateway down.

        Pass ``context_dim=None`` (the default) to adopt whatever dimension
        the file records, which is what a round-trip or an inspection tool
        wants.
        """
        target = Path(path)
        if not target.exists():
            return cls(arms or [], context_dim or 48)
        try:
            with np.load(target, allow_pickle=True) as data:
                meta = json.loads(str(np.asarray(data["meta"]).ravel()[0]))
                saved_dim = int(meta["context_dim"])
                if context_dim is not None and saved_dim != context_dim:
                    logger.warning(
                        "bandit.incompatible_state_discarded",
                        path=str(target), saved_context_dim=saved_dim,
                        expected_context_dim=context_dim,
                        hint="feature layout changed; the bandit relearns from scratch",
                    )
                    return cls(arms or [], context_dim)
                bandit = cls(
                    meta["arms"],
                    saved_dim,
                    alpha=float(meta.get("alpha", 0.35)),
                    ridge=float(meta.get("ridge", 1.0)),
                    strategy=meta.get("strategy", "linucb"),
                    fit_intercept=bool(meta.get("fit_intercept", True)),
                    bootstrap=bool(meta.get("bootstrap", True)),
                )
                for arm in bandit.arms:
                    key = _slug(arm)
                    if f"A_{key}" in data.files:
                        bandit.A_inv[arm] = np.asarray(data[f"A_{key}"], dtype=np.float32)
                        bandit.b[arm] = np.asarray(data[f"b_{key}"], dtype=np.float32)
                bandit.pulls = {k: int(v) for k, v in meta.get("pulls", {}).items()}
                bandit.reward_sum = {k: float(v) for k, v in meta.get("reward_sum", {}).items()}
                bandit.updates = int(meta.get("updates", 0))
            for arm in arms or []:
                bandit.ensure_arm(arm)
            logger.info("bandit.loaded", arms=len(bandit.arms), updates=bandit.updates)
            return bandit
        except Exception as exc:  # noqa: BLE001
            logger.warning("bandit.load_failed", error=str(exc))
            return cls(arms or [], context_dim)


def _slug(name: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in name)


def compute_reward(
    *,
    success: bool,
    cost_usd: float,
    latency_ms: float,
    quality: float | None = None,
    reference_cost_usd: float = 0.02,
    reference_latency_ms: float = 2000.0,
    w_quality: float = 1.0,
    w_cost: float = 0.5,
    w_latency: float = 0.2,
) -> float:
    """Blend quality, spend and speed into a scalar reward in ``[-1, 1]``.

    Costs and latencies are normalised against a reference (roughly a
    frontier-model call) and squashed with ``tanh`` so a single pathological
    outlier - a 60-second timeout, a runaway 100k-token prompt - cannot
    swamp thousands of ordinary observations.
    """
    if not success:
        return -1.0

    q = 1.0 if quality is None else max(-1.0, min(1.0, float(quality)))
    cost_penalty = math.tanh(max(0.0, cost_usd) / max(reference_cost_usd, 1e-9))
    latency_penalty = math.tanh(max(0.0, latency_ms) / max(reference_latency_ms, 1e-9))

    reward = w_quality * q - w_cost * cost_penalty - w_latency * latency_penalty
    return max(-1.0, min(1.0, reward))


__all__ = [
    "ArmChoice",
    "ContextProjector",
    "DEFAULT_BANDIT_PATH",
    "LinUCBBandit",
    "compute_reward",
]
