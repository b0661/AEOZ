Each step of the AEOZdash setup wizard is a module in `pages/wizard/steps/` with its own page
actions and content; the wizard page registers the steps in a `StepRegistry` with a number that
orders them (ADR 0028, [#118](https://github.com/b0661/AEOZ/issues/118)).
