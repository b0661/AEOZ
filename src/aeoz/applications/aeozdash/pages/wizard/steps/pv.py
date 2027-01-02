"""The PV step of the setup wizard: the PV forecast and its planes.

Besides the configuration cards it offers to set the peak power of a plane from the number of
its modules and the peak power of one module, if the PV forecast provider needs it.
"""

import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Optional

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    client_error,
    status_of,
)
from aeoz.applications.aeozdash.components.configcard.change import change_entry
from aeoz.applications.aeozdash.components.html import (
    FT,
    H3,
    H4,
    A,
    Button,
    ButtonLink,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    Form,
    FormLabel,
    HiddenInput,
    Input,
    Option,
    P,
    Select,
    Span,
    Summary,
)
from aeoz.applications.aeozdash.components.pvmodule import (
    PVModuleDataForm,
    pv_module_issue_url,
)
from aeoz.applications.aeozdash.components.widgets import (
    ConfigButton,
    ConfigSection,
    Error,
    Success,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pages.wizard.pvphone import (
    set_phone_interface,
    start_phone_orientation,
)
from aeoz.applications.aeozdash.pages.wizard.step import (
    WIZARD_PATH,
    StepAction,
    WizardChoice,
    WizardContext,
    WizardStep,
    config_value,
)
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.readiness import PLANE_REQUIREMENTS, PV_PLANES
from aeoz.core.pydantic import ValidationError
from aeoz.prediction.pvforecast import PVForecastPlaneSetting
from aeoz.utils.location import is_bavaria_aerial_covered

ROOF_PREVIEW_COLORS = ("#d946ef", "#0ea5e9", "#f59e0b", "#22c55e", "#ef4444", "#8b5cf6")
PV_MODULE_SEARCH_LIMIT = 20


def peakpower_from_modules(modules: Any, module_power: Any) -> float:
    """Return the peak power in kW of a number of modules of the same power.

    Args:
        modules: Number of modules, a positive integer.
        module_power: Peak power of one module in Wp, a positive number.

    Returns:
        The peak power in kW, rounded to Wp.

    Raises:
        ValueError: A value is missing or out of range.
    """
    try:
        count = int(str(modules))
        power = float(str(module_power).replace(",", "."))
    except ValueError:
        raise ValueError(tr("Enter the number of modules and the Wp of one module.")) from None
    if count < 1 or not 0.0 < power <= 2000.0:
        raise ValueError(
            tr(
                "The number of modules must be at least 1 and the Wp of one module between 0 "
                "and 2000."
            )
        )
    return round(count * power / 1000.0, 3)


def set_peakpower_from_modules(aeoz: AeozClient, data: dict, view: VisitorView) -> FT:
    """Set the peak power of a plane from its module count and the Wp of one module.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (dict): Request data with the index of the plane in ``plane``, the planes as the form
            showed them as JSON text in ``shown``, the number of modules in ``modules`` and the
            Wp of one module in ``module_power``.
        view (VisitorView): View state of the visitor.

    Returns:
        A success or an error message.
    """
    try:
        index = int(str(data.get("plane")))
        shown = json.loads(data["shown"])[index]
    except (IndexError, KeyError, TypeError, ValueError):
        return Error(tr("Select a plane."))
    module_power = data.get("module_power")
    module_model = shown.get("module_model") if isinstance(shown, dict) else None
    if module_power in (None, "") and module_model:
        try:
            module_power = aeoz.pvlib_module(str(module_model)).get("rated_power_w")
        except AeozClientError as e:
            return client_error(tr("Can not retrieve the selected PV module"), e)
    try:
        peakpower = peakpower_from_modules(data.get("modules"), module_power)
    except ValueError as e:
        return Error(str(e))
    # The AEOZ application adds planes up to an index that does not exist, so the plane has to
    # be the one shown.
    error = change_entry(aeoz, PV_PLANES, index, shown, {"peakpower": peakpower}, view)
    if error:
        return Error(error)
    key = f"{PV_PLANES}.{index}.peakpower"
    return Success(tr("Set {key} to {value} kW.", key=key, value=peakpower))


def _module_plane(data: dict[str, Any]) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
    """Return a selected plane and the exact list shown to the visitor."""
    index = int(str(data.get("plane", "")))
    planes = json.loads(str(data.get("shown", "[]")))
    if not isinstance(planes, list) or not 0 <= index < len(planes):
        raise ValueError
    if not isinstance(planes[index], dict):
        raise ValueError
    return index, planes[index], planes


def select_pv_module(aeoz: AeozClient, data: dict[str, Any], view: VisitorView) -> FT:
    """Set a ready CEC module on one PV plane."""
    try:
        index, plane, _ = _module_plane(data)
        identifier = str(data.get("module", ""))
        module = aeoz.pvlib_module(identifier)
        if not module.get("pvlib_ready"):
            return Error(
                tr("This entry has no complete CEC model and cannot be selected for PVLib.")
            )
    except (ValueError, TypeError, json.JSONDecodeError):
        return Error(tr("Select a PV plane and a module."))
    except AeozClientError as e:
        return client_error(tr("Can not retrieve the PV module"), e)
    error = change_entry(aeoz, PV_PLANES, index, plane, {"module_model": identifier}, view)
    if error:
        return Error(error)
    return Success(tr("Set module model to '{name}'.", name=identifier))


def set_peakpower_from_module(aeoz: AeozClient, data: dict[str, Any], view: VisitorView) -> FT:
    """Calculate peak power from one CEC module's rated power and total module count."""
    try:
        index, plane, _ = _module_plane(data)
        identifier = str(data.get("module", ""))
        modules = data.get("modules")
    except (ValueError, TypeError, json.JSONDecodeError):
        return Error(tr("Select a PV plane and a module."))
    try:
        module = aeoz.pvlib_module(identifier)
    except AeozClientError as e:
        return client_error(tr("Can not retrieve the PV module"), e)
    module_power = module.get("rated_power_w")
    if module_power is None:
        return Error(tr("This module has no rated power for a peak-power calculation."))
    try:
        peakpower = peakpower_from_modules(modules, module_power)
    except ValueError as e:
        return Error(str(e))
    error = change_entry(aeoz, PV_PLANES, index, plane, {"peakpower": peakpower}, view)
    if error:
        return Error(error)
    return Success(tr("Set peakpower of '{name}' to {value} kW.", name=identifier, value=peakpower))


def _pv_module_json(data: dict[str, Any]) -> dict[str, Any]:
    """Parse one JSON object submitted by the wizard."""
    value = json.loads(str(data.get("module_json", "")))
    if not isinstance(value, dict):
        raise ValueError(tr("The module data must be one JSON object."))
    return value


def save_local_pv_module(aeoz: AeozClient, data: dict[str, Any], update: bool = False) -> FT:
    """Add or update one server-local module entry from structured JSON."""
    try:
        document = _pv_module_json(data)
        if update:
            identifier = str(data.get("identifier", ""))
            entry = aeoz.update_local_pv_module(identifier, document)
        else:
            entry = aeoz.save_local_pv_module(document)
    except (json.JSONDecodeError, ValueError) as e:
        return Error(tr("Module data is not valid JSON: {detail}", detail=str(e)))
    except AeozClientError as e:
        return client_error(tr("Can not save the local PV module"), e)
    return Success(
        tr(
            "Saved local PV module '{name}' ({status}).",
            name=entry.get("cec_identifier", ""),
            status=tr("ready for PVLib") if entry.get("cec_parameters") else tr("peak power only"),
        )
    )


def delete_local_pv_module(aeoz: AeozClient, data: dict[str, Any]) -> FT:
    """Delete one server-local PV module entry."""
    identifier = str(data.get("identifier", ""))
    try:
        aeoz.delete_local_pv_module(identifier)
    except AeozClientError as e:
        return client_error(tr("Can not remove local PV module '{name}'", name=identifier), e)
    return Success(tr("Removed local PV module '{name}'.", name=identifier))


def PeakpowerHelper(config_details: dict[str, dict], status: Any = None) -> Card:
    """Card that sets the peak power of a plane from its modules."""
    planes = config_value(config_details, PV_PLANES) or []
    if not planes:
        return Card(
            P(
                tr(
                    "Add a plane in pvforecast.planes first, then come back to calculate its "
                    "peak power."
                )
            ),
            header=H3(tr("Peak power from modules")),
        )
    options = [
        Option(
            f"{index + 1}: {plane.get('name') or tr('plane')}"
            if isinstance(plane, dict)
            else str(index + 1),
            value=str(index),
        )
        for index, plane in enumerate(planes)
    ]
    return Card(
        P(
            tr(
                "Enter the total number of modules. If a module type is selected above, its STC "
                "power is used automatically; otherwise enter the Wp per module."
            )
        ),
        Form(
            HiddenInput(value="peakpower_from_modules", name="action"),
            HiddenInput(value=json.dumps(planes), name="shown"),
            DivHStacked(
                Select(
                    *options,
                    name="plane",
                    id="wizard-peakpower-plane",
                    cls="w-auto",
                ),
                Input(
                    type="number",
                    name="modules",
                    id="wizard-peakpower-modules",
                    min="1",
                    step="1",
                    placeholder=tr("Modules"),
                    required=True,
                ),
                Input(
                    type="number",
                    name="module_power",
                    id="wizard-peakpower-module-power",
                    min="1",
                    step="any",
                    placeholder=tr("Optional Wp override"),
                ),
                ConfigButton(tr("Set peakpower"), type="submit", id="wizard-peakpower-set"),
                cls="flex flex-wrap gap-2",
            ),
            # FastHTML can drop multipart fields when Ingress forwards a request without a length.
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            **action_attrs(WIZARD_PATH),
        ),
        status,
        header=H3(tr("Peak power from modules")),
        cls="space-y-2",
    )


def PVModuleSearchResults(aeoz: AeozClient, data: dict[str, Any]) -> FT:
    """Render a bounded, selectable list of fuzzy CEC search matches."""
    try:
        shown = json.loads(str(data.get("shown", "[]")))
        if not isinstance(shown, list):
            raise ValueError
        query = str(data.get("module_query", "")).strip()
        filters: dict[str, Any] = {}
        for field in (
            "min_power_w",
            "max_power_w",
            "min_width_m",
            "max_width_m",
            "min_length_m",
            "max_length_m",
        ):
            value = data.get(field)
            if value not in (None, ""):
                filters[field] = float(str(value).replace(",", "."))
        for field in ("min_n_s", "max_n_s"):
            value = data.get(field)
            if value not in (None, ""):
                filters[field] = int(str(value))
        technology = str(data.get("technology", "")).strip()
        if technology:
            filters["technology"] = technology
        if not query and not filters:
            return Error(tr("Enter a manufacturer or choose at least one module filter."))
        matches = aeoz.pvlib_module_search(query, limit=PV_MODULE_SEARCH_LIMIT, **filters)[
            :PV_MODULE_SEARCH_LIMIT
        ]
    except (ValueError, TypeError, json.JSONDecodeError):
        return Error(tr("Enter a manufacturer or model to search the local CEC module database."))
    except AeozClientError as e:
        return client_error(tr("Can not search CEC modules"), e)
    if not matches:
        return P(tr("No matching module was found. Add its datasheet values below."))
    plane_options = [
        Option(
            f"{PV_PLANES}.{index} · {plane.get('name') or tr('Plane {number}', number=index + 1)}",
            value=str(index),
            selected=index == 0,
        )
        for index, plane in enumerate(shown)
        if isinstance(plane, dict)
    ]
    ready_options = [
        Option(
            f"{module['identifier']} · {tr('ready for PVLib')}",
            value=str(module["identifier"]),
            selected=index == 0,
        )
        for index, module in enumerate(item for item in matches if item.get("pvlib_ready"))
    ]
    rated_options = [
        Option(
            f"{module['identifier']} · {float(module['rated_power_w']):.0f} W",
            value=str(module["identifier"]),
            selected=index == 0,
        )
        for index, module in enumerate(
            item for item in matches if item.get("rated_power_w") is not None
        )
    ]
    actions: list[FT] = []
    if ready_options:
        actions.append(
            Form(
                HiddenInput(value=json.dumps(shown), name="shown"),
                Select(*ready_options, name="module", aria_label=tr("Module"), cls="w-full"),
                Select(*plane_options, name="plane", aria_label=tr("PV plane"), cls="w-full"),
                Button(
                    tr("Use with PVLib"),
                    type="submit",
                    cls=ButtonT.secondary,
                    **action_attrs(WIZARD_PATH, "select_pv_module"),
                ),
                cls="flex flex-wrap gap-2",
            )
        )
    if rated_options:
        actions.append(
            Form(
                HiddenInput(value=json.dumps(shown), name="shown"),
                Select(*rated_options, name="module", aria_label=tr("Module"), cls="w-full"),
                Select(*plane_options, name="plane", aria_label=tr("PV plane"), cls="w-full"),
                Input(
                    type="number",
                    name="modules",
                    min="1",
                    step="1",
                    placeholder=tr("Total modules"),
                    required=True,
                    cls="w-36",
                ),
                Button(
                    tr("Set peakpower"),
                    type="submit",
                    cls=ButtonT.primary,
                    **action_attrs(WIZARD_PATH, "peakpower_from_module"),
                ),
                cls="flex flex-wrap gap-2",
            )
        )
    return Div(*actions, cls="space-y-2")


def clear_pv_module_search() -> FT:
    """Clear the current CEC module search results."""
    return Div()


def _module_search_range(
    field: str, title: str, values: list[float] | list[int], data: dict[str, Any], unit: str
) -> FT:
    """Render minimum and maximum selections from values available in the module database."""

    def options(bound: str) -> list[FT]:
        name = f"{bound}_{field}"
        current = str(data.get(name, ""))
        return [
            Option(
                tr("Any"),
                value="",
                selected=not current,
            ),
            *[
                Option(
                    f"{value:g} {unit}".strip(),
                    value=str(value),
                    selected=current == str(value),
                )
                for value in values
            ],
        ]

    return Div(
        FormLabel(title),
        Div(
            Select(
                *options("min"),
                name=f"min_{field}",
                aria_label=tr("Minimum"),
                cls="w-full",
            ),
            Select(
                *options("max"),
                name=f"max_{field}",
                aria_label=tr("Maximum"),
                cls="w-full",
            ),
            cls="grid grid-cols-2 gap-2",
        ),
        cls="space-y-1",
    )


def PVModuleHelper(
    aeoz: AeozClient,
    config_details: dict[str, dict],
    data: dict[str, Any],
    status: Any = None,
) -> Card:
    """Search, select and manage local CEC module entries in the PV wizard."""
    planes = config_value(config_details, PV_PLANES) or []
    try:
        entries = aeoz.local_pv_modules()
        module_error: Optional[FT] = None
    except AeozClientError as e:
        entries = []
        module_error = client_error(tr("Can not retrieve local PV modules"), e)
    try:
        filter_options = aeoz.pvlib_module_search_options()
    except AeozClientError as e:
        filter_options = {"width_m": [], "length_m": [], "cells_in_series": []}
        if module_error is None:
            module_error = client_error(tr("Can not retrieve PV module filter options"), e)
    shown = json.dumps(planes)
    local_cards: list[FT] = []
    for entry in entries:
        identifier = str(entry["cec_identifier"])
        users = [
            str(plane.get("name") or tr("Plane {number}", number=index + 1))
            for index, plane in enumerate(planes)
            if isinstance(plane, dict) and plane.get("module_model") == identifier
        ]
        confirmation = tr(
            "Remove '{name}' from this AEOZ application's local CEC data?", name=identifier
        )
        if users:
            confirmation += " " + tr("It is selected on: {planes}.", planes=", ".join(users))
        url, includes_document = pv_module_issue_url(entry)
        share: FT = ButtonLink(
            tr("Contribute on GitHub"),
            href=url,
            target="_blank",
            rel="noopener noreferrer",
            cls=ButtonT.secondary,
        )
        if not includes_document:
            share = Div(
                share,
                P(tr("The data is too long for the issue link. Copy it from the editor below.")),
                cls="space-y-1",
            )
        local_cards.append(
            Details(
                Summary(
                    f"{identifier} · "
                    + (
                        tr("ready for PVLib")
                        if entry.get("cec_parameters")
                        else tr("peak power only")
                    )
                ),
                PVModuleDataForm(
                    "update_pv_module",
                    WIZARD_PATH,
                    entry=entry,
                    identifier=identifier,
                ),
                Form(
                    HiddenInput(name="identifier", value=identifier),
                    Button(
                        tr("Remove module"),
                        type="submit",
                        cls=ButtonT.destructive,
                        hx_confirm=confirmation,
                        **action_attrs(WIZARD_PATH, "delete_pv_module"),
                    ),
                ),
                share,
                cls="border rounded-md px-3 py-2 space-y-2",
            )
        )
    return Card(
        P(
            tr(
                "Search the bundled CEC module data. If a module is missing, use the datasheet "
                "form to save it to this AEOZ application's local extension."
            )
        ),
        P(
            tr("External references: "),
            A(
                "Photovoltaikforum",
                href="https://www.photovoltaikforum.com/mdb/",
                target="_blank",
                rel="noopener noreferrer",
            ),
            tr(", "),
            A(
                "NREL/SAM",
                href="https://github.com/NatLabRockies/SAM/tree/develop/samples/CEC%20Module%20and%20Inverter%20Libraries",
                target="_blank",
                rel="noopener noreferrer",
            ),
            tr(", "),
            A(
                "pvlib sandiamod",
                href="https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.pvsystem.retrieve_sam.html",
                target="_blank",
                rel="noopener noreferrer",
            ),
            tr(" and "),
            A(
                "PVsyst/CEC translation",
                href="https://zenodo.org/records/14173605",
                target="_blank",
                rel="noopener noreferrer",
            ),
        ),
        Form(
            HiddenInput(name="shown", value=shown),
            Input(
                type="search",
                name="module_query",
                value=str(data.get("module_query", "")),
                placeholder=tr("Manufacturer or module model"),
                cls="w-full max-w-xl",
            ),
            Details(
                Summary(tr("More module filters")),
                Div(
                    FormLabel(tr("Cell type")),
                    Select(
                        Option(
                            tr("All cell types"),
                            value="",
                            selected=not data.get("technology"),
                        ),
                        *[
                            Option(value, value=value, selected=data.get("technology") == value)
                            for value in (
                                "Mono-c-Si",
                                "Multi-c-Si",
                                "Poly-c-Si",
                                "CIS",
                                "CIGS",
                                "CdTe",
                                "Amorphous",
                            )
                        ],
                        name="technology",
                        cls="w-full",
                    ),
                    FormLabel(tr("Power range (W)")),
                    Div(
                        Input(
                            type="number",
                            name="min_power_w",
                            min="0",
                            max="2000",
                            step="any",
                            value=str(data.get("min_power_w", "")),
                            placeholder=tr("Minimum"),
                        ),
                        Input(
                            type="number",
                            name="max_power_w",
                            min="0",
                            max="2000",
                            step="any",
                            value=str(data.get("max_power_w", "")),
                            placeholder=tr("Maximum"),
                        ),
                        cls="flex gap-2",
                    ),
                    _module_search_range(
                        "width_m",
                        tr("Module width (m)"),
                        filter_options["width_m"],
                        data,
                        "m",
                    ),
                    _module_search_range(
                        "length_m",
                        tr("Module length (m)"),
                        filter_options["length_m"],
                        data,
                        "m",
                    ),
                    _module_search_range(
                        "n_s",
                        tr("Cells in series (CEC)"),
                        filter_options["cells_in_series"],
                        data,
                        "",
                    ),
                    P(
                        tr(
                            "CEC series-cell count can differ from a module's physical cell count, "
                            "especially for half-cell modules."
                        ),
                        cls="text-sm text-muted-foreground",
                    ),
                    cls="grid gap-2 max-w-xl",
                ),
                cls="w-full",
            ),
            Button(tr("Search modules"), type="submit", cls=ButtonT.primary),
            cls="flex flex-wrap gap-2",
            **action_attrs(WIZARD_PATH, "search_pv_modules", target="#wizard-pvmodule-results"),
        ),
        Form(
            Button(tr("Clear search"), type="submit", cls=ButtonT.secondary),
            **action_attrs(
                WIZARD_PATH, "clear_pv_module_search", target="#wizard-pvmodule-results"
            ),
        ),
        Div(id="wizard-pvmodule-results", aria_live="polite"),
        status,
        module_error,
        Details(
            Summary(tr("Add a missing PV module")),
            PVModuleDataForm("add_pv_module", WIZARD_PATH),
        ),
        Details(
            Summary(tr("Local module entries")),
            *(local_cards or [P(tr("No local PV module entries."))]),
        ),
        header=H3(tr("PV module type")),
        cls="space-y-2",
    )


def apply_plane_orientation(aeoz: AeozClient, data: dict[str, Any], view: VisitorView) -> FT:
    """Apply an orientation preview to one PV plane through the config editor.

    Args:
        aeoz: Client for the AEOZ application.
        data: Submitted plane index, configuration snapshot, azimuth, and tilt.
        view: Visitor state used by the conflict-aware config editor.

    Returns:
        FT: Success or error message for the wizard.
    """
    try:
        index = int(str(data.get("plane", "")))
        planes = json.loads(str(data.get("shown", "[]")))
        if not isinstance(planes, list) or not 0 <= index < len(planes):
            raise ValueError
        azimuth = float(str(data.get("azimuth", "")))
        tilt = float(str(data.get("tilt", "")))
        if not math.isfinite(azimuth) or not math.isfinite(tilt):
            raise ValueError
        # Use the model's field constraints for the measured values.
        PVForecastPlaneSetting(surface_azimuth=azimuth, surface_tilt=tilt)
    except (ValueError, TypeError, json.JSONDecodeError, ValidationError):
        return Error(tr("Read the plane orientation before applying it."))
    error = change_entry(
        aeoz,
        PV_PLANES,
        index,
        planes[index],
        {"surface_azimuth": azimuth, "surface_tilt": tilt},
        view,
    )
    if error:
        return Error(error)
    return Success(tr("Applied orientation and tilt to the PV plane."))


def lookup_magnetic_declination(aeoz: AeozClient, data: dict[str, Any]) -> FT:
    """Populate the orientation correction from NOAA while keeping the field editable."""
    try:
        latitude = float(str(data.get("latitude", "")))
        longitude = float(str(data.get("longitude", "")))
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError
    except (ValueError, TypeError):
        return Error(tr("Set valid site coordinates to calculate magnetic declination."))
    try:
        declination = aeoz.magnetic_declination(latitude, longitude)
    except AeozClientError as e:
        return Error(tr("NOAA magnetic declination is unavailable: {error}", error=e))
    return Div(
        Input(
            type="number",
            name="declination",
            id="wizard-pv-declination",
            step="0.1",
            value=f"{declination:.1f}",
            data_pv_orientation_declination=True,
            hx_swap_oob="outerHTML",
        ),
        tr("NOAA declination loaded. You can edit the value."),
    )


def PlaneOrientationHelper(
    config_details: dict[str, dict[str, Any]], data: dict[str, Any], status: Any = None
) -> Card:
    """Offer phone and public roof orientation previews for an existing PV plane.

    Args:
        config_details: AEOZ application configuration details for the wizard.
        data: Submitted values and wizard state for this request.
        status: Optional result of a configuration update.

    Returns:
        Card: Orientation editor with collapsible phone and public roof data methods.
    """
    planes = config_value(config_details, PV_PLANES) or []
    latitude = config_value(config_details, "general.latitude")
    longitude = config_value(config_details, "general.longitude")
    if not planes:
        return Card(
            P(tr("Add a PV plane above before setting its orientation.")),
            header=H3(tr("Set PV plane orientation")),
        )
    options = [
        Option(
            f"{index + 1}: {plane.get('name') or tr('plane')}",
            value=str(index),
            selected=index == 0,
        )
        for index, plane in enumerate(planes)
        if isinstance(plane, dict)
    ]
    declination_auto_lookup: Optional[FT] = None
    if latitude is not None and longitude is not None and "declination" not in data:
        declination_auto_lookup = Span(
            cls="hidden",
            hx_trigger="load",
            **action_attrs(
                WIZARD_PATH,
                "lookup_magnetic_declination",
                target="#wizard-pv-declination-status",
                latitude=latitude,
                longitude=longitude,
            ),
        )
    return Card(
        P(
            tr(
                "Choose a method below to fill in azimuth and tilt, or enter the values manually. "
                "Review the values and apply them to the selected PV plane."
            ),
            cls="text-sm text-muted-foreground",
        ),
        Form(
            HiddenInput(value="apply_plane_orientation", name="action"),
            HiddenInput(value=json.dumps(planes), name="shown"),
            Select(*options, name="plane", aria_label=tr("PV plane")),
            ConfigSection(
                tr("By phone"),
                Div(
                    Div(
                        H4(tr("By phone sensor"), cls="text-base"),
                        P(
                            tr(
                                "On a compatible phone, align the top edge of the phone with the direction "
                                "the modules face, place it flat against the plane, then start a reading. "
                                "The browser may ask for sensor permission."
                            ),
                            cls="text-sm text-muted-foreground",
                        ),
                        Div(
                            FormLabel(
                                tr("Magnetic declination correction (°)"),
                                fr="wizard-pv-declination",
                            ),
                            Input(
                                type="number",
                                name="declination",
                                id="wizard-pv-declination",
                                step="0.1",
                                value=str(data.get("declination", "0")),
                                data_pv_orientation_declination=True,
                            ),
                            P(
                                tr(
                                    "Site coordinates are sent to NOAA to calculate this correction. "
                                    "You can overwrite the result manually."
                                ),
                                cls="text-xs text-muted-foreground",
                            ),
                            Span(id="wizard-pv-declination-status", aria_live="polite"),
                            declination_auto_lookup,
                            Details(
                                Summary(
                                    tr("About magnetic declination"), cls="cursor-pointer text-xs"
                                ),
                                P(
                                    tr(
                                        "East is positive and west is negative. The correction is added to "
                                        "the phone's magnetic heading; get the local value from a compass "
                                        "app or the NOAA calculator."
                                    ),
                                    cls="text-xs text-muted-foreground",
                                ),
                                A(
                                    tr("NOAA magnetic declination calculator"),
                                    href="https://www.ngdc.noaa.gov/geomag/calculators/magcalc.shtml",
                                    target="_blank",
                                    rel="noopener",
                                    cls="text-xs",
                                ),
                                cls="space-y-1",
                            ),
                            cls="space-y-1",
                        ),
                        Button(
                            tr("Read phone orientation"),
                            type="button",
                            data_pv_orientation_start=True,
                            data_reading=tr("Hold the phone steady for 2 seconds…"),
                            data_unavailable=tr(
                                "This browser does not provide orientation sensors."
                            ),
                            data_denied=tr("Phone sensor permission was denied."),
                            data_timeout=tr("No stable sensor reading was available."),
                            data_cancelled=tr("Phone reading canceled."),
                            data_ready=tr(
                                "Reading: azimuth {azimuth}°, tilt {tilt}°. Review the values below."
                            ),
                        ),
                        P(
                            tr("No reading yet."),
                            data_pv_orientation_status=True,
                            aria_live="polite",
                            cls="text-sm text-muted-foreground",
                        ),
                        cls="space-y-2",
                    ),
                    Div(
                        H4(tr("By phone with QR code"), cls="text-base"),
                        P(
                            tr(
                                "Open a small orientation page on your phone. AEOZdash must be reachable "
                                "from the phone on the same network."
                            ),
                            cls="text-sm text-muted-foreground",
                        ),
                        Button(
                            tr("Show phone QR code"),
                            type="button",
                            **action_attrs(
                                WIZARD_PATH,
                                "start_phone_orientation",
                                js={
                                    "shown": "document.querySelector('#wizard-pv-orientation-apply')"
                                    ".form.querySelector('input[name=shown]').value",
                                    "declination": "document.querySelector('[data-pv-orientation-declination]').value",
                                },
                                target="#wizard-pv-phone-link",
                            ),
                            hx_swap="outerHTML",
                        ),
                        Div(id="wizard-pv-phone-link", aria_live="polite"),
                        cls="space-y-2",
                    ),
                    cls="grid grid-cols-1 gap-3 md:grid-cols-2",
                ),
                open=True,
                compact=True,
            ),
            ConfigSection(
                tr("By public roof data"),
                P(
                    tr(
                        "Starting a roof lookup sends these coordinates to the selected public data "
                        "service."
                    )
                ),
                P(
                    tr("Find nearby roof data, review a candidate, then apply it."),
                    cls="text-sm text-muted-foreground",
                ),
                Div(
                    FormLabel(tr("Latitude"), fr="wizard-pv-latitude"),
                    Input(
                        type="number",
                        name="latitude",
                        id="wizard-pv-latitude",
                        min="-90",
                        max="90",
                        step="any",
                        value="" if latitude is None else str(latitude),
                        onkeydown="if(event.key === 'Enter') event.preventDefault()",
                    ),
                    FormLabel(tr("Longitude"), fr="wizard-pv-longitude"),
                    Input(
                        type="number",
                        name="longitude",
                        id="wizard-pv-longitude",
                        min="-180",
                        max="180",
                        step="any",
                        value="" if longitude is None else str(longitude),
                        onkeydown="if(event.key === 'Enter') event.preventDefault()",
                    ),
                    cls="grid grid-cols-2 gap-2",
                ),
                DivHStacked(
                    Button(
                        tr("Look up Bavaria LoD2"),
                        type="button",
                        hx_disabled_elt="this",
                        hx_indicator="#wizard-pv-bavaria-loading",
                        hx_sync="#wizard-pv-roof-results:replace",
                        **action_attrs(
                            WIZARD_PATH,
                            "lookup_bavaria_roofs",
                            js={
                                "latitude": "document.getElementById('wizard-pv-latitude').value",
                                "longitude": "document.getElementById('wizard-pv-longitude').value",
                                "force_update": "document.getElementById('wizard-pv-force-refresh').checked",
                            },
                            target="#wizard-pv-roof-results",
                        ),
                    ),
                    Button(
                        tr("Look up OpenStreetMap"),
                        type="button",
                        hx_disabled_elt="this",
                        hx_indicator="#wizard-pv-osm-loading",
                        hx_sync="#wizard-pv-roof-results:replace",
                        **action_attrs(
                            WIZARD_PATH,
                            "lookup_osm_roofs",
                            js={
                                "latitude": "document.getElementById('wizard-pv-latitude').value",
                                "longitude": "document.getElementById('wizard-pv-longitude').value",
                                "force_update": "document.getElementById('wizard-pv-force-refresh').checked",
                            },
                            target="#wizard-pv-roof-results",
                        ),
                    ),
                    cls="flex flex-wrap gap-2",
                ),
                DivHStacked(
                    Input(
                        type="checkbox",
                        id="wizard-pv-force-refresh",
                        cls="h-4 w-4 accent-primary",
                    ),
                    FormLabel(
                        tr("Bypass cached results for the next lookup"),
                        fr="wizard-pv-force-refresh",
                    ),
                    cls="gap-2",
                ),
                P(
                    tr("Searching Bavaria LoD2 roof data…"),
                    id="wizard-pv-bavaria-loading",
                    cls="htmx-indicator text-sm",
                    role="status",
                    aria_live="polite",
                ),
                P(
                    tr("Searching OpenStreetMap roof data…"),
                    id="wizard-pv-osm-loading",
                    cls="htmx-indicator text-sm",
                    role="status",
                    aria_live="polite",
                ),
                Div(id="wizard-pv-roof-results", aria_live="polite"),
                P(
                    tr("Bavaria LoD2 data © Bayerische Vermessungsverwaltung, CC BY 4.0."),
                    " ",
                    A(
                        "OpenStreetMap",
                        href="https://www.openstreetmap.org/copyright",
                        target="_blank",
                        rel="noopener",
                    ),
                    tr(" data © OpenStreetMap contributors."),
                    cls="text-xs text-muted-foreground",
                ),
                compact=True,
            ),
            Div(
                Div(
                    FormLabel(tr("Azimuth (° clockwise from north)"), fr="wizard-pv-azimuth"),
                    Input(
                        type="number",
                        name="azimuth",
                        id="wizard-pv-azimuth",
                        min="0",
                        max="360",
                        step="0.1",
                        value=str(planes[0].get("surface_azimuth", 180)),
                        required=True,
                        data_pv_orientation_azimuth=True,
                    ),
                    cls="space-y-1",
                ),
                Div(
                    FormLabel(tr("Tilt (° from horizontal)"), fr="wizard-pv-tilt"),
                    Input(
                        type="number",
                        name="tilt",
                        id="wizard-pv-tilt",
                        min="0",
                        max="90",
                        step="0.1",
                        value=str(planes[0].get("surface_tilt", 30)),
                        required=True,
                        data_pv_orientation_tilt=True,
                    ),
                    cls="space-y-1",
                ),
                cls="grid grid-cols-1 gap-2 sm:grid-cols-2",
            ),
            ConfigButton(
                tr("Apply values to selected plane"),
                type="submit",
                id="wizard-pv-orientation-apply",
            ),
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            **action_attrs(WIZARD_PATH),
        ),
        status,
        header=H3(tr("Set PV plane orientation")),
        cls="space-y-2",
    )


def roof_lookup_results(
    aeoz: AeozClient, data: dict[str, Any], source: str, *, force_update: bool = False
) -> FT:
    """Return preview choices from one public roof data source.

    Args:
        data: Submitted lookup coordinates.
        source: Public roof data source to query.
        aeoz: Client of the AEOZ application.

    Returns:
        FT: Candidate roof faces with available orientation values.
    """
    try:
        latitude, longitude = float(data["latitude"]), float(data["longitude"])
        if (
            not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError):
        return Div(Error(tr("Roof lookup unavailable: enter a valid location.")))
    try:
        candidates = aeoz.roof_data(
            latitude,
            longitude,
            "bavaria" if source == "Bavaria LoD2" else "osm",
            force_update=force_update,
        )
    except AeozClientError as exc:
        return Div(
            Error(tr("Roof lookup unavailable: {error}", error=str(exc))),
            roof_lookup_map(latitude, longitude),
            data_pv_roof_results=True,
            cls="space-y-2",
        )
    if not candidates:
        return Div(
            P(tr("No tagged roof orientation was found. You can enter the values manually.")),
            roof_lookup_map(latitude, longitude),
            data_pv_roof_results=True,
            cls="space-y-2",
        )
    return Div(
        Div(
            P(
                tr(
                    "{source} lookup complete: {count} roof candidates found. Select one to preview.",
                    source=source,
                    count=len(candidates),
                )
            ),
            *[
                Button(
                    Span(
                        cls="inline-block h-3 w-3 shrink-0 rounded-sm",
                        style=f"background-color: {ROOF_PREVIEW_COLORS[index % len(ROOF_PREVIEW_COLORS)]}",
                        aria_hidden="true",
                    ),
                    Span(
                        f"{index + 1}. {item['name']} · "
                        + (
                            f"{item['azimuth']:.1f}°"
                            if item.get("azimuth") is not None
                            else tr("azimuth unavailable")
                        )
                        + " · "
                        + (
                            f"{item['tilt']:.1f}°"
                            if item.get("tilt") is not None
                            else tr("tilt unavailable")
                        )
                    ),
                    type="button",
                    cls="flex w-full items-center gap-2 text-left",
                    data_pv_roof_candidate=True,
                    data_candidate_index=str(index),
                    data_roof_color=ROOF_PREVIEW_COLORS[index % len(ROOF_PREVIEW_COLORS)],
                    data_azimuth="" if item.get("azimuth") is None else str(item["azimuth"]),
                    data_tilt="" if item.get("tilt") is None else str(item["tilt"]),
                    data_source=source,
                    data_geometry=json.dumps(item.get("geometry", []), separators=(",", ":")),
                    data_model_type=item.get("model_type", "outline"),
                    aria_pressed="false",
                )
                for index, item in enumerate(candidates)
            ],
            P(tr("Source: {source}.", source=source), cls="text-xs text-muted-foreground"),
            cls="space-y-2",
        ),
        roof_lookup_map(latitude, longitude),
        data_pv_roof_results=True,
        cls="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(13rem,0.8fr)_minmax(0,2fr)]",
    )


def roof_lookup_map(latitude: float, longitude: float) -> FT:
    """Return the map and roof model preview centered on a validated lookup location.

    Args:
        latitude: Valid WGS84 latitude.
        longitude: Valid WGS84 longitude.

    Returns:
        FT: Map and 3D preview containers for the wizard lookup response.
    """
    covered = is_bavaria_aerial_covered(latitude, longitude)
    return Div(
        Div(
            Div(
                id="wizard-pv-roof-map",
                data_tile_url=request_url_for("/aeozdash/wizard/location/map/tiles/{z}/{x}/{y}"),
                data_street_label=tr("Street map"),
                data_aerial_label=tr("Bavaria aerial imagery"),
                data_layer_control_label=tr("Select map layer"),
                data_aerial_tile_url=request_url_for(
                    "/aeozdash/wizard/location/map/tiles/aerial/{z}/{x}/{y}"
                ),
                data_leaflet_js_url=request_url_for("/aeozdash/assets/vendor/leaflet-1.9.4.js"),
                data_leaflet_css_url=request_url_for("/aeozdash/assets/vendor/leaflet-1.9.4.css"),
                data_latitude=str(latitude),
                data_longitude=str(longitude),
                data_location_label=tr("Roof lookup location"),
                data_aerial_available="true" if covered else "false",
                style="height: 20rem; width: 100%;",
                aria_label=tr("Map showing the candidate roof faces"),
                role="application",
            ),
            P(
                tr("Aerial imagery: Bayerische Vermessungsverwaltung (CC BY 4.0)."),
                cls="text-xs text-muted-foreground",
                data_aerial_attribution=True,
                hidden=not covered,
            ),
            cls="space-y-2",
        ),
        Div(
            P(
                tr("Select a numbered face on the map or in the 3D preview."),
                cls="text-sm text-muted-foreground",
            ),
            Div(
                aria_label=tr("3D roof orientation preview"),
                role="img",
                data_pv_roof_model=True,
                data_no_geometry=tr("No building outline is available for this candidate."),
                style="height: 20rem; width: 100%;",
            ),
            P(
                tr(
                    "OpenStreetMap roof previews are schematic when only orientation tags are available."
                ),
                cls="text-xs text-muted-foreground",
            ),
            cls="space-y-2",
        ),
        cls="grid grid-cols-1 gap-4 lg:grid-cols-2",
        data_pv_roof_preview=True,
    )


@dataclass(frozen=True)
class PvStep(WizardStep):
    """The PV step: module selection and peak-power helpers follow the plane settings."""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Apply PV module, peak-power and plane-orientation actions."""
        return {
            "peakpower_from_modules": lambda data: set_peakpower_from_modules(
                context.aeoz, data, context.view
            ),
            "peakpower_from_module": lambda data: set_peakpower_from_module(
                context.aeoz, data, context.view
            ),
            "select_pv_module": lambda data: select_pv_module(context.aeoz, data, context.view),
            "add_pv_module": lambda data: save_local_pv_module(context.aeoz, data),
            "update_pv_module": lambda data: save_local_pv_module(context.aeoz, data, update=True),
            "delete_pv_module": lambda data: delete_local_pv_module(context.aeoz, data),
            "apply_plane_orientation": lambda data: apply_plane_orientation(
                context.aeoz, data, context.view
            ),
        }

    def partial_actions(self, context: WizardContext) -> dict[str, Callable[[dict], FT]]:
        """Look up roof or PV module data without rerendering or changing configuration."""
        return {
            "lookup_bavaria_roofs": lambda data: roof_lookup_results(
                context.aeoz,
                data,
                "Bavaria LoD2",
                force_update=data.get("force_update") is True,
            ),
            "lookup_osm_roofs": lambda data: roof_lookup_results(
                context.aeoz,
                data,
                "OpenStreetMap",
                force_update=data.get("force_update") is True,
            ),
            "lookup_magnetic_declination": lambda data: lookup_magnetic_declination(
                context.aeoz, data
            ),
            "start_phone_orientation": start_phone_orientation,
            "set_phone_interface": set_phone_interface,
            "search_pv_modules": lambda data: PVModuleSearchResults(context.aeoz, data),
            "clear_pv_module_search": lambda _: clear_pv_module_search(),
        }

    def after_config_card(
        self, name: str, context: WizardContext, status: Optional[FT]
    ) -> list[FT]:
        """PV module and peak-power helpers after the plane configuration card."""
        content: list[FT] = []
        if name == PV_PLANES:
            content.append(
                PlaneOrientationHelper(
                    context.config_details,
                    context.data,
                    status_of(context.data, status, "apply_plane_orientation"),
                )
            )
        provider = config_value(context.config_details, "pvforecast.provider")
        if name == PV_PLANES and (
            provider == "PVForecastPVLib"
            or "peakpower" in PLANE_REQUIREMENTS.get(provider, ("peakpower",))
        ):
            content.append(
                PVModuleHelper(
                    context.aeoz,
                    context.config_details,
                    context.data,
                    status_of(
                        context.data,
                        status,
                        "add_pv_module",
                        "update_pv_module",
                        "delete_pv_module",
                    ),
                )
            )
        if name != PV_PLANES or "peakpower" not in PLANE_REQUIREMENTS.get(provider, ("peakpower",)):
            return content
        content.append(
            PeakpowerHelper(
                context.config_details, status_of(context.data, status, "peakpower_from_modules")
            )
        )
        return content


STEP = PvStep(
    id="pv",
    title=N_("PV system"),
    summary=N_(
        "Choose a PV forecast source and describe your system's planes, orientation and inverter."
    ),
    intro=N_("""
The EOS predicts the yield of your PV system. Select who makes the forecast with
`pvforecast.provider`; the settings the selected provider needs appear below it.

- `PVForecastAkkudoktor`, `PVForecastAdaptiveAkkudoktor`, `PVForecastForecastSolar` and
  `PVForecastPVLib` calculate the forecast from your location and the **planes** of your PV
  system. A plane is a group of modules with the same orientation, e.g. one side of the roof.
- `PVForecastSolcast`, `PVForecastPVNode`, `PVForecastVrm` and `PVForecastHomeAssistant` take
  the forecast from a service or system that already knows your PV system. They need the
  access data of that service.
- `PVForecastImport` takes a forecast you provide as a file or as JSON.

The most important settings of a plane:

- `peakpower` - nominal power of the modules of the plane in kW. **Peak power from modules**
  below the planes calculates it from the number of modules and the Wp of one module.
  `PVForecastPVLib` does not use it: there, set `module_model`, `modules_per_string` and
  `strings_per_inverter` instead.
- `surface_azimuth` - orientation, clockwise from north: north = 0, east = 90, south = 180,
  west = 270.
- `surface_tilt` - tilt from the horizontal in degrees: 0 is flat, 90 is vertical.
- `inverter_paco` - AC power rating of the inverter in W.

To read `surface_azimuth` on a map, turn the aerial view so north is at the top. Follow the
slope from the ridge to the gutter. Right is east (90°), down is south (180°), and halfway
between them is southeast (135°). On a flat roof, use the direction the modules face.
An estimate within about 10° is usually enough.

If you have no PV system, EOS needs a forecast of zeros: select `PVForecastImport` and set
`pvforecast.pvforecastimport.import_json` to `{"pvforecast_ac_power": [0, 0, 0]}`, with a zero
for every hour of `prediction.hours`. EOS also needs an inverter in the step **Devices** to plan
the energy flows of the grid.
"""),
    example=N_("""
A south-facing roof with 8 kWp, 30° tilt and an 8 kW inverter: select
`PVForecastAkkudoktor`, open `pvforecast.planes`, add a plane and set `peakpower` = `8`,
`surface_azimuth` = `180`, `surface_tilt` = `30` and `inverter_paco` = `8000`.

An east/west roof is two planes, one with `surface_azimuth` = `90` and one with `270`, each
with the peak power of its side.
"""),
    config_names=("pvforecast.provider",),
    choices=(
        WizardChoice(
            "pvforecast.provider",
            {
                "PVForecastAkkudoktor": ("pvforecast.planes",),
                "PVForecastAdaptiveAkkudoktor": ("pvforecast.planes",),
                "PVForecastForecastSolar": (
                    "pvforecast.planes",
                    "pvforecast.forecastsolar.api_key",
                ),
                "PVForecastPVLib": ("pvforecast.planes",),
                "PVForecastPVNode": (
                    "pvforecast.pvnode.api_key",
                    "pvforecast.pvnode.site_id",
                    "pvforecast.planes",
                ),
                "PVForecastSolcast": (
                    "pvforecast.solcast.api_key",
                    "pvforecast.solcast.site_id",
                ),
                "PVForecastVrm": ("pvforecast.vrm.site_id", "pvforecast.vrm.token"),
                "PVForecastHomeAssistant": (
                    "pvforecast.homeassistant.entity_id",
                    "pvforecast.homeassistant.base_url",
                    "pvforecast.homeassistant.token",
                ),
                "PVForecastImport": (
                    "pvforecast.pvforecastimport.import_file_path",
                    "pvforecast.pvforecastimport.import_json",
                ),
            },
        ),
    ),
    checked=True,
)
