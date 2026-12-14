"""Photo storage for photo-frame mode: safe uploads, listing and deletion."""
import io
import logging
import os
import re

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.bmp', '.webp')
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._ -]+")


class PhotoError(ValueError):
    """Raised for user errors (bad file name, type or size); the message is safe to show in the UI."""


class PhotoLibrary:
    def __init__(self, photos_dir):
        self.photos_dir = os.path.abspath(photos_dir)
        os.makedirs(self.photos_dir, exist_ok=True)

    @staticmethod
    def sanitize_filename(filename: str) -> str:
        """Strips directories and unsafe characters; raises PhotoError if nothing usable is left."""
        name = os.path.basename(str(filename or "").replace("\\", "/")).strip()
        name = _UNSAFE_CHARS.sub("_", name).lstrip(".")
        stem, ext = os.path.splitext(name)
        if not stem or ext.lower() not in ALLOWED_EXTENSIONS:
            raise PhotoError(f"'{filename}': only {', '.join(ALLOWED_EXTENSIONS)} files are allowed.")
        return stem[:100] + ext.lower()

    def resolve(self, filename: str) -> str:
        """Absolute path of an existing photo; raises PhotoError for unknown or out-of-folder names."""
        name = os.path.basename(str(filename or ""))
        path = os.path.join(self.photos_dir, name)
        inside = os.path.dirname(os.path.realpath(path)) == os.path.realpath(self.photos_dir)
        if (not name.lower().endswith(ALLOWED_EXTENSIONS) or os.path.islink(path) or not inside
                or not os.path.isfile(path)):
            raise PhotoError(f"Photo '{filename}' not found.")
        return path

    def list(self):
        entries = []
        for name in sorted(os.listdir(self.photos_dir)):
            path = os.path.join(self.photos_dir, name)
            if name.lower().endswith(ALLOWED_EXTENSIONS) and os.path.isfile(path) and not os.path.islink(path):
                entries.append({"name": name, "size": os.path.getsize(path), "modified": int(os.path.getmtime(path))})
        return entries

    def _unique_name(self, name):
        stem, ext = os.path.splitext(name)
        candidate, counter = name, 1
        while os.path.exists(os.path.join(self.photos_dir, candidate)):
            candidate = f"{stem}-{counter}{ext}"
            counter += 1
        return candidate

    def save(self, filename: str, data: bytes) -> str:
        """Validates and stores an upload. Returns the stored file name."""
        name = self.sanitize_filename(filename)
        if not data:
            raise PhotoError(f"'{filename}' is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise PhotoError(f"'{filename}' is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        try:
            with Image.open(io.BytesIO(data)) as img:
                img.verify()
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError, EOFError) as e:
            raise PhotoError(f"'{filename}' is not a valid image ({e}).") from e
        name = self._unique_name(name)
        with open(os.path.join(self.photos_dir, name), "wb") as f:
            f.write(data)
        logger.info(f"Stored photo {name} ({len(data) // 1024} KB).")
        return name

    def delete(self, filename: str):
        path = self.resolve(filename)
        os.remove(path)
        logger.info(f"Deleted photo {os.path.basename(path)}.")
