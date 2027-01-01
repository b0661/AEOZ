"""The Finish step of the setup wizard: what all steps found, and saving the configuration."""

from dataclasses import dataclass
from typing import Optional

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    client_error,
    status_of,
)
from aeoz.applications.aeozdash.components.html import FT, H3, Card, Div, DivHStacked, P
from aeoz.applications.aeozdash.components.widgets import ConfigButton, Success
from aeoz.applications.aeozdash.pages.wizard.step import (
    WIZARD_PATH,
    StepAction,
    WizardContext,
    WizardStep,
    todo_list,
)
from aeoz.applications.aeozdash.translation import N_, tr


def save_config(aeoz: AeozClient) -> FT:
    """Let the AEOZ application save the configuration to its configuration file.

    Returns:
        A success or an error message.
    """
    try:
        config_file_path = aeoz.save_config_file()
    except AeozClientError as e:
        return client_error(tr("Can not save the configuration on '{host}'", host=aeoz.host), e)
    return Success(
        tr(
            "Saved the configuration to '{path}' on '{host}'.",
            path=config_file_path,
            host=aeoz.host,
        )
    )


@dataclass(frozen=True)
class FinishStep(WizardStep):
    """The finish step: the status of every checked step and the button to save."""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Save the configuration to the configuration file of the AEOZ application."""
        return {"save_to_file": lambda data: save_config(context.aeoz)}

    def closing_content(self, context: WizardContext, status: Optional[FT]) -> list[FT]:
        """What every checked step found, then the button to save with its status."""
        summary = [
            Div(
                P(f"{number}. {tr(other.title)}", cls="font-bold"),
                todo_list(other, context.readiness),
                cls="space-y-2",
            )
            for number, other in enumerate(context.steps, start=1)
            if other.checked
        ]
        return [
            Card(*summary, header=H3(tr("Status")), cls="space-y-4"),
            Card(
                DivHStacked(
                    Div(
                        ConfigButton(
                            tr("Save configuration"),
                            hx_swap="innerHTML",
                            **action_attrs(WIZARD_PATH, "save_to_file"),
                            id="wizard-save",
                        ),
                        cls="shrink-0",
                    ),
                    status_of(context.data, status, "save_to_file"),
                    cls="gap-4",
                ),
            ),
        ]


STEP = FinishStep(
    id="finish",
    title=N_("Finish"),
    summary=N_(
        "Review the setup checks, save the configuration if needed, then check forecasts and the plan."
    ),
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
)
