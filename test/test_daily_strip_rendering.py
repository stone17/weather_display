import os
import sys
import tempfile
import unittest
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import image_generator
from daily_strip_renderer import (DailyStripRenderer, TemperatureCurve, parse_color, nice_step,
                                  DEFAULT_STRIP_COLORS)

# Mirrors the reference screenshot: Th..Th, low | high
SAMPLE_TEMPS = [(0, 6), (0, 3), (-3, 0), (-4, -2), (-4, 0)]
SAMPLE_RAIN = [0, 0, 0, 0, 4.0]


def make_daily(temps=SAMPLE_TEMPS, rain=SAMPLE_RAIN):
    names = ['Th', 'Fr', 'Sa', 'Su', 'Mo', 'Tu', 'We', 'Th']
    return [{'day_name': names[i], 'temp_min': lo, 'temp_max': hi, 'rain': rain[i % len(rain)],
             'weather_icon': 'na'} for i, (lo, hi) in enumerate(temps)]


class TestTemperatureCurve(unittest.TestCase):
    def test_hits_daily_extremes(self):
        curve = TemperatureCurve(make_daily())
        for (pos, temp) in curve.keypoints:
            self.assertAlmostEqual(curve.value_at(pos), temp)

    def test_stays_within_extremes_and_is_continuous(self):
        curve = TemperatureCurve(make_daily())
        samples = curve.sample(samples_per_day=50)
        temps = [t for _, t in samples]
        self.assertGreaterEqual(min(temps), -4.0 - 1e-9)
        self.assertLessEqual(max(temps), 6.0 + 1e-9)
        self.assertLess(max(abs(a - b) for a, b in zip(temps, temps[1:])), 1.0)

    def test_flat_before_first_and_after_last_keypoint(self):
        curve = TemperatureCurve(make_daily())
        self.assertEqual(curve.value_at(0.0), 0)
        self.assertEqual(curve.value_at(5.0), 0 + 0)  # last key point is max of day 5

    def test_missing_values_are_skipped(self):
        daily = make_daily()
        daily[1]['temp_min'] = None
        daily[2]['temp_max'] = None
        curve = TemperatureCurve(daily)
        self.assertEqual(len(curve.keypoints), 8)

    def test_no_data(self):
        curve = TemperatureCurve([{'temp_min': None, 'temp_max': None}])
        self.assertIsNone(curve.value_at(0.5))
        self.assertEqual(curve.values, [])


class TestBand(unittest.TestCase):
    def test_band_always_contains_curve(self):
        curve = TemperatureCurve(make_daily([(0, 6), (5, 20), (-3, 0), (10, 11), (-4, 0)]))
        for pos, temp in curve.sample(samples_per_day=40):
            low, high = curve.band_at(pos)
            self.assertLessEqual(low, temp + 1e-9)
            self.assertGreaterEqual(high, temp - 1e-9)

    def test_band_widens_with_lead_time_around_curve(self):
        curve = TemperatureCurve(make_daily())
        low0, high0 = curve.band_at(0.25)
        val0 = curve.value_at(0.25)
        self.assertLess(low0, val0)
        self.assertGreater(high0, val0)

        low4, high4 = curve.band_at(4.25)
        self.assertGreater(high4 - low4, (high0 - low0) + 1.5)

    def test_band_uses_provider_percentiles_when_present(self):
        import datetime as dt
        daily = make_daily([(0, 6), (0, 3), (-3, 0)])
        for i, d in enumerate(daily):
            d['date'] = dt.date(2026, 12, 17) + dt.timedelta(days=i)
        hourly = [
            {'dt': dt.datetime(2026, 12, 17, 12, tzinfo=dt.timezone.utc), 'temp': 4.0, 'temp_p10': 2.5, 'temp_p90': 5.5},
            {'dt': dt.datetime(2026, 12, 18, 12, tzinfo=dt.timezone.utc), 'temp': 2.0, 'temp_p10': -1.0, 'temp_p90': 5.0},
        ]
        curve = TemperatureCurve(daily, hourly, band_mode='provider')
        self.assertTrue(curve.has_provider_uncertainty)
        lo, hi = curve.band_at(0.5)
        self.assertAlmostEqual(lo, 2.5)
        self.assertAlmostEqual(hi, 5.5)

    def test_provider_only_band_mode_omits_band_when_percentiles_missing(self):
        curve = TemperatureCurve(make_daily(), band_mode='provider')
        self.assertFalse(curve.has_provider_uncertainty)
        self.assertIsNone(curve.band_at(1.0))

    def test_band_without_data(self):
        self.assertIsNone(TemperatureCurve([{'temp_min': None, 'temp_max': None}]).band_at(0.5))


class TestMainGraphScaling(unittest.TestCase):
    def make(self, strip=None, series=None):
        cfg = {'daily_forecast_strip': strip or {}}
        if series is not None:
            cfg['graph_24h_forecast_config'] = {'series': series}
        fonts = {'heading': ImageFont.load_default(), 'small': ImageFont.load_default()}
        canvas = Image.new("RGB", (600, 448), "white")
        return DailyStripRenderer(canvas, ImageDraw.Draw(canvas), cfg, fonts, PROJECT_ROOT, 'openweathermap',
                                  icon_cache_path=tempfile.mkdtemp())

    RAIN_SERIES = [{'parameter': 'rain', 'scale_type': 'manual_range', 'y_axis_min': 0.01, 'y_axis_max': 10}]

    def test_rain_ceiling_decoupled_from_hourly_graph_rate(self):
        # Main graph rain axis is in mm/h (e.g. 2 mm/h); multi-day strip uses its own daily mm scale (12 mm/day default).
        series = [{**self.RAIN_SERIES[0], 'y_axis_max': 2}]
        self.assertEqual(self.make(series=series)._rain_ceiling(), 12.0)

    def test_rain_ceiling_override_and_fallback(self):
        self.assertEqual(self.make({'rain_full_scale_mm': 4}, self.RAIN_SERIES)._rain_ceiling(), 4.0)
        self.assertEqual(self.make()._rain_ceiling(), 12.0)
        auto = [{'parameter': 'rain', 'scale_type': 'auto_padded'}]
        self.assertEqual(self.make(series=auto)._rain_ceiling(), 12.0)

    def test_wind_range_follows_main_graph(self):
        series = [{'parameter': 'wind_speed', 'scale_type': 'manual_range', 'y_axis_min': 0, 'y_axis_max': 12}]
        self.assertEqual(self.make(series=series)._main_graph_range('wind_speed', 0, 25), (0.0, 12.0))
        self.assertEqual(self.make()._main_graph_range('wind_speed', 0, 25), (0, 25))

    def test_rain_bar_height_is_proportional_and_confined_to_bottom_zone(self):
        def bar_height(ceiling):
            r = self.make({'rain_full_scale_mm': ceiling, 'show_grid': False, 'show_band': False,
                           'show_wind': False, 'show_rain_labels': False, 'rain_alpha': 1.0, 'auto_contrast': False,
                           'colors': {'rain': '#010203', 'separator': '#404040'}})
            r.render(make_daily([(1, 2)] * 5, [5, 0, 0, 0, 0]), 5, 260, 590, 180)
            col = [r.canvas.getpixel((5 + 59, y)) for y in range(260, 440)]
            return col.count((1, 2, 3))
        full, half = bar_height(5), bar_height(10)
        self.assertGreater(full, 20)
        self.assertLess(full, 45)  # never covers the entire temperature plot
        self.assertAlmostEqual(half / full, 0.5, delta=0.08)


class TestHelpers(unittest.TestCase):
    def test_parse_color_variants(self):
        self.assertEqual(parse_color('#ff0000'), (255, 0, 0))
        self.assertEqual(parse_color('white'), (255, 255, 255))
        self.assertEqual(parse_color([1, 2, 3]), (1, 2, 3))
        self.assertEqual(parse_color('not-a-colour', '#000000'), (0, 0, 0))

    def test_nice_step(self):
        self.assertEqual(nice_step(10), 5)
        self.assertEqual(nice_step(40), 10)
        self.assertEqual(nice_step(0), 1.0)


class TestStripRenderer(unittest.TestCase):
    def setUp(self):
        self.fonts = {'heading': ImageFont.load_default(), 'small': ImageFont.load_default()}
        self.canvas = Image.new("RGB", (600, 448), "white")
        self.draw = ImageDraw.Draw(self.canvas)

    def renderer(self, cfg=None):
        return DailyStripRenderer(self.canvas, self.draw, {'daily_forecast_strip': cfg or {}},
                                  self.fonts, PROJECT_ROOT, 'openweathermap',
                                  icon_cache_path=tempfile.mkdtemp())

    def test_alternating_panel_backgrounds(self):
        r = self.renderer()
        r.render(make_daily(), 5, 260, 590, 180)
        col_w = 590 / 5
        # top-left corner of each panel (below the day name, away from text) holds the panel colour
        odd = self.canvas.getpixel((int(5 + 3), 262))
        even = self.canvas.getpixel((int(5 + col_w + 5), 262))
        self.assertEqual(odd, parse_color(DEFAULT_STRIP_COLORS['bg_odd']))
        self.assertEqual(even, parse_color(DEFAULT_STRIP_COLORS['bg_even']))

    def test_custom_colors_are_used(self):
        r = self.renderer({'colors': {'bg_odd': '#ff0000', 'bg_even': '#00ff00'}})
        r.render(make_daily(), 5, 260, 590, 180)
        self.assertEqual(self.canvas.getpixel((8, 262)), (255, 0, 0))
        self.assertEqual(self.canvas.getpixel((5 + int(590 / 5) + 5, 262)), (0, 255, 0))

    def test_graph_uses_both_line_colors_when_crossing_zero(self):
        r = self.renderer({'colors': {'line_positive': '#00ff00', 'line_negative': '#0000ff'},
                           'show_grid': False, 'show_rain': False})
        r.render(make_daily(), 5, 260, 590, 180)
        pixels = set(self.canvas.getdata())
        self.assertIn((0, 255, 0), pixels)
        self.assertIn((0, 0, 255), pixels)

    def test_band_drawn_and_toggleable(self):
        cfg = {'colors': {'band': '#010203'}, 'band_alpha': 1.0, 'show_grid': False, 'show_rain': False,
               'show_graph': True}
        self.renderer(cfg).render(make_daily(), 5, 260, 590, 180)
        self.assertIn((1, 2, 3), set(self.canvas.getdata()))

        self.canvas = Image.new("RGB", (600, 448), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        self.renderer({**cfg, 'show_band': False}).render(make_daily(), 5, 260, 590, 180)
        self.assertNotIn((1, 2, 3), set(self.canvas.getdata()))

    def test_wind_off_by_default_and_toggleable(self):
        daily = make_daily()
        for i, d in enumerate(daily):
            d['wind_speed'], d['wind_gust'] = 4.0 + i, 8.0 + i
        base_cfg = {'colors': {'wind': '#040506'}, 'show_grid': False, 'show_rain': False, 'show_band': False}
        # Wind is off by default so it does not clutter the uncertainty band
        self.renderer(base_cfg).render(daily, 5, 260, 590, 180)
        self.assertNotIn((4, 5, 6), set(self.canvas.getdata()))

        self.canvas = Image.new("RGB", (600, 448), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        self.renderer({**base_cfg, 'show_wind': True}).render(daily, 5, 260, 590, 180)
        self.assertIn((4, 5, 6), set(self.canvas.getdata()))

    def test_wind_without_data_or_gusts(self):
        daily = make_daily()
        self.renderer().render(daily, 5, 260, 590, 180)  # no wind keys at all
        for d in daily:
            d['wind_speed'] = 3.0
        self.renderer().render(daily, 5, 260, 590, 180)  # speed only, no gusts

    def test_rain_labels_drawn_below_bars_and_toggleable(self):
        cfg = {'colors': {'rain': '#010203', 'separator': '#404040'}, 'rain_alpha': 1.0, 'auto_contrast': False,
               'show_grid': False, 'show_wind': False, 'show_band': False, 'show_rain_labels': True}
        self.renderer(cfg).render(make_daily(), 5, 260, 590, 180)
        # label row = bottom 12px of the strip minus the 4px margin; day 5 has rain, day 1 has none
        def label_pixels(col_x):
            return sum(1 for yy in range(260 + 180 - 4 - 14, 260 + 180 - 4)
                       for xx in range(col_x - 25, col_x + 25) if self.canvas.getpixel((xx, yy)) == (1, 2, 3))
        col5 = int(5 + 590 * 0.9)
        self.assertGreater(label_pixels(col5), 0)
        self.assertEqual(label_pixels(int(5 + 590 * 0.1)), 0)

        self.canvas = Image.new("RGB", (600, 448), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        self.renderer({**cfg, 'show_rain_labels': False}).render(make_daily(), 5, 260, 590, 180)
        # without the label row the bar reaches the very bottom of the graph area
        self.assertEqual(self.canvas.getpixel((col5, 260 + 180 - 5)), (1, 2, 3))

    def test_graph_can_be_disabled(self):
        r = self.renderer({'show_graph': False, 'colors': {'line_positive': '#00ff00'}})
        r.render(make_daily(), 5, 260, 590, 180)
        self.assertNotIn((0, 255, 0), set(self.canvas.getdata()))

    def test_rain_bars_toggle(self):
        rain_color = (1, 2, 3)
        with_rain = self.renderer({'colors': {'rain': '#010203'}, 'rain_alpha': 1.0, 'show_grid': False})
        with_rain.render(make_daily(), 5, 260, 590, 180)
        self.assertIn(rain_color, set(self.canvas.getdata()))

        self.canvas = Image.new("RGB", (600, 448), "white")
        self.draw = ImageDraw.Draw(self.canvas)
        no_rain = self.renderer({'colors': {'rain': '#010203'}, 'rain_alpha': 1.0, 'show_rain': False})
        no_rain.render(make_daily(), 5, 260, 590, 180)
        self.assertNotIn(rain_color, set(self.canvas.getdata()))

    def test_handles_missing_data_and_fewer_days(self):
        r = self.renderer()
        r.render([], 5, 260, 590, 180)
        r.render(make_daily([(None, None)] * 3), 5, 260, 590, 180)
        r.render(make_daily([(1, 2)]), 5, 260, 590, 180)

    def test_all_above_zero_range(self):
        r = self.renderer()
        r.render(make_daily([(10, 20)] * 5), 5, 260, 590, 180)


class TestRendererReadability(unittest.TestCase):
    def renderer(self, cfg):
        fonts = {'heading': ImageFont.load_default(), 'small': ImageFont.load_default()}
        canvas = Image.new("RGB", (800, 480), "white")
        return DailyStripRenderer(canvas, ImageDraw.Draw(canvas), {'daily_forecast_strip': cfg}, fonts,
                                  PROJECT_ROOT, 'openweathermap', icon_cache_path=tempfile.mkdtemp())

    LIGHT = {'bg_odd': '#f2f2f2', 'bg_even': '#ffffff'}

    def test_default_light_panels_get_dark_text_and_grid(self):
        from daily_strip_colors import contrast_ratio
        r = self.renderer({'colors': self.LIGHT})
        for bg in (r.colors['bg_odd'], r.colors['bg_even']):
            self.assertGreaterEqual(contrast_ratio(r.colors['text'], bg), 4.5)
            self.assertGreaterEqual(contrast_ratio(r.colors['grid'], bg), 3.0)

    def test_auto_contrast_can_be_disabled(self):
        r = self.renderer({'colors': {**self.LIGHT, 'text': '#ffffff'}, 'auto_contrast': False})
        self.assertEqual(r.colors['text'], (255, 255, 255))

    def test_subdaily_6h_rain_buckets_and_configurable_days(self):
        import datetime as dt
        from daily_strip_curve import hourly_to_rain_buckets
        start = dt.date(2026, 12, 17)
        daily = [{'day_name': f'D{i}', 'date': start + dt.timedelta(days=i), 'temp_min': 0, 'temp_max': 5,
                  'rain': 3.0, 'weather_icon': 'na'} for i in range(8)]
        hourly = [
            {'dt': dt.datetime(2026, 12, 17, 1, tzinfo=dt.timezone.utc), 'temp': 2.0, 'rain': 1.5},
            {'dt': dt.datetime(2026, 12, 17, 2, tzinfo=dt.timezone.utc), 'temp': 2.0, 'rain': 0.5},
            {'dt': dt.datetime(2026, 12, 17, 14, tzinfo=dt.timezone.utc), 'temp': 4.0, 'rain': 2.0},
        ]
        buckets = hourly_to_rain_buckets(daily[:2], hourly, buckets_per_day=4)
        self.assertIsNotNone(buckets[0])
        self.assertGreater(buckets[0][0], 0.5)
        self.assertGreater(buckets[0][2], 0.5)
        self.assertEqual(buckets[0][1], 0.0)
        self.assertIsNone(buckets[1])

        # Default days=7 slices an 8-day list down to 7 columns; days=6 slices to 6 columns
        r6 = self.renderer({'days': 6, 'colors': {'bg_odd': '#ff0000', 'bg_even': '#00ff00', 'separator': '#000000'}})
        r6.render(daily, 0, 260, 600, 180, hourly=hourly)
        self.assertEqual(r6.canvas.getpixel((50, 265)), (255, 0, 0))   # col 0 (0..100)
        self.assertEqual(r6.canvas.getpixel((150, 265)), (0, 255, 0))  # col 1 (100..200)

    def test_neutral_greys_do_not_pick_up_rainbow_dither_confetti(self):
        from display_drivers import SpectraE6Driver
        driver = SpectraE6Driver(800, 480)
        canvas = Image.new("RGB", (200, 100), "#f2f2f2")
        draw = ImageDraw.Draw(canvas)
        # Bright orange/yellow sun right above neutral light-grey panel area
        draw.ellipse([80, 10, 120, 40], fill=(255, 160, 0))
        dithered = driver.dither(canvas, "floyd_steinberg", saturation_boost=1.5).convert("RGB")
        # Pixels in the neutral grey region well below the sun must contain ONLY Black or White
        below_colors = {dithered.getpixel((x, y)) for y in range(50, 95) for x in range(60, 140)}
        self.assertTrue(below_colors <= {(0, 0, 0), (255, 255, 255)}, f"Unexpected chromatic bleed: {below_colors}")

    def test_band_visible_on_light_panels(self):
        r = self.renderer({'colors': {**self.LIGHT, 'band': '#f4f4f4'}})
        r.render(make_daily(), 5, 270, 790, 205)
        self.assertNotEqual(r.canvas.getpixel((5 + 20, 270 + 100 + 30)), (255, 255, 255))

    def test_hourly_data_changes_the_curve(self):
        import datetime as dt
        daily = make_daily()
        for i, d in enumerate(daily):
            d['date'] = dt.date(2026, 12, 11) + dt.timedelta(days=i)
        hourly = [{'dt': dt.datetime(2026, 12, 11, h, tzinfo=dt.timezone.utc), 'temp': 20.0} for h in range(24)]
        cfg = {'show_grid': False, 'show_band': False, 'show_rain': False, 'show_wind': False,
               'colors': {'line_positive': '#00ff00'}}
        with_h = self.renderer(cfg); with_h.render(daily, 5, 270, 790, 205, hourly=hourly)
        without = self.renderer(cfg); without.render(daily, 5, 270, 790, 205)
        self.assertNotEqual(list(with_h.canvas.getdata()), list(without.canvas.getdata()))
        off = self.renderer({**cfg, 'use_hourly_data': False}); off.render(daily, 5, 270, 790, 205, hourly=hourly)
        self.assertEqual(list(off.canvas.getdata()), list(without.canvas.getdata()))


class TestStyleSwitch(unittest.TestCase):
    """generate_weather_image picks the strip renderer only when configured."""

    def _run(self, style):
        from weather_provider_base import DailyDataPoint, HourlyDataPoint
        from weather_data_parser import WeatherData
        import time
        now = int(time.time())
        daily = [DailyDataPoint(dt=now + i * 86400, temp_min=-3.0 + i, temp_max=4.0 + i, rain=1.0,
                                wind_speed=3.0, uvi=1.0, weather_icon='01d') for i in range(5)]
        hourly = [HourlyDataPoint(dt=now + i * 3600, temp=1.0 + i * 0.1) for i in range(48)]
        current = {'dt': now, 'temp': 1.0, 'weather': [{'icon': '01d'}]}
        wd = WeatherData(current, hourly, daily, 'C')
        cfg = {'display_width': 600, 'display_height': 448}
        if style:
            cfg['daily_forecast_style'] = style
            cfg['daily_forecast_strip'] = {'colors': {'bg_odd': '#ff0000', 'bg_even': '#00ff00'}}
        img = image_generator.generate_weather_image(wd, None, cfg, PROJECT_ROOT,
                                                     icon_cache_path=tempfile.mkdtemp())
        return img

    def test_strip_style(self):
        img = self._run('strip')
        self.assertEqual(img.size, (600, 448))
        self.assertEqual(img.getpixel((8, int(448 * 0.56) + 2)), (255, 0, 0))

    def test_default_style_is_classic(self):
        img = self._run(None)
        self.assertNotEqual(img.getpixel((8, int(448 * 0.56) + 2)), (255, 0, 0))


if __name__ == '__main__':
    unittest.main()
