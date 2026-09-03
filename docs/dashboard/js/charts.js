/* =====================================================================
   AegisProxy Console — chart factories (Chart.js 4)
   =====================================================================
   Charts read their colours from the CSS custom properties, so a theme
   switch repaints them with no second palette to keep in sync.
   ===================================================================== */

const Charts = (() => {
  const instances = new Map();

  const cssVar = (name, fallback = '#888') =>
    (getComputedStyle(document.documentElement).getPropertyValue(name) || fallback).trim();

  const palette = () => [
    cssVar('--c1'), cssVar('--c2'), cssVar('--c3'), cssVar('--c4'),
    cssVar('--c5'), cssVar('--c6'), cssVar('--c7'), cssVar('--c8'),
  ];

  function alpha(color, a) {
    const c = color.trim();
    if (c.startsWith('#')) {
      const hex = c.length === 4
        ? c.slice(1).split('').map(x => x + x).join('')
        : c.slice(1);
      const n = parseInt(hex, 16);
      return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
    }
    return c;
  }

  function baseOptions() {
    const text = cssVar('--text-2');
    const grid = cssVar('--border');
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: {
          display: true,
          position: 'bottom',
          labels: {
            color: text, boxWidth: 9, boxHeight: 9, usePointStyle: true,
            pointStyle: 'circle', padding: 14, font: { size: 11.5 },
          },
        },
        tooltip: {
          backgroundColor: cssVar('--surface'),
          titleColor: cssVar('--text'),
          bodyColor: cssVar('--text-2'),
          borderColor: cssVar('--border-2'),
          borderWidth: 1,
          padding: 10,
          cornerRadius: 8,
          displayColors: true,
          boxWidth: 8, boxHeight: 8, usePointStyle: true,
          titleFont: { size: 12, weight: '600' },
          bodyFont: { size: 11.5 },
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: cssVar('--text-3'), font: { size: 10.5 }, maxRotation: 0, autoSkipPadding: 18 }, border: { color: grid } },
        y: { beginAtZero: true, grid: { color: grid, drawTicks: false }, ticks: { color: cssVar('--text-3'), font: { size: 10.5 }, padding: 6 }, border: { display: false } },
      },
      animation: { duration: 350 },
    };
  }

  const observers = new Map();

  function mount(id, config) {
    const canvas = document.getElementById(id);
    if (!canvas || typeof Chart === 'undefined') return null;
    destroy(id);
    const chart = new Chart(canvas, config);
    instances.set(id, chart);
    watchSize(id, canvas, chart);
    return chart;
  }

  /* Chart.js measures its container once, at construction. A late web font,
     a scrollbar appearing, or a grid settling after first paint all change
     that measurement afterwards - which is how a doughnut ends up rendered
     as a one-pixel sliver. Observing the container and calling resize()
     fixes it at the source instead of guessing at a setTimeout. */
  function watchSize(id, canvas, chart) {
    const container = canvas.parentElement;
    if (!container || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      if (!instances.has(id)) return;
      const { width, height } = container.getBoundingClientRect();
      if (width > 0 && height > 0) chart.resize();
    });
    observer.observe(container);
    observers.set(id, observer);
  }

  function destroy(id) {
    const observer = observers.get(id);
    if (observer) { observer.disconnect(); observers.delete(id); }
    const existing = instances.get(id);
    if (existing) { existing.destroy(); instances.delete(id); }
  }

  function destroyAll() {
    observers.forEach(o => o.disconnect());
    observers.clear();
    instances.forEach(c => c.destroy());
    instances.clear();
  }

  /* Bucket keys arrive as ISO-ish strings; show only what distinguishes
     them at the current granularity. */
  function labelFor(bucket) {
    if (!bucket) return '';
    if (bucket.includes('T')) {
      // "2026-09-03T14:00" -> "09/03 14:00"
      const [date, time] = bucket.split('T');
      return `${date.slice(5).replace('-', '/')} ${time}`;
    }
    // "2026-09-03" -> "09/03"
    const parts = bucket.split('-');
    return parts.length === 3 ? `${parts[1]}/${parts[2]}` : bucket;
  }

  /* ---------- specific charts ---------- */

  function traffic(id, points, mode) {
    const labels = points.map(p => labelFor(p.bucket));
    const opts = baseOptions();
    let datasets;

    if (mode === 'cost') {
      datasets = [
        { label: 'Baseline (no proxy)', data: points.map(p => p.baseline_usd),
          borderColor: cssVar('--text-3'), backgroundColor: alpha(cssVar('--text-3'), .08),
          borderDash: [5, 4], fill: true, tension: .3, pointRadius: 0, borderWidth: 1.5 },
        { label: 'Actual spend', data: points.map(p => p.cost_usd),
          borderColor: cssVar('--c3'), backgroundColor: alpha(cssVar('--c3'), .18),
          fill: true, tension: .3, pointRadius: 0, borderWidth: 2 },
      ];
      opts.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label}: ${UI.usd(c.parsed.y)}` };
    } else if (mode === 'latency') {
      datasets = [{
        label: 'Avg latency', data: points.map(p => p.avg_latency_ms),
        borderColor: cssVar('--c4'), backgroundColor: alpha(cssVar('--c4'), .15),
        fill: true, tension: .3, pointRadius: 0, borderWidth: 2,
      }];
      opts.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label}: ${UI.ms(c.parsed.y)}` };
    } else if (mode === 'tokens') {
      datasets = [{
        label: 'Tokens', data: points.map(p => p.tokens),
        backgroundColor: alpha(cssVar('--c2'), .75), borderRadius: 3, borderWidth: 0,
      }];
      return mount(id, { type: 'bar', data: { labels, datasets }, options: opts });
    } else {
      datasets = [
        { label: 'Cache hits', data: points.map(p => p.cache_hits),
          backgroundColor: alpha(cssVar('--c2'), .85), borderRadius: 3, stack: 's' },
        { label: 'Upstream calls', data: points.map(p => p.cache_misses),
          backgroundColor: alpha(cssVar('--c1'), .85), borderRadius: 3, stack: 's' },
      ];
      opts.scales.y.stacked = true;
      opts.scales.x.stacked = true;
      return mount(id, { type: 'bar', data: { labels, datasets }, options: opts });
    }

    return mount(id, { type: 'line', data: { labels, datasets }, options: opts });
  }

  function donut(id, labels, values, { formatter } = {}) {
    const colors = palette();
    const opts = baseOptions();
    delete opts.scales;
    opts.cutout = '62%';
    opts.plugins.tooltip.callbacks = {
      label: (c) => {
        const total = c.dataset.data.reduce((a, b) => a + b, 0) || 1;
        const shown = formatter ? formatter(c.parsed) : UI.compact(c.parsed);
        return ` ${c.label}: ${shown} (${(c.parsed / total * 100).toFixed(1)}%)`;
      },
    };
    return mount(id, {
      type: 'doughnut',
      data: {
        labels,
        datasets: [{
          data: values,
          backgroundColor: labels.map((_, i) => colors[i % colors.length]),
          borderColor: cssVar('--surface'),
          borderWidth: 2, hoverOffset: 6,
        }],
      },
      options: opts,
    });
  }

  function bars(id, labels, values, { label = '', horizontal = false, color = '--c1', formatter } = {}) {
    const opts = baseOptions();
    opts.indexAxis = horizontal ? 'y' : 'x';
    opts.plugins.legend.display = false;
    if (formatter) opts.plugins.tooltip.callbacks = { label: (c) => ` ${formatter(horizontal ? c.parsed.x : c.parsed.y)}` };
    return mount(id, {
      type: 'bar',
      data: {
        labels,
        datasets: [{
          label, data: values,
          backgroundColor: alpha(cssVar(color), .8),
          borderRadius: 4, borderWidth: 0, maxBarThickness: 34,
        }],
      },
      options: opts,
    });
  }

  function spend(id, points) {
    const opts = baseOptions();
    opts.plugins.tooltip.callbacks = { label: (c) => `${c.dataset.label}: ${UI.usd(c.parsed.y)}` };
    return mount(id, {
      type: 'line',
      data: {
        labels: points.map(p => labelFor(p.bucket)),
        datasets: [
          { label: 'Baseline — every call on the frontier model',
            data: points.map(p => p.baseline_usd),
            borderColor: cssVar('--text-3'), backgroundColor: alpha(cssVar('--text-3'), .10),
            borderDash: [6, 4], fill: true, tension: .28, pointRadius: 0, borderWidth: 1.5 },
          { label: 'Actual spend with AegisProxy',
            data: points.map(p => p.actual_usd),
            borderColor: cssVar('--c2'), backgroundColor: alpha(cssVar('--c2'), .22),
            fill: true, tension: .28, pointRadius: 0, borderWidth: 2.2 },
        ],
      },
      options: opts,
    });
  }

  function spark(id, values, color = '--c1') {
    const canvas = document.getElementById(id);
    if (!canvas || typeof Chart === 'undefined' || !values || values.length < 2) return null;
    return mount(id, {
      type: 'line',
      data: {
        labels: values.map((_, i) => i),
        datasets: [{
          data: values,
          borderColor: cssVar(color),
          backgroundColor: alpha(cssVar(color), .16),
          fill: true, tension: .35, pointRadius: 0, borderWidth: 1.6,
        }],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { enabled: false } },
        scales: { x: { display: false }, y: { display: false } },
        animation: false,
      },
    });
  }

  return { mount, destroy, destroyAll, traffic, donut, bars, spend, spark,
           labelFor, palette, cssVar, alpha };
})();
