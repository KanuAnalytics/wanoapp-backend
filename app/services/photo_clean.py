"""Photos cleaned as they arrive ("photo_clean" switch, off).

Pictures go to the public CDN exactly as the phone sent them. Checked on 4 Dec
(119 recent photo posts): 3 still carried the GPS position where they were
taken, 5 were iPhone HEIC files named .jpg (browsers other than Safari, and
WhatsApp previews, can't show them), and 1 in 5 was over 2 MB.

With the switch on, /video/upload rewrites a photo before it is stored when it
needs it:
  * it carries camera data (EXIF: GPS position, phone model, time), or
  * it isn't a JPEG a browser can show (HEIC, or a big PNG with no see-through
    parts), or
  * it is bigger than MAX_SIDE on its long side or MAX_BYTES on disk.
The rewrite is upright (the EXIF turn applied), at most MAX_SIDE on its long
side, JPEG at QUALITY, with no camera data at all. Everything else is stored
untouched: small clean JPEGs, animated GIFs, PNGs with see-through parts
(stickers, logos). If anything goes wrong the original is stored, as today:
an upload never fails because of this.
"""

import io
import logging
import os
import tempfile
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

SWITCH = "photo_clean"
MAX_SIDE = 2160          # sharp on any phone, with room to zoom; small copies are made from this
QUALITY = 85
MAX_BYTES = 1_500_000
MAX_PIXELS = 60_000_000  # decompression-bomb guard, as small_images

_heif_ready = False


def _open(path: str):
    global _heif_ready
    from PIL import Image
    if not _heif_ready:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:                             # noqa: BLE001 — HEIC just stays as it is
            logger.warning("pillow-heif unavailable; HEIC photos stored as sent")
        _heif_ready = True
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    return Image.open(path)


def _has_camera_data(im) -> bool:
    try:
        return len(im.getexif()) > 0
    except Exception:                                 # noqa: BLE001
        return False


def _see_through(im) -> bool:
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        try:
            alpha = im.convert("RGBA").getchannel("A")
            return alpha.getextrema()[0] < 255
        except Exception:                             # noqa: BLE001
            return True
    return False


def needs_clean(im, size: int) -> bool:
    fmt = (im.format or "").upper()
    if getattr(im, "n_frames", 1) > 1:
        return False                                  # animated: leave it
    if fmt == "PNG" and _see_through(im):
        return False                                  # sticker or logo: leave it
    if fmt not in ("JPEG", "MPO"):
        return fmt in ("HEIF", "HEIC", "AVIF", "PNG", "BMP", "TIFF", "WEBP")
    return _has_camera_data(im) or max(im.size) > MAX_SIDE or size > MAX_BYTES


def clean(path: str) -> Optional[str]:
    """A cleaned JPEG copy of the photo at `path` (a new temp file the caller
    removes), or None to store the original as it is."""
    try:
        size = os.path.getsize(path)
        with _open(path) as im:
            if not needs_clean(im, size):
                return None
            from PIL import ImageOps
            im.draft("RGB", (MAX_SIDE, MAX_SIDE))
            out = ImageOps.exif_transpose(im)
            out = out.convert("RGB")
            out.thumbnail((MAX_SIDE, MAX_SIDE))
            fd, new_path = tempfile.mkstemp(suffix=".jpg")
            with os.fdopen(fd, "wb") as f:
                # No exif= argument: nothing of the camera data is written.
                out.save(f, "JPEG", quality=QUALITY, optimize=True, progressive=True)
            return new_path
    except Exception:                                 # noqa: BLE001 — never fail an upload over this
        logger.warning("photo clean skipped", exc_info=True)
        return None


def jpg_name(filename: str) -> str:
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    return f"{stem}.jpg"


async def maybe_clean(db, path: str, filename: str) -> Tuple[str, str, Optional[str]]:
    """(path to store, filename to store it as, extra temp file to remove)."""
    from app.services import creator_push
    import asyncio
    if not await creator_push.on(db, SWITCH):
        return path, filename, None
    new_path = await asyncio.to_thread(clean, path)
    if not new_path:
        return path, filename, None
    return new_path, jpg_name(filename), new_path
