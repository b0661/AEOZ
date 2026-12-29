"""Card "Find devices" of AEOZdash: device discovery and adding what it found to the configuration.

The card asks the AEOZ application for its discovery methods (``GET /v1/control/discovery/methods``),
shows a form of the hints of the chosen method, built from the JSON schema of the hints, runs a
search (``POST /v1/control/discovery/{method_id}``) and lists the report the AEOZ application keeps
of the searches (``GET /v1/control/discovery/{method_id}/report``) until it is cleared.

"Add this device" adds the proposals of one found device together: its battery
(``devices.batteries``), its inverter device (``devices.inverters``) and its device controller
(``adapter.control.controllers``), in this order, and links them: the inverter device and the
controller get the battery's id as ``battery_id``. A proposal that is already configured is not
added again; its configured id is used for the links. A device the discovery cannot find is added
by hand as a device controller with the required settings of its controller type. Adding goes
through ``change_config`` with the ``ETag`` check of the configuration, like "Add entry" of the
configuration card, and never replaces a configured entry (ADR 0030).

The actions run as step actions of the page that shows the card (``search_devices``,
``add_device``, ``clear_discovery``), in the setup wizard like the place search of the Location
step.
"""

import json
from collections.abc import Mapping
from typing import Any, Optional

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
    AeozConfigChanged,
)
from aeoz.applications.aeozdash.components.action import action_attrs
from aeoz.applications.aeozdash.components.configcard.carditems import (
    item_model_defaults,
    required_field_inputs,
)
from aeoz.applications.aeozdash.components.configcard.change import changed_group
from aeoz.applications.aeozdash.components.configcard.uihints import (
    UI_HINTS,
    discriminated_item_models,
    resolve_item_model,
)
from aeoz.applications.aeozdash.components.html import (
    FT,
    H3,
    Button,
    ButtonT,
    Card,
    Div,
    Fieldset,
    Form,
    FormLabel,
    HiddenInput,
    Input,
    Option,
    P,
    Select,
    Span,
    TextArea,
)
from aeoz.applications.aeozdash.components.widgets import (
    Error,
    Info,
    NotValidatedBadge,
    Success,
)
from aeoz.applications.aeozdash.translation import tr
from aeoz.utils.datetimeutil import to_datetime

CONTROLLERS_KEY = "adapter.control.controllers"
BATTERIES_KEY = "devices.batteries"
INVERTERS_KEY = "devices.inverters"
#: Configuration lists a found device is added to, in the order of adding: the battery first, so
#: that the inverter device and the controller can name it.
ADD_ORDER = (BATTERIES_KEY, INVERTERS_KEY, CONTROLLERS_KEY)
#: Prefix of the inputs of the hints and of the required settings in the posted form.
HINT_PREFIX = "hint_"
SETTING_PREFIX = "setting_"
#: Device id suggestions by controller type or device section; other controller types use the
#: part after the colon.
DEVICE_ID_BASES = {
    "sma:energy-meter": "meter",
    "sma:sunny-tripower-smart-energy": "inverter",
    "byd:battery-box-premium": "battery",
    BATTERIES_KEY: "battery",
    INVERTERS_KEY: "inverter",
}
#: Key that links an entry to the battery of the same found device; set when adding.
BATTERY_LINK = "battery_id"
#: Key of a battery or inverter device that holds the identity of the found device it was added
#: from, so that the discovery shows it as configured.
DISCOVERED_AS = "discovered_as"


def controller_models() -> dict[str, Any]:
    """Settings model of each controller type, e.g. ``{"sma:energy-meter": ...}``."""
    return dict(discriminated_item_models(UI_HINTS[CONTROLLERS_KEY]))


def section_models() -> dict[str, Any]:
    """Settings model of each device section discovery proposes for."""
    return {key: resolve_item_model(UI_HINTS[key]) for key in (BATTERIES_KEY, INVERTERS_KEY)}


def free_device_id(kind: str, taken: set[str]) -> str:
    """First free device id for a controller type or device section, e.g. ``meter1``."""
    base = DEVICE_ID_BASES.get(kind, kind.split(":")[-1] or "device")
    number = 1
    while f"{base}{number}" in taken:
        number += 1
    return f"{base}{number}"


def hints_from_form(schema: dict[str, Any], data: dict) -> dict[str, Any]:
    """The hints a form posted, converted by the JSON schema; empty inputs are left out.

    Numbers become numbers, a list of strings comes one per line; a value that does not convert
    is passed on as text, so that the AEOZ application names what is wrong.
    """
    hints: dict[str, Any] = {}
    for name, prop in schema.get("properties", {}).items():
        raw = data.get(f"{HINT_PREFIX}{name}")
        if raw is None:
            continue
        text = str(raw).strip()
        kind = prop.get("type")
        if kind == "array":
            hints[name] = [line.strip() for line in text.splitlines() if line.strip()]
        elif not text:
            continue
        elif kind in ("number", "integer"):
            try:
                hints[name] = int(text) if kind == "integer" else float(text)
            except ValueError:
                hints[name] = text
        else:
            hints[name] = text
    return hints


def _hint_input(name: str, prop: dict[str, Any], value: Any) -> Optional[FT]:
    """Input of one hint by its JSON schema; None for a type the form does not offer."""
    field_id = f"discovery-hint-{name}".replace("_", "-")
    kind = prop.get("type")
    label = FormLabel(prop.get("title") or name, fr=field_id)
    description = P(prop.get("description", ""), cls="text-xs text-muted-foreground")
    if kind == "array" and prop.get("items", {}).get("type") == "string":
        # A redisplayed form passes the posted text back, the defaults a list.
        items = value.splitlines() if isinstance(value, str) else value or []
        text = "\n".join(str(item).strip() for item in items if str(item).strip())
        control: FT = TextArea(text, id=field_id, name=f"{HINT_PREFIX}{name}", rows="2")
    elif kind in ("number", "integer"):
        limits = {
            key: prop[source]
            for key, source in (
                ("max", "maximum"),
                ("min", "minimum"),
                ("min", "exclusiveMinimum"),  # a number input cannot exclude it, AEOZ checks
            )
            if source in prop
        }
        control = Input(
            id=field_id,
            name=f"{HINT_PREFIX}{name}",
            type="number",
            step="1" if kind == "integer" else "any",
            value="" if value is None else str(value),
            **limits,
        )
    elif kind == "string":
        control = Input(
            id=field_id,
            name=f"{HINT_PREFIX}{name}",
            value="" if value is None else str(value),
        )
    else:
        return None
    return Div(label, control, description, cls="space-y-1")


def _search_form(method: dict[str, Any], values: dict[str, Any], action_path: str) -> FT:
    """Form of the hints of a method, with the search button."""
    schema = method.get("hints_schema") or {}
    inputs = [
        _hint_input(name, prop, values.get(name))
        for name, prop in schema.get("properties", {}).items()
    ]
    return Form(
        P(method.get("description", "")),
        *[item for item in inputs if item is not None],
        HiddenInput(name="discovery_method", value=method.get("method_id", "")),
        HiddenInput(name="action", value="search_devices"),
        Button(
            tr("Search"),
            type="submit",
            cls=ButtonT.primary,
            hx_disabled_elt="this",
        ),
        enctype="application/x-www-form-urlencoded",
        hx_swap="innerHTML",
        cls="space-y-2",
        **action_attrs(action_path),
    )


def unvalidated_controller_types(aeoz: AeozClient) -> set[str]:
    """The controller types not validated on a real device; none if the types are unavailable."""
    try:
        types = aeoz.controller_types()
    except AeozClientError:
        return set()
    return {
        str(view.get("controller_type"))
        for view in types
        if isinstance(view, dict) and not view.get("validated_with")
    }


def _kind(proposal: Mapping[str, Any]) -> str:
    """Controller type of a controller proposal, else its configuration list."""
    config_key = str(proposal.get("config_key") or CONTROLLERS_KEY)
    return (
        str(proposal.get("controller_type") or "") if config_key == CONTROLLERS_KEY else config_key
    )


def _proposal_model(proposal: Mapping[str, Any], models: Mapping[str, Any]) -> Any:
    """Settings model of a proposal: of its controller type or device section; None if unknown."""
    return models.get(_kind(proposal))


def _found_device(
    device: dict[str, Any],
    index: int,
    taken: dict[str, set[str]],
    models: Mapping[str, Any],
    action_path: str,
    unvalidated: frozenset[str] = frozenset(),
) -> FT:
    """One found device with its proposals and "Add this device"; suggested ids go into ``taken``.

    A proposal of a controller type in ``unvalidated`` carries a "not validated" badge.
    """
    name = " ".join(str(part) for part in (device.get("vendor"), device.get("product")) if part)
    details = [
        f"{label}: {device[key]}"
        for key, label in (("serial", tr("serial")), ("address", tr("address")))
        if device.get(key)
    ]
    facts = [f"{key}: {value}" for key, value in (device.get("facts") or {}).items()]
    proposals = [
        p
        for p in device.get("proposals") or []
        if isinstance(p, dict) and str(p.get("config_key") or CONTROLLERS_KEY) in ADD_ORDER
    ]
    # A battery of the same device is linked when adding: its id is not asked for.
    linked = (
        {BATTERY_LINK} if any(p.get("config_key") == BATTERIES_KEY for p in proposals) else set()
    )
    form_id = f"discovery-found-{index}"
    parts = []
    for number, proposal in enumerate(proposals):
        kind = _kind(proposal)
        header = P(Span(kind, cls="font-medium"), " ", json.dumps(proposal.get("settings") or {}))
        if kind in unvalidated:
            header = Div(header, NotValidatedBadge(kind), cls="flex flex-wrap items-center gap-2")
        if proposal.get("configured_as"):
            parts.append(
                Div(
                    header,
                    Info(tr("Configured as {device_id}.", device_id=proposal["configured_as"])),
                )
            )
            continue
        config_key = str(proposal.get("config_key") or CONTROLLERS_KEY)
        device_id = free_device_id(kind, taken.setdefault(config_key, set()))
        taken[config_key].add(device_id)  # the next proposal gets another id
        model = _proposal_model(proposal, models)
        missing: list[str] = []
        if model is not None:
            _defaults, required = item_model_defaults(model)
            missing = [
                field
                for field in required
                if field not in ("controller_type", "device_id", *linked)
                and field not in (proposal.get("settings") or {})
            ]
        part_id = f"{form_id}-{number}"
        inputs, _js = (
            required_field_inputs(model, missing, part_id, f"{SETTING_PREFIX}{number}_")
            if missing
            else ([], [])
        )
        parts.append(
            Div(
                header,
                Div(
                    FormLabel(tr("Device id"), fr=f"{part_id}-device-id"),
                    Input(
                        id=f"{part_id}-device-id",
                        name=f"device_id_{number}",
                        value=device_id,
                        required=True,
                    ),
                    cls="space-y-1",
                ),
                *inputs,
                cls="space-y-2",
            )
        )
    head = [
        P(Span(name or tr("Device"), cls="font-medium"), " ", " · ".join(details)),
        P(" · ".join(facts), cls="text-xs text-muted-foreground") if facts else None,
    ]
    if not proposals:
        return Div(
            *head,
            P(tr("AEOZ cannot add this device.")),
            cls="border-t pt-3 mt-3 space-y-2",
        )
    to_add = [p for p in proposals if not p.get("configured_as")]
    return Div(
        *head,
        Form(
            *parts,
            HiddenInput(name="proposals", value=json.dumps(proposals)),
            HiddenInput(name="discovered_as", value=str(device.get("identity") or "")),
            HiddenInput(name="action", value="add_device"),
            Button(tr("Add this device"), type="submit", cls=ButtonT.primary) if to_add else None,
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            cls="space-y-2",
            **action_attrs(action_path),
        ),
        cls="border-t pt-3 mt-3 space-y-2",
    )


def _manual_form(
    taken: set[str],
    models: dict[str, Any],
    action_path: str,
    unvalidated: frozenset[str] = frozenset(),
) -> FT:
    """Form that adds a device the discovery did not find, by controller type.

    A controller type in ``unvalidated`` is marked "not validated" in the selection.
    """
    groups = []
    for index, (controller_type, model) in enumerate(models.items()):
        _defaults, required = item_model_defaults(model)
        missing = [name for name in required if name != "controller_type"]
        inputs, _js = required_field_inputs(
            model, missing, f"discovery-manual-{index}", SETTING_PREFIX
        )
        selected = index == 0
        groups.append(
            Fieldset(
                Div(
                    FormLabel(tr("Device id"), fr=f"discovery-manual-{index}-device-id"),
                    Input(
                        id=f"discovery-manual-{index}-device-id",
                        name="device_id",
                        value=free_device_id(controller_type, taken),
                        required=True,
                    ),
                    cls="space-y-1",
                ),
                *inputs,
                data_controller_type=controller_type,
                disabled=not selected,
                hidden=not selected,
                # Not MonsterUI's default "flex": it would override "hidden".
                cls="space-y-2",
            )
        )
    return Form(
        P(tr("Add a device that was not found")),
        Select(
            *[
                Option(
                    tr("{type} (not validated)", type=controller_type)
                    if controller_type in unvalidated
                    else controller_type,
                    value=controller_type,
                    selected=index == 0,
                )
                for index, controller_type in enumerate(models)
            ],
            name="controller_type",
            onchange=(
                "this.form.querySelectorAll('fieldset[data-controller-type]').forEach(f => {"
                " const on = f.dataset.controllerType === this.value;"
                " f.disabled = !on; f.hidden = !on; })"
            ),
        ),
        *groups,
        HiddenInput(name="settings", value="{}"),
        HiddenInput(name="action", value="add_device"),
        Button(tr("Add device"), type="submit", cls=ButtonT.default),
        enctype="application/x-www-form-urlencoded",
        hx_swap="innerHTML",
        cls="space-y-2 border-t pt-4 mt-4",
        **action_attrs(action_path),
    )


def _age(text: Any) -> str:
    """How long ago a time of the AEOZ application was, e.g. "5 min ago"."""
    try:
        seconds = (to_datetime(in_timezone="UTC") - to_datetime(text)).total_seconds()
    except (TypeError, ValueError):
        return str(text)
    if seconds < 90:
        return tr("just now")
    if seconds < 90 * 60:
        return tr("{minutes} min ago", minutes=round(seconds / 60))
    if seconds < 36 * 3600:
        return tr("{hours} h ago", hours=round(seconds / 3600))
    return tr("{days} days ago", days=round(seconds / 86400))


def _report(
    aeoz: AeozClient,
    method_id: str,
    suggested: dict[str, set[str]],
    models: Mapping[str, Any],
    action_path: str,
    unvalidated: frozenset[str] = frozenset(),
) -> tuple[Optional[dict[str, Any]], list[Any]]:
    """The report of a method and its parts for the card: age, clear button, notes, devices."""
    try:
        report = aeoz.discovery_report(method_id)
    except AeozClientError as exc:
        return None, [Error(tr("The results could not be read: {error}", error=exc))]
    if report is None:
        return None, []
    parts: list[Any] = [
        Div(
            P(tr("Results of the searches, the last one {age}.", age=_age(report.get("time")))),
            Form(
                HiddenInput(name="discovery_method", value=method_id),
                HiddenInput(name="action", value="clear_discovery"),
                Button(tr("Clear results"), type="submit", cls=ButtonT.default),
                enctype="application/x-www-form-urlencoded",
                hx_swap="innerHTML",
                **action_attrs(action_path),
            ),
            cls="flex flex-wrap items-center gap-2 border-t pt-3 mt-3",
        )
    ]
    parts.extend(Info(note) for note in report.get("notes") or [])
    for index, device in enumerate(report.get("devices") or []):
        parts.append(_found_device(device, index, suggested, models, action_path, unvalidated))
    return report, parts


def DeviceDiscoveryCard(
    aeoz: AeozClient,
    action_path: str,
    taken: Mapping[str, set[str]],
    status: Optional[FT] = None,
    posted: Optional[tuple[str, dict[str, Any]]] = None,
) -> Card:
    """Card "Find devices": hints form and results of each method, and adding by hand.

    The results are the report the AEOZ application keeps per method: what its searches found so
    far, until it is cleared.

    Args:
        aeoz: Client of the AEOZ application.
        action_path: Path the forms post their actions to, e.g. the wizard's.
        taken: Configured device ids by configuration list, e.g. of ``adapter.control.controllers``
            and ``devices.batteries``.
        status: Message of the last search, add or clear, or None.
        posted: Method id and hints of a search just posted, shown again in that method's form;
            the other forms show the hints of their report, else their defaults.

    Returns:
        The card.
    """
    controllers = controller_models()
    models = {**controllers, **section_models()}
    unvalidated = frozenset(unvalidated_controller_types(aeoz))
    try:
        methods = aeoz.discovery_methods()
    except AeozClientError as exc:
        methods = []
        status = status or Error(tr("Device discovery is unavailable: {error}", error=exc))
    # Device ids suggested so far, so that each input gets another one.
    suggested = {key: set(taken.get(key, set())) for key in ADD_ORDER}
    method_parts: list[Any] = []
    for method in methods:
        method_id = str(method.get("method_id", ""))
        report, report_parts = _report(aeoz, method_id, suggested, models, action_path, unvalidated)
        if posted is not None and posted[0] == method_id:
            shown = posted[1]
        elif report is not None and report.get("hints"):
            shown = {**(method.get("default_hints") or {}), **report["hints"]}
        else:
            shown = method.get("default_hints") or {}
        method_parts.append(Div(_search_form(method, shown, action_path), *report_parts))
    return Card(
        P(
            tr(
                "Search the network for devices and add them to the configuration: as device "
                "controllers and, for batteries and inverters, as devices. The search only reads; "
                "nothing is written to a device. The results are kept until you clear them, and a "
                "new search adds to them."
            )
        ),
        status,
        *method_parts,
        _manual_form(suggested[CONTROLLERS_KEY], controllers, action_path, unvalidated),
        header=H3(tr("Find devices")),
        id="wizard-device-discovery",
    )


def search_devices(aeoz: AeozClient, data: dict) -> Optional[FT]:
    """Run the discovery method the form names with the hints it posted.

    The AEOZ application adds what it finds to the report of the method, which the card shows.

    Returns:
        A message, or None if devices were found.
    """
    method_id = str(data.get("discovery_method", ""))
    try:
        methods = {m.get("method_id"): m for m in aeoz.discovery_methods()}
        method = methods.get(method_id)
        if method is None:
            return Error(tr("Unknown discovery method '{method}'.", method=method_id))
        hints = hints_from_form(method.get("hints_schema") or {}, data)
        found = aeoz.discover(method_id, hints)
    except AeozClientError as exc:
        return Error(tr("The search failed: {error}", error=exc))
    if not found.get("devices"):
        return P(tr("This search found no devices."))
    return None


def clear_discovery(aeoz: AeozClient, data: dict) -> FT:
    """Clear the report of the method the form names."""
    method_id = str(data.get("discovery_method", ""))
    try:
        aeoz.clear_discovery_report(method_id)
    except AeozClientError as exc:
        return Error(tr("The results could not be cleared: {error}", error=exc))
    return Success(tr("Results cleared."))


def _setting_value(model: Any, name: str, text: str) -> Any:
    annotation = model.model_fields[name].annotation if name in model.model_fields else str
    try:
        if annotation is int:
            return int(text)
        if annotation is float:
            return float(text)
    except ValueError:
        pass
    return text


def _deep_merged(base: Mapping[str, Any], update: Mapping[str, Any]) -> dict[str, Any]:
    """``base`` with ``update`` over it; nested settings are merged key by key."""
    merged = dict(base)
    for key, value in update.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _deep_merged(merged[key], value)
        else:
            merged[key] = value
    return merged


def _add_entry(aeoz: AeozClient, config_key: str, device_id: str, entry: dict[str, Any]) -> None:
    """Add one entry to a configuration list with the ``ETag`` check; never replaces one.

    Raises:
        ValueError: The device id is already configured.
        AeozClientError: The AEOZ application refused the change or could not be reached.
    """

    def changed(group: Any) -> Any:
        if device_id in (group or {}):
            raise ValueError(
                tr(
                    "'{device_id}' is already configured. Choose another device id.",
                    device_id=device_id,
                )
            )
        return changed_group(group, False, "add_entry", device_id, entry)

    aeoz.change_config(config_key, changed)


def add_device(aeoz: AeozClient, data: dict) -> FT:
    """Add a found device with all its proposals, or a device controller from the manual form.

    Returns:
        A message: added, or why not.
    """
    if "proposals" in data:
        return _add_found_device(aeoz, data)
    return _add_controller(aeoz, data)


def _add_found_device(aeoz: AeozClient, data: dict) -> FT:
    """Add the proposals of one found device: battery, inverter device, controller; linked.

    Each entry gets the defaults of its settings model, the proposed settings merged into them,
    the required settings typed in and its identity (``controller_type`` or ``device_id``); a
    battery or inverter device also the identity of the found device in ``discovered_as``. The
    inverter device and the controller get the battery's id as ``battery_id``: of the found
    device's battery, else the one typed in for the controller or named by the configured
    controller. Each entry is one change of the
    configuration; if one fails, the message names what was added and what not, and a new try
    skips what is configured now.

    Returns:
        A message: added, or what was added and why the rest was not.
    """
    try:
        proposals = json.loads(str(data.get("proposals") or "[]"))
        if not isinstance(proposals, list) or not all(isinstance(p, dict) for p in proposals):
            raise ValueError("proposals")
    except ValueError:
        return Error(tr("The proposed settings are not valid."))
    models = {**controller_models(), **section_models()}
    order = sorted(
        (
            n
            for n, p in enumerate(proposals)
            if str(p.get("config_key") or CONTROLLERS_KEY) in ADD_ORDER
        ),
        key=lambda n: ADD_ORDER.index(str(proposals[n].get("config_key") or CONTROLLERS_KEY)),
    )
    discovered_as = str(data.get(DISCOVERED_AS) or "").strip()
    battery_id: Optional[str] = None
    if not any(str(proposals[n].get("config_key")) == BATTERIES_KEY for n in order):
        battery_id = _controller_battery(aeoz, data, [proposals[n] | {"n": n} for n in order])
    added: list[str] = []
    for position, number in enumerate(order):
        proposal = proposals[number]
        config_key = str(proposal.get("config_key") or CONTROLLERS_KEY)
        configured_as = proposal.get("configured_as")
        if configured_as:
            if config_key == BATTERIES_KEY:
                battery_id = str(configured_as)
            continue
        device_id = str(data.get(f"device_id_{number}", "")).strip()
        model = _proposal_model(proposal, models)
        settings = proposal.get("settings")
        if model is None or not device_id or not isinstance(settings, dict):
            return _partly_added(
                added, proposals, order[position:], tr("The proposed settings are not valid.")
            )
        prefix = f"{SETTING_PREFIX}{number}_"
        typed = {
            key[len(prefix) :]: _setting_value(model, key[len(prefix) :], str(value))
            for key, value in data.items()
            if key.startswith(prefix) and str(value).strip()
        }
        defaults, _required = item_model_defaults(model)
        entry = {**_deep_merged(defaults, settings), **typed}
        if config_key == CONTROLLERS_KEY:
            entry["controller_type"] = _kind(proposal)
        else:
            entry["device_id"] = device_id
            if discovered_as:
                entry[DISCOVERED_AS] = [discovered_as]
        if battery_id is not None and BATTERY_LINK in model.model_fields:
            entry[BATTERY_LINK] = battery_id
        try:
            _add_entry(aeoz, config_key, device_id, entry)
        except (AeozClientError, ValueError) as exc:
            return _partly_added(added, proposals, order[position:], str(exc))
        added.append(f"{device_id} ({config_key})")
        if config_key == BATTERIES_KEY:
            battery_id = device_id
    if not added:
        return Info(tr("Everything of this device is configured already."))
    return Success(tr("Added: {added}. Check their settings below.", added=", ".join(added)))


def _controller_battery(
    aeoz: AeozClient, data: dict, proposals: list[dict[str, Any]]
) -> Optional[str]:
    """The battery of the found device's controller, when no battery was found with it.

    The battery typed in for a new controller, else the ``battery_id`` of the configured
    controller; None if neither names one.
    """
    for proposal in proposals:
        if str(proposal.get("config_key") or CONTROLLERS_KEY) != CONTROLLERS_KEY:
            continue
        typed = str(data.get(f"{SETTING_PREFIX}{proposal['n']}_{BATTERY_LINK}") or "").strip()
        if typed:
            return typed
        configured_as = proposal.get("configured_as")
        if configured_as:
            try:
                controllers = aeoz.config_value(CONTROLLERS_KEY)
            except AeozClientError:
                return None
            entry = controllers.get(configured_as) if isinstance(controllers, dict) else None
            link = entry.get(BATTERY_LINK) if isinstance(entry, dict) else None
            if isinstance(link, str) and link:
                return link
    return None


def _partly_added(
    added: list[str], proposals: list[dict[str, Any]], remaining: list[int], error: str
) -> FT:
    """Message of an add that stopped: what was added, what not, and why."""
    missing = ", ".join(
        str(proposals[n].get("config_key") or CONTROLLERS_KEY)
        for n in remaining
        if not proposals[n].get("configured_as")
    )
    if not added:
        return Error(tr("Nothing was added: {error}", error=error))
    return Error(
        tr(
            "Added: {added}. Not added: {missing}: {error}",
            added=", ".join(added),
            missing=missing,
            error=error,
        )
    )


def _add_controller(aeoz: AeozClient, data: dict) -> FT:
    """Add a device controller from the form for a device not found.

    The new entry gets the defaults of its settings model, then the required settings typed in.
    It is added to the configured controllers as they are now, with the ``ETag`` check; a
    configured device id is never replaced.

    Returns:
        A message: added, or why not.
    """
    controller_type = str(data.get("controller_type", ""))
    device_id = str(data.get("device_id", "")).strip()
    model = controller_models().get(controller_type)
    if model is None:
        return Error(tr("Unknown controller type '{type}'.", type=controller_type))
    try:
        proposed = json.loads(str(data.get("settings") or "{}"))
        if not isinstance(proposed, dict):
            raise ValueError("settings")
    except ValueError:
        return Error(tr("The proposed settings are not valid."))
    defaults, _required = item_model_defaults(model)
    typed = {
        key[len(SETTING_PREFIX) :]: _setting_value(model, key[len(SETTING_PREFIX) :], str(value))
        for key, value in data.items()
        if key.startswith(SETTING_PREFIX) and str(value).strip()
    }
    entry = {**defaults, **proposed, **typed, "controller_type": controller_type}
    try:
        _add_entry(aeoz, CONTROLLERS_KEY, device_id, entry)
    except AeozConfigChanged as exc:
        return Error(tr("Nothing was added: {error}", error=exc))
    except AeozClientError as exc:
        return Error(tr("Could not add {device_id}: {error}", device_id=device_id, error=exc))
    except ValueError as exc:
        return Error(str(exc))
    return Success(
        tr(
            "{device_id} was added. Check its settings in adapter.control.controllers below.",
            device_id=device_id,
        )
    )
