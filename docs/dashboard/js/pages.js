/* =====================================================================
   AegisProxy Console — page renderers
   =====================================================================
   One render function per page. Each fetches exactly what it needs and
   fails soft: a panel that cannot load shows why, and the rest of the
   page still renders.
   ===================================================================== */

const Pages = (() => {

  const $ = (id) => document.getElementById(id);

  function fail(el, err) {
    if (!el) return;
    el.innerHTML = UI.empty('Could not load', err.message || String(err), 'alert');
  }

  /* ═══════════════════════════════════════════════════════════════════
     OVERVIEW
     ═══════════════════════════════════════════════════════════════════ */

  async function overview(state) {
    const [ov, series, act] = await Promise.all([
      API.overview(state.range),
      API.timeseries(state.range),
      API.activity(24),
    ]);
    state.cache.series = series.points;

    const k = ov.kpis, d = ov.deltas;
    $('kpi-row').innerHTML = [
      UI.kpi({ label: 'Requests served', value: UI.compact(k.total_requests),
        deltaValue: d.total_requests, hint: `${UI.compact(k.cache_hits)} from cache`,
        sparkId: 'sp-req', tooltip: 'Cache hits and upstream calls combined' }),
      UI.kpi({ label: 'Cache hit rate', value: UI.pct(k.cache_hit_rate),
        deltaValue: d.cache_hit_rate, hint: 'semantic + exact', sparkId: 'sp-hit' }),
      UI.kpi({ label: 'Spend', value: UI.usd(k.total_cost_usd),
        deltaValue: d.total_cost_usd, invertDelta: true,
        hint: `${UI.usd(k.avg_cost_per_request)} / request`, sparkId: 'sp-cost' }),
      UI.kpi({ label: 'Saved', value: UI.usd(k.total_saved_usd),
        deltaValue: d.total_saved_usd,
        hint: `${k.savings_pct}% below baseline`, sparkId: 'sp-save',
        tooltip: 'Versus routing every request to the frontier model with no cache' }),
      UI.kpi({ label: 'p95 latency', value: UI.ms(k.p95_latency_ms),
        deltaValue: d.avg_latency_ms, invertDelta: true,
        hint: `p50 ${UI.ms(k.p50_latency_ms)} · p99 ${UI.ms(k.p99_latency_ms)}`, sparkId: 'sp-lat' }),
      UI.kpi({ label: 'Errors', value: UI.num(k.errors),
        hint: `${UI.pct(k.error_rate)} of traffic · ${k.escalations} escalations` }),
    ].join('');

    const pts = series.points;
    Charts.spark('sp-req', pts.map(p => p.requests), '--c1');
    Charts.spark('sp-hit', pts.map(p => p.hit_rate), '--c2');
    Charts.spark('sp-cost', pts.map(p => p.cost_usd), '--c3');
    Charts.spark('sp-save', pts.map(p => p.saved_usd), '--c6');
    Charts.spark('sp-lat', pts.map(p => p.avg_latency_ms), '--c4');

    $('traffic-sub').textContent = `${pts.length} ${series.bucket} buckets`;
    if (pts.length) {
      Charts.traffic('ch-traffic', pts, state.trafficMode);
    } else {
      $('ch-traffic').closest('.card-body').innerHTML =
        UI.empty('No traffic yet', 'Send a request to /v1/chat/completions and this fills in.', 'chart');
    }

    /* -- tier + model mix -- */
    const [routerData, models, savings] = await Promise.all([
      API.routerStats(state.range).catch(() => null),
      API.models(state.range).catch(() => null),
      API.savings(state.range).catch(() => null),
    ]);

    if (routerData?.tiers?.length) {
      Charts.donut('ch-tiers',
        routerData.tiers.map(t => t.tier || 'unknown'),
        routerData.tiers.map(t => t.requests));
    }
    if (models?.models?.length) {
      const top = models.models.slice(0, 7);
      Charts.donut('ch-models', top.map(m => UI.shortModel(m.model)), top.map(m => m.requests));
      state.cache.models = models.models.map(m => m.model);
    }
    if (savings?.breakdown) {
      const nonZero = savings.breakdown.filter(b => b.usd > 0);
      if (nonZero.length) {
        Charts.donut('ch-savings', nonZero.map(b => b.source), nonZero.map(b => b.usd),
          { formatter: UI.usd });
      } else {
        $('ch-savings').closest('.card-body').innerHTML =
          UI.empty('Nothing saved yet', 'Savings accrue once requests are cached or routed to cheaper models.', 'chart');
      }
    }

    renderFeed(act.records);
    $('feed-sub').textContent = `${act.total} total`;
    $('badge-live').textContent = UI.compact(act.total);

    UI.table($('tbl-recent'), recentColumns(), act.records.slice(0, 10), {
      emptyTitle: 'No requests yet',
      onRow: (row) => showRequest(row.request_id),
    });
  }

  function renderFeed(records) {
    const host = $('activity-feed');
    if (!records?.length) {
      host.innerHTML = UI.empty('Waiting for traffic', 'Requests appear here the moment they are served.');
      return;
    }
    host.innerHTML = records.map(r => `
      <div class="feed-item" data-req="${UI.esc(r.request_id)}">
        <span class="health-dot ${r.status === 'success' ? 'ok' : 'bad'}"></span>
        ${UI.tierBadge(r.tier)}
        <span class="txt">${UI.esc(r.prompt_preview || UI.shortModel(r.model_used))}</span>
        ${r.cache_hit ? UI.badge('HIT', 'ok') : ''}
        <span class="mono dim">${UI.ms(r.latency_ms)}</span>
        <span class="t">${UI.clock(r.timestamp)}</span>
      </div>`).join('');
    host.querySelectorAll('.feed-item').forEach(el =>
      el.addEventListener('click', () => showRequest(el.dataset.req)));
  }

  function recentColumns() {
    return [
      { label: 'Time', render: r => `<span class="mono dim">${UI.clock(r.timestamp)}</span>` },
      { label: 'Model', render: r => `<span class="mono">${UI.esc(UI.shortModel(r.model_used))}</span>` },
      { label: 'Tier', render: r => UI.tierBadge(r.tier) },
      { label: 'Category', render: r => `<span class="dim">${UI.esc(r.category || '—')}</span>` },
      { label: 'Cache', render: r => UI.cacheBadge(r.cache_hit) },
      { label: 'Latency', cls: 'num', render: r => UI.ms(r.latency_ms) },
      { label: 'Cost', cls: 'num', render: r => UI.usd(r.cost_usd) },
      { label: 'Saved', cls: 'num', render: r => `<span style="color:var(--ok)">${UI.usd(r.saved_usd)}</span>` },
      { label: 'Prompt', render: r => `<span class="dim">${UI.esc((r.prompt_preview || '').slice(0, 70))}</span>` },
    ];
  }

  /* ═══════════════════════════════════════════════════════════════════
     LIVE
     ═══════════════════════════════════════════════════════════════════ */

  async function live(state) {
    const [act, ov] = await Promise.all([API.activity(100), API.overview('1h')]);
    const k = ov.kpis;

    $('live-kpis').innerHTML = [
      UI.kpi({ label: 'Last hour', value: UI.compact(k.total_requests), hint: 'requests' }),
      UI.kpi({ label: 'Hit rate', value: UI.pct(k.cache_hit_rate), hint: 'last hour' }),
      UI.kpi({ label: 'Avg latency', value: UI.ms(k.avg_latency_ms), hint: `p95 ${UI.ms(k.p95_latency_ms)}` }),
      UI.kpi({ label: 'Spend', value: UI.usd(k.total_cost_usd), hint: `saved ${UI.usd(k.total_saved_usd)}` }),
    ].join('');

    $('live-sub').textContent = `showing ${act.records.length} of ${act.total}`;
    $('badge-live').textContent = UI.compact(act.total);

    UI.table($('tbl-live'), [
      { label: 'Time', render: r => `<span class="mono dim">${UI.clock(r.timestamp)}</span>` },
      { label: 'Status', render: r => UI.statusBadge(r.status) },
      { label: 'Model', render: r => `<span class="mono">${UI.esc(UI.shortModel(r.model_used))}</span>` },
      { label: 'Tier', render: r => UI.tierBadge(r.tier) },
      { label: 'Source', render: r => `<span class="badge">${UI.esc(r.route_source || '—')}</span>` },
      { label: 'Conf', cls: 'num', render: r => r.confidence != null ? UI.pct(r.confidence, 0) : '—' },
      { label: 'Cache', render: r => UI.cacheBadge(r.cache_hit) },
      { label: 'Latency', cls: 'num', render: r => UI.ms(r.latency_ms) },
      { label: 'Cost', cls: 'num', render: r => UI.usd(r.cost_usd) },
      { label: 'Prompt', render: r => `<span class="dim">${UI.esc((r.prompt_preview || '').slice(0, 60))}</span>` },
    ], act.records, {
      emptyTitle: 'No live traffic',
      emptyMessage: 'Requests show up here in real time as the gateway serves them.',
      onRow: (row) => showRequest(row.request_id),
    });
  }

  /* ═══════════════════════════════════════════════════════════════════
     HISTORY
     ═══════════════════════════════════════════════════════════════════ */

  async function history(state) {
    const f = state.historyFilters;
    const page = await API.history({
      limit: f.size, offset: f.offset,
      search: f.search, model: f.model, tier: f.tier,
      category: f.category, status: f.status,
      cache_hit: f.cacheHit,
    });

    UI.table($('tbl-history'), [
      { label: 'Time', render: r => `<span class="mono dim" title="${UI.esc(r.timestamp)}">${UI.ago(r.timestamp)}</span>` },
      { label: 'Status', render: r => UI.statusBadge(r.status) },
      { label: 'Model', render: r => `<span class="mono">${UI.esc(UI.shortModel(r.model_used))}</span>` },
      { label: 'Tier', render: r => UI.tierBadge(r.tier) },
      { label: 'Category', render: r => `<span class="dim">${UI.esc(r.category || '—')}</span>` },
      { label: 'Cache', render: r => UI.cacheBadge(r.cache_hit) },
      { label: 'Tokens', cls: 'num', render: r => UI.compact((r.prompt_tokens || 0) + (r.completion_tokens || 0)) },
      { label: 'Latency', cls: 'num', render: r => UI.ms(r.latency_ms) },
      { label: 'Cost', cls: 'num', render: r => UI.usd(r.cost_usd) },
      { label: 'Saved', cls: 'num', render: r => `<span style="color:var(--ok)">${UI.usd(r.saved_usd)}</span>` },
      { label: 'Prompt', render: r => `<span class="dim">${UI.esc((r.prompt_preview || '').slice(0, 60))}</span>` },
    ], page.records, {
      emptyTitle: 'No matching requests',
      emptyMessage: 'Adjust the filters, or send traffic through the gateway.',
      onRow: (row) => showRequest(row.request_id),
    });

    const from = page.total ? f.offset + 1 : 0;
    const to = f.offset + page.records.length;
    $('h-range').textContent = `${UI.num(from)}–${UI.num(to)} of ${UI.num(page.total)}`;
    $('h-prev').disabled = f.offset === 0;
    $('h-next').disabled = !page.has_more;

    /* Populate the model + category filters from what actually exists. */
    if (state.cache.models?.length) fillSelect($('h-model'), state.cache.models, 'All models', f.model);
    const cats = state.cache.categories;
    if (cats?.length) fillSelect($('h-category'), cats, 'All categories', f.category);
  }

  function fillSelect(select, values, allLabel, current) {
    if (!select || select.dataset.filled === values.join('|')) return;
    select.dataset.filled = values.join('|');
    select.innerHTML = `<option value="">${allLabel}</option>` +
      values.map(v => `<option value="${UI.esc(v)}"${v === current ? ' selected' : ''}>${UI.esc(UI.shortModel(v))}</option>`).join('');
  }

  /* ═══════════════════════════════════════════════════════════════════
     REQUEST DETAIL
     ═══════════════════════════════════════════════════════════════════ */

  async function showRequest(requestId) {
    UI.modal('Request detail', '<div class="skel" style="height:180px"></div>');
    let rec;
    try {
      rec = await API.historyOne(requestId);
    } catch (err) {
      UI.modal('Request detail', UI.empty('Not found', err.message, 'alert'));
      return;
    }

    const cells = [
      ['Tier', UI.tierBadge(rec.tier)],
      ['Category', rec.category || '—'],
      ['Confidence', rec.route_confidence != null ? UI.pct(rec.route_confidence) : '—'],
      ['Decided by', rec.route_source || '—'],
      ['Decision time', UI.ms(rec.route_latency_ms)],
      ['Escalated', rec.escalated ? 'yes' : 'no'],
    ].map(([k, v]) => `<div class="explain-cell"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');

    const body = `
      <div class="explain-grid">${cells}</div>

      <h4 style="margin:18px 0 8px;font-size:13px">Economics</h4>
      ${UI.statRows([
        ['Model requested', `<span class="mono">${UI.esc(rec.model_requested || '—')}</span>`],
        ['Model used', `<span class="mono">${UI.esc(rec.model_used || '—')}</span>`],
        ['Provider', UI.esc(rec.provider || '—')],
        ['Prompt / completion tokens', `${UI.num(rec.prompt_tokens)} / ${UI.num(rec.completion_tokens)}`],
        ['Cost', UI.usd(rec.cost_usd)],
        ['Baseline cost', UI.usd(rec.baseline_cost_usd)],
        ['Saved', `<span style="color:var(--ok)">${UI.usd(rec.saved_usd)}</span>`],
        ['Latency', UI.ms(rec.latency_ms)],
        ['Time to first token', rec.ttft_ms ? UI.ms(rec.ttft_ms) : '—'],
      ])}

      <h4 style="margin:18px 0 8px;font-size:13px">Cache &amp; compression</h4>
      ${UI.statRows([
        ['Cache', rec.cache_hit ? UI.badge('HIT', 'ok') : UI.badge('MISS')],
        ['Similarity', rec.similarity_score != null ? rec.similarity_score.toFixed(4) : '—'],
        ['Cache key', `<span class="mono dim">${UI.esc(rec.cache_key || '—')}</span>`],
        ['Compressed', rec.compressed ? `yes (ratio ${rec.compression_ratio})` : 'no'],
        ['Tokens saved by compression', UI.num(rec.tokens_saved)],
      ])}

      <h4 style="margin:18px 0 8px;font-size:13px">Routing reason</h4>
      <pre class="json">${UI.esc(rec.route_reason || 'not recorded')}</pre>

      ${rec.prompt_preview ? `<h4 style="margin:18px 0 8px;font-size:13px">Prompt (redacted preview)</h4>
      <pre class="json">${UI.esc(rec.prompt_preview)}</pre>` : ''}
      ${rec.response_preview ? `<h4 style="margin:18px 0 8px;font-size:13px">Response (redacted preview)</h4>
      <pre class="json">${UI.esc(rec.response_preview)}</pre>` : ''}

      ${rec.feedback?.length ? `<h4 style="margin:18px 0 8px;font-size:13px">Feedback</h4>
      ${UI.statRows(rec.feedback.map(f => [UI.ago(f.created_at), `score ${f.score}${f.label ? ` · label ${UI.esc(f.label)}` : ''}`]))}` : ''}
    `;

    const foot = `
      <span class="muted" style="margin-right:auto;font-size:12px">Was this routed well?</span>
      <button class="btn" data-feedback="-1" data-req="${UI.esc(requestId)}">👎 No</button>
      <button class="btn primary" data-feedback="1" data-req="${UI.esc(requestId)}">👍 Yes</button>
    `;
    UI.modal(`Request ${requestId.slice(0, 8)}…`, body, foot);
  }

  /* ═══════════════════════════════════════════════════════════════════
     ROUTER IQ
     ═══════════════════════════════════════════════════════════════════ */

  async function router(state) {
    const data = await API.routerStats(state.range);
    state.cache.categories = data.categories.map(c => c.category).filter(Boolean);

    const info = data.model_info || {};
    const training = data.training || {};
    const tier = training.tier || {};
    const ready = info.ready;

    $('ml-state').textContent = ready ? 'trained' : 'not trained';
    $('ml-state').className = 'badge ' + (ready ? 'ok' : 'warn');
    $('badge-router').textContent = ready
      ? (tier.val_accuracy ? UI.pct(tier.val_accuracy, 0) : 'on') : 'off';

    if (!ready) {
      $('ml-card').innerHTML = UI.empty(
        'No trained model loaded',
        'The router is falling back to keyword rules. Click Retrain to fit the classifier on the labelled prompt set.',
        'alert');
    } else {
      const baseline = training.rule_baseline || {};
      const lift = training.lift_vs_rules;
      $('ml-card').innerHTML = `
        ${UI.statRows([
          ['Artifact version', `<span class="mono">${UI.esc(info.version)}</span>`],
          ['Trained', UI.ago(info.trained_at)],
          ['Encoder', `<span class="mono">${UI.esc(info.embed_model)}</span>`],
          ['Input dimensions', `${UI.num(info.input_dim)} (${info.embed_dim} embedding + ${info.input_dim - info.embed_dim} structural)`],
          ['Training rows', UI.num(training.rows)],
          ['Test accuracy', `<strong>${tier.val_accuracy != null ? UI.pct(tier.val_accuracy) : '—'}</strong>`],
          ['Keyword-rule baseline', baseline.accuracy != null ? UI.pct(baseline.accuracy) : '—'],
          ['Lift over rules', lift != null ? `<strong style="color:${lift >= 0 ? 'var(--ok)' : 'var(--danger)'}">${lift >= 0 ? '+' : ''}${(lift * 100).toFixed(1)} pts</strong>` : '—'],
          ['Calibration temperature', tier.temperature ?? '—'],
          ['Expected calibration error', tier.expected_calibration_error != null ? tier.expected_calibration_error.toFixed(4) : '—'],
          ['Category head accuracy', training.category?.val_accuracy != null ? UI.pct(training.category.val_accuracy) : '—'],
          ['kNN exemplars', UI.num(info.exemplars)],
        ])}
        ${renderConfusion(tier)}
        ${renderTrainingCaveat(training)}`;
    }

    if (data.tiers?.length) {
      Charts.donut('ch-r-tiers', data.tiers.map(t => t.tier || '—'), data.tiers.map(t => t.requests));
    }
    if (data.categories?.length) {
      Charts.bars('ch-r-cats',
        data.categories.map(c => c.category || '—'),
        data.categories.map(c => c.requests),
        { horizontal: true, color: '--c2', formatter: v => `${UI.num(v)} requests` });
    }
    if (data.confidence_histogram?.some(b => b.count)) {
      Charts.bars('ch-r-conf',
        data.confidence_histogram.map(b => b.bucket),
        data.confidence_histogram.map(b => b.count),
        { color: '--c4', formatter: v => `${UI.num(v)} decisions` });
    }

    const arms = mergeArms(data.bandit?.arms, data.bandit_observed);
    UI.table($('tbl-bandit'), [
      { label: 'Model (arm)', render: a => `<span class="mono">${UI.esc(UI.shortModel(a.arm))}</span>` },
      { label: 'Pulls', cls: 'num', render: a => UI.num(a.pulls) },
      { label: 'Mean reward', cls: 'num', render: a => a.mean_reward != null ? a.mean_reward.toFixed(3) : '—' },
      { label: 'Avg cost', cls: 'num', render: a => a.avg_cost != null ? UI.usd(a.avg_cost) : '—' },
      { label: 'Avg latency', cls: 'num', render: a => a.avg_latency != null ? UI.ms(a.avg_latency) : '—' },
      { label: '', render: a => a.mean_reward != null
          ? `<div class="bar-track" style="width:80px"><div class="bar-fill ${a.mean_reward < 0 ? 'neg' : ''}" style="width:${Math.min(100, Math.abs(a.mean_reward) * 100)}%"></div></div>` : '' },
    ], arms, {
      emptyTitle: 'The bandit has not learned yet',
      emptyMessage: 'Arms populate after the gateway serves upstream requests and observes their cost and latency.',
    });

    UI.table($('tbl-sources'), [
      { label: 'Decided by', render: s => `<span class="badge accent">${UI.esc(s.source || '—')}</span>` },
      { label: 'Requests', cls: 'num', render: s => UI.num(s.requests) },
      { label: 'Avg confidence', cls: 'num', render: s => s.avg_confidence != null ? UI.pct(s.avg_confidence) : '—' },
      { label: 'Avg decision time', cls: 'num', render: s => UI.ms(s.avg_decision_ms) },
    ], data.sources, { emptyTitle: 'No routing decisions recorded yet' });

    const catalog = data.catalog?.models || [];
    UI.table($('tbl-catalog'), [
      { label: 'Model', render: m => `<span class="mono">${UI.esc(m.id)}</span>` },
      { label: 'Provider', render: m => UI.esc(m.provider) },
      { label: 'Tiers', render: m => m.tiers.map(t => UI.tierBadge(t)).join(' ') },
      { label: 'In / out per 1M', cls: 'num', render: m => {
          const price = `$${m.input_per_1m} / $${m.output_per_1m}`;
          return m.price_verified
            ? `<span title="Checked ${UI.esc(m.price_checked)} — ${UI.esc(m.price_source)}">${price}</span>`
            : `<span style="color:var(--warn)" title="Unverified estimate — ${UI.esc(m.price_source || 'no source recorded')}">${price} ⚠</span>`;
        } },
      { label: 'Price checked', render: m => m.price_verified
          ? `<span class="dim mono" style="font-size:11px">${UI.esc(m.price_checked)}</span>`
          : UI.badge('unverified', 'warn') },
      { label: 'Context', cls: 'num', render: m => UI.compact(m.context_window) },
      { label: 'Quality prior', cls: 'num', render: m => m.quality.toFixed(2) },
      { label: 'Typical latency', cls: 'num', render: m => UI.ms(m.typical_latency_ms) },
      { label: 'Kind', render: m => m.reasoning
          ? UI.badge('reasoning', 'warn')
          : '<span class="dim">standard</span>' },
      { label: 'Status', render: m => m.available
          ? UI.badge('available', 'ok')
          : `<span class="badge" title="Set ${UI.esc(m.provider_key || 'the provider key')} to enable">no key</span>` },
    ], catalog, { emptyTitle: 'Catalog not loaded' });

    const unverified = catalog.filter(m => m.available && !m.price_verified);
    const catalogCard = $('tbl-catalog').closest('.card');
    const catalogSub = catalogCard.querySelector('.sub');
    if (catalogSub) {
      catalogSub.innerHTML = unverified.length
        ? `candidate pool · <span style="color:var(--warn)">${unverified.length} price${
            unverified.length > 1 ? 's' : ''} unverified</span>`
        : 'candidate pool and pricing · all prices verified';
    }

    const escalation = data.escalation || {};
    $('tbl-sources').closest('.card').querySelector('.sub').textContent =
      escalation.total ? `${escalation.escalated} escalations (${UI.pct(escalation.rate)})` : 'who made the call';
  }

  function mergeArms(configured, observed) {
    const byArm = new Map();
    (configured || []).forEach(a => byArm.set(a.arm, { ...a }));
    (observed || []).forEach(o => {
      const existing = byArm.get(o.arm) || { arm: o.arm, pulls: 0 };
      byArm.set(o.arm, { ...existing, ...o, pulls: o.pulls ?? existing.pulls });
    });
    return [...byArm.values()].filter(a => a.pulls > 0).sort((a, b) => b.pulls - a.pulls);
  }

  /* The bundled benchmark is templated and short. Showing accuracy without
     that context is how a demo number becomes a production claim, so the
     caveat travels with the number rather than living only in the README. */
  function renderTrainingCaveat(training) {
    const dataset = training.dataset || '';
    const isBundled = dataset.includes('prompts_labeled.json');
    if (!isBundled) {
      return `<div class="dim" style="margin-top:14px;font-size:11.5px">
        Trained on <span class="mono">${UI.esc(dataset || 'a custom dataset')}</span>
        (${UI.num(training.rows)} rows).</div>`;
    }
    return `<div style="margin-top:14px;padding:11px 13px;border-radius:var(--r-sm);
                background:var(--warn-soft);border-left:3px solid var(--warn);font-size:11.5px">
      <strong style="color:var(--warn)">Benchmark numbers, not production numbers.</strong>
      <div class="muted" style="margin-top:4px;line-height:1.5">
        The bundled set is templated: median 7 words, max 13, no multi-turn or multi-line
        prompts, and 46% of it shares 20 three-word prefixes. The <strong>lift over the
        keyword baseline</strong> is the meaningful figure &mdash; both policies saw the same
        easy data. Retrain on your own traffic
        (<span class="mono">--with-feedback</span>) for an accuracy you can act on.
      </div>
    </div>`;
  }

  function renderConfusion(tier) {
    if (!tier.confusion?.length) return '';
    const labels = Object.keys(tier.per_class || {});
    if (!labels.length) return '';
    const max = Math.max(...tier.confusion.flat(), 1);
    const size = labels.length + 1;
    let cells = '<div class="cell hdr"></div>' +
      labels.map(l => `<div class="cell hdr">pred ${UI.esc(l)}</div>`).join('');
    tier.confusion.forEach((row, i) => {
      cells += `<div class="cell hdr">true ${UI.esc(labels[i] || i)}</div>`;
      row.forEach((v, j) => {
        const intensity = (v / max) * 0.85 + 0.06;
        const correct = i === j;
        cells += `<div class="cell" style="background:${correct
          ? `color-mix(in srgb, var(--ok) ${intensity * 100}%, transparent)`
          : `color-mix(in srgb, var(--danger) ${intensity * 100}%, transparent)`}">${v}</div>`;
      });
    });
    return `<h4 style="margin:18px 0 8px;font-size:13px">Confusion matrix (held-out test split)</h4>
      <div class="confusion" style="grid-template-columns:repeat(${size},1fr)">${cells}</div>
      <div class="dim" style="margin-top:8px;font-size:11.5px">
        Per-class F1: ${labels.map(l => `${UI.esc(l)} ${tier.per_class[l].f1}`).join(' · ')}
      </div>`;
  }

  /* The answer the model actually returned, plus the response headers that
     describe how it got there. `X-Model-Served` is the one that matters:
     after a cross-provider failover it differs from what the router chose,
     and it is what the cost was billed against. */
  function renderAnswer({ body, headers }) {
    const host = $('answer-out');
    const raw = body?.choices?.[0]?.message?.content;
    const usage = body?.usage || {};

    /* A reasoning model spends its completion budget on internal thinking
       and can return an empty string with a 200 status. That is not a
       gateway failure and must not render as a blank box - the token
       accounting is the evidence, so show it. */
    const reasoningTokens = usage?.completion_tokens_details?.reasoning_tokens ?? 0;
    const isEmpty = !raw || !String(raw).trim();
    const text = isEmpty
      ? (reasoningTokens > 0
          ? `The model returned no visible text. It spent all ${reasoningTokens} completion `
            + `tokens on internal reasoning — this is a reasoning model, and the answer was `
            + `truncated before any output was produced. Raise max_tokens, or route to a `
            + `non-reasoning model for short answers.`
          : 'The model returned an empty response.')
      : raw;

    const routed = headers['x-model-selected'];
    const served = headers['x-model-served'] || routed;
    const failedOver = routed && served && routed !== served;
    const hit = (headers['x-cache'] || 'MISS').toUpperCase() === 'HIT';

    const tiles = [
      ['Answered by', `<span class="mono" style="font-size:13px">${UI.esc(UI.shortModel(served))}</span>`],
      ['Cache', hit ? UI.badge(`HIT · ${headers['x-cache-kind'] || ''}`.trim(), 'ok') : UI.badge('MISS')],
      ['Cost', UI.usd(Number(headers['x-cost-usd']))],
      ['Saved', `<span style="color:var(--ok)">${UI.usd(Number(headers['x-saved-usd']))}</span>`],
      ['Latency', UI.ms(Number(headers['x-response-time-ms']))],
      ['Tokens', `${UI.num(usage.prompt_tokens)} / ${UI.num(usage.completion_tokens)}`],
    ].map(([k, v]) => `<div class="explain-cell"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');

    host.innerHTML = `
      <h4 style="margin:0 0 8px;font-size:12.5px">Answer
        <span class="badge ok" style="margin-left:6px">live request</span></h4>
      <div class="answer${isEmpty ? ' empty' : ''}">${UI.esc(text)}</div>
      ${failedOver ? `<div class="badge warn" style="margin-top:10px">
        failover — router chose <span class="mono">${UI.esc(UI.shortModel(routed))}</span>,
        <span class="mono">${UI.esc(UI.shortModel(served))}</span> answered and was billed</div>` : ''}
      <div class="explain-grid" style="margin-top:12px">${tiles}</div>
      <div class="dim" style="margin-top:8px;font-size:11.5px">
        This was a real call: it was billed, cached, and written to history as
        <span class="mono">${UI.esc((headers['x-request-id'] || '').slice(0, 8))}…</span>
      </div>`;
  }

  function renderExplain(result) {
    const host = $('explain-out');
    const ex = result.explanation || {};
    const pred = ex.prediction || {};

    const tiles = [
      ['Tier', UI.tierBadge(result.tier)],
      ['Model', `<span class="mono" style="font-size:13px">${UI.esc(UI.shortModel(result.model_selected))}</span>`],
      ['Category', UI.esc(result.category)],
      ['Confidence', UI.pct(result.confidence)],
      ['Decided by', UI.esc(result.source)],
      ['Est. cost', UI.usd(result.estimated_cost_usd)],
    ].map(([k, v]) => `<div class="explain-cell"><div class="k">${k}</div><div class="v">${v}</div></div>`).join('');

    const probs = pred.tier_probabilities || {};
    const probBars = Object.entries(probs).map(([k, v]) =>
      `<div class="bar-row"><span>${UI.esc(k)}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${(v * 100).toFixed(1)}%"></div></div>
        <span class="mono right">${UI.pct(v, 1)}</span></div>`).join('');

    const signals = (pred.top_signals || []).map(s =>
      `<div class="bar-row"><span class="mono" style="font-size:11px">${UI.esc(s.feature)}</span>
        <div class="bar-track"><div class="bar-fill ${s.contribution < 0 ? 'neg' : ''}"
          style="width:${Math.min(100, Math.abs(s.contribution) * 45)}%"></div></div>
        <span class="mono right">${s.contribution > 0 ? '+' : ''}${s.contribution.toFixed(2)}</span></div>`).join('');

    const neighbours = (pred.neighbours || []).map(n =>
      `<div class="stat-row"><span class="k" style="flex:1">${UI.esc(n.prompt)}</span>
        <span class="v">${UI.tierBadge(n.tier)} ${n.similarity.toFixed(3)}</span></div>`).join('');

    host.innerHTML = `
      <div class="explain-grid">${tiles}</div>
      ${result.escalated ? `<div class="badge warn" style="margin-top:12px">escalated — ${UI.esc(result.escalation_reason || '')}</div>` : ''}
      <h4 style="margin:16px 0 8px;font-size:12.5px">Tier probabilities</h4>${probBars || '<span class="dim">n/a</span>'}
      ${signals ? `<h4 style="margin:16px 0 8px;font-size:12.5px">Structural features driving this</h4>${signals}` : ''}
      ${neighbours ? `<h4 style="margin:16px 0 8px;font-size:12.5px">Nearest labelled prompts (kNN evidence · agreement ${UI.pct(pred.neighbour_agreement, 0)})</h4>${neighbours}` : ''}
      <h4 style="margin:16px 0 8px;font-size:12.5px">Reason chain</h4>
      <pre class="json">${UI.esc(result.reason)}</pre>
      <details style="margin-top:12px"><summary class="dim" style="cursor:pointer;font-size:12px">Raw decision</summary>
        <pre class="json" style="margin-top:8px">${UI.esc(JSON.stringify(result, null, 2))}</pre></details>`;
  }

  /* ═══════════════════════════════════════════════════════════════════
     CACHE
     ═══════════════════════════════════════════════════════════════════ */

  async function cache(state) {
    const data = await API.cacheStats(state.range);
    const store = data.store || {};
    const ptr = store.pointers || {};
    const index = store.index || {};

    $('cache-kpis').innerHTML = [
      UI.kpi({ label: 'Hit rate', value: UI.pct(data.hit_rate),
        hint: `${UI.compact(data.hits)} hits / ${UI.compact(data.misses)} misses` }),
      UI.kpi({ label: 'Cached entries', value: UI.compact(ptr.active || 0),
        hint: `${UI.compact(ptr.cold_entries || 0)} never reused` }),
      UI.kpi({ label: 'Reuse rate', value: UI.pct(ptr.reuse_rate || 0),
        hint: 'entries hit at least once', tooltip: 'Low reuse means the cache is storing prompts nobody asks twice' }),
      UI.kpi({ label: 'Saved by cache', value: UI.usd(data.saved_usd), hint: 'avoided upstream spend' }),
      UI.kpi({ label: 'Latency avoided', value: UI.ms(data.latency_saved_ms),
        hint: `hit ${UI.ms(data.avg_hit_latency_ms)} vs miss ${UI.ms(data.avg_miss_latency_ms)}` }),
      UI.kpi({ label: 'Payload stored', value: UI.bytes(ptr.bytes_stored || 0),
        hint: `${UI.compact(index.vectors || 0)} vectors` }),
    ].join('');

    if (data.similarity_histogram?.length) {
      Charts.bars('ch-sim',
        data.similarity_histogram.map(b => b.similarity),
        data.similarity_histogram.map(b => b.count),
        { color: '--c2', formatter: v => `${UI.num(v)} hits` });
    } else {
      $('ch-sim').closest('.card-body').innerHTML =
        UI.empty('No semantic hits yet', 'The distribution of match similarity appears once the cache starts serving.', 'chart');
    }

    $('index-info').innerHTML = UI.statRows([
      ['Index type', `<span class="badge accent">${UI.esc(index.index_kind || '—')}</span>`],
      ['Configured mode', UI.esc(index.configured_kind || '—')],
      ['Vectors', UI.num(index.vectors)],
      ['Dimensions', UI.num(index.dimension)],
      ['On disk', UI.bytes(index.disk_bytes)],
      ['HNSW promotion at', UI.num(index.hnsw_threshold) + ' vectors'],
      ['Redis keys', UI.num(store.redis_keys)],
      ['Redis memory', UI.bytes(store.redis_memory_bytes)],
      ['Session lookups', UI.num(store.session?.lookups)],
      ['Exact / semantic hits', `${UI.num(store.session?.exact_hits)} / ${UI.num(store.session?.semantic_hits)}`],
    ]);

    await pointers(state);
  }

  async function pointers(state) {
    const f = state.pointerFilters;
    const page = await API.pointers({
      limit: 50, offset: f.offset, state: f.state, search: f.search, sort: f.sort,
    });

    UI.table($('tbl-pointers'), [
      { label: 'Cached prompt', render: p => `<span class="dim">${UI.esc((p.prompt_preview || '(no preview)').slice(0, 64))}</span>` },
      { label: 'Model', render: p => `<span class="mono">${UI.esc(UI.shortModel(p.model))}</span>` },
      { label: 'Vector id', cls: 'num', render: p => p.faiss_id ?? '—' },
      { label: 'Hits', cls: 'num', render: p => UI.num(p.hit_count) },
      { label: 'Saved', cls: 'num', render: p => UI.usd(p.saved_usd) },
      { label: 'Size', cls: 'num', render: p => UI.bytes(p.payload_bytes) },
      { label: 'Created', render: p => `<span class="dim">${UI.ago(p.created_at)}</span>` },
      { label: 'Expires', render: p => `<span class="dim">${p.expires_at ? UI.ago(p.expires_at) : '—'}</span>` },
      { label: 'State', render: p => UI.badge(p.state, p.state === 'active' ? 'ok' : 'warn') },
      { label: '', render: p => `<button class="btn sm danger" data-invalidate="${UI.esc(p.cache_key)}">Evict</button>` },
    ], page.records, {
      emptyTitle: 'Pointer database is empty',
      emptyMessage: 'Each cached response registers a pointer here linking its key, vector and payload.',
    });

    const stats = page.stats || {};
    $('ptr-sub').textContent =
      `${UI.num(stats.active)} active · ${UI.num(stats.expired)} expired · ${UI.num(stats.total_hits)} total hits`;
    const from = page.total ? f.offset + 1 : 0;
    $('p-range').textContent = `${UI.num(from)}–${UI.num(f.offset + page.records.length)} of ${UI.num(page.total)}`;
    $('p-prev').disabled = f.offset === 0;
    $('p-next').disabled = f.offset + page.records.length >= page.total;
  }

  /* ═══════════════════════════════════════════════════════════════════
     COSTS
     ═══════════════════════════════════════════════════════════════════ */

  async function costs(state) {
    const [sav, models, tenants] = await Promise.all([
      API.savings(state.range),
      API.models(state.range),
      API.tenants().catch(() => ({ tenants: [] })),
    ]);

    $('cost-kpis').innerHTML = [
      UI.kpi({ label: 'Actual spend', value: UI.usd(sav.actual_spend_usd), hint: `${UI.compact(sav.requests)} requests` }),
      UI.kpi({ label: 'Baseline', value: UI.usd(sav.baseline_spend_usd),
        hint: 'all traffic on the frontier model', tooltip: 'What the same traffic would cost with no routing and no cache' }),
      UI.kpi({ label: 'Total saved', value: UI.usd(sav.total_savings_usd), hint: `${sav.savings_pct}% reduction` }),
      UI.kpi({ label: 'Cache savings', value: UI.usd(sav.cache_savings_usd), hint: 'served without an upstream call' }),
      UI.kpi({ label: 'Routing savings', value: UI.usd(sav.routing_savings_usd), hint: 'cheaper model, same job' }),
      UI.kpi({ label: 'Compression savings', value: UI.usd(sav.compression_savings_usd),
        hint: `${UI.compact(sav.tokens_saved)} tokens trimmed` }),
    ].join('');

    const unpriced = (models.catalog?.models || [])
      .filter(m => m.available && !m.price_verified).map(m => m.id);
    const costHead = $('cost-kpis');
    if (unpriced.length && costHead) {
      costHead.insertAdjacentHTML('beforebegin',
        `<div class="card" style="margin-bottom:14px;border-left:3px solid var(--warn)">
           <div class="card-body" style="display:flex;gap:12px;align-items:flex-start">
             <span class="badge warn">Estimated</span>
             <div><strong>Some figures rest on unverified prices.</strong>
               <div class="muted" style="margin-top:3px">
                 No confirmed per-token rate for
                 <span class="mono">${unpriced.map(UI.esc).join('</span>, <span class="mono">')}</span>.
                 Spend and savings involving ${unpriced.length > 1 ? 'these models' : 'this model'}
                 are indicative. Set <span class="mono">price_checked</span> in
                 <span class="mono">config/model_catalog.yaml</span>.
               </div>
             </div>
           </div>
         </div>`);
    }

    if (sav.series?.length) Charts.spend('ch-spend', sav.series);
    else $('ch-spend').closest('.card-body').innerHTML =
      UI.empty('No spend recorded', 'Cost data appears once requests reach an upstream provider.', 'chart');

    UI.table($('tbl-models'), [
      { label: 'Model', render: m => `<span class="mono">${UI.esc(UI.shortModel(m.model))}</span>` },
      { label: 'Provider', render: m => UI.esc(m.provider || '—') },
      { label: 'Requests', cls: 'num', render: m => UI.num(m.requests) },
      { label: 'Cache hits', cls: 'num', render: m => UI.num(m.cache_hits) },
      { label: 'Tokens', cls: 'num', render: m => UI.compact(m.total_tokens) },
      { label: 'Spend', cls: 'num', render: m => UI.usd(m.cost_usd) },
      { label: '$/1k tok', cls: 'num', render: m => UI.usd(m.cost_per_1k_tokens) },
      { label: 'Avg latency', cls: 'num', render: m => UI.ms(m.avg_latency_ms) },
      { label: 'Errors', cls: 'num', render: m => m.errors ? `<span style="color:var(--danger)">${UI.pct(m.error_rate)}</span>` : '0' },
      { label: 'Feedback', cls: 'num', render: m => m.avg_feedback != null ? m.avg_feedback.toFixed(2) : '—' },
    ], models.models, { emptyTitle: 'No model usage yet' });

    UI.table($('tbl-tenants'), [
      { label: 'Tenant', render: t => `<strong>${UI.esc(t.name)}</strong><br><span class="mono dim" style="font-size:11px">${UI.esc(t.tenant_id)}</span>` },
      { label: 'Plan', render: t => UI.badge(t.plan) },
      { label: 'Key', render: t => t.has_key ? UI.badge('issued', 'ok') : UI.badge('open', 'warn') },
      { label: 'Requests', cls: 'num', render: t => UI.num(t.requests) },
      { label: 'Spend', cls: 'num', render: t => UI.usd(t.cost_usd) },
      { label: 'Saved', cls: 'num', render: t => UI.usd(t.saved_usd) },
      { label: 'Daily budget', render: t => renderBudget(t.budget, 'daily') },
      { label: 'Monthly budget', render: t => renderBudget(t.budget, 'monthly') },
      { label: 'Last seen', render: t => `<span class="dim">${UI.ago(t.last_seen)}</span>` },
      { label: '', render: t => t.tenant_id === 'default' ? '' :
          `<button class="btn sm danger" data-del-tenant="${UI.esc(t.tenant_id)}">Delete</button>` },
    ], tenants.tenants, { emptyTitle: 'No tenants configured' });
  }

  function renderBudget(budget, period) {
    if (!budget) return '<span class="dim">—</span>';
    const limit = budget[`${period}_limit_usd`];
    const spend = budget[`${period}_spend_usd`];
    if (!limit) return '<span class="dim">unlimited</span>';
    const frac = spend / limit;
    return `<div style="min-width:110px">
      <div style="display:flex;justify-content:space-between;font-size:11px;margin-bottom:3px">
        <span class="mono">${UI.usd(spend)}</span><span class="dim">/ ${UI.usd(limit)}</span>
      </div>${UI.meter(frac)}</div>`;
  }

  /* ═══════════════════════════════════════════════════════════════════
     SYSTEM
     ═══════════════════════════════════════════════════════════════════ */

  async function system(state) {
    const [health, errs] = await Promise.all([
      API.systemHealth(),
      API.errors(state.range).catch(() => ({ by_type: [], recent: [] })),
    ]);
    const c = health.components;

    const card = (title, ok, rows) => `
      <div class="card">
        <div class="card-head">
          <span class="health-dot ${ok === null ? '' : ok ? 'ok' : 'bad'}"></span>
          <h3>${title}</h3>
        </div>
        <div class="card-body">${UI.statRows(rows)}</div>
      </div>`;

    $('sys-components').innerHTML = [
      card('Redis', c.redis?.ok, [
        ['Reachable', c.redis?.ok ? UI.badge('yes', 'ok') : UI.badge('no', 'danger')],
        ['Ping latency', c.redis?.latency_ms != null ? UI.ms(c.redis.latency_ms) : '—'],
      ]),
      card('Database', true, [
        ['Schema version', c.database?.schema_version],
        ['Size on disk', UI.bytes(c.database?.size_bytes)],
        ['History rows', UI.num(c.database?.tables?.history)],
        ['Pointer rows', UI.num(c.database?.tables?.pointers)],
        ['Router events', UI.num(c.database?.tables?.router_events)],
      ]),
      card('Vector index', true, [
        ['Type', UI.esc(c.vector_index?.index_kind || '—')],
        ['Vectors', UI.num(c.vector_index?.vectors)],
        ['Dimensions', UI.num(c.vector_index?.dimension)],
        ['On disk', UI.bytes(c.vector_index?.disk_bytes)],
      ]),
      card('ML router', c.router?.ml_ready, [
        ['Model loaded', c.router?.ml_ready ? UI.badge('yes', 'ok') : UI.badge('rules fallback', 'warn')],
        ['Version', `<span class="mono">${UI.esc(c.router?.version)}</span>`],
        ['Embedder', c.embedder?.ok ? `${c.embedder.dimension}-d` : 'unavailable'],
      ]),
      card('Runtime', true, [
        ['Uptime', UI.ms(health.metrics?.uptime_seconds * 1000)],
        ['Status', health.status === 'healthy' ? UI.badge('healthy', 'ok') : UI.badge(health.status, 'warn')],
        ['Open circuits', health.open_circuits?.length ? health.open_circuits.join(', ') : 'none'],
      ]),
    ].join('');

    UI.table($('tbl-providers'), [
      { label: 'Provider', render: p => `<span class="mono">${UI.esc(p.provider)}</span>` },
      { label: 'Circuit', render: p => UI.badge(p.state,
          p.state === 'closed' ? 'ok' : p.state === 'half_open' ? 'warn' : 'danger') },
      { label: 'Successes', cls: 'num', render: p => UI.num(p.success_count) },
      { label: 'Failures', cls: 'num', render: p => UI.num(p.failure_count) },
      { label: 'Error rate', cls: 'num', render: p => UI.pct(p.error_rate) },
      { label: 'Avg latency', cls: 'num', render: p => UI.ms(p.avg_latency_ms) },
      { label: 'Last error', render: p => `<span class="dim">${UI.esc((p.last_error || '—').slice(0, 50))}</span>` },
    ], c.providers, {
      emptyTitle: 'No provider calls yet',
      emptyMessage: 'Circuit state appears after the gateway talks to an upstream provider.',
    });

    UI.table($('tbl-errors'), [
      { label: 'Error type', render: e => `<span class="mono">${UI.esc(e.error_type)}</span>` },
      { label: 'Count', cls: 'num', render: e => UI.num(e.count) },
      { label: 'Last seen', render: e => `<span class="dim">${UI.ago(e.last_seen)}</span>` },
    ], errs.by_type, { emptyTitle: 'No errors', emptyMessage: 'Nothing has failed in this window.' });

    const latency = health.metrics?.latency || {};
    const entries = Object.entries(latency);
    if (entries.length) {
      Charts.bars('ch-latency',
        entries.map(([k]) => k.replace('aegisproxy_request_latency_ms', '').replace(/[{}]/g, '') || 'all'),
        entries.map(([, v]) => v.p95_ms),
        { color: '--c4', formatter: v => `p95 ${UI.ms(v)}` });
    } else {
      $('ch-latency').closest('.card-body').innerHTML =
        UI.empty('No latency samples', 'Percentiles appear after the first requests.', 'chart');
    }

    $('storage-info').innerHTML = UI.statRows(
      Object.entries(c.database?.tables || {}).map(([k, v]) => [k, UI.num(v)])
        .concat([['Database file', UI.bytes(c.database?.size_bytes)]])
    );
  }

  /* ═══════════════════════════════════════════════════════════════════
     SETTINGS
     ═══════════════════════════════════════════════════════════════════ */

  const FIELD_HELP = {
    similarity_threshold: 'Minimum cosine similarity for a semantic cache hit. Higher = stricter = fewer but safer hits.',
    cache_ttl_seconds: 'How long a cached response stays valid.',
    compress_threshold: 'Conversation token count above which older turns get summarised.',
    compress_keep_recent: 'How many recent turns are always kept verbatim.',
    router_ml_enabled: 'Use the trained classifier. Off falls back to keyword rules.',
    router_bandit_enabled: 'Let the contextual bandit choose among candidate models and keep learning.',
    router_bandit_alpha: 'Exploration strength. Higher explores more; 0 is pure exploitation.',
    adaptive_threshold_enabled: 'Auto-tune the cache similarity threshold from observed hit rates.',
    budget_enforcement: 'Reject requests from tenants that have exhausted their budget.',
    breaker_enabled: 'Skip providers that are failing instead of retrying into a timeout.',
    redact_pii: 'Redact emails, keys, cards and similar before anything is written to storage.',
    store_prompt_previews: 'Store a short redacted prompt preview. Off stores nothing but metadata.',
    test_mode: 'Pin every request to the cheapest available model. For smoke tests.',
  };

  async function settings(state) {
    const [config, status] = await Promise.all([API.config(), API.controlStatus()]);
    state.cache.config = config;

    const warn = status.auth?.warning;
    $('auth-warning').innerHTML = warn
      ? `<div class="card" style="margin-bottom:14px;border-left:3px solid var(--warn)">
           <div class="card-body" style="display:flex;gap:12px;align-items:flex-start">
             <span class="badge warn">Unsecured</span>
             <div><strong>The control plane is open.</strong>
               <div class="muted" style="margin-top:3px">${UI.esc(warn)}</div></div>
           </div></div>`
      : '';

    $('config-form').innerHTML = Object.entries(config.mutable).map(([key, value]) => {
      const help = FIELD_HELP[key] || '';
      if (typeof value === 'boolean') {
        return `<div style="padding:9px 0;border-bottom:1px solid var(--border)">
          <label class="switch">
            <input type="checkbox" data-cfg="${key}" ${value ? 'checked' : ''}><span class="track"></span>
            <span style="font-size:13px;font-weight:550">${key}</span>
          </label>
          ${help ? `<div class="hint" style="margin-top:4px;margin-left:45px">${UI.esc(help)}</div>` : ''}
        </div>`;
      }
      const step = String(value).includes('.') ? '0.01' : '1';
      return `<div class="field" style="padding:9px 0;border-bottom:1px solid var(--border)">
        <label for="cfg-${key}">${key}</label>
        <input id="cfg-${key}" type="number" step="${step}" value="${value}" data-cfg="${key}">
        ${help ? `<div class="hint">${UI.esc(help)}</div>` : ''}
      </div>`;
    }).join('');

    $('prefs-form').innerHTML = `
      <div class="field" style="margin-bottom:14px">
        <label for="pref-key">Admin API key</label>
        <input id="pref-key" type="text" placeholder="unset — control plane is open"
               value="${API.hasAdminKey() ? '••••••••••••' : ''}">
        <div class="hint">Sent as <span class="mono">X-API-Key</span> with every console request. Stored in this browser only.</div>
      </div>
      <div class="field" style="margin-bottom:14px">
        <label for="pref-interval">Auto-refresh interval</label>
        <select id="pref-interval">
          ${[5, 10, 15, 30, 60].map(s =>
            `<option value="${s}"${state.refreshSeconds === s ? ' selected' : ''}>${s} seconds</option>`).join('')}
        </select>
      </div>
      <div style="padding:9px 0;border-top:1px solid var(--border)">
        <label class="switch">
          <input type="checkbox" id="pref-auto" ${state.autoRefresh ? 'checked' : ''}><span class="track"></span>
          <span style="font-size:13px;font-weight:550">Auto-refresh on load</span>
        </label>
      </div>`;

    $('deploy-info').innerHTML = UI.statRows([
      ['Gateway', `<span class="mono">${UI.esc(API.baseUrl())}</span>`],
      ['Version', UI.esc(status.version)],
      ['Schema version', status.schema_version],
      ['Auth required on /v1', status.auth?.require_auth ? UI.badge('yes', 'ok') : UI.badge('no', 'warn')],
      ['Admin key configured', status.auth?.admin_key_set ? UI.badge('yes', 'ok') : UI.badge('no', 'warn')],
      ['Providers configured', config.providers_configured?.length
        ? config.providers_configured.map(p => UI.badge(p, 'accent')).join(' ')
        : UI.badge('none — set at least one API key', 'danger')],
      ['Vector index mode', UI.esc(config.readonly?.vector_index_kind)],
      ['History retention', `${config.readonly?.history_retention_days} days`],
      ['Model catalog', `<span class="mono">${UI.esc(config.readonly?.model_catalog_path)}</span>`],
    ]);
  }

  return {
    overview, live, history, router, cache, pointers, costs, system, settings,
    showRequest, renderExplain, renderAnswer, fail,
  };
})();
