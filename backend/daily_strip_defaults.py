# Defaults for the strip style daily forecast (daily_forecast_strip in the config)

# Every colour of the strip is user configurable (daily_forecast_strip.colors).
DEFAULT_STRIP_COLORS = {
    'bg_odd': '#33405c',        # panel background of days 1, 3, 5, ...
    'bg_even': '#1b2745',       # panel background of days 2, 4, ...
    'separator': '#0b1020',     # thin line between panels
    'text': '#ffffff',
    'line_positive': '#3cc83c',
    'line_negative': '#6ec8f0',
    'zero_line': '#c8cfe0',
    'grid': '#6b7690',
    'band': '#a0a8b8',          # shaded area between daily min and max
    'rain': '#6af0f0',
    'wind': '#f2b84b',          # wind speed line and gust area
}

DEFAULT_STRIP_CONFIG = {
    'show_graph': True,
    'show_grid': True,
    'show_axis_labels': True,
    'show_band': True,
    'use_hourly_data': True,      # real hourly temperatures for the first ~48h
    'auto_contrast': True,        # adapt text/grid/band colours to the panel colours
    'band_alpha': 0.35,
    'show_rain': True,
    'rain_alpha': 0.8,            # opacity of the rain bars
    'show_rain_labels': True,     # daily mm amount below the bars
    'show_wind': True,
    'wind_line_width': 1.5,
    'line_width': 3,
    'icon_size': 56,
    'rain_full_scale_mm': None,   # None = same ceiling as the rain axis of the main graph
    'colors': DEFAULT_STRIP_COLORS,
}
