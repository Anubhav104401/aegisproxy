/* =====================================================================
   AegisProxy Console — formatting and UI primitives
   ===================================================================== */

const UI = (() => {

  /* ---------- formatting ---------- */

  const nf = new Intl.NumberFormat(undefined);

  function num(value, digits = 0) {
    if (value === null || value === undefined || Number.isNaN(value)) return '—';
    return Number(value).toLocaleString(undefined, {
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    });
  }

  function compact(value) {
    if (value === null || value === undefined) return '—';
    const n = Number(value);
    if (Math.abs(n) >= 1e9) return (n / 1e9).toFixed(1) + 'B';
    if (Math.abs(n) >= 1e6) return (n / 1e6).toFixed(1) + 'M';
    if (Math.abs(n) >= 1e4) return (n / 1e3).toFixed(1) + 'k';
    return nf.format(n);
  }

  /* Sub-cent amounts are the norm for a single LLM call, so show enough
     significant digits to distinguish them instead of rounding to $0.00. */
  function usd(value) {
    if (value === null || value === undefined) return '—';
    const n = Number(value);
    if (n === 0) return '$0';
    const abs = Math.abs(n);
    if (abs >= 1000) return '$' + compact(n);
    if (abs >= 1) return '$' + n.toFixed(2);
    if (abs >= 0.01) return '$' + n.toFixed(3);
    if (abs >= 0.0001) return '$' + n.toFixed(5);
    return '$' + n.toExponential(1);
  }

  function ms(value) {
    if (value === null || value === undefined) return '—';
    const n = Number(value);
    if (n >= 60000) return (n / 60000).toFixed(1) + 'm';
    if (n >= 1000) return (n / 1000).toFixed(2) + 's';
    return Math.round(n) + 'ms';
  }

  function pct(value, digits = 1) {
    if (value === null || value === undefined) return '—';
    return (Number(value) * 100).toFixed(digits) + '%';
  }

  function bytes(value) {
    if (!value) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let n = Number(value), i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function ago(iso) {
    if (!iso) return '—';
    const then = new Date(iso).getTime();
    if (Number.isNaN(then)) return '—';
    const secs = Math.max(0, (Date.now() - then) / 1000);
    if (secs < 10) return 'just now';
    if (secs < 60) return `${Math.floor(secs)}s ago`;
    if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
    if (secs < 86400) return `${Math.floor(secs / 3600)}h ago`;
    return `${Math.floor(secs / 86400)}d ago`;
  }

  function clock(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '—'
      : d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function shortModel(id) {
    if (!id) return '—';
    return id.includes('/') ? id.split('/').slice(1).join('/') : id;
  }

  /* Escapes before interpolation. Prompt previews are user-controlled
     text; they must never be able to inject markup into the console. */
  function esc(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  /* ---------- fragments ---------- */

  function badge(text, kind = '') {
    return `<span class="badge ${kind}">${esc(text)}</span>`;
  }

  function tierBadge(tier) {
    if (!tier) return badge('—');
    return `<span class="badge tier-${esc(tier)}">${esc(tier)}</span>`;
  }

  function cacheBadge(hit) {
    return hit ? badge('HIT', 'ok') : badge('MISS', '');
  }

  function statusBadge(status) {
    const kind = status === 'success' ? 'ok' : status === 'cancelled' ? 'warn' : 'danger';
    return badge(status || 'unknown', kind);
  }

  /* Direction matters: for cost and latency, down is good. */
  function delta(value, { invert = false } = {}) {
    if (value === null || value === undefined) return '<span class="delta flat">—</span>';
    const n = Number(value);
    if (Math.abs(n) < 0.05) return '<span class="delta flat">no change</span>';
    const good = invert ? n < 0 : n > 0;
    const arrow = n > 0 ? '↑' : '↓';
    return `<span class="delta ${good ? 'up' : 'down'}">${arrow} ${Math.abs(n).toFixed(1)}%</span>`;
  }

  function meter(fraction, { warnAt = 0.75, dangerAt = 0.9 } = {}) {
    const f = Math.max(0, Math.min(1, Number(fraction) || 0));
    const kind = f >= dangerAt ? 'danger' : f >= warnAt ? 'warn' : 'ok';
    return `<div class="meter ${kind}"><span style="width:${(f * 100).toFixed(1)}%"></span></div>`;
  }

  function empty(title, message, icon = 'inbox') {
    const icons = {
      inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.5 2 12v6a2 2 0 002 2h16a2 2 0 002-2v-6l-3.5-6.5A2 2 0 0016.7 4H7.3a2 2 0 00-1.8 1.5z"/>',
      chart: '<path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/>',
      alert: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    };
    return `<div class="empty">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">${icons[icon] || icons.inbox}</svg>
      <strong>${esc(title)}</strong><p>${esc(message)}</p>
    </div>`;
  }

  function skeletonRows(rows = 5, cols = 5) {
    let html = '';
    for (let r = 0; r < rows; r++) {
      html += '<tr>';
      for (let c = 0; c < cols; c++) html += '<td><div class="skel"></div></td>';
      html += '</tr>';
    }
    return html;
  }

  /* ---------- table builder ---------- */

  /**
   * Render a table into `el`.
   * columns: [{ key, label, cls, render(row) }]
   */
  function table(el, columns, rows, { emptyTitle, emptyMessage, onRow } = {}) {
    if (!el) return;
    if (!rows || !rows.length) {
      el.innerHTML = `<tbody><tr><td colspan="${columns.length}">${
        empty(emptyTitle || 'Nothing here yet',
              emptyMessage || 'Data appears once the gateway serves traffic.')
      }</td></tr></tbody>`;
      return;
    }
    const head = columns.map(c =>
      `<th class="${c.cls || ''}">${esc(c.label)}</th>`).join('');
    const body = rows.map((row, i) => {
      const cells = columns.map(c => {
        const value = c.render ? c.render(row, i) : esc(row[c.key]);
        return `<td class="${c.cls || ''}">${value}</td>`;
      }).join('');
      return `<tr class="${onRow ? 'clickable' : ''}" data-idx="${i}">${cells}</tr>`;
    }).join('');
    el.innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;

    if (onRow) {
      el.querySelectorAll('tbody tr').forEach(tr => {
        tr.addEventListener('click', () => onRow(rows[Number(tr.dataset.idx)]));
      });
    }
  }

  /* ---------- KPI tiles ---------- */

  function kpi({ label, value, unit, hint, deltaValue, invertDelta, sparkId, tooltip }) {
    return `<div class="card kpi" ${tooltip ? `title="${esc(tooltip)}"` : ''}>
      <div class="kpi-label">${esc(label)}</div>
      <div class="kpi-value">${value}${unit ? `<span class="unit">${esc(unit)}</span>` : ''}</div>
      <div class="kpi-meta">
        ${deltaValue !== undefined ? delta(deltaValue, { invert: invertDelta }) : ''}
        ${hint ? `<span class="dim">${esc(hint)}</span>` : ''}
      </div>
      ${sparkId ? `<div class="kpi-spark"><canvas id="${sparkId}"></canvas></div>` : ''}
    </div>`;
  }

  function statRows(pairs) {
    return pairs.map(([k, v]) =>
      `<div class="stat-row"><span class="k">${esc(k)}</span><span class="v">${v}</span></div>`
    ).join('');
  }

  /* ---------- toasts ---------- */

  function toast(message, kind = 'info', ttl = 4000) {
    const host = document.getElementById('toasts');
    if (!host) return;
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.innerHTML = `<div style="flex:1">${esc(message)}</div>`;
    host.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transform = 'translateX(16px)';
      el.style.transition = 'all .2s ease';
      setTimeout(() => el.remove(), 220);
    }, ttl);
  }

  /* ---------- modal ---------- */

  function modal(title, bodyHtml, footHtml = '') {
    document.getElementById('modal-title').textContent = title;
    document.getElementById('modal-body').innerHTML = bodyHtml;
    document.getElementById('modal-foot').innerHTML = footHtml;
    document.getElementById('modal').classList.add('open');
  }

  function closeModal() {
    document.getElementById('modal').classList.remove('open');
  }

  return {
    num, compact, usd, ms, pct, bytes, ago, clock, shortModel, esc,
    badge, tierBadge, cacheBadge, statusBadge, delta, meter,
    empty, skeletonRows, table, kpi, statRows, toast, modal, closeModal,
  };
})();
