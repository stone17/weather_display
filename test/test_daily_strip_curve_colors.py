import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from daily_strip_colors import adapt_color, contrast_ratio, mix, parse_color
from daily_strip_curve import TemperatureCurve, hourly_to_points, interpolate_linear

START = date(2026, 12, 11)
TZ = timezone(timedelta(hours=1))


def make_daily(days=5, lo=-4, hi=4):
    return [{'date': START + timedelta(days=i), 'temp_min': lo, 'temp_max': hi} for i in range(days)]


def make_hourly(start_hour_offset, count, temp_fn):
    base = datetime(START.year, START.month, START.day, tzinfo=TZ) + timedelta(hours=start_hour_offset)
    return [{'dt': base + timedelta(hours=i), 'temp': temp_fn(i)} for i in range(count)]


class TestHourlyCurve(unittest.TestCase):
    def test_hourly_points_positions(self):
        pts = hourly_to_points(make_daily(), make_hourly(18, 4, lambda i: float(i)))
        self.assertAlmostEqual(pts[0][0], 18 / 24)
        self.assertAlmostEqual(pts[2][0], 20 / 24)
        self.assertEqual([t for _, t in pts], [0.0, 1.0, 2.0, 3.0])

    def test_hourly_outside_shown_days_or_missing_values_dropped(self):
        hourly = make_hourly(0, 24 * 7, lambda i: 1.0) + [{'dt': None, 'temp': 1.0}, {'dt': datetime(2026, 12, 11, tzinfo=TZ), 'temp': None}]
        self.assertEqual(len(hourly_to_points(make_daily(5), hourly)), 24 * 5)

    def test_no_hourly_without_daily_date(self):
        daily = make_daily()
        daily[0]['date'] = None
        self.assertEqual(hourly_to_points(daily, make_hourly(0, 5, lambda i: 1.0)), [])

    def test_curve_follows_real_hourly_values(self):
        hourly = make_hourly(0, 48, lambda i: 10.0 + i)  # 10 .. 57, linear ramp (unrealistic on purpose)
        curve = TemperatureCurve(make_daily(), hourly)
        self.assertAlmostEqual(curve.value_at(6 / 24), 16.0)
        self.assertAlmostEqual(curve.value_at(30.5 / 24), 40.5)  # linear, no cosine wobble between hours

    def test_curve_continues_with_daily_extremes_after_hourly(self):
        hourly = make_hourly(0, 48, lambda i: 0.0)
        curve = TemperatureCurve(make_daily(lo=-4, hi=4), hourly)
        end = curve.hourly_points[-1][0]
        self.assertAlmostEqual(curve.value_at(end), 0.0)
        self.assertAlmostEqual(curve.value_at(3 + 0.625), 4.0)   # day 4 maximum
        self.assertAlmostEqual(curve.value_at(4 + 0.25), -4.0)   # day 5 minimum
        self.assertGreater(curve.value_at(end + 0.05) + 1e-9, -4.0)

    def test_hours_already_passed_use_daily_extremes_instead_of_a_flat_line(self):
        hourly = make_hourly(17, 48, lambda i: 0.0)  # hourly data starts at 17:00
        curve = TemperatureCurve(make_daily(lo=-4, hi=4), hourly)
        self.assertAlmostEqual(curve.value_at(0.25), -4.0)   # today's minimum (06:00) is kept
        self.assertAlmostEqual(curve.value_at(0.625), 4.0)   # and today's maximum (15:00)
        self.assertAlmostEqual(curve.value_at(17 / 24), 0.0)  # joins the real data without a jump

    def test_synthetic_curve_without_hourly_is_unchanged(self):
        curve = TemperatureCurve(make_daily())
        self.assertEqual(curve.hourly_points, [])
        self.assertAlmostEqual(curve.value_at(0.25), -4.0)
        self.assertAlmostEqual(curve.value_at(0.625), 4.0)

    def test_band_still_contains_curve_with_hourly(self):
        curve = TemperatureCurve(make_daily(lo=-1, hi=1), make_hourly(0, 48, lambda i: 5.0))
        for pos, temp in curve.sample(30):
            low, high = curve.band_at(pos)
            self.assertLessEqual(low, temp + 1e-9)
            self.assertGreaterEqual(high, temp - 1e-9)

    def test_values_include_hourly_extremes(self):
        curve = TemperatureCurve(make_daily(lo=-1, hi=1), make_hourly(0, 48, lambda i: 9.0))
        self.assertIn(9.0, curve.values)

    def test_interpolate_linear(self):
        pts = [(0, 0.0), (2, 10.0)]
        self.assertEqual(interpolate_linear(pts, 1), 5.0)
        self.assertEqual(interpolate_linear(pts, -1), 0.0)
        self.assertEqual(interpolate_linear(pts, 3), 10.0)


class TestContrast(unittest.TestCase):
    LIGHT = [(240, 240, 240), (255, 255, 255)]
    DARK = [(30, 40, 70), (50, 60, 90)]

    def test_contrast_ratio_extremes(self):
        self.assertAlmostEqual(contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0, places=1)
        self.assertAlmostEqual(contrast_ratio((10, 10, 10), (10, 10, 10)), 1.0)

    def test_good_colour_is_kept(self):
        self.assertEqual(adapt_color((0, 0, 0), self.LIGHT, 4.5), (0, 0, 0))

    def test_white_text_on_light_panels_becomes_dark(self):
        adapted = adapt_color((255, 255, 255), self.LIGHT, 4.5)
        for bg in self.LIGHT:
            self.assertGreaterEqual(contrast_ratio(adapted, bg), 4.5)
        self.assertLess(sum(adapted), 450)

    def test_faint_grid_on_light_panels_darkened_but_still_tinted(self):
        grid = parse_color('#6b7690')
        adapted = adapt_color(grid, self.LIGHT, 3.0)
        for bg in self.LIGHT:
            self.assertGreaterEqual(contrast_ratio(adapted, bg), 3.0)

    def test_dark_panels_lighten_dark_colours(self):
        adapted = adapt_color((20, 20, 20), self.DARK, 3.0)
        for bg in self.DARK:
            self.assertGreaterEqual(contrast_ratio(adapted, bg), 3.0)
        self.assertGreater(sum(adapted), 300)

    def test_translucent_band_accounts_for_alpha(self):
        band = (240, 240, 240)  # nearly invisible on light panels
        adapted = adapt_color(band, self.LIGHT, 1.35, alpha=0.35)
        for bg in self.LIGHT:
            self.assertGreaterEqual(contrast_ratio(mix(bg, adapted, 0.35), bg), 1.35)



class TestParserDailyDate(unittest.TestCase):
    def test_daily_entries_carry_calendar_date(self):
        from weather_provider_base import DailyDataPoint
        from weather_data_parser import WeatherData
        midnight_utc = int(datetime(2026, 12, 11, tzinfo=timezone.utc).timestamp())
        daily = [DailyDataPoint(dt=midnight_utc + i * 86400, temp_min=0, temp_max=1, weather_icon='01d')
                 for i in range(3)]
        wd = WeatherData({'dt': midnight_utc, 'temp': 1.0, 'weather': [{'icon': '01d'}]}, [], daily, 'C')
        self.assertEqual([d['date'] for d in wd.daily], [date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)])


if __name__ == '__main__':
    unittest.main()
