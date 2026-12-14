"""Shared test utilities: temporary project folders and form extraction from rendered HTML."""
import os
import shutil
import sys
import tempfile
from html.parser import HTMLParser

import yaml

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKEND_DIR = os.path.join(PROJECT_ROOT, "backend")
for path in (PROJECT_ROOT, BACKEND_DIR):
    if path not in sys.path:
        sys.path.insert(0, path)


def make_project(base_config=None, local_config=None, copy_base=True):
    """Creates a throw-away project root with config/, cache/ and photos/. Returns its path."""
    root = tempfile.mkdtemp(prefix="wd_test_")
    os.makedirs(os.path.join(root, "config"))
    base_path = os.path.join(root, "config", "config.yaml")
    if base_config is not None:
        with open(base_path, "w") as f:
            yaml.safe_dump(base_config, f)
    elif copy_base:
        shutil.copy(os.path.join(PROJECT_ROOT, "config", "config.yaml"), base_path)
    if local_config is not None:
        with open(os.path.join(root, "config", "config.local.yaml"), "w") as f:
            yaml.safe_dump(local_config, f)
    return root


def read_local(root):
    path = os.path.join(root, "config", "config.local.yaml")
    with open(path) as f:
        return yaml.safe_load(f) or {}


class FormExtractor(HTMLParser):
    """Collects what a browser would submit for <form id=form_id> (successful controls only)."""

    def __init__(self, form_id="settingsForm"):
        super().__init__(convert_charrefs=True)
        self.form_id = form_id
        self.in_form = 0
        self.in_template = 0
        self.fields = []
        self._select = None
        self._select_value = None
        self._select_first = None
        self._option_value = None
        self._textarea = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "template":
            self.in_template += 1
        if self.in_template:
            return
        if tag == "form" and a.get("id") == self.form_id:
            self.in_form += 1
            return
        if not self.in_form:
            return
        name = a.get("name")
        if tag == "input" and name and "disabled" not in a:
            kind = a.get("type", "text")
            if kind in ("checkbox", "radio"):
                if "checked" in a:
                    self.fields.append((name, a.get("value", "on")))
            elif kind not in ("file", "submit", "button", "image", "reset"):
                self.fields.append((name, a.get("value", "")))
        elif tag == "select" and name and "disabled" not in a:
            self._select, self._select_value, self._select_first = name, None, None
        elif tag == "option" and self._select:
            value = a.get("value")
            if self._select_first is None:
                self._select_first = value
            if "selected" in a and self._select_value is None:
                self._select_value = value

    def handle_endtag(self, tag):
        if tag == "template" and self.in_template:
            self.in_template -= 1
        elif tag == "form" and self.in_form:
            self.in_form -= 1
        elif tag == "select" and self._select:
            value = self._select_value if self._select_value is not None else self._select_first
            if value is not None:
                self.fields.append((self._select, value))
            self._select = None


def extract_form(html, form_id="settingsForm"):
    """Returns the form as the dict the API builds from it (repeated names become lists)."""
    parser = FormExtractor(form_id)
    parser.feed(html)
    data = {}
    for name, value in parser.fields:
        if name in data:
            data[name] = data[name] if isinstance(data[name], list) else [data[name]]
            data[name].append(value)
        else:
            data[name] = [value] if name.endswith("_details") or name.startswith("supp_params_") else value
    return data


class FakeProvider:
    """Offline stand-in for a WeatherProvider: 48 hours and 7 days of plausible data."""
    provider_name = "fake"

    def __init__(self, start=None):
        import time
        from weather_provider_base import DailyDataPoint, HourlyDataPoint
        start = int(start or time.time()) // 3600 * 3600
        self.current = {"dt": start, "temp": 12.0, "feels_like": 10.0, "humidity": 70, "wind_speed": 4.0,
                        "uvi": 2.0, "sunrise": start - 6 * 3600, "sunset": start + 6 * 3600,
                        "weather": [{"icon": "02d", "description": "few clouds"}]}
        self.hourly = [HourlyDataPoint(dt=start + h * 3600, temp=10 + (h % 12) - 4, feels_like=8 + (h % 12) - 4,
                                       pressure=1010 + h % 5, humidity=60, wind_speed=3 + h % 4, wind_gust=6 + h % 4,
                                       wind_deg=(h * 30) % 360, uvi=1.0, pop=0.2, rain_1h=0.4 * (h % 3),
                                       weather_icon="02d") for h in range(48)]
        self.daily = [DailyDataPoint(dt=start + d * 86400, temp_min=4 + d, temp_max=14 + d, rain=d * 0.5,
                                     wind_speed=3 + d, uvi=2, sunrise=start + d * 86400 - 6 * 3600,
                                     sunset=start + d * 86400 + 6 * 3600, weather_icon="01d",
                                     weather_icon_day="01d", weather_icon_night="01n") for d in range(7)]
        self.fetch_calls = []

    async def fetch_data(self, force_refresh=False):
        self.fetch_calls.append(force_refresh)
        return True

    def get_current_data(self):
        return self.current

    def get_hourly_data(self):
        return self.hourly

    def get_daily_data(self):
        return self.daily


def png_bytes(size=(64, 48), color=(200, 30, 30)):
    import io
    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()
