"""Colour helpers for the strip forecast: parsing and automatic contrast adaptation."""
import logging

from PIL import ImageColor

logger = logging.getLogger(__name__)


def parse_color(value, fallback='#000000'):
    """Accepts '#rrggbb', CSS/PIL colour names or RGB(A) tuples/lists."""
    if isinstance(value, (tuple, list)) and len(value) >= 3:
        return tuple(int(c) for c in value[:3])
    try:
        return ImageColor.getrgb(str(value))[:3]
    except (ValueError, TypeError) as e:
        logger.warning(f"Invalid strip colour {value!r} ({e}); using {fallback}")
        return ImageColor.getrgb(fallback)[:3]


def relative_luminance(rgb):
    """WCAG relative luminance (0 = black, 1 = white)."""
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix(a, b, t):
    """Linear blend: t=0 -> a, t=1 -> b."""
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def adapt_color(color, backgrounds, min_ratio, alpha=1.0):
    """Returns `color`, or the closest colour toward black/white that reaches `min_ratio`
    contrast against every background (taking the draw opacity `alpha` into account)."""
    def worst(c):
        return min(contrast_ratio(mix(bg, c, alpha), bg) for bg in backgrounds)

    if worst(color) >= min_ratio:
        return color
    mean_lum = sum(relative_luminance(bg) for bg in backgrounds) / len(backgrounds)
    target = (0, 0, 0) if mean_lum > 0.4 else (255, 255, 255)
    for step in range(1, 21):
        candidate = mix(color, target, step / 20)
        if worst(candidate) >= min_ratio:
            return candidate
    return target
