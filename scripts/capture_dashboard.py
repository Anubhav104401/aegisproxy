"""Capture the console screenshots used in README.md.

Real screenshots of a real running gateway - not mockups. Run it against a
populated instance and it overwrites the images in docs/assets/ in place, so
the README never drifts from what the product actually looks like.

    docker compose up -d
    docker compose exec app python -m scripts.seed_demo --days 7 --requests 1400
    python scripts/capture_dashboard.py

Needs Playwright on the host (not in the container - it drives a browser):

    pip install playwright && playwright install chromium
"""

from __future__ import annotations

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:8000/dashboard"
OUT = Path("docs/assets")

# Wide enough that the sidebar plus a full-width chart both fit, and the
# tables do not collapse into their mobile layout.
VIEWPORT = {"width": 1680, "height": 1000}
SCALE = 1.5  # crisp on a HiDPI display without tripling the file size

# The console remembers its theme in localStorage. Dark is what the product
# ships as on a dark OS and it reproduces better in a README on either theme.
PREFS = '{"theme":"dark","range":"7d","autoRefresh":false,"refreshSeconds":10}'

# (hash, filename, description) - autoRefresh is off so nothing repaints
# mid-capture and produces a half-rendered chart.
# (hash, filename, ready-selector, description)
#
# The ready-selector matters. Waiting a fixed number of milliseconds looks
# like it works and then silently captures a half-rendered page - the first
# run of this script produced a completely blank Cache page that way, while
# the endpoint behind it was answering in 0.1s. Wait for rendered evidence,
# not for a timer.
PAGES = [
    ("overview", "console-overview.png", "#kpi-row .kpi",
     "KPIs, traffic timeline, model mix"),
    ("router", "console-router-iq.png", "#ml-card .stat-row",
     "model card, confusion matrix, bandit arms"),
    ("cache", "console-cache.png", "#cache-kpis .kpi",
     "hit rate, similarity histogram, pointer explorer"),
    ("costs", "console-costs.png", "#cost-kpis .kpi",
     "spend vs baseline, per-model economics"),
    ("history", "console-history.png", "#tbl-history tbody tr",
     "the durable request record"),
    ("system", "console-system.png", "#sys-components .card",
     "component health and provider circuits"),
]

# Deliberately unusual, so it misses the semantic cache and the capture
# shows a genuine fresh provider call. A cache hit is a fine outcome but a
# confusing hero image: `_serve_cache_hit` omits X-Model-Served, so the
# "answered by" tile falls back to the model the router *chose* rather than
# whatever originally produced the cached text.
PLAYGROUND_PROMPT = (
    "Explain why a bloom filter would be a poor fit for deduplicating "
    "billing events, and what you would use instead."
)


def settle(page, ms: int = 2600) -> None:
    """Let fetches land and Chart.js finish its 350 ms animation."""
    try:
        page.wait_for_load_state("networkidle", timeout=12000)
    except Exception:
        pass
    page.wait_for_timeout(ms)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=SCALE,
            color_scheme="dark",
        )
        # Seed preferences before any script runs, so the first paint is
        # already dark and on the right range - no flash, no re-render.
        ctx.add_init_script(
            f"try{{localStorage.setItem('aegis.prefs','{PREFS}');}}catch(e){{}}"
        )
        page = ctx.new_page()

        page.goto(BASE, wait_until="domcontentloaded")
        settle(page, 4000)  # first load also boots the app and fetches health

        for slug, filename, ready, note in PAGES:
            # A hash change is enough - the console listens for hashchange and
            # re-renders. A full reload just re-pays the boot cost.
            page.goto(f"{BASE}/#{slug}", wait_until="domcontentloaded")
            page.wait_for_selector(ready, timeout=45000)
            settle(page, 1800)  # let Chart.js finish its 350ms animation
            page.screenshot(path=str(OUT / filename))
            print(f"  {filename:<26} {note}")

        # ---- the live playground -------------------------------------
        # This is the one that matters: it proves the console sends a REAL
        # request rather than simulating one, so it has to be driven, not
        # just navigated to.
        page.goto(f"{BASE}/#router", wait_until="domcontentloaded")
        page.wait_for_selector("#ml-card .stat-row", timeout=45000)
        settle(page, 1200)

        page.fill("#explain-input", PLAYGROUND_PROMPT)
        page.click('[data-action="explain"]')

        # Wait for a real provider round trip, then for the classifier detail.
        page.wait_for_selector("#answer-out .answer", timeout=180000)
        page.wait_for_selector("#explain-out .explain-grid", timeout=60000)
        page.wait_for_timeout(1200)

        card = page.query_selector("#explain-input >> xpath=ancestor::div[@class='card']")
        if card is not None:
            card.screenshot(path=str(OUT / "console-playground-live.png"))
        else:  # layout changed - fall back to the viewport rather than failing
            page.screenshot(path=str(OUT / "console-playground-live.png"))
        print(f"  {'console-playground-live.png':<26} a real request, answered")

        browser.close()

    print(f"\nwrote {len(PAGES) + 2} images to {OUT}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
