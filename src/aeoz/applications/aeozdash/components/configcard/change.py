"""Change flow of the configuration edit card.

Sets a configuration value, or adds, deletes or changes one entry of a group, on the AEOZ
application, and remembers the result in the view state of the visitor, so the card of the value
shows the error, if any, and stays open.
"""

import json
import re
from typing import (
    Any,
    Optional,
)

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
    AeozConfigChanged,
)
from aeoz.applications.aeozdash.components.configcard.uihints import (
    UI_HINTS,
)
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.configsecrets import is_secret_key, mask_value, redact


def _without_secrets(key: str, value: Any, value_text: str) -> str:
    """Text of a submitted configuration value that may be shown to other visitors.

    Args:
        key (str): Name of the configuration value.
        value (Any): The submitted value.
        value_text (str): The submitted text of the value.

    Returns:
        str: The text if there is no secret in it. Otherwise the text with masked secrets, which
            EOS ignores if it is submitted again. Empty if the secrets can not be told apart, as
            the text is not valid JSON.
    """
    name = key.replace("/", ".").rsplit(".", 1)[-1]
    if is_secret_key(name) and not isinstance(value, (dict, list)):
        masked = mask_value(name, value)
        return value_text if masked == value else str(masked)
    if isinstance(value, (dict, list)):
        masked = redact(value)
        return value_text if masked == value else json.dumps(masked)
    if any(is_secret_key(word) for word in re.findall(r"\w+", value_text)):
        return ""
    return value_text


class EntryChanged(AeozConfigChanged):
    """The value or entry to change is not the one shown any more: it changed meanwhile."""


def _conflict_text(exc: AeozConfigChanged) -> str:
    """Why a change was refused as a conflict, in the display language.

    AEOZdash's own conflicts (``EntryChanged``) are already translated; the client's message
    is English, as it is also logged, so the same sentence is shown translated instead.
    """
    if isinstance(exc, EntryChanged):
        return str(exc)
    return tr("It was changed meanwhile, nothing was changed. Check it and try again.")


def _config_update(aeoz: AeozClient, data: dict, view: VisitorView) -> None:
    """Set a configuration value on the AEOZ application.

    The result is remembered in the view state of the visitor, so that the configuration card of
    the value shows the error, if any, and stays open when the page is rendered again. Secrets
    are never remembered.

    A form that builds the new value from the value it shows, e.g. a list with one item more,
    also sends that shown value as JSON text in ``shown``. The value is then set only if it is
    still the one shown, with the ``ETag`` of the value read, so nothing changed elsewhere
    meanwhile is lost. Otherwise nothing is changed and the card shows the value as it is.

    A text form sends the value it was opened with in ``current`` instead. The check is the same,
    but the card keeps the submitted text after an error.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (dict): Request data with the config name in ``key``, the new value in ``value`` and
            optionally the value the form showed in ``shown`` or ``current``.
        view (VisitorView): View state of the visitor.
    """
    key = data["key"]
    value_json_str: str = data.get("value", "")
    try:
        value = json.loads(value_json_str)
    except Exception:
        if value_json_str in ("None", "none", "Null", "null"):
            value = None
        else:
            value = value_json_str
    shown_value = _without_secrets(key, value, value_json_str)

    secret = shown_value != value_json_str
    shown_text = data.get("shown")
    if shown_text is not None:
        # The card shows the value as it is after the change, not one built from an old one
        shown_value = ""
    else:
        shown_text = data.get("current")

    error = None
    config = None

    def unless_changed(current: Any) -> Any:
        if current != json.loads(str(shown_text)):
            raise EntryChanged(
                tr("It was changed meanwhile, nothing was changed. Check it and try again.")
            )
        return value

    try:
        if shown_text is None:
            config = aeoz.set_config(key, value)
        else:
            config = aeoz.change_config(key, unless_changed)
    except AeozConfigChanged as exc:
        error = tr("Can not set {key}: {error}", key=key, error=_conflict_text(exc))
    except AeozClientError as err:
        error = _update_error(key, aeoz, err, value, secret)
    except ValueError as exc:
        error = tr("Can not set {key}: {error}", key=key, error=exc)
    _remember_update(view, key, error, shown_value)


def _changed_group(
    group: Any,
    items: bool,
    action: str,
    entry_key: Optional[str],
    entry: Any,
    change: Optional[dict[str, Any]] = None,
) -> Any:
    """Return a group of configuration entries with one entry added, deleted or changed.

    Args:
        group (Any): The group as it is now: a map of entries by key, or a list of items.
            None is an empty group.
        items (bool): Whether the group is a list of items, not a map of entries by key.
        action (str): ``add_entry`` or ``delete_entry``, or for a list ``change_entry``.
        entry_key (Optional[str]): Key of the entry in a map; index of the item in a list.
            Not needed to add an item to a list.
        entry (Any): The entry to add, or for a list the item to delete or change as it was shown.
        change (Optional[dict[str, Any]]): The fields to set in the item to change.

    Returns:
        Any: The group with the change. Every other entry stays as it is now.

    Raises:
        ValueError: If the key is missing or not possible, or the action is unknown.
        EntryChanged: If the entry to delete is not there any more, or the item to delete or
            change is no longer the one at its index.
    """
    if not items:
        entries = dict(group or {})
        if not entry_key:
            raise ValueError(tr("The name of the entry is missing."))
        if action == "add_entry":
            if "." in entry_key or "/" in entry_key:
                # Both separate the parts of a configuration name.
                raise ValueError(
                    tr(
                        "The name '{entry_key}' contains a dot or a slash. Choose a name without "
                        "them.",
                        entry_key=entry_key,
                    )
                )
            entries[entry_key] = entry
        elif action == "delete_entry":
            if entry_key not in entries:
                raise EntryChanged(
                    tr(
                        "'{entry_key}' is not there any more, nothing was deleted. "
                        "Check the current entries.",
                        entry_key=entry_key,
                    )
                )
            del entries[entry_key]
        else:
            raise ValueError(tr("Unknown change '{action}'.", action=action))
        return entries
    listed = list(group or [])
    if action == "add_entry":
        return [*listed, entry]
    if action not in ("delete_entry", "change_entry"):
        raise ValueError(tr("Unknown change '{action}'.", action=action))
    index = int(entry_key) if entry_key is not None and entry_key.isdigit() else -1
    if not 0 <= index < len(listed) or listed[index] != entry:
        if action == "delete_entry":
            raise EntryChanged(
                tr("The list was changed meanwhile, nothing was deleted. Check the current items.")
            )
        raise EntryChanged(
            tr("The list was changed meanwhile, nothing was changed. Check the current items.")
        )
    if action == "change_entry":
        return [*listed[:index], {**listed[index], **(change or {})}, *listed[index + 1 :]]
    return listed[:index] + listed[index + 1 :]


def _config_entry_change(aeoz: AeozClient, data: dict, view: VisitorView) -> None:
    """Add, delete or change one entry of a group of configuration values on the AEOZ application.

    The group is read as it is now and changed by this one entry, so entries that were added or
    changed elsewhere since the page was shown are kept. The change is sent with the ``ETag`` of
    the value read: if the group changes in between, EOS refuses it and nothing changes. Without
    an ``ETag``, e.g. from an older EOS, nothing is changed.

    The group itself is never remembered for the card: its editor shows the group as it is.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (dict): Request data: the config name in ``key``, the change in ``action``
            (``add_entry``, ``delete_entry`` or ``change_entry``), and ``entry_key``, ``entry``
            and ``change`` as needed by ``_changed_group``. ``entry`` and ``change`` are JSON text.
    """
    key = data["key"]
    error = None
    config = None
    secret = False
    hint = UI_HINTS.get(key)

    def changed(group: Any) -> Any:
        nonlocal secret
        entry_text = data.get("entry")
        entry = json.loads(entry_text) if entry_text else None
        change_text = data.get("change")
        change = json.loads(change_text) if change_text else None
        new_group = _changed_group(
            group,
            hint is not None and hint.form == "items",
            data["action"],
            data.get("entry_key"),
            entry,
            change,
        )
        group_text = json.dumps(new_group)
        secret = _without_secrets(key, new_group, group_text) != group_text
        return new_group

    try:
        config = aeoz.change_config(key, changed)
    except AeozConfigChanged as exc:
        error = tr("Can not change {key}: {error}", key=key, error=_conflict_text(exc))
    except AeozClientError as err:
        error = _update_error(key, aeoz, err, None, secret)
    except ValueError as exc:
        error = tr("Can not change {key}: {error}", key=key, error=exc)
    _remember_update(view, key, error, "")


def _update_error(
    key: str,
    aeoz: AeozClient,
    err: AeozClientError,
    value: Any,
    secret: bool,
) -> str:
    """Message of a configuration change that the AEOZ application refused.

    Args:
        key (str): Name of the configuration value.
        aeoz (AeozClient): Client of the AEOZ application.
        err (AeozClientError): The error.
        value (Any): The value sent, shown if the AEOZ application gives no details.
        secret (bool): Whether the value may contain a secret: then no details are shown.

    Returns:
        str: The message.
    """
    if err.status_code is None:
        # The change may be in effect nevertheless.
        return tr(
            "The AEOZ application gave no valid answer. Check whether {key} was changed: {error}",
            key=key,
            error=err,
        )
    if secret:
        # The details may contain the value
        reason = tr(
            "{status}: the details are not shown, as the value contains a secret",
            status=err.status_code,
        )
    elif err.detail:
        reason = str(err)
    else:
        reason = tr(
            "{status}: No error details for value '{value}'", status=err.status_code, value=value
        )
    return tr("Can not set {key} on {url}: {reason}", key=key, url=aeoz.base_url, reason=reason)


def _remember_update(view: VisitorView, key: str, error: Optional[str], shown_value: str) -> None:
    """Remember the result of a configuration change for the card of the value.

    Args:
        view (VisitorView): View state of the visitor.
        key (str): Name of the configuration value.
        error (Optional[str]): The error, if any.
        shown_value (str): The submitted value, with secrets masked, to show if the AEOZ
            application rejected it.
    """
    # Mark all updates as closed
    for k in view.config_update_latest:
        view.config_update_latest[k]["open"] = False
    # Remember this update as latest one
    view.config_update_latest[key] = {
        "error": error,
        # After success, the edit field follows the configuration read from the AEOZ application.
        "value": shown_value if error is not None else "",
        "open": True,
    }


def apply_change(aeoz: AeozClient, data: dict, view: VisitorView) -> bool:
    """Apply the change a configuration edit card sent, if the request carries one.

    The change is made only if the value, or the entry of a group, is still the one the card
    showed. The result is remembered in the view state of the visitor, so the card shows it when
    the page is rendered again.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (dict): Request data of the page. The change is in ``action``: ``update`` sets a
            value, ``add_entry`` and ``delete_entry`` change one entry of a group.
        view (VisitorView): View state of the visitor.

    Returns:
        bool: Whether the request carried a change of a card.
    """
    action = data.get("action")
    if action == "update":
        _config_update(aeoz, data, view)
    elif action in ("add_entry", "delete_entry"):
        _config_entry_change(aeoz, data, view)
    else:
        return False
    return True


def change_entry(
    aeoz: AeozClient,
    key: str,
    index: int,
    entry: Any,
    change: dict[str, Any],
    view: VisitorView,
) -> Optional[str]:
    """Set fields of one item of a list of configuration values on the AEOZ application.

    The item is changed only if it is still the one shown, whatever else changed in the list
    meanwhile. The card of the list shows the result; the cards of the changed fields forget
    earlier results.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        key (str): Dotted name of the list, e.g. ``pvforecast.planes``.
        index (int): Index of the item.
        entry (Any): The item as it was shown.
        change (dict[str, Any]): The fields to set and their new values.
        view (VisitorView): View state of the visitor.

    Returns:
        Optional[str]: Why the change failed, or None if it was made.
    """
    _config_entry_change(
        aeoz,
        {
            "key": key,
            "action": "change_entry",
            "entry_key": str(index),
            "entry": json.dumps(entry),
            "change": json.dumps(change),
        },
        view,
    )
    error = view.config_update_latest[key]["error"]
    if error is None:
        for field in change:
            # The card of the field would still show the result of an earlier change.
            view.config_update_latest.pop(f"{key}.{index}.{field}", None)
    return None if error is None else str(error)


def changed_section(view: VisitorView, section: str) -> bool:
    """Whether the visitor changed a value of a section, so it is shown open.

    The names remembered include sub-fields of items (e.g. ``pvforecast.planes.2.module_model``)
    that are no key of the details of the configuration.

    Args:
        view (VisitorView): View state of the visitor.
        section (str): Name of the section, the first part of the names of its values.

    Returns:
        bool: Whether a change of a value of the section is to be shown.
    """
    return any(
        info.get("open")
        for key, info in view.config_update_latest.items()
        if key == section or key.startswith(f"{section}.")
    )
