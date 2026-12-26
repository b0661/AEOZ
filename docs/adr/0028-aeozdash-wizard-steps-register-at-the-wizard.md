# AEOZdash wizard steps register at the wizard

The setup wizard of AEOZdash was one module of 1400 lines: the explanations of all eleven steps in
one tuple `WIZARD_STEPS`, the place search of the location step, the peak power helper of the PV
step and saving the configuration of the finish step, and one page function that dispatched every
action from every step and knew where each step's extra content goes. A new step, such as the
control adapter step to come, meant editing that tuple and the page function. The revamp of
AEOZdash ([#118](https://github.com/b0661/AEOZ/issues/118)) gives each step a module of its own.

- **The wizard is a package**, `pages/wizard/`: `page.py` builds the page and registers the steps,
  `step.py` holds the step interface, and `steps/` one module per step, which defines its step as
  `STEP`. The helpers of a step live in its module.
- **A step is a `WizardStep`**: id, title, explanation, example, the configuration values it shows
  and whether the AEOZ application checks it. A step with behaviour of its own subclasses it and
  overrides its hooks, which add nothing by default: `actions()` (its page actions besides the
  changes of configuration values; they run before the configuration is read),
  `partial_actions()` (actions that answer only a part of the page, before anything else runs),
  `content()` (after the explanation and example), `after_config_card()` (after the card of one
  value) and `closing_content()` (after the cards). The hooks get the `WizardContext` of the
  request; a hook picks its status with `status_of`.
- **Registration is explicit, with a number**: `page.py` imports the step modules and registers
  each `STEP` in the `StepRegistry` `WIZARD_STEPS` with its number (`register(40, pv.STEP)`). The
  number orders the steps, in steps of 10, the finish step at 1000; the page shows the positions
  1, 2, 3 ... A number or id registered twice is an error.
- **An action belongs to its step**: an action of another step is unknown there and does nothing.

## Considered Options

- **Keep the steps as data in one tuple**: rejected. The steps with behaviour of their own keep
  their code in the page function.
- **Steps register themselves on import, found by `pkgutil`, with an `order` field**: rejected
  (user). Reordering means editing several modules, and the order is nowhere in one place.
- **A separate hook object next to the data**: rejected for subclasses of `WizardStep`; one object
  per step is simpler.

## Consequences

- Adding a step is a module under `steps/` and one import and `register` line in `page.py`; a test
  checks that every step module is registered.
- An action sent from a step other than its own is an unknown action now, e.g. `save_to_file`
  from any step but finish or `peakpower_from_modules` from any step but PV; only their own steps
  show their controls.
- Parent changes to EOSdash's `wizard.py` map to `pages.wizard.page` when ported; their step
  content belongs in the step modules.
- Rendered HTML is otherwise unchanged.
