"""Reject writes while the instance is a read-only demo."""

from collections.abc import Awaitable, Callable

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

import core.config as core_config

READ_ONLY_CODE = "DEMO_MODE_READ_ONLY"
READ_ONLY_DETAIL = "Demo mode is read-only. Changes are disabled."

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Session endpoints a visitor needs in order to look around. Everything else
# that writes — including signup, uploads, and provider sync — stays closed.
_WRITE_ALLOWLIST = frozenset(
    {
        f"{core_config.ROOT_PATH}/auth/login",
        f"{core_config.ROOT_PATH}/auth/refresh",
        f"{core_config.ROOT_PATH}/auth/logout",
    }
)


def _is_allowed(method: str, path: str) -> bool:
    """Whether this request may proceed while demo mode is on."""
    if method in _SAFE_METHODS:
        return True
    normalized = path.rstrip("/") or "/"
    return method == "POST" and normalized in _WRITE_ALLOWLIST


class DemoReadOnlyMiddleware(BaseHTTPMiddleware):
    """Block data-changing requests when ``DEMO_MODE`` is enabled."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Pass reads and the session allow-list through; refuse every other write."""
        if not core_config.settings.DEMO_MODE:
            return await call_next(request)
        if _is_allowed(request.method.upper(), request.url.path):
            return await call_next(request)
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"code": READ_ONLY_CODE, "detail": READ_ONLY_DETAIL},
        )
