/* =====================================================================
   AegisProxy Console — controller
   =====================================================================
   Owns navigation, shared state, the refresh loop, keyboard shortcuts,
   the command palette and every action handler.
   ===================================================================== */

(() => {
  const $ = (id) => document.getElementById(id);

  const PAGES = {
    overview: { title: 'Overview',            render: Pages.overview },
    live:     { title: 'Live Traffic',        render: Pages.live },
    history:  { title: 'Request History',     render: Pages.history },
    router:   { title: 'Router Intelligence', render: Pages.router },
    cache:    { title: 'Cache & Pointers',    render: Pages.cache },
    costs:    { title: 'Cost & Budgets',      render: Pages.costs },
    system:   { title: 'System Health',       render: Pages.system },
    settings: { title: 'Settings',            render: Pages.settings },
  };

  const state = {
    page: 'overview',
    range: '24h',
    trafficMode: 'requests',
    autoRefresh: true,
    refreshSeconds: 10,
    busy: false,
    cache: {},
    historyFilters: { size: 50, offset: 0, search: '', model: '', tier: '', category: '', status: '', cacheHit: '' },
    pointerFilters: { offset: 0, state: 'active', search: '', sort: 'hit_count' },
  };

  let refreshTimer = null;

  /* ---------- preferences ---------- */

  function loadPrefs() {
    try {
      const saved = JSON.parse(localStorage.getItem('aegis.prefs') || '{}');
      if (saved.theme) document.documentElement.setAttribute('data-theme', saved.theme);
      if (saved.range) state.range = saved.range;
      if (typeof saved.autoRefresh === 'boolean') state.autoRefresh = saved.autoRefresh;
      if (saved.refreshSeconds) state.refreshSeconds = saved.refreshSeconds;
    } catch { /* storage unavailable — defaults are fine */ }
  }

  function savePrefs() {
    try {
      localStorage.setItem('aegis.prefs', JSON.stringify({
        theme: document.documentElement.getAttribute('data-theme'),
        range: state.range,
        autoRefresh: state.autoRefresh,
        refreshSeconds: state.refreshSeconds,
      }));
    } catch { /* ignore */ }
  }

  /* ---------- navigation ---------- */

  function navigate(page, { silent = false } = {}) {
    if (!PAGES[page]) page = 'overview';
    state.page = page;

    document.querySelectorAll('.nav-item').forEach(el =>
      el.classList.toggle('active', el.dataset.page === page));
    document.querySelectorAll('.page').forEach(el =>
      el.classList.toggle('active', el.id === `page-${page}`));
    $('page-title').textContent = PAGES[page].title;

    if (location.hash !== `#${page}`) history.replaceState(null, '', `#${page}`);
    closeSidebar();
    if (!silent) render();
  }

  /* ---------- render loop ---------- */

  async function render() {
    if (state.busy) return;
    state.busy = true;
    Charts.destroyAll();
    try {
      await PAGES[state.page].render(state);
    } catch (err) {
      console.error(err);
      /* A 401 on a read means the gateway has an admin key configured and
         this browser has not been given it. That is a setup step, not a
         failure — ask for the key instead of rendering a broken page. */
      if (err.status === 401) { promptForKey(); return; }
      const host = document.querySelector(`#page-${state.page} .grid, #page-${state.page} .card-body`);
      if (host) Pages.fail(host, err);
      if (err.status === 0) UI.toast(err.message, 'err', 6000);
    } finally {
      state.busy = false;
    }
  }

  function promptForKey() {
    UI.modal('Admin key required',
      `<p class="muted" style="margin-top:0">This gateway has <span class="mono">ADMIN_API_KEY</span>
        set, so request history and analytics require it. The key is stored in this
        browser only and sent as <span class="mono">X-API-Key</span>.</p>
       <div class="field" style="margin-top:14px">
         <label for="auth-key">Admin API key</label>
         <input id="auth-key" type="password" placeholder="…" autocomplete="off">
       </div>`,
      `<button class="btn primary" data-action="save-key">Unlock console</button>`);
    setTimeout(() => document.getElementById('auth-key')?.focus(), 50);
    document.getElementById('auth-key')?.addEventListener('keydown', e => {
      if (e.key === 'Enter') ACTIONS['save-key']();
    });
  }

  function scheduleRefresh() {
    if (refreshTimer) clearInterval(refreshTimer);
    $('btn-auto').classList.toggle('on', state.autoRefresh);
    if (!state.autoRefresh) return;
    refreshTimer = setInterval(() => {
      if (document.hidden) return;               // don't poll a background tab
      if ($('modal').classList.contains('open')) return;
      render();
      refreshHealth();
    }, state.refreshSeconds * 1000);
  }

  /* ---------- health strip ---------- */

  async function refreshHealth() {
    try {
      const health = await API.systemHealth();
      const dot = $('health-dot');
      const ok = health.status === 'healthy';
      dot.className = 'health-dot ' + (ok ? 'ok' : 'warn');
      $('health-text').textContent = ok ? 'All systems healthy' : 'Degraded';

      const parts = [];
      if (health.components?.router?.ml_ready) parts.push('ML router active');
      else parts.push('rule fallback');
      if (health.open_circuits?.length) parts.push(`${health.open_circuits.length} circuit open`);
      if (!health.components?.redis?.ok) parts.push('Redis unreachable');
      $('health-detail').textContent = parts.join(' · ');
    } catch (err) {
      const locked = err.status === 401;
      $('health-dot').className = 'health-dot ' + (locked ? 'warn' : 'bad');
      $('health-text').textContent = locked ? 'Locked — key required' : 'Gateway unreachable';
      $('health-detail').textContent = locked ? 'Set your admin key in Settings' : API.baseUrl();
    }
  }

  /* ---------- actions ---------- */

  const ACTIONS = {
    'toggle-sidebar': () => {
      $('sidebar').classList.toggle('open');
      $('scrim').classList.toggle('open');
    },
    'close-sidebar': closeSidebar,
    'refresh': () => { render(); refreshHealth(); UI.toast('Refreshed', 'ok', 1500); },
    'toggle-auto': () => {
      state.autoRefresh = !state.autoRefresh;
      savePrefs(); scheduleRefresh();
      UI.toast(state.autoRefresh ? `Auto-refresh every ${state.refreshSeconds}s` : 'Auto-refresh off', 'info', 2000);
    },
    'toggle-theme': () => {
      const root = document.documentElement;
      const current = root.getAttribute('data-theme');
      const next = current === 'dark' ? 'light' : current === 'light' ? 'dark'
        : (matchMedia('(prefers-color-scheme: dark)').matches ? 'light' : 'dark');
      root.setAttribute('data-theme', next);
      savePrefs();
      render();
    },
    'palette': openPalette,
    'close-modal': UI.closeModal,

    /* The primary action is a REAL request to the gateway on port 8000.
       It was a dry run before, which meant the playground could show a
       confident routing decision for a model that could not actually be
       reached - which is exactly how five dead providers went unnoticed.
       Now the answer, the model, the cost and the cache result all come
       from a request that genuinely happened. The classifier internals are
       fetched afterwards, since the chat response cannot carry them. */
    'explain': async () => {
      const prompt = $('explain-input').value.trim();
      if (!prompt) { UI.toast('Enter a prompt first', 'warn'); return; }
      $('answer-out').innerHTML = '<div class="skel" style="height:120px"></div>';
      $('explain-out').innerHTML = '';

      try {
        Pages.renderAnswer(await API.run(prompt));
      } catch (err) {
        $('answer-out').innerHTML = UI.empty(
          err.status === 401 ? 'Authentication required'
            : err.status === 503 ? 'No provider could serve this'
            : 'The gateway could not answer',
          err.message, 'alert');
      }

      /* Best-effort: a failed explain must not hide a successful answer. */
      try {
        $('explain-out').innerHTML = '<div class="skel" style="height:100px"></div>';
        Pages.renderExplain(await API.explain(prompt));
      } catch (err) {
        $('explain-out').innerHTML = UI.empty('Classifier detail unavailable', err.message, 'alert');
      }
    },

    /* Kept for when you want the decision without paying for it. */
    'dryrun': async () => {
      const prompt = $('explain-input').value.trim();
      if (!prompt) { UI.toast('Enter a prompt first', 'warn'); return; }
      $('answer-out').innerHTML = '';
      $('explain-out').innerHTML = '<div class="skel" style="height:120px"></div>';
      try {
        Pages.renderExplain(await API.explain(prompt));
        UI.toast('Dry run — no provider was called', 'info', 3000);
      } catch (err) {
        $('explain-out').innerHTML = UI.empty('Could not route', err.message, 'alert');
      }
    },

    /* Route it → explain only, nothing billed.
       Run it   → the real pipeline, so the answer is the actual answer.
       Both render, so you can compare the prediction against the result. */
    'run': async () => {
      const prompt = $('explain-input').value.trim();
      if (!prompt) { UI.toast('Enter a prompt first', 'warn'); return; }
      const host = $('answer-out');
      host.innerHTML = '<div class="skel" style="height:110px"></div>';
      try {
        Pages.renderAnswer(await API.run(prompt));
      } catch (err) {
        host.innerHTML = UI.empty(
          err.status === 401 ? 'Authentication required' : 'Could not get an answer',
          err.message, 'alert');
      }
    },

    'reload-router': guarded(async () => {
      await API.reloadRouter();
      UI.toast('Router reloaded from disk', 'ok');
      render();
    }),

    'train-router': guarded(async () => {
      UI.toast('Training started — this takes a minute or two…', 'info', 8000);
      const result = await API.trainRouter();
      const acc = result.metrics?.tier?.val_accuracy;
      UI.toast(`Training complete — test accuracy ${UI.pct(acc)}`, 'ok', 7000);
      render();
    }),

    'sweep-cache': guarded(async () => {
      const r = await API.sweepCache();
      UI.toast(`Swept ${r.pointers_removed} expired pointers, ${r.vectors_removed} vectors`, 'ok');
      render();
    }),

    'persist-index': guarded(async () => {
      await API.persistIndex();
      UI.toast('Vector index written to disk', 'ok');
    }),

    'flush-cache': () => {
      UI.modal('Flush the entire cache?',
        `<p class="muted">This permanently deletes every cached response, every vector and every pointer.
         Requests will go upstream until the cache refills. This cannot be undone.</p>`,
        `<button class="btn" data-action="close-modal">Cancel</button>
         <button class="btn danger" data-action="flush-confirm">Flush everything</button>`);
    },

    'flush-confirm': guarded(async () => {
      const r = await API.flushCache();
      UI.closeModal();
      UI.toast(`Flushed ${r.vectors_cleared} vectors and ${r.redis_keys_cleared} keys`, 'ok');
      render();
    }),

    'reset-breakers': guarded(async () => {
      await API.resetBreakers();
      UI.toast('Circuit breakers reset', 'ok');
      render();
    }),

    'export-csv': () => {
      const f = state.historyFilters;
      window.open(API.csvUrl({ limit: 5000, ...(f.search ? { search: f.search } : {}) }), '_blank');
    },

    'clear-filters': () => {
      Object.assign(state.historyFilters, {
        offset: 0, search: '', model: '', tier: '', category: '', status: '', cacheHit: '',
      });
      ['h-search', 'h-model', 'h-tier', 'h-category', 'h-cache', 'h-status']
        .forEach(id => { const el = $(id); if (el) el.value = ''; });
      render();
    },

    'new-tenant': () => {
      UI.modal('Create tenant',
        `<div class="field" style="margin-bottom:12px"><label>Tenant id</label>
           <input id="t-id" type="text" placeholder="acme-prod"></div>
         <div class="field" style="margin-bottom:12px"><label>Display name</label>
           <input id="t-name" type="text" placeholder="Acme Production"></div>
         <div class="grid g-3">
           <div class="field"><label>Daily budget (USD)</label><input id="t-daily" type="number" step="0.01" value="0">
             <div class="hint">0 = unlimited</div></div>
           <div class="field"><label>Monthly budget (USD)</label><input id="t-monthly" type="number" step="0.01" value="0"></div>
           <div class="field"><label>Requests / minute</label><input id="t-rpm" type="number" value="0"></div>
         </div>`,
        `<button class="btn" data-action="close-modal">Cancel</button>
         <button class="btn primary" data-action="create-tenant">Create &amp; issue key</button>`);
    },

    'create-tenant': guarded(async () => {
      const body = {
        tenant_id: $('t-id').value.trim(),
        name: $('t-name').value.trim() || $('t-id').value.trim(),
        daily_budget_usd: Number($('t-daily').value) || 0,
        monthly_budget_usd: Number($('t-monthly').value) || 0,
        rpm_limit: Number($('t-rpm').value) || 0,
        issue_key: true,
      };
      if (!body.tenant_id) { UI.toast('Tenant id is required', 'warn'); return; }
      const result = await API.createTenant(body);
      UI.modal('Tenant created',
        `<p class="muted">Copy this key now — only its hash is stored, so it cannot be shown again.</p>
         <pre class="json" style="user-select:all">${UI.esc(result.api_key)}</pre>`,
        `<button class="btn primary" data-action="close-modal">Done</button>`);
      render();
    }),

    'save-config': guarded(async () => {
      const updates = {};
      document.querySelectorAll('[data-cfg]').forEach(el => {
        updates[el.dataset.cfg] = el.type === 'checkbox' ? el.checked : Number(el.value);
      });
      const result = await API.updateConfig(updates);
      const rejected = Object.keys(result.rejected || {});
      UI.toast(
        `Applied ${Object.keys(result.applied).length} settings` +
        (rejected.length ? ` · rejected: ${rejected.join(', ')}` : ''),
        rejected.length ? 'warn' : 'ok');

      const keyField = $('pref-key');
      if (keyField && keyField.value && !keyField.value.startsWith('••')) {
        API.setAdminKey(keyField.value.trim());
        UI.toast('Admin key saved to this browser', 'ok');
      }
      const interval = $('pref-interval');
      if (interval) { state.refreshSeconds = Number(interval.value); }
      const auto = $('pref-auto');
      if (auto) { state.autoRefresh = auto.checked; }
      savePrefs(); scheduleRefresh();
    }),

    'reload-config': () => render(),

    'save-key': async () => {
      const value = $('auth-key')?.value.trim();
      if (!value) { UI.toast('Enter a key', 'warn'); return; }
      API.setAdminKey(value);
      try {
        await API.overview('1h');       // cheapest call that exercises the gate
      } catch (err) {
        API.setAdminKey('');
        UI.toast(err.status === 401 ? 'That key was rejected' : err.message, 'err', 5000);
        return;
      }
      UI.closeModal();
      UI.toast('Console unlocked', 'ok');
      render();
      refreshHealth();
    },
  };

  /* Wraps a mutating action so a 401 explains itself instead of failing silently. */
  function guarded(fn) {
    return async () => {
      try {
        await fn();
      } catch (err) {
        if (err.status === 401) {
          UI.toast('Admin credentials required — set your key in Settings.', 'err', 6000);
        } else {
          UI.toast(err.message || 'Action failed', 'err', 5000);
        }
      }
    };
  }

  function closeSidebar() {
    $('sidebar').classList.remove('open');
    $('scrim').classList.remove('open');
  }

  /* ---------- command palette ---------- */

  const COMMANDS = [
    ...Object.entries(PAGES).map(([id, p]) => ({ label: p.title, group: 'Go to', run: () => navigate(id) })),
    { label: 'Refresh now',           group: 'Action', run: ACTIONS.refresh },
    { label: 'Toggle auto-refresh',   group: 'Action', run: ACTIONS['toggle-auto'] },
    { label: 'Toggle theme',          group: 'Action', run: ACTIONS['toggle-theme'] },
    { label: 'Retrain router model',  group: 'Action', run: ACTIONS['train-router'] },
    { label: 'Reload router model',   group: 'Action', run: ACTIONS['reload-router'] },
    { label: 'Sweep expired cache',   group: 'Action', run: ACTIONS['sweep-cache'] },
    { label: 'Persist vector index',  group: 'Action', run: ACTIONS['persist-index'] },
    { label: 'Reset circuit breakers',group: 'Action', run: ACTIONS['reset-breakers'] },
    { label: 'Export history as CSV', group: 'Action', run: ACTIONS['export-csv'] },
    ...['1h', '24h', '7d', '30d', 'all'].map(r => ({
      label: `Range: ${r}`, group: 'Range', run: () => setRange(r),
    })),
  ];

  let paletteIndex = 0;
  let paletteMatches = COMMANDS;

  function openPalette() {
    $('palette').classList.add('open');
    const input = $('palette-input');
    input.value = '';
    renderPalette('');
    input.focus();
  }

  function closePalette() { $('palette').classList.remove('open'); }

  function renderPalette(query) {
    const q = query.toLowerCase().trim();
    paletteMatches = q
      ? COMMANDS.filter(c => c.label.toLowerCase().includes(q) || c.group.toLowerCase().includes(q))
      : COMMANDS;
    paletteIndex = 0;
    $('palette-list').innerHTML = paletteMatches.length
      ? paletteMatches.map((c, i) =>
          `<button class="palette-item ${i === 0 ? 'sel' : ''}" data-i="${i}">
             <span>${UI.esc(c.label)}</span><span class="grp">${UI.esc(c.group)}</span></button>`).join('')
      : `<div class="empty" style="padding:22px"><strong>No matches</strong></div>`;
    $('palette-list').querySelectorAll('.palette-item').forEach(el =>
      el.addEventListener('click', () => { closePalette(); paletteMatches[Number(el.dataset.i)].run(); }));
  }

  function movePalette(delta) {
    if (!paletteMatches.length) return;
    paletteIndex = (paletteIndex + delta + paletteMatches.length) % paletteMatches.length;
    $('palette-list').querySelectorAll('.palette-item').forEach((el, i) =>
      el.classList.toggle('sel', i === paletteIndex));
    $('palette-list').children[paletteIndex]?.scrollIntoView({ block: 'nearest' });
  }

  /* ---------- range ---------- */

  function setRange(range) {
    state.range = range;
    document.querySelectorAll('#range-seg button').forEach(b =>
      b.classList.toggle('active', b.dataset.range === range));
    savePrefs();
    render();
  }

  /* ---------- wiring ---------- */

  function bind() {
    /* Delegated clicks: nav, actions, page links, row buttons. */
    document.addEventListener('click', (event) => {
      const nav = event.target.closest('[data-page]');
      if (nav) { navigate(nav.dataset.page); return; }

      const link = event.target.closest('[data-page-link]');
      if (link) { navigate(link.dataset.pageLink); return; }

      const action = event.target.closest('[data-action]');
      if (action && ACTIONS[action.dataset.action]) {
        ACTIONS[action.dataset.action]();
        return;
      }

      const sample = event.target.closest('[data-sample]');
      if (sample) {
        $('explain-input').value = sample.dataset.sample;
        ACTIONS.explain();
        return;
      }

      const evict = event.target.closest('[data-invalidate]');
      if (evict) {
        guarded(async () => {
          await API.invalidate(evict.dataset.invalidate);
          UI.toast('Cache entry evicted', 'ok');
          Pages.pointers(state);
        })();
        return;
      }

      const delTenant = event.target.closest('[data-del-tenant]');
      if (delTenant) {
        guarded(async () => {
          await API.deleteTenant(delTenant.dataset.delTenant);
          UI.toast('Tenant deleted', 'ok');
          render();
        })();
        return;
      }

      const feedback = event.target.closest('[data-feedback]');
      if (feedback) {
        guarded(async () => {
          await API.feedback({
            request_id: feedback.dataset.req,
            score: Number(feedback.dataset.feedback),
          });
          UI.closeModal();
          UI.toast('Thanks — the router learns from that', 'ok');
        })();
        return;
      }

      const mode = event.target.closest('#traffic-mode [data-mode]');
      if (mode) {
        state.trafficMode = mode.dataset.mode;
        document.querySelectorAll('#traffic-mode button').forEach(b =>
          b.classList.toggle('active', b === mode));
        if (state.cache.series) Charts.traffic('ch-traffic', state.cache.series, state.trafficMode);
        return;
      }

      const range = event.target.closest('#range-seg [data-range]');
      if (range) setRange(range.dataset.range);

      if (event.target.id === 'modal' || event.target.id === 'palette') {
        UI.closeModal(); closePalette();
      }
    });

    /* History filters. */
    const debounce = (fn, wait = 320) => {
      let timer;
      return (...args) => { clearTimeout(timer); timer = setTimeout(() => fn(...args), wait); };
    };
    const applyHistory = () => { state.historyFilters.offset = 0; render(); };

    $('h-search')?.addEventListener('input', debounce(e => {
      state.historyFilters.search = e.target.value; applyHistory();
    }));
    [['h-model', 'model'], ['h-tier', 'tier'], ['h-category', 'category'],
     ['h-status', 'status'], ['h-cache', 'cacheHit']].forEach(([id, key]) => {
      $(id)?.addEventListener('change', e => { state.historyFilters[key] = e.target.value; applyHistory(); });
    });
    $('h-size')?.addEventListener('change', e => {
      state.historyFilters.size = Number(e.target.value); applyHistory();
    });
    $('h-prev')?.addEventListener('click', () => {
      state.historyFilters.offset = Math.max(0, state.historyFilters.offset - state.historyFilters.size);
      render();
    });
    $('h-next')?.addEventListener('click', () => {
      state.historyFilters.offset += state.historyFilters.size;
      render();
    });

    /* Pointer filters. */
    $('p-search')?.addEventListener('input', debounce(e => {
      state.pointerFilters.search = e.target.value;
      state.pointerFilters.offset = 0;
      Pages.pointers(state);
    }));
    ['p-state', 'p-sort'].forEach(id => {
      $(id)?.addEventListener('change', e => {
        state.pointerFilters[id === 'p-state' ? 'state' : 'sort'] = e.target.value;
        state.pointerFilters.offset = 0;
        Pages.pointers(state);
      });
    });
    $('p-prev')?.addEventListener('click', () => {
      state.pointerFilters.offset = Math.max(0, state.pointerFilters.offset - 50);
      Pages.pointers(state);
    });
    $('p-next')?.addEventListener('click', () => {
      state.pointerFilters.offset += 50;
      Pages.pointers(state);
    });

    /* Palette input. */
    $('palette-input')?.addEventListener('input', e => renderPalette(e.target.value));
    $('palette-input')?.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); movePalette(1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); movePalette(-1); }
      else if (e.key === 'Enter') {
        e.preventDefault();
        const cmd = paletteMatches[paletteIndex];
        closePalette();
        cmd?.run();
      }
    });

    /* Keyboard shortcuts. */
    document.addEventListener('keydown', (e) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault(); openPalette(); return;
      }
      if (e.key === 'Escape') { closePalette(); UI.closeModal(); closeSidebar(); return; }
      if (typing) return;

      if (e.key === 'r') { ACTIONS.refresh(); }
      else if (e.key === 't') { ACTIONS['toggle-theme'](); }
      else if (e.key === 'a') { ACTIONS['toggle-auto'](); }
      else if (e.key === '/') { e.preventDefault(); openPalette(); }
      else if (e.key >= '1' && e.key <= '8') {
        navigate(Object.keys(PAGES)[Number(e.key) - 1]);
      }
    });

    /* Re-render on tab focus so a backgrounded console is never stale. */
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && state.autoRefresh) { render(); refreshHealth(); }
    });

    window.addEventListener('hashchange', () =>
      navigate(location.hash.slice(1) || 'overview'));

    matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
      if (!document.documentElement.getAttribute('data-theme')) render();
    });
  }

  /* ---------- boot ---------- */

  async function boot() {
    loadPrefs();
    bind();
    setRange(state.range);

    try {
      const health = await API.health();
      $('brand-version').textContent = 'v' + (health.version || '—');
    } catch (err) {
      $('boot').innerHTML = `
        <div class="boot-mark" style="animation:none;background:var(--danger)"></div>
        <div style="text-align:center;max-width:420px">
          <strong style="display:block;margin-bottom:6px">Cannot reach AegisProxy</strong>
          <div class="muted" style="font-size:13px">${UI.esc(err.message)}</div>
          <div class="dim" style="font-size:12px;margin-top:10px">
            Expected at <span class="mono">${UI.esc(API.baseUrl())}</span>.
            Start it with <span class="mono">docker compose up</span>.
          </div>
          <button class="btn primary" style="margin-top:16px" onclick="location.reload()">Retry</button>
        </div>`;
      return;
    }

    navigate(location.hash.slice(1) || 'overview', { silent: true });
    await render();
    await refreshHealth();
    scheduleRefresh();

    setTimeout(() => $('boot').classList.add('done'), 250);
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
