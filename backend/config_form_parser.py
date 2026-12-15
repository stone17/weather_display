"""Turns the flat web settings form into the nested config structure without losing stored values.

Every view of the settings UI posts a hidden `<section>_form_present` marker. Fields of a section
are only applied when its marker is present, so partial posts never reset unrelated settings and
values that have no form control (font weights, occupancy factors, extra series) are preserved.
"""
import copy
import logging

from daily_strip_defaults import DEFAULT_STRIP_COLORS
from display_drivers import HARDWARE_PROFILES
from providers.registry import normalize_provider_id, PROVIDERS, ICON_PACKS
from weather_graph_defaults import GRAPH_SERIES_DEFAULTS

logger = logging.getLogger(__name__)

TRUE_VALUES = {"true", "on", "1", "yes"}


class FormReader:
    """Typed, validated access to raw form values; collects human readable warnings."""

    def __init__(self, form: dict):
        self.form = form
        self.warnings = []

    def has(self, key):
        return key in self.form

    def raw(self, key, default=None):
        value = self.form.get(key, default)
        if isinstance(value, list) and value and not isinstance(default, list):
            return value[-1]
        return value

    def text(self, key, default=None):
        value = self.raw(key, default)
        return value.strip() if isinstance(value, str) else value

    def flag(self, key) -> bool:
        value = self.raw(key)
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in TRUE_VALUES if value is not None else False

    def items(self, key):
        value = self.form.get(key, [])
        if value is None:
            return []
        if isinstance(value, (list, tuple)):
            return [str(v) for v in value if str(v) != ""]
        return [v.strip() for v in str(value).split(",") if v.strip()]

    def number(self, key, cast, default=None, minimum=None, maximum=None, label=None):
        """Parses a number; on blank/invalid/out-of-range input returns `default` and records a warning."""
        raw = self.raw(key)
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            return default
        try:
            value = cast(float(raw)) if cast is int else cast(raw)
        except (TypeError, ValueError):
            self.warnings.append(f"{label or key}: '{raw}' is not a valid number; kept {default}.")
            return default
        if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
            self.warnings.append(f"{label or key}: {value} is outside {minimum}..{maximum}; kept {default}.")
            return default
        return value

    def choice(self, key, allowed, default):
        value = self.text(key)
        if value is None:
            return default
        if value not in allowed:
            self.warnings.append(f"{key}: unknown option '{value}'; kept {default}.")
            return default
        return value


class FormSection:
    """Parent class for one settings section. Children implement `apply(reader, current, updates)`."""
    marker = None

    def is_present(self, reader: FormReader) -> bool:
        return reader.has(self.marker)

    def apply(self, reader: FormReader, current: dict, updates: dict):
        raise NotImplementedError


class GeneralSection(FormSection):
    marker = "general_form_present"

    def apply(self, reader, current, updates):
        updates["display_mode"] = reader.choice("display_mode", ["weather", "photo"], current.get("display_mode", "weather"))


class HardwareSection(FormSection):
    marker = "hardware_form_present"
    DITHER_METHODS = ["none", "floyd_steinberg", "floyd_steinberg_redmean", "bayer_2", "bayer_4",
                      "stucki", "jarvis", "burkes", "sierra3"]

    def apply(self, reader, current, updates):
        hw = reader.choice("hardware_profile", list(HARDWARE_PROFILES), current.get("hardware_profile", "generic"))
        updates["hardware_profile"] = hw
        profile = HARDWARE_PROFILES[hw]
        if profile["width"]:
            updates["display_width"], updates["display_height"] = profile["width"], profile["height"]
        else:
            updates["display_width"] = reader.number("display_width", int, current.get("display_width", 600), 16, 4096, "Width")
            updates["display_height"] = reader.number("display_height", int, current.get("display_height", 448), 16, 4096, "Height")

        updates["dithering_method"] = reader.choice("dithering_method", self.DITHER_METHODS, current.get("dithering_method", "floyd_steinberg"))
        updates["output_format"] = reader.choice("output_format", ["png", "bmp8", "bmp24"], current.get("output_format", "png"))
        updates["saturation_boost"] = reader.number("saturation_boost", float, _as_float(current.get("saturation_boost"), 1.5), 0.0, 4.0, "Saturation boost")
        updates["update_interval_minutes"] = reader.number("update_interval_minutes", int, _as_int(current.get("update_interval_minutes"), 0), 0, 10080, "Auto-update interval")

        updates["enable_server_push"] = reader.flag("enable_server_push")
        updates["server_ip"] = reader.text("server_ip", current.get("server_ip", ""))
        updates["enable_mqtt"] = reader.flag("enable_mqtt")
        updates["mqtt_broker"] = reader.text("mqtt_broker", current.get("mqtt_broker", ""))
        updates["mqtt_port"] = reader.number("mqtt_port", int, _as_int(current.get("mqtt_port"), 1883), 1, 65535, "MQTT port")
        updates["mqtt_user"] = reader.text("mqtt_user", current.get("mqtt_user", ""))
        updates["mqtt_password"] = reader.raw("mqtt_password", current.get("mqtt_password", ""))


class PhotoSection(FormSection):
    marker = "photo_form_present"

    def apply(self, reader, current, updates):
        updates["photo_sort_order"] = reader.choice("photo_sort_order", ["random", "alphabetical"], current.get("photo_sort_order", "random"))


class WeatherSection(FormSection):
    marker = "weather_form_present"
    SECRET_KEYS = ["openweathermap_api_key", "meteomatics_username", "meteomatics_password", "google_api_key", "aqicn_api_token"]
    CURRENT_DETAILS = ["feels_like", "humidity", "wind_speed", "aqi"]
    DAILY_DETAILS = ["temp", "rain", "wind", "uvi", "aqi_pm25"]
    DAILY_COLOR_FIELDS = {"daily_color_text": "text", "daily_color_rain": "blue", "daily_color_wind": "green",
                          "daily_color_uvi": "orange", "daily_color_aqi": "aqi"}

    def apply(self, reader, current, updates):
        provider = normalize_provider_id(reader.text("weather_provider", current.get("weather_provider", "metno")))
        if provider not in PROVIDERS or not PROVIDERS[provider]["primary"]:
            reader.warnings.append(f"'{provider}' cannot be the main weather provider; kept {current.get('weather_provider')}.")
            provider = normalize_provider_id(current.get("weather_provider", "metno"))
        updates["weather_provider"] = provider

        for key in self.SECRET_KEYS:
            if reader.has(key):
                updates[key] = reader.text(key, "")

        for coord, limit in (("latitude", 90), ("longitude", 180)):
            value = reader.number(coord, float, current.get(coord), -limit, limit, coord.capitalize())
            if value is not None:
                updates[coord] = value

        updates["temperature_unit"] = reader.choice("temperature_unit", ["C", "F"], current.get("temperature_unit", "C"))
        updates["cache_duration_minutes"] = reader.number("cache_duration_minutes", int, _as_int(current.get("cache_duration_minutes"), 60), 0, 1440, "Cache duration")
        updates["icon_provider_display"] = reader.choice("icon_provider_display", list(ICON_PACKS), current.get("icon_provider_display", "openweathermap"))
        updates["icon_provider_graph"] = reader.choice("icon_provider_graph", list(ICON_PACKS), current.get("icon_provider_graph", "openweathermap"))

        updates["current_weather_display_details"] = [d for d in reader.items("current_weather_display_details") if d in self.CURRENT_DETAILS]
        updates["show_sunrise_sunset"] = reader.flag("show_sunrise_sunset")
        updates["daily_forecast_display_details"] = [d for d in reader.items("daily_forecast_display_details") if d in self.DAILY_DETAILS]
        updates["daily_forecast_day_night"] = reader.flag("daily_forecast_day_night")
        updates["daily_forecast_style"] = reader.choice("daily_forecast_style", ["classic", "strip"], current.get("daily_forecast_style", "classic"))

        colors = dict(current.get("daily_forecast_colors") or {})
        for field, color_key in self.DAILY_COLOR_FIELDS.items():
            if reader.text(field):
                colors[color_key] = reader.text(field)
        updates["daily_forecast_colors"] = colors
        updates["supplemental_providers"] = self._supplemental(reader, provider)

    @staticmethod
    def _supplemental(reader, primary):
        def index_of(key):
            suffix = key.rsplit("_", 1)[-1]
            return int(suffix) if suffix.isdigit() else 0

        result = []
        for key in sorted((k for k in reader.form if k.startswith("supp_provider_")), key=index_of):
            name = normalize_provider_id(reader.text(key))
            if not name:
                continue
            if name not in PROVIDERS:
                reader.warnings.append(f"Unknown supplemental provider '{name}' ignored.")
                continue
            if name == primary:
                reader.warnings.append(f"{PROVIDERS[name]['label']} is already the main provider; supplemental entry ignored.")
                continue
            result.append({"provider_name": name, "parameters": reader.items(f"supp_params_{index_of(key)}")})
        return result


class StripSection(FormSection):
    marker = "strip_form_present"
    FLAG_FIELDS = ['show_graph', 'show_band', 'use_hourly_data', 'auto_contrast', 'show_grid',
                   'show_axis_labels', 'show_rain', 'show_rain_labels', 'show_wind']
    NUMBER_FIELDS = (
        ('days', int, 3, 8),
        ('line_width', float, 0.5, None),
        ('band_alpha', float, 0.0, 1.0),
        ('rain_alpha', float, 0.0, 1.0),
        ('wind_line_width', float, 0.5, None),
        ('icon_size', int, 16, None),
        ('rain_full_scale_mm', float, 0.1, None),
    )
    BAND_MODES = ['auto', 'provider']

    def apply(self, reader, current, updates):
        strip = copy.deepcopy(current.get('daily_forecast_strip') or {})
        colors = dict(strip.get('colors') or {})
        for name in DEFAULT_STRIP_COLORS:
            if reader.text(f'strip_color_{name}'):
                colors[name] = reader.text(f'strip_color_{name}')
        strip['colors'] = colors
        for flag in self.FLAG_FIELDS:
            strip[flag] = reader.flag(f'strip_{flag}')
        if reader.has('strip_band_mode'):
            strip['band_mode'] = reader.choice('strip_band_mode', self.BAND_MODES, strip.get('band_mode', 'auto'))
        for key, cast, lo, hi in self.NUMBER_FIELDS:
            raw = reader.raw(f'strip_{key}')
            if raw == '' and key == 'rain_full_scale_mm':
                strip.pop(key, None)  # blank = use the default strip rain scale
            elif raw not in (None, ''):
                value = reader.number(f'strip_{key}', cast, strip.get(key), lo, hi, f"Strip {key}")
                if value is not None:
                    strip[key] = value
        updates['daily_forecast_strip'] = strip


class GraphSection(FormSection):
    """Hourly graph editor. Updates series in place so unexposed keys and order survive a save."""
    marker = "graph_form_present"
    SUPPORTED_PARAMS = ['temp', 'feels_like', 'rain', 'humidity', 'pressure', 'uvi', 'wind_speed', 'wind_gust']
    LINE_STYLES = ['solid', 'dashed', 'dotted', 'dashdot']
    WIND_BAND_DEFAULTS = {'plot_type': 'fill_between_two_series', 'series1_param_name': 'wind_speed',
                          'series2_param_name': 'wind_gust', 'color': '#90EE90', 'alpha': 0.4, 'zorder': 1.8}

    @staticmethod
    def is_wind_band(entry):
        return (entry.get('plot_type') == 'fill_between_two_series'
                and entry.get('series2_param_name') in ('wind_gust', 'wind_gusts'))

    def apply(self, reader, current, updates):
        graph = copy.deepcopy(current.get('graph_24h_forecast_config') or {})
        graph['series'] = self._series(reader, graph.get('series', []) or [])
        self._globals(reader, graph)
        self._legends(reader, graph)
        self._overlays(reader, graph)
        updates['graph_24h_forecast_config'] = graph

    # --- series ---
    def _series(self, reader, existing):
        wants_band = reader.text("series_wind_gust_fill") == "fill_from_wind"
        result, seen = [], set()
        for entry in existing:
            param = entry.get('parameter')
            if param in self.SUPPORTED_PARAMS:
                seen.add(param)
                if reader.flag(f"series_{param}_enabled"):
                    result.append(self._series_entry(reader, param, entry))
            elif self.is_wind_band(entry):
                if wants_band and not any(self.is_wind_band(e) for e in result):
                    result.append(self._wind_band(reader, entry))
            else:
                result.append(entry)  # unknown/extra entries are kept untouched
        for param in self.SUPPORTED_PARAMS:
            if param not in seen and reader.flag(f"series_{param}_enabled"):
                template = copy.deepcopy(GRAPH_SERIES_DEFAULTS.get(param, {}))
                template['parameter'] = param
                result.append(self._series_entry(reader, param, template))
        if wants_band and not any(self.is_wind_band(e) for e in result):
            result.append(self._wind_band(reader, {}))
        return result

    def _wind_band(self, reader, entry):
        band = {**self.WIND_BAND_DEFAULTS, **entry}
        band['series2_param_name'] = 'wind_gust'
        if reader.text("series_wind_gust_band_color"):
            band['color'] = reader.text("series_wind_gust_band_color")
        return band

    def _series_entry(self, reader, param, existing):
        s = copy.deepcopy(existing)
        p = f"series_{param}_"
        if reader.text(p + "color"): s['color'] = reader.text(p + "color")
        _assign(s, 'line_style', reader.choice(p + "style", self.LINE_STYLES, s.get('line_style', 'solid')), 'solid')
        for key, form_key, lo, hi in (('linewidth', 'width', 0, 20), ('zorder', 'zorder', None, None), ('alpha', 'alpha', 0, 1)):
            if form_key in ('zorder', 'alpha') and reader.has(p + form_key) and str(reader.raw(p + form_key) or '').strip() == '':
                s.pop(key, None)  # cleared field: fall back to the plot-type default
                continue
            value = reader.number(p + form_key, float, s.get(key), lo, hi, f"{param} {key}")
            if value is not None:
                s[key] = value
        for key in ("legend_label", "unit", "axis_label"):
            if reader.has(p + key):
                _assign(s, key, reader.raw(p + key) or "", "")
        _assign(s, 'show_peak_in_legend', reader.flag(p + "peak"), False)

        if reader.flag(p + "dual_color_enabled") and reader.text(p + "color_neg"):
            s['color_negative'] = reader.text(p + "color_neg")
        elif reader.has(p + "color_neg"):
            s.pop('color_negative', None)

        if reader.has(p + "occupancy"):
            s['data_occupancy_factor'] = reader.number(p + "occupancy", float, s.get('data_occupancy_factor', 0.8), 0.05, 1, f"{param} occupancy")

        axis_raw = reader.choice(p + "axis", ["left", "right", "left_hidden", "right_hidden"], s.get('axis', 'left'))
        s['axis'] = axis_raw.replace("_hidden", "")
        visible = not axis_raw.endswith("_hidden")
        _assign(s, 'show_y_axis_tick_labels', visible, True)
        _assign(s, 'show_y_axis_ticks', visible, True)  # the renderer hides the axis if either flag is off

        if reader.has(p + "linked_to"):
            linked = reader.text(p + "linked_to")
            if linked and linked != param:
                s['linked_to'] = linked
            elif param == 'feels_like':
                s['linked_to'] = ''  # explicit "none": the renderer links feels_like to temp by default
            else:
                s.pop('linked_to', None)

        if reader.text(p + "scale_mode") == "manual":
            s['scale_type'] = "manual_range"
            for bound in ("min", "max"):
                value = reader.number(p + bound, float, s.get(f'y_axis_{bound}'), None, None, f"{param} axis {bound}")
                if value is not None:
                    s[f'y_axis_{bound}'] = value
        elif reader.has(p + "scale_mode"):
            _assign(s, 'scale_type', "auto_padded", "auto_padded")
            pad = reader.number(p + "pad", float, s.get('auto_pad_percent'), 0, 500, f"{param} padding")
            if pad is not None:
                _assign(s, 'auto_pad_percent', pad, 10.0)

        fill = reader.text(p + "fill", "none")
        _assign(s, 'plot_type', 'fill_between' if fill == "fill_to_zero" else 'line', 'line')
        for legacy in ('fill_to_zero', 'series1_param_name', 'series2_param_name'):
            s.pop(legacy, None)

        sym_enabled = reader.flag(p + "sym_enabled")
        if reader.has(p + "sym_size") and (sym_enabled or s.get('weather_symbols')):
            sym = dict(s.get('weather_symbols') or {})
            sym['enabled'] = sym_enabled
            sym['icon_size_pixels'] = reader.number(p + "sym_size", int, sym.get('icon_size_pixels', 20), 4, 200, f"{param} icon size")
            sym['vertical_offset_pixels'] = reader.number(p + "sym_offset", int, sym.get('vertical_offset_pixels', 10), -200, 200, f"{param} icon offset")
            sym['time_interval_hours'] = reader.number(p + "sym_interval", int, sym.get('time_interval_hours', 4), 1, 48, f"{param} icon interval")
            s['weather_symbols'] = sym
        return s

    # --- global options ---
    def _globals(self, reader, graph):
        graph['graph_time_range_hours'] = reader.number("graph_time_range_hours", int, graph.get('graph_time_range_hours', 24), 1, 240, "Graph range")
        for key in ('show_x_grid', 'show_y_grid_left', 'show_y_grid_right'):
            _assign(graph, key, reader.flag(key), True)
        _assign(graph, 'base_font_size', reader.number('base_font_size', int, graph.get('base_font_size', 10), 4, 48, "Font size"), 10)
        _assign(graph, 'x_axis_hour_interval', reader.number('x_axis_hour_interval', int, graph.get('x_axis_hour_interval', 6), 1, 48, "X-axis interval"), 6)
        _assign(graph, 'x_axis_time_format', reader.text('x_axis_time_format') or graph.get('x_axis_time_format', '%H:%M'), '%H:%M')
        _assign(graph, 'x_axis_tick_rotation', reader.number('x_axis_tick_rotation', int, graph.get('x_axis_tick_rotation', 0), -90, 90, "Tick rotation"), 0)
        _assign(graph, 'y_axis_tick_bins', reader.number('y_axis_tick_bins', int, graph.get('y_axis_tick_bins', 5), 2, 20, "Y-axis ticks"), 5)
        for key in ('x_axis_tick_font_weight', 'y_axis_tick_font_weight'):
            if reader.has(key):
                graph[key] = reader.choice(key, ['normal', 'bold'], graph.get(key, 'normal'))

    def _legends(self, reader, graph):
        legend = graph.setdefault('legend', {})
        std = legend.setdefault('standard_legend', {})
        std['enabled'] = reader.flag('std_leg_enabled')
        std['frame_on'] = reader.flag('std_leg_frame')
        std['position'] = reader.text('legend_position') or std.get('position', 'best')
        std['columns'] = reader.number('legend_columns', int, std.get('columns', 2), 1, 10, "Legend columns")

        peak = legend.setdefault('peak_value_display', {})
        peak['enabled'] = reader.flag('peak_leg_enabled')
        peak['location'] = reader.choice('peak_leg_location', ['in_graph', 'above_graph'], peak.get('location', 'in_graph'))
        peak['horizontal_alignment'] = reader.choice('peak_leg_align', ['left', 'right'], peak.get('horizontal_alignment', 'right'))
        peak['axis_start_anchor_y'] = reader.number('peak_leg_anchor_y', float, peak.get('axis_start_anchor_y', 0.97), 0, 1.5, "Peak legend Y")
        bbox = peak.setdefault('text_bbox', {})
        bbox['enabled'] = reader.flag('peak_leg_box')

    def _overlays(self, reader, graph):
        arrows = graph.setdefault('wind_arrows', {})
        arrows['enabled'] = reader.flag('wa_enabled')
        arrows.setdefault('parameter_speed', 'wind_speed')
        arrows.setdefault('parameter_degrees', 'wind_deg')
        if reader.text('wa_color'): arrows['color'] = reader.text('wa_color')
        arrows['size'] = reader.number('wa_size', int, arrows.get('size', 10), 1, 60, "Arrow size")

        day_night = graph.setdefault('day_night_highlight', {})
        day_night['enabled'] = reader.flag('dn_enabled')
        day_night.setdefault('mode', 'civil_twilight')
        if reader.text('dn_color'): day_night['color'] = reader.text('dn_color')
        day_night['alpha'] = reader.number('dn_alpha', float, day_night.get('alpha', 0.3), 0, 1, "Day/night opacity")


SECTIONS = [GeneralSection(), HardwareSection(), PhotoSection(), WeatherSection(), StripSection(), GraphSection()]


def parse_settings_form(form: dict, current: dict):
    """Returns (updates, warnings) for all sections whose marker is present in `form`."""
    reader = FormReader(form)
    updates = {}
    for section in SECTIONS:
        if section.is_present(reader):
            section.apply(reader, current, updates)
    return updates, reader.warnings


def _assign(target: dict, key, value, default):
    """Writes `value` unless the key is absent and the value is just the renderer default (keeps YAML minimal)."""
    if key in target or value != default:
        target[key] = value


def _as_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default
