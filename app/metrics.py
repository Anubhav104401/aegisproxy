"""In-process metrics with a Prometheus text exposition endpoint.

Hand-rolled rather than pulling in ``prometheus_client``: the surface
needed here is four counters, two gauges and a histogram, and keeping it
dependency-free means the metrics endpoint cannot be the reason a
container fails to start.

Histograms use fixed latency buckets so p50/p95/p99 are computable from
the exposition alone, and every series is bounded by construction - label
values come from a closed set (tier, provider, cache hit/miss), never from
user input, so a hostile prompt cannot explode cardinality.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Any

# Latency buckets in milliseconds - dense where LLM proxies actually live.
LATENCY_BUCKETS = (10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 30000, 60000)


class MetricsRegistry:
    """Thread-safe counters, gauges and histograms."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[tuple[str, tuple], float] = defaultdict(float)
        self._gauges: dict[tuple[str, tuple], float] = {}
        self._histograms: dict[tuple[str, tuple], list[float]] = defaultdict(
            lambda: [0.0] * (len(LATENCY_BUCKETS) + 1)
        )
        self._hist_sums: dict[tuple[str, tuple], float] = defaultdict(float)
        self._hist_counts: dict[tuple[str, tuple], int] = defaultdict(int)
        self.started_at = time.time()

    @staticmethod
    def _key(name: str, labels: dict[str, str] | None) -> tuple[str, tuple]:
        return name, tuple(sorted((labels or {}).items()))

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        with self._lock:
            self._counters[self._key(name, labels)] += value

    def gauge(self, name: str, value: float, **labels: str) -> None:
        with self._lock:
            self._gauges[self._key(name, labels)] = value

    def observe(self, name: str, value_ms: float, **labels: str) -> None:
        key = self._key(name, labels)
        with self._lock:
            buckets = self._histograms[key]
            for i, upper in enumerate(LATENCY_BUCKETS):
                if value_ms <= upper:
                    buckets[i] += 1
                    break
            else:
                buckets[-1] += 1
            self._hist_sums[key] += value_ms
            self._hist_counts[key] += 1

    # -- exposition -------------------------------------------------------

    @staticmethod
    def _format_labels(labels: tuple, extra: str = "") -> str:
        parts = [f'{k}="{_escape(v)}"' for k, v in labels]
        if extra:
            parts.append(extra)
        return "{" + ",".join(parts) + "}" if parts else ""

    def render(self) -> str:
        """Prometheus text exposition format (version 0.0.4)."""
        lines: list[str] = []
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
            histograms = {k: list(v) for k, v in self._histograms.items()}
            sums = dict(self._hist_sums)
            counts = dict(self._hist_counts)

        by_name: dict[str, list[tuple[tuple, float]]] = defaultdict(list)
        for (name, labels), value in counters.items():
            by_name[name].append((labels, value))
        for name, series in sorted(by_name.items()):
            lines.append(f"# TYPE {name} counter")
            for labels, value in series:
                lines.append(f"{name}{self._format_labels(labels)} {value:g}")

        by_name = defaultdict(list)
        for (name, labels), value in gauges.items():
            by_name[name].append((labels, value))
        for name, series in sorted(by_name.items()):
            lines.append(f"# TYPE {name} gauge")
            for labels, value in series:
                lines.append(f"{name}{self._format_labels(labels)} {value:g}")

        by_hist: dict[str, list[tuple[tuple, list[float]]]] = defaultdict(list)
        for (name, labels), buckets in histograms.items():
            by_hist[name].append((labels, buckets))
        for name, series in sorted(by_hist.items()):
            lines.append(f"# TYPE {name} histogram")
            for labels, buckets in series:
                cumulative = 0.0
                for i, upper in enumerate(LATENCY_BUCKETS):
                    cumulative += buckets[i]
                    le = 'le="{}"'.format(upper)
                    rendered = self._format_labels(labels, le)
                    lines.append(f"{name}_bucket{rendered} {cumulative:g}")
                cumulative += buckets[-1]
                rendered = self._format_labels(labels, 'le="+Inf"')
                lines.append(f"{name}_bucket{rendered} {cumulative:g}")
                key = (name, labels)
                lines.append(f"{name}_sum{self._format_labels(labels)} {sums.get(key, 0.0):g}")
                lines.append(f"{name}_count{self._format_labels(labels)} {counts.get(key, 0)}")

        lines.append("# TYPE aegisproxy_uptime_seconds gauge")
        lines.append(f"aegisproxy_uptime_seconds {time.time() - self.started_at:g}")
        return "\n".join(lines) + "\n"

    def snapshot(self) -> dict[str, Any]:
        """JSON-shaped view for the dashboard's live tiles."""
        with self._lock:
            counters = {
                _series_name(name, labels): value
                for (name, labels), value in self._counters.items()
            }
            gauges = {
                _series_name(name, labels): value
                for (name, labels), value in self._gauges.items()
            }
            latency = {}
            for (name, labels), buckets in self._histograms.items():
                key = (name, labels)
                count = self._hist_counts.get(key, 0)
                latency[_series_name(name, labels)] = {
                    "count": count,
                    "avg_ms": round(self._hist_sums.get(key, 0.0) / count, 2) if count else 0.0,
                    "p50_ms": _quantile(buckets, 0.50),
                    "p95_ms": _quantile(buckets, 0.95),
                    "p99_ms": _quantile(buckets, 0.99),
                }
        return {
            "uptime_seconds": round(time.time() - self.started_at, 1),
            "counters": counters,
            "gauges": gauges,
            "latency": latency,
        }

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._histograms.clear()
            self._hist_sums.clear()
            self._hist_counts.clear()


def _quantile(buckets: list[float], q: float) -> float:
    """Bucket-boundary estimate of a quantile (upper bound of its bucket)."""
    total = sum(buckets)
    if total == 0:
        return 0.0
    target = total * q
    cumulative = 0.0
    for i, upper in enumerate(LATENCY_BUCKETS):
        cumulative += buckets[i]
        if cumulative >= target:
            return float(upper)
    return float(LATENCY_BUCKETS[-1])


def _escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _series_name(name: str, labels: tuple) -> str:
    if not labels:
        return name
    return name + "{" + ",".join(f"{k}={v}" for k, v in labels) + "}"


# Module-level singleton - one process, one registry.
registry = MetricsRegistry()


def record_request(
    *,
    tier: str,
    model: str,
    provider: str,
    cache_hit: bool,
    status: str,
    latency_ms: float,
    prompt_tokens: int,
    completion_tokens: int,
    cost_usd: float,
    saved_usd: float,
) -> None:
    """One call from the request path - keeps metric names in one place."""
    registry.inc("aegisproxy_requests_total", tier=tier, status=status,
                 cache=("hit" if cache_hit else "miss"))
    registry.inc("aegisproxy_tokens_total", prompt_tokens, kind="prompt", model=model)
    registry.inc("aegisproxy_tokens_total", completion_tokens, kind="completion", model=model)
    registry.inc("aegisproxy_cost_usd_total", cost_usd, model=model, provider=provider)
    registry.inc("aegisproxy_savings_usd_total", saved_usd,
                 source=("cache" if cache_hit else "routing"))
    registry.observe("aegisproxy_request_latency_ms", latency_ms, tier=tier,
                     cache=("hit" if cache_hit else "miss"))


__all__ = ["LATENCY_BUCKETS", "MetricsRegistry", "record_request", "registry"]
