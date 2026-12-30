"""Card "Find devices" of AEOZdash: device discovery and adding what it found to the configuration.

The card asks the AEOZ application for its discovery methods (``GET /v1/control/discovery/methods``)
and shows one search form: a checkbox for each method and its hints, built from the JSON schema of
the hints. A search starts a discovery job in the background (``POST /v1/control/discovery/job``,
ADR 0031); one that takes longer than a minute (``POST /v1/control/discovery/estimate``) is
confirmed first. While the job runs, its state polls itself every 5 s and reloads the results when
it found more devices or ended; the forms keep what was typed into them. Below it the card lists
the report the AEOZ application keeps of the searches of each method
(``GET /v1/control/discovery/{method_id}/report``) until it is cleared.

"Add this device" adds the proposals of one found device together: its battery
(``devices.batteries``), its inverter device (``devices.inverters``) and its device controller
(``adapter.control.controllers``), in this order, and links them: the inverter device and the
controller get the battery's id as ``battery_id``. A proposal that is already configured is not
added again; its configured id is used for the links. A device the discovery cannot find is added
by hand as a device controller with the required settings of its controller type. Adding goes
through ``change_config`` with the ``ETag`` check of the configuration, like "Add entry" of the
configuration card, and never replaces a configured entry (ADR 0030).

The actions run as step actions of the page that shows the card (``search_devices``,
``cancel_discovery_job``, ``add_device``, ``clear_discovery``), in the setup wizard like the place
search of the Location step; the state of the job and the results answer the partial actions
``discovery_job_status`` and ``discovery_reports``.
"""

import itertools
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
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
    H4,
    Button,
    ButtonT,
    Card,
    Code,
    Div,
    Fieldset,
    Form,
    FormLabel,
    HiddenInput,
    Input,
    LabelCheckboxX,
    Option,
    P,
    Select,
    Span,
    Table,
    Tbody,
    Td,
    TextArea,
    Th,
    Thead,
    Tr,
)
from aeoz.applications.aeozdash.components.networktree import (
    HostNode,
    TreeEntry,
    UnitNode,
    entry_names,
    network_tree,
)
from aeoz.applications.aeozdash.components.tree import Tree, TreeLeaf, TreeNode
from aeoz.applications.aeozdash.components.widgets import (
    Badge,
    CollapsedSection,
    Error,
    Info,
    NotValidatedBadge,
    Success,
)
from aeoz.applications.aeozdash.translation import N_, tr, trn
from aeoz.utils.datetimeutil import to_datetime

CONTROLLERS_KEY = "adapter.control.controllers"
BATTERIES_KEY = "devices.batteries"
INVERTERS_KEY = "devices.inverters"
#: Configuration lists a found device is added to, in the order of adding: the battery first, so
#: that the inverter device and the controller can name it.
ADD_ORDER = (BATTERIES_KEY, INVERTERS_KEY, CONTROLLERS_KEY)
#: Prefix of the inputs of the hints and of the required settings in the posted form.
HINT_PREFIX = "hint_"
#: Name of the checkboxes of the methods in the search form.
METHODS_FIELD = "discovery_methods"
#: Name of the input that confirms a long search, with the estimate the user saw.
CONFIRMED_FIELD = "confirmed_estimate_s"
#: A search that takes longer, in seconds, is confirmed first.
CONFIRM_ABOVE_S = 60.0
#: Id of the block with the state of the discovery job, and how often it asks while a job runs.
JOB_BLOCK_ID = "discovery-job"
# Id of the results of all methods, which the job block reloads alone.
REPORTS_ID = "discovery-reports"
JOB_POLL_S = 5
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


def hint_prefix(method_id: str) -> str:
    """Prefix of the inputs of the hints of one method in the search form, e.g. ``hint_sma:speedwire:``."""
    return f"{HINT_PREFIX}{method_id}:"


def chosen_methods(data: Mapping[str, Any]) -> list[str]:
    """The method ids whose checkbox the search form posted, in order."""
    value = data.get(METHODS_FIELD)
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else [value]
    return [str(item) for item in items if str(item)]


def hints_from_form(schema: dict[str, Any], data: Mapping[str, Any], prefix: str) -> dict[str, Any]:
    """The hints of one method a form posted, converted by the JSON schema; empty inputs are left out.

    Numbers become numbers, a list comes one item per line; a value that does not convert is
    passed on as text, so that the AEOZ application names what is wrong. Read-only hints are not
    the user's and are left out.

    Args:
        schema: JSON schema of the hints of the method.
        data: The posted form.
        prefix: Prefix of the method's inputs, see ``hint_prefix``.
    """
    hints: dict[str, Any] = {}
    for name, prop in schema.get("properties", {}).items():
        if prop.get("readOnly"):  # not the user's, e.g. set by the AEOZ application
            continue
        raw = data.get(f"{prefix}{name}")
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


def _field_id(method_id: str, name: str) -> str:
    """Id of the input of a hint, unique in the page, e.g. ``discovery-sma-speedwire-duration-s``."""
    return (
        "discovery-"
        + "".join(c if c.isascii() and c.isalnum() else "-" for c in method_id)
        + ("-" + name.replace("_", "-"))
    )


def _hint_input(method_id: str, name: str, prop: dict[str, Any], value: Any) -> Optional[FT]:
    """Input of one hint by its JSON schema; None if read-only or of a type not offered."""
    field_id = _field_id(method_id, name)
    field_name = f"{hint_prefix(method_id)}{name}"
    kind = prop.get("type")
    label = FormLabel(prop.get("title") or name, fr=field_id)
    description = P(prop.get("description", ""), cls="text-xs text-muted-foreground")
    if prop.get("readOnly"):
        return None
    if kind == "array" and prop.get("items", {}).get("type") in ("string", "integer"):
        # A redisplayed form passes the posted text back, the defaults a list.
        items = value.splitlines() if isinstance(value, str) else value or []
        text = "\n".join(str(item).strip() for item in items if str(item).strip())
        control: FT = TextArea(text, id=field_id, name=field_name, rows="2")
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
            name=field_name,
            type="number",
            step="1" if kind == "integer" else "any",
            value="" if value is None else str(value),
            **limits,
        )
    elif kind == "string":
        control = Input(id=field_id, name=field_name, value="" if value is None else str(value))
    else:
        return None
    return Div(label, control, description, cls="space-y-1")


def _method_choice(method: dict[str, Any], values: dict[str, Any], checked: bool) -> FT:
    """Checkbox of one method with its description and its hints, collapsed."""
    method_id = str(method.get("method_id", ""))
    schema = method.get("hints_schema") or {}
    inputs = [
        _hint_input(method_id, name, prop, values.get(name))
        for name, prop in schema.get("properties", {}).items()
    ]
    return Div(
        LabelCheckboxX(
            method_id,
            id=_field_id(method_id, "chosen"),
            name=METHODS_FIELD,
            value=method_id,
            checked=checked,
        ),
        P(method.get("description", ""), cls="text-sm"),
        CollapsedSection(tr("Hints"), *[item for item in inputs if item is not None]),
        cls="space-y-1",
    )


def _search_form(
    methods: list[dict[str, Any]],
    shown: Mapping[str, dict[str, Any]],
    chosen: Optional[list[str]],
    action_path: str,
) -> FT:
    """Form of the search: a checkbox and the hints of every method, and the search button.

    Args:
        methods: The discovery methods.
        shown: Hints shown by method id.
        chosen: Method ids to check; None: all.
        action_path: Path the form posts to.
    """
    return Form(
        *[
            _method_choice(
                method,
                shown.get(str(method.get("method_id")), {}),
                chosen is None or str(method.get("method_id")) in chosen,
            )
            for method in methods
        ],
        HiddenInput(name="action", value="search_devices"),
        Button(tr("Search"), type="submit", cls=ButtonT.primary, hx_disabled_elt="this"),
        enctype="application/x-www-form-urlencoded",
        hx_swap="innerHTML",
        cls="space-y-3",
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
    device: Mapping[str, Any],
    index: int,
    taken: dict[str, set[str]],
    models: Mapping[str, Any],
    action_path: str,
    unvalidated: frozenset[str] = frozenset(),
    method_id: str = "",
    same_as: Sequence[str] = (),
) -> FT:
    """One found device with its proposals and "Add this device"; suggested ids go into ``taken``.

    A proposal of a controller type in ``unvalidated`` carries a "not validated" badge. The
    device line names the method that found it, and ``same_as`` the other entries of the same
    device.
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
        P(
            Span(name or tr("Device"), cls="font-medium"),
            " ",
            Code(method_id) if method_id else None,
            " ",
            " · ".join(details),
        ),
        P(" · ".join(facts), cls="text-xs text-muted-foreground") if facts else None,
        *[
            P(tr("Same device as {device}.", device=other), cls="text-sm text-muted-foreground")
            for other in same_as
        ],
    ]
    if not proposals:
        return Div(*head, P(tr("AEOZ cannot add this device.")), cls="space-y-2")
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
        cls="space-y-2",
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
    aeoz: AeozClient, method_id: str, action_path: str
) -> tuple[Optional[dict[str, Any]], list[Any]]:
    """The report of a method and its header for the card: method, age, clear button, notes.

    The found devices of all reports are shown together, by address (``_tree``).
    """
    try:
        report = aeoz.discovery_report(method_id)
    except AeozClientError as exc:
        return None, [
            Div(
                Code(method_id),
                Error(tr("The results could not be read: {error}", error=exc)),
                cls="space-y-2",
            )
        ]
    if report is None:
        return None, []
    parts: list[Any] = [
        Div(
            Code(method_id),
            P(tr("Results of the searches, the last one {age}.", age=_age(report.get("time")))),
            Form(
                HiddenInput(name="discovery_method", value=method_id),
                HiddenInput(name="action", value="clear_discovery"),
                Button(tr("Clear results"), type="submit", cls=(ButtonT.default, ButtonT.xs)),
                enctype="application/x-www-form-urlencoded",
                hx_swap="innerHTML",
                **action_attrs(action_path),
            ),
            cls="flex flex-wrap items-center gap-2 text-sm",
        )
    ]
    parts.extend(Info(note) for note in report.get("notes") or [])
    return report, parts


def _entry_label(entry: TreeEntry) -> str:
    """An entry for a reference to it, e.g. "SMA Energy Meter 2.0 (sma:speedwire, 192.0.2.30)"."""
    where = ", ".join(
        part for part in (entry.method_id, str(entry.device.get("address") or "")) if part
    )
    return f"{entry.name or tr('Device')} ({where})"


def _tree(
    reports: Sequence[Mapping[str, Any]],
    suggested: dict[str, set[str]],
    models: Mapping[str, Any],
    action_path: str,
    unvalidated: frozenset[str],
) -> Optional[FT]:
    """The found devices of all reports as one tree by address; None if there are none.

    The devices are shown, and their device ids suggested, in the order of the tree.
    """
    network = network_tree(reports)
    form_ids = itertools.count()  # form ids of their own for each device of the card

    def leaf(entry: TreeEntry) -> FT:
        return TreeLeaf(
            _found_device(
                entry.device,
                next(form_ids),
                suggested,
                models,
                action_path,
                unvalidated,
                entry.method_id,
                [_entry_label(other) for other in entry.same_as],
            )
        )

    def unit_nodes(units: Sequence[UnitNode]) -> list[FT]:
        return [
            TreeNode(tr("Unit {unit}", unit=unit.unit), *[leaf(e) for e in unit.entries])
            for unit in units
        ]

    def host_node(host: HostNode) -> FT:
        children: list[Any] = [leaf(e) for e in host.entries]
        for port in host.ports:
            port_children: list[Any] = [leaf(e) for e in port.entries]
            port_children.extend(unit_nodes(port.units))
            if port.bus:
                port_children.append(TreeNode(tr("Bus behind the gateway"), *unit_nodes(port.bus)))
            children.append(TreeNode(tr("Port {port}", port=port.port), *port_children))
        children.extend(
            TreeLeaf(P(tr("Also seen here: {device}.", device=_entry_label(e)), cls="text-sm"))
            for e in host.also
        )
        entries = host.all_entries()
        names = entry_names(entries)
        badges = (
            [Badge("check", tr("configured"), "accent")]
            if any(e.configured for e in entries)
            else []
        )
        label = Span(
            Span(host.host, cls="font-mono"),
            Span(" · " + ", ".join(names), cls="font-normal text-muted-foreground")
            if names
            else None,
        )
        return TreeNode(label, *children, badges=badges, data_host=host.host)

    nodes = [host_node(host) for host in network.hosts]
    if network.unaddressed:
        nodes.append(TreeNode(tr("No address"), *[leaf(e) for e in network.unaddressed]))
    return Tree(*nodes) if nodes else None


def _duration(seconds: Any) -> str:
    """A duration for people, e.g. "45 s" or "12 min"."""
    try:
        value = max(float(seconds), 0.0)
    except (TypeError, ValueError):
        return str(seconds)
    if value < 90:
        return tr("{seconds} s", seconds=round(value))
    return tr("{minutes} min", minutes=round(value / 60))


#: Status of a discovery method in a job, for people.
METHOD_STATUS = {
    "waiting": N_("waiting"),
    "running": N_("running"),
    "done": N_("done"),
    "unavailable": N_("not possible here"),
    "failed": N_("failed"),
    "cancelled": N_("cancelled"),
}


def _job_method_row(method: Mapping[str, Any]) -> FT:
    """One method of a job: status, phase and progress, found devices, error and notes."""
    status = str(method.get("status", ""))
    progress = str(method.get("phase") or "")
    total = method.get("total") or 0
    if progress and total:
        progress = f"{progress} {method.get('done', 0)}/{total}"
    remarks = [str(method.get("error") or ""), *[str(n) for n in method.get("notes") or []]]
    return Tr(
        Td(Code(str(method.get("method_id", "")))),
        Td(tr(METHOD_STATUS[status]) if status in METHOD_STATUS else status),
        Td(progress),
        Td(str(method.get("found", 0))),
        Td("; ".join(r for r in remarks if r)),
    )


def _poll_attrs(action_path: str, seen: Mapping[str, Any]) -> dict[str, Any]:
    """Htmx attributes of the job block that asks for itself again, naming what it shows."""
    return {
        "hx_trigger": f"every {JOB_POLL_S}s",
        "hx_swap": "outerHTML",
        **action_attrs(
            action_path,
            "discovery_job_status",
            target="this",
            job_id=str(seen.get("job_id", "")),
            found=str(seen.get("found", "")),
            running="1",
        ),
    }


def _reload_reports(action_path: str) -> FT:
    """Asks once, when shown, for the results of all methods as they are now."""
    return Div(
        hx_trigger="load",
        hx_swap="outerHTML",
        **action_attrs(action_path, "discovery_reports", target=f"#{REPORTS_ID}"),
    )


def DiscoveryJobBlock(
    aeoz: AeozClient, action_path: str, seen: Optional[Mapping[str, Any]] = None
) -> FT:
    """State of the running or the last discovery job; polls itself while the job runs.

    While a job runs, the block asks for itself again every 5 s (``discovery_job_status``). When
    the job found more devices than ``seen`` names, or ended since, it also reloads the results
    (``discovery_reports``), so that they show what was found; the forms of the card keep what
    was typed into them.

    Args:
        aeoz: Client of the AEOZ application.
        action_path: Path the block posts its actions to, e.g. the wizard's.
        seen: ``job_id`` and ``found`` of the block shown before; None for a new page.

    Returns:
        The block, ``id="discovery-job"``; empty if no job ran.
    """
    try:
        job = aeoz.discovery_job()
    except AeozClientError as exc:
        # A poll of a running job keeps polling with what it saw, so one failed request does
        # not stop the updates.
        keep_polling = seen is not None and seen.get("running") == "1"
        return Div(
            Error(tr("The state of the search is unavailable: {error}", error=exc)),
            id=JOB_BLOCK_ID,
            **(_poll_attrs(action_path, seen) if keep_polling and seen is not None else {}),
        )
    if job is None:
        # The polled job is gone (the AEOZ application restarted): its last devices may be in
        # the reports without a poll having seen them, so the results are shown again once.
        if seen is not None and seen.get("running") == "1":
            return Div(_reload_reports(action_path), id=JOB_BLOCK_ID)
        return Div(id=JOB_BLOCK_ID)
    running = job.get("status") in ("running", "cancelling")
    found = int(job.get("found") or 0)
    reload_reports = seen is not None and (
        str(seen.get("job_id")) != str(job.get("job_id"))
        or str(seen.get("found")) != str(found)
        or (seen.get("running") == "1" and not running)
    )
    if running:
        heading = trn(
            "Search running, about {remaining} left: {n} device found so far.",
            "Search running, about {remaining} left: {n} devices found so far.",
            found,
            remaining=_duration(job.get("remaining_s")),
        )
        if job.get("status") == "cancelling":
            heading = tr("The search stops after its current request.")
    elif job.get("status") == "cancelled":
        heading = trn(
            "The last search was cancelled {age}: {n} device found.",
            "The last search was cancelled {age}: {n} devices found.",
            found,
            age=_age(job.get("ended")),
        )
    else:
        heading = trn(
            "The last search ended {age}: {n} device found.",
            "The last search ended {age}: {n} devices found.",
            found,
            age=_age(job.get("ended")),
        )
    parts: list[Any] = [
        P(heading),
        Table(
            Thead(
                Tr(Th(tr("Method")), Th(tr("State")), Th(tr("Progress")), Th(tr("Found")), Th(""))
            ),
            Tbody(*[_job_method_row(m) for m in job.get("methods") or []]),
        ),
    ]
    poll: dict[str, Any] = {}
    if running:
        parts.append(
            Button(
                tr("Cancel search"),
                type="button",
                cls=ButtonT.default,
                hx_disabled_elt="this",
                **action_attrs(action_path, "cancel_discovery_job"),
            )
        )
        poll = _poll_attrs(
            action_path, {"job_id": str(job.get("job_id")), "found": str(found), "running": "1"}
        )
    if reload_reports:
        parts.append(_reload_reports(action_path))
    return Div(*parts, id=JOB_BLOCK_ID, cls="space-y-2 border-t pt-3", **poll)


@dataclass
class _Reports:
    """The results of all methods for the card, and what the card takes from them."""

    block: FT
    hints: dict[str, dict[str, Any]]  # hints of the last search by method, if it kept any
    suggested: dict[str, set[str]]  # device ids taken or suggested by a found device


def _reports(
    aeoz: AeozClient,
    methods: list[dict[str, Any]],
    taken: Mapping[str, set[str]],
    action_path: str,
) -> _Reports:
    """The results of all methods, ``id="discovery-reports"``: a header per method, then the tree.

    The header of a method holds the time of its last search, its "Clear results" and its notes;
    the tree shows the found devices of all methods by address (``network_tree``).
    """
    models = {**controller_models(), **section_models()}
    unvalidated = frozenset(unvalidated_controller_types(aeoz))
    # Device ids suggested so far, so that each input gets another one.
    suggested = {key: set(taken.get(key, set())) for key in ADD_ORDER}
    hints: dict[str, dict[str, Any]] = {}
    headers: list[Any] = []
    reports: list[dict[str, Any]] = []
    for method in methods:
        method_id = str(method.get("method_id", ""))
        report, header = _report(aeoz, method_id, action_path)
        if report is not None:
            reports.append({**report, "method_id": method_id})
            if report.get("hints"):
                hints[method_id] = dict(report["hints"])
        headers.extend(header)
    parts: list[Any] = []
    if headers:
        parts.append(Div(H4(tr("Found devices")), *headers, cls="space-y-2 border-t pt-3 mt-3"))
    tree = _tree(reports, suggested, models, action_path, unvalidated)
    if tree is not None:
        parts.append(tree)
    return _Reports(Div(*parts, id=REPORTS_ID, cls="space-y-3"), hints, suggested)


def discovery_reports(
    aeoz: AeozClient,
    data: dict,
    action_path: str,
    taken: Callable[[], Mapping[str, set[str]]],
) -> FT:
    """The results of all methods again, for the job block that saw new devices or the end.

    Args:
        aeoz: Client of the AEOZ application.
        data: The request; not used.
        action_path: Path the forms post their actions to, e.g. the wizard's.
        taken: Reads the configured device ids by configuration list, so that the device ids
            suggested for found devices are free; may raise ``AeozClientError``.
    """
    try:
        methods = aeoz.discovery_methods()
        configured = taken()
    except AeozClientError as exc:
        return Div(Error(tr("Device discovery is unavailable: {error}", error=exc)), id=REPORTS_ID)
    return _reports(aeoz, methods, configured, action_path).block


def DeviceDiscoveryCard(
    aeoz: AeozClient,
    action_path: str,
    taken: Mapping[str, set[str]],
    status: Optional[FT] = None,
    posted: Optional[Mapping[str, Any]] = None,
) -> Card:
    """Card "Find devices": the search form, the state of the search and the results of each method.

    The results are the report the AEOZ application keeps per method: what its searches found so
    far, until it is cleared.

    Args:
        aeoz: Client of the AEOZ application.
        action_path: Path the forms post their actions to, e.g. the wizard's.
        taken: Configured device ids by configuration list, e.g. of ``adapter.control.controllers``
            and ``devices.batteries``.
        status: Message of the last search, add or clear, or None.
        posted: The search form just posted, shown again; None: each method shows the hints of
            its report, else its defaults, and is checked.

    Returns:
        The card.
    """
    controllers = controller_models()
    unvalidated = frozenset(unvalidated_controller_types(aeoz))
    try:
        methods = aeoz.discovery_methods()
    except AeozClientError as exc:
        methods = []
        status = status or Error(tr("Device discovery is unavailable: {error}", error=exc))
    # The job before the reports: a job that ends in between is still running here, and its poll
    # reloads the results; one that ended before has its devices in the reports read below.
    job_block = DiscoveryJobBlock(aeoz, action_path)
    reports = _reports(aeoz, methods, taken, action_path)
    shown: dict[str, dict[str, Any]] = {}
    for method in methods:
        method_id = str(method.get("method_id", ""))
        if posted is not None:
            prefix = hint_prefix(method_id)
            shown[method_id] = {
                key[len(prefix) :]: value for key, value in posted.items() if key.startswith(prefix)
            }
        else:
            shown[method_id] = {
                **(method.get("default_hints") or {}),
                **reports.hints.get(method_id, {}),
            }
    chosen = None if posted is None else chosen_methods(posted)
    return Card(
        P(
            tr(
                "Search the network for devices and add them to the configuration: as device "
                "controllers and, for batteries and inverters, as devices. The search only reads; "
                "nothing is written to a device. It runs in the background, the fast methods "
                "first, and its results are kept until you clear them; a new search adds to them."
            )
        ),
        status,
        _search_form(methods, shown, chosen, action_path),
        job_block,
        reports.block,
        _manual_form(reports.suggested[CONTROLLERS_KEY], controllers, action_path, unvalidated),
        header=H3(tr("Find devices")),
        id="wizard-device-discovery",
    )


def _confirmation(data: Mapping[str, Any], estimate_s: float, action_path: str) -> FT:
    """Ask before a long search: a form that posts the same search again, confirmed."""
    kept = [
        HiddenInput(name=key, value=str(value))
        for key, value in data.items()
        if key.startswith(HINT_PREFIX)
    ]
    kept += [HiddenInput(name=METHODS_FIELD, value=m) for m in chosen_methods(data)]
    return Div(
        Info(
            tr(
                "This search takes about {duration}. It runs in the background; you can leave "
                "the page and cancel it.",
                duration=_duration(estimate_s),
            )
        ),
        Form(
            *kept,
            HiddenInput(name="action", value="search_devices"),
            HiddenInput(name=CONFIRMED_FIELD, value=str(estimate_s)),
            Button(tr("Start search"), type="submit", cls=ButtonT.primary, hx_disabled_elt="this"),
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            **action_attrs(action_path),
        ),
        cls="space-y-2",
    )


def search_devices(aeoz: AeozClient, data: dict, action_path: str) -> Optional[FT]:
    """Start a discovery job with the methods and hints the form posted.

    A search that takes longer than ``CONFIRM_ABOVE_S`` starts only once it is confirmed. The
    AEOZ application adds what it finds to the reports of the methods, which the card shows.

    Returns:
        A message: the confirmation of a long search, or an error; None once the job started.
    """
    chosen = chosen_methods(data)
    if not chosen:
        return Error(tr("Choose at least one discovery method."))
    try:
        methods = {m.get("method_id"): m for m in aeoz.discovery_methods()}
        unknown = [method_id for method_id in chosen if method_id not in methods]
        if unknown:
            return Error(tr("Unknown discovery method '{method}'.", method=unknown[0]))
        request = {
            method_id: hints_from_form(
                methods[method_id].get("hints_schema") or {}, data, hint_prefix(method_id)
            )
            for method_id in chosen
        }
        estimate_s = float(aeoz.discovery_estimate(request).get("estimate_s") or 0.0)
        try:
            confirmed_s = float(data.get(CONFIRMED_FIELD) or 0.0)
        except ValueError:
            confirmed_s = 0.0
        if estimate_s > CONFIRM_ABOVE_S and confirmed_s < estimate_s:
            return _confirmation(data, estimate_s, action_path)
        aeoz.start_discovery_job(request)
    except AeozClientError as exc:
        if exc.status_code == 409:
            return Error(tr("A search is running already; wait for it or cancel it."))
        return Error(tr("The search failed: {error}", error=exc))
    return None


def discovery_job_status(aeoz: AeozClient, data: dict, action_path: str) -> FT:
    """The block of the job state again, for its poll; ``data`` names what it showed before."""
    return DiscoveryJobBlock(aeoz, action_path, seen=data)


def cancel_discovery_job(aeoz: AeozClient, data: dict) -> FT:
    """Cancel the running discovery job; what it found stays in the results."""
    try:
        job = aeoz.cancel_discovery_job()
    except AeozClientError as exc:
        return Error(tr("The search could not be cancelled: {error}", error=exc))
    if job is None:
        return Info(tr("No search is running."))
    return Info(tr("The search stops after its current request; what it found stays."))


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
