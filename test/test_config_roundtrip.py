"""Regression tests: the settings form must round-trip config.yaml without losing or leaking values."""
import os
import unittest

import yaml
from fastapi.testclient import TestClient

from helpers import PROJECT_ROOT, extract_form, make_project, read_local

from app.main import create_app
from config_manager import ConfigManager

FORM_SECTIONS = ["general_form_present", "hardware_form_present", "photo_form_present",
                 "weather_form_present", "strip_form_present", "graph_form_present"]


def base_config():
    with open(os.path.join(PROJECT_ROOT, "config", "config.yaml")) as f:
        return yaml.safe_load(f)


class UiRoundTrip(unittest.TestCase):
    """Render the real page, post exactly what a browser would send, compare the saved YAML."""

    def setUp(self):
        self.root = make_project(local_config={"weather_provider": "owm", "openweathermap_api_key": "abc123secret"})
        self.client = TestClient(create_app({"project_root": self.root, "config": os.path.join(self.root, "config", "config.yaml")}))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def page_form(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        return extract_form(response.text)

    def post(self, form):
        response = self.client.post("/api/settings", data=form)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_form_contains_every_section_marker(self):
        form = self.page_form()
        for marker in FORM_SECTIONS:
            self.assertIn(marker, form)

    def test_unchanged_form_preserves_config(self):
        result = self.post(self.page_form())
        self.assertEqual(result["warnings"], [])
        saved = read_local(self.root)
        graph = saved["graph_24h_forecast_config"]

        self.assertEqual(saved["weather_provider"], "openweathermap")  # legacy 'owm' alias normalised, not reset to smhi
        self.assertEqual(saved["openweathermap_api_key"], "abc123secret")
        self.assertEqual(graph["x_axis_tick_font_weight"], "bold")
        self.assertEqual(graph["y_axis_tick_font_weight"], "bold")
        self.assertEqual(graph["y_axis_label_font_weight"], "bold")
        temp = next(s for s in graph["series"] if s.get("parameter") == "temp")
        self.assertEqual(temp["axis_label"], "Temp. (C)")
        self.assertEqual(temp["data_occupancy_factor"], 0.8)
        self.assertEqual(temp["color_negative"].lower(), "#1e90ff")

        gust = next(s for s in graph["series"] if s.get("parameter") == "wind_gust")
        self.assertEqual(gust["line_style"], "dashed")
        self.assertEqual(gust.get("plot_type", "line"), "line")
        bands = [s for s in graph["series"] if s.get("plot_type") == "fill_between_two_series"]
        self.assertEqual(len(bands), 1)
        self.assertEqual(bands[0]["series1_param_name"], "wind_speed")
        self.assertEqual(bands[0]["alpha"], 0.4)

        self.assertEqual([s.get("parameter") for s in graph["series"] if s.get("parameter")],
                         ["temp", "wind_speed", "wind_gust", "rain"])
        self.assertFalse(graph["legend"]["standard_legend"]["enabled"])
        self.assertTrue(graph["legend"]["standard_legend"]["frame_on"])
        self.assertEqual(graph["wind_arrows"]["edge_color"], "black")

        leaked = [k for k in saved if k.startswith(("series_", "strip_", "supp_", "std_leg", "peak_leg", "wa_", "dn_"))
                  or k.endswith("_form_present") or k in ("city_name", "graph_series", "y_axis_tick_bins", "hardware")]
        self.assertEqual(leaked, [])

    def test_saving_twice_is_idempotent(self):
        self.post(self.page_form())
        first = read_local(self.root)
        self.post(self.page_form())
        self.assertEqual(read_local(self.root), first)

    def test_standard_legend_checkboxes_persist(self):
        form = self.page_form()
        form["std_leg_enabled"] = "true"
        form.pop("std_leg_frame", None)
        self.post(form)
        legend = read_local(self.root)["graph_24h_forecast_config"]["legend"]["standard_legend"]
        self.assertTrue(legend["enabled"])
        self.assertFalse(legend["frame_on"])

    def test_hidden_axis_keeps_axis_label(self):
        form = self.page_form()
        form["series_temp_axis"] = "right_hidden"
        self.post(form)
        temp = next(s for s in read_local(self.root)["graph_24h_forecast_config"]["series"] if s.get("parameter") == "temp")
        self.assertFalse(temp["show_y_axis_tick_labels"])
        self.assertEqual(temp["axis_label"], "Temp. (C)")

    def test_unhiding_an_axis_shows_ticks_again(self):
        """wind_speed ships with both tick flags off; choosing a visible axis must turn both on."""
        form = self.page_form()
        self.assertEqual(form["series_wind_speed_axis"], "left_hidden")
        form["series_wind_speed_axis"] = "left"
        self.post(form)
        wind = next(s for s in read_local(self.root)["graph_24h_forecast_config"]["series"] if s.get("parameter") == "wind_speed")
        self.assertTrue(wind["show_y_axis_ticks"])
        self.assertTrue(wind["show_y_axis_tick_labels"])
        self.assertEqual(self.page_form()["series_wind_speed_axis"], "left")

    def test_dashdot_line_style_is_accepted(self):
        form = self.page_form()
        form["series_temp_style"] = "dashdot"
        self.assertEqual(self.post(form)["warnings"], [])
        temp = next(s for s in read_local(self.root)["graph_24h_forecast_config"]["series"] if s.get("parameter") == "temp")
        self.assertEqual(temp["line_style"], "dashdot")

    def test_wind_band_can_be_removed_and_restored(self):
        form = self.page_form()
        form["series_wind_gust_fill"] = "none"
        self.post(form)
        series = read_local(self.root)["graph_24h_forecast_config"]["series"]
        self.assertFalse([s for s in series if s.get("plot_type") == "fill_between_two_series"])
        form = self.page_form()
        self.assertEqual(form["series_wind_gust_fill"], "none")
        form["series_wind_gust_fill"] = "fill_from_wind"
        form["series_wind_gust_band_color"] = "#123456"
        self.post(form)
        bands = [s for s in read_local(self.root)["graph_24h_forecast_config"]["series"] if s.get("plot_type") == "fill_between_two_series"]
        self.assertEqual(len(bands), 1)
        self.assertEqual(bands[0]["color"], "#123456")

    def test_new_series_is_added_with_defaults(self):
        form = self.page_form()
        form["series_pressure_enabled"] = "true"
        self.post(form)
        series = read_local(self.root)["graph_24h_forecast_config"]["series"]
        pressure = next(s for s in series if s.get("parameter") == "pressure")
        self.assertEqual(pressure["axis"], "right")
        self.assertEqual(pressure["color"].lower(), "#800080")

    def test_icon_packs_and_generic_size_are_editable(self):
        form = self.page_form()
        form.update({"icon_provider_display": "google", "icon_provider_graph": "openweathermap",
                     "hardware_profile": "generic", "display_width": "640", "display_height": "384"})
        self.post(form)
        saved = read_local(self.root)
        self.assertEqual((saved["icon_provider_display"], saved["icon_provider_graph"]), ("google", "openweathermap"))
        self.assertEqual((saved["display_width"], saved["display_height"]), (640, 384))
        form = self.page_form()
        form["hardware_profile"] = "spectra_e6"
        self.post(form)
        saved = read_local(self.root)
        self.assertEqual((saved["display_width"], saved["display_height"]), (800, 480))

    def test_invalid_values_are_reported_and_ignored(self):
        form = self.page_form()
        form.update({"latitude": "123", "mqtt_port": "abc", "weather_provider": "aqicn"})
        result = self.post(form)
        self.assertEqual(len(result["warnings"]), 3)
        saved = read_local(self.root)
        self.assertEqual(saved["latitude"], 51.5074)
        self.assertEqual(saved["mqtt_port"], 1883)
        self.assertEqual(saved["weather_provider"], "openweathermap")

    def test_series_zorder_can_be_set_cleared_and_rejected(self):
        def rain_series():
            return next(s for s in read_local(self.root)["graph_24h_forecast_config"]["series"] if s.get("parameter") == "rain")
        form = self.page_form()
        form["series_rain_zorder"] = "3.5"
        self.assertEqual(self.post(form)["warnings"], [])
        self.assertEqual(rain_series()["zorder"], 3.5)
        form = self.page_form()
        self.assertEqual(form["series_rain_zorder"], "3.5")
        form["series_rain_zorder"] = "abc"
        self.assertEqual(len(self.post(form)["warnings"]), 1)
        self.assertEqual(rain_series()["zorder"], 3.5)
        form = self.page_form()
        form["series_rain_zorder"] = ""
        form["series_rain_alpha"] = ""
        self.assertEqual(self.post(form)["warnings"], [])
        self.assertNotIn("zorder", rain_series())
        self.assertNotIn("alpha", rain_series())

    def test_supplemental_rows_are_normalised(self):
        form = self.page_form()
        form = {k: v for k, v in form.items() if not k.startswith("supp_")}
        form.update({"supp_provider_3": "AQICN", "supp_params_3": ["aqi"], "supp_provider_7": "",
                     "supp_provider_1": "open-meteo", "supp_params_1": ["uvi", "rain"]})
        self.post(form)
        self.assertEqual(read_local(self.root)["supplemental_providers"],
                         [{"provider_name": "open-meteo", "parameters": ["uvi", "rain"]},
                          {"provider_name": "aqicn", "parameters": ["aqi"]}])


class ConfigManagerUnit(unittest.TestCase):
    def test_partial_form_without_markers_changes_nothing(self):
        root = make_project()
        cfg = ConfigManager(os.path.join(root, "config", "config.yaml"))
        cfg.update_from_form({"weather_provider": "google", "display_mode": "photo"})
        self.assertFalse(os.path.exists(os.path.join(root, "config", "config.local.yaml")))
        self.assertEqual(cfg.data["weather_provider"], "metno")

    def test_legacy_keys_are_migrated(self):
        root = make_project(base_config={"hardware": "spectra_e6", "weather_provider": "OWM",
                                         "y_axis_tick_bins": 7, "graph_24h_forecast_config": {"series": [
                                             {"parameter": "wind_gusts", "legend_label": "Gusts"}]},
                                         "supplemental_providers": [{"provider_name": "AQICN", "parameters": ["aqi"]}]})
        cfg = ConfigManager(os.path.join(root, "config", "config.yaml"))
        self.assertEqual(cfg.data["hardware_profile"], "spectra_e6")
        self.assertNotIn("hardware", cfg.data)
        self.assertEqual(cfg.data["weather_provider"], "openweathermap")
        self.assertEqual(cfg.data["supplemental_providers"][0]["provider_name"], "aqicn")
        self.assertEqual(cfg.data["graph_24h_forecast_config"]["y_axis_tick_bins"], 7)
        self.assertEqual(cfg.data["graph_24h_forecast_config"]["series"][0]["parameter"], "wind_gust")

    def test_user_config_path_override(self):
        root = make_project()
        custom = os.path.join(root, "user_config.yaml")
        cfg = ConfigManager(os.path.join(root, "config", "config.yaml"), local_path=custom)
        cfg.save_local({"display_mode": "photo"})
        self.assertTrue(os.path.exists(custom))
        self.assertEqual(ConfigManager(os.path.join(root, "config", "config.yaml"), local_path=custom).data["display_mode"], "photo")

    def test_leaked_keys_from_old_versions_are_removed(self):
        root = make_project(local_config={"std_leg_enabled": "true", "city_name": "x", "graph_series": ["temp"],
                                          "y_axis_tick_bins": 4, "lat": 1})
        cfg = ConfigManager(os.path.join(root, "config", "config.yaml"))
        cfg.save_local({"display_mode": "weather"})
        saved = read_local(root)
        for key in ("std_leg_enabled", "city_name", "graph_series", "y_axis_tick_bins", "lat"):
            self.assertNotIn(key, saved)


if __name__ == "__main__":
    unittest.main()
