"""The settings card of the category "AEOZdash configuration" of the Admin page (ADR 0022).

The category holds what AEOZdash keeps itself: its settings (this module) and the translations
of the user (``admintranslations``). The card shows where AEOZdash keeps its settings and what
they are, and lets the user download them, upload a file to replace them, edit them as text and
reset them to the defaults. Uploads and edits are validated before they replace the file; a
refused one keeps the configuration and says why.
The AEOZ application is not involved.
"""

from typing import Optional

from aeoz.applications.aeozdash.aeozdashconfig import (
    AEOZDASH_CONFIG,
    CONFIG_FILE_NAME,
    AEOZdashConfigError,
    config_file,
    config_text,
)
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashSettings
from aeoz.applications.aeozdash.components.action import action_vals
from aeoz.applications.aeozdash.components.html import (
    Button,
    ButtonLink,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    Form,
    HiddenInput,
    Input,
    P,
    Pre,
    Summary,
    TextArea,
    UkIcon,
)
from aeoz.applications.aeozdash.components.widgets import Error, Success
from aeoz.applications.aeozdash.context import request_url_for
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


def AdminAEOZdashConfig() -> tuple[str, list[Card]]:
    """Creates the settings card of the category "AEOZdash configuration" of the Admin page.

    Returns:
        The category and its card.
    """
    return AEOZDASH_CONFIGURATION_CATEGORY, [AEOZdashConfigCard()]
