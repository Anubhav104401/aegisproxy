"""The intelligent router - AegisProxy's model-selection brain.

Supersedes the keyword rules in :mod:`app.router`, which stay in the
codebase as the cold-start and disagreement-tiebreak policy.

Decision pipeline
-----------------
1. **Override** - an ``X-AegisProxy-Model-Override`` header short-circuits
   everything.  Operators keep the last word.
2. **Classify** - the calibrated ML head predicts complexity tier and task
   category from the prompt embedding plus 32 structural features
   (:mod:`app.ml.classifier`).
3. **Score difficulty** - the classifier is binary because the labelled
   data is, but the catalog has three tiers.  So P(complex) is blended
   with a per-category prior, prompt length and reasoning-marker density
   into one score in ``[0, 1]``, cut at the policy's thresholds.  That is
   what makes the middle tier real: a confident "complex" verdict on a
   short single-constraint coding question lands on ``balanced``, while
   the same verdict on a long multi-part analysis goes to ``complex``.
4. **Gate on confidence** - below the policy's ``min_confidence`` the ML
   decision is not trusted alone.  The rule engine is consulted; if the
   two disagree the request escalates to the safer (more capable) tier.
   This is a deliberate asymmetry: under-routing a hard prompt produces a
   bad answer the user sees, while over-routing costs a fraction of a cent.
5. **Escalate on safety** - regex classes (security, medical, legal,
   financial, incident) always get the top tier regardless of how short
   the prompt looks.
6. **Pick a model** - candidates come from the catalog, filtered by
   available credentials, tenant allow-lists, circuit-breaker state and
   capability needs (tools/vision/context).  A LinUCB contextual bandit
   chooses among them and keeps learning from realised cost, latency and
   feedback; with the bandit off, the same reward function is evaluated
   deterministically.

Every decision is fully explainable: the returned object carries the
probabilities, the nearest labelled training prompts, the structural
features that moved the logit, and the bandit's per-arm scores.  The
dashboard renders exactly that.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import structlog

from app import storage
from app.catalog import ModelCatalog, ModelSpec
from app.config import Settings
from app.ml.bandit import (
    DEFAULT_BANDIT_PATH,
    ContextProjector,
    LinUCBBandit,
    compute_reward,
)
from app.ml.classifier import DEFAULT_MODEL_PATH, PromptClassifier, flatten_messages
from app.ml.features import FEATURE_NAMES, N_STRUCTURAL, structural_features
from app.router import ModelRouter, RoutingDecision, Tier

logger = structlog.get_logger()

# Tier ordering used by every escalate/de-escalate comparison.
TIER_ORDER = ("simple", "balanced", "complex")


def _tier_index(tier: str) -> int:
    try:
        return TIER_ORDER.index(tier)
    except ValueError:
        return len(TIER_ORDER) - 1


def _max_tier(*tiers: str) -> str:
    return TIER_ORDER[max(_tier_index(t) for t in tiers)]


@dataclass
class SmartRoutingDecision(RoutingDecision):
    """A :class:`~app.router.RoutingDecision` plus the full rationale.

    Subclasses the original so existing call sites - which read ``tier``,
    ``model_selected`` and ``reason`` - keep working untouched.
    """

    resolved_tier: str = "simple"
    category: str = "unknown"
    confidence: float = 0.0
    source: str = "rules"
    escalated: bool = False
    escalation_reason: str | None = None
    decision_latency_ms: float = 0.0
    candidates: list[str] = field(default_factory=list)
    explanation: dict[str, Any] = field(default_factory=dict)
    estimated_cost_usd: float = 0.0
    baseline_cost_usd: float = 0.0
    embedding: Any = None
    context_vector: Any = None
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.resolved_tier,
            "legacy_tier": self.tier.value,
            "category": self.category,
            "model_requested": self.model_requested,
            "model_selected": self.model_selected,
            "confidence": round(self.confidence, 4),
            "source": self.source,
            "reason": self.reason,
            "escalated": self.escalated,
            "escalation_reason": self.escalation_reason,
            "token_count": self.token_count,
            "override": self.override,
            "decision_latency_ms": round(self.decision_latency_ms, 3),
            "candidates": self.candidates,
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
            "baseline_cost_usd": round(self.baseline_cost_usd, 6),
            "explanation": self.explanation,
        }


class IntelligentRouter:
    """ML-driven model router with online adaptation."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: Any = None,
        catalog: ModelCatalog | None = None,
        rules_path: str = "config/routing_rules.yaml",
        model_path: str = DEFAULT_MODEL_PATH,
        bandit_path: str = DEFAULT_BANDIT_PATH,
        circuit_breaker: Any = None,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.circuit_breaker = circuit_breaker
        self.model_path = model_path
        self.bandit_path = bandit_path

        self.catalog = catalog or ModelCatalog(settings=settings)
        self.classifier = PromptClassifier.load(model_path)

        # The keyword router is the fallback policy, not dead code: it
        # covers cold start (no artifact yet) and breaks ties when the ML
        # head is unsure.
        self.rules = ModelRouter(
            config_path=rules_path,
            preferred_provider=settings.preferred_provider,
            test_mode=settings.test_mode,
            simple_model=settings.simple_model,
            complex_model=settings.complex_model,
        )

        arms = [m.id for m in self.catalog.available_models()]
        # The bandit appends its own intercept, so the context is just the
        # projected embedding plus the structural block.
        context_dim = 16 + N_STRUCTURAL
        self.projector = ContextProjector(
            self.classifier.embed_dim, output_dim=16, structural_dim=N_STRUCTURAL
        )
        self.bandit = LinUCBBandit.load(bandit_path, arms=arms, context_dim=context_dim)
        self.bandit.alpha = settings.router_bandit_alpha

        self._pending: dict[str, tuple[str, np.ndarray]] = {}
        self._pending_lock = threading.Lock()
        self._updates_since_save = 0
        self.warm_start_report: dict[str, Any] = {}

        # A cold bandit explores from scratch, so the first few hundred
        # requests after every deploy are spent re-learning what the previous
        # process already knew. The observations are on disk - replay them.
        if settings.router_bandit_warm_start and self.bandit.updates == 0:
            self._warm_start(set(arms))

        logger.info(
            "intelligent_router.ready",
            ml_ready=self.classifier.is_ready,
            model_version=self.classifier.version,
            arms=len(arms),
            bandit_enabled=settings.router_bandit_enabled,
            min_confidence=self.catalog.policy.min_confidence,
        )

    # =====================================================================
    #  Routing
    # =====================================================================

    def route(
        self,
        model_requested: str,
        messages: list[dict],
        *,
        override_model: str | None = None,
        embedding: np.ndarray | None = None,
        tenant: dict[str, Any] | None = None,
        request_id: str | None = None,
        needs_tools: bool = False,
        needs_vision: bool = False,
    ) -> SmartRoutingDecision:
        """Choose a model for this request and explain the choice."""
        started = time.perf_counter()
        text = flatten_messages(messages)
        token_count = self._count_tokens(text, model_requested)

        # -- 1. operator override ----------------------------------------
        if override_model:
            return self._finish(
                SmartRoutingDecision(
                    tier=Tier.COMPLEX,
                    model_requested=model_requested,
                    model_selected=override_model,
                    reason="header_override",
                    token_count=token_count,
                    override=True,
                    resolved_tier="complex",
                    source="override",
                    confidence=1.0,
                    request_id=request_id,
                ),
                started,
            )

        # -- 2. classify --------------------------------------------------
        prediction = None
        if self.settings.router_ml_enabled and self.classifier.is_ready:
            if embedding is None and self.embedder is not None:
                try:
                    embedding = self.embedder.embed(text)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("router.embed_failed", error=str(exc))
            if embedding is not None:
                prediction = self.classifier.predict(
                    text, embedding, messages,
                    min_confidence=self.catalog.policy.min_confidence,
                )

        rule_decision = self.rules.route(model_requested, messages)
        rule_tier = rule_decision.tier.value

        if prediction is None:
            # Cold start: no artifact, ML disabled, or embedding unavailable.
            decision = self._decide(
                model_requested=model_requested,
                text=text,
                token_count=token_count,
                tier=rule_tier,
                category="unknown",
                confidence=0.5,
                source="rules",
                reason=f"rules:{rule_decision.reason}",
                embedding=embedding,
                structural=structural_features(text, messages),
                tenant=tenant,
                request_id=request_id,
                needs_tools=needs_tools,
                needs_vision=needs_vision,
                explanation={"fallback": "ml_unavailable", "rule_reason": rule_decision.reason},
            )
            return self._finish(decision, started)

        # -- 3. difficulty score -> tier ---------------------------------
        policy = self.catalog.policy
        p_complex = prediction.tier_probabilities.get("complex", 0.0)
        reasoning_markers = self._reasoning_markers(prediction.features)

        difficulty, terms = policy.difficulty(
            p_complex=p_complex,
            category=prediction.category,
            token_count=token_count,
            reasoning_markers=reasoning_markers,
        )
        tier = policy.tier_for(difficulty)
        source = "ml"
        reason = f"ml:{prediction.tier}@{prediction.tier_confidence:.2f}->difficulty:{difficulty:.2f}"
        escalated = False
        escalation_reason: str | None = None

        # -- 4. confidence gate ------------------------------------------
        if prediction.tier_confidence < policy.min_confidence:
            source = "ml+rules"
            if rule_tier != prediction.tier:
                # Disagreement under low confidence: take the safer option.
                # Under-routing a hard prompt shows up in the answer the user
                # reads; over-routing costs a fraction of a cent.
                tier = _max_tier(tier, rule_tier)
                escalated = True
                escalation_reason = (
                    f"low_confidence({prediction.tier_confidence:.2f})"
                    f"_disagreement(ml={prediction.tier},rules={rule_tier})"
                )
            reason += f"+low_confidence->rules:{rule_tier}"

        # -- 5. safety escalation ----------------------------------------
        safety_hit = policy.matches_safety(text)
        if safety_hit and tier != "complex":
            tier = "complex"
            escalated = True
            escalation_reason = f"safety_pattern:{safety_hit}"
            reason += "+safety_escalation"

        # Very long contexts are complex by construction, whatever the words say.
        if token_count >= self.settings.router_long_context_tokens and tier == "simple":
            tier = "balanced"
            reason += f"+long_context:{token_count}"

        decision = self._decide(
            model_requested=model_requested,
            text=text,
            token_count=token_count,
            tier=tier,
            category=prediction.category,
            confidence=prediction.tier_confidence,
            source=source,
            reason=reason,
            embedding=prediction.embedding,
            structural=prediction.features,
            tenant=tenant,
            request_id=request_id,
            needs_tools=needs_tools,
            needs_vision=needs_vision,
            escalated=escalated,
            escalation_reason=escalation_reason,
            explanation={
                "prediction": prediction.to_dict(),
                "difficulty": {
                    "score": round(difficulty, 4),
                    "terms": terms,
                    "thresholds": {
                        "balanced": policy.threshold_balanced,
                        "complex": policy.threshold_complex,
                    },
                    "reasoning_markers": reasoning_markers,
                },
                "rule_tier": rule_tier,
                "rule_reason": rule_decision.reason,
            },
        )
        return self._finish(decision, started)

    def _reasoning_markers(self, features: np.ndarray | None) -> float:
        """Read the raw reasoning-marker count out of the structural block."""
        if features is None:
            return 0.0
        try:
            return float(features[FEATURE_NAMES.index("reasoning_marker_hits")])
        except (ValueError, IndexError):
            return 0.0

    # -- model selection --------------------------------------------------

    def _decide(
        self,
        *,
        model_requested: str,
        text: str,
        token_count: int,
        tier: str,
        category: str,
        confidence: float,
        source: str,
        reason: str,
        embedding: np.ndarray | None,
        structural: np.ndarray | None,
        tenant: dict[str, Any] | None,
        request_id: str | None,
        needs_tools: bool,
        needs_vision: bool,
        escalated: bool = False,
        escalation_reason: str | None = None,
        explanation: dict[str, Any] | None = None,
    ) -> SmartRoutingDecision:
        explanation = dict(explanation or {})

        allowed = self._tenant_allowlist(tenant)
        blocked = self.circuit_breaker.open_providers() if self.circuit_breaker else set()

        candidates = self.catalog.candidates(
            tier,
            allowed=allowed,
            blocked=blocked,
            needs_tools=needs_tools,
            needs_vision=needs_vision,
            min_context=token_count + 1024,
        )
        # Widen the search rather than fail: first ignore the breaker (a
        # degraded provider still beats no answer), then drop the tier
        # constraint entirely.
        if not candidates and blocked:
            candidates = self.catalog.candidates(
                tier, allowed=allowed, needs_tools=needs_tools, needs_vision=needs_vision
            )
            explanation["breaker_ignored"] = sorted(blocked)
        if not candidates:
            for alternative in reversed(TIER_ORDER):
                candidates = self.catalog.candidates(
                    alternative, allowed=allowed, needs_tools=needs_tools
                )
                if candidates:
                    explanation["tier_relaxed_from"] = tier
                    tier = alternative
                    break

        if not candidates:
            # Nothing configured at all - honour whatever the caller asked
            # for and let the upstream error speak for itself.
            fallback_model = self._legacy_model(tier, model_requested)
            return SmartRoutingDecision(
                tier=Tier.COMPLEX if tier == "complex" else Tier.SIMPLE,
                model_requested=model_requested,
                model_selected=fallback_model,
                reason=reason + "+no_candidates",
                token_count=token_count,
                resolved_tier=tier,
                category=category,
                confidence=confidence,
                source=source,
                escalated=escalated,
                escalation_reason=escalation_reason,
                explanation={**explanation, "warning": "no_available_models"},
                request_id=request_id,
                embedding=embedding,
            )

        expected_output = self._expected_output_tokens(tier)
        context_vector: np.ndarray | None = None
        chosen: ModelSpec

        use_bandit = (
            self.settings.router_bandit_enabled
            and embedding is not None
            and structural is not None
            and len(candidates) > 1
        )

        if use_bandit:
            try:
                context_vector = self.projector(embedding, structural)
                choice = self.bandit.select(context_vector, [c.id for c in candidates])
                chosen = next((c for c in candidates if c.id == choice.arm), candidates[0])
                source = f"{source}+bandit"
                explanation["bandit"] = choice.to_dict()
                if choice.explored:
                    reason += "+explore"
            except Exception as exc:  # noqa: BLE001 - the bandit is an
                # optimisation, never a hard dependency: a bad context or
                # stale learned state must degrade to the deterministic
                # policy, not fail the request.
                logger.warning("router.bandit_unavailable", error=str(exc))
                use_bandit = False
                context_vector = None
                explanation["bandit_error"] = str(exc)

        if not use_bandit:
            scored = sorted(
                candidates,
                key=lambda spec: -self.catalog.score(
                    spec,
                    expected_output_tokens=expected_output,
                    expected_prompt_tokens=max(token_count, 1),
                ),
            )
            chosen = scored[0]
            explanation["scores"] = {
                spec.id: round(
                    self.catalog.score(
                        spec,
                        expected_output_tokens=expected_output,
                        expected_prompt_tokens=max(token_count, 1),
                    ),
                    4,
                )
                for spec in scored
            }

        # TEST_MODE pins everything to the cheapest available model so a
        # smoke test can never bill a frontier request.
        if self.settings.test_mode:
            cheapest = min(candidates, key=lambda s: s.input_per_1m + s.output_per_1m)
            chosen = cheapest
            reason = f"test_mode:{reason}"
            source = "test_mode"

        estimated = chosen.cost(token_count, expected_output)
        baseline = self.catalog.baseline_cost(token_count, expected_output)

        decision = SmartRoutingDecision(
            tier=Tier.COMPLEX if tier in ("complex", "balanced") else Tier.SIMPLE,
            model_requested=model_requested,
            model_selected=chosen.id,
            reason=reason,
            token_count=token_count,
            resolved_tier=tier,
            category=category,
            confidence=confidence,
            source=source,
            escalated=escalated,
            escalation_reason=escalation_reason,
            candidates=[c.id for c in candidates],
            explanation=explanation,
            estimated_cost_usd=estimated,
            baseline_cost_usd=baseline,
            embedding=embedding,
            context_vector=context_vector,
            request_id=request_id,
        )

        if request_id and context_vector is not None:
            with self._pending_lock:
                self._pending[request_id] = (chosen.id, context_vector)
                # Bound the map so an abandoned request cannot leak memory.
                if len(self._pending) > 4096:
                    for key in list(self._pending)[:1024]:
                        self._pending.pop(key, None)

        return decision

    def _finish(self, decision: SmartRoutingDecision, started: float) -> SmartRoutingDecision:
        decision.decision_latency_ms = (time.perf_counter() - started) * 1000
        if self.settings.router_log_decisions and decision.request_id:
            storage.record_router_event({
                "request_id": decision.request_id,
                "arm": decision.model_selected,
                "tier": decision.resolved_tier,
                "category": decision.category,
                "source": decision.source,
                "confidence": decision.confidence,
                "features": (
                    decision.context_vector.tolist()
                    if decision.context_vector is not None else None
                ),
            })
        logger.info(
            "router.decision",
            tier=decision.resolved_tier,
            category=decision.category,
            model=decision.model_selected,
            source=decision.source,
            confidence=round(decision.confidence, 3),
            latency_ms=round(decision.decision_latency_ms, 2),
        )
        return decision

    # =====================================================================
    #  Online learning
    # =====================================================================

    def observe(
        self,
        request_id: str,
        *,
        success: bool,
        cost_usd: float,
        latency_ms: float,
        quality: float | None = None,
    ) -> float | None:
        """Feed a realised outcome back into the bandit.

        Called once the upstream response (or failure) is known, and again
        later if a human leaves feedback - the second call refines the same
        arm with a better quality signal.
        """
        with self._pending_lock:
            entry = self._pending.pop(request_id, None)
        if entry is None:
            return None

        arm, context = entry
        policy = self.catalog.policy
        reward = compute_reward(
            success=success,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            quality=quality,
            reference_cost_usd=policy.reference_cost_usd,
            reference_latency_ms=policy.reference_latency_ms,
            w_quality=policy.w_quality,
            w_cost=policy.w_cost,
            w_latency=policy.w_latency,
        )
        self.bandit.update(arm, context, reward)
        storage.settle_router_event(
            request_id, reward, cost_usd=cost_usd, latency_ms=latency_ms, quality=quality
        )

        self._updates_since_save += 1
        if self._updates_since_save >= self.settings.router_bandit_save_every:
            self._updates_since_save = 0
            try:
                self.bandit.save(self.bandit_path)
            except Exception as exc:  # noqa: BLE001
                logger.warning("router.bandit_save_failed", error=str(exc))
        return reward

    def apply_feedback(self, request_id: str, score: float) -> None:
        """Re-weight an arm after a thumbs-up/down on an already-served request."""
        record = storage.get_history_record(request_id)
        if not record:
            return
        arm = record.get("model_used")
        if not arm:
            return
        # The context vector is gone by now, so nudge the arm with an
        # all-zero context: with the bandit's intercept appended this moves
        # only that intercept, which is exactly what a context-free signal
        # can honestly teach.
        context = np.zeros(self.bandit.context_dim, dtype=np.float32)
        self.bandit.update(arm, context, max(-1.0, min(1.0, float(score))))

    def _warm_start(self, arms: set[str]) -> None:
        """Rebuild bandit state from recorded history. Never fatal."""
        try:
            from app.ml.replay import warm_start

            self.warm_start_report = warm_start(
                self.bandit, self.catalog.policy, available_arms=arms
            )
        except Exception as exc:  # noqa: BLE001 - a failed replay just means
            # a cold bandit, which is the state we were already in.
            logger.warning("router.warm_start_failed", error=str(exc))
            self.warm_start_report = {"error": str(exc), "total_observations": 0}

    def reload(self) -> dict[str, Any]:
        """Hot-reload the catalog and any newly trained model artifact."""
        self.catalog.load(self.settings)
        self.classifier = PromptClassifier.load(self.model_path)
        for spec in self.catalog.available_models():
            self.bandit.ensure_arm(spec.id)
        logger.info("router.reloaded", ml_ready=self.classifier.is_ready,
                    version=self.classifier.version)
        return self.info()

    # =====================================================================
    #  Introspection
    # =====================================================================

    def info(self) -> dict[str, Any]:
        return {
            "ml": self.classifier.info(),
            "ml_enabled": self.settings.router_ml_enabled,
            "bandit": {
                "enabled": self.settings.router_bandit_enabled,
                "warm_start": {
                    "enabled": self.settings.router_bandit_warm_start,
                    "observations_replayed": self.warm_start_report.get(
                        "total_observations", 0
                    ),
                },
                "strategy": self.bandit.strategy,
                "alpha": self.bandit.alpha,
                "updates": self.bandit.updates,
                "context_dim": self.bandit.context_dim,
                "arms": self.bandit.stats(),
            },
            "catalog": self.catalog.to_dict(),
            "rules_fallback": True,
            "pending_observations": len(self._pending),
        }

    def explain(self, prompt: str) -> dict[str, Any]:
        """Dry-run the router on a prompt without calling any provider."""
        messages = [{"role": "user", "content": prompt}]
        decision = self.route("auto", messages)
        return decision.to_dict()

    # =====================================================================
    #  Helpers
    # =====================================================================

    def _count_tokens(self, text: str, model: str) -> int:
        try:
            return self.rules.count_tokens(text, model)
        except Exception:  # noqa: BLE001 - tiktoken can miss unknown encodings
            return max(1, len(text) // 4)

    def _expected_output_tokens(self, tier: str) -> int:
        """Rough completion length per tier, for pre-flight cost estimates."""
        return {"simple": 180, "balanced": 450, "complex": 900}.get(tier, 400)

    def _tenant_allowlist(self, tenant: dict[str, Any] | None) -> list[str] | None:
        if not tenant:
            return None
        raw = tenant.get("allowed_models")
        if not raw:
            return None
        if isinstance(raw, str):
            import json

            try:
                raw = json.loads(raw)
            except ValueError:
                return None
        return list(raw) if raw else None

    def _legacy_model(self, tier: str, model_requested: str) -> str:
        """Last-resort model name when the catalog yields nothing."""
        if tier == "simple":
            return self.settings.simple_model
        return self.settings.complex_model or model_requested


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._/-]")


def sanitize_model_name(name: str) -> str:
    """Strip anything that could not be a legitimate model identifier."""
    return _SAFE_NAME.sub("", name)[:128]


__all__ = ["IntelligentRouter", "SmartRoutingDecision", "TIER_ORDER", "sanitize_model_name"]
