import base64
import binascii
import io

from PIL import Image, UnidentifiedImageError


MAX_SIGNATURE_BYTES = 100_000


def signature_bytes(value: str) -> bytes | None:
    if (
        len(value) > MAX_SIGNATURE_BYTES * 4 // 3 + 32
        or not value.startswith("data:image/png;base64,")
    ):
        return None
    try:
        image = base64.b64decode(value.partition(",")[2], validate=True)
    except (binascii.Error, ValueError):
        return None
    if not image.startswith(b"\x89PNG\r\n\x1a\n") or len(image) > MAX_SIGNATURE_BYTES:
        return None
    try:
        with Image.open(io.BytesIO(image)) as decoded:
            if decoded.format != "PNG":
                return None
            decoded.verify()
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    return image
