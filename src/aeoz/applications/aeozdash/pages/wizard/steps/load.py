"""The Load step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="load",
    title=N_("Load"),
    summary=N_("Choose how EOS forecasts your household electricity consumption."),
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
                "LoadAkkudoktorAdjusted": ("load.loadakkudoktor.loadakkudoktor_year_energy_kwh",),
                "LoadVrm": ("load.vrm.site_id", "load.vrm.token"),
                "LoadImport": (
                    "load.loadimport.import_file_path",
                    "load.loadimport.import_json",
                ),
            },
        ),
    ),
    checked=True,
)
