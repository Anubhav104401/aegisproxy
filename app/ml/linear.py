"""NumPy-native multinomial logistic regression with calibrated outputs.

Why hand-rolled instead of scikit-learn: the router only ever needs a
*linear head on top of a frozen sentence encoder*, and that is one matmul
plus a softmax at serving time.  Implementing it directly keeps the
runtime image free of another heavyweight dependency, makes inference
allocation-free (~20 microseconds for a 416-d input), and lets the model
artifact be a plain ``.npz`` that is trivially diffable and versionable.

The training loop is nonetheless a real one:

* **AdamW** - decoupled weight decay, so the L2 pull does not get rescaled
  by Adam's adaptive per-parameter step sizes.
* **Class-balanced loss** - inverse-frequency weights keep a skewed label
  distribution from collapsing the model onto the majority class.
* **Label smoothing** - caps the logit magnitude the optimiser chases,
  which is what makes the post-hoc temperature fit well-behaved.
* **Early stopping** on a held-out split, restoring the best weights.
* **Temperature scaling** (Guo et al., 2017) - a single scalar fitted on
  the validation split so the reported confidence is an honest
  probability.  The router gates escalation on that number, so a
  miscalibrated model would silently over- or under-spend.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np


def softmax(logits: np.ndarray) -> np.ndarray:
    """Numerically stable row-wise softmax."""
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    return exp / exp.sum(axis=-1, keepdims=True)


@dataclass
class TrainingReport:
    """Metrics captured during a fit, persisted next to the weights."""

    epochs_run: int = 0
    best_epoch: int = 0
    train_loss: float = 0.0
    val_loss: float = 0.0
    val_accuracy: float = 0.0
    temperature: float = 1.0
    expected_calibration_error: float = 0.0
    per_class: dict[str, dict[str, float]] = field(default_factory=dict)
    confusion: list[list[int]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "epochs_run": self.epochs_run,
            "best_epoch": self.best_epoch,
            "train_loss": round(self.train_loss, 5),
            "val_loss": round(self.val_loss, 5),
            "val_accuracy": round(self.val_accuracy, 5),
            "temperature": round(self.temperature, 4),
            "expected_calibration_error": round(self.expected_calibration_error, 5),
            "per_class": self.per_class,
            "confusion": self.confusion,
        }


class SoftmaxRegression:
    """Multinomial logistic regression trained with AdamW."""

    def __init__(
        self,
        n_features: int,
        n_classes: int,
        *,
        classes: list[str] | None = None,
        weight_decay: float = 1e-4,
        learning_rate: float = 0.05,
        label_smoothing: float = 0.02,
    ) -> None:
        self.n_features = n_features
        self.n_classes = n_classes
        self.classes = classes or [str(i) for i in range(n_classes)]
        self.weight_decay = weight_decay
        self.learning_rate = learning_rate
        self.label_smoothing = label_smoothing

        rng = np.random.default_rng(17)
        # Xavier-ish init keeps initial logits small so early softmax
        # gradients are informative rather than saturated.
        limit = math.sqrt(6.0 / (n_features + n_classes))
        self.W = rng.uniform(-limit, limit, size=(n_features, n_classes)).astype(np.float32)
        self.b = np.zeros(n_classes, dtype=np.float32)
        self.temperature = 1.0
        self.report = TrainingReport()

    # -- inference --------------------------------------------------------

    def logits(self, X: np.ndarray) -> np.ndarray:
        return X @ self.W + self.b

    def predict_proba(self, X: np.ndarray, *, calibrated: bool = True) -> np.ndarray:
        scaled = self.logits(X)
        if calibrated and self.temperature > 0:
            scaled = scaled / self.temperature
        return softmax(scaled)

    def predict(self, X: np.ndarray) -> np.ndarray:
        return self.predict_proba(X).argmax(axis=-1)

    # -- training ---------------------------------------------------------

    def fit(
        self,
        X: np.ndarray,
        y: np.ndarray,
        *,
        X_val: np.ndarray | None = None,
        y_val: np.ndarray | None = None,
        epochs: int = 400,
        batch_size: int = 128,
        patience: int = 40,
        class_weights: np.ndarray | None = None,
        verbose: bool = False,
    ) -> TrainingReport:
        """Fit the model, early-stopping on validation loss."""
        X = np.ascontiguousarray(X, dtype=np.float32)
        y = np.asarray(y, dtype=np.int64)
        n_samples = X.shape[0]

        if class_weights is None:
            counts = np.bincount(y, minlength=self.n_classes).astype(np.float32)
            counts[counts == 0] = 1.0
            class_weights = (n_samples / (self.n_classes * counts)).astype(np.float32)
        sample_weights = class_weights[y]

        # AdamW state.
        m_w = np.zeros_like(self.W)
        v_w = np.zeros_like(self.W)
        m_b = np.zeros_like(self.b)
        v_b = np.zeros_like(self.b)
        beta1, beta2, eps = 0.9, 0.999, 1e-8
        step = 0

        best_val = float("inf")
        best_state: tuple[np.ndarray, np.ndarray] = (self.W.copy(), self.b.copy())
        best_epoch = 0
        stale = 0
        epoch = 0
        epoch_loss = 0.0
        rng = np.random.default_rng(23)

        onehot = np.eye(self.n_classes, dtype=np.float32)[y]
        if self.label_smoothing > 0:
            onehot = (
                onehot * (1.0 - self.label_smoothing)
                + self.label_smoothing / self.n_classes
            )

        for epoch in range(1, epochs + 1):
            order = rng.permutation(n_samples)
            epoch_loss = 0.0

            for start in range(0, n_samples, batch_size):
                idx = order[start:start + batch_size]
                xb, tb, wb = X[idx], onehot[idx], sample_weights[idx]

                probs = softmax(xb @ self.W + self.b)
                # Weighted cross-entropy.
                losses = -(tb * np.log(probs + 1e-9)).sum(axis=1)
                epoch_loss += float((losses * wb).sum())

                grad_logits = (probs - tb) * wb[:, None] / max(len(idx), 1)
                grad_W = xb.T @ grad_logits
                grad_b = grad_logits.sum(axis=0)

                step += 1
                bias1 = 1.0 - beta1 ** step
                bias2 = 1.0 - beta2 ** step

                m_w = beta1 * m_w + (1 - beta1) * grad_W
                v_w = beta2 * v_w + (1 - beta2) * (grad_W ** 2)
                m_b = beta1 * m_b + (1 - beta1) * grad_b
                v_b = beta2 * v_b + (1 - beta2) * (grad_b ** 2)

                # Decoupled weight decay (AdamW): applied to the parameter,
                # not folded into the gradient.
                self.W -= self.learning_rate * (
                    (m_w / bias1) / (np.sqrt(v_w / bias2) + eps) + self.weight_decay * self.W
                )
                self.b -= self.learning_rate * ((m_b / bias1) / (np.sqrt(v_b / bias2) + eps))

            epoch_loss /= max(n_samples, 1)

            if X_val is not None and y_val is not None and len(y_val):
                val_loss = self.cross_entropy(X_val, y_val)
            else:
                val_loss = epoch_loss

            if val_loss < best_val - 1e-5:
                best_val = val_loss
                best_state = (self.W.copy(), self.b.copy())
                best_epoch = epoch
                stale = 0
            else:
                stale += 1
                if stale >= patience:
                    break

            if verbose and epoch % 25 == 0:
                print(f"  epoch {epoch:4d}  train={epoch_loss:.4f}  val={val_loss:.4f}")

        self.W, self.b = best_state
        self.report.epochs_run = epoch
        self.report.best_epoch = best_epoch
        self.report.train_loss = epoch_loss
        self.report.val_loss = best_val

        if X_val is not None and y_val is not None and len(y_val):
            self.calibrate(X_val, y_val)
            self.report.val_accuracy = float((self.predict(X_val) == y_val).mean())
            self.report.expected_calibration_error = self.expected_calibration_error(X_val, y_val)
        return self.report

    def cross_entropy(self, X: np.ndarray, y: np.ndarray) -> float:
        probs = softmax(self.logits(X))
        return float(-np.log(probs[np.arange(len(y)), y] + 1e-9).mean())

    # -- calibration ------------------------------------------------------

    def calibrate(self, X_val: np.ndarray, y_val: np.ndarray) -> float:
        """Fit the temperature scalar that minimises validation NLL.

        A coarse-to-fine 1-D search beats gradient descent here: the
        objective is convex in ``log T`` and the search range is tiny, so
        60 evaluations land within 0.01 of the optimum deterministically.
        """
        logits = self.logits(X_val)
        rows = np.arange(len(y_val))

        def nll(temp: float) -> float:
            probs = softmax(logits / temp)
            return float(-np.log(probs[rows, y_val] + 1e-9).mean())

        best_t, best_loss = 1.0, nll(1.0)
        for temp in np.linspace(0.25, 5.0, 40):
            loss = nll(float(temp))
            if loss < best_loss:
                best_t, best_loss = float(temp), loss
        # Refine around the coarse winner.
        for temp in np.linspace(max(0.05, best_t - 0.15), best_t + 0.15, 20):
            loss = nll(float(temp))
            if loss < best_loss:
                best_t, best_loss = float(temp), loss

        self.temperature = best_t
        self.report.temperature = best_t
        return best_t

    def expected_calibration_error(
        self, X: np.ndarray, y: np.ndarray, n_bins: int = 10
    ) -> float:
        """ECE: mean |confidence - accuracy| across equal-width bins."""
        probs = self.predict_proba(X)
        confidence = probs.max(axis=1)
        predicted = probs.argmax(axis=1)
        correct = (predicted == y).astype(np.float32)

        ece = 0.0
        for lo in np.linspace(0.0, 1.0, n_bins + 1)[:-1]:
            hi = lo + 1.0 / n_bins
            mask = (confidence > lo) & (confidence <= hi)
            if not mask.any():
                continue
            ece += mask.mean() * abs(correct[mask].mean() - confidence[mask].mean())
        return float(ece)

    def evaluate(self, X: np.ndarray, y: np.ndarray) -> TrainingReport:
        """Populate per-class precision/recall/F1 and the confusion matrix."""
        predicted = self.predict(X)
        confusion = np.zeros((self.n_classes, self.n_classes), dtype=np.int64)
        for true, pred in zip(y, predicted):
            confusion[true, pred] += 1

        per_class: dict[str, dict[str, float]] = {}
        for i, name in enumerate(self.classes):
            tp = int(confusion[i, i])
            fp = int(confusion[:, i].sum() - tp)
            fn = int(confusion[i, :].sum() - tp)
            precision = tp / (tp + fp) if tp + fp else 0.0
            recall = tp / (tp + fn) if tp + fn else 0.0
            f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
            per_class[name] = {
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
                "support": int(confusion[i, :].sum()),
            }

        self.report.per_class = per_class
        self.report.confusion = confusion.tolist()
        self.report.val_accuracy = float((predicted == y).mean())
        return self.report

    # -- persistence ------------------------------------------------------

    def state_dict(self, prefix: str) -> dict[str, np.ndarray]:
        return {
            f"{prefix}_W": self.W,
            f"{prefix}_b": self.b,
            f"{prefix}_temperature": np.asarray([self.temperature], dtype=np.float32),
            f"{prefix}_classes": np.asarray(self.classes, dtype=object),
        }

    @classmethod
    def from_state(cls, state: dict[str, Any], prefix: str) -> "SoftmaxRegression":
        W = np.asarray(state[f"{prefix}_W"], dtype=np.float32)
        b = np.asarray(state[f"{prefix}_b"], dtype=np.float32)
        classes = [str(c) for c in np.asarray(state[f"{prefix}_classes"]).tolist()]
        model = cls(W.shape[0], W.shape[1], classes=classes)
        model.W, model.b = W, b
        model.temperature = float(np.asarray(state[f"{prefix}_temperature"]).ravel()[0])
        return model


__all__ = ["SoftmaxRegression", "TrainingReport", "softmax"]
