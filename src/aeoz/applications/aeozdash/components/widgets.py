"""Generic widgets of AEOZdash: status messages, badges, text views, sections and buttons."""

import json
from typing import Any, Literal, Optional, Union
from urllib.parse import quote

from aeoz.applications.aeozdash.components.html import (
    H3,
    H4,
    A,
    Button,
    ButtonT,
    Code,
    Details,
    Div,
    DivLAligned,
    Img,
    P,
    Pre,
    Span,
    Summary,
    UkIcon,
    stringify,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.translation import (
    tr,
)

# ---------------------------------------------------------------------------
# HTMX CONTEXT
# ---------------------------------------------------------------------------
# The forms of the Config page and of its configuration cards send these elements
# with each request. Then the page keeps their values when htmx swaps the content.
# The menu tabs, the footer and the page loader do not include these elements. On the
# Config page they would send its search text to every page and to the footer, which
# need none of it; elsewhere htmx would not find the elements.
# ---------------------------------------------------------------------------

HTMX_STATE_ELEMENTS = [
    "#config-search",  # search/filter state
]

HTMX_INCLUDE = ", ".join(HTMX_STATE_ELEMENTS)


JSON_PLAIN_TEXT_MAX = 80


def json_is_plain(data: object) -> bool:
    """Return whether a JSON value can skip syntax highlighting."""
    if isinstance(data, str):
        return len(data) <= JSON_PLAIN_TEXT_MAX
    return not isinstance(data, (dict, list, tuple)) or not data


def JsonView(data: Any) -> Pre:
    """Render structured data as formatted JSON inside a styled <pre> block.

    The data is serialized to JSON using indentation for readability and
    UTF-8 characters are preserved. The JSON is wrapped in a <code> element
    with syntax highlighting for structured values and long text, and then
    placed inside a <pre> container with MonsterUI-compatible styling.

    The JSON output is height-constrained and scrollable to safely display
    large payloads without breaking the page layout.

    Args:
        data: Any JSON-serializable Python object to render.

    Returns:
        A FastHTML `Pre` element containing a formatted JSON representation
        of the input data.
    """
    code_str = json.dumps(data, indent=2, ensure_ascii=False)
    return Pre(
        Code(code_str, cls="nohighlight" if json_is_plain(data) else "language-json"),
        cls="rounded-lg bg-muted p-3 max-h-[30vh] overflow-y-auto overflow-x-hidden whitespace-pre-wrap",
    )


def TextView(*c: Any, cls: Optional[Union[str, tuple]] = None, **kwargs: Any) -> Pre:
    """Render plain text with preserved line breaks and wrapped long lines.

    This view uses a <pre> element with whitespace wrapping enabled so that
    newline characters are respected while long lines are wrapped instead
    of causing horizontal scrolling.

    Args:
        *c (Any): Positional arguments representing the TextView content.
        cls (Optional[Union[str, tuple]]): Additional CSS classes for styling. Defaults to None.
        **kwargs (Any): Additional keyword arguments passed to the `Pre`.

    Returns:
        A FastHTML `Pre` element that displays the text with preserved
        formatting and line wrapping.
    """
    new_cls = "whitespace-pre-wrap"
    if cls:
        new_cls += f"{stringify(cls)}"
    kwargs["cls"] = new_cls
    return Pre(*c, **kwargs)


# Colors of the status messages from the theme of AEOZdash, readable in light and
# dark mode: (box, icon).
STATUS_TONES: dict[str, tuple[str, str]] = {
    "success": ("bg-primary/10 border-primary/40", "text-primary"),
    "info": ("bg-muted border-border", "text-muted-foreground"),
    "error": ("bg-destructive/10 border-destructive/40", "text-destructive"),
}


def StatusMessage(tone: str, icon: str, *c: Any) -> Div:
    """A status message box in the colors of the AEOZdash theme.

    Args:
        tone: ``"success"``, ``"info"`` or ``"error"``, see ``STATUS_TONES``.
        icon: Name of the icon.
        *c: Content of the message.

    Returns:
        The message box, with ``role="alert"``.
    """
    box_cls, icon_cls = STATUS_TONES[tone]
    return Div(
        DivLAligned(
            UkIcon(icon, cls=icon_cls),
            *c,
        ),
        role="alert",
        cls=f"rounded-lg border p-3 text-foreground {box_cls}",
    )


def Success(*c: Any) -> Div:
    return StatusMessage("success", "check", TextView(*c))


def Info(*c: Any) -> Div:
    return StatusMessage("info", "info", TextView(*c))


def Error(*c: Any) -> Div:
    return StatusMessage("error", "triangle-alert", TextView(*c))


def ConfigButton(*c: Any, cls: Optional[Union[str, tuple]] = None, **kwargs: Any) -> Button:
    """Creates a styled button for configuration actions.

    Args:
        *c (Any): Positional arguments representing the button's content.
        cls (Optional[Union[str, tuple]]): Additional CSS classes for styling. Defaults to None.
        **kwargs (Any): Additional keyword arguments passed to the `Button`.

    Returns:
        Button: A styled `Button` component for configuration actions.
    """
    return Button(
        *c, cls=f"{ButtonT.primary} {stringify(cls or ())}".strip(), submit=False, **kwargs
    )


def DeviceType(types_path: str, device_type: str, size: Literal["large", "small"] = "large") -> Div:
    """Picture of the device of a device type and a link to its device page.

    AEOZdash serves them below ``types_path``: ``<types_path>/<type>/image`` relays the picture
    cached by the AEOZ application, ``<types_path>/<type>/product`` redirects to the vendor
    product page, which the picture links, and ``<types_path>/<type>/doc`` to the device page.
    ``<types_path>/<type>/validation`` answers a "not validated" badge for a device type that was
    not validated on a real device, else nothing; it is loaded after the page.
    The picture sits in a box of fixed size, so pictures of any shape take the same room. A
    picture that is not available is replaced by its alt text, still linking the product page.

    Args:
        types_path: AEOZdash path of the device types, e.g. ``"/aeozdash/control/types"``.
        device_type: The device type, e.g. ``"sma:energy-meter"``.
        size: ``"large"`` for a page header, ``"small"`` for a card header.

    Returns:
        The picture and the link.
    """
    base = f"{request_url_for(types_path)}/{quote(device_type, safe='')}"
    new_tab = {"target": "_blank", "rel": "noopener noreferrer"}
    alt = tr("Device of {device_type}", device_type=device_type)
    return Div(
        A(
            Img(
                src=f"{base}/image",
                alt=alt,
                loading="lazy",
                onerror="this.hidden=true;this.nextElementSibling.hidden=false",
            ),
            Span(alt, hidden=True, cls="text-xs underline"),
            href=f"{base}/product",
            title=tr("Product page of {device_type}", device_type=device_type),
            cls="aeozdash-device-picture",
            **new_tab,
        ),
        A(
            tr("Device documentation"),
            href=f"{base}/doc",
            cls="uk-link text-xs underline",
            **new_tab,
        ),
        Div(hx_get=f"{base}/validation", hx_trigger="load", hx_swap="outerHTML"),
        cls=f"aeozdash-device aeozdash-device-{size}",
    )


def NotValidatedBadge(device_type: str) -> Div:
    """Warning that a device type was not validated on a real device."""
    return Div(
        Badge("triangle-alert", tr("not validated"), "warn"),
        title=tr(
            "{device_type} was not validated on a real device: check its readings and what it "
            "does on the device page.",
            device_type=device_type,
        ),
        cls="aeozdash-not-validated",
    )


def Badge(icon: str, text: str, tone: str = "muted") -> Div:
    """A small pill with an icon and a label.

    tone: 'muted' (neutral), 'accent' (highlighted), 'warn' (attention).
    """
    palette = {
        "muted": "bg-muted text-muted-foreground border-border",
        "accent": "bg-primary/10 text-primary border-primary/30",
        "warn": "bg-destructive/10 text-destructive border-destructive/30",
    }[tone]
    return DivLAligned(
        UkIcon(icon, cls="w-3.5 h-3.5 shrink-0"),
        P(text, cls="text-xs font-mono leading-none"),
        cls=f"inline-flex items-center gap-1 rounded-full border px-2 py-0.5 {palette}",
    )


def CollapsedSection(title: str, *c: Any, open: bool = False, **kwargs: Any) -> Details:
    """A titled section that is collapsed unless ``open``.

    Used e.g. for the JSON views and the raw JSON update input of the list and map
    configuration cards, which only the expert needs.

    Args:
        title: The title shown while collapsed.
        *c: The content of the section.
        open: Show the section expanded.
        **kwargs: Additional keyword arguments passed to the ``Details``, e.g. ``id``.

    Returns:
        Details: The section.
    """
    return Details(
        Summary(
            DivLAligned(
                UkIcon(icon="chevron-right"),
                P(title, cls="text-sm text-muted-foreground"),
            ),
            cls="list-none cursor-pointer",
        ),
        Div(*c, cls="space-y-4 mt-2"),
        open=open,
        **kwargs,
    )


def ConfigSection(
    title: str, *content: Any, open: bool = False, compact: bool = False, **kwargs: Any
) -> Details:
    """Collapsible section for grouping configuration entries.

    Args:
        title: Title shown in the summary.
        *content: Content of the section.
        open: Whether the section is open.
        compact: Smaller title and less padding, e.g. for pages with plots.
        **kwargs: Further attributes of the ``details`` element, e.g. ``data_*``.
    """
    heading = H4(title, cls="text-base") if compact else H3(title, cls="ml-2")
    return Details(
        Summary(
            Div(
                UkIcon("chevron-right", cls="transition-transform group-open:rotate-90"),
                heading,
                cls="flex items-center gap-2 cursor-pointer",
            ),
            cls="list-none",
        ),
        Div(*content, cls="space-y-2 mt-2" if compact else "space-y-3 mt-3"),
        open=open,
        cls="group border rounded-md px-3 py-2" if compact else "group border rounded-lg p-2",
        **kwargs,
    )
