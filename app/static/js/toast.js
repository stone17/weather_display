// Toast notifications. Errors and warnings stay until closed with "x"; success/info toasts fade after a few seconds.

const AUTO_HIDE_MS = 4000;
const PERSISTENT = new Set(['error', 'warning']);
const ICONS = { error: 'bi-x-octagon', warning: 'bi-exclamation-triangle', success: 'bi-check-circle', info: 'bi-info-circle' };

function container() {
    return document.getElementById('toastContainer');
}

export function showToast({ type = 'info', title, message = '', autoHide } = {}) {
    const host = container();
    if (!host) return null;
    const toast = document.createElement('div');
    toast.className = `app-toast toast-${type}`;
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');

    const head = document.createElement('div');
    head.className = 'app-toast-title';
    const icon = document.createElement('i');
    icon.className = `bi ${ICONS[type] || ICONS.info}`;
    head.append(icon, ` ${title || type[0].toUpperCase() + type.slice(1)}`);

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'app-toast-close';
    close.setAttribute('aria-label', 'Close notification');
    close.textContent = '×';
    close.addEventListener('click', () => toast.remove());

    toast.append(head, close);
    if (message) {
        const body = document.createElement('div');
        body.className = 'app-toast-body';
        body.textContent = message;
        toast.append(body);
    }
    const time = document.createElement('div');
    time.className = 'app-toast-time';
    time.textContent = new Date().toLocaleTimeString();
    toast.append(time);

    host.append(toast);
    const hide = autoHide ?? !PERSISTENT.has(type);
    if (hide) setTimeout(() => toast.remove(), AUTO_HIDE_MS);
    return toast;
}

export const toast = {
    error: (title, message) => showToast({ type: 'error', title, message }),
    warning: (title, message) => showToast({ type: 'warning', title, message }),
    success: (title, message) => showToast({ type: 'success', title, message }),
    info: (title, message) => showToast({ type: 'info', title, message }),
};
