"""Hourly forecast graph (matplotlib) rendered to an RGBA image.

Uses the object oriented matplotlib API (no pyplot state) so renders can run in worker threads.
"""
import copy
import io
import logging
from datetime import timedelta

import matplotlib
matplotlib.use('Agg')
import matplotlib.dates as mdates
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.offsetbox import AnnotationBbox, OffsetImage
from matplotlib.path import Path
from matplotlib.ticker import FormatStrFormatter, LinearLocator
from matplotlib.transforms import Affine2D
from PIL import Image

from render_common import DEFAULT_ICON_DISPLAY_CONFIGS, LANCZOS_FILTER, load_icon

logger = logging.getLogger(__name__)

ZERO_FILLED_PARAMS = {'uvi', 'rain', 'snow', 'rain_1h', 'snow_1h', 'pop'}
NO_LINK_VALUES = {None, "", "None", "none"}


def plot_dual_color_line(ax, times, values, color_pos, color_neg, linestyle='solid', linewidth=1.5, zorder=2.0, alpha=1.0):
    """Plots a line that switches colour where it crosses zero."""
    x_nums = mdates.date2num(times)
    y_vals = np.array(values, dtype=float)
    style = {'linestyle': linestyle, 'linewidth': linewidth, 'zorder': zorder, 'alpha': alpha}
    for i in range(len(x_nums) - 1):
        x0, x1, y0, y1 = x_nums[i], x_nums[i + 1], y_vals[i], y_vals[i + 1]
        if (y0 >= 0) == (y1 >= 0):
            ax.plot([x0, x1], [y0, y1], color=color_pos if y0 >= 0 else color_neg, **style)
        else:
            x_cross = x0 + (-y0 / (y1 - y0)) * (x1 - x0)
            ax.plot([x0, x_cross], [y0, 0], color=color_pos if y0 >= 0 else color_neg, **style)
            ax.plot([x_cross, x1], [0, y1], color=color_pos if y1 >= 0 else color_neg, **style)


def series_link(cfg):
    """Parameter this series shares its axis range with (feels_like follows temp by default)."""
    link = cfg.get('linked_to', 'temp' if cfg.get('parameter') == 'feels_like' else None)
    return None if link in NO_LINK_VALUES else link


def _or_default(value, default):
    return default if value is None else value


def series_zorder(cfg):
    """Effective z-order of a series (filled areas default to 1.9, lines to 2.0)."""
    return _or_default(cfg.get('zorder'), 1.9 if cfg.get('plot_type') == 'fill_between' else 2.0)


def auto_padded_limits(data_min, data_max, pad_percent, tick_bins):
    """Axis limits padded by `pad_percent` whose `tick_bins` ticks land on .0/.5 values."""
    intervals = max(1, tick_bins - 1)
    data_range = (data_max - data_min) or 1.0
    pad = pad_percent / 100.0
    padded_min = data_min - data_range * pad
    padded_max = data_max + data_range * pad
    padded_range = (padded_max - padded_min) or 1.0

    step = np.ceil((padded_range / intervals) * 2) / 2.0 or 0.5
    min_val = np.floor(padded_min * 2) / 2.0
    max_val = min_val + step * intervals
    while max_val < padded_max:
        step += 0.5
        max_val = min_val + step * intervals
    shift = np.floor(((max_val - padded_max) / 2) * 2) / 2.0
    min_val -= shift
    max_val = min_val + step * intervals
    while min_val > padded_min:
        min_val -= 0.5
        max_val = min_val + step * intervals
    while max_val < padded_max:
        step += 0.5
        max_val = min_val + step * intervals
    return min_val, max_val


def manual_limits(cfg, data_min, data_max):
    y_min, y_max = cfg.get('y_axis_min'), cfg.get('y_axis_max')
    if y_min is not None and y_max is not None:
        return y_min, y_max
    if y_min is not None:
        return y_min, max(data_max, y_min) * 1.1
    if y_max is not None:
        return min(data_min, y_max) * 0.9, y_max
    return data_min * 0.9, data_max * 1.1


class HourlyGraphRenderer:
    SPINE_OFFSET_STEP = 60

    def __init__(self, weather_data, graph_config, app_config, icon_provider, project_root, icon_cache_path=None, base_font_size=10):
        self.weather_data = weather_data
        self.hourly = weather_data.hourly or []
        self.cfg = copy.deepcopy(graph_config or {})  # never mutate the live config
        self.app_config = app_config
        self.icon_provider = icon_provider
        self.project_root = project_root
        self.icon_cache_path = icon_cache_path
        self.axis_label_size = max(9, base_font_size)
        self.tick_label_size = max(8, base_font_size - 1)
        try:
            self.tick_bins = max(2, int(self.cfg.get('y_axis_tick_bins', app_config.get('y_axis_tick_bins', 5))))
        except (TypeError, ValueError) as e:
            logger.warning(f"Invalid y_axis_tick_bins ({e}); using 5.")
            self.tick_bins = 5
        self.fig = None
        self.ax_left = None
        self.ax_right = None
        self.ax_plot = None  # transparent foreground axes holding every series artist (cross-axes z-order)
        self.series = {'left': [], 'right': []}
        self.band_fills = []
        self.by_param = {}
        self.plotted = []

    # --- public ---
    def render(self, width, height):
        """Returns the graph as an RGBA image of `width` x `height`, or None if there is nothing to plot."""
        if not self.hourly:
            logger.warning("No hourly forecast data available for the graph.")
            return None
        if not self.cfg.get('series'):
            logger.warning("No graph series configured.")
            return None
        self._collect_series()
        all_times = [t for side in ('left', 'right') for s in self.series[side] for t in s['times']]
        if not all_times:
            logger.warning("Configured graph series contain no data.")
            return None

        self.fig = Figure(figsize=(width / 100, height / 100), dpi=100)
        FigureCanvasAgg(self.fig)
        self.fig.patch.set_alpha(0)
        self.ax_left = self.fig.add_subplot(111)

        for side in ('left', 'right'):
            self._render_axis_group(side)
        if not self.series['left']:
            self.ax_left.set_yticks([])
        self._sync_linked_axes()
        self._draw_band_fills()
        local_tz = self._setup_x_axis(min(all_times), max(all_times), all_times[0].tzinfo)
        self._draw_grids()
        self._draw_day_night(min(all_times), max(all_times))
        self._draw_wind_arrows(local_tz)
        legend_items = self._legend_items()  # before artists move, so entries keep series order
        self._consolidate_plot_artists()
        legend_shown = self._draw_legends(legend_items)
        if not legend_shown:
            self.fig.tight_layout(pad=0.5)
        return self._to_image(width, height)

    # --- data ---
    def _collect_series(self):
        for cfg in self.cfg.get('series', []):
            axis = cfg.get('axis', 'left')
            if axis in ('left_hidden', 'right_hidden'):
                cfg['axis'] = axis.replace('_hidden', '')
                cfg['show_y_axis_tick_labels'] = False
                cfg['show_y_axis_ticks'] = False
            if cfg.get('plot_type') == 'fill_between_two_series':
                self.band_fills.append(cfg)
                continue
            param = cfg.get('parameter')
            if not param or cfg.get('axis') not in ('left', 'right'):
                continue
            key = 'uvi' if param in ('uv', 'uv_index') else param
            times, values = [], []
            for h in self.hourly:
                value = h.get(key)
                if value is None and key in ZERO_FILLED_PARAMS:
                    value = 0.0
                if h.get('dt') is not None and value is not None:
                    times.append(h['dt'])
                    values.append(value)
            if not values:
                logger.info(f"Graph series '{param}' has no data from the provider; skipped.")
                continue
            entry = {'config': cfg, 'times': times, 'values': values}
            self.series[cfg['axis']].append(entry)
            self.by_param[param] = entry

    def _linked_values(self, cfg, values):
        """Values of this series plus every series sharing its axis range."""
        group = list(values)
        my_param, my_link = cfg.get('parameter'), series_link(cfg)
        for other_param, other in self.by_param.items():
            if other_param == my_param:
                continue
            other_link = series_link(other['config'])
            if my_link == other_param or other_link == my_param or (my_link and my_link == other_link):
                group.extend(other['values'])
        return group

    # --- axes ---
    def _axis_for(self, side, index, cfg, offsets):
        if index == 0:
            if side == 'left':
                return self.ax_left
            self.ax_right = self.ax_left.twinx()
            return self.ax_right
        ax = self.ax_left.twinx()
        ax.spines['right' if side == 'left' else 'left'].set_visible(False)
        if side == 'left':
            ax.yaxis.tick_left()
        else:
            ax.yaxis.tick_right()
        ax.yaxis.set_label_position(side)
        if not cfg.get('show_y_axis_ticks', True) and not cfg.get('show_y_axis_tick_labels', True):
            ax.spines[side].set_visible(False)
        else:
            ax.spines[side].set_position(("outward", offsets[side]))
            offsets[side] += self.SPINE_OFFSET_STEP
        return ax

    def _create_plot_axes(self):
        """Transparent overlay above all scale axes: Matplotlib sorts artist z-order only within one Axes,
        so series living on separate twinx() axes could never interleave by their configured zorder."""
        ax = self.ax_left.twinx()
        ax.set_zorder(1)
        ax.patch.set_visible(False)
        ax.set_yticks([])
        ax.tick_params(axis='y', length=0)
        ax.set_autoscale_on(False)  # artists keep their scale axes' transforms; never rescale the shared x-axis
        return ax

    def _scale_axes(self):
        unique = []
        for ax in [info['ax'] for info in self.plotted] + [self.ax_left, self.ax_right]:
            if ax is not None and ax not in unique:
                unique.append(ax)
        return unique

    def _consolidate_plot_artists(self):
        """Moves series lines, fills and icons from their scale axes onto `ax_plot` (night shading patches stay
        behind the grid on `ax_left`). Each artist keeps its original transform, so data scaling is unchanged."""
        self.ax_plot = self._create_plot_axes()
        adders = (('lines', self.ax_plot.add_line),
                  ('collections', lambda a: self.ax_plot.add_collection(a, autolim=False)),
                  ('artists', self.ax_plot.add_artist))
        for scale_ax in self._scale_axes():
            for kind, add in adders:
                for artist in list(getattr(scale_ax, kind)):
                    clip_on = artist.get_clip_on()
                    artist.remove()
                    add(artist)
                    artist.set_clip_on(clip_on)
                    if clip_on:
                        artist.set_clip_box(self.ax_plot.bbox)

    def _render_axis_group(self, side):
        offsets = {'left': 0, 'right': 0}
        y_label_weight = self.cfg.get('y_axis_label_font_weight', 'normal')
        y_tick_weight = self.cfg.get('y_axis_tick_font_weight', 'normal')
        for index, entry in enumerate(self.series[side]):
            cfg, times, values = entry['config'], entry['times'], entry['values']
            ax = self._axis_for(side, index, cfg, offsets)
            group = self._linked_values(cfg, values)
            data_min, data_max = min(group), max(group)
            scale_type = cfg.get('scale_type', 'auto_padded')
            if scale_type == 'auto_padded':
                pad = cfg.get('auto_pad_percent', 10.0)
                y_lo, y_hi = auto_padded_limits(data_min, data_max, 10.0 if pad is None else pad, self.tick_bins)
                ax.set_ylim(y_lo, y_hi)
                ax.set_yticks(np.linspace(y_lo, y_hi, self.tick_bins))
            else:
                y_lo, y_hi = manual_limits(cfg, data_min, data_max) if scale_type == 'manual_range' else (data_min, data_max)
                ax.set_ylim(y_lo, y_hi)
                ax.yaxis.set_major_locator(LinearLocator(numticks=self.tick_bins))
            ax.yaxis.set_major_formatter(FormatStrFormatter('%.1f'))

            self._plot_series(ax, cfg, times, values)

            color = cfg.get('color', 'black')
            if cfg.get('axis_label'):
                ax.yaxis.set_label_position(cfg.get('axis_label_side', side))
                ax.set_ylabel(cfg['axis_label'], color=color, fontsize=self.axis_label_size, fontweight=y_label_weight)
            ax.tick_params(axis='y', labelcolor=color, labelsize=self.tick_label_size)
            for label in ax.get_yticklabels():
                label.set_fontweight(y_tick_weight)
            if not cfg.get('show_y_axis_ticks', True) or not cfg.get('show_y_axis_tick_labels', True):
                ax.set_yticks([])
                ax.tick_params(axis='y', length=0)

            self.plotted.append({'ax': ax, 'config': cfg, 'parameter': cfg.get('parameter')})
            entry['axis'] = ax
            symbols = cfg.get('weather_symbols') or {}
            if symbols.get('enabled', False):
                self._plot_weather_symbols(ax, times, values, symbols)

    @staticmethod
    def _plot_series(ax, cfg, times, values):
        label = cfg.get('legend_label') if cfg.get('legend_label') is not None else cfg.get('parameter')
        color = cfg.get('color', 'black')
        linewidth = cfg.get('linewidth', 1.5)
        line_style = cfg.get('line_style', 'solid')
        is_fill = cfg.get('plot_type') == 'fill_between'
        zorder = series_zorder(cfg)
        alpha = _or_default(cfg.get('alpha'), 0.3 if is_fill else 1.0)
        if cfg.get('color_negative') and not is_fill:
            plot_dual_color_line(ax, times, values, color, cfg['color_negative'], linestyle=line_style,
                                 linewidth=linewidth, zorder=zorder, alpha=alpha)
            ax.plot([], [], color=color, label=label, linestyle=line_style, linewidth=linewidth, alpha=alpha)
        elif is_fill:
            ax.fill_between(times, values, alpha=alpha, color=color, label=label, linewidth=linewidth, zorder=zorder)
        else:
            ax.plot(times, values, linestyle=line_style, color=color, label=label, linewidth=linewidth, zorder=zorder, alpha=alpha)

    def _sync_linked_axes(self):
        for info in self.plotted:
            link = series_link(info['config'])
            target = next((t for t in self.plotted if t['parameter'] == link), None) if link else None
            if not target:
                continue
            info['ax'].set_ylim(target['ax'].get_ylim())
            if info['config'].get('show_y_axis_ticks', True) and info['config'].get('show_y_axis_tick_labels', True):
                info['ax'].set_yticks(target['ax'].get_yticks())
            else:
                info['ax'].set_yticks([])
                info['ax'].tick_params(axis='y', length=0)

    def _draw_band_fills(self):
        for fill in self.band_fills:
            first = self.by_param.get(fill.get('series1_param_name'))
            second = self.by_param.get(fill.get('series2_param_name'))
            if not first or not second or not first.get('axis'):
                continue
            common = sorted(set(first['times']) & set(second['times']))
            if not common:
                continue
            map1, map2 = dict(zip(first['times'], first['values'])), dict(zip(second['times'], second['values']))
            first['axis'].fill_between(common, [map1[t] for t in common], [map2[t] for t in common],
                                       color=fill.get('color', 'gray'), alpha=_or_default(fill.get('alpha'), 0.3),
                                       zorder=_or_default(fill.get('zorder'), 1.8), interpolate=True)

    def _setup_x_axis(self, min_time, max_time, local_tz):
        ax = self.ax_left
        ax.set_xlim(left=min_time, right=max_time + timedelta(minutes=30))
        ax.xaxis.set_major_locator(mdates.HourLocator(interval=int(self.cfg.get('x_axis_hour_interval', 6))))
        ax.xaxis.set_major_formatter(mdates.DateFormatter(self.cfg.get('x_axis_time_format', '%H:%M'), tz=local_tz))
        for label in ax.get_xticklabels():
            label.set_rotation(self.cfg.get('x_axis_tick_rotation', 0))
            label.set_horizontalalignment('center')
        ax.tick_params(axis='x', labelsize=self.tick_label_size)
        x_weight = self.cfg.get('x_axis_tick_font_weight', 'normal')
        for label in ax.get_xticklabels():
            label.set_fontweight(x_weight)
        return local_tz

    def _draw_grids(self):
        grid_style = {'which': 'major', 'color': 'grey', 'alpha': 0.3}
        if self.cfg.get('show_x_grid', True):
            self.ax_left.grid(True, axis='x', linestyle='-', **grid_style)
        if self.cfg.get('show_y_grid_left', True) and self.series['left']:
            self.ax_left.grid(True, axis='y', linestyle=':', **grid_style)
        if self.cfg.get('show_y_grid_right', True) and self.series['right'] and self.ax_right:
            self.ax_right.grid(True, axis='y', linestyle=':', **grid_style)

    def _draw_day_night(self, min_time, max_time):
        dn = self.cfg.get('day_night_highlight', {}) or {}
        if not dn.get('enabled', True):
            return
        for start, end in self.weather_data.get_night_intervals(min_time - timedelta(hours=12), max_time + timedelta(hours=12)):
            self.ax_left.axvspan(start, end, color=dn.get('color', 'lightgrey'), alpha=dn.get('alpha', 0.3), zorder=0.5, lw=0)

    # --- legends ---
    def _legend_items(self):
        handles, labels = [], []
        for info in self.plotted:
            h, l = info['ax'].get_legend_handles_labels()
            handles.extend(h)
            labels.extend(l)
        return handles, labels

    def _draw_legends(self, legend_items):
        """Peak value callouts take precedence over the standard legend. Returns True if layout was adjusted."""
        legend_cfg = self.cfg.get('legend', {}) or {}
        peak_cfg = legend_cfg.get('peak_value_display', {}) or {}
        std_cfg = legend_cfg.get('standard_legend', {}) or {}
        if peak_cfg.get('enabled', False):
            self._draw_peak_legend(peak_cfg)
            return True
        if std_cfg.get('enabled', True):
            return self._draw_standard_legend(std_cfg, *legend_items)
        return False

    def _draw_peak_legend(self, peak_cfg):
        location = peak_cfg.get('location', 'in_graph')
        layering = peak_cfg.get('layering', 'in_front')
        font_size = peak_cfg.get('font_size', self.tick_label_size - 1)
        font_weight = peak_cfg.get('font_weight', 'normal')
        zorder = 25 if layering == "in_front" else 0.5
        bbox_cfg = peak_cfg.get('text_bbox', {}) or {}
        bbox = None
        if bbox_cfg.get('enabled', True):
            bbox = dict(boxstyle=bbox_cfg.get('boxstyle', 'round,pad=0.3'), fc=bbox_cfg.get('face_color', 'white'),
                        alpha=1.0 if layering == "in_front" else bbox_cfg.get('alpha', 0.75), ec=bbox_cfg.get('edge_color', 'none'))

        if location == "above_graph":
            self.fig.subplots_adjust(top=1.0 - peak_cfg.get('fig_reserved_top_space', 0.15))
            y_pos, anchor_x = peak_cfg.get('fig_start_y', 0.97), peak_cfg.get('fig_x_coordinate', 0.5)
            h_align, v_align, y_step = peak_cfg.get('fig_horizontal_alignment', 'center'), 'top', peak_cfg.get('fig_line_y_step', 0.035)
        else:
            y_pos, anchor_x = peak_cfg.get('axis_start_anchor_y', 0.97), peak_cfg.get('axis_anchor_x', 0.97)
            h_align, v_align = peak_cfg.get('horizontal_alignment', 'right'), peak_cfg.get('vertical_alignment_per_line', 'top')
            y_step = peak_cfg.get('axis_line_y_step', 0.075)

        for entry in self.series['left'] + self.series['right']:
            cfg, values = entry['config'], entry['values']
            if not values or not cfg.get('show_peak_in_legend', False):
                continue
            label = cfg.get('legend_label') if cfg.get('legend_label') is not None else cfg.get('parameter')
            value = sum(values) if cfg.get('parameter') == 'rain' else max(values)
            fmt = ".0f" if isinstance(value, int) else ".1f"
            text = f"{label}: {value:{fmt}}{cfg.get('unit', '')}"
            style = dict(color=cfg.get('color', 'black'), fontsize=font_size, fontweight=font_weight, ha=h_align, va=v_align, bbox=bbox, zorder=zorder)
            if location == "above_graph":
                self.fig.text(anchor_x, y_pos, text, transform=self.fig.transFigure, **style)
            elif layering == "in_front":
                fig_xy = self.fig.transFigure.inverted().transform(self.ax_left.transAxes.transform((anchor_x, y_pos)))
                self.fig.text(fig_xy[0], fig_xy[1], text, transform=self.fig.transFigure, **style)
            else:
                self.ax_plot.text(anchor_x, y_pos, text, transform=self.ax_plot.transAxes, **style)
            y_pos -= y_step

    def _draw_standard_legend(self, std_cfg, handles, labels):
        if not handles:
            return False
        options = dict(ncol=std_cfg.get('columns', len(handles)), fontsize=std_cfg.get('fontsize', self.tick_label_size),
                       prop={'weight': std_cfg.get('font_weight', 'normal')}, frameon=std_cfg.get('frame_on', False))
        position = std_cfg.get('position', 'best')
        if position == 'bottom':
            legend = self.fig.legend(handles, labels, loc='upper center', bbox_to_anchor=(0.5, 0.05), **options)
            self.fig.subplots_adjust(bottom=0.2)
        elif position == 'top':
            legend = self.fig.legend(handles, labels, loc='lower center', bbox_to_anchor=(0.5, 0.95), **options)
            self.fig.subplots_adjust(top=0.8)
        else:
            legend = self.ax_plot.legend(handles, labels, loc=position, **options)
        legend.set_zorder(25)
        if std_cfg.get('frame_on', False) and legend.get_frame() is not None:
            frame = legend.get_frame()
            frame.set_alpha(std_cfg.get('frame_alpha', 0.5))
            frame.set_facecolor(std_cfg.get('frame_face_color', 'white'))
            frame.set_edgecolor(std_cfg.get('frame_edge_color', 'grey'))
        return True

    # --- overlays ---
    def _draw_wind_arrows(self, local_tz):
        wind_cfg = self.cfg.get('wind_arrows', {}) or {}
        if not wind_cfg.get('enabled', False):
            return
        speed_key, deg_key = wind_cfg.get('parameter_speed', 'wind_speed'), wind_cfg.get('parameter_degrees', 'wind_deg')
        speed_info = next((i for i in self.plotted if i['parameter'] == speed_key), None)
        if not speed_info:
            return
        arrow_ax, speed_cfg = speed_info['ax'], speed_info['config']
        arrow_zorder = _or_default(wind_cfg.get('zorder'), series_zorder(speed_cfg))
        by_time = {h['dt']: h for h in self.hourly if h.get('dt')}
        if not by_time:
            return
        arrow = Path([(1, 0), (-0.4, 0.4), (-0.4, -0.4), (1, 0)], [Path.MOVETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY])
        for tick in arrow_ax.get_xticks():
            dt = mdates.num2date(tick).astimezone(local_tz)
            match = min(by_time, key=lambda d: abs(d - dt))
            speed, degrees = by_time[match].get(speed_key), by_time[match].get(deg_key)
            if speed is None or degrees is None:
                continue
            marker = arrow.transformed(Affine2D().rotate_deg((270 - degrees + 360) % 360))
            arrow_ax.plot(match, speed, marker=marker, linestyle='None', markersize=wind_cfg.get('size', 12),
                          color=wind_cfg.get('color', 'black'), clip_on=False, zorder=arrow_zorder)

    def _plot_weather_symbols(self, ax, times, values, symbol_cfg):
        graph_icons = (self.app_config.get('icon_configs') or DEFAULT_ICON_DISPLAY_CONFIGS).get(
            'graph_icons', DEFAULT_ICON_DISPLAY_CONFIGS['graph_icons'])
        scale = graph_icons.get(f"{self.icon_provider}_scale_factor", 1.0)
        size_px = int(symbol_cfg.get('icon_size_pixels', 20) * scale)
        offset_px = symbol_cfg.get('vertical_offset_pixels', 10)
        step = max(1, int(symbol_cfg.get('time_interval_hours', 3)))
        zorder = _or_default(symbol_cfg.get('zorder'), 10)
        value_at = dict(zip(times, values))
        for idx, hour in enumerate(self.hourly):
            if idx % step != 0 or value_at.get(hour['dt']) is None:
                continue
            icon = load_icon(hour.get('weather_icon'), self.icon_provider, self.project_root, self.icon_cache_path)
            if icon is None:
                continue
            zoom = size_px / icon.size[0] if icon.size[0] else 1.0
            # numeric x: with a Transform as xycoords Matplotlib does not convert datetimes (tight_layout would fail)
            ax.add_artist(AnnotationBbox(OffsetImage(icon, zoom=zoom), (mdates.date2num(hour['dt']), value_at[hour['dt']]),
                                         xybox=(0., offset_px), xycoords=ax.transData, boxcoords="offset points",
                                         frameon=False, pad=0, zorder=zorder))

    def _to_image(self, width, height):
        buf = io.BytesIO()
        self.fig.savefig(buf, format='png', bbox_inches='tight', dpi=100, transparent=True)
        buf.seek(0)
        return Image.open(buf).convert("RGBA").resize((width, height), resample=LANCZOS_FILTER)
