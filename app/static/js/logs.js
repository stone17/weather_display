// System logs: polling, level filter and the error badge in the sidebar.

import { api } from './api.js';
import { toast } from './toast.js';

const POLL_VISIBLE_MS = 5000;
const POLL_HIDDEN_MS = 30000;
let level = '';
let latestId = 0;
let viewVisible = false;
let timer = null;

function row(entry) {
    const li = document.createElement('li');
    li.className = `level-${entry.level}`;
    const cells = [
        ['log-time', entry.time],
        ['log-level', entry.level],
        ['log-msg', entry.message],
    ];
    cells.forEach(([cls, text]) => {
        const span = document.createElement('span');
        span.className = cls;
        span.textContent = text;
        li.append(span);
    });
    const source = document.createElement('span');
    source.className = 'log-logger';
    source.textContent = ` [${entry.logger}]`;
    li.lastElementChild.append(source);
    return li;
}

function updateBadge(count) {
    const badge = document.getElementById('logErrorBadge');
    if (!badge) return;
    badge.classList.toggle('d-none', !count);
    badge.textContent = count;
}

let queue = Promise.resolve();

// Serialised: overlapping polls would fetch the same `since` id and add duplicate rows.
function load(options) {
    queue = queue.then(() => fetchEntries(options));
    return queue;
}

async function fetchEntries({ full = false } = {}) {
    try {
        const result = await api.logs(full ? 0 : latestId, level);
        const list = document.getElementById('logList');
        if (full) list.replaceChildren();
        // Entries arrive newest first; prepend them in order so the newest stays on top.
        [...result.entries].reverse().forEach((entry) => list.prepend(row(entry)));
        latestId = Math.max(latestId, result.latest_id || 0);
        document.getElementById('logEmpty').hidden = list.children.length > 0;
        updateBadge(result.error_count);
    } catch (err) {
        console.warn('Log refresh failed', err);
    }
}

function schedule() {
    clearTimeout(timer);
    timer = setTimeout(async () => {
        await load();
        schedule();
    }, viewVisible ? POLL_VISIBLE_MS : POLL_HIDDEN_MS);
}

export function initLogs() {
    const filter = document.querySelector('[data-log-filter]');
    filter?.addEventListener('click', (event) => {
        const button = event.target.closest('[data-level]');
        if (!button) return;
        level = button.dataset.level;
        filter.querySelectorAll('[data-level]').forEach((b) => b.classList.toggle('active', b === button));
        latestId = 0;
        load({ full: true });
    });
    document.getElementById('refreshLogsBtn')?.addEventListener('click', () => load({ full: true }));
    document.getElementById('clearLogsBtn')?.addEventListener('click', async () => {
        try {
            await api.clearLogs();
            latestId = 0;
            await load({ full: true });
        } catch (err) {
            toast.error('Could not clear logs', err.message);
        }
    });
    document.addEventListener('view:shown', (event) => {
        viewVisible = event.detail.view === 'logs';
        if (viewVisible) load();
        schedule();
    });
    load({ full: true });
    schedule();
}
