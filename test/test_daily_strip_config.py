import os
import sys
import tempfile
import unittest

import yaml
from jinja2 import Environment, FileSystemLoader

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from config_manager import ConfigManager
from daily_strip_defaults import DEFAULT_STRIP_COLORS, DEFAULT_STRIP_CONFIG


class TestStripConfigPersistence(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.base = os.path.join(self.dir, "config.yaml")
        with open(self.base, "w") as f:
            yaml.dump({"display_width": 600}, f)
        self.cfg = ConfigManager(self.base)

    def saved(self):
        with open(os.path.join(self.dir, "config.local.yaml")) as f:
            return yaml.safe_load(f)

    def test_strip_form_is_saved_as_nested_config(self):
        self.cfg.update_from_form({
            "daily_forecast_style": "strip",
            "strip_form_present": "1",
            "strip_color_bg_odd": "#112233",
            "strip_color_rain": "#445566",
            "strip_show_graph": "true",
            "strip_show_rain": "true",
            "strip_line_width": "2.5",
            "strip_band_alpha": "0.5",
            "strip_show_band": "true",
            "strip_color_band": "#778899",
            "strip_icon_size": "48",
        })
        data = self.saved()
        self.assertEqual(data["daily_forecast_style"], "strip")
        strip = data["daily_forecast_strip"]
        self.assertEqual(strip["colors"]["bg_odd"], "#112233")
        self.assertEqual(strip["colors"]["rain"], "#445566")
        self.assertTrue(strip["show_graph"])
        self.assertFalse(strip["show_grid"])  # unchecked checkbox => absent => off
        self.assertEqual(strip["line_width"], 2.5)
        self.assertEqual(strip["band_alpha"], 0.5)
        self.assertTrue(strip["show_band"])
        self.assertEqual(strip["colors"]["band"], "#778899")
        self.assertEqual(strip["icon_size"], 48)
        self.assertFalse([k for k in data if k.startswith("strip_")])

    def test_settings_untouched_when_form_has_no_strip_section(self):
        self.cfg.update_from_form({"strip_form_present": "1", "strip_color_text": "#abcdef"})
        self.cfg.update_from_form({"daily_forecast_style": "classic"})
        self.assertEqual(self.saved()["daily_forecast_strip"]["colors"]["text"], "#abcdef")

    def test_blank_rain_max_follows_main_graph(self):
        self.cfg.update_from_form({"strip_form_present": "1", "strip_rain_full_scale_mm": "5"})
        self.assertEqual(self.saved()["daily_forecast_strip"]["rain_full_scale_mm"], 5.0)
        self.cfg.update_from_form({"strip_form_present": "1", "strip_rain_full_scale_mm": "",
                                   "strip_show_wind": "true", "strip_wind_line_width": "2"})
        strip = self.saved()["daily_forecast_strip"]
        self.assertNotIn("rain_full_scale_mm", strip)
        self.assertTrue(strip["show_wind"])
        self.assertFalse(strip["show_rain_labels"])
        self.assertEqual(strip["wind_line_width"], 2.0)

    def test_invalid_number_is_ignored(self):
        self.cfg.update_from_form({"strip_form_present": "1", "strip_line_width": "abc"})
        self.assertNotIn("line_width", self.saved()["daily_forecast_strip"])


class TestWeatherTabTemplate(unittest.TestCase):
    def render(self, config):
        env = Environment(loader=FileSystemLoader(os.path.join(PROJECT_ROOT, "app", "templates")))
        return env.get_template("partials/tab_weather.html").render(
            config=config, providers=["smhi"], strip_defaults=DEFAULT_STRIP_CONFIG)

    def test_defaults_rendered_for_every_color(self):
        html = self.render({})
        for name, value in DEFAULT_STRIP_COLORS.items():
            self.assertIn(f'name="strip_color_{name}" value="{value}"', html)
        self.assertIn('<option value="classic" selected>', html)

    def test_saved_values_rendered(self):
        html = self.render({"daily_forecast_style": "strip",
                            "daily_forecast_strip": {"colors": {"bg_odd": "#123456"}, "show_rain": False}})
        self.assertIn('<option value="strip" selected>', html)
        self.assertIn('name="strip_color_bg_odd" value="#123456"', html)
        self.assertNotIn('id="strip_show_rain" checked', html.replace('\n', ' ').replace('  ', ' '))


if __name__ == "__main__":
    unittest.main()
