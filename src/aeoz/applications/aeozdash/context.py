import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Awaitable, Callable, Iterator, Optional

from loguru import logger
from platformdirs import user_data_dir
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from aeoz.server.pathprefix import valid_path_prefix

# Home assistant token, if running under Home Assistant
HASSIO_TOKEN = os.environ.get("HASSIO_TOKEN")

# Root path without Ingress
ROOT_PATH = "/"

# Root path of the current request. Every visitor has an own one under Ingress.
_request_root_path: ContextVar[str] = ContextVar("request_root_path", default=ROOT_PATH)

# Cookie in which the browser keeps the resolved color mode, ``light`` or ``dark``: the color mode
# the visitor chose, or the one of the system for ``auto`` (see components/theme.py).
COLOR_MODE_COOKIE = "aeozdash_color_mode"

# Whether the current request renders in dark mode. Every visitor has an own color mode.
_dark_mode: ContextVar[bool] = ContextVar("dark_mode", default=False)

# AEOZdash path prefix
AEOZDASH_ROOT = "aeozdash/"

# Directory of the packaged assets
ASSETS_DIRECTORY = Path(__file__).parent / "assets"

# Directory to export files to, or to import files from
export_import_directory = (
    Path(os.environ.get("AEOZ_DATA_DIR", user_data_dir("AEOZ", False)))
    if not HASSIO_TOKEN
    else Path("/data")
)

# Directory of the user data AEOZdash keeps itself, e.g. the translation catalogues of the user:
# /data/aeozdash in the container and in Home Assistant, where /data persists. The AEOZ
# application does not handle it.
user_data_directory = export_import_directory / "aeozdash"


def _path_below(prefix: str, path: str) -> str:
    """Return the path of a request including the prefix, as ASGI expects it with a root path.

    Most proxies strip the prefix, some keep it. With a prefix such as `/aeozdash`, the start of the
    own routes, a stripped `/aeozdash/about` looks like a kept prefix. The prefix is only taken as
    kept there if the rest is a path of AEOZdash, too.

    Args:
        prefix: The path prefix without a trailing slash.
        path: The path the proxy requested.

    Returns:
        str: The path with the prefix.
    """
    own_root = f"/{AEOZDASH_ROOT}"
    if path == prefix or path.startswith(f"{prefix}/"):
        rest = path[len(prefix) :]
        is_own_path = rest in ("", "/", "/favicon.ico") or rest.startswith(own_root)
        if is_own_path or not path.startswith(own_root):
            return path
    return prefix + path


class IngressMiddleware(BaseHTTPMiddleware):
    """Middleware to handle Home Assistant Ingress path prefixes.

    This middleware enables FastHTML applications to work seamlessly both with
    and without Home Assistant Ingress. When deployed as a Home Assistant add-on
    with Ingress enabled, it automatically handles the path prefix routing.

    Home Assistant Ingress proxies add-on traffic through paths like
    `/api/hassio_ingress/<token>/`, which requires setting the application's
    root_path for correct URL generation. This middleware detects the Ingress
    path from the X-Forwarded-Prefix or X-Ingress-Path header and configures the request scope
    accordingly.

    When running standalone (development or direct access), the middleware
    passes requests through unchanged, allowing normal operation.

    Attributes:
        None

    Examples:
        >>> from aeoz.applications.aeozdash.components.html import FastHTML
        >>> from starlette.middleware import Middleware
        >>>
        >>> app = FastHTML(middleware=[Middleware(IngressMiddleware)])
        >>>
        >>> @app.get("/")
        >>> def home():
        ...     return "Hello World"

    Notes:
        - All htmx and route URLs should use relative paths (e.g., "/api/data")
        - The middleware automatically adapts to both Ingress and direct access
        - No code changes needed when switching between deployment modes
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Process the request and set root_path if running under Ingress.

        Args:
            request: The incoming Starlette Request object.
            call_next: Callable to invoke the next middleware or route handler.

        Returns:
            Response: The response from the application after processing.

        Note:
            Home Assistant supplies the Ingress path in X-Forwarded-Prefix or,
            on older versions, X-Ingress-Path. Invalid paths are ignored.
        """
        ingress_path = valid_path_prefix(
            request.headers.get("X-Forwarded-Prefix") or request.headers.get("X-Ingress-Path") or ""
        )

        # Otherwise, root_path remains empty (normal operation)
        if ingress_path:
            request.scope["root_path"] = ingress_path
            request.scope["path"] = _path_below(ingress_path, request.scope["path"])

        token = _request_root_path.set(ingress_path or ROOT_PATH)
        try:
            return await call_next(request)
        finally:
            _request_root_path.reset(token)


class ColorModeMiddleware(BaseHTTPMiddleware):
    """Take the color mode of every request from the cookie the browser keeps it in.

    The color mode is request-scoped like the display language: under Home Assistant Ingress
    several people with different color modes use the same AEOZdash. Without the cookie, e.g. on
    the very first request, the page renders in light mode. The response varies by the cookie, so
    a cache does not serve one visitor's plots to another.
    """

    async def dispatch(
        self, request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Set the color mode for the handler of the request.

        Args:
            request: The incoming request.
            call_next: The next middleware or the route handler.

        Returns:
            The response, with ``Vary: Cookie``.
        """
        with using_color_mode(request.cookies.get(COLOR_MODE_COOKIE) == "dark"):
            response = await call_next(request)
        if "immutable" in response.headers.get("cache-control", ""):
            return response
        response.headers.add_vary_header("Cookie")
        return response


def dark_mode() -> bool:
    """Return whether the current request renders in dark mode.

    Returns:
        bool: True in dark mode, False in light mode and outside of a request.
    """
    return _dark_mode.get()


@contextmanager
def using_color_mode(dark: bool) -> Iterator[None]:
    """Render in a color mode, for a request or outside of one, e.g. in a test.

    Args:
        dark: True for dark mode, False for light mode.
    """
    token = _dark_mode.set(dark)
    try:
        yield
    finally:
        _dark_mode.reset(token)


# Helper functions
def request_url_for(path: str, root_path: Optional[str] = None) -> str:
    """Generate a full URL including the root_path.

    Args:
        path: Relative path **inside the app** (e.g., "aeozdash/footer" or "aeozdash/assets/logo.png").
        root_path: Root path. Defaults to the one of the current request.

    Returns:
        str: Absolute URL including the root_path.
    """
    if root_path is None:
        root_path = _request_root_path.get()

    # Normalize root path
    root_path = root_path.rstrip("/") + "/"

    # Normalize path
    if path.startswith(root_path):
        # Strip root_path prefix
        path = path[len(root_path) :]

    # Remove leading / if any
    path = path.lstrip("/")

    # Strip AEOZDASH_ROOT if present
    if path.startswith(AEOZDASH_ROOT):
        path = path[len(AEOZDASH_ROOT) :]

    # Build final URL
    result = root_path + AEOZDASH_ROOT + path.lstrip("/")

    # Normalize accidental double slashes (except leading)
    while "//" in result[1:]:
        result = result.replace("//", "/")

    # The ingress path is a credential, do not log it
    logger.debug(f"URL for path '{path}'")

    return result


def display_parameters(data: Optional[dict], *names: str) -> dict:
    """Pick the parameters of a GET request that only select what is displayed.

    FastHTML passes the query to the handler like the data of a POST request. A link must never
    execute an action, so everything else is left out.

    Args:
        data (Optional[dict]): The request data.
        names (str): Names of the display parameters.

    Returns:
        dict: The display parameters the request has.
    """
    return {name: data[name] for name in names if name in data} if data else {}


def safe_asset_path(filepath: str) -> Path:
    """Return a safe filesystem path for an asset under assets/.

    This prevents directory traversal attacks by restricting paths to
    the assets folder.

    Args:
        filepath (str): Relative asset path requested by the client.

    Returns:
        Path: Absolute Path object pointing to the asset file.

    Raises:
        ValueError: If the filepath leads outside of the assets folder.
    """
    asset_path = (ASSETS_DIRECTORY / filepath).resolve()
    if not asset_path.is_relative_to(ASSETS_DIRECTORY.resolve()):
        raise ValueError(f"Forbidden file path: {filepath}")
    return asset_path
