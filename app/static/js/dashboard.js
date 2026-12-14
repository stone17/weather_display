// Dashboard: display updates, preview mode toggle and the quick dither test.

import { api } from './api.js';
import { toast } from './toast.js';
import { applyStatus, markPreviewStale, refreshPreviewImages } from './status.js';
import { flushSave, setFieldValue } from './settings.js';

const PREVIEW_KEY = 'displayStudio.previewMode';
let updating = false;

function setBusy(buttons, busy, label) {
    buttons.forEach((btn) => {
        btn.disabled = busy;
        if (busy) {
            btn.dataset.label = btn.innerHTML;
            btn.innerHTML = `<span class="spinner-border spinner-border-sm"></span> ${label}`;
        } else if (btn.dataset.label) {
            btn.innerHTML = btn.dataset.label;
        }
    });
}

export async function updateDisplay(force = false) {
    if (updating) return;
    updating = true;
    const buttons = [document.getElementById('updateDisplayBtn'), ...document.querySelectorAll('[data-action="update-display"]')].filter(Boolean);
    setBusy(buttons, true, 'Updating…');
    try {
        await flushSave();  // render with the settings the user just changed
        const result = await api.refresh(force);
        applyStatus(result.status);
        markPreviewStale(false);
        refreshPreviewImages();
        toast.success('Display updated', result.time);
    } catch (err) {
        const recent = (err.payload?.recent_errors || []).map((e) => e.message).slice(0, 2).join(' | ');
        toast.error('Display update failed', recent && !err.message.includes(recent) ? `${err.message}\n${recent}` : err.message);
        if (err.payload?.status) applyStatus(err.payload.status);
    } finally {
        setBusy(buttons, false);
        updating = false;
    }
}

async function applyQuickDither() {
    const method = document.getElementById('quickDitherMethod').value;
    const saturation = document.getElementById('quickSaturation').value;
    const button = document.getElementById('applyDitherBtn');
    setBusy([button], true, 'Dithering…');
    try {
        const result = await api.dither(method, saturation);
        // Keep the hardware settings in sync: the quick test is persisted as the active method.
        setFieldValue('dithering_method', method);
        setFieldValue('saturation_boost', saturation);
        applyStatus(result.status);
        refreshPreviewImages();
        toast.success('Dithering applied', result.message);
    } catch (err) {
        toast.error('Dithering failed', err.message);
    } finally {
        setBusy([button], false);
    }
}

function setPreviewMode(mode) {
    const area = document.getElementById('previewArea');
    if (!area) return;
    area.dataset.mode = mode;
    document.querySelectorAll('[data-preview-mode]').forEach((b) => b.classList.toggle('active', b.dataset.previewMode === mode));
    localStorage.setItem(PREVIEW_KEY, mode);
}

function previewBox(img) {
    return img.closest('figure') || img;
}

function showPreview(img, ok) {
    previewBox(img).hidden = !ok;
    const empty = document.getElementById('previewEmpty');
    if (!empty || !img.closest('#previewArea')) return;
    const images = [...document.querySelectorAll('#previewArea [data-preview-img]')];
    empty.hidden = images.some((i) => !previewBox(i).hidden);
}

function watchPreviewImages() {
    document.querySelectorAll('[data-preview-img]').forEach((img) => {
        img.addEventListener('error', () => showPreview(img, false));
        img.addEventListener('load', () => showPreview(img, true));
        // A fast 404 can finish before this module runs: check the current state too.
        if (img.complete) showPreview(img, img.naturalWidth > 0);
    });
}

export function initDashboard() {
    document.getElementById('updateDisplayBtn')?.addEventListener('click', () => updateDisplay(false));
    document.addEventListener('click', (event) => {
        const updateBtn = event.target.closest('[data-action="update-display"]');
        if (updateBtn) updateDisplay(updateBtn.dataset.force === 'true');
        const modeBtn = event.target.closest('[data-preview-mode]');
        if (modeBtn) setPreviewMode(modeBtn.dataset.previewMode);
    });
    document.getElementById('applyDitherBtn')?.addEventListener('click', applyQuickDither);

    const wide = window.matchMedia('(min-width: 992px)').matches;
    setPreviewMode(localStorage.getItem(PREVIEW_KEY) || (wide ? 'split' : 'eink'));
    watchPreviewImages();
}
