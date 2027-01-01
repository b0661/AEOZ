"""The steps of the setup wizard: what a step is, what it can add, and the registry of steps.

A step is a ``WizardStep``: its explanation, an example, the configuration values it shows and
whether the AEOZ application checks it (ADR 0028). A step with behaviour of its own subclasses
``WizardStep`` and overrides its hooks: its own actions, actions that answer only a part of the
page, and content before or after its configuration cards. The hooks get the ``WizardContext``
of the request.

Each step module under ``steps`` defines its step as ``STEP``; the wizard page registers them in a
``StepRegistry``, each with its number, which orders the steps.
"""

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.html import FT, Div, DivLAligned, P, UkIcon
from aeoz.applications.aeozdash.components.widgets import Error
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.readiness import ConfigReadiness, ReadinessItem

WIZARD_PATH = "/aeozdash/wizard"

#: An action of a step: takes the request data, returns a status to show or None.
StepAction = Callable[[dict], Optional[FT]]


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


@dataclass
class WizardContext:
    """What the hooks of a step know about the request.

    Attributes:
        aeoz: Client of the AEOZ application.
        data: Request data.
        view: View state of the visitor.
        steps: All steps of the wizard, in their order.
        config_details: Configuration details, as created by ``create_config_details``; read
            after the actions ran, empty before.
        readiness: What the AEOZ application reports as still to do, None if it is unknown or
            not read yet (before the actions ran).
        found: What the actions of the step found, for its content, by name.
    """

    aeoz: AeozClient
    data: dict
    view: VisitorView
    steps: tuple["WizardStep", ...]
    config_details: dict[str, dict] = field(default_factory=dict)
    readiness: Optional[ConfigReadiness] = None
    found: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WizardStep:
    """A step of the setup wizard.

    The hooks add nothing; a step with behaviour of its own overrides them.

    Attributes:
        id: Identifier of the step, used in requests.
        title: Title of the step.
        summary: Short description shown before the detailed guidance.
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
    summary: str = ""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Return the actions of the step, besides the changes of configuration values.

        They run before the configuration is read, so the step shows their result.

        Args:
            context: The request; ``config_details`` and ``readiness`` are not read yet.

        Returns:
            The actions by name, as ``dispatch`` takes them.
        """
        return {}

    def partial_actions(self, context: WizardContext) -> dict[str, Callable[[dict], FT]]:
        """Return the actions that answer only a part of the step, not the whole step.

        Nothing else runs for them, so they cannot overwrite unfinished entries of a form.

        Args:
            context: The request; ``config_details`` and ``readiness`` are not read yet.

        Returns:
            The actions by name, each returning the part of the page that replaces its target.
        """
        return {}

    def content(self, context: WizardContext, status: Optional[FT]) -> list[FT]:
        """Return content to show after the explanation and the example.

        Args:
            context: The request.
            status: Status of the action of the request, pick yours with ``status_of``.

        Returns:
            The content, in its order.
        """
        return []

    def after_config_card(
        self, name: str, context: WizardContext, status: Optional[FT]
    ) -> list[FT]:
        """Return content to show right after the card of a configuration value.

        Args:
            name: Dotted name of the configuration value of the card.
            context: The request.
            status: Status of the action of the request, pick yours with ``status_of``.

        Returns:
            The content, in its order.
        """
        return []

    def closing_content(self, context: WizardContext, status: Optional[FT]) -> list[FT]:
        """Return content to show after the configuration cards, at the end of the step.

        Args:
            context: The request.
            status: Status of the action of the request, pick yours with ``status_of``.

        Returns:
            The content, in its order.
        """
        return []


class StepRegistry:
    """The steps of a wizard, ordered by the number each was registered with."""

    def __init__(self) -> None:
        """Create a registry without steps."""
        self._steps: dict[int, WizardStep] = {}

    def register(self, number: int, step: WizardStep) -> WizardStep:
        """Add a step at its number.

        Args:
            number: Position of the step among the others, lower first; leave gaps for steps
                to come.
            step: The step.

        Returns:
            WizardStep: The step.

        Raises:
            ValueError: The number or the id of the step is taken.
        """
        if number in self._steps:
            raise ValueError(
                f"Wizard step number {number} of '{step.id}' is taken by '{self._steps[number].id}'"
            )
        if any(other.id == step.id for other in self._steps.values()):
            raise ValueError(f"Wizard step id '{step.id}' is registered twice")
        self._steps[number] = step
        return step

    def steps(self) -> tuple[WizardStep, ...]:
        """Return the steps in their order.

        Returns:
            tuple[WizardStep, ...]: The steps, lowest number first.
        """
        return tuple(self._steps[number] for number in sorted(self._steps))

    def step(self, step_id: Optional[str]) -> WizardStep:
        """Return the step with the given id, or the first step if there is no such step.

        Args:
            step_id: Id of the step, e.g. from a request.

        Returns:
            WizardStep: The step.

        Raises:
            ValueError: No step is registered.
        """
        steps = self.steps()
        if not steps:
            raise ValueError("No wizard step is registered")
        for step in steps:
            if step.id == step_id:
                return step
        return steps[0]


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


def todo_list(step: WizardStep, readiness: Optional[ConfigReadiness]) -> Div:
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
