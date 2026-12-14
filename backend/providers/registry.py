"""Single source of truth for weather provider ids, labels, aliases and credentials."""
import importlib
import logging

logger = logging.getLogger(__name__)

# Each entry works like a C struct describing one provider.
#   credentials: config keys passed positionally to the provider constructor
#   primary:     True when the provider delivers hourly + daily forecasts (usable as main source)
PROVIDERS = {
    "metno": {
        "label": "MET Norway (Yr)", "module": "providers.provider_metno", "class": "MetNoProvider",
        "credentials": [], "primary": True, "aliases": ["met.no", "met_norway", "yr"],
        "note": "Global coverage, no API key required.",
    },
    "open-meteo": {
        "label": "Open-Meteo", "module": "providers.provider_openmeteo", "class": "OpenMeteoProvider",
        "credentials": [], "primary": True, "aliases": ["openmeteo", "open_meteo"],
        "note": "Global coverage, no API key required.",
    },
    "smhi": {
        "label": "SMHI", "module": "providers.provider_smhi", "class": "SMHIProvider",
        "credentials": [], "primary": True, "aliases": [],
        "note": "Nordic coverage only, no API key required.",
    },
    "openweathermap": {
        "label": "OpenWeatherMap", "module": "providers.provider_owm", "class": "OpenWeatherMapProvider",
        "credentials": ["openweathermap_api_key"], "primary": True, "aliases": ["owm"],
        "note": "Requires a One Call 3.0 API key.",
    },
    "meteomatics": {
        "label": "Meteomatics", "module": "providers.provider_meteomatics", "class": "MeteomaticsProvider",
        "credentials": ["meteomatics_username", "meteomatics_password"], "primary": True, "aliases": [],
        "note": "Requires a Meteomatics account.",
    },
    "google": {
        "label": "Google Weather", "module": "providers.provider_google", "class": "GoogleWeatherProvider",
        "credentials": ["google_api_key"], "primary": True, "aliases": ["google_weather"],
        "note": "Requires a Google Maps Platform API key.",
    },
    "aqicn": {
        "label": "AQICN (air quality)", "module": "providers.provider_aqicn", "class": "AQICNProvider",
        "credentials": ["aqicn_api_token"], "primary": False, "aliases": [],
        "note": "Air quality only; use as supplemental provider. Requires a token.",
    },
}

CREDENTIAL_LABELS = {
    "openweathermap_api_key": "OpenWeatherMap API key",
    "meteomatics_username": "Meteomatics username",
    "meteomatics_password": "Meteomatics password",
    "google_api_key": "Google API key",
    "aqicn_api_token": "AQICN token",
}

SUPPLEMENTAL_PARAMETERS = ['temp', 'feels_like', 'humidity', 'pressure', 'wind_speed', 'wind_gust',
                           'rain', 'uvi', 'aqi', 'aqi_pm25_avg']

ICON_PACKS = {"openweathermap": "OpenWeatherMap", "google": "Google", "meteomatics": "Meteomatics"}

_ALIAS_MAP = {alias: pid for pid, info in PROVIDERS.items() for alias in [pid, *info["aliases"]]}


def normalize_provider_id(name):
    """Maps any known spelling ('owm', 'AQICN', 'met.no') to the canonical id; unknown names pass through lowercased."""
    if not name:
        return ""
    key = str(name).strip().lower()
    return _ALIAS_MAP.get(key, key)


def is_configured_secret(value) -> bool:
    """False for empty values and the YOUR_*_HERE placeholders shipped in config.yaml."""
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    upper = text.upper()
    return not (upper.startswith("YOUR_") and upper.endswith("_HERE"))


def missing_credentials(provider_id, config):
    info = PROVIDERS.get(normalize_provider_id(provider_id))
    if not info:
        return []
    return [key for key in info["credentials"] if not is_configured_secret(config.get(key))]


def primary_provider_ids():
    return [pid for pid, info in PROVIDERS.items() if info["primary"]]


def secret_config_keys():
    return sorted({key for info in PROVIDERS.values() for key in info["credentials"]} | {"mqtt_password"})


def build_provider(provider_id, config, common_args):
    """Instantiates a provider; returns None (with a logged reason) when it cannot be used."""
    pid = normalize_provider_id(provider_id)
    info = PROVIDERS.get(pid)
    if not info:
        logger.error(f"Unknown weather provider '{provider_id}'. Known: {', '.join(PROVIDERS)}")
        return None
    missing = missing_credentials(pid, config)
    if missing:
        labels = ", ".join(CREDENTIAL_LABELS.get(k, k) for k in missing)
        logger.error(f"{info['label']} is not configured: missing {labels}.")
        return None
    try:
        module = importlib.import_module(info["module"])
        provider_cls = getattr(module, info["class"])
        credentials = [config.get(key) for key in info["credentials"]]
        return provider_cls(*credentials, **common_args)
    except Exception as e:
        logger.error(f"Could not initialise {info['label']}: {e}", exc_info=True)
        return None
