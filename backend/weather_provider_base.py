import json
import os
import logging
from datetime import datetime, timedelta, timezone
from abc import ABC, abstractmethod
from typing import Optional
from dataclasses import dataclass, asdict, is_dataclass

logger = logging.getLogger("WeatherService")

# --- Constants ---
CACHE_DURATION_MINUTES = 60
DEFAULT_CACHE_FILENAME_SUFFIX = "_weather_data_cache.json"

# --- Common Helper Functions ---
def parse_iso_time(iso_time_str):
    if not iso_time_str: return 0
    try:
        if '+' not in iso_time_str and 'Z' not in iso_time_str: iso_time_str += '+00:00'
        elif 'Z' in iso_time_str: iso_time_str = iso_time_str.replace('Z', '+00:00')
        if '.' in iso_time_str:
            base_time, fractional = iso_time_str.split('.')[:2]
            iso_time_str = f"{base_time}.{fractional[:6]}+{iso_time_str.split('+')[-1]}"
        return int(datetime.fromisoformat(iso_time_str).timestamp())
    except (ValueError, TypeError) as e:
        logger.warning(f"Could not parse ISO time {iso_time_str!r}: {e}")
        return 0

def parse_google_date(date_obj):
    if not date_obj: return 0
    try:
        dt_obj = datetime(date_obj.get('year'), date_obj.get('month'), date_obj.get('day'), 0, 0, 0, tzinfo=timezone.utc)
        return int(dt_obj.timestamp())
    except (ValueError, TypeError) as e:
        logger.warning(f"Could not parse Google date {date_obj!r}: {e}")
        return 0

def calculate_feels_like(temp_c: Optional[float], wind_speed_ms: Optional[float] = 0.0, humidity: Optional[float] = None) -> Optional[float]:
    """
    Calculates apparent / 'feels like' temperature (°C) from air temperature (°C),
    10m wind speed (m/s), and relative humidity (%).
    - T <= 10°C and wind > 1.34 m/s (4.8 km/h): JAG/TI Wind Chill (used by MET Norway / Yr.no, SMHI, NWS).
    - 10°C < T < 20°C and wind > 1.34 m/s: Smooth roll-off of wind chill to avoid step discontinuities on graphs.
    - T >= 26.7°C (80°F) and RH >= 40%: NOAA Rothfusz Heat Index.
    """
    if temp_c is None:
        return None
    try:
        t = float(temp_c)
        v_ms = float(wind_speed_ms) if wind_speed_ms is not None else 0.0
        v_kmh = max(0.0, v_ms * 3.6)

        if t <= 10.0 and v_kmh > 4.8:
            v_pow = v_kmh ** 0.16
            wc = 13.12 + 0.6215 * t - 11.37 * v_pow + 0.3965 * t * v_pow
            return round(min(t, wc), 1)
        elif 10.0 < t < 20.0 and v_kmh > 4.8:
            v_pow = v_kmh ** 0.16
            wc_10 = 13.12 + 0.6215 * 10.0 - 11.37 * v_pow + 0.3965 * 10.0 * v_pow
            cooling_10 = max(0.0, 10.0 - wc_10)
            return round(t - cooling_10 * ((20.0 - t) / 10.0), 1)
        elif t >= 26.7 and humidity is not None and float(humidity) >= 40.0:
            rh = float(humidity)
            t_f = (t * 9.0 / 5.0) + 32.0
            hi_f = (
                -42.379
                + 2.04901523 * t_f
                + 10.14333127 * rh
                - 0.22475541 * t_f * rh
                - 0.00683783 * t_f * t_f
                - 0.05481717 * rh * rh
                + 0.00122874 * t_f * t_f * rh
                + 0.00085282 * t_f * rh * rh
                - 0.00000199 * t_f * t_f * rh * rh
            )
            hi_c = (hi_f - 32.0) * 5.0 / 9.0
            return round(max(t, hi_c), 1)
        return round(t, 1)
    except (ValueError, TypeError, OverflowError) as e:
        logger.warning(f"Could not compute feels-like for temp={temp_c!r} wind={wind_speed_ms!r} rh={humidity!r}: {e}")
        return temp_c

# --- Data Structures ---
@dataclass
class HourlyDataPoint:
    dt: int = 0
    temp: Optional[float] = None
    temp_p10: Optional[float] = None
    temp_p90: Optional[float] = None
    feels_like: Optional[float] = None
    pressure: Optional[float] = None
    humidity: Optional[int] = None
    dew_point: Optional[float] = None
    uvi: Optional[float] = None
    clouds: Optional[int] = None
    visibility: Optional[int] = None
    wind_speed: Optional[float] = None
    wind_deg: Optional[int] = None
    wind_gust: Optional[float] = None
    weather_id: Optional[int] = None
    weather_main: Optional[str] = None
    weather_description: Optional[str] = None
    weather_icon: Optional[str] = None
    weather_icon_day: Optional[str] = None
    weather_icon_night: Optional[str] = None
    pop: Optional[float] = None
    rain_1h: Optional[float] = None
    snow_1h: Optional[float] = None

@dataclass
class DailyDataPoint:
    dt: int = 0 
    sunrise: Optional[int] = None
    sunset: Optional[int] = None
    moonrise: Optional[int] = None
    moonset: Optional[int] = None
    moon_phase: Optional[float] = None
    summary: Optional[str] = None
    
    # Temp
    temp_day: Optional[float] = None
    temp_min: Optional[float] = None
    temp_max: Optional[float] = None
    temp_night: Optional[float] = None
    temp_eve: Optional[float] = None   # Restored for SMHI
    temp_morn: Optional[float] = None  # Restored for SMHI
    
    # Feels Like
    feels_like_day: Optional[float] = None
    feels_like_night: Optional[float] = None
    feels_like_eve: Optional[float] = None  # Restored for SMHI
    feels_like_morn: Optional[float] = None # Restored for SMHI
    
    pressure: Optional[float] = None
    humidity: Optional[int] = None
    dew_point: Optional[float] = None
    wind_speed: Optional[float] = None
    wind_deg: Optional[int] = None
    wind_gust: Optional[float] = None
    weather_id: Optional[int] = None
    weather_main: Optional[str] = None
    weather_description: Optional[str] = None
    weather_icon: Optional[str] = None
    weather_icon_day: Optional[str] = None
    weather_icon_night: Optional[str] = None
    clouds: Optional[int] = None
    pop: Optional[float] = None
    precipitation: Optional[float] = None
    rain: Optional[float] = None
    snow: Optional[float] = None
    uvi: Optional[float] = None
    aqi_pm25_avg: Optional[int] = None

# A failed fetch may reuse cached data up to this age (the panel otherwise keeps an older image anyway).
MAX_FALLBACK_AGE = timedelta(hours=6)

# --- Base Class ---
class WeatherProvider(ABC):
    def __init__(self, lat, lon, provider_id_for_cache, **kwargs):
        self.lat = lat
        self.lon = lon
        project_root_path = kwargs.get("project_root_path", os.getcwd())
        cache_duration_cfg = kwargs.get("cache_duration_minutes", CACHE_DURATION_MINUTES)
        try:
            cache_minutes = float(cache_duration_cfg)
        except (TypeError, ValueError) as e:
            logger.warning(f"Invalid cache_duration_minutes {cache_duration_cfg!r} ({e}); using {CACHE_DURATION_MINUTES}.")
            cache_minutes = CACHE_DURATION_MINUTES
        self.cache_duration = timedelta(minutes=cache_minutes)
        # Identifies *what* was fetched (location + supplemental merge); a cache built for
        # another location or parameter set must never be served.
        self.cache_signature = kwargs.get("cache_signature") or build_cache_signature(lat, lon)
        
        cache_filename = f"{provider_id_for_cache.lower().replace(' ', '_').replace('-', '_')}{DEFAULT_CACHE_FILENAME_SUFFIX}"
        self.cache_file = os.path.join(project_root_path, "cache", cache_filename)
        os.makedirs(os.path.dirname(self.cache_file), exist_ok=True)

        self._data = None
        self.supplemental_providers_info = []
        self.provider_name = "UnknownProvider"

    def _is_cache_valid(self):
        if not os.path.exists(self.cache_file): return False
        try:
            return (datetime.now() - datetime.fromtimestamp(os.path.getmtime(self.cache_file))) < self.cache_duration
        except OSError as e:
            logger.warning(f"Could not stat cache file {self.cache_file}: {e}")
            return False

    def _load_from_cache(self):
        if not os.path.exists(self.cache_file):
            return False
        try:
            with open(self.cache_file, 'r') as f: cached_content = json.load(f)
            if cached_content.get('cached_provider_name') != self.provider_name: return False
            if cached_content.get('cache_signature') != self.cache_signature:
                logger.info(f"Ignoring {self.provider_name} cache: location or supplemental settings changed.")
                return False
            weather_data = cached_content.get('weather_data')
            if isinstance(weather_data, dict):
                weather_data['hourly'] = [HourlyDataPoint(**h) for h in weather_data.get('hourly', [])]
                weather_data['daily'] = [DailyDataPoint(**d) for d in weather_data.get('daily', [])]
                self._data = weather_data
                logger.info(f"Using cached data for {self.provider_name}.")
                return True
            return False
        except Exception as e:
            logger.error(f"Cache load error {self.provider_name}: {e}")
            return False

    def _cache_age(self):
        try:
            return datetime.now() - datetime.fromtimestamp(os.path.getmtime(self.cache_file))
        except OSError:
            return None

    def _fallback_to_cache(self, force_refresh):
        """After a failed fetch: reuse recent cached data, unless the user explicitly asked for fresh data."""
        if force_refresh:
            logger.error(f"{self.provider_name}: fresh data was requested and the fetch failed; not using cached data.")
            return False
        age = self._cache_age()
        if age is None or age > MAX_FALLBACK_AGE:
            logger.error(f"{self.provider_name}: no cached data recent enough to fall back to.")
            return False
        if self._load_from_cache():
            logger.warning(f"{self.provider_name}: showing cached data from {int(age.total_seconds() // 60)} min ago.")
            return True
        return False

    def _save_to_cache(self, data, signature=None):
        if not data: return
        try:
            import copy
            serializable = copy.deepcopy(data)
            serializable['hourly'] = [asdict(h) if is_dataclass(h) else h for h in serializable.get('hourly', [])]
            serializable['daily'] = [asdict(d) if is_dataclass(d) else d for d in serializable.get('daily', [])]
            with open(self.cache_file, 'w') as f:
                json.dump({'cached_provider_name': self.provider_name, 'cache_signature': signature or self.cache_signature,
                           'weather_data': serializable}, f, indent=4)
        except Exception as e: logger.error(f"Cache save error: {e}")

    def _merge_supplemental_data(self, supplemental_data, parameters):
        if not self._data or not supplemental_data: return
        logger.info(f"Merging {parameters} from supplemental...")
        if 'current' in supplemental_data and 'current' in self._data:
            for p in parameters: 
                if p in supplemental_data['current']: self._data['current'][p] = supplemental_data['current'][p]
        sup_h_map = {h.dt: h for h in supplemental_data.get('hourly', [])}
        for h in self._data.get('hourly', []):
            if h.dt in sup_h_map:
                for p in parameters:
                    if hasattr(sup_h_map[h.dt], p): setattr(h, p, getattr(sup_h_map[h.dt], p))
        sup_d_map = {datetime.fromtimestamp(d.dt, timezone.utc).strftime('%Y-%m-%d'): d for d in supplemental_data.get('daily', [])}
        for d in self._data.get('daily', []):
            d_str = datetime.fromtimestamp(d.dt, timezone.utc).strftime('%Y-%m-%d')
            if d_str in sup_d_map:
                for p in parameters:
                    if hasattr(sup_d_map[d_str], p): setattr(d, p, getattr(sup_d_map[d_str], p))

    @abstractmethod
    async def _fetch_from_api(self): pass

    async def fetch_data(self, force_refresh: bool = False):
        if not force_refresh and self._is_cache_valid() and self._load_from_cache(): return True
        logger.info(f"Fetching API data for {self.provider_name}...")
        try:
            data = await self._fetch_from_api()
            if data:
                self._data = data
                merged = []
                for sup in self.supplemental_providers_info:
                    logger.info(f"Fetching supplemental {sup['instance'].provider_name}...")
                    if await sup['instance'].fetch_data(force_refresh=force_refresh):
                        self._merge_supplemental_data(sup['instance'].get_all_data(), sup['parameters'])
                        merged.append((sup.get('id', sup['instance'].provider_name), sup['parameters']))
                    else:
                        logger.warning(f"Supplemental {sup['instance'].provider_name} delivered no data; it is retried on the next update.")
                signature = None
                if len(merged) < len(self.supplemental_providers_info):
                    # Record what was really merged so the next update does not accept this cache as complete.
                    signature = build_cache_signature(self.lat, self.lon, merged)
                self._save_to_cache(self._data, signature)
                return True
            logger.error(f"{self.provider_name} returned no data.")
        except Exception as e:
            logger.error(f"{self.provider_name} fetch failed: {e}", exc_info=True)
        return self._fallback_to_cache(force_refresh)

    def get_current_data(self): return self._data.get('current') if self._data else None
    def get_hourly_data(self): return self._data.get('hourly') if self._data else None
    def get_daily_data(self): return self._data.get('daily') if self._data else None
    def get_all_data(self): return self._data

# --- Cache signature ---
def build_cache_signature(lat, lon, supplemental=None):
    """JSON-serialisable description of a fetch; stored in and compared against the cache file."""
    def _round(v):
        try: return round(float(v), 4)
        except (TypeError, ValueError): return v
    return {
        "lat": _round(lat), "lon": _round(lon),
        "supplemental": [[name, sorted(params)] for name, params in (supplemental or [])],
    }


# --- Factory ---
def get_weather_provider(config, project_root_path_from_caller):
    """Builds the configured primary provider with its supplemental providers attached."""
    from providers.registry import build_provider, normalize_provider_id, PROVIDERS

    p_name = normalize_provider_id(config.get("weather_provider", "metno"))
    lat = config.get("latitude")
    lon = config.get("longitude")
    if lat is None or lon is None:
        raise ValueError("Latitude and Longitude must be defined in config.")
    lat, lon = float(lat), float(lon)

    supplemental = []
    for sup in config.get("supplemental_providers", []) or []:
        s_name = normalize_provider_id(sup.get("provider_name", ""))
        if s_name and s_name != p_name:
            supplemental.append((s_name, list(sup.get("parameters", []) or [])))

    base_args = {
        "lat": lat, "lon": lon,
        "project_root_path": project_root_path_from_caller,
        "cache_duration_minutes": config.get("cache_duration_minutes", 60),
    }
    # Build the supplementals first: only those that can run belong in the cache signature, so adding
    # a missing API key later invalidates a cache that was fetched without that provider.
    supplemental_info = []
    for s_name, params in supplemental:
        s_inst = build_provider(s_name, config, {
            **base_args, "provider_id_for_cache": s_name,
            "cache_signature": build_cache_signature(lat, lon),
        })
        if s_inst is None:
            logger.warning(f"Skipping supplemental provider '{s_name}'.")
            continue
        supplemental_info.append({'id': s_name, 'instance': s_inst, 'parameters': params})

    compound_cache_id = "_".join([p_name] + [name for name, _ in supplemental])
    active = [(info['id'], info['parameters']) for info in supplemental_info]
    provider = build_provider(p_name, config, {
        **base_args, "provider_id_for_cache": compound_cache_id,
        "cache_signature": build_cache_signature(lat, lon, active),
    })
    if provider is None:
        return None
    if not PROVIDERS.get(p_name, {}).get("primary", True):
        logger.warning(f"{PROVIDERS[p_name]['label']} has no hourly/daily forecast; use it as a supplemental provider.")
    provider.supplemental_providers_info.extend(supplemental_info)
    return provider
