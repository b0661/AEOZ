"""The PV step of the setup wizard: the PV forecast and its planes.

Besides the configuration cards it offers to set the peak power of a plane from the number of
its modules and the peak power of one module, if the PV forecast provider needs it.
"""

import json
from dataclasses import dataclass
from typing import Any, Optional

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.action import action_attrs, status_of
from aeoz.applications.aeozdash.components.configcard.change import change_entry
from aeoz.applications.aeozdash.components.html import (
    FT,
    H3,
    Card,
    DivHStacked,
    Form,
    HiddenInput,
    Input,
    Option,
    P,
    Select,
)
from aeoz.applications.aeozdash.components.widgets import ConfigButton, Error, Success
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
        peakpower = peakpower_from_modules(data.get("modules"), data.get("module_power"))
    except ValueError as e:
        return Error(str(e))
    try:
        index = int(str(data.get("plane")))
        shown = json.loads(data["shown"])[index]
    except (IndexError, KeyError, TypeError, ValueError):
        return Error(tr("Select a plane."))
    # The AEOZ application adds planes up to an index that does not exist, so the plane has to
    # be the one shown.
    error = change_entry(aeoz, PV_PLANES, index, shown, {"peakpower": peakpower}, view)
    if error:
        return Error(error)
    key = f"{PV_PLANES}.{index}.peakpower"
    return Success(tr("Set {key} to {value} kW.", key=key, value=peakpower))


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
                "Enter the number of modules of a plane and the peak power of one module (Wp, on "
                "the module label or data sheet). The assistant sets the peakpower of the plane."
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
                    placeholder=tr("Wp per module"),
                    required=True,
                ),
                ConfigButton(tr("Set peakpower"), type="submit", id="wizard-peakpower-set"),
                cls="gap-2",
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


@dataclass(frozen=True)
class PvStep(WizardStep):
    """The PV step: the peak power helper after the planes, if the provider needs a peak power."""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Set the peak power of a plane from its modules."""
        return {
            "peakpower_from_modules": lambda data: set_peakpower_from_modules(
                context.aeoz, data, context.view
            )
        }

    def after_config_card(
        self, name: str, context: WizardContext, status: Optional[FT]
    ) -> list[FT]:
        """The peak power helper after the card of the planes, if the provider needs it."""
        provider = config_value(context.config_details, "pvforecast.provider")
        if name != PV_PLANES or "peakpower" not in PLANE_REQUIREMENTS.get(provider, ("peakpower",)):
            return []
        return [
            PeakpowerHelper(
                context.config_details, status_of(context.data, status, "peakpower_from_modules")
            )
        ]


STEP = PvStep(
    id="pv",
    title=N_("PV system"),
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
