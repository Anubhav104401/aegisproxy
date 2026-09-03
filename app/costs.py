"""Token cost estimation.

Two sources, in priority order:

1. **The model catalog** (``config/model_catalog.yaml``) once it has been
   registered at startup - one place to edit prices, shared with the router.
2. **The static table below** - a fallback so this module keeps working
   for tests, offline tooling, and any model the catalog does not list.

These are *estimates*, used for pre-flight projections and the savings
baseline.  Realised spend comes from ``litellm.completion_cost()`` in the
success callback, which reflects what the provider actually charged.

Rates are USD per 1M tokens, verified against provider pricing pages on
2026-09-03.  They are a *fallback*: the catalog is authoritative and
carries per-model `price_checked` provenance.  Operators should still
verify against their own agreements - enterprise and regional rates
differ from public list prices.
"""

from __future__ import annotations

from typing import Any

# per 1M tokens: (input, output)
PRICE_TABLE_PER_1M: dict[str, tuple[float, float]] = {
    # -- Anthropic --
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-fable-5-1": (10.00, 50.00),
    "claude-3-5-sonnet-20241022": (3.00, 15.00),
    "claude-3-haiku-20240307": (0.25, 1.25),
    # -- OpenAI --
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-3.5-turbo": (0.50, 1.50),
    # -- Google --
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    # -- Groq / Mistral --
    "llama-3.3-70b-versatile": (0.59, 0.79),
    "llama3-70b-8192": (0.59, 0.79),
    "llama3-8b-8192": (0.05, 0.08),
    "mistral-large-latest": (0.50, 1.50),
}

# Used when a model is unknown. Deliberately at the top of the range: an
# unpriced model must never be mistaken for a cheap one in a budget check,
# because that is the direction that lets spend escape a cap.
DEFAULT_PER_1M: tuple[float, float] = (5.00, 25.00)

# Legacy per-token shape, kept because tests and older code import it.
COST_TABLE: dict[str, dict[str, float]] = {
    model: {"prompt": rates[0] / 1e6, "completion": rates[1] / 1e6}
    for model, rates in PRICE_TABLE_PER_1M.items()
}
DEFAULT_COST = {"prompt": DEFAULT_PER_1M[0] / 1e6, "completion": DEFAULT_PER_1M[1] / 1e6}

_catalog: Any = None


def set_catalog(catalog: Any) -> None:
    """Register the loaded model catalog as the primary price source."""
    global _catalog  # noqa: PLW0603
    _catalog = catalog


def _strip_provider(model: str) -> str:
    return model.split("/")[-1] if "/" in model else model


def get_rates(model: str) -> tuple[float, float]:
    """Return ``(input_per_1m, output_per_1m)`` for a model name.

    Accepts both bare (``gpt-4o``) and LiteLLM-prefixed
    (``openai/gpt-4o``) forms.
    """
    if not model:
        return DEFAULT_PER_1M

    if _catalog is not None:
        spec = _catalog.get(model)
        if spec is None:
            for candidate in _catalog.models.values():
                if _strip_provider(candidate.id) == _strip_provider(model):
                    spec = candidate
                    break
        if spec is not None:
            return spec.input_per_1m, spec.output_per_1m

    bare = _strip_provider(model)
    if bare in PRICE_TABLE_PER_1M:
        return PRICE_TABLE_PER_1M[bare]

    # Prefix match handles dated snapshots (e.g. gpt-4o-2024-11-20).
    for known, rates in PRICE_TABLE_PER_1M.items():
        if bare.startswith(known):
            return rates
    return DEFAULT_PER_1M


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimated USD cost of a single call."""
    input_rate, output_rate = get_rates(model)
    return round(
        (prompt_tokens or 0) * input_rate / 1e6 + (completion_tokens or 0) * output_rate / 1e6,
        8,
    )


def baseline_cost(prompt_tokens: int, completion_tokens: int,
                  baseline_model: str = "gpt-4o") -> float:
    """What the same call would have cost with no routing and no cache."""
    return estimate_cost(baseline_model, prompt_tokens, completion_tokens)


__all__ = [
    "COST_TABLE",
    "DEFAULT_COST",
    "DEFAULT_PER_1M",
    "PRICE_TABLE_PER_1M",
    "baseline_cost",
    "estimate_cost",
    "get_rates",
    "set_catalog",
]
