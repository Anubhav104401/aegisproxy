"""Measure what context compression actually buys, and what it costs.

Compression was carried into v2 unmeasured. It trades an extra LLM call
(to summarise older turns) for a smaller prompt on the main call, so
whether it is worth running is an empirical question with three parts:

* **Token reduction** - how much smaller is the prompt?
* **Net economics** - the summarisation call is not free. On a cheap
  primary model a compression that saves 40% of prompt tokens can cost
  more than it saves.
* **Added latency** - a second round trip before the real one.

Run it::

    docker compose run --rm app python -m benchmarks.compression
    docker compose run --rm app python -m benchmarks.compression --live

Without ``--live`` the summariser is stubbed, so token accounting and the
break-even analysis run offline for free. ``--live`` uses the configured
provider and reports real summary quality and latency.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any

from app.catalog import ModelCatalog
from app.compressor import compress_context_with_metadata, count_tokens, should_compress
from app.config import get_settings

FIXTURES = Path("tests/fixtures/compression_test_conversations.json")


class StubSummariser:
    """Stands in for the summarisation call, so token maths runs offline.

    Produces a summary proportional to the input, which is what a real
    summariser does on average - the point is to measure the *accounting*,
    not to simulate model quality.
    """

    def __init__(self, ratio: float = 0.25) -> None:
        self.ratio = ratio
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def simple_completion(self, messages, model, **kwargs) -> dict[str, Any]:
        self.calls += 1
        source = "\n".join(m.get("content", "") or "" for m in messages)
        prompt_tokens = count_tokens([{"content": source}], "gpt-3.5-turbo")
        words = source.split()
        summary = " ".join(words[: max(12, int(len(words) * self.ratio))])
        completion_tokens = count_tokens([{"content": summary}], "gpt-3.5-turbo")

        self.prompt_tokens += prompt_tokens
        self.completion_tokens += completion_tokens
        return {
            "choices": [{"message": {"content": summary}}],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
            "compression_metadata": {
                "model": model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
        }


def synthetic_conversation(turns: int, words_per_turn: int = 120) -> list[dict]:
    """A long conversation, since the bundled fixtures are mostly short."""
    filler = ("The service returns a 500 when the upstream connection pool is "
              "exhausted under load and the retry budget has already been spent. ")
    body = (filler * ((words_per_turn // len(filler.split())) + 1))
    messages = [{"role": "system", "content": "You are a debugging assistant."}]
    for i in range(turns):
        role = "user" if i % 2 == 0 else "assistant"
        messages.append({"role": role, "content": f"Turn {i}. {body}"})
    return messages


async def measure_one(name: str, messages: list[dict], settings, catalog,
                      client) -> dict[str, Any]:
    model = settings.compress_summary_model
    before = count_tokens(messages, model)
    eligible = should_compress(messages, model, settings)

    started = time.perf_counter()
    compressed, metadata = await compress_context_with_metadata(
        messages, model, client, settings
    )
    elapsed_ms = (time.perf_counter() - started) * 1000
    after = count_tokens(compressed, model)

    saved = before - after
    summary_prompt = metadata.get("summary_prompt_tokens", 0) or 0
    summary_completion = metadata.get("summary_completion_tokens", 0) or 0

    # The two sides are priced at DIFFERENT models, which is the whole point
    # of the trade and easy to get wrong:
    #
    #   value  = tokens the *primary* model no longer has to read, at its
    #            input rate
    #   cost   = what the *summariser* spent, at COMPRESS_SUMMARY_MODEL's
    #            rates - a deliberately cheap model
    #
    # Pricing both at the primary model's rate makes compression look
    # permanently unprofitable, because the summariser reads the very
    # history it is compressing.
    from app.costs import get_rates

    primary = catalog.get(catalog.policy.baseline_model)
    primary_in = primary.input_per_1m if primary else 2.50

    summary_in, summary_out = get_rates(settings.compress_summary_model)

    value_saved = saved * primary_in / 1e6
    cost_incurred = (summary_prompt * summary_in + summary_completion * summary_out) / 1e6

    return {
        "name": name,
        "priced_against": catalog.policy.baseline_model,
        "summariser": settings.compress_summary_model,
        "turns": len(messages),
        "eligible": eligible,
        "compressed": bool(metadata.get("compressed")),
        "tokens_before": before,
        "tokens_after": after,
        "tokens_saved": saved,
        "reduction_pct": round(saved / before * 100, 1) if before else 0.0,
        "summary_prompt_tokens": summary_prompt,
        "summary_completion_tokens": summary_completion,
        "value_saved_usd": round(value_saved, 8),
        "summary_cost_usd": round(cost_incurred, 8),
        "net_usd": round(value_saved - cost_incurred, 8),
        "latency_ms": round(elapsed_ms, 1),
    }


async def run(live: bool) -> dict[str, Any]:
    settings = get_settings()
    catalog = ModelCatalog(settings.model_catalog_path, settings)

    if live:
        from app.proxy import ProxyClient
        client: Any = ProxyClient(settings, catalog=catalog)
        mode = "live"
    else:
        client = StubSummariser()
        mode = "stub"

    cases: list[tuple[str, list[dict]]] = []
    if FIXTURES.exists():
        for fixture in json.loads(FIXTURES.read_text(encoding="utf-8")):
            cases.append((fixture["id"], fixture["messages"]))
    for turns in (8, 20, 40, 80):
        cases.append((f"synthetic_{turns}_turns", synthetic_conversation(turns)))

    results = []
    for name, messages in cases:
        try:
            results.append(await measure_one(name, messages, settings, catalog, client))
        except Exception as exc:  # noqa: BLE001
            results.append({"name": name, "error": str(exc)})

    applied = [r for r in results if r.get("compressed")]
    from app.costs import get_rates

    baseline_spec = catalog.get(catalog.policy.baseline_model)
    summary = {
        "mode": mode,
        "summary_model": settings.compress_summary_model,
        "summary_rates": list(get_rates(settings.compress_summary_model)),
        "baseline_model": catalog.policy.baseline_model,
        "baseline_input_rate": baseline_spec.input_per_1m if baseline_spec else 2.50,
        "threshold_tokens": settings.compress_threshold,
        "min_turns": settings.compress_min_turns,
        "keep_recent": settings.compress_keep_recent,
        "cases": len(results),
        "compressed_cases": len(applied),
        "median_reduction_pct": round(
            statistics.median([r["reduction_pct"] for r in applied]), 1
        ) if applied else 0.0,
        "total_tokens_saved": sum(r["tokens_saved"] for r in applied),
        "total_value_saved_usd": round(sum(r["value_saved_usd"] for r in applied), 6),
        "total_summary_cost_usd": round(sum(r["summary_cost_usd"] for r in applied), 6),
        "net_usd": round(sum(r["net_usd"] for r in applied), 6),
        "net_positive_cases": sum(1 for r in applied if r["net_usd"] > 0),
        "median_latency_ms": round(
            statistics.median([r["latency_ms"] for r in applied]), 1
        ) if applied else 0.0,
        "results": results,
    }
    return summary


def render(report: dict[str, Any]) -> None:
    print(f"\nContext compression — {report['mode']} mode")
    print(f"summariser={report['summary_model']}  threshold={report['threshold_tokens']} tok  "
          f"min_turns={report['min_turns']}  keep_recent={report['keep_recent']}\n")

    header = f"{'case':<28}{'turns':>6}{'before':>9}{'after':>8}{'saved':>8}{'  reduction':>12}{'net $':>12}"
    print(header)
    print("-" * len(header))
    for row in report["results"]:
        if "error" in row:
            print(f"{row['name']:<28}  ERROR: {row['error'][:60]}")
            continue
        marker = "" if row["compressed"] else "  (skipped)"
        print(f"{row['name']:<28}{row['turns']:>6}{row['tokens_before']:>9}"
              f"{row['tokens_after']:>8}{row['tokens_saved']:>8}"
              f"{row['reduction_pct']:>11.1f}%{row['net_usd']:>12.6f}{marker}")

    print(f"\ncompressed {report['compressed_cases']}/{report['cases']} cases")
    if report["compressed_cases"]:
        print(f"  median reduction     {report['median_reduction_pct']}%")
        print(f"  tokens saved         {report['total_tokens_saved']:,}")
        print(f"  value of saving      ${report['total_value_saved_usd']:.6f}")
        print(f"  summarisation cost   ${report['total_summary_cost_usd']:.6f}")
        print(f"  NET                  ${report['net_usd']:.6f}"
              f"   ({report['net_positive_cases']}/{report['compressed_cases']} cases net-positive)")
        print(f"  median added latency {report['median_latency_ms']} ms")
        if report["net_usd"] <= 0:
            print("\n  Compression is NOT paying for itself on this workload.")
            print("  Raise COMPRESS_THRESHOLD so it only fires on genuinely long")
            print("  conversations, or point COMPRESS_SUMMARY_MODEL at a cheaper model.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--live", action="store_true",
                        help="use the real provider instead of a stubbed summariser")
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    args = parser.parse_args()

    report = asyncio.run(run(args.live))
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        render(report)


if __name__ == "__main__":
    main()
