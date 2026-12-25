"""The configuration edit card: read the configuration and build the cards of its values.

The interface pages use, with ``change.apply_change`` for the changes the cards send. Besides the
card of a value it builds the error of a failed change, for a page that can not show the card.
"""

from typing import (
    Any,
    Callable,
    Optional,
)

from loguru import logger

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
)
from aeoz.applications.aeozdash.components.configcard.details import (
    create_config_details,
)
from aeoz.applications.aeozdash.components.configcard.forms import (
    ConfigCard,
    UpdateError,
    make_config_update_optional_model_form,
)
from aeoz.applications.aeozdash.components.configcard.itemscard import ConfigItemsCard
from aeoz.applications.aeozdash.components.configcard.mapcard import ConfigMapCard
from aeoz.applications.aeozdash.components.configcard.uihints import (
    LAZY_OPTIONS_SOURCES,
    UI_HINTS,
    optional_model_rows,
    register_lazy_options_source,
    resolve_form_factory,
)
from aeoz.applications.aeozdash.components.html import (
    FT,
    Card,
    Option,
    Select,
)
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.config import ConfigEOS


def read_config(aeoz: AeozClient) -> dict[str, dict]:
    """Read the configuration from the AEOZ application, with the details its cards show.

    Args:
        aeoz (AeozClient): Client of the AEOZ application.

    Returns:
        dict[str, dict]: The details of every configuration value by its dotted name, as
        ``create_config_details`` creates them.

    Raises:
        AeozClientError: If the configuration can not be fetched.
    """
    try:
        config = aeoz.config()
    except AeozClientError as e:
        logger.warning(f"Can not retrieve configuration from {aeoz.base_url}: {e}")
        raise
    return create_config_details(ConfigEOS, config)


def shown_configs(config_details: dict[str, dict]) -> list[dict]:
    """Return the configuration values that get a card of their own, sorted by name.

    The sub-fields of an optional sub-model that is switched off get none.

    Args:
        config_details (dict[str, dict]): The details of the configuration, see ``read_config``.

    Returns:
        list[dict]: The details of the values to show.
    """
    _, hidden_names = optional_model_rows(config_details, UI_HINTS.get)
    return [config_details[key] for key in sorted(config_details) if key not in hidden_names]


# ---------------------
# Lazy Options Handling
# ---------------------


def _fetch_cec_names(aeoz: AeozClient, kind: str) -> tuple[str, ...]:
    """Fetch CEC module or inverter names from the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application; it reads the static CEC database once.
        kind: "modules" or "inverters".

    Returns:
        The names, none if the AEOZ application can not give them.
    """
    try:
        return aeoz.pvlib_cec_names(kind)
    except AeozClientError as e:
        logger.warning(f"Can not retrieve CEC {kind} from {aeoz.base_url}: {e}")
        return ()


def _cec_modules_source(aeoz: AeozClient) -> list[str]:
    return list(_fetch_cec_names(aeoz, "modules"))


def _cec_inverters_source(aeoz: AeozClient) -> list[str]:
    return list(_fetch_cec_names(aeoz, "inverters"))


register_lazy_options_source("pvlib.modules", _cec_modules_source)
register_lazy_options_source("pvlib.inverters", _cec_inverters_source)


def config_options(
    aeoz: AeozClient, options_source: str, search: str, select_id: str, name: str, current: str
) -> FT:
    """Return a filtered, capped <select> fragment for a select_lazy field.

    Args:
        aeoz: Client of the AEOZ application, which gives the options.
        options_source: Key of the source of the options.
        search: Text the options must contain.
        select_id: Id of the select element.
        name: Name of the select element.
        current: The value selected now.
    """
    source = LAZY_OPTIONS_SOURCES.get(options_source)
    all_values = source(aeoz) if source else []

    search_l = (search or "").strip().lower()
    matches = [v for v in all_values if search_l in v.lower()] if search_l else all_values
    matches = matches[:50]  # hard cap regardless of source size

    if current and current not in matches:
        # keep the current selection visible even if it doesn't match
        # the active filter, so switching searches never silently loses it
        matches = [current] + matches

    return Select(
        *[Option(v, value=v, selected=(v == current)) for v in matches],
        id=select_id,
        name=name,
        required=True,
        cls="w-full",
    )


# -----------------------------------
# Configuration Visual Representation
# -----------------------------------


def config_card(
    config: dict[str, Any],
    config_details: dict[str, dict],
    open_name: Optional[str] = None,
    *,
    view: VisitorView,
) -> Optional[Card]:
    """Create the card to show and update a configuration value.

    Args:
        config (dict[str, Any]): Configuration details of the value, as created by
            ``create_config_details``.
        config_details (dict[str, dict]): Configuration details of all values.
        open_name (Optional[str]): Dotted name of a configuration value or map entry to show
            expanded, e.g. ``"adapter.control.controllers.inverter1"``.
        view (VisitorView): View state of the visitor, for the latest change results.

    Returns:
        Optional[Card]: The card, or None if the configuration value is deprecated or is an
        optional sub-model without on/off switch.
    """
    if config["deprecated"]:
        return None
    hint = UI_HINTS.get(config["name"])
    optional_model = config.get("optional-model")
    if optional_model is not None and hint is not None and not hint.optional_switch:
        return None

    update_error = view.config_update_latest.get(config["name"], {}).get("error")
    update_value = view.config_update_latest.get(config["name"], {}).get("value")
    update_open = view.config_update_latest.get(config["name"], {}).get("open")
    if open_name == config["name"]:
        update_open = True

    # Make mypy happy - should never trigger
    if (
        not isinstance(update_error, (str, type(None)))
        or not isinstance(update_value, (str, type(None)))
        or not isinstance(update_open, (bool, type(None)))
    ):
        error_msg = "update_error or update_value or update_open of wrong type."
        logger.error(error_msg)
        raise TypeError(error_msg)

    if hint and hint.form == "items":
        return ConfigItemsCard(
            config=config,
            hint=hint,
            config_details=config_details,
            config_update_latest=view.config_update_latest,
        )
    if hint and hint.form == "map_items":
        return ConfigMapCard(
            config=config,
            hint=hint,
            config_details=config_details,
            config_update_latest=view.config_update_latest,
            open_name=open_name,
        )
    update_form_factory: Optional[Callable]
    if optional_model is not None:
        update_form_factory = make_config_update_optional_model_form(
            optional_model, config["value"]
        )
    else:
        update_form_factory = resolve_form_factory(hint, config_details) if hint else None
    return ConfigCard(
        config["name"],
        config["type"],
        config["read-only"],
        config["value"],
        config["default"],
        config["description"],
        config["deprecated"],
        config["scope"],
        update_error,
        update_value,
        update_open,
        update_form_factory,
    )


def failed_change(view: VisitorView, key: Optional[str]) -> Optional[FT]:
    """Return the error of the last change of a value, if it failed.

    The page shows it when it can not read the configuration: the change may be in effect.

    Args:
        view (VisitorView): View state of the visitor.
        key (Optional[str]): Dotted name of the value, None if the request changed none.

    Returns:
        Optional[FT]: The error, or None if the last change of the value did not fail.
    """
    latest = view.config_update_latest.get(key) if key else None
    return UpdateError(str(latest["error"])) if latest and latest["error"] else None
