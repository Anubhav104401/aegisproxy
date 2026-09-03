"""Governance: rate limits, spend budgets and provider circuit breaking.

These are the three controls that separate "a proxy that works" from "a
proxy you can put in front of a paying customer":

* **Rate limiting** - a Redis token bucket (atomic via Lua, so N replicas
  share one budget) with an in-process fallback for single-node dev.
* **Budget guard** - per-tenant daily/monthly spend caps read from the
  history DB, with a soft warning band before the hard stop.
* **Circuit breaker** - per-provider failure tracking so a provider having
  a bad afternoon is skipped at *routing* time instead of being retried
  into a timeout on every request.

All three degrade open: if Redis is unreachable or the DB is slow, traffic
flows rather than failing closed on an infrastructure hiccup. That is the
right default for a proxy sitting in a request path - the alternative
turns a cache outage into a total outage.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import structlog

from app import storage
from app.config import Settings

logger = structlog.get_logger()


# =========================================================================
#  Rate limiting
# =========================================================================

# Atomic token bucket. Returned as (allowed, tokens_remaining, retry_after).
_BUCKET_LUA = """
local key      = KEYS[1]
local rate     = tonumber(ARGV[1])   -- tokens per second
local capacity = tonumber(ARGV[2])
local now      = tonumber(ARGV[3])
local cost     = tonumber(ARGV[4])

local bucket = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(bucket[1])
local ts     = tonumber(bucket[2])

if tokens == nil then
  tokens = capacity
  ts = now
end

local elapsed = math.max(0, now - ts)
tokens = math.min(capacity, tokens + elapsed * rate)

local allowed = 0
local retry_after = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = (cost - tokens) / rate
end

redis.call('HMSET', key, 'tokens', tokens, 'ts', now)
redis.call('EXPIRE', key, 3600)
return {allowed, tostring(tokens), tostring(retry_after)}
"""


@dataclass
class LimitResult:
    allowed: bool
    remaining: float = 0.0
    retry_after: float = 0.0
    limit: int = 0
    scope: str = ""

    def headers(self) -> dict[str, str]:
        out = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, int(self.remaining))),
        }
        if not self.allowed:
            out["Retry-After"] = str(max(1, int(self.retry_after + 0.999)))
        return out


class RateLimiter:
    """Token-bucket limiter, Redis-backed with a local fallback."""

    def __init__(self, redis: Any = None, clock: Any = time.time) -> None:
        self._redis = redis
        self._script = None
        self._local: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()
        # Injectable clock for the in-process fallback. Refill is the only
        # time-dependent behaviour here; taking it as a seam lets tests
        # exercise it deterministically instead of sleeping.
        self._clock = clock

    def attach(self, redis: Any) -> None:
        self._redis = redis
        self._script = None

    async def check(self, key: str, limit_per_minute: int, cost: float = 1.0,
                    scope: str = "rpm") -> LimitResult:
        """Consume ``cost`` tokens from ``key``'s bucket."""
        if limit_per_minute <= 0:
            return LimitResult(allowed=True, remaining=float("inf"), limit=0, scope=scope)

        rate = limit_per_minute / 60.0
        capacity = float(limit_per_minute)
        now = self._clock()

        if self._redis is not None:
            try:
                if self._script is None:
                    self._script = self._redis.register_script(_BUCKET_LUA)
                allowed, tokens, retry_after = await self._script(
                    keys=[f"aegis:rl:{scope}:{key}"],
                    args=[rate, capacity, now, cost],
                )
                return LimitResult(
                    allowed=bool(int(allowed)),
                    remaining=float(tokens),
                    retry_after=float(retry_after),
                    limit=limit_per_minute,
                    scope=scope,
                )
            except Exception as exc:  # noqa: BLE001 - fall back, never block
                logger.debug("ratelimit.redis_unavailable", error=str(exc))

        return self._check_local(f"{scope}:{key}", rate, capacity, cost, limit_per_minute, scope)

    def _check_local(self, key: str, rate: float, capacity: float, cost: float,
                     limit: int, scope: str) -> LimitResult:
        now = self._clock()
        with self._lock:
            tokens, ts = self._local.get(key, (capacity, now))
            tokens = min(capacity, tokens + max(0.0, now - ts) * rate)
            if tokens >= cost:
                self._local[key] = (tokens - cost, now)
                return LimitResult(True, tokens - cost, 0.0, limit, scope)
            self._local[key] = (tokens, now)
            return LimitResult(False, tokens, (cost - tokens) / rate, limit, scope)


# =========================================================================
#  Budgets
# =========================================================================


@dataclass
class BudgetStatus:
    tenant_id: str
    daily_spend: float = 0.0
    daily_limit: float = 0.0
    monthly_spend: float = 0.0
    monthly_limit: float = 0.0
    exceeded: bool = False
    warning: bool = False
    period: str | None = None

    def to_dict(self) -> dict[str, Any]:
        def pct(spend: float, limit: float) -> float:
            return round(spend / limit * 100, 2) if limit > 0 else 0.0

        return {
            "tenant_id": self.tenant_id,
            "daily_spend_usd": round(self.daily_spend, 6),
            "daily_limit_usd": self.daily_limit,
            "daily_used_pct": pct(self.daily_spend, self.daily_limit),
            "monthly_spend_usd": round(self.monthly_spend, 6),
            "monthly_limit_usd": self.monthly_limit,
            "monthly_used_pct": pct(self.monthly_spend, self.monthly_limit),
            "exceeded": self.exceeded,
            "warning": self.warning,
            "exceeded_period": self.period,
        }


class BudgetGuard:
    """Per-tenant spend caps, cached briefly to keep the hot path cheap."""

    WARN_AT = 0.80
    CACHE_TTL_SECONDS = 20.0

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cache: dict[str, tuple[float, BudgetStatus]] = {}
        self._lock = threading.Lock()

    def status(self, tenant: dict[str, Any] | None) -> BudgetStatus:
        tenant_id = (tenant or {}).get("tenant_id", "default")

        with self._lock:
            cached = self._cache.get(tenant_id)
        if cached and time.time() - cached[0] < self.CACHE_TTL_SECONDS:
            return cached[1]

        daily_limit = float(
            (tenant or {}).get("daily_budget_usd") or self.settings.default_daily_budget_usd
        )
        monthly_limit = float(
            (tenant or {}).get("monthly_budget_usd") or self.settings.default_monthly_budget_usd
        )

        status = BudgetStatus(
            tenant_id=tenant_id, daily_limit=daily_limit, monthly_limit=monthly_limit
        )
        if daily_limit <= 0 and monthly_limit <= 0:
            with self._lock:
                self._cache[tenant_id] = (time.time(), status)
            return status

        now = datetime.now(timezone.utc)
        try:
            if daily_limit > 0:
                start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
                status.daily_spend = storage.tenant_spend(tenant_id, start)
            if monthly_limit > 0:
                start = now.replace(
                    day=1, hour=0, minute=0, second=0, microsecond=0
                ).isoformat()
                status.monthly_spend = storage.tenant_spend(tenant_id, start)
        except Exception as exc:  # noqa: BLE001 - never fail closed on a DB blip
            logger.warning("budget.query_failed", error=str(exc))
            return status

        if daily_limit > 0 and status.daily_spend >= daily_limit:
            status.exceeded, status.period = True, "daily"
        elif monthly_limit > 0 and status.monthly_spend >= monthly_limit:
            status.exceeded, status.period = True, "monthly"
        elif (daily_limit > 0 and status.daily_spend >= daily_limit * self.WARN_AT) or (
            monthly_limit > 0 and status.monthly_spend >= monthly_limit * self.WARN_AT
        ):
            status.warning = True

        with self._lock:
            self._cache[tenant_id] = (time.time(), status)
        return status

    def invalidate(self, tenant_id: str = "default") -> None:
        with self._lock:
            self._cache.pop(tenant_id, None)


# =========================================================================
#  Circuit breaker
# =========================================================================


@dataclass
class BreakerState:
    provider: str
    state: str = "closed"          # closed | open | half_open
    consecutive_failures: int = 0
    failure_count: int = 0
    success_count: int = 0
    opened_at: float = 0.0
    half_open_probes: int = 0
    last_error: str | None = None
    latencies: list[float] = field(default_factory=list)

    @property
    def avg_latency_ms(self) -> float:
        return round(sum(self.latencies) / len(self.latencies), 2) if self.latencies else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "state": self.state,
            "consecutive_failures": self.consecutive_failures,
            "failure_count": self.failure_count,
            "success_count": self.success_count,
            "error_rate": round(
                self.failure_count / (self.failure_count + self.success_count), 4
            ) if (self.failure_count + self.success_count) else 0.0,
            "avg_latency_ms": self.avg_latency_ms,
            "last_error": self.last_error,
            "opened_at": self.opened_at or None,
        }


class CircuitBreaker:
    """Per-provider breaker consulted by the router before it picks a model.

    Classic three-state machine.  The important detail is *where* it is
    consulted: filtering candidates before the call means a dead provider
    costs zero request latency, whereas retry-then-fallback pays the full
    timeout on every request until the provider recovers.
    """

    def __init__(self, settings: Settings, clock: Any = time.time) -> None:
        self.settings = settings
        # Injectable clock. The open -> half-open transition is the one piece
        # of behaviour that depends on elapsed time; taking it as a seam lets
        # tests exercise it deterministically instead of sleeping, which is
        # both slow and flaky under container load.
        self._clock = clock
        self._states: dict[str, BreakerState] = {}
        self._lock = threading.Lock()

    def _state(self, provider: str) -> BreakerState:
        state = self._states.get(provider)
        if state is None:
            state = BreakerState(provider=provider)
            self._states[provider] = state
        return state

    def allows(self, provider: str) -> bool:
        if not self.settings.breaker_enabled:
            return True
        with self._lock:
            state = self._state(provider)
            if state.state == "closed":
                return True
            if state.state == "open":
                if self._clock() - state.opened_at >= self.settings.breaker_reset_seconds:
                    state.state = "half_open"
                    # The caller that triggers the transition IS the first
                    # probe. Counting it from zero would let one extra
                    # request through on every reset.
                    state.half_open_probes = 1
                    logger.info("breaker.half_open", provider=provider)
                    return True
                return False
            # half_open: admit a limited number of probes
            if state.half_open_probes < self.settings.breaker_half_open_probes:
                state.half_open_probes += 1
                return True
            return False

    def open_providers(self) -> set[str]:
        """Providers the router should currently avoid."""
        if not self.settings.breaker_enabled:
            return set()
        return {p for p in list(self._states) if not self.allows(p)}

    def record_success(self, provider: str, latency_ms: float = 0.0) -> None:
        with self._lock:
            state = self._state(provider)
            state.success_count += 1
            state.consecutive_failures = 0
            if latency_ms:
                state.latencies.append(latency_ms)
                if len(state.latencies) > 200:
                    state.latencies = state.latencies[-200:]
            if state.state in ("half_open", "open"):
                state.state = "closed"
                state.opened_at = 0.0
                logger.info("breaker.closed", provider=provider)
        self._persist(provider)

    def record_failure(self, provider: str, error: str = "") -> None:
        with self._lock:
            state = self._state(provider)
            state.failure_count += 1
            state.consecutive_failures += 1
            state.last_error = (error or "")[:300]
            if (
                state.state != "open"
                and state.consecutive_failures >= self.settings.breaker_failure_threshold
            ):
                state.state = "open"
                state.opened_at = self._clock()
                logger.warning(
                    "breaker.opened",
                    provider=provider,
                    failures=state.consecutive_failures,
                    error=state.last_error,
                )
        self._persist(provider)

    def reset(self, provider: str | None = None) -> None:
        with self._lock:
            if provider:
                self._states.pop(provider, None)
            else:
                self._states.clear()

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return [s.to_dict() for s in self._states.values()]

    def _persist(self, provider: str) -> None:
        state = self._states.get(provider)
        if state is None:
            return
        storage.save_provider_health(provider, {
            "state": state.state,
            "failure_count": state.failure_count,
            "success_count": state.success_count,
            "consecutive_failures": state.consecutive_failures,
            "opened_at": str(state.opened_at) if state.opened_at else None,
            "last_error": state.last_error,
            "avg_latency_ms": state.avg_latency_ms,
        })


__all__ = [
    "BudgetGuard",
    "BudgetStatus",
    "CircuitBreaker",
    "LimitResult",
    "RateLimiter",
]
