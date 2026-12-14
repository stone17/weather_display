"""Loads config.yaml + the user override file and persists settings changed in the web UI."""
import copy
import logging
import os
import threading

import yaml

from config_form_parser import parse_settings_form
from providers.registry import normalize_provider_id

logger = logging.getLogger(__name__)

# Keys written by older versions that must not live in the user file any more.
LEGACY_LEAKED_KEYS = {"lat", "lon", "city_name", "graph_series", "std_leg_enabled", "std_leg_frame",
                      "strip_form_present", "hardware"}


class ConfigManager:
    """Base config (`config.yaml`) overlaid by the user file (`config.local.yaml` or $USER_CONFIG_PATH)."""

    def __init__(self, config_path, local_path=None):
        self.base_path = config_path
        if local_path is None:
            local_path = os.getenv("USER_CONFIG_PATH")
        if not local_path:
            name, ext = os.path.splitext(os.path.basename(config_path))
            local_path = os.path.join(os.path.dirname(config_path), f"{name}.local{ext}")
        self.local_path = local_path
        self.data = {}
        self._lock = threading.Lock()
        self.reload()

    # --- loading ---
    @staticmethod
    def _read_yaml(path):
        if not os.path.exists(path):
            return {}
        try:
            with open(path, 'r') as f:
                content = yaml.safe_load(f)
            if content is None:
                return {}
            if not isinstance(content, dict):
                logger.error(f"Config file {path} does not contain a mapping; ignoring it.")
                return {}
            return content
        except (OSError, yaml.YAMLError) as e:
            logger.error(f"Could not read config file {path}: {e}")
            return {}

    def reload(self):
        data = self._read_yaml(self.base_path)
        local = self._read_yaml(self.local_path)
        if "hardware" in data and "hardware_profile" not in data:
            data["hardware_profile"] = data.pop("hardware")
        data.update(local)
        self.data = self.normalize(data)
        return self.data

    @staticmethod
    def normalize(data: dict) -> dict:
        """Migrates legacy spellings in memory so the UI and backend see canonical values."""
        if "hardware" in data:
            data.setdefault("hardware_profile", data["hardware"])
            data.pop("hardware")
        if data.get("weather_provider"):
            data["weather_provider"] = normalize_provider_id(data["weather_provider"])
        for sup in data.get("supplemental_providers") or []:
            if isinstance(sup, dict) and sup.get("provider_name"):
                sup["provider_name"] = normalize_provider_id(sup["provider_name"])

        graph_cfg = data.get('graph_24h_forecast_config')
        if isinstance(graph_cfg, dict):
            if "y_axis_tick_bins" in data:
                graph_cfg.setdefault("y_axis_tick_bins", data["y_axis_tick_bins"])
            for s in graph_cfg.get('series', []) or []:
                if s.get('parameter') == 'wind_gusts':
                    s['parameter'] = 'wind_gust'
                    if s.get('legend_label') == 'Gusts':
                        s['legend_label'] = 'Gust'
                if s.get('series2_param_name') == 'wind_gusts':
                    s['series2_param_name'] = 'wind_gust'
        data.pop("y_axis_tick_bins", None)
        return data

    def snapshot(self) -> dict:
        """Deep copy for consumers that mutate config while rendering."""
        return copy.deepcopy(self.data)

    # --- saving ---
    def update_from_form(self, form_data: dict):
        """Applies a settings form post. Returns a list of validation warnings (empty when all valid)."""
        updates, warnings = parse_settings_form(form_data, self.data)
        for warning in warnings:
            logger.warning(f"Settings: {warning}")
        if updates:
            self.save_local(updates)
        return warnings

    def save_local(self, updates: dict):
        """Merges `updates` into the user override file. Raises OSError if it cannot be written."""
        with self._lock:
            current = self._read_yaml(self.local_path)
            current.update(updates)
            for key in LEGACY_LEAKED_KEYS | {"y_axis_tick_bins"}:
                current.pop(key, None)
            current = self.normalize(current)
            directory = os.path.dirname(self.local_path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            tmp_path = f"{self.local_path}.tmp"
            try:
                with open(tmp_path, 'w') as f:
                    yaml.safe_dump(current, f, sort_keys=False, allow_unicode=True)
                os.replace(tmp_path, self.local_path)
            except (OSError, yaml.YAMLError) as e:
                logger.error(f"Could not save settings to {self.local_path}: {e}")
                raise
        self.reload()
