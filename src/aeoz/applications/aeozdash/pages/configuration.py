import enum
import json
import re
from collections.abc import Sequence
from types import UnionType
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Optional,
    TypeVar,
    Union,
    get_args,
    get_origin,
)

from fasthtml.common import Select
from loguru import logger
from monsterui.franken import (
    Card,
    CardTitle,
    Div,
    Grid,
    Input,
    LabelCheckboxX,
    Option,
)

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
    AeozConfigChanged,
)
from aeoz.applications.aeozdash.components.configcard.forms import (
    ConfigCard,
    UpdateError,
    make_config_update_optional_model_form,
)
from aeoz.applications.aeozdash.components.configcard.itemscard import ConfigItemsCard
from aeoz.applications.aeozdash.components.configcard.mapcard import ConfigMapCard
from aeoz.applications.aeozdash.components.configcard.uihints import (
    LAZY_OPTIONS_SOURCES,
    UI_HINTS,
    optional_model_rows,
    register_lazy_options_source,
    resolve_form_factory,
)
from aeoz.applications.aeozdash.components.widgets import (
    HTMX_INCLUDE,
    ConfigSection,
    Error,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import CONFIG_RENDERERS, VisitorView
from aeoz.config.config import ConfigEOS
from aeoz.config.configsecrets import is_secret_key, mask_value, redact
from aeoz.core.pydantic import (
    ComputedFieldInfo,
    FieldInfo,
    PydanticBaseModel,
    PydanticUndefined,
)

T = TypeVar("T")


def get_nested_value(
    dictionary: Union[Dict[str, Any], List[Any]],
    keys: Sequence[Union[str, int]],
    default: Optional[T] = None,
) -> Union[Any, T]:
    """Retrieve a nested value from a dictionary or list using a sequence of keys.

    Args:
        dictionary (Union[Dict[str, Any], List[Any]]): The nested dictionary or list to search.
        keys (Sequence[Union[str, int]]): A sequence of keys or indices representing the path to the desired value.
        default (Optional[T]): A value to return if the path is not found.

    Returns:
        Union[Any, T]: The value at the specified nested path, or the default value if not found.

    Raises:
        TypeError: If the input is not a dictionary or list, or if keys are not a sequence.
        KeyError: If a key is not found in a dictionary.
        IndexError: If an index is out of range in a list.
    """
    if not isinstance(dictionary, (dict, list)):
        raise TypeError("The first argument must be a dictionary or list")
    if not isinstance(keys, Sequence):
        raise TypeError("Keys must be provided as a sequence (e.g., list, tuple)")

    if not keys:
        return dictionary

    try:
        # Traverse the structure
        current = dictionary
        for key in keys:
            if isinstance(current, dict):
                current = current[str(key)]
            elif isinstance(current, list):
                current = current[int(key)]
            else:
                raise KeyError(f"Invalid key or index: {key}")
        return current
    except (KeyError, IndexError, TypeError):
        return default


def get_field_extra_dict(
    subfield_info: Union[FieldInfo, ComputedFieldInfo],
) -> Dict[str, Any]:
    """Extract json_schema_extra.

    Extract regardless of whether it is defined directly
    on the field (Pydantic v2) or inherited from v1 compatibility wrappers.
    Always returns a dictionary.
    """
    # Pydantic v2 location
    extra = getattr(subfield_info, "json_schema_extra", None)
    if isinstance(extra, dict):
        return extra

    # Pydantic v1 compatibility fallbacks
    fi = getattr(subfield_info, "field_info", None)
    if fi is not None:
        extra = getattr(fi, "json_schema_extra", None)
        if isinstance(extra, dict):
            return extra

    return {}


def get_description(
    subfield_info: Union[FieldInfo, ComputedFieldInfo],
    extra: Dict[str, Any],
) -> str:
    """Fetch description.

    Priority:
    1) json_schema_extra["description"]
    2) field_info.description
    3) empty string
    """
    if "description" in extra:
        return str(extra["description"])

    desc = getattr(subfield_info, "description", None)
    return str(desc) if desc is not None else ""


def get_deprecated(
    subfield_info: Union[FieldInfo, ComputedFieldInfo],
    extra: Dict[str, Any],
) -> Optional[Any]:
    """Fetch deprecated.

    Priority:
    1) json_schema_extra["deprecated"]
    2) field_info.deprecated
    3) None
    """
    if "deprecated" in extra:
        return extra["deprecated"]

    return getattr(subfield_info, "deprecated", None)


def get_scope(
    extra: Dict[str, Any],
) -> Optional[list[str]]:
    """Fetch x-scope.

    Returns the value of json_schema_extra["x-scope"] as a list of strings, or None if not set.
    """
    scope = extra.get("x-scope")
    if scope is None:
        return None
    if isinstance(scope, list):
        return [str(s) for s in scope]
    return [str(scope)]


def get_default_value(field_info: Union[FieldInfo, ComputedFieldInfo], regular_field: bool) -> Any:
    """Retrieve the default value of a field as a JSON-safe Python object.

    Handles both ``default`` and ``default_factory`` fields, and converts the
    resulting value to a JSON-safe representation before returning.  This
    covers all non-primitive default types encountered in the EOS config
    models: Pydantic model instances, lists of models, enums, ``Path``
    objects, and anything else that plain ``json.dumps`` would reject.

    For computed fields or fields with no default of any kind, a sentinel
    string is returned instead.

    Args:
        field_info: The field metadata from Pydantic.
        regular_field: ``True`` for a ``FieldInfo`` (regular field),
            ``False`` for a ``ComputedFieldInfo``.

    Returns:
        A JSON-safe Python object (dict, list, str, int, float, bool, or
        ``None``) representing the field default, or ``"N/A"`` when no
        meaningful default exists.
    """
    import pathlib

    if not regular_field or not isinstance(field_info, FieldInfo):
        return "N/A"

    # Resolve the raw default — prefer plain default, fall back to factory
    if field_info.default is not PydanticUndefined:
        val = field_info.default
    elif field_info.default_factory is not None:
        try:
            val = field_info.get_default(call_default_factory=True)
        except Exception:
            return ""
    else:
        return ""

    def _to_json_safe(v: Any) -> Any:
        """Recursively convert a value to a JSON-safe type."""
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        if isinstance(v, PydanticBaseModel):
            return v.model_dump(mode="json")
        if isinstance(v, enum.Enum):
            return v.value
        if isinstance(v, pathlib.PurePath):
            return str(v)
        if isinstance(v, dict):
            return {str(k): _to_json_safe(w) for k, w in v.items()}
        if isinstance(v, (list, tuple, set, frozenset)):
            return [_to_json_safe(item) for item in v]
        # Last resort: str() — at minimum json.dumps won't crash
        return str(v)

    return _to_json_safe(val)


def resolve_nested_types(field_type: Any, parent_types: list[str]) -> list[tuple[Any, list[str]]]:
    """Resolve nested types within a field and return their structure.

    Args:
        field_type (Any): The type of the field to resolve.
        parent_types (List[str]): A list of parent type names.

    Returns:
        List[tuple[Any, List[str]]]: A list of tuples containing resolved types and their parent hierarchy.
    """
    resolved_types: list[tuple[Any, list[str]]] = []

    origin = getattr(field_type, "__origin__", field_type)
    if origin is Union:
        for arg in getattr(field_type, "__args__", []):
            if arg is not type(None):
                resolved_types.extend(resolve_nested_types(arg, parent_types))
    else:
        resolved_types.append((field_type, parent_types))

    return resolved_types


def _optional_model(field_type: Any) -> Optional[type[PydanticBaseModel]]:
    """Return the model of an ``Optional[<model>]`` type, else ``None``."""
    if get_origin(field_type) not in (Union, UnionType):
        return None
    args = get_args(field_type)
    others = [arg for arg in args if arg is not type(None)]
    if len(others) != 1 or len(others) == len(args):
        return None
    model = others[0]
    if isinstance(model, type) and issubclass(model, PydanticBaseModel):
        return model
    return None


def create_config_details(
    model: type[PydanticBaseModel] | type[ConfigEOS], values: dict, values_prefix: list[str] = []
) -> dict[str, dict]:
    """Generate configuration details based on provided values and model metadata.

    The field of an optional sub-model below the top level (e.g.
    ``adapter.control.controllers.<id>.pv_curtailment``) gets a row of its own besides the rows
    of its sub-fields, marked by the key ``"optional-model"`` with the model class.

    Args:
        model: An EOS model or the top-level settings class to extract configuration from.
        values (dict): A dictionary containing the current configuration values.
        values_prefix (list[str]): A list of parent type names that prefixes the model values in the values.

    Returns:
        dict[dict]: A dictionary of configuration details, each represented as a dictionary.
    """
    config_details: dict[str, dict] = {}

    def extract_nested_models(
        subfield_info: Union[ComputedFieldInfo, FieldInfo],
        parent_types: list[str],
        visited: frozenset,
    ) -> None:
        nonlocal values, values_prefix
        regular_field = isinstance(subfield_info, FieldInfo)
        subtype = (
            subfield_info.annotation
            if isinstance(subfield_info, FieldInfo)
            else subfield_info.return_type
        )

        nested_types = resolve_nested_types(subtype, [])
        optional_model = _optional_model(subtype)
        if (
            optional_model is not None
            and isinstance(subfield_info, FieldInfo)
            and len(values_prefix + parent_types) > 1
        ):
            # Row of its own for the on/off switch of an optional sub-model below the top level
            # (the top-level groups, e.g. `general`, are optional in the model only).
            extra = get_field_extra_dict(subfield_info)
            name = ".".join(values_prefix + parent_types)
            config_details[name] = {
                "name": name,
                "value": json.dumps(
                    get_nested_value(values, values_prefix + parent_types, "<unknown>")
                ),
                "default": json.dumps(get_default_value(subfield_info, True)),
                "description": get_description(subfield_info, extra),
                "deprecated": get_deprecated(subfield_info, extra),
                "scope": get_scope(extra),
                "read-only": "rw",
                "type": f"Optional[{optional_model.__name__}]",
                "optional-model": optional_model,
            }
        found_basic = False
        for nested_type, nested_parent_types in nested_types:
            if not isinstance(nested_type, type) or not issubclass(nested_type, PydanticBaseModel):
                if found_basic:
                    continue
                extra = get_field_extra_dict(subfield_info)

                config: dict[str, Optional[Any]] = {}
                config["name"] = ".".join(values_prefix + parent_types)
                config["value"] = json.dumps(
                    get_nested_value(values, values_prefix + parent_types, "<unknown>")
                )
                config["default"] = json.dumps(get_default_value(subfield_info, regular_field))
                config["description"] = get_description(subfield_info, extra)
                config["deprecated"] = get_deprecated(subfield_info, extra)
                config["scope"] = get_scope(extra)
                if isinstance(subfield_info, ComputedFieldInfo):
                    config["read-only"] = "ro"
                    type_description = str(subfield_info.return_type)
                else:
                    config["read-only"] = "rw"
                    type_description = str(subfield_info.annotation)
                config["type"] = (
                    type_description.replace("typing.", "")
                    .replace("pathlib.", "")
                    .replace("NoneType", "None")
                    .replace("<class 'float'>", "float")
                )
                config_details[str(config["name"])] = config
                found_basic = True
            else:
                if nested_type in visited:
                    # Genuine cycle along this path (self-referential model) — stop
                    # recursing here, but do NOT block sibling branches elsewhere.
                    continue
                new_parent_types = parent_types + nested_parent_types
                new_visited = visited | {nested_type}
                for nested_field_name, nested_field_info in list(
                    nested_type.model_fields.items()
                ) + list(nested_type.model_computed_fields.items()):
                    extract_nested_models(
                        nested_field_info,
                        new_parent_types + [nested_field_name],
                        new_visited,
                    )

    for field_name, field_info in list(model.model_fields.items()) + list(
        model.model_computed_fields.items()
    ):
        extract_nested_models(field_info, [field_name], frozenset())

    return config_details


def get_config(aeoz: AeozClient) -> dict[str, Any]:
    """Fetch the configuration from the AEOZ application.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.

    Returns:
        dict[str, Any]: A dict of configuration data.

    Raises:
        AeozClientError: If the configuration can not be fetched.
    """
    try:
        return aeoz.config()
    except AeozClientError as e:
        logger.warning(f"Can not retrieve configuration from {aeoz.base_url}: {e}")
        raise


def config_matches_search(config: dict[str, Any], search: str) -> bool:
    """Tell whether a configuration card matches the text of the search box.

    The text matches when it is part of the name, description, type or value of the card.
    Capital letters and spaces around the text do not matter.
    An empty text matches every card.

    Args:
        config (dict[str, Any]): Configuration details of the value that
            ``create_config_details`` creates.
        search (str): The text of the search box that a person typed.

    Returns:
        bool: True when the card matches the search text.
    """
    term = search.strip().lower()
    if not term:
        return True

    texts = (config["name"], config["description"], config["type"], config["value"])
    return any(term in text.lower() for text in texts)


# ---------------------
# Lazy Options Handling
# ---------------------


def _fetch_cec_names(aeoz: AeozClient, kind: str) -> tuple[str, ...]:
    """Fetch CEC module or inverter names from the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application; it reads the static CEC database once.
        kind: "modules" or "inverters".

    Returns:
        The names, none if the AEOZ application can not give them.
    """
    try:
        return aeoz.pvlib_cec_names(kind)
    except AeozClientError as e:
        logger.warning(f"Can not retrieve CEC {kind} from {aeoz.base_url}: {e}")
        return ()


def _cec_modules_source(aeoz: AeozClient) -> list[str]:
    return list(_fetch_cec_names(aeoz, "modules"))


def _cec_inverters_source(aeoz: AeozClient) -> list[str]:
    return list(_fetch_cec_names(aeoz, "inverters"))


register_lazy_options_source("pvlib.modules", _cec_modules_source)
register_lazy_options_source("pvlib.inverters", _cec_inverters_source)


def config_options(
    aeoz: AeozClient, options_source: str, search: str, select_id: str, name: str, current: str
) -> Select:
    """Return a filtered, capped <select> fragment for a select_lazy field.

    Args:
        aeoz: Client of the AEOZ application, which gives the options.
        options_source: Key of the source of the options.
        search: Text the options must contain.
        select_id: Id of the select element.
        name: Name of the select element.
        current: The value selected now.
    """
    source = LAZY_OPTIONS_SOURCES.get(options_source)
    all_values = source(aeoz) if source else []

    search_l = (search or "").strip().lower()
    matches = [v for v in all_values if search_l in v.lower()] if search_l else all_values
    matches = matches[:50]  # hard cap regardless of source size

    if current and current not in matches:
        # keep the current selection visible even if it doesn't match
        # the active filter, so switching searches never silently loses it
        matches = [current] + matches

    return Select(
        *[Option(v, value=v, selected=(v == current)) for v in matches],
        id=select_id,
        name=name,
        required=True,
        cls="border rounded px-3 py-2 w-full",
    )


# -----------------------------------
# Configuration Visual Representation
# -----------------------------------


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


def config_update(aeoz: AeozClient, data: dict, view: VisitorView) -> None:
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


def changed_group(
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


def config_entry_change(aeoz: AeozClient, data: dict, view: VisitorView) -> None:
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
            and ``change`` as needed by ``changed_group``. ``entry`` and ``change`` are JSON text.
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
        new_group = changed_group(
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


def config_card(
    config: dict[str, Any],
    config_details: dict[str, dict],
    open_name: Optional[str] = None,
    *,
    view: VisitorView,
) -> Optional[Card]:
    """Create the card to show and update a configuration value.

    Args:
        config (dict[str, Any]): Configuration details of the value, as created by
            ``create_config_details``.
        config_details (dict[str, dict]): Configuration details of all values.
        open_name (Optional[str]): Dotted name of a configuration value or map entry to show
            expanded, e.g. ``"adapter.control.controllers.inverter1"``.
        view (VisitorView): View state of the visitor, for the latest change results.

    Returns:
        Optional[Card]: The card, or None if the configuration value is deprecated or is an
        optional sub-model without on/off switch.
    """
    if config["deprecated"]:
        return None
    hint = UI_HINTS.get(config["name"])
    optional_model = config.get("optional-model")
    if optional_model is not None and hint is not None and not hint.optional_switch:
        return None

    update_error = view.config_update_latest.get(config["name"], {}).get("error")
    update_value = view.config_update_latest.get(config["name"], {}).get("value")
    update_open = view.config_update_latest.get(config["name"], {}).get("open")
    if open_name == config["name"]:
        update_open = True

    # Make mypy happy - should never trigger
    if (
        not isinstance(update_error, (str, type(None)))
        or not isinstance(update_value, (str, type(None)))
        or not isinstance(update_open, (bool, type(None)))
    ):
        error_msg = "update_error or update_value or update_open of wrong type."
        logger.error(error_msg)
        raise TypeError(error_msg)

    if hint and hint.form == "items":
        return ConfigItemsCard(
            config=config,
            hint=hint,
            config_details=config_details,
            config_update_latest=view.config_update_latest,
            create_config_details=create_config_details,
        )
    if hint and hint.form == "map_items":
        return ConfigMapCard(
            config=config,
            hint=hint,
            config_details=config_details,
            config_update_latest=view.config_update_latest,
            create_config_details=create_config_details,
            open_name=open_name,
        )
    update_form_factory: Optional[Callable]
    if optional_model is not None:
        update_form_factory = make_config_update_optional_model_form(
            optional_model, config["value"]
        )
    else:
        update_form_factory = resolve_form_factory(hint, config_details) if hint else None
    return ConfigCard(
        config["name"],
        config["type"],
        config["read-only"],
        config["value"],
        config["default"],
        config["description"],
        config["deprecated"],
        config["scope"],
        update_error,
        update_value,
        update_open,
        update_form_factory,
    )


def Configuration(
    aeoz: AeozClient,
    data: Optional[dict] = None,
    *,
    view: VisitorView,
) -> Div:
    """Create a visual representation of the configuration.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict], optional): The search text in ``search``, and the data of a
            config action (``visible`` or ``update``). Defaults to None.
        view (VisitorView): View state of the visitor.

    Returns:
        Div: The Config page with its sections and cards.
    """
    dark = False

    if data and data.get("action", None):
        if data.get("dark", None) == "true":
            dark = True
        if data["action"] == "visible":
            renderer = data.get("renderer", None)
            if renderer in CONFIG_RENDERERS:
                view.config_visible[renderer] = bool(data.get(f"{renderer}-visible", False))
        elif data["action"] == "update":
            config_update(aeoz, data, view)
        elif data["action"] in ("add_entry", "delete_entry"):
            config_entry_change(aeoz, data, view)

    # (Re-)read configuration details to be shure we display actual data
    try:
        config = get_config(aeoz)
    except AeozClientError as e:
        # The result of an update before is still of interest: it may be in effect.
        latest = view.config_update_latest.get(str(data.get("key"))) if data else None
        return Div(
            Error(
                tr(
                    "Can not retrieve configuration from {url}: {error}",
                    url=aeoz.base_url,
                    error=e,
                )
            ),
            UpdateError(str(latest["error"])) if latest and latest["error"] else None,
            cls="space-y-4",
        )

    # Process configuration data
    config_details = create_config_details(ConfigEOS, config)

    # Configuration search
    search_text = str(data.get("search") or "") if data else ""
    # Configuration value or map entry to show expanded, e.g. from a link of another page
    open_name = (data.get("open", "") if data else "").strip() or None

    SearchBar = Card(
        Input(
            placeholder=tr("Search configuration… (name, description, type)"),
            id="config-search",  # included in the requests of the page, see HTMX_INCLUDE
            name="search",
            value=search_text,
            hx_get=request_url_for("/aeozdash/configuration"),
            hx_push_url="true",
            hx_trigger="keyup changed delay:250ms",
            hx_target="#page-content",
            hx_swap="innerHTML",
            hx_vals='js:{ "dark": document.documentElement.classList.contains("dark") }',
            cls="w-full border rounded px-3 py-2",
        )
    )

    ConfigMenu = Card(
        # CheckboxGroup to toggle config data visibility
        Grid(
            *[
                LabelCheckboxX(
                    label=tr(label),
                    id=f"{renderer}-visible",
                    name=f"{renderer}-visible",
                    value="true",
                    checked=view.config_visible.get(renderer, False),
                    hx_post=request_url_for("/aeozdash/configuration"),
                    hx_target="#page-content",
                    hx_swap="innerHTML",
                    hx_vals='js:{ "action": "visible", "renderer": '
                    + '"'
                    + f"{renderer}"
                    + '", '
                    + '"dark": document.documentElement.classList.contains("dark") '
                    + "}",
                    hx_include=HTMX_INCLUDE,
                    # lbl_cls=f"text-{solution_color[renderer]}",
                )
                for renderer, label in CONFIG_RENDERERS.items()
            ],
            cols=4,
        ),
        header=CardTitle(tr("Choose What's Shown")),
    )

    # find some special configuration values
    try:
        max_planes = int(config_details["pvforecast.max_planes"]["value"])
    except Exception:
        max_planes = 0
    logger.debug(f"max_planes: {max_planes}")

    try:
        homeassistant_entity_ids = json.loads(
            config_details["adapter.homeassistant.homeassistant_entity_ids"]["value"]
        )
    except Exception:
        homeassistant_entity_ids = []
    logger.debug(f"homeassistant_entity_ids: {homeassistant_entity_ids}")

    eos_solution_entity_ids = []
    try:
        eos_solution_entity_ids = json.loads(
            config_details["adapter.homeassistant.eos_solution_entity_ids"]["value"]
        )
    except Exception:
        eos_solution_entity_ids = []
    logger.debug(f"eos_solution_entity_ids {eos_solution_entity_ids}")

    eos_device_instruction_entity_ids = []
    try:
        eos_device_instruction_entity_ids = json.loads(
            config_details["adapter.homeassistant.eos_device_instruction_entity_ids"]["value"]
        )
    except Exception:
        eos_device_instruction_entity_ids = []
    logger.debug(f"eos_device_instruction_entity_ids {eos_device_instruction_entity_ids}")

    devices_measurement_keys = []
    try:
        devices_measurement_keys = json.loads(config_details["devices.measurement_keys"]["value"])
    except Exception:
        devices_measurement_keys = []
    logger.debug(f"devices_measurement_keys {devices_measurement_keys}")

    # build visual representation
    sections: dict[str, dict[str, Any]] = {}

    # Sub-fields of optional sub-models that are switched off are not shown
    _, hidden_names = optional_model_rows(config_details, UI_HINTS.get)

    # Fill sections with config cards
    for config_key in sorted(config_details.keys()):
        if config_key in hidden_names:
            continue
        config = config_details[config_key]
        category = config["name"].split(".")[0]

        if (
            # Do not display read only values
            not view.config_visible.get("config-visible-read-only", False)
            and config["read-only"] != "rw"
        ):
            continue

        if not config_matches_search(config, search_text):
            continue

        card = config_card(config, config_details, open_name, view=view)
        if card is None:
            continue

        sections.setdefault(category, {})[config["name"]] = card

    section_components = []

    for category in sorted(sections.keys()):
        # Open if searching OR if last update touched this category — including
        # updates on deeply nested sub-fields (e.g. pvforecast.planes.2.module_model)
        # whose full dotted name never appears as a key in the outer config_details
        # dict, since that dict only holds top-level model fields. ConfigItemsCard
        # resolves per-item sub-fields internally via its own create_config_details
        # call, so we must match against config_update_latest's own keys instead.
        open_section = bool(search_text.strip()) or bool(
            open_name and open_name.startswith(f"{category}.")
        )

        if not open_section:
            open_section = any(
                info.get("open")
                for key, info in view.config_update_latest.items()
                if key == category or key.startswith(f"{category}.")
            )

        cards: list[Card] = []
        for name, card in sections[category].items():
            if name.rsplit(".", 1)[-1] == "provider":
                # Make provider the first config item in category
                cards.insert(0, card)
            else:
                cards.append(card)

        section_components.append(ConfigSection(category, *cards, open=open_section))

    return Div(
        Grid(
            ConfigMenu,
            SearchBar,
        ),
        *section_components,
        cls="space-y-4",
    )
