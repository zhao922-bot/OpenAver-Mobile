"""Decode a bounded in-memory working copy for Android Pillow without libwebp."""
import os

from PIL import features

from core.image_codec import image_media_type


class PortraitTooLarge(ValueError):
    pass


def decoded_webp(data, max_pixels):
    """Return a temporary JPEG, or None if the original works with Pillow."""
    if (os.environ.get("OPENAVER_MOBILE") != "1"
            or image_media_type(data) != "image/webp" or features.check("webp")):
        return None
    try:
        from java import jclass
        encoder = jclass("dev.openaver.mobile.ThumbnailEncoder")
        result = bytes(encoder.decodeWebpPortrait(bytes(data), max_pixels))
    except Exception as exc:
        raise OSError("WebP decoder failed") from exc
    if not result:
        raise PortraitTooLarge()
    if not result.startswith(b"\xff\xd8\xff"):
        raise OSError("Invalid decoded portrait")
    return result
