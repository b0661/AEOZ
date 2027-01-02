"""The settings card of the category "AEOZdash configuration" of the Admin page (ADR 0022).

The category holds what AEOZdash keeps itself: its settings (this module) and the translations
of the user (``admintranslations``). The card shows where AEOZdash keeps its settings and what
they are, and lets the user download them, upload a file to replace them, edit them as text and
reset them to the defaults. Uploads and edits are validated before they replace the file; a
refused one keeps the configuration and says why.
The AEOZ application is not involved.
"""

import asyncio
from typing import Optional

from loguru import logger
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    Response,
)
from starlette.routing import Route

from aeoz.applications.aeozdash.aeozdashconfig import (
    AEOZDASH_CONFIG,
    CONFIG_FILE_NAME,
    CONFIG_MAX_BYTES,
    AEOZdashConfigError,
    config_file,
    config_text,
)
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashSettings
from aeoz.applications.aeozdash.components.action import action_attrs, action_vals
from aeoz.applications.aeozdash.components.html import (
    H3,
    Button,
    ButtonLink,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    FastHTML,
    Form,
    HiddenInput,
    Input,
    P,
    Pre,
    Summary,
    TextArea,
    UkIcon,
    to_xml,
)
from aeoz.applications.aeozdash.components.widgets import Error, Success
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import tr

#: Category of the Admin page with what AEOZdash keeps itself: its settings and translations.
AEOZDASH_CONFIGURATION_CATEGORY = "aeozdash_configuration"

#: Id of the card that the controls of the category render again.
AEOZDASH_CONFIG_CARD_ID = "aeozdash-config"

#: Route of the controls, and of the download (``<route>/<file name>``).
AEOZDASH_CONFIG_ROUTE = "/aeozdash/aeozdash-config"


def error_text(error: AEOZdashConfigError) -> str:
    """The reason of a refused or failed change, in the display language."""
    return tr(error.template, **error.values)


def download_text() -> str:
    """The text to download: the file as it is, the defaults without a file."""
    text, _ = AEOZDASH_CONFIG.file_content()
    return text if text is not None else config_text(AEOZdashSettings())


def AEOZdashConfigCard(
    error: Optional[str] = None, notice: Optional[str] = None, entered: Optional[str] = None
) -> Card:
    """The card of the AEOZdash configuration: path, content and the controls.

    Args:
        error: Why the last change was refused or failed, in the display language.
        notice: What the last change did, in the display language.
        entered: Text that was entered for the configuration and refused, shown again for a
            correction.

    Returns:
        The card; its controls render it again.
    """
    text, file_error = AEOZDASH_CONFIG.file_content()
    shown = text if text is not None else config_text(AEOZdashSettings())
    hx = {
        "hx_post": request_url_for(AEOZDASH_CONFIG_ROUTE),
        "hx_target": f"#{AEOZDASH_CONFIG_CARD_ID}",
        "hx_swap": "outerHTML",
    }
    content: list = [
        P(
            tr(
                "AEOZdash keeps these settings itself, in {file}. Changes apply at once. The "
                "address and port of AEOZdash are part of the configuration of the AEOZ "
                "application.",
                file=str(config_file()),
            ),
            cls="text-sm",
        ),
    ]
    if text is None:
        content.append(P(tr("There is no file yet: AEOZdash uses its defaults."), cls="text-sm"))
    if file_error is not None:
        content.append(
            Error(
                tr(
                    "AEOZdash ignores the file and uses its defaults: {error}",
                    error=error_text(file_error),
                )
            )
        )
    if error:
        content.append(Error(error))
    if notice:
        content.append(Success(notice))
    content.append(Pre(shown, cls="text-xs overflow-x-auto"))
    content.append(
        Div(
            ButtonLink(
                tr("Download"),
                href=request_url_for(f"{AEOZDASH_CONFIG_ROUTE}/{CONFIG_FILE_NAME}"),
                download=CONFIG_FILE_NAME,
                cls=ButtonT.default,
            ),
            Form(
                HiddenInput(name="action", value="upload"),
                Input(
                    type="file",
                    name="file",
                    accept=".json,application/json",
                    aria_label=tr("AEOZdash configuration file"),
                    cls="w-auto",
                ),
                Button(tr("Upload"), type="submit", cls=ButtonT.default),
                hx_encoding="multipart/form-data",
                cls="flex flex-wrap items-center gap-3",
                **hx,
            ),
            Button(
                tr("Reset to defaults"),
                type="button",
                hx_vals=action_vals("reset"),
                hx_confirm=tr(
                    "Reset the AEOZdash configuration? Your settings, e.g. of the Plan page, are "
                    "removed."
                ),
                cls=ButtonT.default,
                **hx,
            ),
            cls="flex flex-wrap items-center gap-3",
        )
    )
    content.append(
        Details(
            Summary(tr("Edit as text")),
            Form(
                HiddenInput(name="action", value="save"),
                TextArea(
                    entered if entered is not None else shown,
                    name="content",
                    rows=16,
                    spellcheck="false",
                    aria_label=tr("AEOZdash configuration"),
                    cls="font-mono text-xs w-full",
                ),
                Button(tr("Save"), type="submit", cls=ButtonT.primary),
                cls="space-y-2",
                **hx,
            ),
            open=entered is not None,
        )
    )
    return Card(
        Details(
            Summary(
                DivHStacked(UkIcon(icon="settings"), P(tr("Settings"))),
                cls="list-none",
            ),
            Div(*content, cls="space-y-3"),
            open=bool(error or notice),
        ),
        id=AEOZDASH_CONFIG_CARD_ID,
    )


def AEOZdashRestartCard() -> Card:
    """Offer a local restart for changed AEOZdash server settings."""
    return Card(
        P(
            tr(
                "Restart AEOZdash after changing its listening interface. The dashboard will be "
                "unavailable briefly while it restarts."
            ),
            cls="text-sm",
        ),
        Button(
            tr("Restart AEOZdash"),
            type="button",
            hx_confirm=tr("Restart AEOZdash now? The dashboard will be unavailable briefly."),
            **action_attrs("/aeozdash/admin/restart", target="#aeozdash-restart-status"),
        ),
        Div(id="aeozdash-restart-status", aria_live="polite"),
        header=H3(tr("Restart AEOZdash")),
    )


def AdminAEOZdashConfig() -> tuple[str, list[Card]]:
    """Creates the settings card of the category "AEOZdash configuration" of the Admin page.

    Returns:
        The category and its card.
    """
    return AEOZDASH_CONFIGURATION_CATEGORY, [AEOZdashConfigCard(), AEOZdashRestartCard()]


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the AEOZdash configuration card of the Admin page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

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
                    await upload.read(CONFIG_MAX_BYTES + 1)
                    if isinstance(upload, UploadFile)
                    else b""
                )
                await asyncio.to_thread(AEOZDASH_CONFIG.replace, content)
                card = AEOZdashConfigCard(
                    notice=tr("Uploaded: AEOZdash uses the new settings now.")
                )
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
