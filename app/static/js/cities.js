// City search: geocoding lookup with an inline result list that fills latitude/longitude.

import { api } from './api.js';
import { toast } from './toast.js';
import { scheduleSave } from './settings.js';

function describe(city) {
    return [city.admin1, city.country].filter(Boolean).join(', ');
}

function renderResults(list, results, onPick) {
    list.replaceChildren();
    if (!results.length) {
        const empty = document.createElement('div');
        empty.className = 'preview-empty';
        empty.textContent = 'No matching places found.';
        list.append(empty);
    }
    results.forEach((city) => {
        const option = document.createElement('button');
        option.type = 'button';
        option.setAttribute('role', 'option');
        const name = document.createElement('strong');
        name.textContent = city.name;
        const detail = document.createElement('small');
        detail.textContent = ` ${describe(city)} · ${city.latitude.toFixed(3)}, ${city.longitude.toFixed(3)}${city.timezone ? ` · ${city.timezone}` : ''}`;
        option.append(name, detail);
        option.addEventListener('click', () => onPick(city));
        list.append(option);
    });
    list.hidden = false;
}

export function initCitySearch() {
    const input = document.getElementById('citySearchInput');
    const button = document.getElementById('citySearchBtn');
    const list = document.getElementById('cityResults');
    if (!input || !button || !list) return;

    const pick = (city) => {
        const lat = document.getElementById('inputLatitude');
        const lon = document.getElementById('inputLongitude');
        lat.value = city.latitude;
        lon.value = city.longitude;
        list.hidden = true;
        input.value = `${city.name}${city.country ? `, ${city.country}` : ''}`;
        scheduleSave(lat);
        toast.success('Location set', `${city.name} (${city.latitude.toFixed(3)}, ${city.longitude.toFixed(3)})`);
    };

    const search = async () => {
        const query = input.value.trim();
        if (query.length < 2) {
            toast.warning('City search', 'Enter at least two characters.');
            return;
        }
        button.disabled = true;
        try {
            const result = await api.searchCities(query);
            renderResults(list, result.results || [], pick);
        } catch (err) {
            toast.error('City search failed', err.message);
        } finally {
            button.disabled = false;
        }
    };

    button.addEventListener('click', search);
    input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            search();
        } else if (event.key === 'Escape') {
            list.hidden = true;
        }
    });
    document.addEventListener('click', (event) => {
        if (!event.target.closest('.city-search')) list.hidden = true;
    });
}
