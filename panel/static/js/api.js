// Tiny fetch wrapper around the panel JSON API.

export class ApiError extends Error {
  constructor(message, { code = 'error', status = 0, fields = {} } = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.fields = fields || {};
  }
}

async function request(path, { method = 'GET', body, signal, timeout = 90000 } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  if (signal) {
    if (signal.aborted) controller.abort();
    else signal.addEventListener('abort', () => controller.abort(), { once: true });
  }
  const options = {
    method,
    headers: { Accept: 'application/json' },
    credentials: 'same-origin',
    signal: controller.signal,
  };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    if (error && error.name === 'AbortError') {
      throw new ApiError('Request timed out', { code: 'client_timeout', status: 0 });
    }
    throw new ApiError('Network error', { code: 'network_error', status: 0 });
  } finally {
    clearTimeout(timer);
  }
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    const info = (data && data.error) || {};
    throw new ApiError(info.message || `HTTP ${response.status}`, {
      code: info.code || 'http_error',
      status: response.status,
      fields: info.fields || {},
    });
  }
  if (data === null && text) {
    throw new ApiError('Invalid server reply', { code: 'invalid_reply', status: response.status });
  }
  return data;
}

export const api = {
  health: () => request('/api/health'),
  dashboard: () => request('/api/dashboard'),
  catalog: () => request('/api/projects/catalog'),
  projectConfig: (projectUrl) => request('/api/projects/config', { method: 'POST', body: { project_url: projectUrl } }),
  attach: (payload) => request('/api/projects/attach', { method: 'POST', body: payload, timeout: 100000 }),
  projectAction: (projectUrl, action) =>
    request('/api/projects/action', { method: 'POST', body: { project_url: projectUrl, action } }),
  setShare: (projectUrl, share) =>
    request('/api/projects/share', { method: 'PUT', body: { project_url: projectUrl, resource_share: share }, timeout: 70000 }),
  taskAction: (projectUrl, name, action) =>
    request('/api/tasks/action', { method: 'POST', body: { project_url: projectUrl, name, action } }),
  runMode: (mode) => request('/api/run-mode', { method: 'POST', body: { mode } }),
  logs: (params = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== '') qs.set(key, String(value));
    });
    const suffix = qs.toString();
    return request(`/api/logs${suffix ? `?${suffix}` : ''}`);
  },
  getSettings: () => request('/api/settings'),
  saveCompute: (payload) => request('/api/settings/compute', { method: 'PUT', body: payload }),
  patchUi: (payload) => request('/api/settings/ui', { method: 'PATCH', body: payload }),
  patchNotifications: (payload) => request('/api/settings/notifications', { method: 'PATCH', body: payload }),
  notifications: (limit = 30) => request(`/api/notifications?limit=${limit}`),
  updates: (force = false) => request(`/api/updates${force ? '?force=true' : ''}`),
  exportConfigUrl: '/api/config/export',
  importConfig: (payload) => request('/api/config/import', { method: 'POST', body: payload, timeout: 100000 }),
};
