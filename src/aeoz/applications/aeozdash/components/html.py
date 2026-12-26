"""The HTML tags of AEOZdash and the FastHTML pieces it is built on.

The only AEOZdash module that imports FastHTML and MonsterUI (ADR 0025): every page and
component imports its tags from here. The tags are MonsterUI's styled ones, so the same tag
looks the same on every page. Where a styled tag looks wrong, a call passes ``cls=``; where
that is not enough, it provides a tag of its own, or one of FastHTML's:

- ``Select``: FastHTML's native ``<select>`` with Franken UI's ``uk-select``. MonsterUI's
  ``Select`` renders a ``<uk-select>`` element with a hidden ``<select>``, which the forms and
  htmx triggers of AEOZdash do not work with.
- ``HiddenInput``: a hidden field without ``uk-input``, which would show it as an empty box.
- ``ButtonLink``: a link that looks like MonsterUI's ``Button``, e.g. for a download.
- ``Script``, ``Style`` and ``Meta``: FastHTML's. MonsterUI has no styled ones, and its plain
  ``Script`` and ``Style`` escape the code they hold.
"""

from typing import Any

from fasthtml.common import Base, Datalist, HtmxResponseHeaders, HttpHeader
from fasthtml.common import Input as _PlainInput
from fasthtml.common import Meta, Script
from fasthtml.common import Select as _NativeSelect
from fasthtml.common import Style, to_xml
from fasthtml.core import def_htmx_cfg
from monsterui.core import FastHTML, scrollspy_style
from monsterui.foundations import stringify
from monsterui.franken import (
    FT,
    H1,
    H3,
    H4,
    A,
    Button,
    ButtonT,
    Card,
    CardTitle,
    CheckboxX,
    Code,
    Details,
    Div,
    DivFullySpaced,
    DivHStacked,
    DividerLine,
    DivLAligned,
    DivRAligned,
    Fieldset,
    Form,
    FormLabel,
    Grid,
    Img,
    Input,
    Kbd,
    LabelCheckboxX,
    Li,
    NavContainer,
    NavT,
    NotStr,
    Option,
    Options,
    P,
    Pre,
    Span,
    Summary,
    Table,
    Tbody,
    Td,
    TextArea,
    Th,
    Thead,
    Tr,
    UkIcon,
)


def Select(*c: Any, cls: Any = (), **kwargs: Any) -> FT:
    """A native ``<select>`` with Franken UI's styling, like MonsterUI's ``Input``.

    Args:
        *c: The options.
        cls: Classes in addition to the styling, e.g. for the layout.
        **kwargs: Attributes of the select, e.g. ``name`` or ``hx_post``.

    Returns:
        A ``<select class="uk-select ...">``.
    """
    return _NativeSelect(*c, cls=("uk-select", stringify(cls)), **kwargs)


def ButtonLink(*c: Any, cls: Any = ButtonT.default, **kwargs: Any) -> FT:
    """A link that looks like a button, e.g. for a download or an external page.

    Args:
        *c: Content of the link.
        cls: Button style and further classes, as for ``Button`` (``ButtonT``).
        **kwargs: Attributes of the link, e.g. ``href`` and ``download``.

    Returns:
        An ``<a>`` with the classes of MonsterUI's ``Button``.
    """
    return A(*c, cls=("uk-btn", stringify(cls)), **kwargs)


def HiddenInput(**kwargs: Any) -> FT:
    """A hidden form field.

    MonsterUI's ``Input`` adds ``uk-input``, whose ``display: inline-block`` shows a hidden
    field as an empty box.

    Args:
        **kwargs: Attributes of the field, e.g. ``name`` and ``value``.

    Returns:
        An ``<input type="hidden">`` without styling.
    """
    return _PlainInput(type="hidden", **kwargs)


__all__ = [
    "FT",
    "H1",
    "H3",
    "H4",
    "A",
    "Base",
    "Button",
    "ButtonLink",
    "ButtonT",
    "Card",
    "CardTitle",
    "CheckboxX",
    "Code",
    "Datalist",
    "Details",
    "Div",
    "DivFullySpaced",
    "DivHStacked",
    "DividerLine",
    "DivLAligned",
    "DivRAligned",
    "FastHTML",
    "Fieldset",
    "Form",
    "FormLabel",
    "Grid",
    "HiddenInput",
    "HtmxResponseHeaders",
    "HttpHeader",
    "Img",
    "Input",
    "Kbd",
    "LabelCheckboxX",
    "Li",
    "Meta",
    "NavContainer",
    "NavT",
    "NotStr",
    "Option",
    "Options",
    "P",
    "Pre",
    "Script",
    "Select",
    "Span",
    "Style",
    "Summary",
    "Table",
    "Tbody",
    "Td",
    "TextArea",
    "Th",
    "Thead",
    "Tr",
    "UkIcon",
    "def_htmx_cfg",
    "scrollspy_style",
    "stringify",
    "to_xml",
]
