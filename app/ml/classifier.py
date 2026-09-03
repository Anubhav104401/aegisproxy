"""The learned prompt classifier behind AegisProxy's intelligent router.

Architecture
------------
::

    prompt text
        |
        +-- MiniLM sentence encoder (frozen, 384-d, already resident for
        |     the semantic cache - routing reuses that same vector, so the
        |     ML router costs *zero* extra embedding work per request)
        |
        +-- 32 structural features (app.ml.features)
                |
                v
        [ 416-d input vector ]
                |
        +-------+--------+
        |                |
   complexity head   category head        (calibrated softmax, app.ml.linear)
   simple/complex    8 task classes
                |
                v
        exemplar kNN over the training embeddings
        -> nearest labelled neighbours as evidence + an agreement score

Three signals, deliberately: the linear heads generalise, the kNN gives
the router a memory of concrete prior prompts (and gives the dashboard a
human-readable "why"), and the calibrated confidence decides when to
abstain and let the rule engine or a safety escalation take over.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import structlog

from app.ml.features import (
    FEATURE_NAMES,
    FeatureScaler,
    flatten_messages,
    structural_features,
)
from app.ml.linear import SoftmaxRegression

logger = structlog.get_logger()

DEFAULT_MODEL_PATH = "./data/models/router.npz"

TIER_CLASSES: list[str] = ["simple", "complex"]
CATEGORY_CLASSES: list[str] = [
    "analytical", "code", "comparison", "conversational",
    "creative", "debug", "qa", "summarization",
]


@dataclass
class Prediction:
    """One classification result, rich enough to explain itself."""

    tier: str
    tier_confidence: float
    tier_probabilities: dict[str, float]
    category: str
    category_confidence: float
    category_probabilities: dict[str, float]
    neighbours: list[dict[str, Any]] = field(default_factory=list)
    neighbour_agreement: float = 0.0
    abstained: bool = False
    features: np.ndarray | None = None
    embedding: np.ndarray | None = None
    top_signals: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "tier_confidence": round(self.tier_confidence, 4),
            "tier_probabilities": {k: round(v, 4) for k, v in self.tier_probabilities.items()},
            "category": self.category,
            "category_confidence": round(self.category_confidence, 4),
            "category_probabilities": {
                k: round(v, 4) for k, v in self.category_probabilities.items()
            },
            "neighbours": self.neighbours,
            "neighbour_agreement": round(self.neighbour_agreement, 4),
            "abstained": self.abstained,
            "top_signals": self.top_signals,
        }


class PromptClassifier:
    """Loads and serves the trained router heads.

    Instances are cheap to construct and safe to share across threads:
    inference is pure NumPy on read-only arrays.
    """

    def __init__(self) -> None:
        self.tier_head: SoftmaxRegression | None = None
        self.category_head: SoftmaxRegression | None = None
        self.scaler = FeatureScaler()
        self.embed_dim: int = 384
        self.embed_model: str = "sentence-transformers/all-MiniLM-L6-v2"
        self.version: str = "untrained"
        self.trained_at: str | None = None
        self.metrics: dict[str, Any] = {}
        self.feature_names: list[str] = list(FEATURE_NAMES)

        # kNN exemplars (L2-normalised embeddings of the training set).
        self._exemplars: np.ndarray | None = None
        self._exemplar_tiers: list[str] = []
        self._exemplar_categories: list[str] = []
        self._exemplar_texts: list[str] = []

    # -- state ------------------------------------------------------------

    @property
    def is_ready(self) -> bool:
        return self.tier_head is not None

    def info(self) -> dict[str, Any]:
        return {
            "ready": self.is_ready,
            "version": self.version,
            "trained_at": self.trained_at,
            "embed_model": self.embed_model,
            "embed_dim": self.embed_dim,
            "input_dim": self.embed_dim + len(self.feature_names),
            "tier_classes": TIER_CLASSES,
            "category_classes": CATEGORY_CLASSES,
            "exemplars": 0 if self._exemplars is None else int(self._exemplars.shape[0]),
            "tier_temperature": round(self.tier_head.temperature, 4) if self.tier_head else None,
            "metrics": self.metrics,
        }

    # -- feature assembly -------------------------------------------------

    def build_vector(self, embedding: np.ndarray, text: str,
                     messages: list[dict] | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(input_vector, raw_structural_features)``."""
        raw = structural_features(text, messages)
        scaled = self.scaler.transform(raw.reshape(1, -1))[0]
        vector = np.concatenate([embedding.astype(np.float32), scaled])
        return vector, raw

    # -- inference --------------------------------------------------------

    def predict(
        self,
        text: str,
        embedding: np.ndarray,
        messages: list[dict] | None = None,
        *,
        min_confidence: float = 0.0,
        k: int = 5,
    ) -> Prediction | None:
        """Classify one prompt.  Returns ``None`` when no model is loaded."""
        if not self.is_ready:
            return None

        vector, raw = self.build_vector(embedding, text, messages)
        batch = vector.reshape(1, -1)

        tier_probs = self.tier_head.predict_proba(batch)[0]
        tier_idx = int(tier_probs.argmax())
        tier = TIER_CLASSES[tier_idx] if tier_idx < len(TIER_CLASSES) else self.tier_head.classes[tier_idx]
        tier_conf = float(tier_probs[tier_idx])

        if self.category_head is not None:
            cat_probs = self.category_head.predict_proba(batch)[0]
            cat_idx = int(cat_probs.argmax())
            category = self.category_head.classes[cat_idx]
            cat_conf = float(cat_probs[cat_idx])
            cat_map = dict(zip(self.category_head.classes, (float(p) for p in cat_probs)))
        else:
            category, cat_conf, cat_map = "unknown", 0.0, {}

        neighbours, agreement = self._knn(embedding, tier, k=k)

        return Prediction(
            tier=tier,
            tier_confidence=tier_conf,
            tier_probabilities=dict(zip(self.tier_head.classes, (float(p) for p in tier_probs))),
            category=category,
            category_confidence=cat_conf,
            category_probabilities=cat_map,
            neighbours=neighbours,
            neighbour_agreement=agreement,
            abstained=tier_conf < min_confidence,
            features=raw,
            embedding=embedding,
            top_signals=self._explain(raw, tier_idx),
        )

    def _knn(self, embedding: np.ndarray, tier: str, k: int = 5) -> tuple[list[dict[str, Any]], float]:
        """Nearest labelled training prompts, as evidence for the decision."""
        if self._exemplars is None or self._exemplars.shape[0] == 0:
            return [], 0.0

        query = embedding.astype(np.float32)
        norm = np.linalg.norm(query)
        if norm > 0:
            query = query / norm

        sims = self._exemplars @ query
        k = min(k, sims.shape[0])
        top = np.argpartition(-sims, k - 1)[:k]
        top = top[np.argsort(-sims[top])]

        neighbours = [
            {
                "prompt": self._exemplar_texts[i],
                "tier": self._exemplar_tiers[i],
                "category": self._exemplar_categories[i],
                "similarity": round(float(sims[i]), 4),
            }
            for i in top
        ]
        agreeing = sum(1 for n in neighbours if n["tier"] == tier)
        return neighbours, agreeing / len(neighbours)

    def _explain(self, raw: np.ndarray, class_idx: int, top_n: int = 5) -> list[dict[str, Any]]:
        """Structural features contributing most to the predicted class.

        Contribution = scaled feature value x that feature's weight for the
        winning class, restricted to the structural block (the embedding
        dimensions have no human-readable names).
        """
        if self.tier_head is None or self.scaler.mean is None:
            return []
        scaled = self.scaler.transform(raw.reshape(1, -1))[0]
        weights = self.tier_head.W[self.embed_dim:, class_idx]
        contributions = scaled * weights
        order = np.argsort(-np.abs(contributions))[:top_n]
        return [
            {
                "feature": self.feature_names[i],
                "value": round(float(raw[i]), 4),
                "contribution": round(float(contributions[i]), 4),
            }
            for i in order
            if i < len(self.feature_names)
        ]

    # -- persistence ------------------------------------------------------

    def save(self, path: str = DEFAULT_MODEL_PATH) -> str:
        if self.tier_head is None:
            raise RuntimeError("cannot save an untrained classifier")

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)

        payload: dict[str, Any] = {
            "meta": np.asarray([json.dumps({
                "version": self.version,
                "trained_at": self.trained_at,
                "embed_model": self.embed_model,
                "embed_dim": self.embed_dim,
                "feature_names": self.feature_names,
                "metrics": self.metrics,
            })], dtype=object),
            "scaler_mean": self.scaler.mean,
            "scaler_scale": self.scaler.scale,
        }
        payload.update(self.tier_head.state_dict("tier"))
        if self.category_head is not None:
            payload.update(self.category_head.state_dict("category"))
        if self._exemplars is not None:
            payload["exemplars"] = self._exemplars
            payload["exemplar_tiers"] = np.asarray(self._exemplar_tiers, dtype=object)
            payload["exemplar_categories"] = np.asarray(self._exemplar_categories, dtype=object)
            payload["exemplar_texts"] = np.asarray(self._exemplar_texts, dtype=object)

        np.savez_compressed(target, **payload)
        logger.info("classifier.saved", path=str(target), version=self.version)
        return str(target)

    @classmethod
    def load(cls, path: str = DEFAULT_MODEL_PATH) -> "PromptClassifier":
        """Load a trained artifact.  Returns an untrained instance if absent."""
        model = cls()
        target = Path(path)
        if not target.exists():
            logger.info("classifier.no_artifact", path=str(target))
            return model

        try:
            with np.load(target, allow_pickle=True) as data:
                state = {k: data[k] for k in data.files}

            meta = json.loads(str(np.asarray(state["meta"]).ravel()[0]))
            model.version = meta.get("version", "unknown")
            model.trained_at = meta.get("trained_at")
            model.embed_model = meta.get("embed_model", model.embed_model)
            model.embed_dim = int(meta.get("embed_dim", 384))
            model.feature_names = meta.get("feature_names", list(FEATURE_NAMES))
            model.metrics = meta.get("metrics", {})

            model.scaler = FeatureScaler(
                np.asarray(state["scaler_mean"], dtype=np.float32),
                np.asarray(state["scaler_scale"], dtype=np.float32),
            )
            model.tier_head = SoftmaxRegression.from_state(state, "tier")
            if "category_W" in state:
                model.category_head = SoftmaxRegression.from_state(state, "category")

            if "exemplars" in state:
                model._exemplars = np.asarray(state["exemplars"], dtype=np.float32)
                model._exemplar_tiers = [str(x) for x in np.asarray(state["exemplar_tiers"]).tolist()]
                model._exemplar_categories = [
                    str(x) for x in np.asarray(state["exemplar_categories"]).tolist()
                ]
                model._exemplar_texts = [str(x) for x in np.asarray(state["exemplar_texts"]).tolist()]

            logger.info(
                "classifier.loaded",
                version=model.version,
                accuracy=model.metrics.get("tier", {}).get("val_accuracy"),
                exemplars=0 if model._exemplars is None else int(model._exemplars.shape[0]),
            )
        except Exception as exc:  # noqa: BLE001 - a corrupt artifact must not
            # stop the proxy; the router simply falls back to its rule engine.
            logger.warning("classifier.load_failed", path=str(target), error=str(exc))
            return cls()

        return model

    def set_exemplars(
        self,
        embeddings: np.ndarray,
        tiers: list[str],
        categories: list[str],
        texts: list[str],
    ) -> None:
        """Attach the kNN evidence set (embeddings are normalised on entry)."""
        vectors = np.asarray(embeddings, dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        self._exemplars = vectors / norms
        self._exemplar_tiers = list(tiers)
        self._exemplar_categories = list(categories)
        self._exemplar_texts = [t[:160] for t in texts]


__all__ = [
    "CATEGORY_CLASSES",
    "DEFAULT_MODEL_PATH",
    "TIER_CLASSES",
    "Prediction",
    "PromptClassifier",
    "flatten_messages",
]
