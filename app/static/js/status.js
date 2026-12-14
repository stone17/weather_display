// Server status: header pills, dashboard summary, stale-preview banner and preview image refresh.

import { api } from './api.js';

let current = null;
const listeners = new Set();

export function getStatus() {
    return current;
}

export function onStatus(callback) {
    listeners.add(callback);
    if (current) callback(current);
}

function setText(id, text) {
    const el = document.getElementById(id);
    if (el) el.textContent = text;
}

function setWarning(id, text) {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = text || '';
    el.hidden = !text;
}

function renderPills(status) {
    const mode = document.getElementById('modePill');
    if (mode) {
        mode.innerHTML = status.mode === 'photo'
            ? '<i class="bi bi-images"></i> Photo frame'
            : '<i class="bi bi-cloud-sun"></i> Weather';
    }
    const mqtt = document.getElementById('mqttPill');
    if (mqtt) {
        // Only show MQTT state when MQTT is enabled: a disabled feature is not an error.
        mqtt.hidden = !status.mqtt.enabled;
        mqtt.className = `pill ${status.mqtt.connected ? 'pill-ok' : 'pill-bad'}`;
        mqtt.textContent = status.mqtt.connected ? 'MQTT connected' : 'MQTT offline';
    }
    const mqttDetail = document.getElementById('mqttStatusPill');
    if (mqttDetail) {
        mqttDetail.className = `pill ${!status.mqtt.enabled ? 'pill-muted' : status.mqtt.connected ? 'pill-ok' : 'pill-bad'}`;
        mqttDetail.textContent = !status.mqtt.enabled ? 'Disabled' : status.mqtt.connected ? 'Connected' : 'Not connected';
    }
    const auto = document.getElementById('autoPill');
    if (auto) {
        auto.hidden = !status.auto_interval;
        auto.textContent = `Auto ${status.auto_interval} min`;
    }
}

function renderSummary(status) {
    setText('summaryProvider', status.provider_label);
    const { latitude, longitude } = status.location;
    setText('summaryLocation', latitude != null ? `${latitude}, ${longitude}` : 'No location set');
    const missing = Object.entries(status.missing_credentials || {});
    setWarning('summaryCredentials', missing.length ? `Missing credentials for ${missing.map(([p]) => p).join(', ')}` : '');
    setText('summaryHardware', status.hardware_label);
    setText('summaryHardwareDetail', `${status.resolution} · ${status.output_format.toUpperCase()} · ${status.dithering_method}`);
    setWarning('summaryFormatWarning', status.format_warning);
    setText('summaryLastUpdate', status.last_update || 'Never');
    const result = status.last_result;
    setText('summaryLastResult', result ? `${result.success ? 'OK' : 'Failed'} · ${result.trigger} · ${result.message}` : '');
    const stale = document.getElementById('staleBanner');
    if (stale) stale.hidden = !status.preview_stale;
    const badge = document.getElementById('logErrorBadge');
    if (badge) {
        badge.hidden = false;
        badge.classList.toggle('d-none', !status.error_count);
        badge.textContent = status.error_count;
    }
}

export function applyStatus(status) {
    if (!status) return;
    current = status;
    renderPills(status);
    renderSummary(status);
    listeners.forEach((cb) => cb(status));
}

export async function refreshStatus() {
    try {
        applyStatus(await api.status());
    } catch (err) {
        console.warn('Status refresh failed', err);
    }
    return current;
}

export function refreshPreviewImages() {
    const stamp = Date.now();
    document.querySelectorAll('[data-preview-img]').forEach((img) => {
        img.hidden = false;
        img.src = `/image/${img.dataset.previewImg}?t=${stamp}`;
    });
}

export function markPreviewStale(stale = true) {
    const banner = document.getElementById('staleBanner');
    if (banner) banner.hidden = !stale;
}
