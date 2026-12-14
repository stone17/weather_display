// Entry point: wires all UI modules together.

import { initShell, initTabs } from './shell.js';
import { initSettings } from './settings.js';
import { initDashboard } from './dashboard.js';
import { initCitySearch } from './cities.js';
import { initPhotos } from './photos.js';
import { initLogs } from './logs.js';
import { refreshStatus } from './status.js';
import { toast } from './toast.js';

const STATUS_POLL_MS = 30000;

function init() {
    initShell();
    initTabs();
    initSettings();
    initDashboard();
    initCitySearch();
    initPhotos();
    initLogs();
    refreshStatus();
    setInterval(refreshStatus, STATUS_POLL_MS);
}

window.addEventListener('unhandledrejection', (event) => {
    toast.error('Unexpected error', event.reason?.message || String(event.reason));
});

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
} else {
    init();
}
