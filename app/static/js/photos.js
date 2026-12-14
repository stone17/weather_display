// Photo frame: drag & drop upload, thumbnail grid, show on display and delete.

import { api } from './api.js';
import { toast } from './toast.js';
import { applyStatus, onStatus, refreshPreviewImages } from './status.js';

const ALLOWED = ['.jpg', '.jpeg', '.png', '.bmp', '.webp'];
const MAX_BYTES = 25 * 1024 * 1024;

function renderGrid(photos) {
    const grid = document.getElementById('photoGrid');
    grid.replaceChildren(...photos.map((photo) => {
        const card = document.createElement('div');
        card.className = 'photo-card';
        card.dataset.photo = photo.name;
        const img = document.createElement('img');
        img.src = `/photos/${encodeURIComponent(photo.name)}?v=${photo.modified}`;
        img.alt = photo.name;
        img.loading = 'lazy';
        const meta = document.createElement('div');
        meta.className = 'photo-meta';
        meta.title = photo.name;
        meta.textContent = photo.name;
        const actions = document.createElement('div');
        actions.className = 'photo-actions';
        actions.innerHTML = '<button type="button" class="btn btn-sm btn-outline-primary" data-action="display-photo"><i class="bi bi-display"></i> Show</button>'
            + '<button type="button" class="btn btn-sm btn-outline-danger" data-action="delete-photo"><i class="bi bi-trash"></i></button>';
        actions.lastElementChild.setAttribute('aria-label', `Delete ${photo.name}`);
        card.append(img, meta, actions);
        return card;
    }));
    document.getElementById('photoEmpty').hidden = photos.length > 0;
    document.getElementById('photoCount').textContent = photos.length;
}

function validate(files) {
    const valid = [];
    files.forEach((file) => {
        const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
        if (!ALLOWED.includes(ext)) toast.error('Upload skipped', `${file.name}: unsupported file type.`);
        else if (file.size > MAX_BYTES) toast.error('Upload skipped', `${file.name}: larger than 25 MB.`);
        else valid.push(file);
    });
    return valid;
}

function upload(files) {
    const valid = validate([...files]);
    if (!valid.length) return;
    const body = new FormData();
    valid.forEach((file) => body.append('files', file));
    const progress = document.getElementById('uploadProgress');
    const bar = progress.querySelector('.progress-bar');
    progress.hidden = false;
    bar.style.width = '0%';

    // XMLHttpRequest because fetch() offers no upload progress events.
    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/photos');
    xhr.upload.addEventListener('progress', (e) => {
        if (e.lengthComputable) bar.style.width = `${Math.round((e.loaded / e.total) * 100)}%`;
    });
    xhr.addEventListener('load', () => {
        progress.hidden = true;
        let result = {};
        try { result = JSON.parse(xhr.responseText); } catch { result = { error: xhr.responseText }; }
        (result.rejected || []).forEach((r) => toast.error('Upload rejected', r.reason));
        if (result.saved?.length) toast.success('Upload complete', `Uploaded ${result.saved.length} photo(s).`);
        if (xhr.status >= 400 && !result.rejected?.length) toast.error('Upload failed', result.error || `HTTP ${xhr.status}`);
        if (result.photos) renderGrid(result.photos);
    });
    xhr.addEventListener('error', () => {
        progress.hidden = true;
        toast.error('Upload failed', 'Server not reachable.');
    });
    xhr.send(body);
}

async function onGridClick(event) {
    const button = event.target.closest('[data-action]');
    const card = event.target.closest('[data-photo]');
    if (!button || !card) return;
    const name = card.dataset.photo;
    if (button.dataset.action === 'delete-photo') {
        if (!window.confirm(`Delete ${name}?`)) return;
        try {
            renderGrid((await api.deletePhoto(name)).photos);
            toast.success('Photo deleted', name);
        } catch (err) {
            toast.error('Delete failed', err.message);
        }
    } else if (button.dataset.action === 'display-photo') {
        button.disabled = true;
        try {
            const result = await api.displayPhoto(name);
            applyStatus(result.status);
            refreshPreviewImages();
            toast.success('Showing photo', name);
        } catch (err) {
            toast.error('Could not show photo', err.message);
        } finally {
            button.disabled = false;
        }
    }
}

export function initPhotos() {
    const dropzone = document.getElementById('photoDropzone');
    const input = document.getElementById('photoInput');
    if (!dropzone || !input) return;
    input.addEventListener('change', () => {
        upload(input.files);
        input.value = '';
    });
    ['dragenter', 'dragover'].forEach((type) => dropzone.addEventListener(type, (e) => {
        e.preventDefault();
        dropzone.classList.add('dragover');
    }));
    ['dragleave', 'drop'].forEach((type) => dropzone.addEventListener(type, (e) => {
        e.preventDefault();
        dropzone.classList.remove('dragover');
    }));
    dropzone.addEventListener('drop', (e) => upload(e.dataTransfer.files));
    document.getElementById('photoGrid').addEventListener('click', onGridClick);
    onStatus((status) => {
        const banner = document.getElementById('photoModeBanner');
        if (banner) banner.hidden = status.mode === 'photo';
    });
}
