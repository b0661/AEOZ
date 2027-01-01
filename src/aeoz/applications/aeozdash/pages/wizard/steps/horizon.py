"""The Horizons and energy management step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="horizon",
    title=N_("Horizons and energy management"),
    summary=N_("Choose how far EOS predicts and plans, and how often it manages energy."),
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
)
