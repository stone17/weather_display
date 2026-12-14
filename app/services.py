"""Application services shared by the HTML pages and the JSON API (config, scheduler, MQTT, display)."""
import asyncio
import logging
import os
import sys
import time
from datetime import datetime

import aiohttp
import paho.mqtt.client as mqtt_client

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(APP_DIR)
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from config_manager import ConfigManager  # noqa: E402
from display_drivers import HARDWARE_PROFILES, format_warning, resolve_dimensions  # noqa: E402
from display_manager import DisplayOrchestrator, is_update_running, DITHERED_FILENAMES, SOURCE_FILENAME  # noqa: E402
from logging_utils import memory_log_handler, redaction_filter, setup_logging  # noqa: E402
from photo_library import PhotoLibrary  # noqa: E402
from providers.registry import PROVIDERS, missing_credentials, secret_config_keys  # noqa: E402

logger = logging.getLogger("app")

PATHS = {
    "project_root": PROJECT_ROOT,
    "cache": os.path.join(PROJECT_ROOT, "cache"),
    "photos": os.path.join(PROJECT_ROOT, "photos"),
    "config": os.getenv("CONFIG_PATH", os.path.join(PROJECT_ROOT, "config", "config.yaml")),
}
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
# Settings that do not change the rendered image (no "preview out of date" hint for them).
MQTT_KEYS = {"enable_mqtt", "mqtt_broker", "mqtt_port", "mqtt_user", "mqtt_password"}
SCHEDULER_KEYS = {"update_interval_minutes"}
NON_VISUAL_KEYS = MQTT_KEYS | SCHEDULER_KEYS | {"enable_server_push", "server_ip", "photo_sort_order", "cache_duration_minutes"}
# Applied to the last render by re-dithering only; everything else needs a new source render.
DITHER_KEYS = {"dithering_method", "saturation_boost", "output_format"}


class UpdateScheduler:
    """Periodic display updates; restarted whenever settings change."""

    def __init__(self, run_update):
        self._run_update = run_update
        self._task = None
        self.interval = 0

    def restart(self, interval_minutes):
        self.stop()
        try:
            self.interval = max(0, int(interval_minutes or 0))
        except (TypeError, ValueError) as e:
            logger.warning(f"Invalid update interval {interval_minutes!r}: {e}")
            self.interval = 0
        if self.interval > 0:
            logger.info(f"Scheduler: automatic update every {self.interval} min.")
            self._task = asyncio.create_task(self._loop(self.interval))

    def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None

    async def _loop(self, interval):
        while True:
            await asyncio.sleep(interval * 60)
            try:
                await self._run_update("scheduler")
            except Exception as e:  # keep the scheduler alive whatever happens in one cycle
                logger.error(f"Scheduled update crashed: {e}", exc_info=True)


class MqttService:
    """Listens on `weather_display/update` and triggers display updates."""
    TOPIC = "weather_display/update"

    def __init__(self, run_update):
        self._run_update = run_update
        self._loop = None
        self.client = None
        self.connected = False
        self.enabled = False

    def start(self, config, loop):
        self._loop = loop
        self.enabled = bool(config.get('enable_mqtt', False))
        if not self.enabled:
            return
        broker = config.get('mqtt_broker')
        if not broker:
            logger.warning("MQTT is enabled but no broker address is configured.")
            return
        self.client = mqtt_client.Client(mqtt_client.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        if config.get('mqtt_user'):
            self.client.username_pw_set(config.get('mqtt_user'), config.get('mqtt_password') or None)
        try:
            self.client.connect_async(broker, int(config.get('mqtt_port', 1883)), 60)
            self.client.loop_start()
        except (OSError, ValueError) as e:
            logger.error(f"MQTT connection to {broker} failed: {e}")
            self.connected = False

    def stop(self):
        if self.client:
            try:
                self.client.loop_stop()
                self.client.disconnect()
            except (OSError, RuntimeError) as e:
                logger.warning(f"MQTT shutdown: {e}")
        self.client = None
        self.connected = False

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = not reason_code.is_failure
        if self.connected:
            logger.info("MQTT connected.")
            client.subscribe(self.TOPIC)
        else:
            logger.error(f"MQTT connection refused: {reason_code}")

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.connected = False
        if reason_code.is_failure:
            logger.warning(f"MQTT disconnected: {reason_code}")

    def _on_message(self, client, userdata, message):
        if self._loop:
            asyncio.run_coroutine_threadsafe(self._run_update("mqtt"), self._loop)


class AppServices:
    """Owns config, scheduler, MQTT and photo storage; one instance per app."""

    def __init__(self, paths=None):
        paths = dict(paths or {})
        if "project_root" in paths:  # cache/ and photos/ always live below the project root
            paths.setdefault("cache", os.path.join(paths["project_root"], "cache"))
            paths.setdefault("photos", os.path.join(paths["project_root"], "photos"))
        self.paths = dict(PATHS, **paths)
        os.makedirs(self.paths["cache"], exist_ok=True)
        setup_logging()
        self.logs = memory_log_handler
        self.config = ConfigManager(self.paths["config"])
        self.photos = PhotoLibrary(self.paths["photos"])
        self.scheduler = UpdateScheduler(self.run_update)
        self.mqtt = MqttService(self.run_update)
        self.last_result = None
        self.source_changed_at = None   # last change that needs a new render
        self.dither_changed_at = None   # last change that only needs a re-dither
        self._loop = None
        self.refresh_secrets()

    # --- lifecycle ---
    def start(self):
        self._loop = asyncio.get_running_loop()
        self.mqtt.start(self.config.data, self._loop)
        self.scheduler.restart(self.config.data.get('update_interval_minutes', 0))

    def stop(self):
        self.scheduler.stop()
        self.mqtt.stop()

    @staticmethod
    def changed_keys(before: dict, after: dict):
        return {k for k in set(before) | set(after) if before.get(k) != after.get(k)}

    def apply_settings(self, changed=None):
        """Re-applies runtime services after a settings change. `changed=None` means everything."""
        self.refresh_secrets()
        if not self._loop:
            return
        if changed is None or changed & MQTT_KEYS:  # reconnecting drops the broker session: only when needed
            self.mqtt.stop()
            self.mqtt.start(self.config.data, self._loop)
        if changed is None or changed & SCHEDULER_KEYS:
            self.scheduler.restart(self.config.data.get('update_interval_minutes', 0))

    def note_settings_change(self, changed: set):
        """Remembers when a setting that affects the image changed (drives the stale-preview hint)."""
        visual = set(changed) - NON_VISUAL_KEYS
        if visual - DITHER_KEYS:
            self.source_changed_at = time.time()
        if visual & DITHER_KEYS:
            self.dither_changed_at = time.time()
        return visual

    @staticmethod
    def _older_than(path, timestamp):
        return bool(timestamp) and (path is None or os.path.getmtime(path) < timestamp)

    def preview_stale(self):
        """True when the preview predates a visual change (a quick re-dither does not refresh the source)."""
        return (self._older_than(self.source_path(), self.source_changed_at)
                or self._older_than(self.dithered_path(), self.dither_changed_at))

    def refresh_secrets(self):
        redaction_filter.set_secrets(self.config.data.get(key) for key in secret_config_keys())

    # --- display ---
    def orchestrator(self):
        return DisplayOrchestrator(self.config.snapshot(), self.paths["project_root"])

    async def run_update(self, trigger="manual", specific_photo=None, force_refresh=False):
        """Runs one display update. Returns a result dict (also kept as `last_result`)."""
        self.config.reload()
        logger.info(f"Display update requested ({trigger}).")
        success, message = await self.orchestrator().update_display(specific_photo=specific_photo, force_refresh=force_refresh)
        self.last_result = {"success": success, "message": message, "trigger": trigger,
                            "time": datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
        if not success:
            logger.error(f"Display update failed: {message}")
        return self.last_result

    def dithered_path(self):
        for name in dict.fromkeys(DITHERED_FILENAMES.values()):
            path = os.path.join(self.paths["cache"], name)
            if os.path.exists(path):
                return path
        return None

    def source_path(self):
        path = os.path.join(self.paths["cache"], SOURCE_FILENAME)
        return path if os.path.exists(path) else None

    def last_update(self):
        path = self.dithered_path()
        return datetime.fromtimestamp(os.path.getmtime(path)).strftime('%Y-%m-%d %H:%M:%S') if path else None

    # --- status ---
    def status(self):
        cfg = self.config.data
        width, height = resolve_dimensions(cfg)
        hw = cfg.get("hardware_profile", "generic")
        provider = cfg.get("weather_provider", "metno")
        missing = {}
        for name in [provider] + [s.get("provider_name") for s in cfg.get("supplemental_providers") or []]:
            if name and missing_credentials(name, cfg):
                missing[name] = missing_credentials(name, cfg)
        return {
            "mode": cfg.get("display_mode", "weather"),
            "hardware_profile": hw,
            "hardware_label": HARDWARE_PROFILES.get(hw, {}).get("label", hw),
            "resolution": f"{width}×{height}",
            "output_format": cfg.get("output_format", "png"),
            "format_warning": format_warning(cfg),
            "dithering_method": cfg.get("dithering_method", "floyd_steinberg"),
            "provider": provider,
            "provider_label": PROVIDERS.get(provider, {}).get("label", provider),
            "location": {"latitude": cfg.get("latitude"), "longitude": cfg.get("longitude")},
            "missing_credentials": missing,
            "last_update": self.last_update(),
            "preview_stale": self.preview_stale(),
            "last_result": self.last_result,
            "update_running": is_update_running(),
            "auto_interval": self.scheduler.interval,
            "mqtt": {"enabled": bool(cfg.get("enable_mqtt")), "connected": self.mqtt.connected},
            "push_enabled": bool(cfg.get("enable_server_push")),
            "error_count": self.logs.error_count(),
            "photo_count": len(self.photos.list()),
        }

    # --- geocoding ---
    @staticmethod
    async def search_cities(query, count=10):
        params = {"name": query, "count": count, "language": "en", "format": "json"}
        headers = {"User-Agent": "WeatherDisplay/1.0"}
        timeout = aiohttp.ClientTimeout(total=15)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(GEOCODING_URL, params=params, headers=headers) as resp:
                    if resp.status != 200:
                        return [], f"Geocoding service returned HTTP {resp.status}"
                    return (await resp.json()).get("results", []) or [], None
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.error(f"City search failed: {e}")
            return [], f"City search failed: {e}"
