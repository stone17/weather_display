// Fetch wrapper: every non-2xx answer or network failure becomes an ApiError with a readable message.

export class ApiError extends Error {
    constructor(message, status = 0, payload = null) {
        super(message);
        this.name = 'ApiError';
        this.status = status;
        this.payload = payload;
    }
}

export async function apiFetch(url, options = {}) {
    let response;
    try {
        response = await fetch(url, { headers: { Accept: 'application/json' }, ...options });
    } catch (err) {
        throw new ApiError(`Server not reachable (${err.message})`);
    }
    let payload = null;
    const text = await response.text();
    if (text) {
        try {
            payload = JSON.parse(text);
        } catch {
            payload = { error: text.slice(0, 300) };
        }
    }
    if (!response.ok || (payload && payload.success === false)) {
        const detail = payload?.error || payload?.detail || response.statusText || 'Request failed';
        throw new ApiError(typeof detail === 'string' ? detail : JSON.stringify(detail), response.status, payload);
    }
    return payload ?? {};
}

export const api = {
    status: () => apiFetch('/api/status'),
    refresh: (force = false) => apiFetch(`/api/display/refresh${force ? '?force=true' : ''}`, { method: 'POST' }),
    saveSettings: (formData) => apiFetch('/api/settings', { method: 'POST', body: formData }),
    dither: (method, saturation) => {
        const body = new FormData();
        body.append('method', method);
        body.append('saturation_boost', saturation);
        return apiFetch('/api/dither', { method: 'POST', body });
    },
    searchCities: (query) => apiFetch(`/api/cities?q=${encodeURIComponent(query)}`),
    photos: () => apiFetch('/api/photos'),
    uploadPhotos: (formData) => apiFetch('/api/photos', { method: 'POST', body: formData }),
    displayPhoto: (name) => apiFetch(`/api/photos/${encodeURIComponent(name)}/display`, { method: 'POST' }),
    deletePhoto: (name) => apiFetch(`/api/photos/${encodeURIComponent(name)}`, { method: 'DELETE' }),
    logs: (since = 0, level = '') => apiFetch(`/api/logs?since=${since}&level=${encodeURIComponent(level)}`),
    clearLogs: () => apiFetch('/api/logs', { method: 'DELETE' }),
};
