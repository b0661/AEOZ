"""The Device control step of the setup wizard: the controllers of the control adapter."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="control",
    title=N_("Device control"),
    intro=N_("""
The control adapter connects EOS to local devices directly, without a home automation system in
between. It runs one **device controller** per device: a controller carries out the plan on its
device, reports the readings of the device, or both. Skip this step if Home Assistant, Node-RED or
your own system talks to your devices.

Add `Control` to `adapter.provider` to use it, then add a controller in
`adapter.control.controllers` for each device, keyed by a device id of your choice. Its
`controller_type` selects the kind of device:

- `sma:energy-meter` - SMA Energy Meter: reports the grid power and the grid energy.
- `sma:sunny-tripower-smart-energy` - SMA Sunny Tripower Smart Energy: controls the battery along
  the plan and can curtail the PV power.
- `byd:battery-box-premium` - BYD Battery-Box Premium: reports the state of the battery, its
  towers and cells.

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
