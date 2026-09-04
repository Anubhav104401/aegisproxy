"""Model catalog - the routing policy's view of the available models.

Loads ``config/model_catalog.yaml``, filters it down to the models whose
credentials are actually configured, and exposes the price/quality/latency
facts the router, the savings calculator and the dashboard all need.

Keeping this in one place means adding a provider is a YAML edit: the
router picks it up as a candidate, the LiteLLM deployment list registers
it for failover, and the dashboard shows it - with no code change.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog
import yaml

from app.config import Settings

logger = structlog.get_logger()

DEFAULT_CATALOG_PATH = "config/model_catalog.yaml"


@dataclass
class ModelSpec:
    """One deployable model."""

    id: str
    display_name: str
    provider: str
    tiers: list[str]
    input_per_1m: float = 0.0
    output_per_1m: float = 0.0
    context_window: int = 8192
    max_output: int = 4096
    quality: float = 0.5
    typical_latency_ms: float = 1500.0
    supports_tools: bool = True
    supports_vision: bool = False
    supports_streaming: bool = True
    requires: str | None = None
    available: bool = True
    # Emits reasoning tokens before any visible text. Such a model returns an
    # empty string - with a 200 status - when max_tokens is small, because the
    # budget is spent thinking. Callers must reserve headroom for it.
    reasoning: bool = False
    price_checked: str = "unverified"
    price_source: str = ""

    @property
    def price_is_verified(self) -> bool:
        """True when someone recorded a date against a real source."""
        return self.price_checked not in ("", "unverified", None)

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """Estimated USD for a call with these token counts."""
        return (
            prompt_tokens * self.input_per_1m / 1_000_000
            + completion_tokens * self.output_per_1m / 1_000_000
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "provider": self.provider,
            "tiers": self.tiers,
            "input_per_1m": self.input_per_1m,
            "output_per_1m": self.output_per_1m,
            "context_window": self.context_window,
            "quality": self.quality,
            "typical_latency_ms": self.typical_latency_ms,
            "supports_tools": self.supports_tools,
            "supports_vision": self.supports_vision,
            "reasoning": self.reasoning,
            "available": self.available,
            "provider_key": self.requires,
            "price_checked": self.price_checked,
            "price_source": self.price_source,
            "price_verified": self.price_is_verified,
        }


@dataclass
class RoutingPolicy:
    """The tunable half of the routing decision."""

    min_confidence: float = 0.62
    safety_patterns: list[re.Pattern[str]] = field(default_factory=list)
    safety_sources: list[str] = field(default_factory=list)
    baseline_model: str = "openai/gpt-4o"

    # difficulty scoring
    probability_floor: float = 0.08
    w_probability: float = 0.40
    w_category: float = 0.28
    w_length: float = 0.16
    w_reasoning: float = 0.11
    threshold_balanced: float = 0.32
    threshold_complex: float = 0.72
    category_difficulty: dict[str, float] = field(default_factory=dict)
    length_saturation_tokens: int = 3000

    # bandit reward
    w_quality: float = 1.0
    w_cost: float = 0.5
    w_latency: float = 0.2
    reference_cost_usd: float = 0.02
    reference_latency_ms: float = 2000.0

    def matches_safety(self, text: str) -> str | None:
        """Return the first safety pattern the prompt trips, if any."""
        lowered = text.lower()
        for pattern, source in zip(self.safety_patterns, self.safety_sources):
            if pattern.search(lowered):
                return source
        return None

    def difficulty(
        self,
        *,
        p_complex: float,
        category: str,
        token_count: int,
        reasoning_markers: float = 0.0,
    ) -> tuple[float, dict[str, float]]:
        """Blend the router's signals into one score in ``[0, 1]``.

        ``P(complex)`` is an **anchor**, not a linear term.  A well-fitted
        binary classifier on separable data outputs values pinned near 0 or
        1, so using it linearly just reproduces the binary split and the
        middle tier never fires.  Instead the probability sets the floor -
        a "simple" verdict starts near zero, a "complex" verdict starts in
        the balanced band - and the category prior, prompt length and
        reasoning-marker density decide whether it climbs into ``complex``.

        Returns the score and its per-term contributions, so the dashboard
        can show exactly which signal pushed a prompt over a threshold.
        """
        import math

        category_term = self.category_difficulty.get(category, 0.5)
        length_term = min(
            1.0, math.log1p(max(0, token_count)) / math.log1p(max(1, self.length_saturation_tokens))
        )
        # Three or more reasoning markers is already a strong signal; more
        # than that says nothing extra, so the term saturates there.
        reasoning_term = min(1.0, reasoning_markers / 3.0)

        terms = {
            "probability": self.probability_floor
            + self.w_probability * max(0.0, min(1.0, p_complex)),
            "category": self.w_category * category_term,
            "length": self.w_length * length_term,
            "reasoning": self.w_reasoning * reasoning_term,
        }
        score = max(0.0, min(1.0, sum(terms.values())))
        return score, {k: round(v, 4) for k, v in terms.items()}

    def tier_for(self, difficulty: float) -> str:
        if difficulty >= self.threshold_complex:
            return "complex"
        if difficulty >= self.threshold_balanced:
            return "balanced"
        return "simple"


class ModelCatalog:
    """Parsed, credential-filtered view of ``model_catalog.yaml``."""

    def __init__(self, path: str = DEFAULT_CATALOG_PATH, settings: Settings | None = None) -> None:
        self.path = path
        self.tiers: list[str] = ["simple", "balanced", "complex"]
        self.models: dict[str, ModelSpec] = {}
        self.policy = RoutingPolicy()
        self.load(settings)

    # -- loading ----------------------------------------------------------

    def load(self, settings: Settings | None = None) -> None:
        raw: dict[str, Any] = {}
        target = Path(self.path)
        if target.exists():
            raw = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        else:
            logger.warning("catalog.not_found", path=self.path)

        self.tiers = raw.get("tiers") or self.tiers

        models: dict[str, ModelSpec] = {}
        for entry in raw.get("models", []):
            try:
                spec = ModelSpec(
                    id=entry["id"],
                    display_name=entry.get("display_name", entry["id"]),
                    provider=entry.get("provider", entry["id"].split("/")[0]),
                    tiers=list(entry.get("tiers", ["balanced"])),
                    input_per_1m=float(entry.get("input_per_1m", 0.0)),
                    output_per_1m=float(entry.get("output_per_1m", 0.0)),
                    context_window=int(entry.get("context_window", 8192)),
                    max_output=int(entry.get("max_output", 4096)),
                    quality=float(entry.get("quality", 0.5)),
                    typical_latency_ms=float(entry.get("typical_latency_ms", 1500)),
                    supports_tools=bool(entry.get("supports_tools", True)),
                    supports_vision=bool(entry.get("supports_vision", False)),
                    supports_streaming=bool(entry.get("supports_streaming", True)),
                    reasoning=bool(entry.get("reasoning", False)),
                    requires=entry.get("requires"),
                    price_checked=str(entry.get("price_checked", "unverified")),
                    price_source=str(entry.get("price_source", "")),
                )
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("catalog.bad_entry", entry=entry, error=str(exc))
                continue
            spec.available = self._is_available(spec, settings)
            models[spec.id] = spec
        self.models = models

        policy_raw = raw.get("policy") or {}
        reward = policy_raw.get("reward") or {}
        patterns, sources = [], []
        for source in policy_raw.get("safety_escalation_patterns", []):
            try:
                patterns.append(re.compile(source, re.IGNORECASE))
                sources.append(source)
            except re.error as exc:
                logger.warning("catalog.bad_safety_pattern", pattern=source, error=str(exc))

        weights = policy_raw.get("difficulty_weights") or {}
        thresholds = policy_raw.get("tier_thresholds") or {}

        self.policy = RoutingPolicy(
            min_confidence=float(policy_raw.get("min_confidence", 0.62)),
            safety_patterns=patterns,
            safety_sources=sources,
            baseline_model=policy_raw.get("baseline_model", "openai/gpt-4o"),
            probability_floor=float(policy_raw.get("probability_floor", 0.08)),
            w_probability=float(weights.get("probability", 0.40)),
            w_category=float(weights.get("category", 0.28)),
            w_length=float(weights.get("length", 0.16)),
            w_reasoning=float(weights.get("reasoning", 0.11)),
            threshold_balanced=float(thresholds.get("balanced", 0.32)),
            threshold_complex=float(thresholds.get("complex", 0.72)),
            category_difficulty={
                str(k): float(v) for k, v in (policy_raw.get("category_difficulty") or {}).items()
            },
            length_saturation_tokens=int(policy_raw.get("length_saturation_tokens", 3000)),
            w_quality=float(reward.get("w_quality", 1.0)),
            w_cost=float(reward.get("w_cost", 0.5)),
            w_latency=float(reward.get("w_latency", 0.2)),
            reference_cost_usd=float(reward.get("reference_cost_usd", 0.02)),
            reference_latency_ms=float(reward.get("reference_latency_ms", 2000)),
        )

        unverified = [
            m.id for m in self.models.values() if m.available and not m.price_is_verified
        ]
        logger.info(
            "catalog.loaded",
            models=len(self.models),
            available=sum(1 for m in self.models.values() if m.available),
            unverified_prices=unverified,
        )
        if unverified:
            # Worth a warning, not just an info line: an unverified price
            # silently skews every cost and savings number downstream.
            logger.warning(
                "catalog.unverified_pricing",
                models=unverified,
                hint="set price_checked/price_source in config/model_catalog.yaml",
            )

    @staticmethod
    def _is_available(spec: ModelSpec, settings: Settings | None) -> bool:
        """A model is available only if the credential it names is set."""
        if settings is None or not spec.requires:
            return True
        if spec.requires == "ollama_enabled":
            # Local models opt in explicitly, so a default Ollama URL that
            # nobody is running does not silently become a routing target.
            return settings.ollama_base_url not in ("", "http://localhost:11434")
        return bool(getattr(settings, spec.requires, "") or "")

    # -- queries ----------------------------------------------------------

    def get(self, model_id: str) -> ModelSpec | None:
        return self.models.get(model_id)

    def available_models(self) -> list[ModelSpec]:
        return [m for m in self.models.values() if m.available]

    def candidates(
        self,
        tier: str,
        *,
        allowed: list[str] | None = None,
        blocked: set[str] | None = None,
        needs_tools: bool = False,
        needs_vision: bool = False,
        min_context: int = 0,
    ) -> list[ModelSpec]:
        """Every model that may serve a request at this tier."""
        out = []
        for spec in self.models.values():
            if not spec.available or tier not in spec.tiers:
                continue
            if allowed and spec.id not in allowed:
                continue
            if blocked and spec.provider in blocked:
                continue
            if needs_tools and not spec.supports_tools:
                continue
            if needs_vision and not spec.supports_vision:
                continue
            if min_context and spec.context_window < min_context:
                continue
            out.append(spec)
        return out

    def fallback_chain(self, model_id: str) -> list[str]:
        """Same-tier alternatives from other providers, best quality first.

        Cross-provider by construction: a fallback that shares the primary's
        provider is useless during exactly the outage it exists for.
        """
        spec = self.get(model_id)
        if spec is None:
            return []
        alternatives = [
            m for m in self.models.values()
            if m.available
            and m.id != model_id
            and m.provider != spec.provider
            and set(m.tiers) & set(spec.tiers)
        ]
        alternatives.sort(key=lambda m: -m.quality)
        return [m.id for m in alternatives[:3]]

    def baseline_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        """What this call would have cost on the no-routing baseline model."""
        spec = self.get(self.policy.baseline_model)
        if spec is None:
            # Conservative stand-in matching the documented gpt-4o list price.
            return prompt_tokens * 5.0 / 1e6 + completion_tokens * 15.0 / 1e6
        return spec.cost(prompt_tokens, completion_tokens)

    def score(self, spec: ModelSpec, *, expected_output_tokens: int = 400,
              expected_prompt_tokens: int = 500) -> float:
        """Deterministic value score, same shape as the bandit's reward.

        Using one functional form for both means turning the bandit off
        changes *who decides*, not *what "good" means* - so an operator can
        disable exploration without the routing behaviour lurching.
        """
        policy = self.policy
        cost = spec.cost(expected_prompt_tokens, expected_output_tokens)
        cost_penalty = min(1.0, cost / max(policy.reference_cost_usd, 1e-9))
        latency_penalty = min(1.0, spec.typical_latency_ms / max(policy.reference_latency_ms, 1e-9))
        return (
            policy.w_quality * spec.quality
            - policy.w_cost * cost_penalty
            - policy.w_latency * latency_penalty
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "tiers": self.tiers,
            "models": [m.to_dict() for m in self.models.values()],
            "available_count": sum(1 for m in self.models.values() if m.available),
            "unverified_price_count": sum(
                1 for m in self.models.values() if m.available and not m.price_is_verified
            ),
            "policy": {
                "min_confidence": self.policy.min_confidence,
                "baseline_model": self.policy.baseline_model,
                "category_difficulty": self.policy.category_difficulty,
                "tier_thresholds": {
                    "balanced": self.policy.threshold_balanced,
                    "complex": self.policy.threshold_complex,
                },
                "difficulty_weights": {
                    "probability_floor": self.policy.probability_floor,
                    "probability": self.policy.w_probability,
                    "category": self.policy.w_category,
                    "length": self.policy.w_length,
                    "reasoning": self.policy.w_reasoning,
                },
                "safety_patterns": self.policy.safety_sources,
                "reward": {
                    "w_quality": self.policy.w_quality,
                    "w_cost": self.policy.w_cost,
                    "w_latency": self.policy.w_latency,
                },
            },
        }


__all__ = ["DEFAULT_CATALOG_PATH", "ModelCatalog", "ModelSpec", "RoutingPolicy"]
