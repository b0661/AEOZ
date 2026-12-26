"""Actions of AEOZdash pages: the htmx controls that send them, their dispatch and their errors.

A control posts its action with the request data to the route of its page (``action_attrs``).
The page dispatches the action to its handler (``dispatch``), which returns the status the page
shows. A call to the AEOZ application that fails is caught at the call site (ADR 0019) and shown
with ``client_error``.

Typical usage in a page::

    status = dispatch(data, {"clear": lambda data: clear_cache(aeoz)}, category="cache")
    ...
    Button(tr("Clear all"), **action_attrs(PAGE_PATH, "clear", category="cache"))
"""

import json
from typing import Any, Callable, Literal, Mapping, Optional, TypeVar, Union

from aeoz.applications.aeozdash.aeozclient import AeozClientError
from aeoz.applications.aeozdash.components.html import FT
from aeoz.applications.aeozdash.components.widgets import Error
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.translation import tr

T = TypeVar("T")

# Where the answer of a page action goes unless the control says otherwise
PAGE_CONTENT = "#page-content"


def action_vals(
    action: Optional[str] = None,
    *,
    js: Optional[Mapping[str, str]] = None,
    values: Optional[Mapping[str, Any]] = None,
    **vals: Any,
) -> str:
    """Return the ``hx_vals`` of a control: the action and the values it sends.

    The values are JSON, so no text of a value can break out of it. Values read in the browser
    when the control is used, e.g. of an input, are JavaScript expressions in ``js``; they make
    the result a ``js:{...}`` value that htmx evaluates.

    Args:
        action (Optional[str]): The action, sent as ``action``. None sends none.
        js (Optional[Mapping[str, str]]): JavaScript expressions by the name of their value, sent
            after the other values.
        values (Optional[Mapping[str, Any]]): Values to send whose names are known only when the
            control is built.
        **vals (Any): The values to send, by name.

    Returns:
        str: The value of ``hx_vals``.
    """
    static = {"action": action} if action is not None else {}
    static.update(vals)
    static.update(values or {})
    if not js:
        return json.dumps(static)
    items = [f"{json.dumps(name)}: {json.dumps(value)}" for name, value in static.items()]
    items += [f"{json.dumps(name)}: {expression}" for name, expression in js.items()]
    return "js:{ " + ", ".join(items) + " }"


def action_attrs(
    path: str,
    action: Optional[str] = None,
    *,
    js: Optional[Mapping[str, str]] = None,
    target: Optional[str] = PAGE_CONTENT,
    method: Literal["post", "put", "get"] = "post",
    values: Optional[Mapping[str, Any]] = None,
    **vals: Any,
) -> dict[str, str]:
    """Return the htmx attributes of a control that sends an action to a page.

    Spread them into the tag of the control, e.g. ``Button(..., **action_attrs(...))``.

    Args:
        path (str): Route of the page inside the app, e.g. ``/aeozdash/admin``.
        action (Optional[str]): The action, see ``action_vals``.
        js (Optional[Mapping[str, str]]): Values read in the browser, see ``action_vals``.
        target (Optional[str]): Where the answer goes; None leaves it to htmx (the control).
        method (Literal["post", "put", "get"]): The HTTP method of the request.
        values (Optional[Mapping[str, Any]]): Values named at run time, see ``action_vals``.
        **vals (Any): The values to send, by name.

    Returns:
        dict[str, str]: ``hx_post`` (or ``hx_put``, ``hx_get``), ``hx_target`` (unless None) and
        ``hx_vals`` (unless the control sends no values, e.g. a form that sends its fields).
    """
    attrs = {f"hx_{method}": request_url_for(path)}
    if target is not None:
        attrs["hx_target"] = target
    if action is not None or js or values or vals:
        attrs["hx_vals"] = action_vals(action, js=js, values=values, **vals)
    return attrs


def dispatch(
    data: Optional[dict],
    table: Mapping[str, Callable[[dict], T]],
    category: Optional[str] = None,
) -> Optional[Union[T, FT]]:
    """Run the handler of the action of a request.

    Args:
        data (Optional[dict]): The request data, with the action in ``action``.
        table (Mapping[str, Callable[[dict], T]]): The handlers by action. A handler takes the
            request data and returns the status to show.
        category (Optional[str]): Only requests of this ``category`` are handled, e.g. the card of
            a page the control is in. None handles any.

    Returns:
        Optional[Union[T, FT]]: The status of the handler, an error for an action the table does
        not know, or None if the request carries no action (of the category).
    """
    if not data or (category is not None and data.get("category") != category):
        return None
    action = data.get("action")
    if not action:
        return None
    handler = table.get(str(action))
    if handler is None:
        return Error(tr("Unknown action '{action}'.", action=action))
    return handler(data)


def status_of(data: Optional[dict], status: Optional[T], *actions: str) -> Optional[T]:
    """Return the status of a dispatched action for the control of one of ``actions``.

    A page shows the status of an action next to its control.

    Args:
        data (Optional[dict]): The request data, with the action in ``action``.
        status (Optional[T]): The status ``dispatch`` returned.
        *actions (str): The actions of the control.

    Returns:
        Optional[T]: The status if the request was one of ``actions``, else None.
    """
    return status if data and data.get("action") in actions else None


def unknown_status(
    data: Optional[dict], status: Optional[T], table: Mapping[str, Any]
) -> Optional[T]:
    """Return the status of a dispatched action that no control of the page has.

    The error ``dispatch`` returned for an unknown action has no control to be shown next to.

    Args:
        data (Optional[dict]): The request data, with the action in ``action``.
        status (Optional[T]): The status ``dispatch`` returned.
        table (Mapping[str, Any]): The table ``dispatch`` ran the action from.

    Returns:
        Optional[T]: The status if the action is not in ``table``, else None.
    """
    if status is None or not data or data.get("action") in table:
        return None
    return status


def client_error(what: str, error: AeozClientError) -> FT:
    """Return the error to show when a call to the AEOZ application failed.

    Args:
        what (str): What failed, as a translated sentence without the error, e.g.
            ``tr("Can not clear all cache files on the AEOZ application")``.
        error (AeozClientError): The error of the call.

    Returns:
        FT: The error message.
    """
    return Error(f"{what}: {error}")
