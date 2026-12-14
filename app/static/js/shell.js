// App shell: view routing (#hash), collapsible desktop sidebar and the mobile off-canvas drawer.

const COLLAPSE_KEY = 'displayStudio.sidebarCollapsed';
const DEFAULT_VIEW = 'dashboard';
const MOBILE_QUERY = window.matchMedia('(max-width: 991.98px)');

function setDrawer(open) {
    document.body.classList.toggle('sidebar-open', open);
    document.getElementById('menuToggle')?.setAttribute('aria-expanded', String(open));
}

function showView(name) {
    const views = document.querySelectorAll('.view[data-view]');
    const target = [...views].some((v) => v.dataset.view === name) ? name : DEFAULT_VIEW;
    views.forEach((view) => { view.hidden = view.dataset.view !== target; });
    document.querySelectorAll('[data-nav]').forEach((link) => {
        link.classList.toggle('active', link.dataset.nav === target);
        link.toggleAttribute('aria-current', link.dataset.nav === target);
    });
    document.dispatchEvent(new CustomEvent('view:shown', { detail: { view: target } }));
}

export function navigate(view) {
    window.location.hash = view;
}

export function initShell() {
    if (localStorage.getItem(COLLAPSE_KEY) === '1') document.body.classList.add('sidebar-collapsed');

    document.getElementById('sidebarCollapse')?.addEventListener('click', () => {
        const collapsed = document.body.classList.toggle('sidebar-collapsed');
        localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0');
    });
    document.getElementById('menuToggle')?.addEventListener('click', () => {
        setDrawer(!document.body.classList.contains('sidebar-open'));
    });
    document.getElementById('sidebarBackdrop')?.addEventListener('click', () => setDrawer(false));
    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') setDrawer(false);
    });
    document.querySelectorAll('[data-nav]').forEach((link) => {
        link.addEventListener('click', () => { if (MOBILE_QUERY.matches) setDrawer(false); });
    });
    MOBILE_QUERY.addEventListener('change', () => setDrawer(false));

    window.addEventListener('hashchange', () => showView(window.location.hash.slice(1)));
    showView(window.location.hash.slice(1) || DEFAULT_VIEW);
}

// Generic tab groups: <div class="segmented" data-tabs="x"> buttons[data-tab] + [data-tab-group="x"] [data-tab-panel]
export function initTabs(root = document) {
    root.querySelectorAll('[data-tabs]').forEach((bar) => {
        const group = root.querySelector(`[data-tab-group="${bar.dataset.tabs}"]`);
        bar.addEventListener('click', (event) => {
            const button = event.target.closest('[data-tab]');
            if (!button || !group) return;
            bar.querySelectorAll('[data-tab]').forEach((b) => b.classList.toggle('active', b === button));
            group.querySelectorAll('[data-tab-panel]').forEach((panel) => {
                panel.hidden = panel.dataset.tabPanel !== button.dataset.tab;
            });
        });
    });
}
