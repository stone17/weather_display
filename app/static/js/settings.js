// Settings form: delegated, debounced auto-save plus contextual visibility of dependent fields.

import { api } from './api.js';
import { toast } from './toast.js';
import { applyStatus, markPreviewStale } from './status.js';

const SAVE_DELAY_MS = 700;
const TEXT_TYPES = new Set(['text', 'number', 'search', 'password', 'range', 'url', 'email']);

let form = null;
let saveTimer = null;
let saving = null;
let pendingVisualChange = false;

function setSaveState(state, text) {
    const el = document.getElementById('saveState');
    if (!el) return;
    el.className = `save-state ${state}`;
    el.textContent = text;
}

function isAutosaveField(el) {
    return el && el.form === form && el.name && !el.closest('[data-autosave-ignore]') && !el.hasAttribute('data-autosave-ignore');
}

async function saveNow() {
    clearTimeout(saveTimer);
    saveTimer = null;
    while (saving) await saving;  // never run two saves in parallel: the last state wins
    const visual = pendingVisualChange;
    pendingVisualChange = false;
    setSaveState('saving', 'Saving…');
    saving = (async () => {
        try {
            const result = await api.saveSettings(new FormData(form));
            setSaveState('saved', `Saved ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`);
            (result.warnings || []).forEach((w) => toast.warning('Setting not applied', w));
            applyStatus(result.status);
            if (visual) markPreviewStale(true);
        } catch (err) {
            setSaveState('error', 'Not saved');
            toast.error('Settings could not be saved', err.message);
        } finally {
            saving = null;
        }
    })();
    return saving;
}

export function scheduleSave(sourceEl = null) {
    if (!sourceEl || !sourceEl.hasAttribute('data-no-preview')) pendingVisualChange = true;
    setSaveState('saving', 'Unsaved changes');
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveNow, SAVE_DELAY_MS);
}

export function flushSave() {
    return saveTimer ? saveNow() : saving;
}

// --- contextual visibility -------------------------------------------------------------

function selectedProviders() {
    const ids = new Set([form.elements.weather_provider?.value]);
    form.querySelectorAll('[data-supp-provider]').forEach((sel) => sel.value && ids.add(sel.value));
    return ids;
}

const PROVIDER_CREDENTIALS = {
    openweathermap: ['openweathermap_api_key'],
    meteomatics: ['meteomatics_username', 'meteomatics_password'],
    google: ['google_api_key'],
    aqicn: ['aqicn_api_token'],
};

function isPlaceholder(value) {
    const v = (value || '').trim().toUpperCase();
    return !v || (v.startsWith('YOUR_') && v.endsWith('_HERE'));
}

function updateCredentials() {
    const needed = new Set();
    selectedProviders().forEach((p) => (PROVIDER_CREDENTIALS[p] || []).forEach((k) => needed.add(k)));
    form.querySelectorAll('[data-credential]').forEach((row) => {
        const show = needed.has(row.dataset.credential);
        row.hidden = !show;
        const input = row.querySelector('input');
        row.querySelector('[data-credential-warning]').hidden = !(show && isPlaceholder(input.value));
    });
    const select = form.elements.weather_provider;
    const note = document.getElementById('providerNote');
    if (select && note) note.textContent = select.selectedOptions[0]?.dataset.note || '';
}

function updateForecastStyle() {
    const style = form.querySelector('input[name="daily_forecast_style"]:checked')?.value || 'classic';
    form.querySelectorAll('[data-style-panel]').forEach((panel) => { panel.hidden = panel.dataset.stylePanel !== style; });
}

function updateHardware() {
    const option = form.elements.hardware_profile?.selectedOptions[0];
    if (!option) return;
    const fixed = Boolean(option.dataset.width);
    document.getElementById('genericSize').hidden = fixed;
    const hint = document.getElementById('fixedSizeHint');
    hint.hidden = !fixed;
    hint.textContent = fixed ? `Fixed resolution: ${option.dataset.width}×${option.dataset.height} px` : '';
    const format = form.elements.output_format.value;
    const allowed = (option.dataset.formats || '').split(',');
    const warning = document.getElementById('formatWarning');
    warning.hidden = allowed.includes(format);
    warning.textContent = `${option.textContent.trim()} needs a BMP image; ${format.toUpperCase()} will not display.`;
}

function updateToggles() {
    form.querySelectorAll('[data-toggles]').forEach((toggle) => {
        const target = document.getElementById(toggle.dataset.toggles);
        if (!target) return;
        target.toggleAttribute('data-disabled-group', !toggle.checked);
        target.querySelectorAll('input, select, button').forEach((el) => {
            // Keep values submitted (disabled inputs would be dropped from the form), just make them read-only.
            if (el.tagName === 'INPUT') el.readOnly = !toggle.checked;
        });
    });
}

function updateLegendHint() {
    const peak = form.elements.peak_leg_enabled;
    const hint = document.getElementById('stdLegendOverridden');
    if (peak && hint) hint.hidden = !peak.checked;
}

function updateOutputs() {
    document.querySelectorAll('output[data-output-for]').forEach((out) => {
        const input = document.getElementById(out.dataset.outputFor);
        if (input) out.textContent = Number(input.value).toFixed(1);
    });
}

export function refreshDependentFields() {
    updateCredentials();
    updateForecastStyle();
    updateHardware();
    updateToggles();
    updateLegendHint();
    updateOutputs();
}

// --- supplemental providers --------------------------------------------------------------

function nextSuppIndex() {
    const used = [...form.querySelectorAll('[data-supp-provider]')].map((s) => Number(s.name.split('_').pop()));
    return used.length ? Math.max(...used) + 1 : 0;
}

function addSuppRow() {
    const template = document.getElementById('suppProviderTemplate');
    const html = template.innerHTML.replaceAll('__INDEX__', String(nextSuppIndex()));
    document.getElementById('suppProvidersList').insertAdjacentHTML('beforeend', html);
    // An empty row is ignored by the server; the save happens once a provider is chosen.
}

// --- wiring ------------------------------------------------------------------------------

function onClick(event) {
    const action = event.target.closest('[data-action]');
    if (!action || !form.contains(action)) return;
    switch (action.dataset.action) {
        case 'add-supp':
            addSuppRow();
            break;
        case 'remove-supp':
            action.closest('[data-supp-row]').remove();
            refreshDependentFields();
            scheduleSave();
            break;
        case 'toggle-secret': {
            const input = action.parentElement.querySelector('input');
            input.type = input.type === 'password' ? 'text' : 'password';
            action.querySelector('i').className = `bi ${input.type === 'password' ? 'bi-eye' : 'bi-eye-slash'}`;
            break;
        }
        case 'toggle-series': {
            const details = action.closest('.series-row').querySelector('.series-details');
            details.hidden = !details.hidden;
            action.setAttribute('aria-expanded', String(!details.hidden));
            break;
        }
        case 'switch-to-photo':
            form.elements.display_mode.value = 'photo';
            form.elements.display_mode.dispatchEvent(new Event('change', { bubbles: true }));
            break;
        case 'strip-preset': {
            try {
                const colors = JSON.parse(action.dataset.presetColors || '{}');
                Object.entries(colors).forEach(([key, hex]) => {
                    const field = form.elements[`strip_color_${key}`];
                    if (field) field.value = hex;
                });
                scheduleSave();
            } catch (err) {
                toast.error('Could not apply colour preset', err.message);
            }
            break;
        }
        default:
            break;
    }
}

export function initSettings() {
    form = document.getElementById('settingsForm');
    if (!form) return;
    form.addEventListener('submit', (event) => event.preventDefault());  // Enter in a field must not reload the page
    form.addEventListener('change', (event) => {
        refreshDependentFields();
        if (['dithering_method', 'saturation_boost'].includes(event.target.name)) syncQuickDither();
        if (isAutosaveField(event.target)) scheduleSave(event.target);
    });
    form.addEventListener('input', (event) => {
        const el = event.target;
        updateOutputs();
        if (TEXT_TYPES.has(el.type) && isAutosaveField(el)) scheduleSave(el);
    });
    form.addEventListener('click', onClick);
    window.addEventListener('beforeunload', (event) => {
        if (saveTimer || saving) {
            flushSave();
            event.preventDefault();
        }
    });
    refreshDependentFields();
}

// The dashboard's quick dither controls start from the saved hardware settings.
function syncQuickDither() {
    const method = document.getElementById('quickDitherMethod');
    const saturation = document.getElementById('quickSaturation');
    if (method && form.elements.dithering_method) method.value = form.elements.dithering_method.value;
    if (saturation && form.elements.saturation_boost) saturation.value = form.elements.saturation_boost.value;
    updateOutputs();
}

export function setFieldValue(name, value) {
    const field = form?.elements[name];
    if (!field) return;
    field.value = value;
    refreshDependentFields();
}
