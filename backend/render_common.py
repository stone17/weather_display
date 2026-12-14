"""Shared rendering helpers: fonts, icon loading and the default icon layout tables."""
import logging
import os

from PIL import Image, ImageFont

from icon_handling import download_and_cache_icon

try:
    from PIL.Image import Resampling
    LANCZOS_FILTER = Resampling.LANCZOS
except ImportError:  # Pillow < 9.1
    LANCZOS_FILTER = Image.LANCZOS

logger = logging.getLogger(__name__)

DEFAULT_ICON_DISPLAY_CONFIGS = {
    "daily_display": {
        "google": {"width": 60, "height": 60, "x_offset": 0, "y_offset": 20},
        "openweathermap": {"width": 100, "height": 100, "x_offset": -12, "y_offset": 5},
        "meteomatics": {"width": 100, "height": 100, "x_offset": -12, "y_offset": 5},
        "default": {"width": 80, "height": 80, "x_offset": -10, "y_offset": 10}
    },
    "daily_display_day_night": {
        "google": {"width": 38, "height": 38, "x_offset_day": 4, "x_offset_night": 46, "y_offset": 24},
        "openweathermap": {"width": 55, "height": 55, "x_offset_day": -10, "x_offset_night": 35, "y_offset": 16},
        "meteomatics": {"width": 55, "height": 55, "x_offset_day": -10, "x_offset_night": 35, "y_offset": 16},
        "default": {"width": 45, "height": 45, "x_offset_day": -2, "x_offset_night": 40, "y_offset": 20}
    },
    "current_display": {
        "google": {"width": 90, "height": 90, "x_offset": 0, "y_offset": 45},
        "openweathermap": {"width": 100, "height": 100, "x_offset": -15, "y_offset": 35},
        "meteomatics": {"width": 100, "height": 100, "x_offset": -15, "y_offset": 35},
        "default": {"width": 90, "height": 90, "x_offset": -10, "y_offset": 40}
    },
    "graph_icons": {
        "google_scale_factor": 0.8,
        "openweathermap_scale_factor": 1.0,
        "meteomatics_scale_factor": 1.0,
        "default_scale_factor": 1.0
    }
}

DEFAULT_COLORS = {
    'bg': (255, 255, 255),
    'text': (0, 0, 0),
    'blue': (0, 0, 200),
    'green': (0, 180, 0),
    'orange': (255, 140, 0),
    'grey': (100, 100, 100),
}

if os.name == 'nt':
    FONT_PATHS = {"regular": "arial.ttf", "bold": "arialbd.ttf"}
else:
    FONT_PATHS = {"regular": "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                  "bold": "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"}

FONT_SIZES = {"heading": 18, "temp": 36, "regular": 18, "small": 14}


def _resolve_bold_font_path():
    """Finds the configured bold TrueType font, falling back to matplotlib's bundled DejaVuSans-Bold."""
    candidate = FONT_PATHS["bold"]
    if os.path.exists(candidate):
        return candidate
    try:
        import matplotlib
        bundled = os.path.join(os.path.dirname(matplotlib.__file__), "mpl-data", "fonts", "ttf", "DejaVuSans-Bold.ttf")
        if os.path.exists(bundled):
            return bundled
    except ImportError:
        pass
    return candidate


def load_fonts():
    """Bold sans-serif TrueType fonts in the sizes the layout uses; PIL's default font when unavailable."""
    font_path = _resolve_bold_font_path()
    try:
        return {name: ImageFont.truetype(font_path, size) for name, size in FONT_SIZES.items()}
    except OSError as e:
        logger.warning(f"Font {font_path} not available ({e}); using the default bitmap font.")
        default = ImageFont.load_default()
        return {name: default for name in FONT_SIZES}


def icon_layout(app_config, section, provider):
    """Icon size/offset entry for one layout section and icon pack (falls back to 'default')."""
    all_configs = app_config.get('icon_configs') or DEFAULT_ICON_DISPLAY_CONFIGS
    table = all_configs.get(section) or DEFAULT_ICON_DISPLAY_CONFIGS[section]
    return table.get(provider) or table.get('default') or DEFAULT_ICON_DISPLAY_CONFIGS[section]['default']


def load_icon(icon_code, provider, project_root, icon_cache_path):
    """Returns the icon as an RGBA image, or None (reason logged) when it cannot be obtained."""
    if not icon_code or icon_code == 'na':
        return None
    path = download_and_cache_icon(icon_code, provider, project_root, icon_cache_dir=icon_cache_path)
    if not path:
        return None
    try:
        return Image.open(path).convert("RGBA")
    except (OSError, ValueError) as e:
        logger.warning(f"Could not load icon '{icon_code}' from {path}: {e}")
        return None
