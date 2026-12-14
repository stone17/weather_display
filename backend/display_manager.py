"""Display update pipeline: generate content -> save preview -> dither for the panel -> optional push."""
import asyncio
import logging
import os
import struct

from PIL import Image

from create_weather_info import WeatherService
from display_drivers import create_driver
from photo_frame import PhotoFrameGenerator

logger = logging.getLogger(__name__)

# One display update at a time (scheduler, MQTT and the web UI may trigger concurrently).
_UPDATE_LOCK = asyncio.Lock()

SOURCE_FILENAME = "latest_source.png"
DITHERED_FILENAMES = {"png": "latest_dithered.png", "bmp8": "latest_dithered.bmp", "bmp24": "latest_dithered.bmp"}


def is_update_running() -> bool:
    return _UPDATE_LOCK.locked()


def write_atomically(path, writer):
    """Calls writer(tmp_path), then renames over `path`: readers (the ESP32 polling /image) never see a partial file."""
    tmp = f"{path}.tmp"
    try:
        writer(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def save_bmp_uncompressed(image: Image.Image, filepath: str):
    """Writes a P-mode image as an uncompressed 8-bit BMP (BI_RGB), which the ESP32 firmware can stream."""
    if image.mode != "P":
        raise ValueError(f"8-bit BMP needs a palette image, got mode {image.mode}")
    width, height = image.size
    row_stride = (width + 3) & ~3
    padding = b'\x00' * (row_stride - width)
    offset = 14 + 40 + 1024
    file_size = offset + row_stride * height

    bmp_header = struct.pack('<2sIHHI', b'BM', file_size, 0, 0, offset)
    dib_header = struct.pack('<IiiHHIIIIII', 40, width, height, 1, 8, 0, row_stride * height, 2835, 2835, 256, 0)

    raw_palette = (image.getpalette() or []) + [0] * 768
    palette = bytearray()
    for i in range(256):
        r, g, b = raw_palette[i * 3:i * 3 + 3]
        palette.extend((b, g, r, 0))

    pixels = image.tobytes()
    rows = bytearray()
    for y in range(height - 1, -1, -1):  # BMP rows are stored bottom-up
        rows.extend(pixels[y * width:(y + 1) * width])
        rows.extend(padding)

    with open(filepath, 'wb') as f:
        f.write(bmp_header + dib_header + bytes(palette) + bytes(rows))


class DisplayOrchestrator:
    def __init__(self, config, root_dir):
        self.config = config
        self.root_dir = root_dir
        self.cache_dir = os.path.join(root_dir, "cache")
        self.driver = create_driver(config)

    @property
    def source_path(self):
        return os.path.join(self.cache_dir, SOURCE_FILENAME)

    def saturation(self, mode="weather"):
        default = 2.5 if mode == "photo" else 1.5
        try:
            return float(self.config.get("saturation_boost", default))
        except (ValueError, TypeError) as e:
            logger.warning(f"Invalid saturation_boost ({e}); using {default}.")
            return default

    # --- public API ---
    async def update_display(self, specific_photo=None, force_refresh=False):
        """Full update cycle. Returns (success, message)."""
        if _UPDATE_LOCK.locked():
            logger.info("A display update is already running; waiting for it to finish.")
        async with _UPDATE_LOCK:
            mode = "photo" if specific_photo else self.config.get("display_mode", "weather")
            logger.info(f"Display update started (mode: {mode}, {self.driver.width}x{self.driver.height}).")
            img_rgb, error = await self._generate_content(mode, specific_photo, force_refresh)
            if img_rgb is None:
                return False, error or "Content generation failed"
            try:
                dithered = await asyncio.to_thread(self._render_outputs, img_rgb, None, self.saturation(mode))
            except (OSError, ValueError) as e:
                logger.error(f"Dithering/saving failed: {e}", exc_info=True)
                return False, f"Dithering failed: {e}"
            if self.config.get("enable_server_push", False):
                pushed, push_msg = await asyncio.to_thread(self._push, dithered)
                if not pushed:
                    return False, push_msg
            logger.info("Display updated successfully.")
            return True, "Display updated successfully"

    async def reprocess_dither(self, method=None, saturation_boost=None):
        """Re-dithers the last source image (quick dither test). Returns (success, message)."""
        if not os.path.exists(self.source_path):
            return False, "No source image yet: run an update first."
        mode = self.config.get("display_mode", "weather")
        saturation = self.saturation(mode) if saturation_boost is None else float(saturation_boost)
        async with _UPDATE_LOCK:
            try:
                img = await asyncio.to_thread(lambda: Image.open(self.source_path).convert("RGB"))
                await asyncio.to_thread(self._render_outputs, img, method, saturation, False)
            except (OSError, ValueError) as e:
                logger.error(f"Re-dithering failed: {e}", exc_info=True)
                return False, f"Re-dithering failed: {e}"
        return True, f"Applied {method or self.driver.dither_method} (saturation {saturation:.1f})"

    # --- steps ---
    async def _generate_content(self, mode, specific_photo, force_refresh):
        width, height = self.driver.width, self.driver.height
        if mode == "photo":
            generator = PhotoFrameGenerator(self.root_dir)
            img = await asyncio.to_thread(generator.generate_image, width, height,
                                          sort_mode=self.config.get("photo_sort_order", "random"),
                                          specific_filename=specific_photo)
            return img, None if img else "Photo could not be loaded (see log)."
        service = WeatherService(self.config, self.root_dir)
        img = await service.generate_image(width, height, self.driver.get_rendering_colors(), force_refresh=force_refresh)
        return img, service.last_error

    def _render_outputs(self, img_rgb, method, saturation, save_source=True):
        """Saves the RGB preview and the dithered output in the configured format (blocking).
        Returns the dithered (P-mode) image."""
        os.makedirs(self.cache_dir, exist_ok=True)
        if img_rgb.size != (self.driver.width, self.driver.height):
            img_rgb = img_rgb.resize((self.driver.width, self.driver.height), Image.Resampling.LANCZOS)
        if save_source:
            write_atomically(self.source_path, lambda tmp: img_rgb.save(tmp, format="PNG"))
        dithered = self.driver.dither(img_rgb, method, saturation_boost=saturation)
        self._save_dithered(dithered)
        return dithered

    def _save_dithered(self, img):
        fmt = self.config.get("output_format", "png")
        if fmt not in DITHERED_FILENAMES:
            logger.warning(f"Unknown output format '{fmt}', using png.")
            fmt = "png"
        path = os.path.join(self.cache_dir, DITHERED_FILENAMES[fmt])
        if fmt == "bmp8":
            write_atomically(path, lambda tmp: save_bmp_uncompressed(img, tmp))
        elif fmt == "bmp24":
            write_atomically(path, lambda tmp: img.convert("RGB").save(tmp, format="BMP"))
        else:
            write_atomically(path, lambda tmp: img.save(tmp, format="PNG"))
        # Only after the new file is in place: remove the output of the previous format.
        for name in set(DITHERED_FILENAMES.values()) - {DITHERED_FILENAMES[fmt]}:
            stale = os.path.join(self.cache_dir, name)
            if os.path.exists(stale):
                os.remove(stale)
        logger.info(f"Saved dithered image ({fmt}) to {path}")

    def _push(self, dithered):
        """Legacy HTTP push to the Waveshare ESP32 loader (blocking). Returns (success, message)."""
        server_ip = self.config.get("server_ip")
        if not server_ip:
            logger.warning("ESP push is enabled but no ESP IP address is configured.")
            return False, "ESP push enabled but no IP address configured"
        import upload
        try:
            raw_data, w, h = list(dithered.getdata()), dithered.width, dithered.height  # palette indices
            logger.info(f"Pushing image to ESP at {server_ip}...")
            if upload.upload_processed_data(raw_data, w, h, server_ip, upload.DEFAULT_UPLOAD_URL):
                return True, "Pushed"
            return False, f"Push to ESP at {server_ip} failed (see log)"
        except (OSError, ValueError) as e:
            logger.error(f"Push failed: {e}", exc_info=True)
            return False, f"Push to ESP failed: {e}"
