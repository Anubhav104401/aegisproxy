"""Training pipeline for the AegisProxy intelligent router.

Run it from the repo root (or inside the container)::

    python -m app.ml.train                       # train from the labelled set
    python -m app.ml.train --with-feedback       # + human corrections from the history DB
    python -m app.ml.train --report-only         # evaluate the current artifact

Outputs ``data/models/router.npz`` (weights, scaler, calibration, kNN
exemplars) and ``data/models/router_metrics.json`` (a full evaluation
report the dashboard renders on the Router Intelligence page).

The split is stratified by *(tier, category)* and seeded, so re-running
the trainer on unchanged data reproduces the same numbers exactly - a
requirement for being able to attribute an accuracy change to a data or
code change rather than to split luck.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from app.ml.classifier import (
    CATEGORY_CLASSES,
    DEFAULT_MODEL_PATH,
    TIER_CLASSES,
    PromptClassifier,
)
from app.ml.features import FEATURE_NAMES, FeatureScaler, structural_features
from app.ml.linear import SoftmaxRegression

DEFAULT_DATASET = "benchmarks/prompts_labeled.json"
DEFAULT_METRICS_PATH = "./data/models/router_metrics.json"
MODEL_VERSION = "router-v2"


# -------------------------------------------------------------------------
#  Data
# -------------------------------------------------------------------------


def load_dataset(path: str) -> list[dict[str, Any]]:
    rows = json.loads(Path(path).read_text(encoding="utf-8"))
    cleaned = []
    for row in rows:
        prompt = (row.get("prompt") or "").strip()
        label = (row.get("label") or "").strip().lower()
        if prompt and label in TIER_CLASSES:
            cleaned.append({
                "prompt": prompt,
                "label": label,
                "category": (row.get("category") or "qa").strip().lower(),
            })
    return cleaned


def load_feedback_rows() -> list[dict[str, Any]]:
    """Human corrections recorded through ``/v1/feedback``.

    These are gold labels from production traffic, so they are worth more
    than synthetic ones - but there are usually few, so they are appended
    rather than allowed to dominate.
    """
    try:
        from app import storage

        storage.ensure_initialised()
        rows = storage.feedback_training_rows()
    except Exception:  # noqa: BLE001 - training must work without a DB
        return []

    out = []
    for row in rows:
        label = (row.get("label") or "").strip().lower()
        prompt = (row.get("prompt") or "").strip()
        if prompt and label in TIER_CLASSES:
            out.append({"prompt": prompt, "label": label, "category": "qa"})
    return out


def stratified_split(
    rows: list[dict[str, Any]], val_frac: float = 0.15, test_frac: float = 0.15, seed: int = 7
) -> tuple[list[int], list[int], list[int]]:
    """Split indices, keeping the (tier, category) mix identical in each part."""
    rng = np.random.default_rng(seed)
    buckets: dict[tuple[str, str], list[int]] = {}
    for i, row in enumerate(rows):
        buckets.setdefault((row["label"], row["category"]), []).append(i)

    train, val, test = [], [], []
    for indices in buckets.values():
        idx = np.array(indices)
        rng.shuffle(idx)
        n = len(idx)
        n_test = max(1, int(round(n * test_frac))) if n >= 4 else 0
        n_val = max(1, int(round(n * val_frac))) if n >= 4 else 0
        test.extend(idx[:n_test].tolist())
        val.extend(idx[n_test:n_test + n_val].tolist())
        train.extend(idx[n_test + n_val:].tolist())
    return train, val, test


# -------------------------------------------------------------------------
#  Training
# -------------------------------------------------------------------------


def build_matrices(
    rows: list[dict[str, Any]], embedder: Any, batch_size: int = 128
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(embeddings, structural_features)`` for every row."""
    texts = [r["prompt"] for r in rows]
    chunks = []
    for start in range(0, len(texts), batch_size):
        chunks.append(embedder.embed_batch(texts[start:start + batch_size]))
        done = min(start + batch_size, len(texts))
        print(f"  embedded {done}/{len(texts)}", end="\r", flush=True)
    print()
    embeddings = np.vstack(chunks).astype(np.float32)
    structural = np.vstack([structural_features(t) for t in texts]).astype(np.float32)
    return embeddings, structural


def train(
    dataset_path: str = DEFAULT_DATASET,
    model_path: str = DEFAULT_MODEL_PATH,
    metrics_path: str = DEFAULT_METRICS_PATH,
    *,
    with_feedback: bool = False,
    epochs: int = 400,
    verbose: bool = True,
) -> dict[str, Any]:
    from app.embedder import Embedder

    started = time.time()
    rows = load_dataset(dataset_path)
    extra = load_feedback_rows() if with_feedback else []
    if extra:
        print(f"  + {len(extra)} human-labelled rows from the feedback table")
        rows.extend(extra)

    if len(rows) < 50:
        raise SystemExit(f"need at least 50 labelled rows, found {len(rows)}")

    print(f"Dataset: {len(rows)} rows  {dict(Counter(r['label'] for r in rows))}")

    print("Loading embedding model…")
    embedder = Embedder()

    print("Computing features…")
    embeddings, structural = build_matrices(rows, embedder)

    train_idx, val_idx, test_idx = stratified_split(rows)
    print(f"Split: train={len(train_idx)}  val={len(val_idx)}  test={len(test_idx)}")

    # Scale structural features on the training split only - fitting on the
    # full matrix would leak validation statistics into the model.
    scaler = FeatureScaler().fit(structural[train_idx])
    scaled = scaler.transform(structural)
    X = np.hstack([embeddings, scaled]).astype(np.float32)

    tier_lookup = {name: i for i, name in enumerate(TIER_CLASSES)}
    category_lookup = {name: i for i, name in enumerate(CATEGORY_CLASSES)}
    y_tier = np.array([tier_lookup[r["label"]] for r in rows], dtype=np.int64)
    y_cat = np.array(
        [category_lookup.get(r["category"], category_lookup["qa"]) for r in rows], dtype=np.int64
    )

    # -- tier head --------------------------------------------------------
    print("\nTraining complexity head…")
    tier_head = SoftmaxRegression(
        X.shape[1], len(TIER_CLASSES), classes=list(TIER_CLASSES),
        weight_decay=2e-4, learning_rate=0.04,
    )
    tier_head.fit(
        X[train_idx], y_tier[train_idx],
        X_val=X[val_idx], y_val=y_tier[val_idx],
        epochs=epochs, verbose=verbose,
    )
    tier_report = tier_head.evaluate(X[test_idx], y_tier[test_idx])
    tier_metrics = tier_report.to_dict()
    tier_metrics["val_accuracy"] = float((tier_head.predict(X[test_idx]) == y_tier[test_idx]).mean())
    tier_metrics["expected_calibration_error"] = tier_head.expected_calibration_error(
        X[test_idx], y_tier[test_idx]
    )
    print(f"  test accuracy = {tier_metrics['val_accuracy']:.1%}"
          f"   T = {tier_head.temperature:.3f}"
          f"   ECE = {tier_metrics['expected_calibration_error']:.4f}")

    # -- category head ----------------------------------------------------
    print("\nTraining category head…")
    category_head = SoftmaxRegression(
        X.shape[1], len(CATEGORY_CLASSES), classes=list(CATEGORY_CLASSES),
        weight_decay=3e-4, learning_rate=0.04,
    )
    category_head.fit(
        X[train_idx], y_cat[train_idx],
        X_val=X[val_idx], y_val=y_cat[val_idx],
        epochs=epochs, verbose=verbose,
    )
    category_report = category_head.evaluate(X[test_idx], y_cat[test_idx])
    category_metrics = category_report.to_dict()
    print(f"  test accuracy = {category_metrics['val_accuracy']:.1%}")

    # -- assemble the artifact -------------------------------------------
    classifier = PromptClassifier()
    classifier.scaler = scaler
    classifier.tier_head = tier_head
    classifier.category_head = category_head
    classifier.embed_dim = int(embeddings.shape[1])
    classifier.embed_model = "sentence-transformers/all-MiniLM-L6-v2"
    classifier.version = MODEL_VERSION
    classifier.trained_at = datetime.now(timezone.utc).isoformat()
    classifier.feature_names = list(FEATURE_NAMES)

    # kNN evidence set: cap at 600 training rows so the artifact stays small
    # and the dot-product scan stays well under a millisecond.
    exemplar_idx = train_idx[:600] if len(train_idx) > 600 else train_idx
    classifier.set_exemplars(
        embeddings[exemplar_idx],
        [rows[i]["label"] for i in exemplar_idx],
        [rows[i]["category"] for i in exemplar_idx],
        [rows[i]["prompt"] for i in exemplar_idx],
    )

    baseline = _rule_baseline(rows, test_idx)
    metrics = {
        "version": MODEL_VERSION,
        "trained_at": classifier.trained_at,
        "dataset": dataset_path,
        "rows": len(rows),
        "split": {"train": len(train_idx), "val": len(val_idx), "test": len(test_idx)},
        "input_dim": int(X.shape[1]),
        "embed_dim": int(embeddings.shape[1]),
        "structural_dim": int(structural.shape[1]),
        "training_seconds": round(time.time() - started, 1),
        "tier": tier_metrics,
        "category": category_metrics,
        "rule_baseline": baseline,
        "lift_vs_rules": round(tier_metrics["val_accuracy"] - baseline.get("accuracy", 0.0), 4),
        "feature_names": list(FEATURE_NAMES),
    }
    classifier.metrics = metrics

    classifier.save(model_path)
    Path(metrics_path).parent.mkdir(parents=True, exist_ok=True)
    Path(metrics_path).write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print(f"\nSaved model    -> {model_path}")
    print(f"Saved metrics  -> {metrics_path}")
    print(f"\nML tier accuracy {tier_metrics['val_accuracy']:.1%}  vs  "
          f"rule baseline {baseline.get('accuracy', 0):.1%}  "
          f"(lift {metrics['lift_vs_rules']:+.1%})")
    return metrics


def _rule_baseline(rows: list[dict[str, Any]], test_idx: list[int]) -> dict[str, Any]:
    """Score the legacy keyword router on the same test split, for comparison."""
    try:
        from app.router import ModelRouter

        router = ModelRouter(config_path="config/routing_rules.yaml", preferred_provider="openai")
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}

    correct = 0
    for i in test_idx:
        decision = router.route("gpt-3.5-turbo", [{"role": "user", "content": rows[i]["prompt"]}])
        if decision.tier.value == rows[i]["label"]:
            correct += 1
    return {
        "accuracy": round(correct / len(test_idx), 4) if test_idx else 0.0,
        "correct": correct,
        "total": len(test_idx),
    }


def report_only(model_path: str = DEFAULT_MODEL_PATH) -> dict[str, Any]:
    classifier = PromptClassifier.load(model_path)
    if not classifier.is_ready:
        raise SystemExit(f"no trained artifact at {model_path}")
    print(json.dumps(classifier.info(), indent=2))
    return classifier.info()


def main() -> None:
    parser = argparse.ArgumentParser(description="Train the AegisProxy router model")
    parser.add_argument("--data", default=DEFAULT_DATASET)
    parser.add_argument("--out", default=DEFAULT_MODEL_PATH)
    parser.add_argument("--metrics", default=DEFAULT_METRICS_PATH)
    parser.add_argument("--epochs", type=int, default=400)
    parser.add_argument("--with-feedback", action="store_true",
                        help="augment with human corrections from the history DB")
    parser.add_argument("--report-only", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if args.report_only:
        report_only(args.out)
        return
    train(
        args.data, args.out, args.metrics,
        with_feedback=args.with_feedback, epochs=args.epochs, verbose=not args.quiet,
    )


if __name__ == "__main__":
    main()
