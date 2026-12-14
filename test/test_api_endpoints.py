"""API regression tests against a throw-away project (no network: weather comes from FakeProvider)."""
import logging
import os
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from helpers import FakeProvider, make_project, png_bytes, read_local

from app.main import create_app
import create_weather_info
import render_common


class ApiTestCase(unittest.TestCase):
    local_config = None

    def setUp(self):
        self.root = make_project(local_config=self.local_config)
        self.app = create_app({"project_root": self.root, "config": os.path.join(self.root, "config", "config.yaml")})
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.svc = self.app.state.services
        self.svc.logs.clear()
        # Icons would be downloaded from the internet: render without them.
        patcher = mock.patch.object(render_common, "download_and_cache_icon", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def use_fake_weather(self):
        fake = FakeProvider()
        patcher = mock.patch.object(create_weather_info, "get_weather_provider", return_value=fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class StatusAndSettingsTests(ApiTestCase):
    def test_status_shape(self):
        status = self.client.get("/api/status").json()
        for key in ("mode", "hardware_profile", "resolution", "provider", "missing_credentials", "last_update",
                    "preview_stale", "update_running", "mqtt", "error_count", "photo_count"):
            self.assertIn(key, status)
        self.assertEqual(status["provider"], "metno")
        self.assertEqual(status["missing_credentials"], {})
        self.assertIsNone(status["last_update"])

    def test_settings_save_reports_missing_credentials(self):
        response = self.client.post("/api/settings", data={"weather_form_present": "1", "weather_provider": "openweathermap"})
        body = response.json()
        self.assertTrue(body["success"])
        self.assertEqual(read_local(self.root)["weather_provider"], "openweathermap")
        self.assertIn("openweathermap", body["status"]["missing_credentials"])

    def test_visual_change_marks_preview_stale_after_render(self):
        self.use_fake_weather()
        self.assertEqual(self.client.post("/api/display/refresh").status_code, 200)
        self.assertFalse(self.client.get("/api/status").json()["preview_stale"])
        self.client.post("/api/settings", data={"general_form_present": "1", "display_mode": "photo"})
        self.assertTrue(self.client.get("/api/status").json()["preview_stale"])

    def test_non_visual_change_keeps_preview_fresh(self):
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        form = {"hardware_form_present": "1", "hardware_profile": "generic", "display_width": "600", "display_height": "448",
                "update_interval_minutes": "0", "mqtt_port": "1884"}
        self.client.post("/api/settings", data=form)
        self.assertFalse(self.client.get("/api/status").json()["preview_stale"])

    def test_unrelated_save_does_not_restart_mqtt_or_scheduler(self):
        with mock.patch.object(self.svc.mqtt, "stop") as mqtt_stop, \
                mock.patch.object(self.svc.scheduler, "restart") as restart:
            self.client.post("/api/settings", data={"general_form_present": "1", "display_mode": "photo"})
            mqtt_stop.assert_not_called()
            restart.assert_not_called()
            form = {"hardware_form_present": "1", "hardware_profile": "generic", "display_width": "600",
                    "display_height": "448", "update_interval_minutes": "15", "mqtt_port": "1884"}
            self.client.post("/api/settings", data=form)
            mqtt_stop.assert_called_once()
            restart.assert_called_once_with(15)

    def test_city_search_needs_two_characters(self):
        self.assertEqual(self.client.get("/api/cities?q=a").status_code, 400)

    def test_home_page_renders_all_views(self):
        html = self.client.get("/").text
        for view in ("dashboard", "weather", "graph", "photos", "hardware", "logs"):
            self.assertIn(f'data-view="{view}"', html)
        self.assertNotIn("onclick=", html)
        self.assertIn("/static/js/app.js", html)


class DisplayTests(ApiTestCase):
    def test_image_is_404_before_first_render(self):
        self.assertEqual(self.client.get("/image").status_code, 404)
        self.assertEqual(self.client.get("/image/source").status_code, 404)

    def test_refresh_failure_returns_502_with_reason(self):
        self.client.post("/api/settings", data={"weather_form_present": "1", "weather_provider": "openweathermap"})
        response = self.client.post("/api/display/refresh")
        self.assertEqual(response.status_code, 502)
        body = response.json()
        self.assertFalse(body["success"])
        self.assertIn("could not be initialised", body["error"])
        self.assertTrue(body["recent_errors"])
        self.assertGreater(body["status"]["error_count"], 0)
        self.assertEqual(self.client.get("/image").status_code, 404)

    def test_refresh_success_writes_images(self):
        fake = self.use_fake_weather()
        response = self.client.post("/api/display/refresh?force=true")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(fake.fetch_calls, [True])
        self.assertEqual(self.client.get("/image").headers["content-type"], "image/png")
        self.assertEqual(self.client.get("/image/source").status_code, 200)
        self.assertIsNotNone(self.client.get("/api/status").json()["last_update"])

    def test_bmp8_output_for_spectra(self):
        self.use_fake_weather()
        form = {"hardware_form_present": "1", "hardware_profile": "spectra_e6", "output_format": "bmp8",
                "dithering_method": "floyd_steinberg", "saturation_boost": "1.5", "update_interval_minutes": "0"}
        self.assertEqual(self.client.post("/api/settings", data=form).json()["warnings"], [])
        self.assertEqual(self.client.post("/api/display/refresh").status_code, 200)
        data = self.client.get("/image").content
        self.assertEqual(data[:2], b"BM")
        self.assertEqual(int.from_bytes(data[28:30], "little"), 8)   # bits per pixel
        self.assertEqual(int.from_bytes(data[30:34], "little"), 0)   # BI_RGB, uncompressed
        self.assertEqual(int.from_bytes(data[18:22], "little", signed=True), 800)

    def test_dither_requires_source_then_persists(self):
        self.assertEqual(self.client.post("/api/dither", data={"method": "bayer_4"}).status_code, 409)
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        self.assertEqual(self.client.post("/api/dither", data={"method": "bayer_4", "saturation_boost": "9"}).status_code, 400)
        response = self.client.post("/api/dither", data={"method": "bayer_4", "saturation_boost": "2"})
        self.assertEqual(response.status_code, 200, response.text)
        saved = read_local(self.root)
        self.assertEqual((saved["dithering_method"], saved["saturation_boost"]), ("bayer_4", 2.0))

    def test_dither_rejects_unknown_method(self):
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        self.assertEqual(self.client.post("/api/dither", data={"method": "atkinson"}).status_code, 400)
        self.assertNotIn("dithering_method", read_local(self.root) if os.path.exists(
            os.path.join(self.root, "config", "config.local.yaml")) else {})

    def test_quick_dither_does_not_hide_a_pending_render(self):
        """A re-dither reuses the old source image, so a location change must still show as stale."""
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        form = {"weather_form_present": "1", "weather_provider": "metno", "latitude": "48.85", "longitude": "2.35"}
        self.client.post("/api/settings", data=form)
        self.assertTrue(self.client.get("/api/status").json()["preview_stale"])
        self.client.post("/api/dither", data={"method": "bayer_4", "saturation_boost": "2"})
        self.assertTrue(self.client.get("/api/status").json()["preview_stale"])

    def test_dither_setting_change_is_resolved_by_quick_dither(self):
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        form = {"hardware_form_present": "1", "hardware_profile": "generic", "display_width": "600", "display_height": "448",
                "dithering_method": "bayer_4", "saturation_boost": "1.5", "output_format": "png", "update_interval_minutes": "0"}
        self.client.post("/api/settings", data=form)
        self.assertTrue(self.client.get("/api/status").json()["preview_stale"])
        self.client.post("/api/dither", data={"method": "bayer_4", "saturation_boost": "1.5"})
        self.assertFalse(self.client.get("/api/status").json()["preview_stale"])

    def test_output_files_are_replaced_without_temp_leftovers(self):
        self.use_fake_weather()
        self.client.post("/api/display/refresh")
        form = {"hardware_form_present": "1", "hardware_profile": "spectra_e6", "output_format": "bmp8",
                "dithering_method": "floyd_steinberg", "saturation_boost": "1.5", "update_interval_minutes": "0"}
        self.client.post("/api/settings", data=form)
        self.client.post("/api/display/refresh")
        files = sorted(os.listdir(os.path.join(self.root, "cache")))
        self.assertIn("latest_dithered.bmp", files)
        self.assertNotIn("latest_dithered.png", files)
        self.assertFalse([f for f in files if f.endswith(".tmp")])

    def test_legacy_trigger_now_redirects(self):
        self.use_fake_weather()
        response = self.client.post("/trigger_now", follow_redirects=False)
        self.assertEqual(response.status_code, 303)


class PhotoTests(ApiTestCase):
    def upload(self, *files):
        return self.client.post("/api/photos", files=[("files", f) for f in files])

    def test_upload_list_serve_delete(self):
        response = self.upload(("holiday.png", png_bytes(), "image/png"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["saved"], ["holiday.png"])
        self.assertEqual(self.upload(("holiday.png", png_bytes(), "image/png")).json()["saved"], ["holiday-1.png"])
        names = [p["name"] for p in self.client.get("/api/photos").json()["photos"]]
        self.assertEqual(sorted(names), ["holiday-1.png", "holiday.png"])
        self.assertEqual(self.client.get("/photos/holiday.png").status_code, 200)
        self.assertEqual(self.client.delete("/api/photos/holiday.png").status_code, 200)
        self.assertEqual(self.client.delete("/api/photos/holiday.png").status_code, 404)

    def test_invalid_uploads_are_rejected(self):
        response = self.upload(("notes.txt", b"hello", "text/plain"), ("fake.jpg", b"not an image", "image/jpeg"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(response.json()["rejected"]), 2)
        self.assertEqual(os.listdir(os.path.join(self.root, "photos")), [])

    def test_traversal_names_are_sanitised_or_refused(self):
        response = self.upload(("../../evil.png", png_bytes(), "image/png"))
        self.assertEqual(response.json()["saved"], ["evil.png"])
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil.png")))
        self.assertEqual(self.client.get("/photos/..%2Fconfig%2Fconfig.yaml").status_code, 404)
        self.assertEqual(self.client.delete("/api/photos/..%2Fconfig%2Fconfig.yaml").status_code, 404)
        self.assertTrue(os.path.exists(os.path.join(self.root, "config", "config.yaml")))

    def test_non_images_and_symlinks_in_photo_folder_are_not_served(self):
        photos = os.path.join(self.root, "photos")
        with open(os.path.join(photos, "notes.txt"), "w") as f:
            f.write("private")
        secret = os.path.join(self.root, "secret.png")
        with open(secret, "wb") as f:
            f.write(png_bytes())
        os.symlink(secret, os.path.join(photos, "link.png"))
        self.assertEqual(self.client.get("/photos/notes.txt").status_code, 404)
        self.assertEqual(self.client.delete("/api/photos/notes.txt").status_code, 404)
        self.assertEqual(self.client.get("/photos/link.png").status_code, 404)
        self.assertEqual([p["name"] for p in self.client.get("/api/photos").json()["photos"]], [])

    def test_decompression_bomb_is_rejected(self):
        from PIL import Image
        with mock.patch.object(Image, "MAX_IMAGE_PIXELS", 100):
            response = self.upload(("huge.png", png_bytes((64, 64)), "image/png"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(response.json()["rejected"]), 1)

    def test_display_specific_photo(self):
        self.upload(("pic.png", png_bytes((1200, 900)), "image/png"))
        response = self.client.post("/api/photos/pic.png/display")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.post("/api/photos/missing.png/display").status_code, 404)


class LogTests(ApiTestCase):
    local_config = {"openweathermap_api_key": "s3cr3t-key-value"}

    def test_logs_are_listed_filtered_and_redacted(self):
        log = logging.getLogger("test.api")
        log.info("plain info")
        log.error("request failed: https://api.example.com/data?appid=s3cr3t-key-value&units=metric")
        log.warning("key leaked s3cr3t-key-value in text")
        body = self.client.get("/api/logs").json()
        messages = [e["message"] for e in body["entries"]]
        self.assertTrue(any("plain info" in m for m in messages))
        self.assertFalse(any("s3cr3t-key-value" in m for m in messages))
        self.assertEqual(body["error_count"], 1)
        errors = self.client.get("/api/logs?level=error").json()["entries"]
        self.assertEqual([e["level"] for e in errors], ["ERROR"])
        latest = body["latest_id"]
        log.error("newer")
        self.assertEqual([e["message"] for e in self.client.get(f"/api/logs?since={latest}").json()["entries"]], ["newer"])
        self.assertTrue(self.client.delete("/api/logs").json()["success"])
        self.assertEqual(self.client.get("/api/logs").json()["error_count"], 0)


if __name__ == "__main__":
    unittest.main()
