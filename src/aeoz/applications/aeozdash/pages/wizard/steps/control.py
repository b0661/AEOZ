"""The Device control step of the setup wizard: the controllers of the control adapter."""

import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Optional

from aeoz.applications.aeozdash.components.action import status_of
from aeoz.applications.aeozdash.components.configcard.card import read_config
from aeoz.applications.aeozdash.components.devicediscovery import (
    ADD_ORDER,
    DeviceDiscoveryCard,
    add_device,
    cancel_discovery_job,
    clear_discovery,
    discovery_job_status,
    discovery_reports,
    search_devices,
)
from aeoz.applications.aeozdash.components.html import FT
from aeoz.applications.aeozdash.pages.wizard.step import (
    WIZARD_PATH,
    StepAction,
    WizardChoice,
    WizardContext,
    WizardStep,
)
from aeoz.applications.aeozdash.translation import N_


def configured_device_ids(context: WizardContext) -> dict[str, set[str]]:
    """Configured device ids of the lists discovery adds to, from the configuration details."""
    ids: dict[str, set[str]] = {}
    for key in ADD_ORDER:
        try:
            value = json.loads(context.config_details[key]["value"])
        except (KeyError, TypeError, ValueError):
            value = None
        ids[key] = set(value) if isinstance(value, dict) else set()
    return ids


@dataclass(frozen=True)
class DiscoveryStep(WizardStep):
    """A step with the card "Find devices" below its configuration cards."""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Search devices, cancel the search, add a device, or clear the results of a method."""
        return {
            "search_devices": lambda data: search_devices(context.aeoz, data, WIZARD_PATH),
            "cancel_discovery_job": lambda data: cancel_discovery_job(context.aeoz, data),
            "add_device": lambda data: add_device(context.aeoz, data),
            "clear_discovery": lambda data: clear_discovery(context.aeoz, data),
        }

    def partial_actions(self, context: WizardContext) -> dict[str, Callable[[dict], FT]]:
        """The state of the discovery job, which polls itself while the job runs, and the results."""
        return {
            "discovery_job_status": lambda data: discovery_job_status(
                context.aeoz, data, WIZARD_PATH
            ),
            # Partial actions come before the wizard reads the configuration: read it here.
            "discovery_reports": lambda data: discovery_reports(
                context.aeoz,
                data,
                WIZARD_PATH,
                lambda: configured_device_ids(
                    replace(context, config_details=read_config(context.aeoz))
                ),
            ),
        }

    def content(self, context: WizardContext, status: Optional[FT]) -> list[FT]:
        """The card "Find devices", with the results the AEOZ application keeps."""
        posted = context.data if context.data.get("action") == "search_devices" else None
        return [
            DeviceDiscoveryCard(
                context.aeoz,
                WIZARD_PATH,
                configured_device_ids(context),
                status_of(
                    context.data,
                    status,
                    "search_devices",
                    "cancel_discovery_job",
                    "add_device",
                    "clear_discovery",
                ),
                posted,
            )
        ]


STEP = DiscoveryStep(
    id="control",
    title=N_("Device control"),
    summary=N_(
        "Connect EOS directly to local devices when you do not use a home automation system."
    ),
    intro=N_("""
The control adapter connects EOS to local devices directly, without a home automation system in
between. It runs one **device controller** per device: a controller carries out the plan on its
device, reports the readings of the device, or both. Skip this step if Home Assistant, Node-RED or
your own system talks to your devices.

Add `Control` to `adapter.provider` to use it, then add a controller in
`adapter.control.controllers` for each device, keyed by a device id of your choice. Its
`controller_type` selects the kind of device. **Find devices** below searches the network and adds
a controller for a device it finds, or one you name:

- `sma:energy-meter` - SMA Energy Meter: reports the grid power and the grid energy.
- `sma:sunny-tripower-smart-energy` - SMA Sunny Tripower Smart Energy: controls the battery along
  the plan and can curtail the PV power.
- `byd:battery-box-premium` - BYD Battery-Box Premium: reports the state of the battery, its
  towers and cells.
- `ebyte:na111-a` - Ebyte NA111-A: watches the RS485 to Ethernet Modbus gateway, whether it is
  reachable and which model and firmware it has.

Device controllers write to real devices. Check the settings of every controller before you
select the adapter; the page of each controller type in the EOS documentation (Control adapter)
explains them.

A controller publishes its readings as shared data keys `<device_id>:<key>`. They become
measurements by their entries below: the state of charge of a battery in
`adapter.control.device_measurement_data_keys`, energy meter readings in the list of their role,
e.g. `adapter.control.grid_import_emr_data_keys`.
"""),
    example=N_("""
An SMA hybrid inverter with an SMA Energy Meter:

- `adapter.control.controllers`: `meter1` with `controller_type` `sma:energy-meter` and the
  `serial` of the meter; `inverter1` with `controller_type`
  `sma:sunny-tripower-smart-energy`, its `host`, `battery_id` `battery1` and `grid_power_key`
  `meter1:grid_net_w`.
- `adapter.control.device_measurement_data_keys`: `battery1-soc-factor` →
  `inverter1:bat_soc_factor`.
- `adapter.control.grid_import_emr_data_keys`: `meter1:grid_import_kwh`;
  `adapter.control.grid_export_emr_data_keys`: `meter1:grid_export_kwh`.
"""),
    config_names=("adapter.provider",),
    choices=(
        WizardChoice(
            "adapter.provider",
            {
                "Control": (
                    "adapter.control.controllers",
                    "adapter.control.device_measurement_data_keys",
                    "adapter.control.load_emr_data_keys",
                    "adapter.control.pv_production_emr_data_keys",
                    "adapter.control.grid_import_emr_data_keys",
                    "adapter.control.grid_export_emr_data_keys",
                ),
            },
        ),
    ),
    checked=True,
)
