"""Prepares everything the Jinja templates need, so templates contain markup only."""
from PIL import ImageColor

from daily_strip_defaults import DEFAULT_STRIP_CONFIG, STRIP_COLOR_PRESETS
from display_drivers import HARDWARE_PROFILES
from providers.registry import CREDENTIAL_LABELS, ICON_PACKS, PROVIDERS, SUPPLEMENTAL_PARAMETERS
from config_form_parser import GraphSection

DITHER_METHODS = [
    ("Basic", [("none", "None (nearest colour)"), ("floyd_steinberg", "Floyd-Steinberg (fast)"),
               ("floyd_steinberg_redmean", "Floyd-Steinberg (redmean)")]),
    ("Ordered", [("bayer_2", "Bayer 2×2"), ("bayer_4", "Bayer 4×4")]),
    ("Error diffusion (high quality)", [("stucki", "Stucki"), ("jarvis", "Jarvis, Judice & Ninke"),
                                        ("burkes", "Burkes"), ("sierra3", "Sierra 3")]),
]

OUTPUT_FORMATS = [("png", "PNG"), ("bmp8", "BMP 8-bit"), ("bmp24", "BMP 24-bit")]

# Graph series rows: (parameter, label, default colour, default axis, tab)
GRAPH_SERIES = [
    {"param": "temp", "label": "Temperature", "color": "#000000", "axis": "left", "tab": "standard"},
    {"param": "feels_like", "label": "Feels like", "color": "#808080", "axis": "left", "tab": "standard"},
    {"param": "rain", "label": "Rain", "color": "#0000FF", "axis": "right", "tab": "standard"},
    {"param": "humidity", "label": "Humidity", "color": "#555555", "axis": "right", "tab": "standard"},
    {"param": "pressure", "label": "Pressure", "color": "#800080", "axis": "right", "tab": "standard"},
    {"param": "uvi", "label": "UV index", "color": "#FFA500", "axis": "right", "tab": "standard"},
    {"param": "wind_speed", "label": "Wind speed", "color": "#008000", "axis": "right", "tab": "wind"},
    {"param": "wind_gust", "label": "Wind gusts", "color": "#FF0000", "axis": "right", "tab": "wind"},
]
LINK_TARGETS = [("", "None"), ("temp", "Temperature"), ("wind_speed", "Wind speed"), ("rain", "Rain")]

CURRENT_DETAILS = [("feels_like", "Feels like"), ("humidity", "Humidity"), ("wind_speed", "Wind"), ("aqi", "AQI")]
DAILY_DETAILS = [("temp", "Temp"), ("rain", "Rain"), ("wind", "Wind"), ("uvi", "UV"), ("aqi_pm25", "AQI")]
DAILY_COLORS = [("daily_color_text", "text", "Text", "#000000"), ("daily_color_rain", "blue", "Rain", "#0000C8"),
                ("daily_color_wind", "green", "Wind", "#00B400"), ("daily_color_uvi", "orange", "UV", "#FF8C00"),
                ("daily_color_aqi", "aqi", "AQI", "#800080")]
STRIP_COLOR_LABELS = {
    'bg_odd': 'Panel (odd days)', 'bg_even': 'Panel (even days)', 'separator': 'Separator', 'text': 'Text',
    'line_positive': 'Line above 0', 'line_negative': 'Line below 0', 'zero_line': 'Zero line',
    'grid': 'Grid / labels', 'band': 'Uncertainty band', 'rain': 'Rain bars', 'wind': 'Wind'}
STRIP_FLAGS = [('show_graph', 'Temperature graph'), ('show_band', 'Uncertainty band'),
               ('use_hourly_data', 'Sub-daily curve & 6h rain'), ('auto_contrast', 'Auto contrast'),
               ('show_grid', 'Grid lines'), ('show_axis_labels', 'Axis labels'),
               ('show_rain', 'Rain bars'), ('show_rain_labels', 'Rain mm labels'), ('show_wind', 'Wind graph')]
STRIP_NUMBERS = [('days', 'Forecast days', 1, 3, 8), ('line_width', 'Line width', 0.5, 0.5, None),
                 ('band_alpha', 'Band opacity', 0.05, 0, 1), ('rain_alpha', 'Rain opacity', 0.05, 0, 1),
                 ('wind_line_width', 'Wind line width', 0.5, 0.5, None), ('icon_size', 'Icon size (px)', 1, 16, None),
                 ('rain_full_scale_mm', 'Rain max (mm/day)', 0.5, 0.5, None)]
STRIP_BAND_MODES = [
    ('auto', 'Provider percentiles (or estimated spread)'),
    ('provider', 'Provider percentiles only (MET Norway)'),
]
STRIP_PRESET_BUTTONS = [
    ('light', 'Light (E-Ink)', STRIP_COLOR_PRESETS['light']),
    ('dark', 'Dark (DWD)', STRIP_COLOR_PRESETS['dark']),
]


def to_hex(value, fallback="#000000"):
    """Colour inputs only accept #rrggbb: converts names like 'lightgrey' or RGB tuples."""
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return "#{:02x}{:02x}{:02x}".format(*[int(c) for c in value[:3]])
    try:
        return "#{:02x}{:02x}{:02x}".format(*ImageColor.getrgb(str(value))[:3])
    except (ValueError, TypeError):
        return fallback


def graph_rows(config):
    """Per-series state for the graph editor (existing config entry or defaults)."""
    graph = config.get('graph_24h_forecast_config') or {}
    series = graph.get('series', []) or []
    band = next((s for s in series if GraphSection.is_wind_band(s)), None)
    rows = []
    for spec in GRAPH_SERIES:
        conf = next((s for s in series if s.get('parameter') == spec['param']), None)
        active = conf is not None
        conf = conf or {}
        axis = conf.get('axis', spec['axis'])
        if active and (conf.get('show_y_axis_tick_labels') is False or conf.get('show_y_axis_ticks') is False):
            axis = f"{axis}_hidden"
        if spec['param'] == 'wind_gust' and band:
            fill = "fill_from_wind"
        else:
            fill = "fill_to_zero" if conf.get('plot_type') == 'fill_between' else "none"
        symbols = conf.get('weather_symbols') or {}
        rows.append({
            **spec, "active": active, "conf": conf, "axis_value": axis, "fill": fill,
            "color_value": to_hex(conf.get('color', spec['color'])),
            "color_neg": to_hex(conf.get('color_negative', '#0000FF')),
            "linked_to": conf.get('linked_to', 'temp' if spec['param'] == 'feels_like' and 'linked_to' not in conf else ''),
            "symbols": symbols,
            "band_color": to_hex((band or {}).get('color', '#90EE90')) if spec['param'] == 'wind_gust' else None,
        })
    return rows


def build_page_context(svc):
    config = svc.config.data
    graph = config.get('graph_24h_forecast_config') or {}
    strip = config.get('daily_forecast_strip') or {}
    return {
        "config": config,
        "status": svc.status(),
        "providers": [{"id": pid, **info} for pid, info in PROVIDERS.items()],
        "credential_labels": CREDENTIAL_LABELS,
        "supplemental_params": SUPPLEMENTAL_PARAMETERS,
        "icon_packs": ICON_PACKS,
        "hardware_profiles": HARDWARE_PROFILES,
        "dither_methods": DITHER_METHODS,
        "output_formats": OUTPUT_FORMATS,
        "current_details": CURRENT_DETAILS,
        "daily_details": DAILY_DETAILS,
        "daily_colors": [(field, label, to_hex((config.get('daily_forecast_colors') or {}).get(key, default)))
                         for field, key, label, default in DAILY_COLORS],
        "graph": graph,
        "graph_rows": graph_rows(config),
        "link_targets": LINK_TARGETS,
        "legend": graph.get('legend') or {},
        "strip": strip,
        "strip_colors": [(key, label, to_hex((strip.get('colors') or {}).get(key, DEFAULT_STRIP_CONFIG['colors'][key])))
                         for key, label in STRIP_COLOR_LABELS.items()],
        "strip_flags": [(flag, label, strip.get(flag, DEFAULT_STRIP_CONFIG[flag])) for flag, label in STRIP_FLAGS],
        "strip_numbers": [(key, label, step, lo, hi, strip.get(key, DEFAULT_STRIP_CONFIG[key])) for key, label, step, lo, hi in STRIP_NUMBERS],
        "strip_band_modes": STRIP_BAND_MODES,
        "strip_band_mode": strip.get('band_mode', DEFAULT_STRIP_CONFIG['band_mode']),
        "strip_presets": STRIP_PRESET_BUTTONS,
        "photos": svc.photos.list(),
        "to_hex": to_hex,
    }
