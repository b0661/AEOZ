"""The Start step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="start",
    title=N_("Start"),
    summary=N_(
        "Use this assistant to complete the configuration EOS needs for forecasts and optimization."
    ),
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
)
