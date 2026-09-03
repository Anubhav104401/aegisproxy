# Phase 1 implementation
import pytest

from app.costs import estimate_cost
from app.telemetry import get_records, get_summary, init_db, write_record


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEMETRY_DB_PATH", str(tmp_path / "test.db"))
    import app.telemetry as t
    t.DB_PATH = str(tmp_path / "test.db")
    init_db()


def make_record(request_id="req-1", cache_hit=False, model="gpt-4o",
                prompt_tokens=100, completion_tokens=50):
    return {
        "request_id": request_id,
        "timestamp": "2025-01-01T00:00:00",
        "model_requested": model,
        "model_used": model,
        "cache_hit": cache_hit,
        "similarity_score": 0.95,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "estimated_cost_usd": estimate_cost(model, prompt_tokens, completion_tokens),
        "latency_ms": 120.5,
        "compressed": False,
        "compression_ratio": 1.0,
    }


def test_write_and_read():
    for i in range(5):
        write_record(make_record(request_id=f"req-{i}"))
    records = get_records()
    assert len(records) == 5


def test_summary_cache_hit_rate():
    write_record(make_record("r1", cache_hit=True))
    write_record(make_record("r2", cache_hit=False))
    write_record(make_record("r3", cache_hit=True))
    summary = get_summary()
    assert summary["cache_hit_rate"] == pytest.approx(2 / 3, rel=0.01)


def test_cost_estimation_accuracy():
    """Cost is the published rate applied to the token counts.

    Derived from the rate table rather than a hard-coded total: this test
    previously asserted 0.0125, which silently encoded gpt-4o's older
    $5/$15 pricing and failed only when the rate was corrected to
    $2.50/$10. A test that pins a price is a test that has to be edited
    every time a provider changes one.
    """
    from app.costs import get_rates

    input_rate, output_rate = get_rates("gpt-4o")
    expected = 1000 * input_rate / 1e6 + 500 * output_rate / 1e6

    cost = estimate_cost("gpt-4o", prompt_tokens=1000, completion_tokens=500)
    assert cost == pytest.approx(expected, rel=0.01)


def test_cost_scales_linearly_with_tokens():
    single = estimate_cost("gpt-4o", prompt_tokens=1000, completion_tokens=500)
    double = estimate_cost("gpt-4o", prompt_tokens=2000, completion_tokens=1000)
    assert double == pytest.approx(single * 2, rel=1e-6)


def test_output_tokens_cost_more_than_input():
    """True for every provider in the table; a table edit that breaks it is a typo."""
    from app.costs import PRICE_TABLE_PER_1M

    for model, (input_rate, output_rate) in PRICE_TABLE_PER_1M.items():
        if input_rate == 0:
            continue  # local models are free in both directions
        assert output_rate >= input_rate, f"{model} prices output below input"


def test_duplicate_request_id_ignored():
    write_record(make_record("dup"))
    write_record(make_record("dup"))  # should be silently ignored (INSERT OR IGNORE)
    assert len(get_records()) == 1


def test_summary_total_requests():
    for i in range(3):
        write_record(make_record(request_id=f"req-{i}"))
    summary = get_summary()
    assert summary["total_requests"] == 3


class TestDatabasePathResolution:
    """The path was a module constant bound at import time.

    That meant a later change to SQLITE_DB_PATH was ignored: telemetry kept
    writing wherever it was first configured while app.storage followed the
    new value — two writers, two files, and rows that appeared to vanish.
    """

    def test_follows_settings_when_not_overridden(self, monkeypatch, tmp_path):
        import app.telemetry as t
        from app.config import get_settings

        monkeypatch.delattr(t, "DB_PATH", raising=False)
        target = str(tmp_path / "from_settings.db")
        monkeypatch.setenv("SQLITE_DB_PATH", target)
        get_settings.cache_clear()
        try:
            assert t._db_path() == target
            assert t.DB_PATH == target
        finally:
            get_settings.cache_clear()

    def test_reflects_a_later_settings_change(self, monkeypatch, tmp_path):
        """The exact failure mode the old import-time constant had."""
        import app.telemetry as t
        from app.config import get_settings

        monkeypatch.delattr(t, "DB_PATH", raising=False)
        monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "first.db"))
        get_settings.cache_clear()
        first = t._db_path()

        monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "second.db"))
        get_settings.cache_clear()
        try:
            assert t._db_path() != first
            assert t._db_path().endswith("second.db")
        finally:
            get_settings.cache_clear()

    def test_explicit_assignment_wins(self, monkeypatch, tmp_path):
        """A deliberate override must still take precedence."""
        import app.telemetry as t

        override = str(tmp_path / "explicit.db")
        monkeypatch.setattr(t, "DB_PATH", override, raising=False)
        monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "ignored.db"))
        assert t._db_path() == override
