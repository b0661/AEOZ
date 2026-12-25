"""Setup wizard for AEOZdash.

The wizard walks a new user through the configuration EOS needs before it can predict and
optimize. Every step explains a small group of settings, gives an example, reports what is
still missing and shows the configuration cards of exactly these settings - the same cards as
on the Config page.

The steps are data: add a ``WizardStep`` to ``WIZARD_STEPS`` to add a step.

The wizard keeps no state of its own. The current step travels with the requests
(``wizard_step``). Whether a step is done is checked by the AEOZ application
(``GET /v1/config/readiness``, see ``aeoz.config.readiness``); the wizard only shows
the result. The configuration is read and written through the AEOZ application only.

The configuration cards send their updates to ``/aeozdash/configuration``. The wizard content
is wrapped in an element that names the current step (``data-aeozdash-wizard-step``); the
AEOZdash script adds it as ``wizard_step`` to all requests from within, which makes that route
answer with the wizard instead of the Config page.
"""

import json
from dataclasses import dataclass
from typing import Any, Optional

import requests
from fasthtml.common import A, Button, Div, Form, Input, Label, Option, Select
from monsterui.franken import (
    H3,
    Card,
    DivHStacked,
    DivLAligned,
    P,
    UkIcon,
)

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.markdown import Markdown
from aeoz.applications.aeozdash.components.widgets import (
    Badge,
    ConfigButton,
    Error,
    Success,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.geocoding import (
    Location,
    LocationServiceError,
    search_locations,
)
from aeoz.applications.aeozdash.pages.configuration import (
    config_card,
    config_entry_change,
    config_update,
    create_config_details,
    get_config,
)
from aeoz.applications.aeozdash.translation import N_, display_language, tr
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.config import ConfigEOS
from aeoz.config.readiness import (
    PLANE_REQUIREMENTS,
    PV_PLANES,
    ConfigReadiness,
    ReadinessItem,
)
from aeoz.utils.location import coordinates

WIZARD_PATH = "/aeozdash/wizard"


# ---------------------------------------------------------------------------
# Step definition
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WizardChoice:
    """Configuration values a step shows depending on the value of another one.

    Typically the settings of the selected provider.

    Attributes:
        name: Dotted name of the configuration value that decides, e.g. ``load.provider``.
            Its value may also be a list of values.
        config_names: Dotted names of the configuration values to show, by value of ``name``.
            Values that need no further settings are left out.
    """

    name: str
    config_names: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class WizardStep:
    """A step of the setup wizard.

    Attributes:
        id: Identifier of the step, used in requests.
        title: Title of the step.
        intro: Explanation of the step (Markdown).
        example: Example for the settings of the step (Markdown).
        config_names: Dotted names of the configuration values to show.
        choices: Further configuration values to show depending on the value of another one.
            They are shown right after the configuration value that decides.
        checked: Whether EOS reports what is still to do in this step. The AEOZ application checks the
            configuration (``GET /v1/config/readiness``); its area of the same id is the step's.
    """

    id: str
    title: str
    intro: str
    example: str = ""
    config_names: tuple[str, ...] = ()
    choices: tuple[WizardChoice, ...] = ()
    checked: bool = False


def config_value(config_details: dict[str, dict], name: str, default: Any = None) -> Any:
    """Return the current value of a configuration value.

    Args:
        config_details: Configuration details, as created by ``create_config_details``.
        name: Dotted name of the configuration value.
        default: Value to return if the configuration value is unknown.
    """
    try:
        return json.loads(config_details[name]["value"])
    except (KeyError, TypeError, ValueError):
        return default


def step_config_names(step: WizardStep, config_details: dict[str, dict]) -> list[str]:
    """Return the names of the configuration values a step shows for this configuration."""
    names: list[str] = []
    for name in step.config_names:
        names.append(name)
        for choice in step.choices:
            if choice.name != name:
                continue
            value = config_value(config_details, name)
            for chosen in value if isinstance(value, list) else [value]:
                names.extend(choice.config_names.get(str(chosen), ()))
    # A configuration value is shown once, even if several choices name it
    return [name for name in dict.fromkeys(names) if name in config_details]


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

WIZARD_STEPS: tuple[WizardStep, ...] = (
    WizardStep(
        id="start",
        title=N_("Start"),
        intro=N_("""
This assistant takes you through the settings the EOS needs before it can predict and optimize.

Each step explains a few settings, gives an example and shows the configuration cards of
these settings. The cards are the same as on the **Config** page:

- Click a card to open it. It shows the description, the type and the default of the setting.
- Type the new value into the **update** field and press Enter, or choose a value and press
  **Set**. The AEOZ application checks the value; if it rejects it, the card shows why.
- The AEOZ application uses a new value right away. By default it also saves it to the
  configuration file within a minute, so it survives a restart. If you switched the automatic
  saving off, save the configuration in the last step.

Above the explanation you see all steps. A check mark means the EOS has what it needs from that
step, a warning sign means something is left to do. You can leave the assistant at any time
and come back later: it reads the state from the EOS configuration.

If the EOS is already configured, save a copy of the configuration on the **Admin** page before
you change it.
"""),
    ),
    WizardStep(
        id="location",
        title=N_("Location"),
        intro=N_("""
The EOS needs to know where your home is. The weather forecast and the PV forecast are made for
this location, and the EOS looks up your **time zone** from it. All times in the predictions and
in the plan are local times of this time zone.

- `general.latitude` - decimal degrees, north is positive.
- `general.longitude` - decimal degrees, east is positive.
- `general.timezone_override` - only needed if the time zone the EOS looks up is not the one you
  want. Leave it at `null` otherwise.
"""),
        example=N_("""
A house in Munich: latitude `48.137`, longitude `11.575`. The EOS looks up the time zone
`Europe/Berlin`. Three decimal places are precise enough (about 100 m).

To set the time zone yourself use an IANA name such as `Europe/Vienna`.
"""),
        config_names=("general.latitude", "general.longitude", "general.timezone_override"),
        checked=True,
    ),
    WizardStep(
        id="horizon",
        title=N_("Horizons and energy management"),
        intro=N_("""
Two horizons decide how far the EOS looks ahead, and the energy management decides whether and
how often the EOS works on its own.

- `prediction.hours` - how many hours into the future the EOS predicts PV yield, load and prices.
- `optimization.<algorithm>.horizon_hours` - how many hours the plan covers. The predictions
  must cover at least this horizon, otherwise the optimization fails.
- `ems.mode` - what the energy management does in each run: `DISABLED` nothing,
  `PREDICTION` updates the predictions, `OPTIMIZATION` updates the predictions and
  calculates a new plan. Outside of Home Assistant the default is `DISABLED`, so EOS stays
  idle until you change it.
- `ems.interval` - seconds between two energy management runs.
"""),
        example=N_("""
A common setup: `prediction.hours` = `48`, `horizon_hours` = `24`, `ems.mode` =
`OPTIMIZATION` and `ems.interval` = `300`. EOS then predicts two days ahead and calculates
a plan for the next 24 hours every five minutes.

Use `PREDICTION` while you are still setting up the forecasts and want to look at them on the
**Prediction** page before EOS optimizes.
"""),
        config_names=(
            "prediction.hours",
            "optimization.algorithm",
            "ems.mode",
            "ems.interval",
        ),
        choices=(
            WizardChoice(
                "optimization.algorithm",
                {
                    "GENETIC": ("optimization.genetic.horizon_hours",),
                    "GENETIC0": ("optimization.genetic0.horizon_hours",),
                    "OHMRAKEL42": ("optimization.ohmrakel42.horizon_hours",),
                },
            ),
        ),
        checked=True,
    ),
    WizardStep(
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
    ),
    WizardStep(
        id="weather",
        title=N_("Weather"),
        intro=N_("""
The weather forecast gives the EOS the outside temperature, the irradiance and the cloud cover
at your location. You see it on the **Prediction** page, and `PVForecastPVLib` calculates
the PV forecast from it.

Select the service with `weather.provider`: `BrightSky`, `ClearOutside` or `OpenMeteo`
retrieve the forecast for your location, `WeatherImport` takes a forecast you provide.
"""),
        example=N_("""
To use Open-Meteo, select `OpenMeteo` from the list and press **Set**. It uses the
location from the **Location** step.
"""),
        config_names=("weather.provider",),
        choices=(
            WizardChoice(
                "weather.provider",
                {
                    "WeatherImport": (
                        "weather.weatherimport.import_file_path",
                        "weather.weatherimport.import_json",
                    ),
                },
            ),
        ),
        checked=True,
    ),
    WizardStep(
        id="prices",
        title=N_("Prices and fees"),
        intro=N_("""
The EOS optimizes costs, so it needs to know what electricity from the grid costs and what you
get for the energy you feed in. Three predictions work together:

- `elecprice.provider` - the electricity price. The market price providers
  (`ElecPriceAkkudoktor`, `ElecPriceEnergyCharts`, `ElecPriceResidualLoad`,
  `ElecPriceSMARD`) deliver the raw market price **without** fees. `ElecPriceTibber`
  delivers your Tibber price, which already includes taxes and grid fees.
  `ElecPriceResidualLoad` is for the bidding zone `DE-LU`: day-ahead prices from SMARD and
  Energy-Charts, plus a residual-load model for the days after the published ones (D+2 to D+5).
  `ElecPriceFixed` uses prices you set for time windows of the day.
- `elecfee.provider` - what is added to the raw price. With `ElecFeeFixed` you set a fee per
  kWh (grid fee, levies, the margin of your supplier) and a surcharge in percent (VAT). The
  price EOS uses is `(raw price + fee per kWh) * (100 + percent) / 100`.
- `feedintariff.provider` - what you get per kWh fed into the grid. `FeedInTariffFixed` uses
  the tariff you set; the other providers use market prices, for direct marketing.

Prices and fees are amounts of your currency per kWh, e.g. `0.30` for 30 ct/kWh.
"""),
        example=N_("""
A dynamic tariff in Germany: `elecprice.provider` = `ElecPriceEnergyCharts` with bidding zone
`DE-LU`, `elecfee.provider` = `ElecFeeFixed` with `consumption_amt_kwh` = `0.15` (all fees
per kWh without VAT) and `consumption_percent_amt` = `19` (VAT), each in one time window
that covers the whole day.

A fixed tariff of 32 ct/kWh including everything: `elecprice.provider` = `ElecPriceFixed`
with one time window of `0.32`, and no `elecfee.provider`.

A fixed feed-in tariff of 7.86 ct/kWh: `feedintariff.provider` = `FeedInTariffFixed` with one
time window of `0.0786`.
"""),
        config_names=("elecprice.provider", "elecfee.provider", "feedintariff.provider"),
        choices=(
            WizardChoice(
                "elecprice.provider",
                {
                    "ElecPriceEnergyCharts": ("elecprice.energycharts.bidding_zone",),
                    "ElecPriceFixed": (
                        "elecprice.elecpricefixed.elecprice_marketprice_amt_kwh.windows",
                    ),
                    "ElecPriceImport": (
                        "elecprice.elecpriceimport.import_file_path",
                        "elecprice.elecpriceimport.import_json",
                    ),
                    "ElecPriceSMARD": ("elecprice.smard.region", "elecprice.smard.filter_id"),
                    "ElecPriceTibber": (
                        "elecprice.tibber.access_token",
                        "elecprice.tibber.home_id",
                    ),
                },
            ),
            WizardChoice(
                "elecfee.provider",
                {
                    "ElecFeeFixed": (
                        "elecfee.elecfeefixed.consumption_amt_kwh.windows",
                        "elecfee.elecfeefixed.consumption_percent_amt.windows",
                        "elecfee.elecfeefixed.feedin_amt_kwh.windows",
                        "elecfee.elecfeefixed.feedin_percent_amt.windows",
                    ),
                    "ElecFeeImport": (
                        "elecfee.elecfeeimport.import_file_path",
                        "elecfee.elecfeeimport.import_json",
                    ),
                },
            ),
            WizardChoice(
                "feedintariff.provider",
                {
                    "FeedInTariffDvhubOnline": ("feedintariff.dvhubonline.zone",),
                    "FeedInTariffEnergyCharts": ("feedintariff.energycharts.bidding_zone",),
                    "FeedInTariffFixed": (
                        "feedintariff.feedintarifffixed.feed_in_tariff_amt_kwh.windows",
                    ),
                    "FeedInTariffImport": (
                        "feedintariff.feedintariffimport.import_file_path",
                        "feedintariff.feedintariffimport.import_json",
                    ),
                    # Shares the access token of the electricity price
                    "FeedInTariffTibber": (
                        "elecprice.tibber.access_token",
                        "elecprice.tibber.home_id",
                    ),
                },
            ),
        ),
        checked=True,
    ),
    WizardStep(
        id="load",
        title=N_("Load"),
        intro=N_("""
The EOS needs a forecast of the electricity your household consumes. Select it with
`load.provider`:

- `LoadAkkudoktor` - a generic load profile, scaled to your yearly consumption.
- `LoadAkkudoktorAdjusted` - the same profile, refined with your measured consumption. It
  needs load measurements, see the **Measurements** step.
- `LoadVrm` - the forecast of the Victron Remote Management (VRM) portal.
- `LoadImport` - a forecast you provide as a file or as JSON.
"""),
        example=N_("""
A household that consumes 4500 kWh per year: `load.provider` = `LoadAkkudoktor` and
`load.loadakkudoktor.loadakkudoktor_year_energy_kwh` = `4500`. You find the yearly
consumption on your electricity bill.
"""),
        config_names=("load.provider",),
        choices=(
            WizardChoice(
                "load.provider",
                {
                    "LoadAkkudoktor": ("load.loadakkudoktor.loadakkudoktor_year_energy_kwh",),
                    "LoadAkkudoktorAdjusted": (
                        "load.loadakkudoktor.loadakkudoktor_year_energy_kwh",
                    ),
                    "LoadVrm": ("load.vrm.site_id", "load.vrm.token"),
                    "LoadImport": (
                        "load.loadimport.import_file_path",
                        "load.loadimport.import_json",
                    ),
                },
            ),
        ),
        checked=True,
    ),
    WizardStep(
        id="devices",
        title=N_("Devices"),
        intro=N_("""
Tell the EOS which devices it plans for. Each kind of device has its own card; open it to add a
device or to change one.

- `devices.batteries` - stationary batteries.
- `devices.inverters` - inverters that connect PV and battery to the house.
- `devices.electric_vehicles` - the batteries of electric vehicles.
- `devices.home_appliances` - appliances the EOS may shift in time, e.g. a dishwasher.

Every device has a `device_id`. Choose a short name and keep it: EOS names the measurements
of the device after it, e.g. `battery1-soc-factor` for the state of charge of `battery1`.

Batteries, electric vehicles and inverters take their technical data from a **profile**:
`battery_profile` defaults to `generic-lfp` for home batteries and `generic-ev` for electric
vehicles including the on-board charger. The default `inverter_profile` is `generic-hybrid`.
Its 13 W standby estimate can be set to zero in a copy of the profile if the load
forecast already includes it.
A profile holds the efficiency curves and the power limits of a model; the **Profiles** page
shows and edits them. Whatever differs for your unit goes into `profile_adjustment`. The
packaged profiles are generic and know no size, so set it there:

- battery and electric vehicle: `profile_adjustment.nominal_capacity_wh` - capacity in Wh,
  and optionally `profile_adjustment.max_charge_power_w` /
  `profile_adjustment.max_discharge_power_w` - the limits of your installation in W.
- inverter: `profile_adjustment.nominal_power_w` - nominal AC power in W.

Also important for a battery: `min_soc_percentage` and `max_soc_percentage` - the range of
the state of charge EOS may use.
"""),
        example=N_("""
**Battery** - a 10 kWh battery that charges with up to 5 kW and shall never go below 10 %:
add a battery with `device_id` = `battery1`, in `profile_adjustment`
`nominal_capacity_wh` = `10000` and `max_charge_power_w` = `5000`, and
`min_soc_percentage` = `10`, `max_soc_percentage` = `100`.

**Inverter** - a 10 kW inverter the battery is connected to: add an inverter with
`device_id` = `inverter1`, `profile_adjustment.nominal_power_w` = `10000` and
`battery_id` = `battery1`.

**Electric vehicle** - a car with a 60 kWh battery at an 11 kW wallbox that shall be charged
to 80 % by 7 o'clock in the morning: add an electric vehicle with `device_id` = `ev1`, in
`profile_adjustment` `nominal_capacity_wh` = `60000` and `max_charge_power_w` = `11000`, and
`min_soc_percentage` = `80` (for
an electric vehicle this is the state of charge to reach) and
`min_soc_deadline_datetime` = `2026-07-16T07:00:00` (the departure).

**Home appliance** - a dishwasher that needs 1.5 kWh in a run of 3 hours and may run once
between 10:00 and 16:00: add a home appliance with `device_id` = `dishwasher`,
`consumption_wh` = `1500`, `duration_h` = `3` and
`time_windows` = `{"windows": [{"start_time": "10:00", "duration": "6 hours"}]}`.
"""),
        config_names=(
            "devices.batteries",
            "devices.inverters",
            "devices.electric_vehicles",
            "devices.home_appliances",
        ),
        checked=True,
    ),
    WizardStep(
        id="measurements",
        title=N_("Measurements"),
        intro=N_("""
To plan a battery or an electric vehicle the EOS must know its **current state of charge**. The
measurement is named `<device_id>-soc-factor` and is a factor from `0.0` (empty) to `1.0`
(full) - not a percentage. It must be fresh: the GENETIC and OHMRAKEL42 optimizations do not
use a state of charge older than `optimization.<algorithm>.measurement_max_age_seconds` and
then assume an **empty** battery (0 %).

There are two ways to get measurements into the EOS:

- An adapter, selected with `adapter.provider`. With `HomeAssistant` EOS reads the
  measurements from Home Assistant entities before each energy management run and writes
  its instructions back to Home Assistant - this needs the AEOZ application to run as a Home
  Assistant add-on, the next step explains it. With `NodeRED` EOS sends its instructions to a
  Node-RED flow; the measurements still have to come from your flow.
- Your own system sends each value to the AEOZ application with `PUT /v1/measurement/value`.

Energy meter readings are optional. They are meter readings in kWh that only count up, not
the current power. With `LoadAkkudoktorAdjusted` the EOS uses the load meter readings to adapt
the load forecast to your household; list their measurement keys in
`measurement.load_emr_keys`. The Home Assistant adapter does this on its own for the
entities it reads; the readings of a device controller are picked in
`adapter.control.load_emr_data_keys`.
"""),
        example=N_("""
Your own system, e.g. a Node-RED flow or a script, at least every five minutes:
`PUT /v1/measurement/value?datetime=2026-01-31T12:00:00&key=battery1-soc-factor&value=0.55`

Home Assistant: select `HomeAssistant` in `adapter.provider` and continue with the next
step.
"""),
        config_names=(
            "adapter.provider",
            "measurement.load_emr_keys",
            "optimization.algorithm",
        ),
        choices=(
            WizardChoice(
                "optimization.algorithm",
                {
                    "GENETIC": ("optimization.genetic.measurement_max_age_seconds",),
                    "OHMRAKEL42": ("optimization.ohmrakel42.measurement_max_age_seconds",),
                },
            ),
            WizardChoice(
                "adapter.provider",
                {
                    "NodeRED": ("adapter.nodered.host", "adapter.nodered.port"),
                },
            ),
        ),
        checked=True,
    ),
    WizardStep(
        id="homeassistant",
        title=N_("Home Assistant"),
        intro=N_("""
Skip this step if you do not use Home Assistant.

**As a Home Assistant add-on** the AEOZ application talks to Home Assistant through the API of
the add-on system, with the access Home Assistant grants the add-on: leave `base_url` and `token`
empty. **If the AEOZ application runs somewhere else**, e.g. next to Home Assistant Container, set
`base_url` to the address of Home Assistant, e.g. `http://homeassistant.local:8123`, and `token` to
a long-lived access token (Home Assistant: *Profile → Security → Long-lived access tokens*).
Instead of the configuration file, the token can also come from the environment variable
`AEOZ_ADAPTER__HOMEASSISTANT__TOKEN`.

Select `HomeAssistant` in `adapter.provider` (step **Measurements**). Before each energy
management run the EOS then **reads** from Home Assistant:

- `device_measurement_entity_ids` - the current state of your devices, above all the state
  of charge: map `<device_id>-soc-factor` to an entity whose state is a factor from `0.0` to
  `1.0`. Without it EOS plans with an empty battery.
- `load_emr_entity_ids`, `pv_production_emr_entity_ids`, `grid_import_emr_entity_ids`,
  `grid_export_emr_entity_ids` - optional energy meter readings in **kWh** that only count
  up (`state_class: total_increasing`), not power sensors in W. EOS uses the entity IDs as
  measurement keys and adds them to `measurement.*_emr_keys` on its own.
- `config_entity_ids` - optional: configuration values taken from entities, e.g. a battery
  capacity an integration reports. The key is the path of the setting with `/`, and devices
  are addressed by their `device_id`:
  `devices/batteries/battery1/profile_adjustment/nominal_capacity_wh`.

After each run the EOS **writes** to Home Assistant:

- `device_instruction_entity_ids` - one entity per device, named `sensor.eos_<device_id>`,
  e.g. `sensor.eos_battery1`. The state is the operation mode EOS wants right now in lower
  case, e.g. `self_consumption`, `forced_charge` or `idle`; the attribute
  `operation_mode_factor` says how much, from `0.0` to `1.0`.
- `solution_entity_ids` - optional values of the current plan for dashboards and debugging,
  named `sensor.eos_<solution key>`, e.g. `sensor.eos_battery1_soc_factor`.

EOS only writes the entities you list. The **Config** page shows read-only lists to pick
from: `adapter.homeassistant.homeassistant_entity_ids` has the entities of Home Assistant,
`adapter.homeassistant.eos_device_instruction_entity_ids` and
`adapter.homeassistant.eos_solution_entity_ids` have the names EOS can write. The
instruction names appear after the first optimization.

**EOS does not switch anything itself.** Write an automation in Home Assistant that reacts to
`sensor.eos_<device_id>` and controls your inverter, wallbox or appliance. The entities EOS
writes have no unique ID: to use them in dashboards or the history, wrap them in template
sensors.
"""),
        example=N_("""
A battery `battery1` whose integration reports the state of charge in percent as
`sensor.battery_soc`. Create a template sensor in Home Assistant that converts it:

```yaml
template:
  - sensor:
      - name: "Battery1 SoC Factor"
        unique_id: "battery1_soc_factor"
        availability: "{{ states('sensor.battery_soc') | is_number and 0 <= (states('sensor.battery_soc') | float(-1)) <= 100 }}"
        state: "{{ (states('sensor.battery_soc') | float / 100) | round(3) }}"
```

The template sensor becomes unavailable if the reading is missing or outside the 0% to 100% range.
EOS skips the measurement and reports `battery_soc_missing` if it has no other valid SoC.

In EOS set:

- `device_measurement_entity_ids` = `{"battery1-soc-factor": "sensor.battery1_soc_factor"}`
- `load_emr_entity_ids` = `["sensor.house_consumption_total_kwh"]`
- `device_instruction_entity_ids` = `["sensor.eos_battery1"]`

Then let Home Assistant follow the instruction. The state is the operation mode, the attribute
`operation_mode_factor` is the share of the highest power EOS plans the battery with:

- `self_consumption` - the battery supplies the house with at most the factor of its power.
- `forced_charge` - charge from the grid with the factor of the charging power.
- `grid_support_export` - feed the battery into the grid with the factor of its power.
- `non_export` - charge from PV, but do **not** discharge.
- `idle` - neither charge nor discharge.

An automation must handle every mode: a battery that discharges while EOS asks for `idle` or
`non_export` is empty when EOS has planned to use it. Replace the actions with the ones of your
inverter integration, and `5000` with this power in W. It is the power of your battery in EOS. If
EOS gets the battery temperature, the power is lower in cold and heat: `5000` is then too much.

```yaml
automation:
  - alias: "EOS battery1 instruction"
    triggers:
      - trigger: state
        entity_id: sensor.eos_battery1
    actions:
      - choose:
          - conditions: "{{ trigger.to_state.state == 'forced_charge' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_grid_charge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Charge from grid"
          - conditions: "{{ trigger.to_state.state == 'self_consumption' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_discharge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Self consumption"
          - conditions: "{{ trigger.to_state.state == 'grid_support_export' }}"
            sequence:
              - action: number.set_value
                target:
                  entity_id: number.inverter_discharge_power
                data:
                  value: "{{ 5000 * trigger.to_state.attributes.operation_mode_factor }}"
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Feed into grid"
          - conditions: "{{ trigger.to_state.state == 'non_export' }}"
            sequence:
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Charge from PV only"
          - conditions: "{{ trigger.to_state.state == 'idle' }}"
            sequence:
              - action: select.select_option
                target:
                  entity_id: select.inverter_battery_mode
                data:
                  option: "Stop"
        default:
          # The entity is unavailable or has a mode that you have not set up
          - action: persistent_notification.create
            data:
              title: "EOS battery1"
              message: "No action for the state {{ trigger.to_state.state }}"
```

This is only the basis of a control: also decide what your inverter shall do when EOS does not
send new instructions, e.g. because it is stopped.
"""),
        config_names=(
            "adapter.homeassistant.base_url",
            "adapter.homeassistant.token",
            "adapter.homeassistant.device_measurement_entity_ids",
            "adapter.homeassistant.load_emr_entity_ids",
            "adapter.homeassistant.pv_production_emr_entity_ids",
            "adapter.homeassistant.grid_import_emr_entity_ids",
            "adapter.homeassistant.grid_export_emr_entity_ids",
            "adapter.homeassistant.config_entity_ids",
            "adapter.homeassistant.device_instruction_entity_ids",
            "adapter.homeassistant.solution_entity_ids",
        ),
        checked=True,
    ),
    WizardStep(
        id="finish",
        title=N_("Finish"),
        intro=N_("""
Below is what the steps of this assistant found. Go back to a step to complete it.

The AEOZ application saves changes of the configuration to the configuration file on its own if
`general.config_save_mode` is `AUTOMATIC`, which is the default. With `MANUAL` your settings
are lost when the AEOZ application restarts unless you save them. **Save configuration** writes the
configuration file right now in both modes.

All other settings of the EOS are on the **Config** page.

Then look at the **Prediction** page to check the forecasts and at the **Plan** page for the
result of the optimization.
"""),
        config_names=("general.config_save_mode",),
    ),
)


def wizard_step(step_id: Optional[str]) -> WizardStep:
    """Return the step with the given id, or the first step if there is no such step."""
    for step in WIZARD_STEPS:
        if step.id == step_id:
            return step
    return WIZARD_STEPS[0]


def translated_messages(messages: list[str], items: list[ReadinessItem]) -> list[str]:
    """Show the sentences of the readiness check in the display language.

    Args:
        messages: The English sentences.
        items: The same sentences with their templates and values; if they do not match the
            sentences, the English sentences are shown.

    Returns:
        The sentences, translated where the catalogue has the template.
    """
    if [item.text for item in items] != messages:
        return messages
    return [tr(item.template, **item.values) for item in items]


def step_todo(step: WizardStep, readiness: Optional[ConfigReadiness]) -> list[str]:
    """Return what is still to do in a step, as the AEOZ application reports it.

    Args:
        step: The step.
        readiness: The readiness the AEOZ application reports, or None if it is unknown.
    """
    if not step.checked or readiness is None:
        return []
    return translated_messages(
        readiness.areas.get(step.id, []), readiness.area_items.get(step.id, [])
    )


def step_hints(step: WizardStep, readiness: Optional[ConfigReadiness]) -> list[str]:
    """Return the advice for optional settings of a step, as the AEOZ application reports it.

    Args:
        step: The step.
        readiness: The readiness the AEOZ application reports, or None if it is unknown.
    """
    if not step.checked or readiness is None:
        return []
    return translated_messages(
        readiness.hints.get(step.id, []), readiness.hint_items.get(step.id, [])
    )


def get_readiness(aeoz: AeozClient) -> Optional[ConfigReadiness]:
    """Read from the AEOZ application what is still to do, by area.

    Returns:
        The readiness, or None if the AEOZ application does not answer.
    """
    try:
        return aeoz.config_readiness()
    except AeozClientError:
        return None


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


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


def set_peakpower_from_modules(aeoz: AeozClient, data: dict, view: VisitorView) -> Any:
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
    index = str(data.get("plane"))
    try:
        shown = json.loads(data["shown"])[int(index)]
    except (IndexError, KeyError, TypeError, ValueError):
        return Error(tr("Select a plane."))
    # The AEOZ application adds planes up to an index that does not exist, so the plane has to
    # be the one shown.
    config_entry_change(
        aeoz,
        {
            "key": PV_PLANES,
            "action": "change_entry",
            "entry_key": index,
            "entry": json.dumps(shown),
            "change": json.dumps({"peakpower": peakpower}),
        },
        view,
    )
    error = view.config_update_latest[PV_PLANES]["error"]
    if error:
        return Error(str(error))
    key = f"{PV_PLANES}.{index}.peakpower"
    # The card of the value would still show the error of an earlier change
    view.config_update_latest.pop(key, None)
    return Success(tr("Set {key} to {value} kW.", key=key, value=peakpower))


def save_config(aeoz: AeozClient) -> Any:
    """Let the AEOZ application save the configuration to its configuration file.

    Returns:
        A success or an error message.
    """
    try:
        config_file_path = aeoz.save_config_file()
    except AeozClientError as e:
        return Error(
            tr("Can not save the configuration on '{host}': {error}", host=aeoz.host, error=e)
        )
    return Success(
        tr(
            "Saved the configuration to '{path}' on '{host}'.",
            path=config_file_path,
            host=aeoz.host,
        )
    )


def location_search(aeoz: AeozClient, data: dict) -> tuple[list[Location], Any]:
    """Search places at Open-Meteo, or apply a place found, as the request asks.

    A search changes nothing. Applying a place sets both coordinates in one change of the
    configuration of the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.
        data: Request data: ``action`` ``search_location`` with ``location_query``, or
            ``apply_location`` with ``latitude`` and ``longitude``.

    Returns:
        The places found, and a message to show or None.
    """
    action = data.get("action")
    if action == "search_location":
        try:
            locations = search_locations(str(data.get("location_query", "")), display_language())
        except ValueError:
            return [], Error(
                tr("Enter a place or postal code with 2 to 120 characters, or try again.")
            )
        except (LocationServiceError, requests.RequestException):
            return [], Error(
                tr("Location search is unavailable. Try again or enter coordinates manually.")
            )
        if not locations:
            return [], P(tr("No places found. Try another search or enter coordinates manually."))
        return locations, None
    if action == "apply_location":
        try:
            lat, lon = coordinates(data.get("latitude"), data.get("longitude"))
            aeoz.update_config({"general": {"latitude": lat, "longitude": lon}})
        except (ValueError, TypeError, OverflowError, AeozClientError):
            return [], Error(
                tr(
                    "Could not confirm the location update. "
                    "Check the displayed coordinates before trying again."
                )
            )
        return [], Success(tr("Location applied. You can adjust the coordinates below."))
    return [], None


# ---------------------------------------------------------------------------
# Visual representation
# ---------------------------------------------------------------------------


def _external_link(text: str, href: str) -> Any:
    return A(text, href=href, target="_blank", rel="noopener noreferrer")


def _apply_location_button(latitude: float, longitude: float) -> Any:
    """Button that applies a pair of coordinates from either source by the same action."""
    return ConfigButton(
        tr("Use this location"),
        hx_post=request_url_for(WIZARD_PATH),
        hx_target="#page-content",
        hx_swap="innerHTML",
        hx_vals=json.dumps(
            {"action": "apply_location", "latitude": latitude, "longitude": longitude}
        ),
    )


def homeassistant_location_preview(aeoz: AeozClient) -> Div:
    """Preview of the home coordinates Home Assistant knows, to apply or dismiss.

    The AEOZ application reads them from Home Assistant; nothing changes until the visitor
    applies them. Only the preview is replaced, so unfinished entries of the form stay.

    Args:
        aeoz: Client of the AEOZ application.

    Returns:
        Div: The coordinates with the buttons to apply or dismiss them, or why there are none.
    """
    try:
        location = aeoz.homeassistant_location()
        if not isinstance(location, dict):
            raise ValueError("Invalid location")
        lat, lon = coordinates(location.get("latitude"), location.get("longitude"))
    except AeozClientError as e:
        if e.status_code == 503:
            return Div(
                Error(tr("Set up access in the Home Assistant step or enter coordinates manually."))
            )
        return Div(Error(_homeassistant_location_error()))
    except (ValueError, TypeError, OverflowError):
        return Div(Error(_homeassistant_location_error()))

    return Div(
        P(tr("Latitude"), f" {lat}° · ", tr("Longitude"), f" {lon}°"),
        Div(
            _apply_location_button(lat, lon),
            Button(
                tr("Dismiss"),
                type="button",
                cls="px-4 py-2 rounded border",
                hx_post=request_url_for(WIZARD_PATH),
                hx_target="#wizard-ha-preview",
                hx_vals=json.dumps({"action": "dismiss_homeassistant_location"}),
            ),
            cls="flex flex-wrap gap-2",
        ),
        cls="space-y-2 mt-2",
    )


def _homeassistant_location_error() -> str:
    """Message for a Home Assistant location that could not be read."""
    return tr(
        "Could not read the Home Assistant location. Try again or enter coordinates manually."
    )


def LocationSearch(locations: list[Location], status: Any, query: str = "") -> Card:
    """Card of the place search, with the places found to apply.

    Args:
        locations: The places found.
        status: Message of the last search or apply, or None.
        query: The search term to show.

    Returns:
        Card: The place search.
    """
    return Card(
        P(tr("Search for a town or postal code. The search term is sent to Open-Meteo.")),
        Form(
            Label(tr("Town or postal code"), fr="wizard-location-query"),
            Input(
                id="wizard-location-query",
                name="location_query",
                value=query,
                minlength="2",
                maxlength="120",
                required=True,
            ),
            Input(type="hidden", name="action", value="search_location"),
            Button(tr("Search"), type="submit", cls="px-4 py-2 rounded border"),
            # FastHTML can drop multipart fields when Ingress forwards a request without a length.
            enctype="application/x-www-form-urlencoded",
            hx_post=request_url_for(WIZARD_PATH),
            hx_target="#page-content",
            hx_swap="innerHTML",
        ),
        status,
        *[
            Div(
                P(f"{place['name']} ({place['latitude']:.4f}, {place['longitude']:.4f})"),
                _apply_location_button(place["latitude"], place["longitude"]),
            )
            for place in locations
        ],
        P(
            tr("Location data: GeoNames via Open-Meteo (CC BY 4.0)."),
            " ",
            _external_link("Open-Meteo", "https://open-meteo.com/"),
            " · ",
            _external_link("GeoNames", "https://www.geonames.org/"),
            " · ",
            _external_link("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
        ),
        Div(
            Button(
                tr("Preview location from Home Assistant"),
                type="button",
                cls="px-4 py-2 rounded border",
                hx_post=request_url_for(WIZARD_PATH),
                hx_target="#wizard-ha-preview",
                hx_disabled_elt="this",
                hx_vals=json.dumps({"action": "preview_homeassistant_location"}),
            ),
            Div(id="wizard-ha-preview", aria_live="polite"),
            cls="border-t pt-4 mt-4",
        ),
        header=H3(tr("Find location")),
    )


def _step_button(label: Any, step: WizardStep, **kwargs: Any) -> Any:
    """Button that opens a step."""
    return ConfigButton(
        label,
        hx_get=request_url_for(WIZARD_PATH),
        hx_target="#page-content",
        hx_swap="innerHTML",
        hx_vals=json.dumps({"wizard_step": step.id}),
        **kwargs,
    )


def _todo_list(step: WizardStep, readiness: Optional[ConfigReadiness]) -> Any:
    """What is still to do in a step, that nothing is left to do, or that it is unknown.

    Hints for optional settings follow; they do not make the step undone.
    """
    if readiness is None:
        return Error(tr("Can not read from EOS what is still to do."))
    todo = step_todo(step, readiness)
    items: list[Any] = [
        DivLAligned(UkIcon("triangle-alert", cls="shrink-0"), P(item)) for item in todo
    ]
    if not todo:
        items.append(DivLAligned(UkIcon("circle-check"), P(tr("Nothing left to do in this step."))))
    items += [
        DivLAligned(UkIcon("info", cls="shrink-0"), P(item)) for item in step_hints(step, readiness)
    ]
    return Div(*items, cls="space-y-2")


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
            Input(value="peakpower_from_modules", type="hidden", name="action"),
            Input(value=json.dumps(planes), type="hidden", name="shown"),
            DivHStacked(
                Select(
                    *options,
                    name="plane",
                    id="wizard-peakpower-plane",
                    cls="border rounded px-3 py-2",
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
            hx_post=request_url_for(WIZARD_PATH),
            hx_target="#page-content",
            hx_swap="innerHTML",
        ),
        status,
        header=H3(tr("Peak power from modules")),
        cls="space-y-2",
    )


def WizardSteps(current: WizardStep, readiness: Optional[ConfigReadiness]) -> Card:
    """Overview of all steps with their state and the navigation between the steps."""
    index = WIZARD_STEPS.index(current)
    badges = []
    for number, step in enumerate(WIZARD_STEPS):
        if not step.checked or readiness is None:
            icon = "circle"
        elif step_todo(step, readiness):
            icon = "triangle-alert"
        else:
            icon = "circle-check"
        badges.append(
            Div(
                Badge(
                    icon,
                    f"{number + 1}. {tr(step.title)}",
                    "accent" if step is current else "muted",
                ),
                hx_get=request_url_for(WIZARD_PATH),
                hx_target="#page-content",
                hx_swap="innerHTML",
                hx_vals=json.dumps({"wizard_step": step.id}),
                id=f"wizard-step-{step.id}",
                cls="cursor-pointer",
            )
        )
    return Card(
        Div(*badges, cls="flex flex-wrap gap-2"),
        DivHStacked(
            _step_button(tr("Back"), WIZARD_STEPS[index - 1], id="wizard-back")
            if index > 0
            else None,
            _step_button(tr("Next"), WIZARD_STEPS[index + 1], id="wizard-next")
            if index + 1 < len(WIZARD_STEPS)
            else None,
            cls="gap-2 mt-4",
        ),
        header=H3(
            tr(
                "Step {step} of {total}: {title}",
                step=index + 1,
                total=len(WIZARD_STEPS),
                title=tr(current.title),
            )
        ),
    )


def Wizard(
    aeoz: AeozClient,
    data: Optional[dict] = None,
    *,
    view: VisitorView,
) -> Div:
    """Create the setup wizard page.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict], optional): Request data: the step to show in ``wizard_step`` and
            optionally an ``action`` (``update`` a configuration value, ``add_entry`` or
            ``delete_entry`` of a group, ``save_to_file``, ``peakpower_from_modules``, and in
            the location step
            ``search_location`` or ``apply_location``, see ``location_search()``, and
            ``preview_homeassistant_location`` or ``dismiss_homeassistant_location``, which
            answer only the preview, see ``homeassistant_location_preview()``).
        view (VisitorView): View state of the visitor.

    Returns:
        Div: The wizard page showing one step.
    """
    data = data or {}
    step = wizard_step(data.get("wizard_step"))

    save_status = None
    peakpower_status = None
    locations: list[Location] = []
    location_status = None
    action = data.get("action")
    # Only the preview is replaced, so a lookup cannot overwrite unfinished manual entries.
    if step.id == "location":
        if action == "preview_homeassistant_location":
            return homeassistant_location_preview(aeoz)
        if action == "dismiss_homeassistant_location":
            return Div()
    try:
        if step.id == "location":
            locations, location_status = location_search(aeoz, data)
        if action == "update":
            config_update(aeoz, data, view)
        elif action in ("add_entry", "delete_entry"):
            config_entry_change(aeoz, data, view)
        elif action == "save_to_file":
            save_status = save_config(aeoz)
        elif action == "peakpower_from_modules":
            peakpower_status = set_peakpower_from_modules(aeoz, data, view)

        # (Re-)read the configuration to show the actual state
        config = get_config(aeoz)
    except AeozClientError as e:
        # The navigation stays, so the user can go on once EOS answers again
        return Div(
            WizardSteps(step, None),
            Error(
                tr(
                    "Can not read the configuration from '{host}': {error}",
                    host=aeoz.host,
                    error=e,
                )
            ),
            hx_vals=json.dumps({"wizard_step": step.id}),
            id="wizard",
            cls="space-y-4",
        )
    config_details = create_config_details(ConfigEOS, config)
    readiness = get_readiness(aeoz)

    content: list[Any] = [
        WizardSteps(step, readiness),
        Card(Markdown(tr(step.intro))),
    ]
    if step.example:
        content.append(Card(Markdown(tr(step.example)), header=H3(tr("Example"))))
    if step.id == "location":
        content.append(
            LocationSearch(locations, location_status, str(data.get("location_query", "")))
        )

    if step.checked:
        content.append(Card(_todo_list(step, readiness), header=H3(tr("Status"))))

    for name in step_config_names(step, config_details):
        card = config_card(config_details[name], config_details, view=view)
        if card is not None:
            content.append(card)
        if name == PV_PLANES and "peakpower" in PLANE_REQUIREMENTS.get(
            config_value(config_details, "pvforecast.provider"), ("peakpower",)
        ):
            content.append(PeakpowerHelper(config_details, peakpower_status))

    if step is WIZARD_STEPS[-1]:
        summary = [
            Div(
                P(f"{WIZARD_STEPS.index(other) + 1}. {tr(other.title)}", cls="font-bold"),
                _todo_list(other, readiness),
                cls="space-y-2",
            )
            for other in WIZARD_STEPS
            if other.checked
        ]
        content.append(Card(*summary, header=H3(tr("Status")), cls="space-y-4"))
        content.append(
            Card(
                DivHStacked(
                    Div(
                        ConfigButton(
                            tr("Save configuration"),
                            hx_post=request_url_for(WIZARD_PATH),
                            hx_target="#page-content",
                            hx_swap="innerHTML",
                            hx_vals=json.dumps({"action": "save_to_file"}),
                            id="wizard-save",
                        ),
                        cls="shrink-0",
                    ),
                    save_status,
                    cls="gap-4",
                ),
            )
        )

    # All requests from within the wizard carry the current step (see AEOZDASH_SCRIPT).
    # htmx 4 does not merge the hx-vals of an ancestor with those of the requesting element.
    return Div(
        *content,
        data_aeozdash_wizard_step=step.id,
        id="wizard",
        cls="space-y-4",
    )
