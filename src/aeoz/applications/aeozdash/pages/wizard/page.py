"""Setup wizard for AEOZdash.

The wizard walks a new user through the configuration EOS needs before it can predict and
optimize. Every step explains a small group of settings, gives an example, reports what is
still missing and shows the configuration cards of exactly these settings - the same cards as
on the Config page.

Each step is a module of ``steps`` with its ``WizardStep`` (ADR 0028); this module registers
them in ``WIZARD_STEPS``, each with its number: add a step module and register its step to add a
step.

The wizard keeps no state of its own. The current step travels with the requests
(``wizard_step``). Whether a step is done is checked by the AEOZ application
(``GET /v1/config/readiness``, see ``aeoz.config.readiness``); the wizard only shows
the result. The configuration is read and written through the AEOZ application only.

The configuration cards send their updates to ``/aeozdash/configuration``. The wizard content
is wrapped in an element that names the current step (``data-aeozdash-wizard-step``); the
AEOZdash script adds it as ``wizard_step`` to all requests from within, which makes that route
answer with the wizard instead of the Config page.
"""

from typing import Any, Optional

from starlette.requests import Request
from starlette.responses import Response

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    action_vals,
    client_error,
    dispatch,
    unknown_status,
)
from aeoz.applications.aeozdash.components.configcard.card import (
    config_card,
    read_config,
)
from aeoz.applications.aeozdash.components.configcard.change import apply_change
from aeoz.applications.aeozdash.components.html import (
    H3,
    Card,
    Details,
    Div,
    DivHStacked,
    FastHTML,
    Summary,
)
from aeoz.applications.aeozdash.components.markdown import Markdown
from aeoz.applications.aeozdash.components.widgets import Badge, ConfigButton
from aeoz.applications.aeozdash.context import display_parameters
from aeoz.applications.aeozdash.pages.wizard.step import (
    WIZARD_PATH,
    StepAction,
    StepRegistry,
    WizardContext,
    WizardStep,
    step_config_names,
    step_todo,
    todo_list,
)
from aeoz.applications.aeozdash.pages.wizard.steps import (
    control,
    devices,
    finish,
    homeassistant,
    horizon,
    load,
    location,
    measurements,
    prices,
    pv,
    start,
    weather,
)
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.readiness import ConfigReadiness

#: The steps of the wizard. The number orders them; leave gaps for steps to come.
WIZARD_STEPS = StepRegistry()
WIZARD_STEPS.register(10, start.STEP)
WIZARD_STEPS.register(20, location.STEP)
WIZARD_STEPS.register(30, horizon.STEP)
WIZARD_STEPS.register(40, pv.STEP)
WIZARD_STEPS.register(50, weather.STEP)
WIZARD_STEPS.register(60, prices.STEP)
WIZARD_STEPS.register(70, load.STEP)
WIZARD_STEPS.register(80, devices.STEP)
WIZARD_STEPS.register(85, control.STEP)
WIZARD_STEPS.register(90, measurements.STEP)
WIZARD_STEPS.register(100, homeassistant.STEP)
WIZARD_STEPS.register(1000, finish.STEP)


def get_readiness(aeoz: AeozClient) -> Optional[ConfigReadiness]:
    """Read from the AEOZ application what is still to do, by area.

    Returns:
        The readiness, or None if the AEOZ application does not answer.
    """
    try:
        return aeoz.config_readiness()
    except AeozClientError:
        return None


def _step_button(label: Any, step: WizardStep, **kwargs: Any) -> Any:
    """Button that opens a step."""
    return ConfigButton(
        label,
        hx_swap="innerHTML",
        **action_attrs(WIZARD_PATH, method="get", wizard_step=step.id),
        **kwargs,
    )


def WizardSteps(current: WizardStep, readiness: Optional[ConfigReadiness]) -> Card:
    """Overview of all steps with their state and the navigation between the steps."""
    steps = WIZARD_STEPS.steps()
    index = steps.index(current)
    badges = []
    for number, step in enumerate(steps):
        if not step.checked or readiness is None:
            icon = "circle"
        elif step_todo(step, readiness):
            icon = "triangle-alert"
        else:
            icon = "circle-check"
        badges.append(
            Div(
                Badge(
                    icon,
                    f"{number + 1}. {tr(step.title)}",
                    "accent" if step is current else "muted",
                ),
                hx_swap="innerHTML",
                **action_attrs(WIZARD_PATH, method="get", wizard_step=step.id),
                id=f"wizard-step-{step.id}",
                cls="cursor-pointer",
            )
        )
    return Card(
        Div(*badges, cls="flex flex-wrap gap-2"),
        DivHStacked(
            _step_button(tr("Back"), steps[index - 1], id="wizard-back") if index > 0 else None,
            _step_button(tr("Next"), steps[index + 1], id="wizard-next")
            if index + 1 < len(steps)
            else None,
            cls="gap-2 mt-4",
        ),
        header=H3(
            tr(
                "Step {step} of {total}: {title}",
                step=index + 1,
                total=len(steps),
                title=tr(current.title),
            )
        ),
    )


def Wizard(
    aeoz: AeozClient,
    data: Optional[dict] = None,
    *,
    view: VisitorView,
) -> Div:
    """Create the setup wizard page.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict], optional): Request data: the step to show in ``wizard_step`` and
            optionally an ``action``: ``update`` a configuration value, ``add_entry`` or
            ``delete_entry`` of a group, or an action of the step (``WizardStep.actions``) or
            one that answers only a part of it (``WizardStep.partial_actions``).
        view (VisitorView): View state of the visitor.

    Returns:
        Div: The wizard page showing one step.
    """
    data = data or {}
    step = WIZARD_STEPS.step(data.get("wizard_step"))
    context = WizardContext(aeoz, data, view, WIZARD_STEPS.steps())

    partial_actions = step.partial_actions(context)
    if data.get("action") in partial_actions:
        return dispatch(data, partial_actions)

    def change(data: dict) -> None:
        apply_change(aeoz, data, view)

    table: dict[str, StepAction] = {
        "update": change,
        "add_entry": change,
        "delete_entry": change,
        **step.actions(context),
    }
    try:
        status = dispatch(data, table)

        # (Re-)read the configuration to show the actual state
        context.config_details = read_config(aeoz)
    except AeozClientError as e:
        # The navigation stays, so the user can go on once EOS answers again
        return Div(
            WizardSteps(step, None),
            client_error(tr("Can not read the configuration from '{host}'", host=aeoz.host), e),
            hx_vals=action_vals(wizard_step=step.id),
            data_aeozdash_wizard_step=step.id,
            id="wizard",
            cls="space-y-4",
        )

    context.readiness = get_readiness(aeoz)

    # Each status is shown where its control is, of an unknown action above the step
    content: list[Any] = [
        WizardSteps(step, context.readiness),
        unknown_status(data, status, table),
        Card(Markdown(tr(step.summary))),
    ]
    if step.intro:
        content.append(
            Details(
                Summary(tr("Description"), cls="cursor-pointer text-sm font-semibold"),
                Markdown(tr(step.intro)),
                cls="border rounded-md p-3",
            )
        )
    if step.example:
        content.append(
            Details(
                Summary(tr("Example"), cls="cursor-pointer text-sm font-semibold"),
                Markdown(tr(step.example)),
                cls="border rounded-md p-3",
            )
        )
    content.extend(step.content(context, status))

    if step.checked:
        content.append(Card(todo_list(step, context.readiness), header=H3(tr("Status"))))

    for name in step_config_names(step, context.config_details):
        card = config_card(context.config_details[name], context.config_details, view=view)
        if card is not None:
            content.append(card)
        content.extend(step.after_config_card(name, context, status))

    content.extend(step.closing_content(context, status))

    # All requests from within the wizard carry the current step (see AEOZDASH_SCRIPT).
    # htmx 4 does not merge the hx-vals of an ancestor with those of the requesting element.
    return Div(
        *content,
        data_aeozdash_wizard_step=step.id,
        id="wizard",
        cls="space-y-4",
    )


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the setup wizard to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/wizard")
    def get_aeozdash_wizard(request: Request, data: dict) -> Div:
        """Serve the AEOZdash setup wizard.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Optional query data, the step to show in 'wizard_step'. Actions are left out.

        Returns:
            Div: The setup wizard page component.
        """
        return Wizard(
            services.aeoz,
            display_parameters(data, "wizard_step"),
            view=services.visitor_view(request),
        )

    @app.post("/aeozdash/wizard")
    def post_aeozdash_wizard(request: Request, data: dict) -> Div:
        """Provide control data to the setup wizard.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): User-submitted data from the setup wizard.

        Returns:
            Div: The setup wizard page component.
        """
        return Wizard(services.aeoz, data, view=services.visitor_view(request))

    @app.get("/aeozdash/wizard/location/map/tiles/{zoom}/{x}/{y}")
    def get_aeozdash_wizard_map_tile(zoom: int, x: int, y: int) -> Response:
        """Relay a map tile from the shared AEOZ application cache.

        Args:
            zoom: Tile zoom level.
            x: Horizontal tile coordinate.
            y: Vertical tile coordinate.

        Returns:
            The map tile or a small text error response.
        """
        try:
            content, media_type = services.aeoz.map_tile(zoom, x, y)
        except AeozClientError:
            return Response("Map tile unavailable", status_code=502, media_type="text/plain")
        return Response(content, media_type=media_type, headers={"Cache-Control": "no-store"})

    @app.get("/aeozdash/wizard/location/map/tiles/aerial/{zoom}/{x}/{y}")
    def get_aeozdash_wizard_aerial_map_tile(zoom: int, x: int, y: int) -> Response:
        """Relay a Bavaria orthophoto tile from the shared AEOZ application cache.

        Args:
            zoom: Tile zoom level.
            x: Horizontal tile coordinate.
            y: Vertical tile coordinate.

        Returns:
            The aerial map tile or a small text error response.
        """
        try:
            content, media_type = services.aeoz.map_tile(zoom, x, y, source="aerial")
        except AeozClientError:
            return Response("Map tile unavailable", status_code=502, media_type="text/plain")
        return Response(content, media_type=media_type, headers={"Cache-Control": "no-store"})
