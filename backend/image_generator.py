"""Composes the weather screen: current conditions, hourly graph and the daily forecast."""
import logging

from PIL import Image, ImageDraw

import sun_utils
from daily_strip_renderer import DailyStripRenderer
from hourly_graph_renderer import HourlyGraphRenderer
from render_common import (DEFAULT_COLORS, DEFAULT_ICON_DISPLAY_CONFIGS, LANCZOS_FILTER,  # noqa: F401 (re-exported)
                           icon_layout, load_fonts, load_icon)

logger = logging.getLogger(__name__)

# Layout proportions of the screen, consolidated in one place.
LAYOUT = {
    "current_width_ratio": 0.25,
    "graph_height_ratio": 0.55,
    "graph_right_margin": 15,
    "daily_top_ratio": 0.60,
    "strip_top_ratio": 0.56,
    "strip_margin": 5,
    "daily_left": 25,
    "daily_detail_offset": 90,
    "daily_line_height": 20,
    "current_details_top": 135,
    "current_details_left": 20,
    "current_line_height": 25,
}

DAILY_COLOR_OVERRIDES = ('text', 'blue', 'green', 'orange', 'aqi')


class WeatherImageRenderer:
    """Owns one canvas; every section draws onto it (no module level state)."""

    def __init__(self, width, height, app_config, project_root, icon_cache_path=None, color_palette=None, fonts=None):
        self.width = int(width)
        self.height = int(height)
        self.config = app_config
        self.project_root = project_root
        self.icon_cache_path = icon_cache_path
        self.canvas = Image.new("RGB", (self.width, self.height), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        self.fonts = fonts or load_fonts()
        self.colors = self._resolve_colors(color_palette)
        self.display_icons = str(app_config.get("icon_provider_display", "openweathermap")).lower()
        self.graph_icons = str(app_config.get("icon_provider_graph", "openweathermap")).lower()

    def _resolve_colors(self, palette):
        colors = dict(palette or DEFAULT_COLORS)
        overrides = self.config.get('daily_forecast_colors') or {}
        for key in DAILY_COLOR_OVERRIDES:
            if overrides.get(key):
                colors[key] = overrides[key]
        colors.setdefault('aqi', colors['text'])
        return colors

    # --- composition ---
    def render(self, weather_data):
        self.draw.rectangle(((0, 0), (self.width, self.height)), fill=self.colors['bg'])
        self.draw_current(weather_data)
        self.draw_hourly_graph(weather_data)
        if self.config.get('daily_forecast_style', 'classic') == 'strip':
            strip_daily = getattr(weather_data, 'daily_full', None) or weather_data.daily
            strip_hourly = getattr(weather_data, 'hourly_full', None) or weather_data.hourly
            self.draw_daily_strip(strip_daily, strip_hourly, weather_data.temperature_unit)
        else:
            self.draw_daily_classic(weather_data.daily, weather_data.temperature_unit)
        return self.canvas

    def paste_icon(self, icon_code, provider, size, position):
        icon = load_icon(icon_code, provider, self.project_root, self.icon_cache_path)
        if icon is None:
            return False
        resized = icon.resize(size, resample=LANCZOS_FILTER)
        self.canvas.paste(resized, position, mask=resized)
        return True

    # --- current conditions ---
    def draw_current(self, weather_data):
        temp_x, temp_y = 25, 10
        self.draw.text((temp_x, temp_y), weather_data.current.get('temp_display', '?°'), font=self.fonts['temp'], fill=self.colors['text'])

        props = icon_layout(self.config, 'current_display', self.display_icons)
        size = (props['width'], props['height'])
        position = (temp_x + props['x_offset'], temp_y + props['y_offset'])
        self.paste_icon(weather_data.current.get('weather_icon'), self.display_icons, size, position)
        if self.config.get('show_sunrise_sunset', False):  # computed offline: independent of the icon download
            self._draw_sun_times(weather_data, position, size)

        details = self.config.get('current_weather_display_details', ['feels_like', 'humidity', 'wind_speed', 'aqi'])
        lines = {
            "feels_like": f"Feel  : {weather_data.current.get('feels_like_display', '?°')}",
            "humidity": f"Hum.: {weather_data.current.get('humidity_display', '?%')}",
            "wind_speed": f"Wind: {weather_data.current.get('wind_speed_display', '? m/s')}",
            "aqi": f"AQI:  {weather_data.current.get('aqi_display', ' ?')}",
        }
        for i, key in enumerate(k for k in details if k in lines):
            y = LAYOUT["current_details_top"] + i * LAYOUT["current_line_height"]
            self.draw.text((LAYOUT["current_details_left"], y), lines[key], font=self.fonts['regular'], fill=self.colors['text'])

    def _draw_sun_times(self, weather_data, icon_pos, icon_size):
        lat, lon = self.config.get('latitude'), self.config.get('longitude')
        if lat is None or lon is None:
            return
        sunrise, sunset = sun_utils.get_sunrise_sunset_times(lat, lon, tzinfo=weather_data.tz)
        x = icon_pos[0] + icon_size[0] + 5
        y = icon_pos[1] + icon_size[1] // 2 - 23
        for offset, prefix, value in ((0, "↑", sunrise), (20, "↓", sunset)):
            if value:
                self.draw.text((x, y + offset), f"{prefix} {value}", font=self.fonts['small'], fill=self.colors['text'])

    # --- hourly graph ---
    def draw_hourly_graph(self, weather_data):
        x = int(self.width * LAYOUT["current_width_ratio"])
        width = self.width - x - LAYOUT["graph_right_margin"]
        height = int(self.height * LAYOUT["graph_height_ratio"])
        graph_cfg = self.config.get("graph_24h_forecast_config") or {}
        renderer = HourlyGraphRenderer(weather_data, graph_cfg, self.config, self.graph_icons, self.project_root,
                                       icon_cache_path=self.icon_cache_path, base_font_size=graph_cfg.get('base_font_size', 10))
        try:
            graph = renderer.render(width, height)
        except Exception as e:  # a broken graph must not prevent the rest of the screen
            logger.error(f"Hourly graph rendering failed: {e}", exc_info=True)
            return
        if graph is not None:
            self.canvas.paste(graph, (x, 0), mask=graph)

    # --- daily forecast ---
    def draw_daily_classic(self, daily, temperature_unit='C'):
        if not daily:
            return
        top = int(self.height * LAYOUT["daily_top_ratio"])
        column_width = (self.width - 10) // len(daily)
        unit = "°" + str(temperature_unit).upper()
        details = self.config.get('daily_forecast_display_details', ['temp', 'rain', 'wind', 'uvi', 'aqi_pm25'])
        for i, day in enumerate(daily):
            x = LAYOUT["daily_left"] + i * column_width
            self.draw.text((x + 20, top - 5), day.get('day_name', '???'), font=self.fonts['heading'], fill=self.colors['text'])
            self._draw_daily_icons(day, x, top)
            y = top + LAYOUT["daily_detail_offset"]
            for text, color in self._daily_detail_lines(day, details, unit):
                self.draw.text((x + 10, y), text, font=self.fonts['small'], fill=color)
                y += LAYOUT["daily_line_height"]

    def _draw_daily_icons(self, day, x, top):
        if self.config.get('daily_forecast_day_night', False):
            props = icon_layout(self.config, 'daily_display_day_night', self.display_icons)
            size = (props['width'], props['height'])
            icon_day = day.get('weather_icon_day') or day.get('weather_icon')
            icon_night = day.get('weather_icon_night')
            if not icon_night and icon_day and icon_day != 'na':
                icon_night = icon_day[:-1] + 'n' if icon_day.endswith('d') else icon_day
            self.paste_icon(icon_day, self.display_icons, size, (x + props['x_offset_day'], top + props['y_offset']))
            self.paste_icon(icon_night, self.display_icons, size, (x + props['x_offset_night'], top + props['y_offset']))
        else:
            props = icon_layout(self.config, 'daily_display', self.display_icons)
            self.paste_icon(day.get('weather_icon'), self.display_icons, (props['width'], props['height']),
                            (x + props['x_offset'], top + props['y_offset']))

    def _daily_detail_lines(self, day, details, unit):
        """(text, colour) per enabled detail, in display order."""
        def fmt(value, spec, missing="?"):
            return format(value, spec) if value is not None else missing

        builders = {
            'temp': lambda: (f"{fmt(day.get('temp_max'), '.0f')}{unit} / {fmt(day.get('temp_min'), '.0f')}{unit}", self.colors['text']),
            'rain': lambda: (f"{fmt(day.get('rain'), '.1f')} mm", self.colors['blue']),
            'wind': lambda: (f"{fmt(day.get('wind_speed'), '.1f')} m/s", self.colors['green']),
            'uvi': lambda: (f"UV {fmt(day.get('uvi'), '.1f')}", self.colors['orange']),
            'aqi_pm25': lambda: (f"AQI {fmt(day.get('aqi_pm25_avg'), '.0f')}", self.colors['aqi']),
        }
        return [builders[key]() for key in builders if key in details]

    def draw_daily_strip(self, daily, hourly=None, temperature_unit='C'):
        if not daily:
            return
        margin = LAYOUT["strip_margin"]
        top = int(self.height * LAYOUT["strip_top_ratio"])
        DailyStripRenderer(self.canvas, self.draw, self.config, self.fonts, self.project_root,
                           self.display_icons, icon_cache_path=self.icon_cache_path,
                           temperature_unit=temperature_unit).render(
            daily, margin, top, self.width - 2 * margin, self.height - top - margin, hourly=hourly)


def generate_weather_image(weather_data, output_path, app_config, project_root_path, icon_cache_path=None,
                           color_palette=None, width=None, height=None):
    """Renders the full weather screen. Width/height default to display_width/display_height."""
    if not weather_data or not weather_data.has_sufficient_data():
        logger.error("Not enough weather data to render the display.")
        return None
    width = width or app_config.get('display_width', 600)
    height = height or app_config.get('display_height', 448)
    image = WeatherImageRenderer(width, height, app_config, project_root_path, icon_cache_path=icon_cache_path,
                                 color_palette=color_palette).render(weather_data)
    if output_path:
        try:
            image.save(output_path)
        except OSError as e:
            logger.error(f"Could not save image to {output_path}: {e}")
    return image
