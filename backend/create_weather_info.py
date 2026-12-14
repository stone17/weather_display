"""Fetches weather data and renders it into an RGB image."""
import asyncio
import logging
import os
import sys

import yaml

# Ensure backend directory is in python path
backend_dir = os.path.dirname(os.path.abspath(__file__))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from image_generator import generate_weather_image
from weather_data_parser import WeatherData
from weather_provider_base import get_weather_provider

logger = logging.getLogger(__name__)


class WeatherService:
    def __init__(self, config, root_dir):
        self.config = config
        self.root_dir = root_dir
        self.last_error = None

    def _sanitize_config(self):
        """Coerces values that may have been stored as strings into the types the providers expect."""
        for coord in ('latitude', 'longitude'):
            if self.config.get(coord) is not None:
                try:
                    self.config[coord] = float(self.config[coord])
                except (ValueError, TypeError) as e:
                    logger.error(f"Invalid {coord} {self.config[coord]!r}: {e}")
        try:
            self.config['cache_duration_minutes'] = int(self.config.get('cache_duration_minutes', 60))
        except (ValueError, TypeError) as e:
            logger.warning(f"Invalid cache_duration_minutes ({e}); using 60.")
            self.config['cache_duration_minutes'] = 60
        graph_cfg = self.config.get('graph_24h_forecast_config')
        if isinstance(graph_cfg, dict) and 'graph_time_range_hours' in graph_cfg:
            try:
                graph_cfg['graph_time_range_hours'] = int(graph_cfg['graph_time_range_hours'])
            except (ValueError, TypeError) as e:
                logger.warning(f"Invalid graph_time_range_hours ({e}); using 24.")
                graph_cfg['graph_time_range_hours'] = 24

    def _fail(self, message):
        self.last_error = message
        logger.error(message)
        return None

    async def generate_image(self, width, height, color_palette, force_refresh=False):
        """Returns the rendered RGB image or None; the reason is in `last_error`."""
        self._sanitize_config()
        try:
            provider = get_weather_provider(self.config, self.root_dir)
        except ValueError as e:
            return self._fail(f"Weather provider configuration error: {e}")
        if provider is None:
            return self._fail(f"Weather provider '{self.config.get('weather_provider', '?')}' could not be initialised (see log).")

        if not await provider.fetch_data(force_refresh=force_refresh):
            return self._fail(f"Could not fetch weather data from {provider.provider_name} and no cached data is available.")

        wdata = WeatherData(
            provider.get_current_data(), provider.get_hourly_data(), provider.get_daily_data(),
            self.config.get("temperature_unit", "C"),
            graph_config=self.config.get("graph_24h_forecast_config", {}),
            lat=self.config.get("latitude"), lon=self.config.get("longitude"),
        )
        icon_cache = os.path.join(self.root_dir, "cache", "icon_cache")
        os.makedirs(icon_cache, exist_ok=True)

        # Matplotlib/PIL work and icon downloads are blocking: keep them off the event loop.
        img = await asyncio.to_thread(
            generate_weather_image, wdata, None, self.config, self.root_dir,
            icon_cache_path=icon_cache, color_palette=color_palette, width=width, height=height,
        )
        if img is None:
            return self._fail("The provider returned too little data to render the display.")
        return img


def load_configuration(base_path, local_path=None):
    """Loads the main configuration file merged with a local override file (used by CLI scripts)."""
    config = {}
    try:
        if os.path.exists(base_path):
            with open(base_path, 'r') as f:
                config = yaml.safe_load(f) or {}
        if local_path and os.path.exists(local_path):
            with open(local_path, 'r') as f:
                config.update(yaml.safe_load(f) or {})
        return config
    except (OSError, yaml.YAMLError) as e:
        logger.error(f"Error loading configuration: {e}")
        return None
