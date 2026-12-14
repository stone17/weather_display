"""Hardware display drivers: each panel knows its resolution, colour palette and rendering colours."""
from abc import ABC, abstractmethod

from PIL import Image

from dither import DitherProcessor, PALETTE_ACEP_7_RGB, PALETTE_SPECTRA_6_RGB


class BaseDisplayDriver(ABC):
    """Common behaviour: resize to the panel and quantise to the panel's own palette."""
    palette = PALETTE_ACEP_7_RGB

    def __init__(self, width: int, height: int, dither_method: str = "floyd_steinberg"):
        self.width = int(width)
        self.height = int(height)
        self.dither_method = dither_method

    def create_ditherer(self) -> DitherProcessor:
        return DitherProcessor(palette=self.palette)

    def dither(self, img: Image.Image, method: str = None, saturation_boost: float = 1.0) -> Image.Image:
        """Quantises an RGB image to this panel's palette (P-mode result)."""
        return self.create_ditherer().process(img, method or self.dither_method, saturation_boost=saturation_boost)

    @abstractmethod
    def get_rendering_colors(self) -> dict:
        """Returns the logical colour map (bg/text/blue/green/orange/grey) optimised for this panel."""


class SevenColorDriver(BaseDisplayDriver):
    """Waveshare 5.65" / 7.3" ACeP 7-colour panels (soft legacy colours look best after dithering)."""
    palette = PALETTE_ACEP_7_RGB

    def get_rendering_colors(self) -> dict:
        return {
            'bg': (255, 255, 255),
            'text': (50, 50, 50),
            'blue': (0, 0, 200),
            'green': (0, 180, 0),
            'orange': (255, 140, 0),
            'grey': (100, 100, 100),
        }


class SpectraE6Driver(BaseDisplayDriver):
    """reTerminal E1002 Spectra E6 panel: 6 colours, no orange.

    Uses exact palette colours so thin text is not dithered; 'orange' accents are drawn in red
    because the panel cannot show orange (the firmware would otherwise map it to another ink).
    """
    palette = PALETTE_SPECTRA_6_RGB

    def __init__(self, width=800, height=480, dither_method="floyd_steinberg"):
        super().__init__(width, height, dither_method)

    def get_rendering_colors(self) -> dict:
        black, white, _yellow, red, blue, green = PALETTE_SPECTRA_6_RGB
        return {
            'bg': white,
            'text': black,
            'blue': blue,
            'green': green,
            'orange': red,
            'grey': (128, 128, 128),  # dithers to a black/white mix
        }


# Hardware profiles, like C structs: one entry per supported panel.
#   width/height None = user defined (generic)
HARDWARE_PROFILES = {
    "spectra_e6": {"label": "reTerminal E1002 Spectra E6", "width": 800, "height": 480,
                   "driver": SpectraE6Driver, "formats": ["bmp8", "bmp24"]},
    "waveshare_73": {"label": 'Waveshare 7.3" ACeP', "width": 800, "height": 480,
                     "driver": SevenColorDriver, "formats": ["png", "bmp8", "bmp24"]},
    "waveshare_565": {"label": 'Waveshare 5.65" ACeP', "width": 600, "height": 448,
                      "driver": SevenColorDriver, "formats": ["png", "bmp8", "bmp24"]},
    "generic": {"label": "Generic (custom size)", "width": None, "height": None,
                "driver": SevenColorDriver, "formats": ["png", "bmp8", "bmp24"]},
}
DEFAULT_GENERIC_SIZE = (600, 448)


def resolve_dimensions(config: dict):
    """(width, height) for the configured hardware profile; generic uses display_width/height."""
    profile = HARDWARE_PROFILES.get(config.get("hardware_profile", "generic"), HARDWARE_PROFILES["generic"])
    if profile["width"]:
        return profile["width"], profile["height"]
    try:
        width = int(config.get("display_width", DEFAULT_GENERIC_SIZE[0]))
        height = int(config.get("display_height", DEFAULT_GENERIC_SIZE[1]))
    except (TypeError, ValueError):
        width, height = DEFAULT_GENERIC_SIZE
    return max(16, width), max(16, height)


def create_driver(config: dict) -> BaseDisplayDriver:
    profile = HARDWARE_PROFILES.get(config.get("hardware_profile", "generic"), HARDWARE_PROFILES["generic"])
    width, height = resolve_dimensions(config)
    return profile["driver"](width, height, dither_method=config.get("dithering_method", "floyd_steinberg"))


def format_warning(config: dict):
    """Human readable hint when the output format does not suit the selected panel."""
    hw = config.get("hardware_profile", "generic")
    fmt = config.get("output_format", "png")
    profile = HARDWARE_PROFILES.get(hw)
    if profile and fmt not in profile["formats"]:
        return f"{profile['label']} firmware expects a BMP image; output format is '{fmt}'."
    return None
