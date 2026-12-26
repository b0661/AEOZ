"""The Config page: the configuration of the AEOZ application in sections of edit cards.

The page keeps the layout, the search and the read-only toggle; the cards, reading the
configuration and the changes are the configuration edit card (``components/configcard/``).
"""

import json
from typing import (
    Any,
    Optional,
)

from loguru import logger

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
    Card,
    CardTitle,
    Div,
    Grid,
    Input,
    LabelCheckboxX,
)
from aeoz.applications.aeozdash.components.widgets import (
    HTMX_INCLUDE,
    ConfigSection,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.translation import tr
from aeoz.applications.aeozdash.viewstate import CONFIG_RENDERERS, VisitorView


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
            cls="space-y-4",
        )

    # Configuration search
    search_text = str(data.get("search") or "") if data else ""
    # Configuration value or map entry to show expanded, e.g. from a link of another page
    open_name = (data.get("open", "") if data else "").strip() or None

    SearchBar = Card(
        Input(
            placeholder=tr("Search configuration… (name, description, type)"),
            id="config-search",  # included in the requests of the page, see HTMX_INCLUDE
            name="search",
            value=search_text,
            hx_get=request_url_for(CONFIGURATION_PATH),
            hx_push_url="true",
            hx_trigger="keyup changed delay:250ms",
            hx_target="#page-content",
            hx_swap="innerHTML",
            hx_vals='js:{ "dark": document.documentElement.classList.contains("dark") }',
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
                        js={"dark": 'document.documentElement.classList.contains("dark")'},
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
        *section_components,
        cls="space-y-4",
    )
