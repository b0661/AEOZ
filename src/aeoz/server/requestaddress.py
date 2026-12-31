"""Restrict browser writes to the address that served the page.

Browsers report the page's address in ``Origin`` or ``Sec-Fetch-Site``. A reverse proxy can pass
the public host through, or the application can compare it with its configured public URL.
"""

from collections.abc import Awaitable, Callable
from typing import Optional
from urllib.parse import urlsplit

from loguru import logger
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin_address(url: Optional[str]) -> Optional[tuple[str, int]]:
    """Return the host and effective port of an HTTP(S) URL, or ``None`` if it has neither."""
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        port = parsed.port or _DEFAULT_PORTS.get(parsed.scheme)
    except ValueError:
        return None
    return (parsed.hostname, port) if parsed.hostname and port else None


def _is_host(origin: tuple[str, int], host: str) -> bool:
    """Compare an origin with a Host header whose port may have been stripped by a proxy."""
    try:
        parsed = urlsplit(f"//{host.strip()}")
        return parsed.hostname == origin[0] and parsed.port in (None, origin[1])
    except ValueError:
        return False


def is_other_address(
    method: str, headers: Headers, public_url: Callable[[], Optional[str]] = lambda: None
) -> bool:
    """Tell whether a browser write came from a different address.

    Requests without browser origin headers, such as calls from integrations, are accepted.

    Args:
        method: HTTP method of the request.
        headers: Request headers.
        public_url: Configured public address, used when a proxy rewrites Host.

    Returns:
        ``True`` when the request should be refused.
    """
    if method in _SAFE_METHODS:
        return False
    if site := headers.get("Sec-Fetch-Site"):
        return site not in ("same-origin", "none")
    origin_header = headers.get("Origin")
    if origin_header is None:
        return False
    origin = _origin_address(origin_header)
    if origin is None:
        return True
    hosts = [headers.get("Host", ""), *headers.get("X-Forwarded-Host", "").split(",")]
    if any(_is_host(origin, host) for host in hosts):
        return False
    return origin != _origin_address(public_url())


class RequestAddressMiddleware:
    """Refuse writes from another address before dispatching application routes."""

    def __init__(
        self,
        app: ASGIApp,
        public_url: Callable[[], Optional[str]],
        refuse: Callable[[Request], Awaitable[Response]],
    ) -> None:
        """Create the middleware.

        Args:
            app: Wrapped ASGI application.
            public_url: Returns the configured public URL, if any.
            refuse: Builds the response for a refused request.
        """
        self.app = app
        self.public_url = public_url
        self.refuse = refuse

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse a cross-address write or pass the request to the application."""
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if is_other_address(scope["method"], headers, self.public_url):
                logger.warning(
                    "Refused a {} request from another address: origin {!r}, host {!r}",
                    scope["method"],
                    headers.get("Origin"),
                    headers.get("Host"),
                )
                response = await self.refuse(Request(scope))
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
