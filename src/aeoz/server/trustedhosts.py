"""Optionally block DNS rebinding and framing of the AEOZ applications.

The AEOZ application and AEOZdash have no login. These settings limit two ways a foreign website
can use them in a browser: an untrusted host name resolving to the server, or a page embedding
AEOZdash in a frame.
"""

import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from loguru import logger
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from aeoz.server.serversettings import ServerCommonSettings


def _host_name(host: str) -> str:
    """Return the host name without port or final dot, in lower case."""
    try:
        return (urlsplit(f"//{host.strip()}").hostname or "").removesuffix(".")
    except ValueError:
        return ""


def is_trusted_host(host: str, settings: ServerCommonSettings) -> bool:
    """Whether a request may use this Host header to reach an application.

    IP addresses cannot be rebound. When a list is configured, other host names must be one of
    the local names, configured application or dashboard hosts, public URL hosts, or a listed name.

    Args:
        host: The request's ``Host`` header.
        settings: Shared server settings.

    Returns:
        ``True`` if the host is allowed or no trusted-host list is configured.
    """
    if settings.trusted_hosts is None:
        return True
    name = _host_name(host)
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    public_urls = (settings.aeoz.public_url, settings.aeozdash.public_url)
    trusted = [
        "localhost",
        socket.gethostname(),
        settings.aeoz.host,
        settings.aeozdash.host,
        *(urlsplit(url).netloc for url in public_urls if url),
        *settings.trusted_hosts,
    ]
    return bool(name) and name in map(_host_name, trusted)


class TrustedHostMiddleware:
    """Refuse requests to host names absent from the configured allow list."""

    def __init__(
        self,
        app: ASGIApp,
        settings: Callable[[], ServerCommonSettings],
        refuse: Callable[[Request], Awaitable[Response]],
    ) -> None:
        """Wrap an ASGI application.

        Args:
            app: The application receiving allowed requests.
            settings: Returns the current shared server settings.
            refuse: Builds the response for an unknown host.
        """
        self.app = app
        self.settings = settings
        self.refuse = refuse

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse an unknown host or pass the request to the application."""
        if scope["type"] == "http":
            host = Headers(scope=scope).get("Host", "")
            if not is_trusted_host(host, self.settings()):
                logger.warning("Refused a {} request to untrusted host {!r}", scope["method"], host)
                response = await self.refuse(Request(scope))
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class FrameAncestorsMiddleware:
    """Add the configured Content Security Policy for pages that may frame an application."""

    def __init__(self, app: ASGIApp, settings: Callable[[], ServerCommonSettings]) -> None:
        """Wrap an ASGI application.

        Args:
            app: The application whose responses receive the policy.
            settings: Returns the current shared server settings.
        """
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Add a frame-ancestors policy when configured."""
        origins = self.settings().frame_ancestors if scope["type"] == "http" else None
        if origins is None:
            await self.app(scope, receive, send)
            return
        policy = " ".join(["frame-ancestors 'self'", *origins])

        async def send_with_policy(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append("Content-Security-Policy", policy)
            await send(message)

        await self.app(scope, receive, send_with_policy)
