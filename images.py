"""Photo handling shared by campaign photos, update proofs and profile photos.

Every upload is checked with Pillow, re-saved as a clean JPEG (this removes hidden
data such as GPS position) and stored under a random name.
"""
import io
import re
import secrets

from PIL import Image, ImageOps, UnidentifiedImageError

import config

Image.MAX_IMAGE_PIXELS = 40_000_000
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_SIDE = 1600
NAME_RE = r"^[0-9a-f]{32}\.jpg$"


class PhotoError(ValueError):
    pass


def process_photo(file_storage, square=None):
    """Validate an uploaded picture and return clean JPEG bytes.

    square=400 crops the middle square and resizes it (used for profile photos).
    """
    label = file_storage.filename or "File"
    raw = file_storage.read(config.MAX_PHOTO_UPLOAD_BYTES + 1)
    if len(raw) > config.MAX_PHOTO_UPLOAD_BYTES:
        raise PhotoError(f"{label}: photo is larger than 8 MB.")
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ALLOWED_FORMATS:
            raise PhotoError(f"{label}: only JPG, PNG or WEBP photos are allowed.")
        img = ImageOps.exif_transpose(img)
        img.load()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError):
        raise PhotoError(f"{label}: this is not a valid photo.")
    img = img.convert("RGB")
    if square:
        img = ImageOps.fit(img, (square, square), Image.LANCZOS)
    else:
        img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85, optimize=True)
    return out.getvalue()


def save_bytes(data):
    """Store clean JPEG bytes under a random name and return that name."""
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = secrets.token_hex(16) + ".jpg"
    (config.UPLOAD_DIR / name).write_bytes(data)
    return name


def save_photo(file_storage, square=None):
    return save_bytes(process_photo(file_storage, square))


def delete_photo(name):
    """Remove a stored photo (ignores a missing file or an unexpected name)."""
    if name and re.match(NAME_RE, name):
        try:
            (config.UPLOAD_DIR / name).unlink()
        except OSError:
            pass
