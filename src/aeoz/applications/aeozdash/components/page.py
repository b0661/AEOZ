"""The page shell of AEOZdash: header, navigation, content, footer and page loader."""

import base64
import json
from typing import Any, Optional, Union

from aeoz.applications.aeozdash.components.html import (
    FT,
    H1,
    A,
    Button,
    ButtonT,
    Div,
    Form,
    HiddenInput,
    Img,
    Li,
    NavContainer,
    NavT,
    Option,
    Script,
    Select,
    Span,
    UkIcon,
    stringify,
)
from aeoz.applications.aeozdash.context import (
    AEOZDASH_ROOT,
    ASSETS_DIRECTORY,
    request_url_for,
)
from aeoz.applications.aeozdash.translation import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    display_language,
    languages,
    tr,
)


def _png_data_uri(name: str) -> str:
    """Return a packaged PNG asset as a data URI.

    The logo is inlined so that it loads behind proxies that change the MIME type of static
    files, such as some Home Assistant ingress versions.

    Args:
        name (str): File name in ``assets``.

    Returns:
        str: The ``data:image/png;base64,...`` URI.
    """
    data = (ASSETS_DIRECTORY / name).read_bytes()
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


AEOZDASH_LOGO_DATA_URI = _png_data_uri("logo-tight.png")
AEOZDASH_LOGO_DARK_DATA_URI = _png_data_uri("logo-dark-tight.png")


def DashboardHeader(title: Optional[str]) -> Div:
    """Creates the top bar of the content area with the page title.

    Args:
        title (Optional[str]): The page title, updated on navigation by the AEOZdash script.

    Returns:
        Div: A styled `Div` element containing the page title.
    """
    return Div(
        H1(title or "", cls="aeozdash-page-heading", data_aeozdash_page_title=True),
        cls="aeozdash-topbar",
    )


def DashboardFooter(*c: Any, path: str) -> Div:
    """Creates a footer with the provided information.

    The footer content is reloaded every 5 seconds from path.

    Args:
        path (str): Path to reload footer content from

    Returns:
        Div: A styled `Div` element containing the footer.
    """
    return Div(
        Div(*c, id="footer-content"),
        hx_get=request_url_for(path),
        hx_trigger="every 5s",
        hx_target="#footer-content",
        hx_swap="innerHTML",
        cls="aeozdash-footer",
    )


def DashboardTrigger(*c: Any, cls: Optional[Union[str, tuple]] = None, **kwargs: Any) -> A:
    """Creates a navigation link of the dashboard.

    Args:
        *c: Positional arguments to pass to the link.
        cls (Optional[str]): Additional CSS classes for styling. Defaults to None.
        **kwargs: Additional keyword arguments for the link.

    Returns:
        A: A navigation link component.
    """
    new_cls = "aeozdash-nav-link"
    if cls:
        new_cls += f" {stringify(cls)}"
    kwargs["cls"] = new_cls
    return A(*c, href="#", **kwargs)


def DashboardTabs(dashboard_items: dict[str, str], active: Optional[str] = None) -> FT:
    """Creates the dashboard navigation with dynamic dashboard items.

    Args:
        dashboard_items (dict[str, str]): A dictionary of dashboard items where keys are item names
            and values are paths for navigation.
        active (Optional[str]): Name of the item to mark as active. Defaults to None.

    Returns:
        FT: MonsterUI navigation containing the dashboard links.
    """
    dash_items = [
        Li(
            DashboardTrigger(
                Span(menu),
                hx_get=request_url_for(path),
                hx_target="#page-content",
                hx_swap="innerHTML",
                hx_indicator="#aeozdash-page-loading",
                hx_replace_url="true",
                hx_sync="body:replace",
                data_page_title=menu,
                data_page_path=path,
                cls="uk-active" if menu == active else None,
            )
        )
        for menu, path in dashboard_items.items()
    ]
    return NavContainer(*dash_items, cls=(NavT.secondary, "aeozdash-nav"))


def DashboardContent(content: Any) -> Div:
    """Creates the unframed dashboard content region.

    Args:
        content (Any): The content to display.

    Returns:
        Div: The dashboard content region.
    """
    return Div(content, id="page-content", cls="aeozdash-content")


def DashboardPageLoader(path: str) -> Div:
    """Creates a placeholder that loads a page into the content region as soon as it is shown.

    Used when the dashboard opens on another page than the start page, e.g. after the visitor
    changed the display language on that page.

    Args:
        path (str): Path of the page, e.g. ``/aeozdash/plan``.

    Returns:
        Div: The placeholder.
    """
    return Div(
        hx_get=request_url_for(path),
        hx_trigger="load",
        hx_target="#page-content",
        hx_swap="innerHTML",
        hx_indicator="#aeozdash-page-loading",
    )


def DashboardLoadingOverlay() -> Div:
    """Creates the loading indicator shown during dashboard navigation requests.

    Returns:
        Div: The overlay with a Franken UI spinner.
    """
    return Div(
        Div(data_uk_spinner="ratio: 1.25", cls="aeozdash-loading-spinner"),
        id="aeozdash-page-loading",
        cls="aeozdash-loading-overlay",
        role="status",
        aria_label=tr("Loading page"),
    )


def ColorModeSelect() -> FT:
    """Creates the color mode selector: auto (follow the system), light or dark.

    The color palette itself is fixed to the AEOZdash theme; the AEOZdash script applies and
    stores the chosen mode.

    Returns:
        Select: The selector element.
    """
    return Select(
        Option(tr("Auto"), value="auto"),
        Option(tr("Light"), value="light"),
        Option(tr("Dark"), value="dark"),
        title=tr("Color mode"),
        aria_label=tr("Color mode"),
        data_aeozdash_mode_select=True,
    )


def LanguageSelect() -> Form:
    """Creates the selector of the display language.

    Selecting a language submits the form immediately. The AEOZdash script adds the current
    dashboard page and query state so the dashboard opens there again in the chosen language.
    Every shipped language is listed by its own name.

    Returns:
        Form: The selector that submits immediately when its value changes.
    """
    language = display_language()
    language_path = request_url_for("language")
    cookie_path = language_path.removesuffix(f"{AEOZDASH_ROOT}language") or "/"
    if not cookie_path.endswith("/"):
        cookie_path += "/"
    return Form(
        Select(
            *(
                Option(name, value=code, selected=code == language, lang=code)
                for code, name in languages().items()
            ),
            name="language",
            title=tr("Language"),
            aria_label=tr("Language"),
            onchange=(
                f"document.cookie = '{COOKIE_NAME}=' + encodeURIComponent(this.value)"
                f" + '; Max-Age={COOKIE_MAX_AGE}; Path=' + this.form.dataset.languageCookiePath"
                " + '; SameSite=Lax' + (window.location.protocol === 'https:' ? '; Secure' : '');"
                " this.form.requestSubmit()"
            ),
        ),
        HiddenInput(name="page", value="", data_aeozdash_language_page=True),
        HiddenInput(name="query", value="", data_aeozdash_language_query=True),
        action=language_path,
        method="post",
        data_language_cookie_path=cookie_path,
        cls="aeozdash-language-form",
    )


def Page(
    title: Optional[str],
    dashboard_items: dict[str, str],
    content: Any,
    footer_content: Any,
    footer_path: str,
) -> Div:
    """Generates a full-page layout with a header, dashboard items, content, and footer.

    Args:
        title (Optional[str]): The page title; the dashboard item of the same name is active.
        dashboard_items (dict[str, str]): A dictionary of dashboard items.
        content (Any): The main content for the page.
        footer_content (Any): Footer content.
        footer_path (Any): Path to reload footer content from.

    Returns:
        Div: A `Div` element representing the entire page layout.
    """
    return Div(
        Div(
            Div(
                Div(
                    Img(src=AEOZDASH_LOGO_DATA_URI, alt="AEOZ", cls="aeozdash-logo-light"),
                    Img(src=AEOZDASH_LOGO_DARK_DATA_URI, alt="AEOZ", cls="aeozdash-logo-dark"),
                    cls="aeozdash-brand",
                ),
                Button(
                    UkIcon("menu"),
                    type="button",
                    cls=(ButtonT.ghost, ButtonT.icon, "aeozdash-mobile-only"),
                    data_aeozdash_menu_toggle=True,
                    title=tr("Open navigation"),
                    aria_label=tr("Open navigation"),
                ),
                Div(
                    DashboardTabs(dashboard_items, active=title),
                    Div(ColorModeSelect(), LanguageSelect(), cls="aeozdash-header-tools"),
                    cls="aeozdash-nav-panel",
                ),
                cls="aeozdash-header-row",
            ),
            cls="aeozdash-header",
        ),
        Div(
            DashboardHeader(title),
            DashboardContent(content),
            DashboardLoadingOverlay(),
            DashboardFooter(footer_content, path=footer_path),
            cls="aeozdash-main",
        ),
        # The page is rendered on the server: tell the browser and the scripts its language
        Script(f"document.documentElement.lang = {json.dumps(display_language())};"),
        cls="aeozdash-shell",
        # Texts of the copy buttons that highlight.js adds in the browser
        data_aeozdash_copy=tr("Copy"),
        data_aeozdash_copied=tr("Copied!"),
        data_aeozdash_copied_alert=tr("Copied to clipboard"),
    )
