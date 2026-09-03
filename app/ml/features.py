"""Hand-crafted structural features for prompt complexity classification.

The router's input vector is the concatenation of

    [ 384-d MiniLM sentence embedding ]  ++  [ 32-d structural features ]

The embedding captures *what the prompt is about*; the structural block
captures *how much work it implies* - length, nesting, code density,
constraint count, reasoning markers.  Those signals are cheap, model-free
and stay meaningful for prompts that are semantically unlike anything in
the training set, which is exactly where a pure-embedding classifier
degrades.

Every extractor here is pure Python + NumPy so feature computation costs
microseconds and stays identical between training and serving - the usual
source of train/serve skew.
"""

from __future__ import annotations

import math
import re
from collections import Counter

import numpy as np

# --- lexical resources -------------------------------------------------------

_QUESTION_WORDS = frozenset({
    "what", "who", "when", "where", "which", "how", "why", "whom", "whose",
})

# Verbs that imply multi-step reasoning, synthesis or transformation.
_HEAVY_VERBS = frozenset({
    "analyze", "analyse", "architect", "benchmark", "compare", "contrast",
    "critique", "debug", "derive", "design", "diagnose", "evaluate", "explain",
    "implement", "integrate", "investigate", "optimize", "optimise", "prove",
    "refactor", "restructure", "review", "simulate", "summarize", "summarise",
    "synthesize", "troubleshoot", "validate", "verify", "migrate", "profile",
})

# Markers of a short, low-effort exchange.
_LIGHT_MARKERS = (
    "hello", "hi ", "hey", "thanks", "thank you", "good morning", "good night",
    "how are you", "what is the capital", "who is", "what time", "yes", "no ",
    "ok", "okay", "sure", "bye", "define ", "spell ",
)

# Phrases that reliably precede long-form chain-of-thought answers.
_REASONING_MARKERS = (
    "step by step", "step-by-step", "walk me through", "in detail", "trade-off",
    "tradeoff", "pros and cons", "explain why", "reason about", "edge case",
    "corner case", "from first principles", "compare and contrast",
    "root cause", "time complexity", "space complexity", "big o",
    "prove that", "derive the", "end-to-end", "production-ready", "at scale",
)

# Phrases that stack extra requirements onto one request.
_CONSTRAINT_MARKERS = (
    " and also", "additionally", "furthermore", "moreover", "as well as",
    "make sure", "ensure that", "must also", "in addition", "finally,",
    "then ", "afterwards", "requirements:", "constraints:",
)

_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "he", "in", "is", "it", "its", "of", "on", "or", "that",
    "the", "to", "was", "were", "will", "with", "you", "your", "this", "these",
})

_CODE_SYMBOLS = set("{}[]()<>;=/*&|#$_")

_WORD_RE = re.compile(r"[A-Za-z']+")
_SENT_RE = re.compile(r"[.!?]+")
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_FENCE_RE = re.compile(r"```")
_INLINE_CODE_RE = re.compile(r"`[^`]+`")
_BULLET_RE = re.compile(r"^\s*[-*+]\s+", re.MULTILINE)
_NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+", re.MULTILINE)
_CAMEL_RE = re.compile(r"\b[a-z]+[A-Z][A-Za-z]*\b")
_SNAKE_RE = re.compile(r"\b[a-z]+_[a-z_]+\b")

# Order defines the column layout of the structural block - never reorder
# without retraining, the trainer stores this list inside the artifact.
FEATURE_NAMES: tuple[str, ...] = (
    "log_chars",
    "log_words",
    "log_tokens_est",
    "avg_word_len",
    "log_sentences",
    "max_sentence_words",
    "question_marks",
    "has_question_word",
    "starts_with_question_word",
    "heavy_verb_count",
    "heavy_verb_leading",
    "light_marker_hits",
    "reasoning_marker_hits",
    "constraint_marker_hits",
    "code_fence_blocks",
    "inline_code_spans",
    "code_symbol_ratio",
    "identifier_hits",
    "digit_ratio",
    "upper_ratio",
    "punct_ratio",
    "log_newlines",
    "bullet_items",
    "numbered_items",
    "url_count",
    "lexical_diversity",
    "stopword_ratio",
    "char_entropy",
    "log_turns",
    "has_system_msg",
    "assistant_turn_ratio",
    "long_word_ratio",
)

N_STRUCTURAL = len(FEATURE_NAMES)


def _safe_div(numerator: float, denominator: float) -> float:
    return numerator / denominator if denominator else 0.0


def _char_entropy(text: str) -> float:
    """Shannon entropy of the character distribution, in bits.

    Boilerplate and greetings are low-entropy; dense technical prose and
    source code sit noticeably higher.
    """
    if not text:
        return 0.0
    counts = Counter(text)
    total = len(text)
    return -sum((c / total) * math.log2(c / total) for c in counts.values())


def structural_features(text: str, messages: list[dict] | None = None) -> np.ndarray:
    """Compute the structural feature block for one prompt.

    Args:
        text: Flattened conversation text.
        messages: Optional raw message list, used for conversation-shape
            features (turn count, system prompt presence).

    Returns:
        ``float32`` array of shape ``(N_STRUCTURAL,)``.
    """
    text = text or ""
    lower = text.lower()
    n_chars = len(text)

    words = _WORD_RE.findall(lower)
    n_words = len(words)

    sentences = [s for s in _SENT_RE.split(text) if s.strip()]
    sentence_word_counts = [len(_WORD_RE.findall(s)) for s in sentences] or [0]

    first_word = words[0] if words else ""

    heavy_hits = sum(1 for w in words if w in _HEAVY_VERBS)
    light_hits = sum(1 for m in _LIGHT_MARKERS if m in lower)
    reasoning_hits = sum(1 for m in _REASONING_MARKERS if m in lower)
    constraint_hits = sum(1 for m in _CONSTRAINT_MARKERS if m in lower)

    code_symbols = sum(1 for ch in text if ch in _CODE_SYMBOLS)
    identifiers = len(_CAMEL_RE.findall(text)) + len(_SNAKE_RE.findall(text))

    digits = sum(1 for ch in text if ch.isdigit())
    uppers = sum(1 for ch in text if ch.isupper())
    puncts = sum(1 for ch in text if not ch.isalnum() and not ch.isspace())

    unique_words = len(set(words))
    stopwords = sum(1 for w in words if w in _STOPWORDS)
    long_words = sum(1 for w in words if len(w) >= 8)

    turns = len(messages) if messages else 1
    has_system = 1.0 if messages and any(m.get("role") == "system" for m in messages) else 0.0
    assistant_turns = (
        sum(1 for m in messages if m.get("role") == "assistant") if messages else 0
    )

    values = (
        math.log1p(n_chars),
        math.log1p(n_words),
        # ~4 chars/token is the standard English heuristic; avoids a tiktoken
        # call on the hot path while tracking the real count closely.
        math.log1p(n_chars / 4.0),
        _safe_div(sum(len(w) for w in words), n_words),
        math.log1p(len(sentences)),
        float(max(sentence_word_counts)),
        float(text.count("?")),
        1.0 if any(w in _QUESTION_WORDS for w in words[:8]) else 0.0,
        1.0 if first_word in _QUESTION_WORDS else 0.0,
        float(heavy_hits),
        1.0 if first_word in _HEAVY_VERBS else 0.0,
        float(light_hits),
        float(reasoning_hits),
        float(constraint_hits),
        float(len(_FENCE_RE.findall(text)) // 2),
        float(len(_INLINE_CODE_RE.findall(text))),
        _safe_div(code_symbols, n_chars),
        float(identifiers),
        _safe_div(digits, n_chars),
        _safe_div(uppers, n_chars),
        _safe_div(puncts, n_chars),
        math.log1p(text.count("\n")),
        float(len(_BULLET_RE.findall(text))),
        float(len(_NUMBERED_RE.findall(text))),
        float(len(_URL_RE.findall(text))),
        _safe_div(unique_words, n_words),
        _safe_div(stopwords, n_words),
        _char_entropy(text[:2000]),
        math.log1p(turns),
        has_system,
        _safe_div(assistant_turns, turns),
        _safe_div(long_words, n_words),
    )
    return np.asarray(values, dtype=np.float32)


def flatten_messages(messages: list[dict]) -> str:
    """Flatten a chat message list into the text the router classifies.

    The final user turn dominates the routing decision, so it is appended a
    second time - a cheap recency weighting that measurably helps on long
    multi-turn conversations where earlier turns would otherwise drown it out.
    """
    parts: list[str] = []
    last_user = ""
    for msg in messages or []:
        content = msg.get("content") or ""
        if not isinstance(content, str):
            # Multimodal content blocks: keep only the text segments.
            content = " ".join(
                block.get("text", "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
        if not content:
            continue
        parts.append(content)
        if msg.get("role") == "user":
            last_user = content
    text = "\n".join(parts)
    if last_user and len(parts) > 1:
        text = f"{text}\n{last_user}"
    return text


class FeatureScaler:
    """Zero-mean / unit-variance scaler persisted alongside the model."""

    def __init__(self, mean: np.ndarray | None = None, scale: np.ndarray | None = None) -> None:
        self.mean = mean
        self.scale = scale

    def fit(self, matrix: np.ndarray) -> "FeatureScaler":
        self.mean = matrix.mean(axis=0).astype(np.float32)
        std = matrix.std(axis=0).astype(np.float32)
        # Guard constant columns so they map to 0 rather than inf.
        self.scale = np.where(std < 1e-6, 1.0, std).astype(np.float32)
        return self

    def transform(self, matrix: np.ndarray) -> np.ndarray:
        if self.mean is None or self.scale is None:
            return matrix.astype(np.float32)
        return ((matrix - self.mean) / self.scale).astype(np.float32)

    def fit_transform(self, matrix: np.ndarray) -> np.ndarray:
        return self.fit(matrix).transform(matrix)


__all__ = [
    "FEATURE_NAMES",
    "N_STRUCTURAL",
    "FeatureScaler",
    "flatten_messages",
    "structural_features",
]
