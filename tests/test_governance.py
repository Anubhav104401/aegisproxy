"""Tests for governance and security: rate limits, budgets, breakers, redaction."""

from __future__ import annotations

import os
import tempfile

import pytest

from app import security
from app.config import Settings
from app.governance import BudgetGuard, CircuitBreaker, RateLimiter


@pytest.fixture
def db(monkeypatch):
    from app import storage
    from app.config import get_settings

    path = os.path.join(tempfile.mkdtemp(), "gov.db")
    monkeypatch.setenv("SQLITE_DB_PATH", path)
    get_settings.cache_clear()
    storage._initialised_paths.discard(path)
    storage.init_storage(path)
    yield storage
    get_settings.cache_clear()


# ═══════════════════════════════════════════════════════════════════════
#  Rate limiting
# ═══════════════════════════════════════════════════════════════════════


class FakeClock:
    """Controllable time source, so timing tests never sleep."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestRateLimiter:
    async def test_zero_limit_means_unlimited(self):
        result = await RateLimiter().check("tenant", 0)
        assert result.allowed is True

    async def test_bucket_drains_then_refuses(self):
        limiter = RateLimiter()
        allowed = [(await limiter.check("t", 5)).allowed for _ in range(5)]
        assert all(allowed)
        blocked = await limiter.check("t", 5)
        assert blocked.allowed is False
        assert blocked.retry_after > 0

    async def test_buckets_are_isolated_per_key(self):
        limiter = RateLimiter()
        for _ in range(3):
            await limiter.check("tenant-a", 3)
        assert (await limiter.check("tenant-a", 3)).allowed is False
        assert (await limiter.check("tenant-b", 3)).allowed is True

    async def test_bucket_refills_over_time(self):
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        # 60/min = 1 token/second.
        for _ in range(60):
            await limiter.check("refill", 60)
        assert (await limiter.check("refill", 60)).allowed is False
        clock.advance(1.5)
        assert (await limiter.check("refill", 60)).allowed is True

    async def test_refill_is_capped_at_capacity(self):
        """A long idle period must not let a bucket overflow its limit."""
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        await limiter.check("cap", 5)
        clock.advance(86400)                       # idle for a day
        allowed = [(await limiter.check("cap", 5)).allowed for _ in range(5)]
        assert all(allowed)
        assert (await limiter.check("cap", 5)).allowed is False

    async def test_headers_describe_the_limit(self):
        result = await RateLimiter().check("h", 10)
        headers = result.headers()
        assert headers["X-RateLimit-Limit"] == "10"
        assert "X-RateLimit-Remaining" in headers

    async def test_redis_failure_falls_back_open(self):
        """A cache outage must not become a total outage."""
        class BrokenRedis:
            def register_script(self, _):
                raise ConnectionError("redis is down")

        limiter = RateLimiter(BrokenRedis())
        assert (await limiter.check("fallback", 5)).allowed is True


# ═══════════════════════════════════════════════════════════════════════
#  Budgets
# ═══════════════════════════════════════════════════════════════════════


class TestBudgetGuard:
    def test_no_limits_means_never_exceeded(self, db):
        status = BudgetGuard(Settings()).status({"tenant_id": "free"})
        assert status.exceeded is False
        assert status.daily_limit == 0

    def test_spend_below_the_cap_is_allowed(self, db):
        db.record_history({
            "request_id": "b1", "timestamp": db.utcnow(),
            "tenant_id": "acme", "cost_usd": 1.0,
        })
        status = BudgetGuard(Settings()).status(
            {"tenant_id": "acme", "daily_budget_usd": 10.0})
        assert status.exceeded is False
        assert status.daily_spend == pytest.approx(1.0)

    def test_spend_at_the_cap_blocks(self, db):
        db.record_history({
            "request_id": "b2", "timestamp": db.utcnow(),
            "tenant_id": "maxed", "cost_usd": 10.0,
        })
        status = BudgetGuard(Settings()).status(
            {"tenant_id": "maxed", "daily_budget_usd": 10.0})
        assert status.exceeded is True
        assert status.period == "daily"

    def test_warning_band_fires_before_the_cap(self, db):
        db.record_history({
            "request_id": "b3", "timestamp": db.utcnow(),
            "tenant_id": "warn", "cost_usd": 8.5,
        })
        status = BudgetGuard(Settings()).status(
            {"tenant_id": "warn", "daily_budget_usd": 10.0})
        assert status.warning is True
        assert status.exceeded is False

    def test_settings_default_applies_when_the_tenant_has_none(self, db):
        db.record_history({
            "request_id": "b4", "timestamp": db.utcnow(),
            "tenant_id": "default", "cost_usd": 5.0,
        })
        status = BudgetGuard(Settings(default_daily_budget_usd=1.0)).status(
            {"tenant_id": "default"})
        assert status.exceeded is True

    def test_status_is_cached_then_invalidated(self, db):
        guard = BudgetGuard(Settings())
        tenant = {"tenant_id": "cache-me", "daily_budget_usd": 100.0}
        assert guard.status(tenant).daily_spend == 0.0

        db.record_history({
            "request_id": "b5", "timestamp": db.utcnow(),
            "tenant_id": "cache-me", "cost_usd": 3.0,
        })
        assert guard.status(tenant).daily_spend == 0.0, "should still be cached"
        guard.invalidate("cache-me")
        assert guard.status(tenant).daily_spend == pytest.approx(3.0)

    def test_to_dict_reports_percentages(self, db):
        db.record_history({
            "request_id": "b6", "timestamp": db.utcnow(),
            "tenant_id": "pct", "cost_usd": 2.5,
        })
        payload = BudgetGuard(Settings()).status(
            {"tenant_id": "pct", "daily_budget_usd": 10.0}).to_dict()
        assert payload["daily_used_pct"] == pytest.approx(25.0)


# ═══════════════════════════════════════════════════════════════════════
#  Circuit breaker
# ═══════════════════════════════════════════════════════════════════════


class TestCircuitBreaker:
    def _breaker(self, clock=None, **overrides):
        settings = Settings(
            breaker_failure_threshold=3, breaker_reset_seconds=1,
            breaker_half_open_probes=1, **overrides,
        )
        return CircuitBreaker(settings, clock=clock or FakeClock())

    def test_starts_closed(self, db):
        assert self._breaker().allows("openai") is True

    def test_opens_after_the_threshold(self, db):
        breaker = self._breaker()
        for _ in range(3):
            breaker.record_failure("openai", "500")
        assert breaker.allows("openai") is False
        assert "openai" in breaker.open_providers()

    def test_success_resets_the_failure_streak(self, db):
        breaker = self._breaker()
        breaker.record_failure("openai")
        breaker.record_failure("openai")
        breaker.record_success("openai", 120)
        breaker.record_failure("openai")
        assert breaker.allows("openai") is True, "the streak should have reset"

    def test_stays_open_inside_the_reset_window(self, db):
        clock = FakeClock()
        breaker = self._breaker(clock)
        for _ in range(3):
            breaker.record_failure("openai")
        clock.advance(0.9)
        assert breaker.allows("openai") is False

    def test_half_opens_after_the_reset_window(self, db):
        clock = FakeClock()
        breaker = self._breaker(clock)
        for _ in range(3):
            breaker.record_failure("openai")
        assert breaker.allows("openai") is False
        clock.advance(1.5)
        assert breaker.allows("openai") is True, "should admit a probe"

    def test_half_open_admits_a_limited_number_of_probes(self, db):
        clock = FakeClock()
        breaker = self._breaker(clock)
        for _ in range(3):
            breaker.record_failure("openai")
        clock.advance(1.5)
        assert breaker.allows("openai") is True    # probe 1 — the transition
        assert breaker.allows("openai") is False   # budget spent

    def test_successful_probe_closes_the_circuit(self, db):
        clock = FakeClock()
        breaker = self._breaker(clock)
        for _ in range(3):
            breaker.record_failure("openai")
        clock.advance(1.5)
        breaker.allows("openai")
        breaker.record_success("openai", 100)
        assert breaker.allows("openai") is True
        assert breaker.open_providers() == set()

    def test_providers_are_independent(self, db):
        breaker = self._breaker()
        for _ in range(3):
            breaker.record_failure("openai")
        assert breaker.allows("openai") is False
        assert breaker.allows("anthropic") is True

    def test_disabled_breaker_always_allows(self, db):
        breaker = CircuitBreaker(Settings(breaker_enabled=False))
        for _ in range(50):
            breaker.record_failure("openai")
        assert breaker.allows("openai") is True
        assert breaker.open_providers() == set()

    def test_snapshot_reports_error_rate(self, db):
        breaker = self._breaker()
        breaker.record_success("openai", 100)
        breaker.record_failure("openai", "boom")
        row = next(r for r in breaker.snapshot() if r["provider"] == "openai")
        assert row["error_rate"] == pytest.approx(0.5)
        assert row["last_error"] == "boom"


# ═══════════════════════════════════════════════════════════════════════
#  Security
# ═══════════════════════════════════════════════════════════════════════


class TestApiKeys:
    def test_generated_keys_are_unique_and_prefixed(self):
        keys = {security.generate_key() for _ in range(50)}
        assert len(keys) == 50
        assert all(k.startswith(security.KEY_PREFIX) for k in keys)

    def test_hash_is_stable_and_one_way(self):
        key = security.generate_key()
        assert security.hash_key(key) == security.hash_key(key)
        assert key not in security.hash_key(key)
        assert len(security.hash_key(key)) == 64

    def test_constant_time_compare(self):
        assert security.constant_time_equals("abc", "abc") is True
        assert security.constant_time_equals("abc", "abd") is False

    def test_extract_key_from_either_header(self):
        assert security.extract_key({"authorization": "Bearer tok"}) == "tok"
        assert security.extract_key({"x-api-key": "tok2"}) == "tok2"
        assert security.extract_key({}) is None

    def test_admin_key_grants_admin(self, db):
        settings = Settings(admin_api_key="super-secret")
        principal = security.authenticate({"x-api-key": "super-secret"}, settings)
        assert principal.is_admin is True

    def test_wrong_admin_key_is_not_admin(self, db):
        settings = Settings(admin_api_key="super-secret")
        principal = security.authenticate({"x-api-key": "wrong"}, settings)
        assert principal.is_admin is False

    def test_tenant_key_resolves_the_tenant(self, db):
        key = security.generate_key()
        db.upsert_tenant({
            "tenant_id": "acme", "name": "Acme", "api_key_hash": security.hash_key(key),
        })
        principal = security.authenticate({"authorization": f"Bearer {key}"}, Settings())
        assert principal.tenant_id == "acme"
        assert principal.authenticated is True

    def test_disabled_tenant_is_rejected(self, db):
        key = security.generate_key()
        db.upsert_tenant({
            "tenant_id": "off", "name": "Off",
            "api_key_hash": security.hash_key(key), "enabled": 0,
        })
        principal = security.authenticate({"x-api-key": key}, Settings())
        assert principal.tenant_id != "off"

    def test_require_auth_rejects_anonymous(self, db):
        principal = security.authenticate({}, Settings(require_auth=True))
        assert principal.authenticated is False

    def test_open_mode_returns_the_default_workspace(self, db):
        principal = security.authenticate({}, Settings())
        assert principal.tenant_id == "default"

    def test_admin_guard_is_open_without_a_configured_key(self, db):
        assert security.require_admin({}, Settings()) is True

    def test_admin_guard_closes_once_a_key_is_set(self, db):
        settings = Settings(admin_api_key="k")
        assert security.require_admin({}, settings) is False
        assert security.require_admin({"x-api-key": "k"}, settings) is True


class TestRedaction:
    def test_email_is_redacted(self):
        out, counts = security.redact("write to alice@example.com today")
        assert "alice@example.com" not in out
        assert counts["EMAIL"] == 1

    def test_valid_card_is_redacted(self):
        out, counts = security.redact("card 4111111111111111 expires soon")
        assert "4111111111111111" not in out
        assert counts["CREDIT_CARD"] == 1

    def test_invalid_card_number_is_left_alone(self):
        """Luhn check keeps order numbers out of the card bucket."""
        out, counts = security.redact("order 1234567812345678 shipped")
        assert "1234567812345678" in out
        assert "CREDIT_CARD" not in counts

    def test_long_id_is_not_mistaken_for_a_phone_number(self):
        out, _ = security.redact("reference 1234567890123")
        assert "1234567890123" in out

    def test_real_phone_number_is_redacted(self):
        out, counts = security.redact("call 415-555-0132")
        assert "415-555-0132" not in out
        assert counts["PHONE"] == 1

    def test_api_keys_and_tokens_are_redacted(self):
        out, counts = security.redact("use sk-abc1234567890XYZlongenough here")
        assert "sk-abc1234567890XYZlongenough" not in out
        assert counts["API_KEY"] == 1

    def test_aws_key_is_redacted(self):
        out, counts = security.redact("AKIAIOSFODNN7EXAMPLE")
        assert counts.get("AWS_KEY") == 1
        assert "AKIA" not in out

    def test_disabled_redaction_passes_through(self):
        text = "alice@example.com"
        out, counts = security.redact(text, enabled=False)
        assert out == text and counts == {}

    def test_empty_input_is_safe(self):
        assert security.redact(None) == ("", {})
        assert security.redact("") == ("", {})

    def test_safe_preview_honours_the_storage_setting(self):
        assert security.safe_preview("alice@x.com", Settings(store_prompt_previews=False)) == ""
        preview = security.safe_preview("mail alice@x.com", Settings())
        assert "alice@x.com" not in preview

    def test_safe_preview_truncates(self):
        preview = security.safe_preview("word " * 500, Settings(), limit=50)
        assert len(preview) <= 51


# ═══════════════════════════════════════════════════════════════════════
#  Read gate — observability data carries real prompt text
# ═══════════════════════════════════════════════════════════════════════


class TestReadGate:
    def test_open_when_no_admin_key_is_configured(self, db):
        """Local single-user mode must not require a key nobody has set."""
        assert security.require_read({}, Settings(admin_api_key="")) is True

    def test_closed_once_an_admin_key_is_configured(self, db):
        """Setting an admin key is the signal that this deployment is exposed."""
        settings = Settings(admin_api_key="secret")
        assert security.require_read({}, settings) is False
        assert security.require_read({"x-api-key": "wrong"}, settings) is False
        assert security.require_read({"x-api-key": "secret"}, settings) is True

    def test_bearer_form_is_accepted(self, db):
        settings = Settings(admin_api_key="secret")
        assert security.require_read({"authorization": "Bearer secret"}, settings) is True

    def test_dashboard_public_opts_out(self, db):
        """For deployments fronted by their own SSO proxy."""
        settings = Settings(admin_api_key="secret", dashboard_public=True)
        assert security.require_read({}, settings) is True

    def test_a_tenant_key_does_not_grant_read(self, db):
        """Tenant keys authorise inference, not access to everyone's history."""
        key = security.generate_key()
        db.upsert_tenant({
            "tenant_id": "acme", "name": "Acme", "api_key_hash": security.hash_key(key),
        })
        settings = Settings(admin_api_key="secret")
        assert security.require_read({"x-api-key": key}, settings) is False
