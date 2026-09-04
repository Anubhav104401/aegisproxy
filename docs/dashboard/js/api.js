/* =====================================================================
   AegisProxy Console — API client
   =====================================================================
   Every network call goes through here so that timeouts, admin-key
   injection, error surfacing and the "is the gateway reachable" state
   are handled once instead of at forty call sites.
   ===================================================================== */

const API = (() => {
  const KEY_STORAGE = 'aegis.adminKey';
  let adminKey = '';
  try { adminKey = localStorage.getItem(KEY_STORAGE) || ''; } catch { adminKey = ''; }

  /* Served from /dashboard → same origin. Opened as a file:// or from a
     static host → fall back to a local gateway. */
  function baseUrl() {
    if (location.protocol === 'file:') return 'http://localhost:8000';
    if (location.pathname.startsWith('/dashboard')) return location.origin;
    return localStorage.getItem('aegis.apiBase') || location.origin;
  }

  class ApiError extends Error {
    constructor(message, status, body) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.body = body;
    }
  }

  async function request(path, options = {}) {
    const { timeout = 20000, raw = false, withHeaders = false, ...rest } = options;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout);

    const headers = { Accept: 'application/json', ...(rest.headers || {}) };
    if (rest.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json';
    if (adminKey) headers['X-API-Key'] = adminKey;

    let response;
    try {
      response = await fetch(baseUrl() + path, { ...rest, headers, signal: controller.signal });
    } catch (err) {
      clearTimeout(timer);
      throw new ApiError(
        err.name === 'AbortError'
          ? `Request timed out after ${timeout / 1000}s`
          : 'Cannot reach the gateway. Is AegisProxy running?',
        0, null,
      );
    }
    clearTimeout(timer);

    if (raw) {
      if (!response.ok) throw new ApiError(`HTTP ${response.status}`, response.status, null);
      return response.text();
    }

    let payload = null;
    try { payload = await response.json(); } catch { /* empty body is fine */ }

    if (!response.ok) {
      const detail = payload?.detail || payload?.error?.message || `HTTP ${response.status}`;
      throw new ApiError(detail, response.status, payload);
    }

    /* The routing headers (X-Model-Served, X-Cost-USD, X-Cache…) carry as
       much information as the body for a chat completion, so callers can
       ask for both rather than losing half the answer. */
    if (withHeaders) {
      const headers = {};
      response.headers.forEach((value, key) => { headers[key.toLowerCase()] = value; });
      return { body: payload, headers, status: response.status };
    }
    return payload;
  }

  const qs = (params) => {
    const search = new URLSearchParams();
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') search.append(k, v);
    });
    const str = search.toString();
    return str ? `?${str}` : '';
  };

  return {
    ApiError,
    baseUrl,
    hasAdminKey: () => Boolean(adminKey),
    /* /health and /ready are deliberately ungated so a probe (and the boot
       screen) works without credentials. Everything carrying request data
       is behind the read gate. */
    setAdminKey(value) {
      adminKey = value || '';
      try {
        if (adminKey) localStorage.setItem(KEY_STORAGE, adminKey);
        else localStorage.removeItem(KEY_STORAGE);
      } catch { /* private browsing */ }
    },

    /* -- read -- */
    health:      ()            => request('/health'),
    ready:       ()            => request('/ready'),
    overview:    (range, t)    => request('/v1/analytics/overview' + qs({ range, tenant_id: t })),
    timeseries:  (range, t)    => request('/v1/analytics/timeseries' + qs({ range, tenant_id: t })),
    models:      (range, t)    => request('/v1/analytics/models' + qs({ range, tenant_id: t })),
    routerStats: (range)       => request('/v1/analytics/router' + qs({ range })),
    cacheStats:  (range)       => request('/v1/analytics/cache' + qs({ range })),
    pointers:    (params)      => request('/v1/analytics/pointers' + qs(params)),
    savings:     (range, t)    => request('/v1/analytics/savings' + qs({ range, tenant_id: t })),
    errors:      (range)       => request('/v1/analytics/errors' + qs({ range })),
    systemHealth:()            => request('/v1/analytics/health'),
    activity:    (limit = 20)  => request('/v1/analytics/activity' + qs({ limit })),
    tenants:     ()            => request('/v1/analytics/tenants'),
    history:     (params)      => request('/v1/history' + qs(params)),
    historyOne:  (id)          => request(`/v1/history/${encodeURIComponent(id)}`),
    config:      ()            => request('/v1/config'),
    controlStatus:()           => request('/v1/control/status'),
    routerInfo:  ()            => request('/v1/router/info'),

    /* -- write -- */
    explain:      (prompt)  => request('/v1/router/explain', { method: 'POST', body: JSON.stringify({ prompt }) }),

    /* Unlike explain(), this goes through the real pipeline: it calls a
       provider, bills for it, caches the answer and writes a history row.
       `model: "auto"` is a hint the router is free to override, which is
       exactly what every real client sends. */
    run: (prompt) => request('/v1/chat/completions', {
      method: 'POST',
      body: JSON.stringify({ model: 'auto', messages: [{ role: 'user', content: prompt }] }),
      withHeaders: true,
      timeout: 120000,
    }),
    feedback:     (body)    => request('/v1/feedback', { method: 'POST', body: JSON.stringify(body) }),
    updateConfig: (updates) => request('/v1/config', { method: 'PATCH', body: JSON.stringify(updates) }),
    reloadRouter: ()        => request('/v1/router/reload', { method: 'POST' }),
    trainRouter:  ()        => request('/v1/router/train', { method: 'POST', timeout: 600000 }),
    sweepCache:   ()        => request('/v1/cache/sweep', { method: 'POST' }),
    persistIndex: ()        => request('/v1/cache/persist', { method: 'POST' }),
    flushCache:   ()        => request('/v1/cache', { method: 'DELETE' }),
    invalidate:   (key)     => request(`/v1/pointers/${encodeURIComponent(key)}`, { method: 'DELETE' }),
    resetBreakers:()        => request('/v1/breaker/reset', { method: 'POST' }),
    createTenant: (body)    => request('/v1/tenants', { method: 'POST', body: JSON.stringify(body) }),
    deleteTenant: (id)      => request(`/v1/tenants/${encodeURIComponent(id)}`, { method: 'DELETE' }),

    csvUrl: (params) => baseUrl() + '/v1/history.csv' + qs(params),
  };
})();
