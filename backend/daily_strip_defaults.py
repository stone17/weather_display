# Defaults and colour presets for the strip style daily forecast (daily_forecast_strip in the config).

# Light E-Ink default palette: neutral greys use R == G == B so saturation_boost + dithering never
# introduce stray colour confetti, while line/rain colours map cleanly to primary e-ink inks.
LIGHT_STRIP_COLORS = {
    'bg_odd': '#ffffff',         # panel background of days 1, 3, 5, ...
    'bg_even': '#f2f2f2',        # panel background of days 2, 4, ...
    'separator': '#2b2b2b',      # thin line between panels
    'text': '#000000',
    'line_positive': '#14a814',
    'line_negative': '#0048e8',
    'zero_line': '#222222',
    'grid': '#4a4a4a',
    'band': '#7a7a7a',           # forecast uncertainty corridor (P10..P90 / spread)
    'rain': '#1858f0',
    'wind': '#d86800',           # wind speed line and gust area
}

# Optional DWD-inspired dark preset: panel blues keep R=0, G=0 so error-diffusion only mixes
# Black + Blue inks without yellow/green speckle noise.
DARK_STRIP_COLORS = {
    'bg_odd': '#00005c',
    'bg_even': '#000038',
    'separator': '#000000',
    'text': '#ffffff',
    'line_positive': '#24d824',
    'line_negative': '#e8f4ff',
    'zero_line': '#dcdcdc',
    'grid': '#c8c8c8',
    'band': '#d8d8d8',
    'rain': '#4898ff',
    'wind': '#f2b84b',
}

STRIP_COLOR_PRESETS = {
    'light': LIGHT_STRIP_COLORS,
    'dark': DARK_STRIP_COLORS,
}

# Every colour of the strip is user configurable (daily_forecast_strip.colors).
DEFAULT_STRIP_COLORS = dict(LIGHT_STRIP_COLORS)

DEFAULT_STRIP_CONFIG = {
    'days': 7,                    # number of forecast days shown in strip mode (3..8)
    'show_graph': True,
    'show_grid': True,
    'show_axis_labels': True,
    'show_band': True,
    'band_mode': 'auto',          # 'auto' (provider P10-P90, else lead-time spread) | 'provider' (native only)
    'use_hourly_data': True,      # real sub-daily temperatures across all available forecast days
    'auto_contrast': True,        # adapt text/grid/band colours to the panel colours
    'band_alpha': 0.35,
    'show_rain': True,
    'rain_alpha': 0.85,           # opacity of the rain bars
    'show_rain_labels': False,    # optional daily mm text row below the bars
    'show_wind': False,           # optional wind speed + gust overlay (off by default to keep band clear)
    'wind_line_width': 1.5,
    'line_width': 3,
    'icon_size': 46,
    'rain_full_scale_mm': None,   # None = default strip rain scale (12 mm/day or 4 mm/6h step)
    'colors': DEFAULT_STRIP_COLORS,
}
