import argparse
import os
import sys
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

import psutil
import uvicorn
from loguru import logger
from starlette.background import BackgroundTask
from starlette.middleware import Middleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.footer import Footer
from aeoz.applications.aeozdash.components.html import (
    Base,
    Div,
    FastHTML,
    Meta,
    Script,
    to_xml,
)
from aeoz.applications.aeozdash.components.page import DashboardPageLoader, Page

# helpers
from aeoz.applications.aeozdash.components.plot import (
    BOKEHJS_FILENAME,
    BOKEHJS_FILEPATH,
    BokehJS,
)
from aeoz.applications.aeozdash.components.theme import aeozdash_headers
from aeoz.applications.aeozdash.components.widgets import Success
from aeoz.applications.aeozdash.context import (
    ColorModeMiddleware,
    IngressMiddleware,
    safe_asset_path,
)

# Pages
from aeoz.applications.aeozdash.pages import (
    about,
    admin,
    adminaeozdashconfig,
    adminrunlogs,
    admintranslations,
    configuration,
    control,
    plan,
    prediction,
    profile,
)
from aeoz.applications.aeozdash.pages.about import About
from aeoz.applications.aeozdash.pages.wizard import page as wizard_page
from aeoz.applications.aeozdash.pages.wizard import pvphone
from aeoz.applications.aeozdash.pages.wizard.page import Wizard
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    N_,
    LanguageMiddleware,
    languages,
    tr,
)
from aeoz.applications.aeozdash.viewstate import VisitorView, VisitorViews
from aeoz.core.coreabc import get_config
from aeoz.core.logabc import LOGGING_LEVELS
from aeoz.core.logging import (
    logging_track_config,
    logging_until_configured,
    uvicorn_log_config,
)
from aeoz.core.version import __version__
from aeoz.server.requestaddress import RequestAddressMiddleware
from aeoz.server.server import (
    get_default_host,
    switch_user,
    wait_for_port_free,
)
from aeoz.server.trustedhosts import FrameAncestorsMiddleware, TrustedHostMiddleware
from aeoz.utils.stringutil import str2bool

# Config is the EOS configuration
# Config uses sysv args for initialisation
# sysv host and port is set for AEOZdash but expected to be set for the AEOZ application
logging_until_configured()
config_eos = get_config(init=True)


# ------------------------------------
# Logging configuration at import time
# ------------------------------------

logger.remove()
logging_track_config(config_eos, "logging", None, None)
config_eos.track_nested_value("/logging", logging_track_config)


# ----------------------------
# Safe argparse at import time
# ----------------------------

parser = argparse.ArgumentParser(description="Start AEOZdash server.")

parser.add_argument(
    "--host",
    type=str,
    help="Host for the AEOZdash server (default: value from config)",
)
parser.add_argument(
    "--port",
    type=int,
    help="Port for the AEOZdash server (default: value from config)",
)
parser.add_argument(
    "--aeoz-host",
    type=str,
    help="Host of the AEOZ application (default: value from config)",
)
parser.add_argument(
    "--aeoz-port",
    type=int,
    help="Port of the AEOZ application (default: value from config)",
)
parser.add_argument(
    "--log_level",
    type=str,
    default="INFO",
    help='Log level for the server. Options: "critical", "error", "warning", "info", "debug", "trace" (default: "INFO")',
)
parser.add_argument(
    "--access_log",
    type=str2bool,
    default=False,
    help="Enable or disable access logging. Options: True or False (default: False)",
)
parser.add_argument(
    "--reload",
    type=str2bool,
    default=False,
    help="Enable or disable auto-reload. Useful for development. Options: True or False (default: False)",
)
parser.add_argument(
    "--run_as_user",
    type=str,
    help="The unprivileged user account the AEOZdash server shall run if started in root-level.",
)


# Command line arguments
args: argparse.Namespace
args_unknown: list[str]
args, args_unknown = parser.parse_known_args()


# -----------------------------
# Prepare config at import time
# -----------------------------

# Set EOS config to actual environment variable & config file content
try:
    config_eos.reset_settings()
except ValueError:
    # get_config() reported the invalid value. AEOZdash runs with the default configuration like
    # the AEOZ application, so that the user can see and correct it.
    logger.warning("The configuration file holds an invalid value and is not in use.")

# Setup parameters from args, config_eos and default
# Remember parameters in config
config_aeozdash = {}

# Setup AEOZdash logging level - first to have the other logging messages logged
# - log level
if args and args.log_level is not None:
    config_aeozdash["log_level"] = args.log_level.upper()
else:
    config_aeozdash["log_level"] = "info"
# Ensure log_level from command line is in config settings
if config_aeozdash["log_level"] in LOGGING_LEVELS:
    # Setup console logging level using nested value
    # - triggers logging configuration by logging_track_config
    config_eos.set_nested_value("logging/console_level", config_aeozdash["log_level"])
    logger.debug(
        f"logging/console_level configuration set by argument to {config_aeozdash['log_level']}"
    )

# Setup AEOZ application host
if args and args.aeoz_host:
    config_aeozdash["aeoz_host"] = args.aeoz_host
elif config_eos.server.aeoz.host:
    config_aeozdash["aeoz_host"] = str(config_eos.server.aeoz.host)
else:
    config_aeozdash["aeoz_host"] = get_default_host()

# Setup AEOZ application port
if args and args.aeoz_port:
    config_aeozdash["aeoz_port"] = args.aeoz_port
elif config_eos.server.aeoz.port:
    config_aeozdash["aeoz_port"] = config_eos.server.aeoz.port
else:
    config_aeozdash["aeoz_port"] = 8603

# - AEOZdash host
if args and args.host:
    config_aeozdash["aeozdash_host"] = args.host
elif config_eos.server.aeozdash.host:
    config_aeozdash["aeozdash_host"] = str(config_eos.server.aeozdash.host)
else:
    config_aeozdash["aeozdash_host"] = get_default_host()

# - AEOZdash port
if args and args.port:
    config_aeozdash["aeozdash_port"] = args.port
elif config_eos.server.aeozdash.port:
    config_aeozdash["aeozdash_port"] = config_eos.server.aeozdash.port
else:
    config_aeozdash["aeozdash_port"] = 8604

# - access log
if args and args.access_log:
    config_aeozdash["access_log"] = args.access_log
else:
    config_aeozdash["access_log"] = False

# - reload
if args is None and args.reload is None:
    config_aeozdash["reload"] = False
else:
    config_aeozdash["reload"] = args.reload


# ---------------------
# Prepare FastHTML app
# ---------------------


async def _refuse_other_address(request: Request) -> Response:
    """Return a translated error response for a browser write from another address."""
    del request
    return Response(
        tr(
            "AEOZdash refused this request because the browser sent it from another address. "
            "Behind a reverse proxy, pass on the Host header or set "
            "'server.aeozdash.public_url'."
        ),
        status_code=403,
        media_type="text/plain",
    )


async def _refuse_unknown_host(request: Request) -> Response:
    """Return a translated error response for a request to an untrusted host name."""
    del request
    return Response(
        tr(
            "AEOZdash does not know this host name. Add it to 'server.trusted_hosts', "
            "or open AEOZdash by its IP address."
        ),
        status_code=403,
        media_type="text/plain",
    )


# The favicon for AEOZdash
favicon_filepath = Path(__file__).parent.joinpath("assets/favicon/favicon.ico")
if not favicon_filepath.exists():
    raise ValueError(f"Does not exist {favicon_filepath}")


# Add Bokeh headers and the AEOZdash theme with the vendored, inlined frontend libraries
hdrs = (
    BokehJS(),
    *aeozdash_headers(),
    # Keep the scroll position when a control on the page replaces the page content.
    # Without this the content is shorter for a moment (plots not yet rendered,
    # sections closed) and the browser clamps the scroll position to the bottom.
    Script("""
    (function () {
        let saved = null;
        function scroller(el) {
            for (let e = el.parentElement; e; e = e.parentElement) {
                const overflowY = getComputedStyle(e).overflowY;
                if (overflowY === "auto" || overflowY === "scroll") return e;
            }
            return document.scrollingElement;
        }
        document.addEventListener("htmx-before-swap", (evt) => {
            const target = evt.detail.ctx.target;
            const elt = evt.detail.ctx.sourceElement;
            saved = null;
            // Only for controls inside the page content, navigation still starts at the top
            if (!target || target.id !== "page-content" || !elt || !target.contains(elt)) return;
            const s = scroller(target);
            saved = { target: target, s: s, top: s.scrollTop };
            target.style.minHeight = target.offsetHeight + "px";
        });
        document.addEventListener("htmx-after-settle", () => {
            if (!saved) return;
            const { target, s, top } = saved;
            saved = null;
            s.scrollTop = top;
            // Give the plots time to render before the content may shrink again
            setTimeout(() => { target.style.minHeight = ""; }, 1500);
        });
    })();
    """),
    Meta(name="referrer", content="same-origin"),
    Script("""
    document.addEventListener("htmx-response-error", (event) => {
        if (event.detail.ctx.response.status === 403) alert(event.detail.ctx.text);
    });
    """),
)


def _open_dashboard_tab(request: Request) -> Any:
    """Open bookmarked tab paths in the dashboard while htmx requests only the content."""
    path = request.scope["path"]
    if (
        request.method == "GET"
        and path in DASHBOARD_ITEMS.values()
        and "text/html" in request.headers.get("accept", "")
        and request.headers.get("hx-request") != "true"
    ):
        return get_aeozdash(request, page=path)
    return None


# The AEOZdash application
app: FastHTML = FastHTML(
    before=_open_dashboard_tab,
    title="AEOZdash",  # Default page title
    hdrs=hdrs,  # Additional FT elements to add to <HEAD>
    htmx=False,  # htmx 4 and fasthtml-js are inlined from the vendored assets by aeozdash_headers()
    htmx4=True,
    surreal=False,  # surreal.js and css-scope-inline are not used and would load from a CDN
    middleware=[
        Middleware(FrameAncestorsMiddleware, settings=lambda: config_eos.server),
        Middleware(IngressMiddleware),
        Middleware(LanguageMiddleware),
        Middleware(
            TrustedHostMiddleware,
            settings=lambda: config_eos.server,
            refuse=_refuse_unknown_host,
        ),
        Middleware(
            RequestAddressMiddleware,
            public_url=lambda: config_eos.server.aeozdash.public_url,
            refuse=_refuse_other_address,
        ),
        Middleware(ColorModeMiddleware),
        Middleware(GZipMiddleware, minimum_size=1000, compresslevel=4),
    ],
    secret_key=os.getenv("AEOZ_SERVER__AEOZDASH_SESSKEY"),  # Signing key for sessions
)


logger.info(
    "FastHTML application: id={}, middleware={}",
    id(app),
    [f"{m.cls.__module__}.{m.cls.__qualname__}" for m in app.user_middleware],
)


# View state of the visitors, by the visitor id in their session
visitor_views = VisitorViews()


def visitor_view(request: Request) -> VisitorView:
    """View state of the visitor of a request.

    Args:
        request (Request): The incoming FastHTML request, with its session.
    """
    return visitor_views.view(request.session)


# What the routes of the shell and of all pages share: the client of the AEOZ application and the
# view state of the visitors (ADR 0029)
page_services = PageServices(
    aeoz=AeozClient(config_aeozdash["aeoz_host"], config_aeozdash["aeoz_port"]),
    visitor_view=visitor_view,
)


def _set_restart_option(arguments: list[str], option: str, value: str) -> None:
    """Set or append one AEOZdash command-line option for the next process."""
    for index, argument in enumerate(arguments):
        if argument == option and index + 1 < len(arguments):
            arguments[index + 1] = value
            return
        if argument.startswith(f"{option}="):
            arguments[index] = f"{option}={value}"
            return
    arguments.extend((option, value))


def _restart_aeozdash_process() -> None:
    """Replace this AEOZdash process with one using the saved local listener settings."""
    arguments = list(sys.argv)
    _set_restart_option(arguments, "--host", str(config_eos.server.aeozdash.host))
    _set_restart_option(arguments, "--port", str(config_eos.server.aeozdash.port))
    logger.info("Restarting AEOZdash in place.")
    os.execve(sys.executable, [sys.executable, *arguments], os.environ.copy())  # noqa: S606


# -------------------------------------------------------------------
# Routes
# -------------------------------------------------------------------


@app.get("/favicon.ico")
def get_aeozdash_favicon(request: Request):  # type: ignore
    """Get the AEOZdash favicon.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        FileResponse: The favicon file.
    """
    return FileResponse(path=favicon_filepath)


# Pages of the dashboard: name of the tab, path. The first page the dashboard opens is About.
DASHBOARD_ITEMS: dict[str, str] = {
    N_("Plan"): "/aeozdash/plan",
    N_("Prediction"): "/aeozdash/prediction",
    N_("Config"): "/aeozdash/configuration",
    N_("Profiles"): "/aeozdash/profile",
    N_("Control"): "/aeozdash/control",
    N_("Setup"): "/aeozdash/wizard",
    N_("Admin"): "/aeozdash/admin",
    N_("About"): "/aeozdash/about",
}
START_PAGE = "/aeozdash/about"


@app.get("/")
def get_aeozdash(request: Request, page: str = ""):  # type: ignore
    """Serve the main AEOZdash page with navigation links.

    Args:
        request (Request): The incoming FastHTML request.
        page (str): Path of the page to open, one of ``DASHBOARD_ITEMS``; default the About
            page. Another value is ignored. The other parameters of the request go to the
            page, e.g. the search of the Config page that a pushed URL of the history holds.

    Returns:
        Page: The main dashboard page with navigation links and footer.
    """
    root_path: str = request.scope.get("root_path", "")
    if page not in DASHBOARD_ITEMS.values():
        page = START_PAGE
    items = {tr(name): path for name, path in DASHBOARD_ITEMS.items()}
    title = next(name for name, path in items.items() if path == page)
    page_params = urlencode(
        [(key, value) for key, value in request.query_params.multi_items() if key != "page"]
    )

    return (
        Base(href=f"{root_path}/") if root_path else None,
        Page(
            title,
            items,
            About(page_services.aeoz)
            if page == START_PAGE
            else DashboardPageLoader(f"{page}?{page_params}" if page_params else page),
            Footer(page_services.aeoz, request.url.hostname or "localhost", api_link=not root_path),
            "/aeozdash/footer",
        ),
    )


@app.post("/aeozdash/language")
def post_aeozdash_language(
    request: Request, language: str = "", page: str = "", query: str = ""
) -> Response:
    """Keep the display language a visitor chose, and open the dashboard again in it.

    The selector posts the choice, and this endpoint stores it in a browser cookie rather than the
    configuration: under Home Assistant Ingress several people with different languages use the
    same AEOZdash. This endpoint validates the choice and redirects to the current dashboard view.

    Args:
        request (Request): The incoming request, with the Ingress path.
        language (str): Code of the chosen language, one of the shipped languages.
        page (str): Path of the page the visitor is on; the dashboard opens there again.
        query (str): Other dashboard query parameters to restore after changing language.

    Returns:
        Response: A redirect to the dashboard, or 400 for a language that is not shipped.
    """
    if language not in languages():
        return Response(tr("Unsupported language"), status_code=400, media_type="text/plain")
    root_path = str(request.scope.get("root_path", "")).rstrip("/")
    root = f"{root_path}/" if root_path else "/"
    params = [("page", page)] if page in DASHBOARD_ITEMS.values() else []
    params.extend(
        (key, value) for key, value in parse_qsl(query, keep_blank_values=True) if key != "page"
    )
    target = f"{root}?{urlencode(params)}" if params else root
    response = RedirectResponse(target, status_code=303)
    # The selector writes the cookie before submitting. Avoid a response cookie when it worked:
    # otherwise a slower response from another tab could overwrite a later language choice.
    if request.cookies.get(COOKIE_NAME) != language:
        response.set_cookie(
            COOKIE_NAME,
            language,
            max_age=COOKIE_MAX_AGE,
            path=root,
            secure=request.url.scheme == "https",
            httponly=False,
            samesite="lax",
        )
    return response


@app.get("/aeozdash/footer")
def get_aeozdash_footer(request: Request):  # type: ignore
    """Serve the AEOZdash Footer information.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        Footer: The Footer component.
    """
    return Footer(
        page_services.aeoz,
        request.url.hostname or "localhost",
        api_link=not request.scope.get("root_path"),
    )


# Page routes: each page adds its own (ADR 0029)
about.register_routes(app, page_services)
admin.register_routes(app, page_services)
admintranslations.register_routes(app, page_services)
adminrunlogs.register_routes(app, page_services)
adminaeozdashconfig.register_routes(app, page_services)
configuration.register_routes(app, page_services, wizard=Wizard)
profile.register_routes(app, page_services)
wizard_page.register_routes(app, page_services)
pvphone.register_routes(app, page_services)
plan.register_routes(app, page_services)
control.register_routes(app, page_services)
prediction.register_routes(app, page_services)


@app.post("/aeozdash/admin/restart")
def post_aeozdash_restart() -> HTMLResponse:
    """Acknowledge a local AEOZdash restart and replace this process after the response."""
    return HTMLResponse(
        to_xml(Div(Success(tr("AEOZdash restart requested.")), id="aeozdash-restart-status")),
        background=BackgroundTask(_restart_aeozdash_process),
    )


@app.get("/aeozdash/health")
def get_aeozdash_health(request: Request):  # type: ignore
    """Health check endpoint to verify the AEOZdash server is alive.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        JSONResponse: Server status including PID and version.
    """
    return JSONResponse(
        {
            "status": "alive",
            "pid": psutil.Process().pid,
            "version": __version__,
        }
    )


@app.get("/aeozdash/assets/{filepath:path}")
def get_aeozdash_assets(request: Request, filepath: str):  # type: ignore
    """Serve static assets for AEOZdash safely.

    Args:
        request (Request): The incoming FastHTML request.
        filepath (str): Relative path of the asset under dash/assets/.

    Returns:
        FileResponse: The requested asset file if it exists.

    Raises:
        404: If the file does not exist.
        403: If the file path is forbidden (directory traversal attempt).
    """
    if filepath == BOKEHJS_FILENAME:
        return FileResponse(
            path=BOKEHJS_FILEPATH,
            media_type="text/javascript",
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )
    try:
        asset_filepath = safe_asset_path(filepath)
    except ValueError:
        return JSONResponse({"error": "Forbidden"}, status_code=403)

    if not asset_filepath.exists() or not asset_filepath.is_file():
        return JSONResponse({"error": "File not found"}, status_code=404)

    return FileResponse(path=asset_filepath)


# ----------------------
# Run the AEOZdash server
# ----------------------


def run_aeozdash() -> None:
    """Run the AEOZdash server with the specified configurations.

    This function starts the AEOZdash server using the Uvicorn ASGI server. It accepts
    arguments for the host, port, log level, access log, and reload options. The
    log level is converted to lowercase to ensure compatibility with Uvicorn's
    expected log level format. If an error occurs while attempting to bind the
    server to the specified host and port, an error message is logged and the
    application exits.

    Returns:
        None
    """
    if args:
        run_as_user = args.run_as_user
    else:
        run_as_user = None

    # Drop root privileges if running as root
    switch_user(run_as_user=run_as_user)

    # Wait for AEOZdash port to be free - e.g. in case of restart
    wait_for_port_free(config_aeozdash["aeozdash_port"], timeout=120, waiting_app_name="AEOZdash")

    # Normalize log_level to uvicorn log level
    VALID_UVICORN_LEVELS = {"critical", "error", "warning", "info", "debug", "trace"}
    uv_log_level = config_aeozdash["log_level"].lower()
    if uv_log_level == "none":
        uv_log_level = "critical"  # effectively disables logging
    elif uv_log_level not in VALID_UVICORN_LEVELS:
        uv_log_level = "info"  # fallback

    logger.info(
        f"Starting AEOZdash server on {config_aeozdash['aeozdash_host']}:{config_aeozdash['aeozdash_port']}"
    )

    try:
        uvicorn.run(
            "aeoz.applications.aeozdash.main:app",  # for reload do not use app here
            host=config_aeozdash["aeozdash_host"],
            port=config_aeozdash["aeozdash_port"],
            log_level=uv_log_level,
            log_config=uvicorn_log_config(uv_log_level),
            access_log=config_aeozdash["access_log"],
            reload=config_aeozdash["reload"],
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
    except Exception as e:
        logger.error(
            f"Could not bind to host {config_aeozdash['aeozdash_host']}:{config_aeozdash['aeozdash_port']}. Error: {e}"
        )
        raise e


def main() -> None:
    """Parse command-line arguments and start the AEOZdash server with the specified options.

    This function sets up the argument parser to accept command-line arguments for
    host, port, log_level, access_log, and reload. It uses default values from the
    config module if arguments are not provided. After parsing the arguments,
    it starts the AEOZdash server with the specified configurations.

    Command-line Arguments:
    --host (str): Host for the AEOZdash server (default: value from config).
    --port (int): Port for the AEOZdash server (default: value from config).
    --aeoz-host (str): Host for the AEOZ application (default: value from config).
    --aeoz-port (int): Port for the AEOZ application (default: value from config).
    --log_level (str): Log level for the server. Options: "critical", "error", "warning", "info", "debug", "trace" (default: "info").
    --access_log (bool): Enable or disable access log. Options: True or False (default: False).
    --reload (bool): Enable or disable auto-reload. Useful for development. Options: True or False (default: False).
    """
    try:
        run_aeozdash()
    except Exception as ex:
        error_msg = f"Failed to run AEOZdash: {ex}"
        logger.error(error_msg)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
