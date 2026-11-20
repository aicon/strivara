"""Small WebP avatar derived from a stored profile photo.

The original upload stays as ``{user_id}.{ext}``. Avatars are a separate
``{user_id}.avatar.webp`` object, at most 160 pixels on the long edge, so a
list or navbar does not download the full photo. The signed photo token is
unchanged; only the bytes behind ``variant=avatar`` differ.
"""

import io

from PIL import Image, ImageOps

# Longest edge of the served avatar. The file size depends on the photo.
AVATAR_MAX_EDGE = 160
AVATAR_CONTENT_TYPE = "image/webp"
_AVATAR_SUFFIX = ".avatar.webp"
_WEBP_QUALITY = 80
_WEBP_METHOD = 6


def avatar_storage_key(user_id: int) -> str:
    """Return the storage key of a user's generated avatar.

    Args:
        user_id: The user the avatar belongs to.

    Returns:
        The key ``{user_id}.avatar.webp``.
    """
    return f"{user_id}{_AVATAR_SUFFIX}"


def render_avatar_webp(data: bytes) -> bytes:
    """Shrink image bytes to a WebP avatar of at most 160 by 160 pixels.

    Args:
        data: The original uploaded image.

    Returns:
        WebP bytes. The image keeps its aspect ratio.

    Raises:
        Exception: When the bytes are not a decodable image. Callers decide
            whether that fails the request.
    """
    with Image.open(io.BytesIO(data)) as image:
        oriented = ImageOps.exif_transpose(image)
        frame = oriented.convert("RGBA")
        frame.thumbnail((AVATAR_MAX_EDGE, AVATAR_MAX_EDGE), Image.Resampling.LANCZOS)
        # Flatten transparency onto white so the WebP is a plain photo.
        background = Image.new("RGB", frame.size, (255, 255, 255))
        background.paste(frame, mask=frame.getchannel("A"))
        output = io.BytesIO()
        background.save(output, format="WEBP", quality=_WEBP_QUALITY, method=_WEBP_METHOD)
        return output.getvalue()
