import argparse
import asyncio
import os
import sys
import traceback
from pathlib import Path
from typing import Optional, cast
from urllib.parse import urlencode
from uuid import UUID

import psutil
import uvicorn
from loguru import logger
from starlette.datastructures import UploadFile
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from starlette.routing import Route

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.aeozdashconfig import (
    AEOZDASH_CONFIG,
    CONFIG_FILE_NAME,
    CONFIG_MAX_BYTES,
    AEOZdashConfigError,
)

# helpers
from aeoz.applications.aeozdash.components.bokeh import BokehJS
from aeoz.applications.aeozdash.components.configcard.card import config_options
from aeoz.applications.aeozdash.components.footer import Footer
from aeoz.applications.aeozdash.components.html import (
    Base,
    Div,
    FastHTML,
    Script,
    to_xml,
)
from aeoz.applications.aeozdash.components.page import DashboardPageLoader, Page
from aeoz.applications.aeozdash.components.runlog import (
    RUN_LOG_ROUTE,
    run_log_download,
    run_log_file_name,
)
from aeoz.applications.aeozdash.components.theme import aeozdash_headers
from aeoz.applications.aeozdash.context import (
    IngressMiddleware,
    display_parameters,
    safe_asset_path,
)

# Pages
from aeoz.applications.aeozdash.pages.about import About
from aeoz.applications.aeozdash.pages.admin import Admin
from aeoz.applications.aeozdash.pages.adminaeozdashconfig import (
    AEOZDASH_CONFIG_ROUTE,
    AEOZdashConfigCard,
    download_text,
    error_text,
)
from aeoz.applications.aeozdash.pages.adminrunlogs import (
    ADMIN_RUN_LOGS_ROUTE,
    RUN_LOG_MAX_BYTES,
    run_logs_action,
)
from aeoz.applications.aeozdash.pages.admintranslations import TranslationForm
from aeoz.applications.aeozdash.pages.configuration import Configuration
from aeoz.applications.aeozdash.pages.control import (
    Control,
    DeviceLink,
    DiagnosticsPartial,
    EventsPartial,
    StatusPartial,
    device_link_url,
    device_picture,
)
from aeoz.applications.aeozdash.pages.plan import Plan
from aeoz.applications.aeozdash.pages.prediction import Prediction
from aeoz.applications.aeozdash.pages.profile import Profile
from aeoz.applications.aeozdash.pages.wizard import Wizard
from aeoz.applications.aeozdash.translation import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    N_,
    LanguageMiddleware,
    languages,
    tr,
    trn,
)
from aeoz.applications.aeozdash.translationcoverage import (
    UPLOAD_MAX_BYTES,
    TranslatorInputError,
    build_catalogue,
    catalogue_files,
    check_language,
    delete_user_catalogue,
    entered_catalogue,
    entered_texts,
    import_user_catalogue,
    save_user_catalogue,
    user_languages,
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
from aeoz.server.server import (
    get_default_host,
    switch_user,
    wait_for_port_free,
)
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
config_eos.reset_settings()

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

# The favicon for AEOZdash
favicon_filepath = Path(__file__).parent.joinpath("assets/favicon/favicon.ico")
if not favicon_filepath.exists():
    raise ValueError(f"Does not exist {favicon_filepath}")


# Add Bokeh headers and the AEOZdash theme with the vendored, inlined frontend libraries
hdrs = (
    *BokehJS,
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
)

# The AEOZdash application
app: FastHTML = FastHTML(
    title="AEOZdash",  # Default page title
    hdrs=hdrs,  # Additional FT elements to add to <HEAD>
    htmx=False,  # htmx 4 and fasthtml-js are inlined from the vendored assets by aeozdash_headers()
    htmx4=True,
    surreal=False,  # surreal.js and css-scope-inline are not used and would load from a CDN
    middleware=[Middleware(IngressMiddleware), Middleware(LanguageMiddleware)],
    secret_key=os.getenv("AEOZ_SERVER__AEOZDASH_SESSKEY"),  # Signing key for sessions
)


logger.info(
    "FastHTML application: id={}, middleware={}",
    id(app),
    [f"{m.cls.__module__}.{m.cls.__qualname__}" for m in app.user_middleware],
)


# Client of the AEOZ application, shared by all pages
aeoz_client = AeozClient(config_aeozdash["aeoz_host"], config_aeozdash["aeoz_port"])

# View state of the visitors, by the visitor id in their session
visitor_views = VisitorViews()


def visitor_view(request: Request) -> VisitorView:
    """View state of the visitor of a request.

    Args:
        request (Request): The incoming FastHTML request, with its session.
    """
    return visitor_views.view(request.session)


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

# Fields of a translation form with all texts: a few per text, of about 500 texts
TRANSLATION_FORM_MAX_FIELDS = 10000

GETTEXT_MEDIA_TYPE = "text/x-gettext; charset=utf-8"


@app.get("/")
def get_aeozdash(request: Request, page: str = ""):  # type: ignore
    """Serve the main AEOZdash page with navigation links.

    Args:
        request (Request): The incoming FastHTML request.
        page (str): Path of the page to open, one of ``DASHBOARD_ITEMS``; default the About
            page. Another value is ignored.

    Returns:
        Page: The main dashboard page with navigation links and footer.
    """
    root_path: str = request.scope.get("root_path", "")
    if page not in DASHBOARD_ITEMS.values():
        page = START_PAGE
    items = {tr(name): path for name, path in DASHBOARD_ITEMS.items()}
    title = next(name for name, path in items.items() if path == page)

    return (
        Base(href=f"{root_path}/") if root_path else None,
        Page(
            title,
            items,
            About(aeoz_client) if page == START_PAGE else DashboardPageLoader(page),
            Footer(aeoz_client, request.url.hostname or "localhost", api_link=not root_path),
            "/aeozdash/footer",
        ),
    )


@app.post("/aeozdash/language")
def post_aeozdash_language(request: Request, language: str = "", page: str = "") -> Response:
    """Keep the display language a visitor chose, and open the dashboard again in it.

    The language is kept in a cookie of the browser, not in the configuration: under Home
    Assistant Ingress several people with different languages use the same AEOZdash.

    Args:
        request (Request): The incoming request, with the Ingress path.
        language (str): Code of the chosen language, one of the shipped languages.
        page (str): Path of the page the visitor is on; the dashboard opens there again.

    Returns:
        Response: A redirect to the dashboard, or 400 for a language that is not shipped.
    """
    if language not in languages():
        return Response(tr("Unsupported language"), status_code=400, media_type="text/plain")
    root = str(request.scope.get("root_path", "")).rstrip("/") + "/"
    target = root if page not in DASHBOARD_ITEMS.values() else f"{root}?{urlencode({'page': page})}"
    response = RedirectResponse(target, status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        language,
        max_age=COOKIE_MAX_AGE,
        path=root,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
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
        aeoz_client,
        request.url.hostname or "localhost",
        api_link=not request.scope.get("root_path"),
    )


@app.get("/aeozdash/about")
def get_aeozdash_about(request: Request):  # type: ignore
    """Serve the AEOZdash About page.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        About: The About page component.
    """
    return About(aeoz_client)


@app.get("/aeozdash/admin")
def get_aeozdash_admin(request: Request):  # type: ignore
    """Serve the AEOZdash Admin page.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        Admin: The Admin page component.
    """
    return Admin(aeoz_client)


@app.post("/aeozdash/admin")
def post_aeozdash_admin(request: Request, data: dict):  # type: ignore
    """Provide control data to the Admin page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data from the Admin page.

    Returns:
        Admin: The Admin page component.
    """
    return Admin(aeoz_client, data)


@app.get("/aeozdash/translations/{filename}")
def get_aeozdash_translation_file(request: Request, filename: str):  # type: ignore
    """Download the translation template or the catalogue of a language.

    The catalogue of a language the user has translated holds the packaged texts with those of
    the user, as AEOZdash shows them; otherwise it is the packaged file.

    Args:
        request (Request): The incoming FastHTML request.
        filename (str): ``aeozdash.pot``, or ``<code>.po`` of a shipped language or one the user
            has a catalogue of.

    Returns:
        Response: The file as an attachment; 404 for any other name.
    """
    code = filename.removesuffix(".po")
    if code != filename and code in user_languages():
        return Response(
            build_catalogue(code, {}, set()),
            media_type=GETTEXT_MEDIA_TYPE,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    path = catalogue_files().get(filename)
    if path is None:
        return JSONResponse({"error": "File not found"}, status_code=404)
    return FileResponse(path=path, filename=filename, media_type=GETTEXT_MEDIA_TYPE)


async def post_aeozdash_translations(request: Request) -> HTMLResponse:
    """Answer the controls of the translation form of the Admin page.

    The form fields are ``action``, ``language``, ``show_all``, for ``import`` the file
    ``catalogue``, and the translations entered so far (see ``entered_texts()``) with
    ``entered_language``, the language they were entered for. The actions:

    - ``show`` (default) and ``new``: show the form for ``language``. Unsaved entered texts of
      that language are shown again, so switching "Show all texts" or a refused input loses no
      work.
    - ``save``: save the entered texts in the catalogue of the user (``entered_language``).
    - ``delete``: remove the catalogue of the user for ``entered_language``.
    - ``import``: save the texts of the uploaded catalogue in the catalogue of the user.

    The catalogues of the user live in the user data directory of AEOZdash; AEOZdash shows them
    at once.

    A plain Starlette route, like ``post_aeozdash_translation_file()``.

    Args:
        request (Request): The incoming request.

    Returns:
        HTMLResponse: The translation form for the chosen language or uploaded catalogue.
    """
    form = await request.form(max_fields=TRANSLATION_FORM_MAX_FIELDS)
    action = str(form.get("action", "show"))
    show_all = form.get("show_all") == "true"
    entered_language = str(form.get("entered_language", ""))
    values, needs_check = entered_texts(form.multi_items())
    try:
        entered_code = check_language(entered_language) if entered_language else None
    except TranslatorInputError:
        entered_code = None
    entered = entered_catalogue(entered_code, values, needs_check) if entered_code else None
    try:
        if action == "import":
            upload = form.get("catalogue")
            content = (
                await upload.read(UPLOAD_MAX_BYTES + 1) if isinstance(upload, UploadFile) else b""
            )
            code, count = await asyncio.to_thread(import_user_catalogue, content)
            notice = trn(
                "Imported: {n} text of yours is saved.",
                "Imported: {n} texts of yours are saved.",
                count,
            )
            component = TranslationForm(code, show_all=show_all, notice=notice)
        elif action == "save":
            code = check_language(entered_language)
            count = await asyncio.to_thread(save_user_catalogue, code, values, needs_check)
            notice = trn(
                "Saved: AEOZdash shows your translations now ({n} text of yours).",
                "Saved: AEOZdash shows your translations now ({n} texts of yours).",
                count,
            )
            component = TranslationForm(code, show_all=show_all, notice=notice)
        elif action == "delete":
            code = check_language(entered_language)
            await asyncio.to_thread(delete_user_catalogue, code)
            component = TranslationForm(
                code,
                show_all=show_all,
                notice=tr("Deleted: AEOZdash shows the packaged texts again."),
            )
        else:
            code = check_language(str(form.get("language", "")).strip())
            # Entered texts belong to their language; the page asks before switching
            unsaved = entered if code == entered_code else None
            component = TranslationForm(code, show_all=show_all, entered=unsaved)
    except TranslatorInputError as exc:
        component = TranslationForm(
            entered_code, show_all=show_all, entered=entered, error=tr(exc.template, **exc.values)
        )
    return HTMLResponse(to_xml(component))


async def post_aeozdash_translation_file(request: Request) -> Response:
    """Download the catalogue of a language with the texts entered in the translation form.

    The path parameter ``filename`` is ``<code>.po`` of the language; the form fields are the
    entered translations, see ``entered_texts()``. The catalogue holds the packaged texts, those
    of the user and the entered ones; nothing is saved.

    A plain Starlette route: FastHTML parses forms with at most 1000 fields before the handler
    runs, and a form with all texts has more.

    Args:
        request (Request): The incoming request.

    Returns:
        Response: The catalogue as an attachment; 404 for a file name that names no language.
    """
    filename = str(request.path_params["filename"])
    code = filename.removesuffix(".po")
    try:
        if code == filename:
            raise ValueError(f"No catalogue file name: {filename}")
        check_language(code)
    except ValueError:
        return JSONResponse({"error": "File not found"}, status_code=404)
    form = await request.form(max_fields=TRANSLATION_FORM_MAX_FIELDS)
    values, needs_check = entered_texts(form.multi_items())
    return Response(
        build_catalogue(code, values, needs_check),
        media_type=GETTEXT_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{code}.po"'},
    )


@app.get(f"{RUN_LOG_ROUTE}/{{filename}}")
def get_aeozdash_run_log_file(request: Request, filename: str) -> Response:
    """Download the run log of a run of the AEOZ application.

    AEOZdash fetches the file, so the browser does not need to reach the AEOZ application.

    Args:
        request (Request): The incoming FastHTML request.
        filename (str): ``<run_id>.json``.

    Returns:
        Response: The run log as an attachment; 404 if the AEOZ application has no run log of
        the run, 502 if it cannot be read.
    """
    try:
        run_id = UUID(filename.removesuffix(".json"))
    except ValueError:
        return JSONResponse({"error": "File not found"}, status_code=404)
    try:
        content = run_log_download(aeoz_client, run_id)
    except AeozClientError as e:
        logger.warning(f"Can not retrieve the run log {run_id}: {e}")
        return JSONResponse({"error": "AEOZ application not readable"}, status_code=502)
    if content is None:
        return JSONResponse({"error": "File not found"}, status_code=404)
    return Response(
        content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{run_log_file_name(run_id)}"'},
    )


@app.get(f"{AEOZDASH_CONFIG_ROUTE}/{CONFIG_FILE_NAME}")
def get_aeozdash_config_file(request: Request) -> Response:
    """Download the AEOZdash configuration: the file as it is, the defaults without a file.

    Args:
        request (Request): The incoming FastHTML request.

    Returns:
        Response: The file as an attachment.
    """
    return Response(
        download_text(),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{CONFIG_FILE_NAME}"'},
    )


async def post_aeozdash_run_logs(request: Request) -> HTMLResponse:
    """Answer the controls of the card Run logs of the Admin page.

    The form field ``action`` selects ``view`` or ``share`` of the saved run log ``run_id``, or
    ``upload`` of the run log file ``file`` to view it; the uploaded file is not kept.

    A plain Starlette route, like ``post_aeozdash_config()``: it reads an uploaded file.

    Args:
        request (Request): The incoming request.

    Returns:
        HTMLResponse: The card Run logs.
    """
    form = await request.form()
    upload = form.get("file")
    content = await upload.read(RUN_LOG_MAX_BYTES + 1) if isinstance(upload, UploadFile) else None
    card = await asyncio.to_thread(
        run_logs_action,
        aeoz_client,
        str(form.get("action", "")),
        str(form.get("run_id", "")),
        content,
    )
    return HTMLResponse(to_xml(card))


async def post_aeozdash_config(request: Request) -> HTMLResponse:
    """Answer the controls of the AEOZdash configuration on the Admin page (ADR 0022).

    The form field ``action`` selects:

    - ``save``: replace the configuration by the edited text ``content``.
    - ``upload``: replace the configuration by the uploaded file ``file``.
    - ``reset``: remove the configuration file; AEOZdash uses its defaults.

    An upload or edit that is not a valid AEOZdash configuration is refused with the reason;
    an edited text is shown again for a correction.

    A plain Starlette route, like ``post_aeozdash_translations()``: it reads an uploaded file.

    Args:
        request (Request): The incoming request.

    Returns:
        HTMLResponse: The card of the AEOZdash configuration.
    """
    form = await request.form()
    action = str(form.get("action", ""))
    entered: Optional[str] = None
    try:
        if action == "save":
            entered = str(form.get("content", ""))
            await asyncio.to_thread(AEOZDASH_CONFIG.replace, entered)
            card = AEOZdashConfigCard(notice=tr("Saved: AEOZdash uses the new settings now."))
        elif action == "upload":
            upload = form.get("file")
            content = (
                await upload.read(CONFIG_MAX_BYTES + 1) if isinstance(upload, UploadFile) else b""
            )
            await asyncio.to_thread(AEOZDASH_CONFIG.replace, content)
            card = AEOZdashConfigCard(notice=tr("Uploaded: AEOZdash uses the new settings now."))
        elif action == "reset":
            await asyncio.to_thread(AEOZDASH_CONFIG.reset)
            card = AEOZdashConfigCard(notice=tr("Reset: AEOZdash uses its defaults now."))
        else:
            card = AEOZdashConfigCard()
    except AEOZdashConfigError as e:
        logger.warning(f"AEOZdash configuration not changed: {e}")
        card = AEOZdashConfigCard(error=error_text(e), entered=entered)
    return HTMLResponse(to_xml(card))


app.add_route(Route(AEOZDASH_CONFIG_ROUTE, post_aeozdash_config, methods=["POST"]))
app.add_route(Route(ADMIN_RUN_LOGS_ROUTE, post_aeozdash_run_logs, methods=["POST"]))
app.add_route(Route("/aeozdash/translations", post_aeozdash_translations, methods=["POST"]))
app.add_route(
    Route(
        "/aeozdash/translations/{filename}",
        post_aeozdash_translation_file,
        methods=["POST"],
    )
)


@app.get("/aeozdash/configuration/options/{options_source:path}")
def get_aeozdash_configuration_options(  # type: ignore
    request: Request,
    options_source: str,
    search: str = "",
    select_id: str = "",
    name: str = "",
    current: str = "",
):
    """Serve a filtered <select> fragment for a select_lazy config field."""
    return config_options(aeoz_client, options_source, search, select_id, name, current)


@app.get("/aeozdash/configuration")
def get_aeozdash_configuration(
    request: Request, search: str = "", dark: str = "", open: str = ""
) -> Div:
    """Serve the AEOZdash Config page.

    The route gives only the search text, the value to show expanded and the dark mode to the
    page (e.g. ``?search=latitude`` as sent by the search box, or
    ``?open=adapter.control.controllers.inverter1`` from a link). Then a GET request cannot
    change a configuration value.

    Args:
        request (Request): The incoming FastHTML request.
        search (str): The text of the search box. An empty text shows all cards.
        dark (str): "true" when the browser is in dark mode.
        open (str): Configuration value or map entry to show expanded.

    Returns:
        Div: The Config page component.
    """
    return Configuration(
        aeoz_client, {"search": search, "dark": dark, "open": open}, view=visitor_view(request)
    )


@app.put("/aeozdash/configuration")
def put_aeozdash_configuration(request: Request, data: dict):  # type: ignore
    """Update a configuration key/value pair.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Dictionary containing 'key' and 'value' to trigger configuration update.

    Returns:
        Configuration: The Configuration page component with updated configuration, or the
            setup wizard if the update was sent from the wizard.
    """
    if data.get("wizard_step"):
        return Wizard(aeoz_client, data, view=visitor_view(request))
    return Configuration(aeoz_client, data, view=visitor_view(request))


@app.post("/aeozdash/configuration")
def post_aeozdash_configuration(request: Request, data: dict):  # type: ignore
    """Provide control data to the configuration page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data from the configuration page.

    Returns:
        Configuration: The Configuration page component with updated configuration.
    """
    return Configuration(aeoz_client, data, view=visitor_view(request))


@app.get("/aeozdash/profile")
def get_aeozdash_profile(request: Request, data: dict):  # type: ignore
    """Serve the AEOZdash battery profile page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Optional query data (e.g. dark mode). Actions are left out.

    Returns:
        Profile: The battery profile page component.
    """
    return Profile(aeoz_client, display_parameters(data, "kind", "profile_name", "dark"))


@app.post("/aeozdash/profile")
def post_aeozdash_profile(request: Request, data: dict):  # type: ignore
    """Run an action of the battery profile page (select, save, save as, delete).

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data from the battery profile page.

    Returns:
        Profile: The battery profile page component.
    """
    return Profile(aeoz_client, data)


@app.get("/aeozdash/wizard")
def get_aeozdash_wizard(request: Request, data: dict):  # type: ignore
    """Serve the AEOZdash setup wizard.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Optional query data, the step to show in 'wizard_step'. Actions are left out.

    Returns:
        Wizard: The setup wizard page component.
    """
    return Wizard(aeoz_client, display_parameters(data, "wizard_step"), view=visitor_view(request))


@app.post("/aeozdash/wizard")
def post_aeozdash_wizard(request: Request, data: dict):  # type: ignore
    """Provide control data to the setup wizard.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data from the setup wizard.

    Returns:
        Wizard: The setup wizard page component.
    """
    return Wizard(aeoz_client, data, view=visitor_view(request))


@app.get("/aeozdash/plan")
def get_aeozdash_plan(request: Request, data: dict):  # type: ignore
    """Serve the AEOZdash Plan page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Optional query data. Actions are left out.

    Returns:
        Plan: The Plan page component.
    """
    return Plan(aeoz_client, display_parameters(data, "dark", "open", "close"))


@app.post("/aeozdash/plan")
def post_aeozdash_plan(request: Request, data: dict):  # type: ignore
    """Provide control data to the Plan page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data from the Plan page.

    Returns:
        Plan: The Plan page component.
    """
    return Plan(aeoz_client, data)


@app.get("/aeozdash/control")
def get_aeozdash_control(request: Request, data: dict):  # type: ignore
    """Serve the AEOZdash Control page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Optional query data (selected ``device_id``, dark mode).

    Returns:
        Control: The Control page component.
    """
    return Control(aeoz_client, data)


@app.post("/aeozdash/control")
def post_aeozdash_control(request: Request, data: dict):  # type: ignore
    """Serve the AEOZdash Control page for the selected device controller.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): User-submitted data (selected ``device_id``, dark mode).

    Returns:
        Control: The Control page component.
    """
    return Control(aeoz_client, data)


@app.get("/aeozdash/control/status")
def get_aeozdash_control_status(request: Request, data: dict):  # type: ignore
    """Serve the status of one device controller (polled by the Control page).

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Query data with the ``device_id``.

    Returns:
        StatusPartial: The status content.
    """
    return StatusPartial(aeoz_client, data)


@app.get("/aeozdash/control/diagnostics")
def get_aeozdash_control_diagnostics(request: Request, data: dict):  # type: ignore
    """Serve the diagnostic graphs of one device controller (polled by the Control page).

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Query data with the ``device_id`` and dark mode.

    Returns:
        DiagnosticsPartial: The diagnostic graphs.
    """
    return DiagnosticsPartial(aeoz_client, data)


@app.get("/aeozdash/control/events")
def get_aeozdash_control_events(request: Request, data: dict):  # type: ignore
    """Serve the raw diagnostic events of one device controller (polled by the Control page).

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Query data with the ``device_id``.

    Returns:
        EventsPartial: The events table.
    """
    return EventsPartial(aeoz_client, data)


@app.get("/aeozdash/control/types/{controller_type}/image")
def get_aeozdash_control_type_image(request: Request, controller_type: str):  # type: ignore
    """Serve the device picture of a controller type, relayed from the AEOZ application.

    Args:
        request (Request): The incoming FastHTML request.
        controller_type (str): The controller type, e.g. ``sma:energy-meter``.

    Returns:
        Response: The picture, or 404 if the AEOZ application has none.
    """
    picture = device_picture(aeoz_client, controller_type)
    if picture is None:
        return JSONResponse({"error": "Device picture not available"}, status_code=404)
    content, media_type = picture
    return Response(content, media_type=media_type, headers={"Cache-Control": "max-age=86400"})


@app.get("/aeozdash/control/types/{controller_type}/{link}")
def get_aeozdash_control_type_link(request: Request, controller_type: str, link: str):  # type: ignore
    """Redirect to the device page (``doc``) or the vendor product page (``product``).

    Args:
        request (Request): The incoming FastHTML request.
        controller_type (str): The controller type, e.g. ``sma:energy-meter``.
        link (str): ``doc`` or ``product``.

    Returns:
        RedirectResponse: To the page, or 404 if it is not known.
    """
    if link not in ("doc", "product"):
        return JSONResponse({"error": "Not found"}, status_code=404)
    url = device_link_url(aeoz_client, controller_type, cast(DeviceLink, link))
    if url is None:
        return JSONResponse({"error": "Page not available"}, status_code=404)
    return RedirectResponse(url, status_code=307)


@app.get("/aeozdash/prediction")
def get_aeozdash_prediction(request: Request, data: dict) -> str:
    """Serve the AEOZdash Prediction page.

    Args:
        request (Request): The incoming FastHTML request.
        data (dict): Optional query data, for example dark mode.
            The route gives the page only the dark mode.

    Returns:
        Prediction: The Prediction page component.
    """
    return Prediction(aeoz_client, display_parameters(data, "dark"))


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
