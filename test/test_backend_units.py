"""Unit/regression tests for drivers, dithering, BMP output, provider registry, caching and log redaction."""
import asyncio
import json
import logging
import os
import struct
import time
import unittest
from unittest import mock

import numpy as np
import yaml
from PIL import Image

from helpers import PROJECT_ROOT, FakeProvider, make_project

import display_drivers
from display_drivers import HARDWARE_PROFILES, SpectraE6Driver, create_driver, format_warning, resolve_dimensions
from display_manager import save_bmp_uncompressed
from dither import PALETTE_SPECTRA_6_RGB
import hourly_graph_renderer
from hourly_graph_renderer import HourlyGraphRenderer
from logging_utils import MemoryLogHandler, RedactingFormatter, SecretRedactingFilter
from providers import registry
from weather_data_parser import WeatherData
from weather_provider_base import WeatherProvider, build_cache_signature, get_weather_provider
import render_common


def gradient(size=(120, 80)):
    img = Image.new("RGB", size)
    img.putdata([(x * 2 % 256, y * 3 % 256, (x + y) % 256) for y in range(size[1]) for x in range(size[0])])
    return img


class DriverTests(unittest.TestCase):
    def test_spectra_output_uses_only_spectra_colours(self):
        driver = create_driver({"hardware_profile": "spectra_e6"})
        self.assertIsInstance(driver, SpectraE6Driver)
        self.assertEqual((driver.width, driver.height), (800, 480))
        result = driver.dither(gradient(), "floyd_steinberg").convert("RGB")
        colours = {c for _, c in result.getcolors(maxcolors=1 << 16)}
        self.assertTrue(colours <= set(PALETTE_SPECTRA_6_RGB), colours - set(PALETTE_SPECTRA_6_RGB))
        self.assertNotIn((240, 140, 10), colours)  # ACeP orange does not exist on Spectra 6

    def test_spectra_rendering_colours_are_palette_exact(self):
        colours = SpectraE6Driver().get_rendering_colors()
        for name in ("bg", "text", "blue", "green", "orange"):
            self.assertIn(colours[name], PALETTE_SPECTRA_6_RGB)

    def test_dimensions(self):
        self.assertEqual(resolve_dimensions({"hardware_profile": "waveshare_565", "display_width": 1}), (600, 448))
        self.assertEqual(resolve_dimensions({"hardware_profile": "generic", "display_width": 640, "display_height": "384"}), (640, 384))
        self.assertEqual(resolve_dimensions({"hardware_profile": "generic", "display_width": "x"}), display_drivers.DEFAULT_GENERIC_SIZE)
        self.assertEqual(resolve_dimensions({"hardware_profile": "unknown"}), display_drivers.DEFAULT_GENERIC_SIZE)

    def test_format_warning(self):
        self.assertIsNotNone(format_warning({"hardware_profile": "spectra_e6", "output_format": "png"}))
        self.assertIsNone(format_warning({"hardware_profile": "spectra_e6", "output_format": "bmp8"}))
        self.assertIsNone(format_warning({"hardware_profile": "generic", "output_format": "png"}))
        for profile in HARDWARE_PROFILES.values():
            self.assertTrue(profile["formats"])


class BmpTests(unittest.TestCase):
    def test_uncompressed_8bit_bmp_header(self):
        img = create_driver({"hardware_profile": "spectra_e6"}).dither(gradient((33, 7)))
        path = os.path.join(make_project(copy_base=False), "out.bmp")
        save_bmp_uncompressed(img, path)
        data = open(path, "rb").read()
        self.assertEqual(data[:2], b"BM")
        width, height, planes, depth, compression = struct.unpack("<iiHHI", data[18:34])
        self.assertEqual((width, height, planes, depth, compression), (33, 7, 1, 8, 0))
        self.assertEqual(struct.unpack("<I", data[2:6])[0], len(data))
        with Image.open(path) as reread:
            self.assertEqual(reread.size, (33, 7))
            self.assertEqual(list(reread.convert("RGB").getdata()), list(img.convert("RGB").getdata()))

    def test_bmp_requires_palette_image(self):
        with self.assertRaises(ValueError):
            save_bmp_uncompressed(Image.new("RGB", (4, 4)), os.path.join(make_project(copy_base=False), "x.bmp"))


class RegistryTests(unittest.TestCase):
    def test_aliases_and_secrets(self):
        self.assertEqual(registry.normalize_provider_id("owm"), "openweathermap")
        self.assertEqual(registry.normalize_provider_id("AQICN"), "aqicn")
        self.assertEqual(registry.normalize_provider_id(" Open-Meteo "), "open-meteo")
        self.assertFalse(registry.is_configured_secret("YOUR_OWM_API_KEY_HERE"))
        self.assertFalse(registry.is_configured_secret(""))
        self.assertTrue(registry.is_configured_secret("abc"))
        self.assertEqual(registry.missing_credentials("openweathermap", {}), ["openweathermap_api_key"])
        self.assertEqual(registry.missing_credentials("metno", {}), [])
        self.assertNotIn("aqicn", registry.primary_provider_ids())
        self.assertIn("mqtt_password", registry.secret_config_keys())

    def test_unknown_or_unconfigured_provider_is_not_built(self):
        self.assertIsNone(registry.build_provider("nope", {}, {}))
        self.assertIsNone(registry.build_provider("openweathermap", {"openweathermap_api_key": "YOUR_KEY_HERE"}, {}))

    def test_factory_skips_unconfigured_supplemental(self):
        root = make_project(copy_base=False)
        config = {"weather_provider": "metno", "latitude": 59.3, "longitude": 18.0,
                  "supplemental_providers": [{"provider_name": "AQICN", "parameters": ["aqi"]},
                                             {"provider_name": "open-meteo", "parameters": ["uvi"]},
                                             {"provider_name": "metno", "parameters": ["uvi"]}]}
        provider = get_weather_provider(config, root)
        self.assertEqual([s["instance"].provider_name for s in provider.supplemental_providers_info], ["Open-Meteo"])
        # Only runnable supplementals are part of the signature: adding the AQICN token later invalidates the cache.
        self.assertEqual(provider.cache_signature["supplemental"], [["open-meteo", ["uvi"]]])
        config["aqicn_api_token"] = "real-token"
        with_token = get_weather_provider(config, root)
        self.assertNotEqual(with_token.cache_signature, provider.cache_signature)


class StubProvider(WeatherProvider):
    def __init__(self, lat, lon, root, **kwargs):
        super().__init__(lat, lon, "stub", project_root_path=root, **kwargs)
        self.provider_name = "Stub"
        self.api_calls = 0
        self.fail = False

    async def _fetch_from_api(self):
        self.api_calls += 1
        if self.fail:
            raise RuntimeError("network down")
        fake = FakeProvider(start=1_700_000_000)
        return {"current": dict(fake.current), "hourly": fake.hourly[:3], "daily": fake.daily[:2]}


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.root = make_project(copy_base=False)

    def fetch(self, provider, **kwargs):
        return asyncio.run(provider.fetch_data(**kwargs))

    def test_cache_is_reused_for_same_location(self):
        self.assertTrue(self.fetch(StubProvider(59.3, 18.0, self.root)))
        again = StubProvider(59.30001, 18.0, self.root)
        self.assertTrue(self.fetch(again))
        self.assertEqual(again.api_calls, 0)
        self.assertEqual(again.get_hourly_data()[0].temp, 6)

    def test_location_change_invalidates_cache(self):
        self.fetch(StubProvider(59.3, 18.0, self.root))
        moved = StubProvider(51.5, -0.12, self.root)
        self.assertTrue(self.fetch(moved))
        self.assertEqual(moved.api_calls, 1)
        with open(moved.cache_file) as f:
            self.assertEqual(json.load(f)["cache_signature"]["lat"], 51.5)

    def test_supplemental_change_invalidates_cache(self):
        self.fetch(StubProvider(59.3, 18.0, self.root))
        changed = StubProvider(59.3, 18.0, self.root, cache_signature=build_cache_signature(59.3, 18.0, [("aqicn", ["aqi"])]))
        self.fetch(changed)
        self.assertEqual(changed.api_calls, 1)

    def test_force_refresh_bypasses_cache(self):
        self.fetch(StubProvider(59.3, 18.0, self.root))
        forced = StubProvider(59.3, 18.0, self.root)
        self.fetch(forced, force_refresh=True)
        self.assertEqual(forced.api_calls, 1)

    def test_failure_falls_back_to_recent_matching_cache_only(self):
        self.fetch(StubProvider(59.3, 18.0, self.root))
        failing = StubProvider(59.3, 18.0, self.root, cache_duration_minutes=0)  # cache expired: API is called
        failing.fail = True
        with self.assertLogs("WeatherService", "WARNING") as logs:
            self.assertTrue(self.fetch(failing))
        self.assertTrue(any("showing cached data" in line for line in logs.output))
        elsewhere = StubProvider(10.0, 10.0, self.root)
        elsewhere.fail = True
        with self.assertLogs("WeatherService", "ERROR"):
            self.assertFalse(self.fetch(elsewhere))

    def test_forced_refresh_never_falls_back(self):
        self.fetch(StubProvider(59.3, 18.0, self.root))
        failing = StubProvider(59.3, 18.0, self.root)
        failing.fail = True
        with self.assertLogs("WeatherService", "ERROR"):
            self.assertFalse(self.fetch(failing, force_refresh=True))

    def test_old_cache_is_not_used_as_fallback(self):
        first = StubProvider(59.3, 18.0, self.root)
        self.fetch(first)
        old = time.time() - 7 * 3600
        os.utime(first.cache_file, (old, old))
        failing = StubProvider(59.3, 18.0, self.root)
        failing.fail = True
        with self.assertLogs("WeatherService", "ERROR"):
            self.assertFalse(self.fetch(failing))

    def test_failed_supplemental_is_not_recorded_as_merged(self):
        supplemental = StubProvider(59.3, 18.0, self.root)
        supplemental.provider_name = "Supp"
        supplemental.fail = True
        expected = build_cache_signature(59.3, 18.0, [("supp", ["uvi"])])
        primary = StubProvider(59.3, 18.0, self.root, cache_signature=expected)
        primary.supplemental_providers_info.append({"id": "supp", "instance": supplemental, "parameters": ["uvi"]})
        with self.assertLogs("WeatherService", "WARNING"):
            self.assertTrue(self.fetch(primary))
        with open(primary.cache_file) as f:
            self.assertEqual(json.load(f)["cache_signature"]["supplemental"], [])
        again = StubProvider(59.3, 18.0, self.root, cache_signature=expected)
        self.fetch(again)
        self.assertEqual(again.api_calls, 1)  # incomplete cache is not accepted: the supplemental is retried


class LoggingTests(unittest.TestCase):
    def make_logger(self, secrets=()):
        handler = MemoryLogHandler()
        redactor = SecretRedactingFilter()
        redactor.set_secrets(secrets)
        handler.addFilter(redactor)
        log = logging.getLogger(f"test.logging.{id(handler)}")
        log.propagate = False
        log.addHandler(handler)
        log.setLevel(logging.DEBUG)
        return log, handler

    def test_query_string_secrets_are_masked(self):
        log, handler = self.make_logger()
        log.error("GET https://x.org/api?lat=1&appid=abcdef123&token=zzz&units=metric")
        message = handler.entries()[0]["message"]
        self.assertNotIn("abcdef123", message)
        self.assertNotIn("zzz", message)
        self.assertIn("lat=1", message)
        self.assertIn("units=metric", message)

    def test_configured_secret_values_are_masked_everywhere(self):
        log, handler = self.make_logger(["hunter2-long", None, "", "YOUR_KEY_HERE"])
        log.warning("auth failed for hunter2-long (%s)", "hunter2-long")
        self.assertNotIn("hunter2-long", handler.entries()[0]["message"])

    def test_tracebacks_are_redacted_by_formatter(self):
        redactor = SecretRedactingFilter()
        redactor.set_secrets(["topsecret-value"])
        formatter = RedactingFormatter(redactor, "%(message)s")
        try:
            raise RuntimeError("GET https://x.org/?token=abc123&key=topsecret-value failed")
        except RuntimeError:
            import sys
            record = logging.LogRecord("t", logging.ERROR, __file__, 1, "fetch failed", None, sys.exc_info())
        output = formatter.format(record)
        self.assertIn("RuntimeError", output)
        self.assertNotIn("abc123", output)
        self.assertNotIn("topsecret-value", output)

    def test_levels_ids_and_capacity(self):
        log, handler = self.make_logger()
        for i in range(250):
            log.info(f"m{i}")
        log.error("bad")
        entries = handler.entries()  # newest first
        self.assertEqual(len(entries), 200)
        self.assertEqual(entries[0]["message"], "bad")
        self.assertEqual(entries[-1]["message"], "m51")
        self.assertEqual(handler.error_count(), 1)
        self.assertEqual(handler.entries(levels=["ERROR"])[0]["message"], "bad")
        self.assertEqual(handler.entries(since_id=entries[1]["id"]), entries[:1])
        self.assertEqual(handler.entries(limit=3), entries[:3])


class RenderingRegressionTests(unittest.TestCase):
    def setUp(self):
        fake = FakeProvider(start=1_700_000_000)
        with open(os.path.join(PROJECT_ROOT, "config", "config.yaml")) as f:
            self.config = yaml.safe_load(f)
        self.graph_cfg = self.config["graph_24h_forecast_config"]
        self.data = WeatherData(fake.current, fake.hourly, fake.daily, "C", graph_config=self.graph_cfg, lat=51.5, lon=-0.1)
        patcher = mock.patch.object(render_common, "download_and_cache_icon", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def render(self, graph_cfg):
        renderer = HourlyGraphRenderer(self.data, graph_cfg, self.config, "meteomatics", PROJECT_ROOT)
        return renderer.render(500, 260)

    def test_parser_keeps_pressure(self):
        self.assertEqual(self.data.hourly[0]["pressure"], 1010)

    def test_pressure_series_is_plotted(self):
        cfg = dict(self.graph_cfg, series=[{"parameter": "pressure", "axis": "left", "color": "#800080",
                                            "legend_label": "hPa", "line_style": "solid", "linewidth": 3}])
        img = self.render(cfg)
        self.assertEqual(img.size, (500, 260))
        purple = sum(1 for r, g, b, a in img.getdata() if a > 200 and abs(r - b) < 30 and r > 90 and g < 60)
        self.assertGreater(purple, 100)

    def test_zorder_and_alpha_are_applied(self):
        base = {"parameter": "temp", "axis": "left", "color": "#FF0000", "line_style": "solid", "linewidth": 3}
        opaque = self.render(dict(self.graph_cfg, series=[base]))
        faded = self.render(dict(self.graph_cfg, series=[dict(base, alpha=0.2)]))
        self.assertNotEqual(opaque.tobytes(), faded.tobytes())
        line = mock.MagicMock()
        HourlyGraphRenderer._plot_series(line, dict(base, zorder=5, alpha=0.5), [], [])
        self.assertEqual(line.plot.call_args.kwargs["zorder"], 5)
        self.assertEqual(line.plot.call_args.kwargs["alpha"], 0.5)
        fill = mock.MagicMock()
        HourlyGraphRenderer._plot_series(fill, dict(base, plot_type="fill_between"), [], [])
        self.assertEqual(fill.fill_between.call_args.kwargs["zorder"], 1.9)
        self.assertEqual(fill.fill_between.call_args.kwargs["alpha"], 0.3)

    def test_show_x_grid_toggle_changes_output(self):
        on = self.render(dict(self.graph_cfg, show_x_grid=True))
        off = self.render(dict(self.graph_cfg, show_x_grid=False))
        self.assertNotEqual(on.tobytes(), off.tobytes())

    def test_renderer_does_not_mutate_config(self):
        before = json.dumps(self.graph_cfg, sort_keys=True, default=str)
        self.render(self.graph_cfg)
        self.assertEqual(json.dumps(self.graph_cfg, sort_keys=True, default=str), before)

    def test_empty_hourly_returns_none(self):
        empty = WeatherData({}, [], [], "C")
        with self.assertLogs("hourly_graph_renderer", "WARNING"):
            self.assertIsNone(HourlyGraphRenderer(empty, self.graph_cfg, self.config, "meteomatics", PROJECT_ROOT).render(300, 200))



class CrossAxesLayeringTests(unittest.TestCase):
    """Series on different twinx() axes must still layer by their configured zorder (pixel-level regression)."""
    COLORS = {"rain": (0, 0, 255), "band": (0, 255, 0), "wind": (255, 0, 0), "arrows": (255, 0, 255), "legend": (255, 255, 0)}

    def setUp(self):
        fake = FakeProvider(start=1_700_000_000)
        with open(os.path.join(PROJECT_ROOT, "config", "config.yaml")) as f:
            self.config = yaml.safe_load(f)
        self.base_cfg = self.config["graph_24h_forecast_config"]
        self.data = WeatherData(fake.current, fake.hourly, fake.daily, "C", graph_config=self.base_cfg, lat=51.5, lon=-0.1)
        patcher = mock.patch.object(render_common, "download_and_cache_icon", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    @classmethod
    def counts(cls, img):
        pixels = np.asarray(img.convert("RGBA")).astype(int)
        opaque = pixels[..., 3] > 200
        return {name: int(((np.abs(pixels[..., :3] - rgb).max(axis=-1) < 40) & opaque).sum())
                for name, rgb in cls.COLORS.items()}

    def graph_cfg(self, rain_zorder=None, rain_first=True, rain_axis="left_hidden", wind_axis="left_hidden",
                  parts=("rain", "wind"), **overrides):
        # rain's manual range is tiny, so its opaque fill covers almost the whole plot area
        rain = {"parameter": "rain", "axis": rain_axis, "plot_type": "fill_between", "color": "#0000FF", "alpha": 1.0,
                "scale_type": "manual_range", "y_axis_min": 0, "y_axis_max": 0.3}
        if rain_zorder is not None:
            rain["zorder"] = rain_zorder
        wind_range = {"scale_type": "manual_range", "y_axis_min": 0, "y_axis_max": 10}
        wind = [dict(wind_range, parameter="wind_speed", axis=wind_axis, color="#FF0000", linewidth=4),
                dict(wind_range, parameter="wind_gust", axis=wind_axis, color="#00FFFF", linewidth=1, linked_to="wind_speed"),
                {"plot_type": "fill_between_two_series", "series1_param_name": "wind_speed",
                 "series2_param_name": "wind_gust", "color": "#00FF00", "alpha": 1.0, "zorder": 1.8}]
        series = [rain] if "rain" in parts else []
        if "wind" in parts:
            series = series + wind if rain_first else wind + series
        cfg = dict(self.base_cfg, series=series, day_night_highlight={"enabled": False}, show_x_grid=False,
                   show_y_grid_left=False, show_y_grid_right=False, legend={"standard_legend": {"enabled": False}},
                   wind_arrows={"enabled": "wind" in parts, "parameter_speed": "wind_speed",
                                "parameter_degrees": "wind_deg", "color": "#FF00FF", "size": 14})
        cfg.update(overrides)
        return cfg

    def renderer(self, cfg):
        return HourlyGraphRenderer(self.data, cfg, self.config, "meteomatics", PROJECT_ROOT)

    def render_counts(self, **kwargs):
        return self.counts(self.renderer(self.graph_cfg(**kwargs)).render(500, 260))

    def test_rain_zorder_layers_across_axes(self):
        rain_solo = self.render_counts(parts=("rain",))["rain"]
        wind_solo = self.render_counts(parts=("wind",))
        layouts = [dict(), dict(rain_axis="right_hidden"), dict(rain_first=False), dict(wind_axis="right_hidden")]
        for layout in layouts:
            with self.subTest(layout=layout):
                front = self.render_counts(rain_zorder=3.0, **layout)
                behind = self.render_counts(rain_zorder=1.5, **layout)
                default = self.render_counts(**layout)
                # zorder 3.0: rain is fully visible, covering band, wind line and arrows
                self.assertGreater(front["rain"], rain_solo * 0.99)
                self.assertLess(front["band"], wind_solo["band"] * 0.3)
                self.assertLess(front["wind"], wind_solo["wind"] * 0.3)
                self.assertLess(front["arrows"], wind_solo["arrows"] * 0.6)
                # zorder 1.5: band, wind line and arrows are drawn over rain
                self.assertGreater(behind["band"], wind_solo["band"] * 0.99)
                self.assertGreater(behind["wind"], wind_solo["wind"] * 0.95)
                self.assertGreater(behind["arrows"], wind_solo["arrows"] * 0.95)
                self.assertLess(behind["rain"], rain_solo * 0.8)
                # defaults: band 1.8 < rain 1.9 < wind line 2.0
                self.assertLess(default["band"], wind_solo["band"] * 0.3)
                self.assertGreater(default["wind"], wind_solo["wind"] * 0.95)
                self.assertGreater(default["arrows"], wind_solo["arrows"] * 0.95)
                self.assertLess(default["rain"], rain_solo * 0.95)

    def test_wind_arrows_follow_speed_series_zorder(self):
        renderer = self.renderer(self.graph_cfg(parts=("wind",)))
        renderer.render(500, 260)
        arrows = [line for line in renderer.ax_plot.lines if line.get_marker() not in (None, "None", "")]
        self.assertTrue(arrows)
        self.assertTrue(all(line.get_zorder() == 2.0 for line in arrows))
        cfg = self.graph_cfg(parts=("wind",))
        cfg["series"][0]["zorder"] = 3.7  # custom zorder on wind_speed propagates to arrows
        renderer = self.renderer(cfg)
        renderer.render(500, 260)
        self.assertTrue(all(line.get_zorder() == 3.7 for line in renderer.ax_plot.lines
                            if line.get_marker() not in (None, "None", "")))
        cfg["wind_arrows"] = dict(cfg["wind_arrows"], zorder=4.5)  # explicit wind_arrows.zorder overrides series zorder
        renderer = self.renderer(cfg)
        renderer.render(500, 260)
        self.assertTrue(all(line.get_zorder() == 4.5 for line in renderer.ax_plot.lines
                            if line.get_marker() not in (None, "None", "")))

    def test_equal_zorder_preserves_left_then_right_tie_order_and_handles_null(self):
        cfg = self.graph_cfg(parts=(), wind_arrows={"enabled": False})
        cfg["series"] = [
            {"parameter": "wind_speed", "axis": "left_hidden", "color": "#00FF00", "linewidth": 3, "zorder": None, "alpha": None},
            {"parameter": "wind_gust", "axis": "left_hidden", "color": "#0000FF", "linewidth": 3, "zorder": 2.0},
            {"parameter": "temp", "axis": "right_hidden", "color": "#FF0000", "linewidth": 3, "zorder": 2.0},
        ]
        renderer = self.renderer(cfg)
        renderer.render(500, 260)
        self.assertEqual([line.get_label() for line in renderer.ax_plot.lines], ["wind_speed", "wind_gust", "temp"])

    def test_weather_symbols_render_above_twinx_series(self):
        icon = Image.new("RGBA", (40, 40), (255, 0, 255, 255))
        cfg = self.graph_cfg(parts=("rain",), wind_arrows={"enabled": False})
        temp = {"parameter": "temp", "axis": "left_hidden", "color": "#000000", "linewidth": 1,
                "weather_symbols": {"enabled": True, "icon_size_pixels": 20, "time_interval_hours": 6}}
        rain = dict(cfg["series"][0], axis="right_hidden")
        with mock.patch.object(hourly_graph_renderer, "load_icon", return_value=icon):
            renderer = self.renderer(dict(cfg, series=[temp, rain]))
            img = renderer.render(500, 260)  # legend disabled, so tight_layout() runs with the icons present
        self.assertGreater(self.counts(img)["arrows"], 200)
        boxes = [a for a in renderer.ax_plot.artists if a.get_zorder() == 10]
        self.assertTrue(boxes)
        plot_box = renderer.ax_plot.bbox
        for box in boxes:
            extent = box.get_window_extent()
            self.assertTrue(plot_box.x0 - 1 <= (extent.x0 + extent.x1) / 2 <= plot_box.x1 + 1)

    def test_in_graph_legend_renders_above_twinx_series(self):
        cfg = self.graph_cfg(parts=("rain",), wind_arrows={"enabled": False})
        temp = {"parameter": "temp", "axis": "left_hidden", "color": "#000000", "linewidth": 1, "legend_label": "T"}
        rain = dict(cfg["series"][0], axis="right_hidden", legend_label="R")
        cfg["legend"] = {"standard_legend": {"enabled": True, "position": "upper left", "frame_on": True, "frame_alpha": 1.0,
                                             "frame_face_color": "#FFFF00", "frame_edge_color": "#FFFF00", "fontsize": 14}}
        renderer = self.renderer(dict(cfg, series=[temp, rain]))
        img = renderer.render(500, 260)
        self.assertGreater(self.counts(img)["legend"], 2500)  # frame hidden under the twinx fill was ~750
        legend = renderer.ax_plot.get_legend()
        self.assertIsNotNone(legend)
        self.assertEqual(legend.get_zorder(), 25)
        self.assertEqual([t.get_text() for t in legend.get_texts()], ["T", "R"])
        extent = legend.get_window_extent()
        self.assertTrue(renderer.ax_plot.bbox.contains((extent.x0 + extent.x1) / 2, (extent.y0 + extent.y1) / 2))


if __name__ == "__main__":
    unittest.main()
