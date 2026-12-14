import os
import sys
import unittest
from PIL import ImageFont

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from weather_provider_base import DailyDataPoint
from weather_data_parser import WeatherData
from image_generator import WeatherImageRenderer

class TestDailyForecastRendering(unittest.TestCase):
    def setUp(self):
        self.fonts = {
            'heading': ImageFont.load_default(),
            'body': ImageFont.load_default(),
            'small': ImageFont.load_default()
        }
        self.colors = {
            'text': (0, 0, 0),
            'blue': (0, 0, 200),
            'green': (0, 180, 0),
            'orange': (255, 140, 0),
            'purple': (128, 0, 128)
        }
        self.daily_pts = [
            DailyDataPoint(
                dt=1700000000 + i * 86400,
                temp_min=5.0 + i,
                temp_max=15.0 + i,
                rain=0.5 * i,
                wind_speed=3.0 + i,
                uvi=2.0 + i,
                weather_icon="01d",
                weather_icon_day="01d",
                weather_icon_night="01n"
            ) for i in range(5)
        ]
        current_pt = {'dt': 1700000000, 'temp': 12.0, 'weather': [{'icon': '01d'}]}
        self.parsed = WeatherData(current_pt, [], self.daily_pts, temp_unit_pref='C')
        self.icon_cache = os.path.join(PROJECT_ROOT, "cache", "icon_cache")
        os.makedirs(self.icon_cache, exist_ok=True)

    def _render(self, config):
        renderer = WeatherImageRenderer(800, 480, config, PROJECT_ROOT, icon_cache_path=self.icon_cache,
                                        color_palette=self.colors | {'bg': (255, 255, 255)}, fonts=self.fonts)
        renderer.display_icons = 'open-meteo'
        renderer.draw_daily_classic(self.parsed.daily, 'C')
        return renderer.canvas

    def test_rendering_single_and_dual_icon_modes(self):
        details = ['temp', 'rain', 'wind', 'uvi']
        canvas_standard = self._render({'daily_forecast_day_night': False, 'daily_forecast_display_details': details})
        canvas_dn = self._render({'daily_forecast_day_night': True, 'daily_forecast_display_details': details})
        self.assertEqual(canvas_standard.size, (800, 480))
        self.assertEqual(canvas_dn.size, (800, 480))

    def test_daily_aqi_line_is_drawn(self):
        """Regression: the daily 'AQI' checkbox (aqi_pm25) used to have no renderer branch."""
        for day in self.parsed.daily:
            day['aqi_pm25_avg'] = 42
        aqi_color = (128, 0, 128)
        cfg = {'daily_forecast_display_details': ['aqi_pm25'], 'daily_forecast_colors': {'aqi': aqi_color}}
        with_aqi = self._render(cfg)
        without = self._render({'daily_forecast_display_details': []})

        def purple_pixels(img):  # anti-aliased text: match the hue, not the exact colour
            return sum(1 for r, g, b in img.convert("RGB").getdata() if abs(r - b) < 8 and r - g > 60)
        self.assertGreater(purple_pixels(with_aqi), 20)
        self.assertEqual(purple_pixels(without), 0)


if __name__ == '__main__':
    unittest.main()
