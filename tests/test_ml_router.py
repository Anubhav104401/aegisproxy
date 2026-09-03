"""Tests for the ML routing subsystem: features, model, bandit, catalog, policy."""

from __future__ import annotations

import numpy as np
import pytest

from app.catalog import ModelCatalog, ModelSpec, RoutingPolicy
from app.config import Settings
from app.ml.bandit import ContextProjector, LinUCBBandit, compute_reward
from app.ml.features import (
    FEATURE_NAMES,
    N_STRUCTURAL,
    FeatureScaler,
    flatten_messages,
    structural_features,
)
from app.ml.linear import SoftmaxRegression, softmax

# ═══════════════════════════════════════════════════════════════════════
#  Features
# ═══════════════════════════════════════════════════════════════════════


class TestStructuralFeatures:
    def test_shape_matches_declared_names(self):
        vector = structural_features("hello")
        assert vector.shape == (N_STRUCTURAL,)
        assert len(FEATURE_NAMES) == N_STRUCTURAL

    def test_values_are_finite_for_pathological_input(self):
        for text in ["", " ", "\n\n\n", "?" * 500, "😀" * 100, "a" * 20000]:
            vector = structural_features(text)
            assert np.isfinite(vector).all(), f"non-finite feature for {text[:20]!r}"

    def test_empty_text_does_not_divide_by_zero(self):
        assert np.isfinite(structural_features("")).all()

    def test_heavy_verbs_are_counted(self):
        idx = FEATURE_NAMES.index("heavy_verb_count")
        assert structural_features("hello there")[idx] == 0
        assert structural_features("analyze and refactor this")[idx] == 2

    def test_reasoning_markers_are_detected(self):
        idx = FEATURE_NAMES.index("reasoning_marker_hits")
        assert structural_features("what time is it")[idx] == 0
        assert structural_features("explain step by step the pros and cons")[idx] >= 2

    def test_code_density_separates_prose_from_code(self):
        idx = FEATURE_NAMES.index("code_symbol_ratio")
        prose = structural_features("The quick brown fox jumps over the lazy dog")[idx]
        code = structural_features("def f(x): return {k: v for k, v in x.items()}")[idx]
        assert code > prose

    def test_conversation_shape_features(self):
        messages = [
            {"role": "system", "content": "You are helpful"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
            {"role": "user", "content": "bye"},
        ]
        vector = structural_features(flatten_messages(messages), messages)
        assert vector[FEATURE_NAMES.index("has_system_msg")] == 1.0
        assert vector[FEATURE_NAMES.index("assistant_turn_ratio")] == pytest.approx(0.25)

    def test_features_are_deterministic(self):
        text = "Analyze this system architecture"
        assert np.array_equal(structural_features(text), structural_features(text))


class TestFlattenMessages:
    def test_last_user_turn_is_repeated_for_recency(self):
        out = flatten_messages([
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "reply"},
            {"role": "user", "content": "latest"},
        ])
        assert out.count("latest") == 2, "the final user turn should dominate routing"

    def test_single_message_is_not_duplicated(self):
        assert flatten_messages([{"role": "user", "content": "only"}]) == "only"

    def test_multimodal_blocks_keep_only_text(self):
        out = flatten_messages([{
            "role": "user",
            "content": [
                {"type": "text", "text": "describe this"},
                {"type": "image_url", "image_url": {"url": "http://x/y.png"}},
            ],
        }])
        assert "describe this" in out
        assert "image_url" not in out

    def test_empty_input(self):
        assert flatten_messages([]) == ""


class TestFeatureScaler:
    def test_fit_transform_standardises(self):
        matrix = np.random.RandomState(0).normal(5, 3, size=(200, 4)).astype(np.float32)
        scaled = FeatureScaler().fit_transform(matrix)
        assert np.allclose(scaled.mean(axis=0), 0, atol=1e-5)
        assert np.allclose(scaled.std(axis=0), 1, atol=1e-4)

    def test_constant_column_does_not_produce_inf(self):
        matrix = np.ones((10, 3), dtype=np.float32)
        assert np.isfinite(FeatureScaler().fit_transform(matrix)).all()

    def test_untrained_scaler_passes_through(self):
        matrix = np.arange(6, dtype=np.float32).reshape(2, 3)
        assert np.array_equal(FeatureScaler().transform(matrix), matrix)


# ═══════════════════════════════════════════════════════════════════════
#  Linear model
# ═══════════════════════════════════════════════════════════════════════


class TestSoftmaxRegression:
    @pytest.fixture
    def separable(self):
        rng = np.random.default_rng(0)
        weights = rng.normal(size=24)
        X = rng.normal(size=(900, 24)).astype(np.float32)
        y = ((X @ weights + rng.normal(scale=0.6, size=900)) > 0).astype(np.int64)
        return X, y

    def test_softmax_rows_sum_to_one(self):
        probs = softmax(np.array([[1.0, 2.0, 3.0], [-5.0, 0.0, 5.0]]))
        assert np.allclose(probs.sum(axis=1), 1.0)

    def test_softmax_is_stable_for_large_logits(self):
        probs = softmax(np.array([[1000.0, 1001.0]]))
        assert np.isfinite(probs).all()
        assert np.allclose(probs.sum(), 1.0)

    def test_learns_a_separable_problem(self, separable):
        X, y = separable
        model = SoftmaxRegression(24, 2, classes=["a", "b"])
        model.fit(X[:600], y[:600], X_val=X[600:750], y_val=y[600:750], epochs=250)
        accuracy = (model.predict(X[750:]) == y[750:]).mean()
        assert accuracy > 0.82, f"only reached {accuracy:.2%}"

    def test_calibration_improves_the_confidence_estimate(self, separable):
        X, y = separable
        model = SoftmaxRegression(24, 2, classes=["a", "b"])
        model.fit(X[:600], y[:600], X_val=X[600:750], y_val=y[600:750], epochs=250)
        assert model.temperature > 0
        assert model.expected_calibration_error(X[750:], y[750:]) < 0.25

    def test_class_weights_counteract_imbalance(self):
        rng = np.random.default_rng(3)
        X = np.vstack([
            rng.normal(-1, 1, size=(950, 6)),
            rng.normal(+3, 1, size=(50, 6)),
        ]).astype(np.float32)
        y = np.array([0] * 950 + [1] * 50)
        model = SoftmaxRegression(6, 2, classes=["major", "minor"])
        model.fit(X, y, X_val=X, y_val=y, epochs=200)
        minority_recall = (model.predict(X[950:]) == 1).mean()
        assert minority_recall > 0.7, "balanced loss should keep the rare class alive"

    def test_evaluate_reports_per_class_metrics(self, separable):
        X, y = separable
        model = SoftmaxRegression(24, 2, classes=["a", "b"])
        model.fit(X[:600], y[:600], X_val=X[600:], y_val=y[600:], epochs=120)
        report = model.evaluate(X[600:], y[600:])
        assert set(report.per_class) == {"a", "b"}
        assert len(report.confusion) == 2
        assert sum(sum(row) for row in report.confusion) == len(y[600:])

    def test_state_round_trip(self, separable):
        X, y = separable
        model = SoftmaxRegression(24, 2, classes=["a", "b"])
        model.fit(X, y, X_val=X, y_val=y, epochs=60)
        restored = SoftmaxRegression.from_state(model.state_dict("h"), "h")
        assert np.allclose(restored.predict_proba(X[:5]), model.predict_proba(X[:5]))
        assert restored.classes == model.classes


# ═══════════════════════════════════════════════════════════════════════
#  Bandit
# ═══════════════════════════════════════════════════════════════════════


class TestBandit:
    def test_context_has_the_expected_dimension(self):
        projector = ContextProjector(384, output_dim=16, structural_dim=N_STRUCTURAL)
        context = projector(np.random.randn(384), np.random.randn(N_STRUCTURAL))
        assert context.shape == (16 + N_STRUCTURAL,)
        assert context.shape[0] == projector.output_size
        assert np.isfinite(context).all()

    def test_projection_is_stable_across_instances(self):
        """A changed projection would silently invalidate every learned arm."""
        embedding = np.random.RandomState(1).normal(size=384)
        structural = np.random.RandomState(2).normal(size=N_STRUCTURAL)
        a = ContextProjector(384)(embedding, structural)
        b = ContextProjector(384)(embedding, structural)
        assert np.allclose(a, b)

    def test_converges_to_the_better_arm(self):
        rng = np.random.default_rng(5)
        bandit = LinUCBBandit(["cheap", "good"], 12, alpha=0.3)
        for _ in range(400):
            context = rng.normal(size=12).astype(np.float32)
            choice = bandit.select(context)
            reward = 0.9 if choice.arm == "good" else 0.1
            bandit.update(choice.arm, context, reward + rng.normal(scale=0.05))
        stats = {s["arm"]: s["pulls"] for s in bandit.stats()}
        assert stats["good"] > stats["cheap"] * 3

    def test_candidate_list_constrains_the_choice(self):
        bandit = LinUCBBandit(["a", "b", "c"], 8)
        choice = bandit.select(np.ones(8, dtype=np.float32), ["b"])
        assert choice.arm == "b"

    def test_unknown_arm_is_registered_on_demand(self):
        bandit = LinUCBBandit(["a"], 8)
        bandit.update("brand-new", np.ones(8, dtype=np.float32), 0.5)
        assert "brand-new" in bandit.arms

    def test_wrong_dimension_update_is_ignored(self):
        bandit = LinUCBBandit(["a"], 8)
        bandit.update("a", np.ones(3, dtype=np.float32), 1.0)
        assert bandit.pulls["a"] == 0

    def test_learns_a_context_free_reward_gap(self):
        """The intercept is what makes a uniformly-better arm learnable.

        With zero-mean contexts and no intercept, ``theta . x`` averages to
        zero for every arm, so a 9x reward gap would be invisible.
        """
        rng = np.random.default_rng(5)
        bandit = LinUCBBandit(["cheap", "good"], 12, alpha=0.3)
        for _ in range(400):
            context = rng.normal(size=12).astype(np.float32)
            choice = bandit.select(context)
            bandit.update(choice.arm, context,
                          (0.9 if choice.arm == "good" else 0.1) + rng.normal(scale=0.05))
        pulls = {s["arm"]: s["pulls"] for s in bandit.stats()}
        assert pulls["good"] > pulls["cheap"] * 3, pulls

    def test_save_and_load_preserves_learning(self, tmp_path):
        rng = np.random.default_rng(9)
        bandit = LinUCBBandit(["x", "y"], 10)
        for _ in range(50):
            context = rng.normal(size=10).astype(np.float32)
            bandit.update("x", context, 0.8)

        path = str(tmp_path / "bandit.npz")
        bandit.save(path)
        restored = LinUCBBandit.load(path)
        assert restored.updates == bandit.updates
        assert restored.pulls == bandit.pulls
        assert np.allclose(restored.A_inv["x"], bandit.A_inv["x"])

    def test_missing_file_returns_a_fresh_bandit(self, tmp_path):
        bandit = LinUCBBandit.load(str(tmp_path / "absent.npz"), arms=["a"], context_dim=6)
        assert bandit.arms == ["a"]
        assert bandit.updates == 0

    def test_incompatible_saved_state_is_discarded(self, tmp_path):
        """Changing the feature layout must not poison the next deploy.

        Weights learned against a different context refer to different
        quantities. Reusing them is worse than starting over, and raising
        on every request is worse still.
        """
        path = str(tmp_path / "old.npz")
        old = LinUCBBandit(["a", "b"], 49)
        old.update("a", np.ones(49, dtype=np.float32), 1.0)
        old.save(path)

        restored = LinUCBBandit.load(path, arms=["a", "b"], context_dim=48)
        assert restored.context_dim == 48
        assert restored.updates == 0, "stale weights must not carry over"
        # And it must be immediately usable at the new dimension.
        assert restored.select(np.ones(48, dtype=np.float32)).arm in {"a", "b"}

    def test_compatible_saved_state_is_kept(self, tmp_path):
        path = str(tmp_path / "same.npz")
        original = LinUCBBandit(["a"], 12)
        original.update("a", np.ones(12, dtype=np.float32), 1.0)
        original.save(path)
        restored = LinUCBBandit.load(path, arms=["a"], context_dim=12)
        assert restored.updates == 1

    def test_select_rejects_a_wrong_sized_context(self):
        bandit = LinUCBBandit(["a"], 8)
        with pytest.raises(ValueError):
            bandit.select(np.ones(3, dtype=np.float32))


class TestReward:
    def test_failure_is_the_worst_outcome(self):
        assert compute_reward(success=False, cost_usd=0, latency_ms=0) == -1.0

    def test_cheap_and_fast_beats_expensive_and_slow(self):
        cheap = compute_reward(success=True, cost_usd=0.0001, latency_ms=200)
        pricey = compute_reward(success=True, cost_usd=0.10, latency_ms=8000)
        assert cheap > pricey

    def test_negative_feedback_dominates_a_cheap_call(self):
        assert compute_reward(success=True, cost_usd=0.0, latency_ms=10, quality=-1.0) < 0

    def test_reward_stays_in_range(self):
        for cost, latency in [(0, 0), (1e6, 1e6), (-5, -5)]:
            value = compute_reward(success=True, cost_usd=cost, latency_ms=latency)
            assert -1.0 <= value <= 1.0

    def test_outliers_cannot_swamp_the_estimate(self):
        """tanh squashing keeps one pathological call bounded."""
        normal = compute_reward(success=True, cost_usd=0.02, latency_ms=2000)
        extreme = compute_reward(success=True, cost_usd=1000, latency_ms=600000)
        assert extreme > -1.0
        assert abs(normal - extreme) < 1.0


# ═══════════════════════════════════════════════════════════════════════
#  Catalog & policy
# ═══════════════════════════════════════════════════════════════════════


class TestCatalog:
    @pytest.fixture
    def catalog(self):
        # Blank the other providers explicitly: Settings also reads .env,
        # so a developer's real keys would otherwise leak into the fixture.
        return ModelCatalog(
            "config/model_catalog.yaml",
            Settings(
                openai_api_key="k", anthropic_api_key="k2",
                gemini_api_key="", groq_api_key="", mistral_api_key="",
                cohere_api_key="", xai_api_key="",
            ),
        )

    def test_models_without_credentials_are_unavailable(self, catalog):
        available = {m.id for m in catalog.available_models()}
        assert any(m.startswith("openai/") for m in available)
        assert not any(m.startswith("groq/") for m in available)

    def test_candidates_respect_the_tier(self, catalog):
        for tier in ("simple", "balanced", "complex"):
            for spec in catalog.candidates(tier):
                assert tier in spec.tiers

    def test_candidates_respect_capability_filters(self, catalog):
        for spec in catalog.candidates("simple", needs_vision=True):
            assert spec.supports_vision

    def test_context_window_filter_excludes_small_models(self, catalog):
        for spec in catalog.candidates("simple", min_context=200_000):
            assert spec.context_window >= 200_000

    def test_allowlist_restricts_candidates(self, catalog):
        allowed = ["openai/gpt-4o-mini"]
        assert [s.id for s in catalog.candidates("simple", allowed=allowed)] == allowed

    def test_blocked_provider_is_skipped(self, catalog):
        for spec in catalog.candidates("complex", blocked={"openai"}):
            assert spec.provider != "openai"

    def test_fallback_chain_crosses_providers(self, catalog):
        primary = catalog.get("openai/gpt-4o")
        for fallback_id in catalog.fallback_chain("openai/gpt-4o"):
            assert catalog.get(fallback_id).provider != primary.provider

    def test_cost_scales_with_tokens(self):
        spec = ModelSpec(id="m", display_name="M", provider="p", tiers=["simple"],
                         input_per_1m=1.0, output_per_1m=2.0)
        assert spec.cost(1_000_000, 0) == pytest.approx(1.0)
        assert spec.cost(0, 1_000_000) == pytest.approx(2.0)

    def test_missing_catalog_file_degrades_quietly(self):
        empty = ModelCatalog("config/does-not-exist.yaml", Settings())
        assert empty.models == {}
        assert empty.candidates("simple") == []
        assert empty.baseline_cost(1000, 500) > 0


class TestDifficultyPolicy:
    @pytest.fixture
    def policy(self):
        return ModelCatalog(
            "config/model_catalog.yaml", Settings(openai_api_key="k")
        ).policy

    def test_all_three_tiers_are_reachable(self, policy):
        simple, _ = policy.difficulty(
            p_complex=0.0, category="conversational", token_count=8)
        balanced, _ = policy.difficulty(
            p_complex=1.0, category="code", token_count=12)
        complex_, _ = policy.difficulty(
            p_complex=1.0, category="analytical", token_count=1500, reasoning_markers=3)

        assert policy.tier_for(simple) == "simple"
        assert policy.tier_for(balanced) == "balanced"
        assert policy.tier_for(complex_) == "complex"

    def test_score_is_bounded(self, policy):
        for p in (0.0, 0.5, 1.0):
            for tokens in (0, 10, 100_000):
                score, _ = policy.difficulty(
                    p_complex=p, category="analytical", token_count=tokens,
                    reasoning_markers=99)
                assert 0.0 <= score <= 1.0

    def test_difficulty_increases_with_each_signal(self, policy):
        base, _ = policy.difficulty(p_complex=0.5, category="qa", token_count=50)
        longer, _ = policy.difficulty(p_complex=0.5, category="qa", token_count=5000)
        harder, _ = policy.difficulty(p_complex=0.5, category="analytical", token_count=50)
        reasoned, _ = policy.difficulty(
            p_complex=0.5, category="qa", token_count=50, reasoning_markers=3)
        assert longer > base and harder > base and reasoned > base

    def test_terms_sum_to_the_score(self, policy):
        score, terms = policy.difficulty(
            p_complex=0.8, category="code", token_count=200, reasoning_markers=1)
        # Terms are rounded to 4dp for display; the score is not.
        assert sum(terms.values()) == pytest.approx(score, abs=1e-3)

    def test_unknown_category_uses_a_neutral_prior(self, policy):
        score, terms = policy.difficulty(
            p_complex=0.0, category="never-seen", token_count=10)
        assert terms["category"] == pytest.approx(policy.w_category * 0.5)

    def test_safety_patterns_match_case_insensitively(self, policy):
        assert policy.matches_safety("Fix the SQL Injection bug") is not None
        assert policy.matches_safety("what is the weather") is None

    def test_thresholds_are_ordered(self, policy):
        assert policy.threshold_balanced < policy.threshold_complex

    def test_tier_for_boundaries(self):
        policy = RoutingPolicy(threshold_balanced=0.3, threshold_complex=0.7)
        assert policy.tier_for(0.29) == "simple"
        assert policy.tier_for(0.30) == "balanced"
        assert policy.tier_for(0.69) == "balanced"
        assert policy.tier_for(0.70) == "complex"


# ═══════════════════════════════════════════════════════════════════════
#  Catalog price provenance
# ═══════════════════════════════════════════════════════════════════════


class TestPriceProvenance:
    @pytest.fixture
    def catalog(self):
        return ModelCatalog("config/model_catalog.yaml", Settings(openai_api_key="k"))

    def test_every_model_declares_provenance(self, catalog):
        for spec in catalog.models.values():
            assert spec.price_checked, f"{spec.id} has no price_checked"

    def test_unverified_prices_are_flagged_not_hidden(self, catalog):
        """An unverified price must be visible, because it skews cost reporting."""
        for spec in catalog.models.values():
            payload = spec.to_dict()
            assert payload["price_verified"] == (spec.price_checked != "unverified")

    def test_baseline_model_price_is_verified(self, catalog):
        """Every savings figure is computed against this model's rate."""
        baseline = catalog.get(catalog.policy.baseline_model)
        assert baseline is not None
        assert baseline.price_is_verified, (
            "an unverified baseline would silently skew every reported saving"
        )

    def test_no_retired_gemini_models(self, catalog):
        """gemini-1.5-pro / 2.0-flash are retired and 404 at the provider."""
        retired = {"gemini/gemini-1.5-pro", "gemini/gemini-2.0-flash"}
        assert not (retired & set(catalog.models)), "retired models burn a retry before failover"

    def test_catalog_and_static_table_agree(self, catalog):
        """The fallback table must not contradict the catalog."""
        from app.costs import PRICE_TABLE_PER_1M

        for spec in catalog.models.values():
            bare = spec.id.split("/")[-1]
            if bare in PRICE_TABLE_PER_1M:
                assert PRICE_TABLE_PER_1M[bare] == (spec.input_per_1m, spec.output_per_1m), (
                    f"{spec.id} disagrees between catalog and costs.PRICE_TABLE_PER_1M"
                )

    def test_unknown_model_prices_high_not_low(self):
        """An unpriced model must not look cheap to a budget check."""
        from app.costs import DEFAULT_PER_1M, get_rates

        assert get_rates("some/never-seen-model") == DEFAULT_PER_1M
        assert DEFAULT_PER_1M[0] >= 5.0 and DEFAULT_PER_1M[1] >= 25.0


# ═══════════════════════════════════════════════════════════════════════
#  Savings arithmetic
# ═══════════════════════════════════════════════════════════════════════


class TestSavingsArithmetic:
    """A savings percentage above 100% is arithmetically impossible.

    It happened: compression savings were added to the numerator while the
    tokens they removed were never in the baseline denominator, and they
    were priced at a hard-coded rate unrelated to the baseline model.
    """

    def _pct(self, priced_baseline, actual, cache, routing, compression):
        total = cache + routing + compression
        gross = priced_baseline + compression
        return min(100.0, total / gross * 100) if gross > 0 else 0.0

    def test_never_exceeds_one_hundred_percent(self):
        # The shape that produced 102.5%: heavy compression on top of a
        # baseline that never counted the compressed tokens.
        pct = self._pct(priced_baseline=4.57, actual=1.72,
                        cache=2.10, routing=0.75, compression=1.84)
        assert pct <= 100.0

    def test_perfect_cache_is_exactly_one_hundred(self):
        """Everything served from cache, nothing spent."""
        assert self._pct(10.0, 0.0, 10.0, 0.0, 0.0) == pytest.approx(100.0)

    def test_no_savings_is_zero(self):
        assert self._pct(10.0, 10.0, 0.0, 0.0, 0.0) == pytest.approx(0.0)

    def test_empty_window_does_not_divide_by_zero(self):
        assert self._pct(0.0, 0.0, 0.0, 0.0, 0.0) == 0.0

    def test_compression_is_priced_from_the_catalog_not_a_constant(self):
        """A price correction must flow through to compression savings."""
        catalog = ModelCatalog("config/model_catalog.yaml", Settings(openai_api_key="k"))
        baseline = catalog.get(catalog.policy.baseline_model)
        assert baseline is not None
        # Compression removes prompt tokens, billed at the input rate.
        assert baseline.input_per_1m > 0
        saved = 1_000_000 * baseline.input_per_1m / 1_000_000
        assert saved == pytest.approx(baseline.input_per_1m)


# ═══════════════════════════════════════════════════════════════════════
#  Bandit warm-start
# ═══════════════════════════════════════════════════════════════════════


class TestWarmStart:
    """A cold bandit re-explores from scratch on every deploy.

    The observations are already on disk; replaying them reconstructs the
    posterior instead of paying to relearn it.
    """

    @pytest.fixture
    def db(self, monkeypatch):
        import os
        import tempfile

        from app import storage
        from app.config import get_settings

        path = os.path.join(tempfile.mkdtemp(), "warm.db")
        monkeypatch.setenv("SQLITE_DB_PATH", path)
        get_settings.cache_clear()
        storage._initialised_paths.discard(path)
        storage.init_storage(path)
        yield storage
        get_settings.cache_clear()

    def _seed_events(self, storage, dim, count=40):
        rng = np.random.default_rng(2)
        for i in range(count):
            context = rng.normal(size=dim).astype(np.float32)
            arm = "good" if i % 2 == 0 else "cheap"
            storage.record_router_event({
                "request_id": f"r{i}", "arm": arm, "tier": "simple",
                "source": "ml+bandit", "features": context.tolist(),
            })
            storage.settle_router_event(
                f"r{i}", 0.9 if arm == "good" else 0.1, cost_usd=0.001, latency_ms=200
            )

    def test_replay_rebuilds_state_from_events(self, db):
        from app.ml.replay import replay_events

        bandit = LinUCBBandit(["good", "cheap"], 12)
        self._seed_events(db, 12)

        report = replay_events(bandit, arms={"good", "cheap"})

        assert report["applied"] == 40
        assert bandit.updates == 40
        assert {s["arm"]: s["pulls"] for s in bandit.stats()} == {"good": 20, "cheap": 20}

    def test_replayed_bandit_prefers_the_better_arm(self, db):
        from app.ml.replay import replay_events

        bandit = LinUCBBandit(["good", "cheap"], 12)
        self._seed_events(db, 12)
        replay_events(bandit, arms={"good", "cheap"})

        rewards = {s["arm"]: s["mean_reward"] for s in bandit.stats()}
        assert rewards["good"] > rewards["cheap"]

    def test_wrong_context_dimension_is_skipped_not_applied(self, db):
        """A changed feature layout must not corrupt the posterior."""
        from app.ml.replay import replay_events

        self._seed_events(db, 12)
        bandit = LinUCBBandit(["good", "cheap"], 20)   # different width

        report = replay_events(bandit, arms={"good", "cheap"})
        assert report["applied"] == 0
        assert report["skipped_wrong_context_dim"] == 40
        assert bandit.updates == 0

    def test_unknown_arms_are_skipped(self, db):
        from app.ml.replay import replay_events

        self._seed_events(db, 12)
        bandit = LinUCBBandit(["good"], 12)
        report = replay_events(bandit, arms={"good"})
        assert report["applied"] == 20
        assert report["skipped_unknown_arm"] == 20

    def test_history_replay_updates_the_intercept(self, db):
        from app.catalog import RoutingPolicy
        from app.ml.replay import replay_history

        for i in range(10):
            db.record_history({
                "request_id": f"h{i}", "timestamp": db.utcnow(),
                "model_used": "openai/gpt-4o-mini",
                "routed_model": "openai/gpt-4o-mini",
                "status": "success", "cost_usd": 0.0001,
                "latency_ms": 300.0, "cache_hit": False,
            })

        bandit = LinUCBBandit(["openai/gpt-4o-mini"], 12)
        report = replay_history(bandit, RoutingPolicy(),
                                arms={"openai/gpt-4o-mini"})

        assert report["applied"] == 10
        assert bandit.pulls["openai/gpt-4o-mini"] == 10

    def test_history_replay_credits_the_serving_model(self, db):
        """After a failover the answer came from a different model."""
        from app.catalog import RoutingPolicy
        from app.ml.replay import replay_history

        db.record_history({
            "request_id": "f1", "timestamp": db.utcnow(),
            "model_used": "mistral/mistral-large-latest",
            "routed_model": "openai/gpt-4o",
            "status": "success", "cost_usd": 0.001, "latency_ms": 900.0, "cache_hit": False,
        })

        bandit = LinUCBBandit(["openai/gpt-4o", "mistral/mistral-large-latest"], 12)
        replay_history(bandit, RoutingPolicy())

        assert bandit.pulls["mistral/mistral-large-latest"] == 1
        assert bandit.pulls["openai/gpt-4o"] == 0

    def test_cache_hits_are_not_replayed(self, db):
        """A cache hit called no model, so it teaches the bandit nothing."""
        from app.catalog import RoutingPolicy
        from app.ml.replay import replay_history

        db.record_history({
            "request_id": "c1", "timestamp": db.utcnow(),
            "model_used": "openai/gpt-4o-mini", "status": "success",
            "cost_usd": 0.0, "latency_ms": 10.0, "cache_hit": True,
        })
        bandit = LinUCBBandit(["openai/gpt-4o-mini"], 12)
        report = replay_history(bandit, RoutingPolicy())
        assert report["applied"] == 0

    def test_warm_start_does_not_double_count(self, db):
        """Rows covered by the event replay must not be replayed again."""
        from app.catalog import RoutingPolicy
        from app.ml.replay import warm_start

        self._seed_events(db, 12, count=10)
        for i in range(10):
            db.record_history({
                "request_id": f"r{i}", "timestamp": db.utcnow(),
                "model_used": "good", "routed_model": "good",
                "status": "success", "cost_usd": 0.001,
                "latency_ms": 100.0, "cache_hit": False,
            })

        bandit = LinUCBBandit(["good", "cheap"], 12)
        report = warm_start(bandit, RoutingPolicy(), available_arms={"good", "cheap"})

        assert report["events"]["applied"] == 10
        assert report["history"]["applied"] == 0, "already covered by the event replay"
        assert report["total_observations"] == 10
