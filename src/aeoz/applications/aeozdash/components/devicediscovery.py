"""Card "Find devices" of AEOZdash: device discovery and adding device controllers.

The card asks the AEOZ application for its discovery methods (``GET /v1/control/discovery/methods``),
shows a form of the hints of the chosen method, built from the JSON schema of the hints, and lists
what a search finds (``POST /v1/control/discovery/{method_id}``). Each settings proposal of a found
device can be added as a new device controller; a device the discovery cannot find is added by
hand with the required settings of its controller type. Adding goes through ``change_config`` with
the ``ETag`` check of the configuration, like "Add entry" of the configuration card, and never
replaces a configured controller (ADR 0030).

The actions run as step actions of the page that shows the card (``search_devices``,
``add_device``), in the setup wizard like the place search of the Location step.
"""

import json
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
from aeoz.applications.aeozdash.components.widgets import Error, Info, Success
from aeoz.applications.aeozdash.translation import tr
from aeoz.utils.datetimeutil import to_datetime

CONTROLLERS_KEY = "adapter.control.controllers"
#: Prefix of the inputs of the hints and of the required settings in the posted form.
HINT_PREFIX = "hint_"
SETTING_PREFIX = "setting_"
#: Device id suggestions by controller type; other types use the part after the colon.
DEVICE_ID_BASES = {
    "sma:energy-meter": "meter",
    "sma:sunny-tripower-smart-energy": "inverter",
    "byd:battery-box-premium": "battery",
}


def controller_models() -> dict[str, Any]:
    """Settings model of each controller type, e.g. ``{"sma:energy-meter": ...}``."""
    return dict(discriminated_item_models(UI_HINTS[CONTROLLERS_KEY]))


def free_device_id(controller_type: str, taken: set[str]) -> str:
    """First free device id for a controller type, e.g. ``meter1``, ``inverter2``."""
    base = DEVICE_ID_BASES.get(controller_type, controller_type.split(":")[-1] or "device")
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


def _add_form(
    controller_type: str,
    settings: dict[str, Any],
    device_id: str,
    models: dict[str, Any],
    form_id: str,
    action_path: str,
) -> FT:
    """Form that adds one proposal: device id, missing required settings, button."""
    model = models.get(controller_type)
    missing: list[str] = []
    if model is not None:
        _defaults, required = item_model_defaults(model)
        missing = [name for name in required if name != "controller_type" and name not in settings]
    inputs, _js = (
        required_field_inputs(model, missing, form_id, SETTING_PREFIX) if missing else ([], [])
    )
    return Form(
        Div(
            FormLabel(tr("Device id"), fr=f"{form_id}-device-id"),
            Input(id=f"{form_id}-device-id", name="device_id", value=device_id, required=True),
            cls="space-y-1",
        ),
        *inputs,
        HiddenInput(name="controller_type", value=controller_type),
        HiddenInput(name="settings", value=json.dumps(settings)),
        HiddenInput(name="action", value="add_device"),
        Button(tr("Add this device"), type="submit", cls=ButtonT.primary),
        enctype="application/x-www-form-urlencoded",
        hx_swap="innerHTML",
        cls="space-y-2",
        **action_attrs(action_path),
    )


def _found_device(
    device: dict[str, Any], index: int, taken: set[str], models: dict[str, Any], action_path: str
) -> FT:
    """One found device with its proposals; the device ids it suggests are added to ``taken``."""
    name = " ".join(str(part) for part in (device.get("vendor"), device.get("product")) if part)
    details = [
        f"{label}: {device[key]}"
        for key, label in (("serial", tr("serial")), ("address", tr("address")))
        if device.get(key)
    ]
    facts = [f"{key}: {value}" for key, value in (device.get("facts") or {}).items()]
    proposals = []
    controller_proposals = [
        proposal
        for proposal in device.get("proposals") or []
        if proposal.get("config_key", CONTROLLERS_KEY) == CONTROLLERS_KEY
    ]
    for number, proposal in enumerate(controller_proposals):
        controller_type = str(proposal.get("controller_type", ""))
        header = P(Span(controller_type, cls="font-medium"), " ", json.dumps(proposal["settings"]))
        if proposal.get("configured_as"):
            proposals.append(
                Div(
                    header,
                    Info(tr("Configured as {device_id}.", device_id=proposal["configured_as"])),
                )
            )
            continue
        device_id = free_device_id(controller_type, taken)
        taken.add(device_id)  # the next proposal gets another id
        form_id = f"discovery-found-{index}-{number}"
        proposals.append(
            Div(
                header,
                _add_form(
                    controller_type,
                    dict(proposal["settings"]),
                    device_id,
                    models,
                    form_id,
                    action_path,
                ),
            )
        )
    if not proposals:
        proposals.append(P(tr("No controller type of AEOZ drives this device.")))
    return Div(
        P(Span(name or tr("Device"), cls="font-medium"), " ", " · ".join(details)),
        P(" · ".join(facts), cls="text-xs text-muted-foreground") if facts else None,
        *proposals,
        cls="border-t pt-3 mt-3 space-y-2",
    )


def _manual_form(taken: set[str], models: dict[str, Any], action_path: str) -> FT:
    """Form that adds a device the discovery did not find, by controller type."""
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
                Option(controller_type, value=controller_type, selected=index == 0)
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
    suggested: set[str],
    models: dict[str, Any],
    action_path: str,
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
        parts.append(_found_device(device, index, suggested, models, action_path))
    return report, parts


def DeviceDiscoveryCard(
    aeoz: AeozClient,
    action_path: str,
    taken: set[str],
    status: Optional[FT] = None,
    posted: Optional[tuple[str, dict[str, Any]]] = None,
) -> Card:
    """Card "Find devices": hints form and results of each method, and adding by hand.

    The results are the report the AEOZ application keeps per method: what its searches found so
    far, until it is cleared.

    Args:
        aeoz: Client of the AEOZ application.
        action_path: Path the forms post their actions to, e.g. the wizard's.
        taken: Device ids of the configured controllers.
        status: Message of the last search, add or clear, or None.
        posted: Method id and hints of a search just posted, shown again in that method's form;
            the other forms show the hints of their report, else their defaults.

    Returns:
        The card.
    """
    models = controller_models()
    try:
        methods = aeoz.discovery_methods()
    except AeozClientError as exc:
        methods = []
        status = status or Error(tr("Device discovery is unavailable: {error}", error=exc))
    suggested = set(taken)  # device ids suggested so far, so that each form gets another one
    method_parts: list[Any] = []
    for method in methods:
        method_id = str(method.get("method_id", ""))
        report, report_parts = _report(aeoz, method_id, suggested, models, action_path)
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
                "Search the network for devices and add them as device controllers. The search "
                "only reads; nothing is written to a device. The results are kept until you clear "
                "them, and a new search adds to them."
            )
        ),
        status,
        *method_parts,
        _manual_form(suggested, models, action_path),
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


def add_device(aeoz: AeozClient, data: dict) -> FT:
    """Add a device controller from a proposal or the form for a device not found.

    The new entry gets the defaults of its settings model, then the proposed settings, then the
    required settings typed in. It is added to the configured controllers as they are now, with
    the ``ETag`` check; a configured device id is never replaced.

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

    def changed(group: Any) -> Any:
        if device_id in (group or {}):
            raise ValueError(
                tr(
                    "'{device_id}' is already configured. Choose another device id.",
                    device_id=device_id,
                )
            )
        return changed_group(group, False, "add_entry", device_id, entry)

    try:
        aeoz.change_config(CONTROLLERS_KEY, changed)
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
