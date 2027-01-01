"""The Measurements step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="measurements",
    title=N_("Measurements"),
    summary=N_("Provide current battery state of charge and optional energy meter readings."),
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
  Node-RED flow; the measurements still have to come from your flow. With `Control` the device
  controllers of the step **Device control** read them from your devices.
- Your own system sends each value to the AEOZ application with `PUT /v1/measurement/value`.

Energy meter readings are optional. They are meter readings in kWh that only count up, not
the current power. With `LoadAkkudoktorAdjusted` the EOS uses the load meter readings to adapt
the load forecast to your household; list their measurement keys in
`measurement.load_emr_keys`. The Home Assistant adapter does this on its own for the
entities it reads; the readings of a device controller are picked in the step **Device
control**.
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
)
