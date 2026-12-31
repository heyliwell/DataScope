"""Bounded validation and on-demand image evidence for the desktop and engine."""

import base64
import binascii
from io import BytesIO
import re
import struct
import warnings

from PIL import Image

from .models import MAX_IMAGE_BYTES, MAX_IMAGE_PIXELS

INVALID_BASE64_CHAR = re.compile(r"[^A-Za-z0-9+/]")
IMAGE_REASONS = {
    "NULL": "图片字段为空值。",
    "EMPTY": "图片字段为空字符串。",
    "BASE64_INVALID": "Base64 字符或填充不符合要求。",
    "BYTE_LIMIT": "解码数据超过 2 MiB。",
    "FORMAT_UNSUPPORTED": "图片格式超出 PNG 和 JPEG。",
    "DECODE_FAILED": "无法识别或完整读取图片。",
    "PIXEL_LIMIT": "图片画布超过 4,000,000 像素。",
}


class ImageDecoder:
    def check(self, value: str | None) -> str | None:
        reason, _ = self._inspect(value, preview=False)
        return reason

    def thumbnail(self, value: str | None) -> tuple[bytes | None, str]:
        reason, png = self._inspect(value, preview=True)
        if reason is not None:
            return None, IMAGE_REASONS[reason]
        return png, ""

    def _inspect(self, value: str | None, preview: bool) -> tuple[str | None, bytes | None]:
        if value is None:
            return "NULL", None
        if value == "":
            return "EMPTY", None
        padding = len(value) - len(value.rstrip("="))
        if (len(value) % 4 != 0 or padding > 2
                or INVALID_BASE64_CHAR.search(value, 0, len(value) - padding)):
            return "BASE64_INVALID", None
        if len(value) // 4 * 3 - padding > MAX_IMAGE_BYTES:
            return "BYTE_LIMIT", None
        try:
            payload = base64.b64decode(value, validate=True)
        except (binascii.Error, ValueError):
            return "BASE64_INVALID", None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(payload)) as image:
                    if image.format not in ("PNG", "JPEG"):
                        return "FORMAT_UNSUPPORTED", None
                    if image.width * image.height > MAX_IMAGE_PIXELS:
                        return "PIXEL_LIMIT", None
                    image.verify()
                png = None
                with Image.open(BytesIO(payload)) as image:
                    for frame in range(getattr(image, "n_frames", 1)):
                        image.seek(frame)
                        image.load()
                        if frame == 0 and preview:
                            png = self._preview_png(image)
                return None, png
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            return "PIXEL_LIMIT", None
        except (OSError, ValueError, SyntaxError, EOFError, struct.error, IndexError):
            return "DECODE_FAILED", None

    @staticmethod
    def _preview_png(source: Image.Image) -> bytes:
        stream = BytesIO()
        with source.convert("RGBA") as image:
            image.thumbnail((300, 138), Image.Resampling.LANCZOS)
            image.save(stream, "PNG")
        return stream.getvalue()
