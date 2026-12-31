"""The Config page: the configuration of the AEOZ application in sections of edit cards.

The page keeps the layout, the search and the read-only toggle; the cards, reading the
configuration and the changes are the configuration edit card (``components/configcard/``).
"""

import json
from typing import (
    Any,
    Callable,
    Optional,
)
from urllib.parse import urlencode

from loguru import logger
from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
)
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    client_error,
    dispatch,
)
from aeoz.applications.aeozdash.components.configcard.card import (
    config_card,
    config_options,
    failed_change,
    read_config,
    shown_configs,
)
from aeoz.applications.aeozdash.components.configcard.change import (
    apply_change,
    changed_section,
)
from aeoz.applications.aeozdash.components.configcard.details import (
    config_matches_search,
)
from aeoz.applications.aeozdash.components.configcard.forms import CONFIGURATION_PATH
from aeoz.applications.aeozdash.components.html import (
    FT,
    Card,
    CardTitle,
    Div,
    FastHTML,
    Grid,
    HtmxResponseHeaders,
    HttpHeader,
    Input,
    LabelCheckboxX,
)
from aeoz.applications.aeozdash.components.widgets import (
    HTMX_INCLUDE,
    ConfigSection,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import CONFIG_RENDERERS, VisitorView

# Id of the element that holds the sections of the page; a search swaps only this element.
CONFIG_SECTIONS_ID = "config-sections"
# Id of the search box; htmx names it in the header HX-Source of a search.
CONFIG_SEARCH_ID = "config-search"


def dashboard_url(request: Request, search: str) -> str:
    """The URL of the dashboard on the Config page with a search, for the history of the browser.

    htmx 4 loads a URL of the history again on **Back**. The route of the Config page answers
    with the page alone; the URL of the dashboard brings back the navigation and the page with
    the search.

    Args:
        request (Request): The request of the search, with the Ingress path.
        search (str): The text of the search box.

    Returns:
        str: The URL, with the Ingress path.
    """
    root = str(request.scope.get("root_path", "")).rstrip("/") + "/"
    return f"{root}?{urlencode({'page': CONFIGURATION_PATH, 'search': search})}"


def _set_visible(data: dict, view: VisitorView) -> None:
    """Show or hide the cards of a kind (``renderer``), e.g. of read-only values."""
    renderer = data.get("renderer", None)
    if renderer in CONFIG_RENDERERS:
        view.config_visible[renderer] = bool(data.get(f"{renderer}-visible", False))


def Configuration(
    aeoz: AeozClient,
    data: Optional[dict] = None,
    *,
    view: VisitorView,
) -> Div:
    """Create a visual representation of the configuration.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.
        data (Optional[dict], optional): The search text in ``search``, and the data of a
            config action (``visible``, ``update``, ``add_entry`` or ``delete_entry``). Defaults
            to None.
        view (VisitorView): View state of the visitor.

    Returns:
        Div: The Config page with its sections and cards.
    """

    def change(data: dict) -> None:
        apply_change(aeoz, data, view)

    status = dispatch(
        data,
        {
            "visible": lambda data: _set_visible(data, view),
            "update": change,
            "add_entry": change,
            "delete_entry": change,
        },
    )

    # (Re-)read configuration details to be shure we display actual data
    try:
        config_details = read_config(aeoz)
    except AeozClientError as e:
        return Div(
            client_error(tr("Can not retrieve configuration from {url}", url=aeoz.base_url), e),
            failed_change(view, data.get("key") if data else None),
            # A search swaps the element with this id. So the error takes the place of the cards.
            id=CONFIG_SECTIONS_ID,
            cls="space-y-4",
        )

    # Configuration search
    search_text = str(data.get("search") or "") if data else ""
    # Configuration value or map entry to show expanded, e.g. from a link of another page
    open_name = (data.get("open", "") if data else "").strip() or None

    SearchBar = Card(
        Input(
            placeholder=tr("Search configuration… (name, description, type)"),
            id=CONFIG_SEARCH_ID,  # included in the requests of the page, see HTMX_INCLUDE
            name="search",
            value=search_text,
            autocomplete="off",
            hx_get=request_url_for(CONFIGURATION_PATH),
            hx_trigger="keyup changed delay:250ms",
            # A search swaps only the cards. The box stays in the page and keeps every key
            # while a person types. A newer search replaces one that is on its way. htmx 4
            # keeps no copy of the page for the history: Back loads the URL that the answer
            # pushed (see dashboard_url) again, with the search text that fits its cards.
            hx_target=f"#{CONFIG_SECTIONS_ID}",
            hx_swap="outerHTML",
            hx_select=f"#{CONFIG_SECTIONS_ID}",
            hx_sync="body:replace",
            cls="w-full",
        )
    )

    ConfigMenu = Card(
        # CheckboxGroup to toggle config data visibility
        Grid(
            *[
                LabelCheckboxX(
                    label=tr(label),
                    id=f"{renderer}-visible",
                    name=f"{renderer}-visible",
                    value="true",
                    checked=view.config_visible.get(renderer, False),
                    hx_swap="innerHTML",
                    hx_include=HTMX_INCLUDE,
                    **action_attrs(
                        CONFIGURATION_PATH,
                        "visible",
                        renderer=renderer,
                    ),
                    # lbl_cls=f"text-{solution_color[renderer]}",
                )
                for renderer, label in CONFIG_RENDERERS.items()
            ],
            cols=4,
        ),
        header=CardTitle(tr("Choose What's Shown")),
    )

    # find some special configuration values
    try:
        max_planes = int(config_details["pvforecast.max_planes"]["value"])
    except Exception:
        max_planes = 0
    logger.debug(f"max_planes: {max_planes}")

    try:
        homeassistant_entity_ids = json.loads(
            config_details["adapter.homeassistant.homeassistant_entity_ids"]["value"]
        )
    except Exception:
        homeassistant_entity_ids = []
    logger.debug(f"homeassistant_entity_ids: {homeassistant_entity_ids}")

    eos_solution_entity_ids = []
    try:
        eos_solution_entity_ids = json.loads(
            config_details["adapter.homeassistant.eos_solution_entity_ids"]["value"]
        )
    except Exception:
        eos_solution_entity_ids = []
    logger.debug(f"eos_solution_entity_ids {eos_solution_entity_ids}")

    eos_device_instruction_entity_ids = []
    try:
        eos_device_instruction_entity_ids = json.loads(
            config_details["adapter.homeassistant.eos_device_instruction_entity_ids"]["value"]
        )
    except Exception:
        eos_device_instruction_entity_ids = []
    logger.debug(f"eos_device_instruction_entity_ids {eos_device_instruction_entity_ids}")

    devices_measurement_keys = []
    try:
        devices_measurement_keys = json.loads(config_details["devices.measurement_keys"]["value"])
    except Exception:
        devices_measurement_keys = []
    logger.debug(f"devices_measurement_keys {devices_measurement_keys}")

    # build visual representation
    sections: dict[str, dict[str, Any]] = {}

    # Fill sections with config cards
    for config in shown_configs(config_details):
        category = config["name"].split(".")[0]

        if (
            # Do not display read only values
            not view.config_visible.get("config-visible-read-only", False)
            and config["read-only"] != "rw"
        ):
            continue

        if not config_matches_search(config, search_text):
            continue

        card = config_card(config, config_details, open_name, view=view)
        if card is None:
            continue

        sections.setdefault(category, {})[config["name"]] = card

    section_components = []

    for category in sorted(sections.keys()):
        # Open if searching, asked for or the visitor changed a value of it
        open_section = (
            bool(search_text.strip())
            or bool(open_name and open_name.startswith(f"{category}."))
            or changed_section(view, category)
        )

        cards: list[Card] = []
        for name, card in sections[category].items():
            if name.rsplit(".", 1)[-1] == "provider":
                # Make provider the first config item in category
                cards.insert(0, card)
            else:
                cards.append(card)

        section_components.append(ConfigSection(category, *cards, open=open_section))

    return Div(
        status,
        Grid(
            ConfigMenu,
            SearchBar,
        ),
        Div(*section_components, id=CONFIG_SECTIONS_ID, cls="space-y-4"),
        cls="space-y-4",
    )


def register_routes(app: FastHTML, services: PageServices, wizard: Callable[..., Div]) -> None:
    """Add the routes of the Config page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
        wizard: The setup wizard page: a configuration change sent from the wizard (it
            carries ``wizard_step``) is answered with the wizard.
    """

    @app.get("/aeozdash/configuration/options/{options_source:path}")
    def get_aeozdash_configuration_options(
        request: Request,
        options_source: str,
        search: str = "",
        select_id: str = "",
        name: str = "",
        current: str = "",
    ) -> FT:
        """Serve a filtered <select> fragment for a select_lazy config field."""
        return config_options(services.aeoz, options_source, search, select_id, name, current)

    @app.get("/aeozdash/configuration")
    def get_aeozdash_configuration(
        request: Request, search: str = "", open: str = ""
    ) -> FT | tuple[FT, HttpHeader]:
        """Serve the AEOZdash Config page.

        The route gives only the search text and the value to show expanded to the page (e.g.
        ``?search=latitude`` as sent by the search box, or ``?open=adapter.control.controllers.inverter1``
        from a link). Then a GET request cannot change a configuration value.

        Args:
            request (Request): The incoming FastHTML request.
            search (str): The text of the search box. An empty text shows all cards.
            open (str): Configuration value or map entry to show expanded.

        Returns:
            FT | tuple[FT, HttpHeader]: The Config page component; for a search with the
                header that pushes the URL of the dashboard into the history.
        """
        page = Configuration(
            services.aeoz, {"search": search, "open": open}, view=services.visitor_view(request)
        )
        if request.headers.get("hx-source") != f"input#{CONFIG_SEARCH_ID}":
            # E.g. the page loader of the dashboard, which must not add to the history.
            return page
        return page, HtmxResponseHeaders(push_url=dashboard_url(request, search))

    @app.put("/aeozdash/configuration")
    def put_aeozdash_configuration(request: Request, data: dict) -> Div:
        """Update a configuration key/value pair.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Dictionary containing 'key' and 'value' to trigger configuration update.

        Returns:
            Div: The Configuration page component with updated configuration, or the
                setup wizard if the update was sent from the wizard.
        """
        if data.get("wizard_step"):
            return wizard(services.aeoz, data, view=services.visitor_view(request))
        return Configuration(services.aeoz, data, view=services.visitor_view(request))

    @app.post("/aeozdash/configuration")
    def post_aeozdash_configuration(request: Request, data: dict) -> Div:
        """Provide control data to the configuration page.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): User-submitted data from the configuration page.

        Returns:
            Div: The Configuration page component with updated configuration.
        """
        return Configuration(services.aeoz, data, view=services.visitor_view(request))
