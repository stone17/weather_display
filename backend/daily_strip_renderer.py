"""Renders the multi-day forecast as a "strip": one coloured panel per day (day name,
icon, low | high) with a continuous temperature curve, forecast uncertainty corridor
(10th..90th percentile / lead-time spread) and stepped precipitation bars underneath.

Sub-daily temperatures and precipitation are used across all available forecast days
(up to 7-8 days by default); where sub-daily data ends earlier, the curve continues
smoothly from the daily min/max (see daily_strip_curve).
"""
import logging
import math

import numpy as np
from PIL import Image, ImageDraw

from daily_strip_colors import adapt_color, contrast_ratio, mix, parse_color
from daily_strip_curve import (
    TemperatureCurve,
    hourly_to_rain_buckets,
    interpolate as _interpolate,
)
from daily_strip_defaults import DEFAULT_STRIP_COLORS, DEFAULT_STRIP_CONFIG
from icon_handling import download_and_cache_icon

logger = logging.getLogger(__name__)

try:
    from PIL.Image import Resampling
    LANCZOS_FILTER = Resampling.LANCZOS
except ImportError:
    LANCZOS_FILTER = Image.LANCZOS

SUPERSAMPLE = 3                  # anti-aliasing factor for diagonal curves and polygons
SEPARATOR_WIDTH = 1
DEFAULT_RAIN_CEILING_MM = 12.0   # full-scale daily precipitation (mm/day); 6h buckets use 1/3 of this
RAIN_BUCKETS_PER_DAY = 4         # 6-hour stepped precipitation bars (00-06, 06-12, 12-18, 18-24)
RAIN_MAX_HEIGHT_RATIO = 0.30     # keep rain bars in the bottom 30% of the plot so they never cover the curve
DEFAULT_WIND_RANGE = (0.0, 25.0)
RAIN_LABEL_HEIGHT = 14
GRAPH_INSET = 5                  # px kept free above/below the plotted envelope
TITLE_HEIGHT = 20
TEMPS_HEIGHT = 18
LABEL_FONT_SIZE = 12
MIN_TEXT_CONTRAST = 4.5
MIN_LINE_CONTRAST = 3.0
MIN_BAND_CONTRAST = 1.4
WIND_GUST_ALPHA = 80
ICON_RIM_MIN_CONTRAST = 1.85


def nice_step(span, target_lines=4.5):
    """Picks a 1/2/5 x 10^n grid step so that roughly `target_lines` fit in `span`."""
    if span <= 0:
        return 1.0
    raw = span / target_lines
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def _outline_low_contrast_icon(icon_rgba: Image.Image, panel_bg: tuple) -> Image.Image:
    """Adds a subtle 1px contrasting rim only around opaque icon edge pixels that blend into `panel_bg`
    (e.g. white clouds on a white panel or dark grey clouds on a dark navy panel)."""
    arr = np.array(icon_rgba, dtype=np.uint8)
    alpha = arr[:, :, 3]
    opaque = alpha >= 96
    if not np.any(opaque):
        return icon_rgba

    padded = np.pad(alpha >= 48, 1, mode='constant', constant_values=False)
    eroded = (
        padded[1:-1, 1:-1]
        & padded[:-2, 1:-1]
        & padded[2:, 1:-1]
        & padded[1:-1, :-2]
        & padded[1:-1, 2:]
    )
    rim_mask = opaque & (~eroded)
    if not np.any(rim_mask):
        return icon_rgba

    bg_dark = sum(panel_bg) < 380
    rim_target = (245, 245, 245) if bg_dark else (35, 35, 35)
    ys, xs = np.nonzero(rim_mask)
    changed = False
    for py, px in zip(ys, xs):
        pixel_rgb = (int(arr[py, px, 0]), int(arr[py, px, 1]), int(arr[py, px, 2]))
        if contrast_ratio(pixel_rgb, panel_bg) < ICON_RIM_MIN_CONTRAST:
            arr[py, px, :3] = mix(pixel_rgb, rim_target, 0.72)
            changed = True
    return Image.fromarray(arr, mode="RGBA") if changed else icon_rgba


class DailyStripRenderer:
    """Draws the strip forecast onto an existing PIL canvas."""

    def __init__(self, canvas, draw, app_config, fonts, project_root_path,
                 icon_provider_preference, icon_cache_path=None, temperature_unit='C'):
        self.canvas = canvas
        self.draw = draw
        self.fonts = fonts
        self.project_root_path = project_root_path
        self.icon_provider = icon_provider_preference
        self.icon_cache_path = icon_cache_path
        self.temperature_unit = str(temperature_unit or app_config.get('temperature_unit', 'C')).upper()

        user_cfg = app_config.get('daily_forecast_strip') or {}
        self.cfg = {**DEFAULT_STRIP_CONFIG, **{k: v for k, v in user_cfg.items() if k != 'colors'}}
        raw_colors = {**DEFAULT_STRIP_COLORS, **(user_cfg.get('colors') or {})}
        self.colors = {k: parse_color(v, DEFAULT_STRIP_COLORS[k]) for k, v in raw_colors.items()
                       if k in DEFAULT_STRIP_COLORS}
        self.rain_label_color = self.colors['rain']
        if self.cfg.get('auto_contrast', True):
            self._adapt_colors_to_panels()
        self.temp_unit_symbol = "°"
        self.graph_series = (app_config.get('graph_24h_forecast_config') or {}).get('series') or []

    def _adapt_colors_to_panels(self):
        """Keeps text, grid, zero line and the uncertainty band readable on the configured panel colours."""
        backgrounds = [self.colors['bg_odd'], self.colors['bg_even']]
        for key, min_ratio in (('text', MIN_TEXT_CONTRAST), ('grid', MIN_LINE_CONTRAST),
                               ('zero_line', MIN_LINE_CONTRAST)):
            self.colors[key] = adapt_color(self.colors[key], backgrounds, min_ratio)
        self.rain_label_color = adapt_color(self.colors['rain'], backgrounds, MIN_LINE_CONTRAST)
        self.colors['band'] = adapt_color(self.colors['band'], backgrounds, MIN_BAND_CONTRAST,
                                          alpha=self._band_alpha())

    def _max_days(self):
        try:
            return min(max(int(self.cfg.get('days', DEFAULT_STRIP_CONFIG['days'])), 1), 14)
        except (TypeError, ValueError) as e:
            logger.warning(f"Warning: invalid strip days {self.cfg.get('days')!r}: {e}")
            return DEFAULT_STRIP_CONFIG['days']

    def _band_alpha(self):
        try:
            return min(max(float(self.cfg.get('band_alpha', 0.35)), 0.0), 1.0)
        except (TypeError, ValueError) as e:
            logger.warning(f"Warning: invalid band_alpha {self.cfg.get('band_alpha')!r}: {e}")
            return 0.35

    def _rain_alpha(self):
        try:
            return int(255 * min(max(float(self.cfg.get('rain_alpha', 0.85)), 0.0), 1.0))
        except (TypeError, ValueError) as e:
            logger.warning(f"Warning: invalid rain_alpha {self.cfg.get('rain_alpha')!r}: {e}")
            return 217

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
                    logger.warning(f"Warning: invalid {parameter} axis range in graph config: {e}")
        return default_min, default_max

    def _rain_ceiling(self):
        """Full-scale daily precipitation ceiling (mm/day); 6-hour stepped bars use 1/3 of this ceiling."""
        override = self.cfg.get('rain_full_scale_mm')
        if override not in (None, ''):
            try:
                return max(float(override), 0.1)
            except (TypeError, ValueError) as e:
                logger.warning(f"Warning: invalid rain_full_scale_mm {override!r}: {e}")
        return DEFAULT_RAIN_CEILING_MM

    # ---- public -------------------------------------------------------
    def render(self, daily, x, y, width, height, hourly=None):
        """Renders `daily` into the rectangle (x, y, width, height); `hourly` (optional) gives the
        sub-daily temperatures, uncertainty percentiles and 6-hour rain buckets."""
        if not daily or width <= 0 or height <= 0:
            return
        daily = list(daily[:self._max_days()])
        count = len(daily)
        col_w = width / count

        header_h = self._draw_panels(daily, x, y, col_w, width, height)
        if self.cfg.get('show_graph', True):
            graph_top = y + header_h
            graph_h = height - header_h - 4
            if graph_h >= 20:
                self._draw_graph(daily, x, graph_top, width, graph_h, hourly)
        self._draw_frame(x, y, width, height)

    # ---- panels / header ---------------------------------------------
    def _draw_panels(self, daily, x, y, col_w, width, height):
        icon_size = max(16, int(self.cfg.get('icon_size', DEFAULT_STRIP_CONFIG['icon_size'])))
        heading_font, small_font = self.fonts['heading'], self.fonts['small']
        title_h = TITLE_HEIGHT
        temp_h = TEMPS_HEIGHT
        header_h = title_h + icon_size + temp_h
        compact_days = col_w < 115

        for i, day in enumerate(daily):
            x0 = int(round(x + i * col_w))
            x1 = int(round(x + (i + 1) * col_w))
            bg = self.colors['bg_odd'] if i % 2 == 0 else self.colors['bg_even']
            self.draw.rectangle([x0, y, x1 - 1, y + height - 1], fill=bg)
            if i > 0:
                self.draw.rectangle([x0, y, x0 + SEPARATOR_WIDTH - 1, y + height - 1], fill=self.colors['separator'])

            center_x = (x0 + x1) / 2
            day_label = str(day.get('day_name', '???'))
            if compact_days and len(day_label) > 2 and day_label != '???':
                day_label = day_label[:2]
            self.draw.text((center_x, y + title_h / 2 + 2), day_label,
                           font=heading_font, fill=self.colors['text'], anchor='mm',
                           stroke_width=1, stroke_fill=bg)
            self._paste_icon(day.get('weather_icon'), int(center_x - icon_size / 2), y + title_h, icon_size, bg)
            self.draw.text((center_x, y + title_h + icon_size + temp_h / 2), self._format_temps(day),
                           font=small_font, fill=self.colors['text'], anchor='mm',
                           stroke_width=1, stroke_fill=bg)
        return header_h

    def _draw_frame(self, x, y, width, height):
        """Thin outer border so light strip panels have crisp edges on a white e-ink canvas."""
        self.draw.rectangle([x, y, x + width - 1, y + height - 1], outline=self.colors['separator'], width=1)

    def _format_temps(self, day):
        lo, hi = day.get('temp_min'), day.get('temp_max')
        lo_s = f"{lo:.0f}{self.temp_unit_symbol}" if lo is not None else "?"
        hi_s = f"{hi:.0f}{self.temp_unit_symbol}" if hi is not None else "?"
        return f"{lo_s} | {hi_s}"

    def _paste_icon(self, icon_code, x, y, size, panel_bg):
        if not icon_code or icon_code == 'na':
            return
        try:
            icon_path = download_and_cache_icon(icon_code, self.icon_provider, self.project_root_path,
                                                icon_cache_dir=self.icon_cache_path)
            if not icon_path:
                return
            icon = Image.open(icon_path).convert("RGBA").resize((size, size), resample=LANCZOS_FILTER)
            icon = _outline_low_contrast_icon(icon, panel_bg)
            self.canvas.paste(icon, (x, y), mask=icon)
        except Exception as e:
            logger.error(f"Error drawing strip icon '{icon_code}': {e}")

    # ---- graph --------------------------------------------------------
    @staticmethod
    def _has_any_rain(daily, rain_buckets):
        if any((d.get('rain') or 0.0) >= 0.05 for d in daily):
            return True
        return any(b is not None and any(v >= 0.05 for v in b) for b in (rain_buckets or []))

    def _y_range(self, values, reserve_rain_space=False):
        lo, hi = min(values), max(values)
        span = max(hi - lo, 2.0)
        pad_top = max(span * 0.12, 1.0)
        pad_bottom = max(span * 0.42, 2.5) if reserve_rain_space else max(span * 0.12, 1.0)
        return lo - pad_bottom, hi + pad_top

    def _draw_graph(self, daily, x, top, width, height, hourly=None):
        use_hourly = self.cfg.get('use_hourly_data', True)
        active_hourly = hourly if use_hourly else None
        band_mode = self.cfg.get('band_mode', 'auto')
        curve = TemperatureCurve(daily, active_hourly, temperature_unit=self.temperature_unit, band_mode=band_mode)
        if not curve.values:
            return

        show_band = bool(self.cfg.get('show_band', True))
        show_rain = bool(self.cfg.get('show_rain', True))
        rain_buckets = hourly_to_rain_buckets(daily, active_hourly, RAIN_BUCKETS_PER_DAY) if show_rain else None
        has_rain = show_rain and self._has_any_rain(daily, rain_buckets)

        label_h = RAIN_LABEL_HEIGHT if show_rain and self.cfg.get('show_rain_labels', False) else 0
        plot_h = height - label_h
        if plot_h < 12:
            return

        start_pos = curve.start_pos
        env_values = curve.envelope_values(include_band=show_band, start_pos=start_pos)
        y_lo, y_hi = self._y_range(env_values, reserve_rain_space=has_rain)

        ss = SUPERSAMPLE
        bg_layer = Image.new("RGBA", (width * ss, plot_h * ss), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bg_layer)

        def to_px_ss(pos, temp):
            px = pos / curve.day_count * width * ss
            py = (GRAPH_INSET + (1 - (temp - y_lo) / (y_hi - y_lo)) * (plot_h - 2 * GRAPH_INSET)) * ss
            return px, py

        if show_band:
            self._draw_band(bdraw, curve, to_px_ss, width, start_pos)
        if show_rain:
            self._draw_rain_bars(bdraw, daily, rain_buckets, width, plot_h)
        if self.cfg.get('show_wind', False):
            self._draw_wind(bg_layer, bdraw, daily, width, plot_h)

        bg_layer_1x = bg_layer.resize((width, plot_h), resample=LANCZOS_FILTER)
        self.canvas.paste(bg_layer_1x, (x, top), mask=bg_layer_1x)

        # Draw 1x pixel-aligned horizontal grid lines directly on the canvas so they stay razor-sharp after dithering.
        if self.cfg.get('show_grid', True):
            self._draw_grid_1x(x, top, y_lo, y_hi, width, plot_h)

        # Draw the supersampled temperature curve (with a 1px contrast halo) on top of grid and band.
        curve_layer = Image.new("RGBA", (width * ss, plot_h * ss), (0, 0, 0, 0))
        self._draw_curve(ImageDraw.Draw(curve_layer), curve, to_px_ss, width, start_pos)
        curve_1x = curve_layer.resize((width, plot_h), resample=LANCZOS_FILTER)
        self.canvas.paste(curve_1x, (x, top), mask=curve_1x)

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

    def _temp_to_py_1x(self, top, height, y_lo, y_hi, level):
        return top + GRAPH_INSET + (1 - (level - y_lo) / (y_hi - y_lo)) * (height - 2 * GRAPH_INSET)

    def _draw_grid_1x(self, x, top, y_lo, y_hi, width, height):
        x_start, x_end = x + 1, x + width - 2
        if x_end <= x_start:
            return
        for level in self._grid_levels(y_lo, y_hi):
            py = int(round(self._temp_to_py_1x(top, height, y_lo, y_hi, level)))
            if py <= top or py >= top + height - 1:
                continue
            if level == 0:
                self.draw.line([(x_start, py), (x_end, py)], fill=self.colors['zero_line'], width=1)
            else:
                self._dotted_line_1x(x_start, x_end, py, self.colors['grid'])

    def _dotted_line_1x(self, x_start, x_end, py, fill):
        dash, gap = 2, 4
        px = x_start + 2
        while px <= x_end:
            self.draw.line([(px, py), (min(px + dash - 1, x_end), py)], fill=fill, width=1)
            px += dash + gap

    def _draw_axis_labels(self, x, top, height, y_lo, y_hi):
        font = self._small_font()
        for level in self._grid_levels(y_lo, y_hi):
            py = self._temp_to_py_1x(top, height, y_lo, y_hi, level)
            if py < top + 10 or py > top + height - 2:
                continue
            label = f"{level:.0f}{self.temp_unit_symbol}"
            self.draw.text((x + 5, int(round(py)) - 2), label, font=font, fill=self.colors['grid'], anchor='lb',
                           stroke_width=2, stroke_fill=self.colors['bg_odd'])

    def _small_font(self):
        base = self.fonts['small']
        try:
            return base.font_variant(size=LABEL_FONT_SIZE)
        except (AttributeError, OSError) as e:  # bitmap fallback fonts cannot be resized
            logger.debug(f"Could not size axis font, using regular small font: {e}")
            return base

    def _draw_band(self, ldraw, curve, to_px, width, start_pos=0.0):
        """Shaded forecast uncertainty corridor (P10..P90 or lead-time spread) around the temperature curve."""
        span = max(0.0, curve.day_count - start_pos)
        if span <= 0:
            return
        n = max(16, int(width * (span / max(1, curve.day_count)) / 2))
        upper, lower = [], []
        for i in range(n):
            pos = start_pos + span * i / max(1, n - 1)
            bounds = curve.band_at(pos)
            if bounds is None:
                continue
            low, high = bounds
            upper.append(to_px(pos, high))
            lower.append(to_px(pos, low))
        if len(upper) < 2:
            return
        raw_alpha = self._band_alpha()
        alpha = int(255 * raw_alpha)
        ldraw.polygon(upper + lower[::-1], fill=self.colors['band'] + (alpha,))
        # Crisp 1px upper/lower boundary edges keep the uncertainty envelope readable after e-ink dithering.
        if 0 < alpha < 250:
            edge_alpha = min(255, int(alpha * 1.8))
            edge_w = max(1, SUPERSAMPLE)
            ldraw.line(upper, fill=self.colors['band'] + (edge_alpha,), width=edge_w, joint='curve')
            ldraw.line(lower, fill=self.colors['band'] + (edge_alpha,), width=edge_w, joint='curve')

    def _draw_curve(self, ldraw, curve, to_px, width, start_pos=0.0):
        ss = SUPERSAMPLE
        line_w = max(1, int(round(float(self.cfg.get('line_width', 3)) * ss)))
        samples = curve.sample(samples_per_day=max(10, int(width / max(1, curve.day_count) / 2)),
                               start_pos=start_pos)
        valid_samples = [(p, t) for p, t in samples if t is not None]
        if len(valid_samples) < 2:
            return

        # Subtle 1px contrast halo separates the curve cleanly from grid lines and dithered band pixels.
        halo_pts = [to_px(p, t) for p, t in valid_samples]
        halo_w = line_w + 2 * ss
        halo_color = mix(self.colors['bg_odd'], self.colors['bg_even'], 0.5)
        ldraw.line(halo_pts, fill=halo_color + (210,), width=halo_w, joint='curve')

        for color, points in self._split_by_sign(valid_samples):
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

    def _draw_rain_bars(self, ldraw, daily, rain_buckets, width, height):
        """Draws bottom-anchored 6-hour stepped precipitation bars (falling back to daily bars when
        sub-daily rain is unavailable), confined to the lower `RAIN_MAX_HEIGHT_RATIO` of the plot."""
        ss = SUPERSAMPLE
        col_w = width / len(daily)
        daily_ceiling = self._rain_ceiling()
        step_ceiling = max(0.1, daily_ceiling / 3.0)
        max_bar_h = max(6.0, height * RAIN_MAX_HEIGHT_RATIO)
        fill = self.colors['rain'] + (self._rain_alpha(),)

        for i, day in enumerate(daily):
            day_buckets = rain_buckets[i] if rain_buckets and i < len(rain_buckets) else None
            if day_buckets is not None:
                sub_w = col_w / len(day_buckets)
                for b_idx, rain_mm in enumerate(day_buckets):
                    if rain_mm < 0.05:
                        continue
                    bar_h = max(2.0, min(rain_mm / step_ceiling, 1.0) * max_bar_h)
                    x0 = i * col_w + b_idx * sub_w + (1.0 if b_idx == 0 else 0.0)
                    x1 = i * col_w + (b_idx + 1) * sub_w - (1.0 if b_idx == len(day_buckets) - 1 else 0.0)
                    if x1 > x0:
                        ldraw.rectangle([x0 * ss, (height - bar_h) * ss, x1 * ss, height * ss], fill=fill)
            else:
                rain = day.get('rain') or 0.0
                if rain < 0.05:
                    continue
                bar_h = max(2.0, min(rain / daily_ceiling, 1.0) * max_bar_h)
                x0 = (i + 0.22) * col_w
                x1 = (i + 0.78) * col_w
                ldraw.rectangle([x0 * ss, (height - bar_h) * ss, x1 * ss, height * ss], fill=fill)

    def _draw_rain_labels(self, daily, x, y, width, label_h):
        """Daily rain amount in mm, in an optional row below the bars."""
        font = self._small_font()
        col_w = width / len(daily)
        for i, day in enumerate(daily):
            rain = day.get('rain') or 0.0
            if rain < 0.05:
                continue
            text = f"{rain:.0f}mm" if rain >= 10 else f"{rain:.1f}mm"
            bg = self.colors['bg_odd'] if i % 2 == 0 else self.colors['bg_even']
            self.draw.text((x + (i + 0.5) * col_w, y + label_h / 2), text,
                           font=font, fill=self.rain_label_color, anchor='mm',
                           stroke_width=1, stroke_fill=bg)

    def _wind_series(self, daily, key, wind_min, wind_max):
        """Key points (day centre, value) for daily wind values, clamped to the wind axis range."""
        return [(i + 0.5, min(max(float(d[key]), wind_min), wind_max))
                for i, d in enumerate(daily) if d.get(key) is not None]

    def _draw_wind(self, layer, ldraw, daily, width, height):
        """Optional wind speed line (+ shaded gust area), scaled like the main graph's wind axis."""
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
                    (GRAPH_INSET + (1 - (value - wind_min) / (wind_max - wind_min)) * (height - 2 * GRAPH_INSET)) * ss)

        positions = [count * i / (n - 1) for i in range(n)]
        speed = [to_px(p, _interpolate(speed_pts, p)) for p in positions]
        if len(gust_pts) == len(speed_pts):
            gust = [to_px(p, max(_interpolate(gust_pts, p), _interpolate(speed_pts, p))) for p in positions]
            overlay = Image.new("RGBA", layer.size, (0, 0, 0, 0))
            ImageDraw.Draw(overlay).polygon(gust + speed[::-1], fill=color + (WIND_GUST_ALPHA,))
            layer.alpha_composite(overlay)
        line_w = max(1, int(round(float(self.cfg.get('wind_line_width', 1.5)) * ss)))
        ldraw.line(speed, fill=color + (255,), width=line_w, joint='curve')
