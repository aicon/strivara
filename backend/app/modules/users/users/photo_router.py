"""Public, token-gated route that serves a user's profile photo.

Replaces the two unauthenticated paths this blob used to be reachable through: a
``StaticFiles`` mount over the user-images directory, and
``GET /user_images/{user_img}``. Both addressed the file as ``{user_id}.{ext}``,
so walking ``1.png``, ``2.png``, … enumerated every user's photo without
authenticating.

Intentionally **unauthenticated** so it works in an ``<img src>`` tag; the
capability is the signed ``t`` token minted by :mod:`signing` whenever a user
record is serialized. That deliberately allows any viewer who legitimately sees
the user — a follower, a feed reader, a visitor to a shared activity — to render
the avatar, while removing the ability to enumerate ids.
"""

from typing import Annotated, Any

import jasil.runtime as platform_runtime
from fastapi import APIRouter, HTTPException, Query, Response, status

import core.logger as core_logger
import modules.users.users.avatar as users_avatar
import modules.users.users.signing as users_signing

logger = core_logger.get_logger(__name__)

router = APIRouter()

# Browser cache for the (stable, signed) photo URL, in seconds.
_CACHE_MAX_AGE = 3600

# Query value that selects the small WebP avatar instead of the original file.
_AVATAR_VARIANT = "avatar"

# Stored extensions, probed in turn because the row holds only the key the
# upload wrote and older rows may carry any allowed extension. The generated
# avatar key is ``{id}.avatar.webp`` and is not part of this list.
_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


@router.get(
    "/{user_id}/photo",
    responses={200: {"content": {"image/*": {}}}},
)
def read_user_photo(
    user_id: int,
    token: Annotated[str, Query(alias="t", description="Signed photo access token")],
    variant: Annotated[
        str | None,
        Query(description="Set to `avatar` for the 160px WebP variant."),
    ] = None,
) -> Response:
    """Serve a user's profile photo when the signed token is valid.

    Args:
        user_id: The user whose photo to serve.
        token: The signed access token (``?t=``) minted at serialization time.
        variant: ``avatar`` serves the small WebP. Anything else serves the
            original upload.

    Returns:
        The image bytes.

    Raises:
        HTTPException: 404 when the token is invalid/forged or no photo exists
            (a 404 — rather than 403 — avoids confirming the user id).
    """
    if not users_signing.verify_user_image_token(user_id, token):
        # Security-relevant: a forged token, or one replayed against another
        # user. Logged at warning so a probing pattern is visible.
        logger.warning(
            "Rejected a user photo request with an invalid signed token",
            extra=core_logger.context(user_id=user_id),
        )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User photo not found")

    storage = platform_runtime.get_active_platform().storage
    if variant == _AVATAR_VARIANT:
        return _avatar_response(storage, user_id)

    for extension, content_type in _CONTENT_TYPES.items():
        data = storage.get(users_signing.USER_IMAGE_STORAGE_AREA, f"{user_id}{extension}")
        if data is not None:
            return _image_response(data, content_type)

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User photo not found")


def _image_response(data: bytes, content_type: str) -> Response:
    """Wrap image bytes in the private cache response used by this route.

    Args:
        data: Image body.
        content_type: Response media type.

    Returns:
        The HTTP response.
    """
    return Response(
        content=data,
        media_type=content_type,
        headers={"Cache-Control": f"private, max-age={_CACHE_MAX_AGE}"},
    )


def _stored_original(storage: Any, user_id: int) -> tuple[bytes, str] | None:
    """Return the first stored original photo for ``user_id``.

    Args:
        storage: Active storage provider.
        user_id: The user whose original photo to read.

    Returns:
        The original bytes and media type, or ``None`` when nothing is stored.
    """
    for extension, content_type in _CONTENT_TYPES.items():
        data = storage.get(users_signing.USER_IMAGE_STORAGE_AREA, f"{user_id}{extension}")
        if data is not None:
            return data, content_type
    return None


def _avatar_response(storage: Any, user_id: int) -> Response:
    """Serve the stored avatar, building it from the original when needed.

    Args:
        storage: Active storage provider.
        user_id: The user whose avatar to serve.

    Returns:
        The WebP avatar, or the original photo when it cannot be re-encoded.

    Raises:
        HTTPException: 404 when the user has no stored photo.
    """
    key = users_avatar.avatar_storage_key(user_id)
    area = users_signing.USER_IMAGE_STORAGE_AREA
    cached = storage.get(area, key)
    if cached is not None:
        return _image_response(cached, users_avatar.AVATAR_CONTENT_TYPE)

    original = _stored_original(storage, user_id)
    if original is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User photo not found")
    original_bytes, content_type = original

    try:
        avatar = users_avatar.render_avatar_webp(original_bytes)
    except Exception:
        logger.warning(
            "Could not encode an avatar for an existing profile photo",
            extra=core_logger.context(user_id=user_id),
        )
        return _image_response(original_bytes, content_type)

    storage.save(area, key, avatar, users_avatar.AVATAR_CONTENT_TYPE)
    return _image_response(avatar, users_avatar.AVATAR_CONTENT_TYPE)
