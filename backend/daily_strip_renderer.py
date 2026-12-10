"""Renders the 5-day forecast as a "strip": one coloured panel per day (day name,
icon, low | high) with a continuous temperature curve and rain bars running
underneath all panels.

The curve is derived from the daily min/max values (providers only deliver ~48h
of hourly data, which is not enough for a multi-day outlook): the daily minimum
is placed in the early morning and the maximum in the afternoon, joined by a
smooth cosine interpolation. Rain bars and the wind line use the same axis ranges
as the main hourly graph (graph_24h_forecast_config series).
"""
import math
from PIL import Image, ImageColor, ImageDraw, ImageFont

from daily_strip_defaults import DEFAULT_STRIP_COLORS, DEFAULT_STRIP_CONFIG
from icon_handling import download_and_cache_icon

try:
    from PIL.Image import Resampling
    LANCZOS_FILTER = Resampling.LANCZOS
except ImportError:
    LANCZOS_FILTER = Image.LANCZOS

MIN_HOUR_FRACTION = 0.25   # daily minimum sits at ~06:00
MAX_HOUR_FRACTION = 0.625  # daily maximum sits at ~15:00
SUPERSAMPLE = 3            # anti-aliasing factor for the graph layer
SEPARATOR_WIDTH = 1
DEFAULT_RAIN_CEILING_MM = 10.0
DEFAULT_WIND_RANGE = (0.0, 25.0)
RAIN_LABEL_HEIGHT = 12
WIND_GUST_ALPHA = 80


def parse_color(value, fallback='#000000'):
    """Accepts '#rrggbb', CSS/PIL colour names or RGB(A) tuples/lists."""
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(int(c) for c in value[:3])
    try:
        return ImageColor.getrgb(str(value))[:3]
    except (ValueError, TypeError) as e:
        print(f"Warning: invalid strip colour {value!r} ({e}); using {fallback}")
        return ImageColor.getrgb(fallback)[:3]


def nice_step(span, target_lines=4):
    """Picks a 1/2/5 x 10^n grid step so that roughly `target_lines` fit in `span`."""
    if span <= 0:
        return 1.0
    raw = span / target_lines
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def _interpolate(keypoints, pos):
    """Cosine interpolation through sorted (position, value) key points; flat outside them."""
    if not keypoints:
        return None
    if pos <= keypoints[0][0]:
        return keypoints[0][1]
    if pos >= keypoints[-1][0]:
        return keypoints[-1][1]
    for (p0, v0), (p1, v1) in zip(keypoints, keypoints[1:]):
        if p0 <= pos <= p1:
            frac = (pos - p0) / (p1 - p0) if p1 > p0 else 0.0
            eased = (1 - math.cos(frac * math.pi)) / 2
            return v0 + (v1 - v0) * eased
    return keypoints[-1][1]


class TemperatureCurve:
    """Smooth temperature curve over `day_count` equally wide day slots (0..1 per day)."""

    def __init__(self, daily):
        self.day_count = len(daily)
        self.min_points = []  # (position in "days", daily minimum)
        self.max_points = []  # (position in "days", daily maximum)
        for i, day in enumerate(daily):
            t_min, t_max = day.get('temp_min'), day.get('temp_max')
            if t_min is not None:
                self.min_points.append((i + MIN_HOUR_FRACTION, float(t_min)))
            if t_max is not None:
                self.max_points.append((i + MAX_HOUR_FRACTION, float(t_max)))
        self.keypoints = sorted(self.min_points + self.max_points, key=lambda p: p[0])

    @property
    def values(self):
        return [v for _, v in self.keypoints]

    def value_at(self, pos):
        """Temperature at `pos` (in days); flat before the first / after the last key point."""
        return _interpolate(self.keypoints, pos)

    def band_at(self, pos):
        """(low, high) envelope: smooth line through the daily minima / maxima, never excluding the curve."""
        value = self.value_at(pos)
        if value is None:
            return None
        low = _interpolate(self.min_points, pos)
        high = _interpolate(self.max_points, pos)
        low = value if low is None else min(low, value)
        high = value if high is None else max(high, value)
        return low, high

    def sample(self, samples_per_day):
        n = max(2, self.day_count * samples_per_day)
        return [(self.day_count * i / (n - 1), self.value_at(self.day_count * i / (n - 1))) for i in range(n)]


class DailyStripRenderer:
    """Draws the strip forecast onto an existing PIL canvas."""

    def __init__(self, canvas, draw, app_config, fonts, project_root_path,
                 icon_provider_preference, icon_cache_path=None):
        self.canvas = canvas
        self.draw = draw
        self.fonts = fonts
        self.project_root_path = project_root_path
        self.icon_provider = icon_provider_preference
        self.icon_cache_path = icon_cache_path

        user_cfg = app_config.get('daily_forecast_strip') or {}
        self.cfg = {**DEFAULT_STRIP_CONFIG, **{k: v for k, v in user_cfg.items() if k != 'colors'}}
        raw_colors = {**DEFAULT_STRIP_COLORS, **(user_cfg.get('colors') or {})}
        self.colors = {k: parse_color(v, DEFAULT_STRIP_COLORS[k]) for k, v in raw_colors.items()
                       if k in DEFAULT_STRIP_COLORS}
        self.temp_unit_symbol = "°"
        self.graph_series = (app_config.get('graph_24h_forecast_config') or {}).get('series') or []

    def _main_graph_range(self, parameter, default_min, default_max):
        """(min, max) of a parameter's manual axis range in the main graph, else the defaults."""
        for series in self.graph_series:
            if series.get('parameter') == parameter and series.get('scale_type') == 'manual_range':
                try:
                    lo = float(series.get('y_axis_min', default_min))
                    hi = float(series.get('y_axis_max', default_max))
                    if hi > lo:
                        return lo, hi
                except (TypeError, ValueError) as e:
                    print(f"Warning: invalid {parameter} axis range in graph config: {e}")
        return default_min, default_max

    def _rain_ceiling(self):
        override = self.cfg.get('rain_full_scale_mm')
        if override not in (None, ''):
            try:
                return max(float(override), 0.1)
            except (TypeError, ValueError) as e:
                print(f"Warning: invalid rain_full_scale_mm {override!r}: {e}")
        return self._main_graph_range('rain', 0.0, DEFAULT_RAIN_CEILING_MM)[1]

    # ---- public -------------------------------------------------------
    def render(self, daily, x, y, width, height):
        """Renders `daily` into the rectangle (x, y, width, height)."""
        if not daily or width <= 0 or height <= 0:
            return
        count = len(daily)
        col_w = width / count

        header_h = self._draw_panels(daily, x, y, col_w, height)
        if self.cfg.get('show_graph', True):
            graph_top = y + header_h
            graph_h = height - header_h - 4
            if graph_h >= 20:
                self._draw_graph(daily, x, graph_top, width, graph_h)

    # ---- panels / header ---------------------------------------------
    def _draw_panels(self, daily, x, y, col_w, height):
        icon_size = int(self.cfg.get('icon_size', 56))
        heading_font, small_font = self.fonts['heading'], self.fonts['small']
        title_h = 26
        temp_h = 22
        header_h = title_h + icon_size + temp_h

        for i, day in enumerate(daily):
            x0 = int(round(x + i * col_w))
            x1 = int(round(x + (i + 1) * col_w))
            bg = self.colors['bg_odd'] if i % 2 == 0 else self.colors['bg_even']
            self.draw.rectangle([x0, y, x1 - 1, y + height - 1], fill=bg)
            if i > 0:
                self.draw.rectangle([x0, y, x0 + SEPARATOR_WIDTH - 1, y + height - 1], fill=self.colors['separator'])

            center_x = (x0 + x1) / 2
            self.draw.text((center_x, y + title_h / 2 + 2), day.get('day_name', '???'),
                           font=heading_font, fill=self.colors['text'], anchor='mm')
            self._paste_icon(day.get('weather_icon'), int(center_x - icon_size / 2), y + title_h, icon_size)
            self.draw.text((center_x, y + title_h + icon_size + temp_h / 2), self._format_temps(day),
                           font=small_font, fill=self.colors['text'], anchor='mm')
        return header_h

    def _format_temps(self, day):
        lo, hi = day.get('temp_min'), day.get('temp_max')
        lo_s = f"{lo:.0f}{self.temp_unit_symbol}" if lo is not None else "?"
        hi_s = f"{hi:.0f}{self.temp_unit_symbol}" if hi is not None else "?"
        return f"{lo_s} | {hi_s}"

    def _paste_icon(self, icon_code, x, y, size):
        if not icon_code or icon_code == 'na':
            return
        try:
            icon_path = download_and_cache_icon(icon_code, self.icon_provider, self.project_root_path,
                                                icon_cache_dir=self.icon_cache_path)
            if not icon_path:
                return
            icon = Image.open(icon_path).convert("RGBA").resize((size, size), resample=LANCZOS_FILTER)
            self.canvas.paste(icon, (x, y), mask=icon)
        except Exception as e:
            print(f"Error drawing strip icon '{icon_code}': {e}")

    # ---- graph --------------------------------------------------------
    def _y_range(self, values):
        lo, hi = min(values), max(values)
        pad = max((hi - lo) * 0.15, 1.0)
        return lo - pad, hi + pad

    def _draw_graph(self, daily, x, top, width, height):
        curve = TemperatureCurve(daily)
        if not curve.keypoints:
            return
        show_rain = self.cfg.get('show_rain', True)
        label_h = RAIN_LABEL_HEIGHT if show_rain and self.cfg.get('show_rain_labels', True) else 0
        plot_h = height - label_h
        y_lo, y_hi = self._y_range(curve.values)
        ss = SUPERSAMPLE
        layer = Image.new("RGBA", (width * ss, plot_h * ss), (0, 0, 0, 0))
        ldraw = ImageDraw.Draw(layer)

        def to_px(pos, temp):
            px = pos / curve.day_count * width * ss
            py = (1 - (temp - y_lo) / (y_hi - y_lo)) * plot_h * ss
            return px, py

        if self.cfg.get('show_band', True):
            self._draw_band(ldraw, curve, to_px, width)
        if show_rain:
            self._draw_rain_bars(ldraw, daily, width, plot_h)
        if self.cfg.get('show_grid', True):
            self._draw_grid(ldraw, y_lo, y_hi, width, plot_h, to_px)
        if self.cfg.get('show_wind', True):
            self._draw_wind(layer, ldraw, daily, width, plot_h)
        self._draw_curve(ldraw, curve, to_px, width)

        layer = layer.resize((width, plot_h), resample=LANCZOS_FILTER)
        self.canvas.paste(layer, (x, top), mask=layer)
        if self.cfg.get('show_grid', True) and self.cfg.get('show_axis_labels', True):
            self._draw_axis_labels(x, top, plot_h, y_lo, y_hi)
        if label_h:
            self._draw_rain_labels(daily, x, top + plot_h, width, label_h)

    def _grid_levels(self, y_lo, y_hi):
        step = nice_step(y_hi - y_lo)
        first = math.ceil(y_lo / step) * step
        levels, v = [], first
        while v <= y_hi:
            levels.append(round(v, 6))
            v += step
        return levels

    def _draw_grid(self, ldraw, y_lo, y_hi, width, height, to_px):
        ss = SUPERSAMPLE
        for level in self._grid_levels(y_lo, y_hi):
            _, py = to_px(0, level)
            if level == 0:
                ldraw.line([(0, py), (width * ss, py)], fill=self.colors['zero_line'] + (255,), width=ss)
            else:
                self._dotted_line(ldraw, py, width * ss, self.colors['grid'] + (200,), ss)

    @staticmethod
    def _dotted_line(ldraw, py, length, fill, ss):
        dash, gap = 2 * ss, 3 * ss
        px = 0
        while px < length:
            ldraw.line([(px, py), (min(px + dash, length), py)], fill=fill, width=max(1, ss // 2 + 1))
            px += dash + gap

    def _draw_axis_labels(self, x, top, height, y_lo, y_hi):
        font = self._small_font()
        for level in self._grid_levels(y_lo, y_hi):
            py = top + (1 - (level - y_lo) / (y_hi - y_lo)) * height
            label = f"{level:.0f}{self.temp_unit_symbol}"
            self.draw.text((x + 4, py - 1), label, font=font, fill=self.colors['grid'], anchor='lb')

    def _small_font(self):
        base = self.fonts['small']
        try:
            return base.font_variant(size=10)
        except (AttributeError, OSError) as e:  # bitmap fallback fonts cannot be resized
            print(f"Warning: could not size axis font, using the regular small font: {e}")
            return base

    def _draw_band(self, ldraw, curve, to_px, width):
        """Shaded area between the daily minimum and maximum temperatures."""
        n = max(16, int(width / 2))
        upper, lower = [], []
        for i in range(n):
            pos = curve.day_count * i / (n - 1)
            low, high = curve.band_at(pos)
            upper.append(to_px(pos, high))
            lower.append(to_px(pos, low))
        alpha = int(255 * min(max(float(self.cfg.get('band_alpha', 0.35)), 0.0), 1.0))
        ldraw.polygon(upper + lower[::-1], fill=self.colors['band'] + (alpha,))

    def _draw_curve(self, ldraw, curve, to_px, width):
        ss = SUPERSAMPLE
        line_w = max(1, int(round(float(self.cfg.get('line_width', 3)) * ss)))
        samples = curve.sample(samples_per_day=max(8, int(width / curve.day_count / 2)))
        for color, points in self._split_by_sign(samples):
            pts = [to_px(p, t) for p, t in points]
            if len(pts) < 2:
                continue
            ldraw.line(pts, fill=color + (255,), width=line_w, joint='curve')
            r = line_w / 2  # round caps so segments join cleanly
            for end in (pts[0], pts[-1]):
                ldraw.ellipse([end[0] - r, end[1] - r, end[0] + r, end[1] + r], fill=color + (255,))

    def _split_by_sign(self, samples):
        """Splits the curve at 0 so that values above/below zero get their own colour."""
        segments, current, current_color = [], [], None
        for pos, temp in samples:
            color = self.colors['line_positive'] if temp >= 0 else self.colors['line_negative']
            if current and color != current_color:
                prev_pos, prev_temp = current[-1]
                cross = prev_pos + (pos - prev_pos) * (0 - prev_temp) / (temp - prev_temp)
                current.append((cross, 0.0))
                segments.append((current_color, current))
                current = [(cross, 0.0)]
            current.append((pos, temp))
            current_color = color
        if current:
            segments.append((current_color, current))
        return segments

    def _draw_rain_bars(self, ldraw, daily, width, height):
        """Bars scaled like the main graph: 0 .. ceiling spans the whole plot height."""
        ss = SUPERSAMPLE
        col_w = width / len(daily)
        ceiling = self._rain_ceiling()
        for i, day in enumerate(daily):
            rain = day.get('rain') or 0.0
            if rain < 0.05:
                continue
            bar_h = max(2.0, min(rain / ceiling, 1.0) * height)
            x0 = (i + 0.25) * col_w
            x1 = (i + 0.75) * col_w
            ldraw.rectangle([x0 * ss, (height - bar_h) * ss, x1 * ss, height * ss],
                            fill=self.colors['rain'] + (255,))

    def _draw_rain_labels(self, daily, x, y, width, label_h):
        """Daily rain amount in mm, in a row below the bars."""
        font = self._small_font()
        col_w = width / len(daily)
        for i, day in enumerate(daily):
            rain = day.get('rain') or 0.0
            if rain < 0.05:
                continue
            text = f"{rain:.0f}mm" if rain >= 10 else f"{rain:.1f}mm"
            self.draw.text((x + (i + 0.5) * col_w, y + label_h / 2), text,
                           font=font, fill=self.colors['rain'], anchor='mm')

    def _wind_series(self, daily, key, wind_min, wind_max):
        """Key points (day centre, value) for daily wind values, clamped to the wind axis range."""
        return [(i + 0.5, min(max(float(d[key]), wind_min), wind_max))
                for i, d in enumerate(daily) if d.get(key) is not None]

    def _draw_wind(self, layer, ldraw, daily, width, height):
        """Wind speed line (+ shaded gust area), scaled like the main graph's wind axis."""
        ss = SUPERSAMPLE
        wind_min, wind_max = self._main_graph_range('wind_speed', *DEFAULT_WIND_RANGE)
        speed_pts = self._wind_series(daily, 'wind_speed', wind_min, wind_max)
        if not speed_pts:
            return
        gust_pts = self._wind_series(daily, 'wind_gust', wind_min, wind_max)
        count = len(daily)
        color = self.colors['wind']
        n = max(16, int(width / 2))

        def to_px(pos, value):
            return (pos / count * width * ss,
                    (1 - (value - wind_min) / (wind_max - wind_min)) * height * ss)

        positions = [count * i / (n - 1) for i in range(n)]
        speed = [to_px(p, _interpolate(speed_pts, p)) for p in positions]
        if len(gust_pts) == len(speed_pts):
            gust = [to_px(p, max(_interpolate(gust_pts, p), _interpolate(speed_pts, p))) for p in positions]
            overlay = Image.new("RGBA", layer.size, (0, 0, 0, 0))  # blend instead of overwriting what is below
            ImageDraw.Draw(overlay).polygon(gust + speed[::-1], fill=color + (WIND_GUST_ALPHA,))
            layer.alpha_composite(overlay)
        line_w = max(1, int(round(float(self.cfg.get('wind_line_width', 1.5)) * ss)))
        ldraw.line(speed, fill=color + (255,), width=line_w, joint='curve')
