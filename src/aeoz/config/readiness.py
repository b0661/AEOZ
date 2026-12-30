"""Readiness of the configuration: what EOS still needs before it can predict and optimize.

The checks are pure functions of the configuration as the AEOZ application reports it
(``GET /v1/config``): a nested dictionary of JSON values, including the computed values such as
``general.timezone`` or the effective size of a device. They neither read nor change the
configuration object, so AEOZdash, the REST API and the tests see the same result.

Each check reports what is still to do in one area, one sentence per item. An empty list means
the area is done. ``config_readiness`` runs all checks; the area ids are the ids of the steps of
the setup wizard in AEOZdash. The configuration is ready when no area has anything left to do.
Hints are advice for optional settings, e.g. a feed-in tariff; they do not count against ready.

Each sentence is a ``ReadinessMessage``: besides its English text it keeps its template and the
values put into it, so AEOZdash can show it in the display language of a visitor (ADR 0021). The
templates are marked with ``N_()`` for the extraction of the AEOZdash catalogues. Values are
setting names, ids and numbers, never parts of a sentence, as they are not translated.

The settings a provider needs are listed in ``PROVIDER_REQUIREMENTS``. Every provider of a
prediction appears there, also the ones that need nothing: a test fails when a new provider is
not listed, so its requirements are decided when it is added. Requirements that depend on other
settings (the planes of some PV providers, the add-on) are checked in the area's function.

The checks find settings that are missing; they do not guarantee that a provider answers or
that a forecast succeeds.
"""

from typing import Any, Callable, Mapping, Optional, Sequence

from aeoz.core.pydantic import Field, PydanticBaseModel

ConfigDict = Mapping[str, Any]

# Marker for the providers that calculate the PV forecast from the planes of the PV system
PV_PLANES = "pvforecast.planes"

# Default values of settings that are examples, not a working setup
PLACEHOLDERS: dict[str, Any] = {
    "pvforecast.vrm.token": "your-token",
    "pvforecast.vrm.site_id": 12345,
    "load.vrm.token": "your-token",
    "load.vrm.site_id": 12345,
}

# Settings every plane needs, by PV provider, see check_pv
PLANE_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "PVForecastAkkudoktor": ("peakpower", "surface_tilt", "surface_azimuth", "inverter_paco"),
    "PVForecastForecastSolar": ("peakpower", "surface_tilt", "surface_azimuth"),
    "PVForecastPVLib": (
        "surface_tilt",
        "surface_azimuth",
        "module_model",
        "inverter_model",
        "modules_per_string",
        "strings_per_inverter",
    ),
}

# Settings each provider needs, by prediction. A provider without required settings has an
# empty tuple. PV_PLANES stands for at least one plane with a peak power.
PROVIDER_REQUIREMENTS: dict[str, dict[str, tuple[str, ...]]] = {
    "pvforecast": {
        "PVForecastAkkudoktor": (PV_PLANES,),
        "PVForecastAdaptiveAkkudoktor": (PV_PLANES,),
        "PVForecastForecastSolar": (PV_PLANES,),
        "PVForecastPVLib": (PV_PLANES,),
        "PVForecastSolcast": ("pvforecast.solcast.api_key", "pvforecast.solcast.site_id"),
        # Without a site_id PVNode needs the planes, see check_pv
        "PVForecastPVNode": ("pvforecast.pvnode.api_key",),
        "PVForecastVrm": ("pvforecast.vrm.token", "pvforecast.vrm.site_id"),
        # Outside of the add-on base_url and token are needed, see check_pv
        "PVForecastHomeAssistant": ("pvforecast.homeassistant.entity_id",),
        "PVForecastImport": (),
    },
    "weather": {
        "BrightSky": (),
        "ClearOutside": (),
        "OpenMeteo": (),
        "WeatherImport": (),
    },
    "elecprice": {
        "ElecPriceAkkudoktor": (),
        "ElecPriceEnergyCharts": (),
        "ElecPriceResidualLoad": (),
        "ElecPriceSMARD": (),
        "ElecPriceFixed": ("elecprice.elecpricefixed.elecprice_marketprice_amt_kwh.windows",),
        "ElecPriceTibber": ("elecprice.tibber.access_token",),
        "ElecPriceImport": (),
    },
    "elecfee": {
        # ElecFeeFixed needs at least one of its fees, see check_prices
        "ElecFeeFixed": (),
        "ElecFeeImport": (),
    },
    "feedintariff": {
        "FeedInTariffAkkudoktor": (),
        "FeedInTariffDvhubOnline": (),
        "FeedInTariffEnergyCharts": (),
        "FeedInTariffSMARD": (),
        # FeedInTariffTibber uses the access token of the electricity price
        "FeedInTariffTibber": ("elecprice.tibber.access_token",),
        "FeedInTariffFixed": ("feedintariff.feedintarifffixed.feed_in_tariff_amt_kwh.windows",),
        "FeedInTariffImport": (),
    },
    "load": {
        "LoadAkkudoktor": ("load.loadakkudoktor.loadakkudoktor_year_energy_kwh",),
        # The meter readings of LoadAkkudoktorAdjusted are checked in check_load
        "LoadAkkudoktorAdjusted": ("load.loadakkudoktor.loadakkudoktor_year_energy_kwh",),
        "LoadVrm": ("load.vrm.token", "load.vrm.site_id"),
        "LoadImport": (),
    },
}

# Fees of ElecFeeFixed; at least one of them has to be set
ELECFEE_FIXED_FEES = tuple(
    f"elecfee.elecfeefixed.{name}.windows"
    for name in (
        "consumption_amt_kwh",
        "consumption_percent_amt",
        "feedin_amt_kwh",
        "feedin_percent_amt",
    )
)


def N_(template: str) -> str:
    """Mark a template for translation; it is translated where it is shown (AEOZdash).

    Args:
        template: English sentence with ``{name}`` placeholders.

    Returns:
        The template itself.
    """
    return template


class ReadinessMessage(str):
    """A sentence of the readiness check that keeps its template and values.

    It is the English sentence for every use of a ``str``; ``template`` and ``values`` let a
    client translate it.

    Attributes:
        template: The English sentence with ``{name}`` placeholders.
        values: The values of the placeholders, as text.
    """

    template: str
    values: dict[str, str]

    def __new__(cls, template: str, **values: Any) -> "ReadinessMessage":
        """Build the sentence from a template marked with ``N_()`` and its values.

        Args:
            template: The English sentence with ``{name}`` placeholders.
            values: Setting names, ids or numbers to put into the template.
        """
        texts = {name: str(value) for name, value in values.items()}
        message = super().__new__(cls, template.format(**texts) if texts else template)
        message.template = template
        message.values = texts
        return message


class ReadinessItem(PydanticBaseModel):
    """A sentence of the readiness check with its template and values, for translation."""

    template: str = Field(
        json_schema_extra={
            "description": "The English sentence with {name} placeholders for the values."
        }
    )
    values: dict[str, str] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": (
                "Values of the placeholders: setting names, ids or numbers, never translated."
            )
        },
    )
    text: str = Field(
        json_schema_extra={"description": "The English sentence with the values, as in areas."}
    )

    @classmethod
    def from_message(cls, message: str) -> "ReadinessItem":
        """The item of a sentence; a plain ``str`` is its own template."""
        if isinstance(message, ReadinessMessage):
            return cls(template=message.template, values=message.values, text=str(message))
        return cls(template=str(message), text=str(message))


def readiness_items(messages: Mapping[str, Sequence[str]]) -> dict[str, list[ReadinessItem]]:
    """The items of the sentences of each area."""
    return {
        area: [ReadinessItem.from_message(message) for message in area_messages]
        for area, area_messages in messages.items()
    }


class ConfigReadiness(PydanticBaseModel):
    """What EOS still needs before it can predict and optimize."""

    ready: bool = Field(
        json_schema_extra={
            "description": (
                "Whether no area has anything left to do, so EOS can predict and optimize. "
                "Hints do not count."
            )
        }
    )
    areas: dict[str, list[str]] = Field(
        json_schema_extra={
            "description": (
                "What is still to do, by area (location, horizon, pv, weather, prices, load, "
                "devices, control, measurements, homeassistant), one sentence each. An empty list "
                "means the area is done."
            )
        }
    )
    hints: dict[str, list[str]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": (
                "Advice for optional settings, by area, one sentence each. They do not count "
                "against ready."
            )
        },
    )
    area_items: dict[str, list[ReadinessItem]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": (
                "The sentences of areas with their templates and values, in the same order, so "
                "a client can translate them."
            )
        },
    )
    hint_items: dict[str, list[ReadinessItem]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": (
                "The sentences of hints with their templates and values, in the same order, so "
                "a client can translate them."
            )
        },
    )


def config_value(config: ConfigDict, name: str, default: Any = None) -> Any:
    """Return a value of the configuration.

    Args:
        config: The configuration as the AEOZ application reports it.
        name: Dotted name of the configuration value, e.g. ``general.latitude``.
        default: Value to return if there is no such value.
    """
    value: Any = config
    for key in name.split("."):
        if not isinstance(value, Mapping) or key not in value:
            return default
        value = value[key]
    return value


def _is_empty(value: Any) -> bool:
    """Whether a configuration value is not set."""
    if isinstance(value, str):
        return value.strip() == ""
    return value is None or value == [] or value == {}


def _homeassistant_access(config: ConfigDict, name: str, addon: bool) -> list[str]:
    """Report what is still to do for reaching Home Assistant (``config.homeassistantaccess``).

    As an add-on the AEOZ application reaches Home Assistant through the Supervisor: a
    ``base_url`` or ``token`` is not needed then and would bypass it. Outside of an add-on both
    are needed.

    Args:
        config: The configuration as the AEOZ application reports it.
        name: Dotted name of the access settings, e.g. ``adapter.homeassistant``.
        addon: Whether the AEOZ application runs as a Home Assistant add-on.
    """
    base_url = config_value(config, f"{name}.base_url")
    token = config_value(config, f"{name}.token")
    if addon:
        if _is_empty(base_url) and _is_empty(token):
            return []
        return [
            ReadinessMessage(
                N_(
                    "The AEOZ application runs as a Home Assistant add-on and reaches Home "
                    "Assistant through the Supervisor: remove {name}.base_url and {name}.token."
                ),
                name=name,
            )
        ]
    if _is_empty(base_url):
        return [
            ReadinessMessage(
                N_(
                    "The AEOZ application does not run as a Home Assistant add-on: set "
                    "{name}.base_url and {name}.token."
                ),
                name=name,
            )
        ]
    return _missing(config, f"{name}.token")


def _missing(config: ConfigDict, *names: str) -> list[str]:
    """Report the configuration values of the given names that are not set or examples."""
    todo: list[str] = []
    for name in names:
        value = config_value(config, name)
        if _is_empty(value):
            todo.append(ReadinessMessage(N_("{name} is not set."), name=name))
        elif name in PLACEHOLDERS and value == PLACEHOLDERS[name]:
            todo.append(ReadinessMessage(N_("{name} is still the example value."), name=name))
    return todo


def _planes(config: ConfigDict) -> list[Mapping[str, Any]]:
    """Return the planes of the PV system."""
    planes = config_value(config, PV_PLANES) or []
    return [plane for plane in planes if isinstance(plane, Mapping)]


def _provider_requirements(config: ConfigDict, prediction: str, provider: str) -> list[str]:
    """Report the settings a provider needs that are not set."""
    todo: list[str] = []
    for name in PROVIDER_REQUIREMENTS.get(prediction, {}).get(provider, ()):
        if name == PV_PLANES:
            planes = _planes(config)
            if "peakpower" not in PLANE_REQUIREMENTS.get(provider, ("peakpower",)):
                # PVLib calculates the power from the module and inverter models
                if not planes:
                    todo.append(
                        ReadinessMessage(
                            N_("{provider} needs at least one plane in {planes}."),
                            provider=provider,
                            planes=PV_PLANES,
                        )
                    )
            elif not any(plane.get("peakpower") for plane in planes):
                todo.append(
                    ReadinessMessage(
                        N_("{provider} needs at least one plane with a peakpower in {planes}."),
                        provider=provider,
                        planes=PV_PLANES,
                    )
                )
        else:
            todo += _missing(config, name)
    return todo


def _device_ids(config: ConfigDict, kind: str) -> list[str]:
    """Return the ids of the configured devices of a kind, e.g. ``batteries``."""
    devices = config_value(config, f"devices.{kind}")
    return list(devices) if isinstance(devices, Mapping) else []


def check_location(config: ConfigDict, default_location: Optional[tuple[Any, Any]]) -> list[str]:
    """Report what is still to do for the location.

    Args:
        config: The configuration as the AEOZ application reports it.
        default_location: Default latitude and longitude; still having them is a todo.
    """
    latitude = config_value(config, "general.latitude")
    longitude = config_value(config, "general.longitude")
    if latitude is None or longitude is None:
        return [ReadinessMessage(N_("Latitude and longitude are not set."))]

    todo: list[str] = []
    if default_location == (latitude, longitude):
        todo.append(
            ReadinessMessage(
                N_(
                    "Latitude and longitude are still the default values "
                    "({latitude}, {longitude}). Set the location of your home."
                ),
                latitude=latitude,
                longitude=longitude,
            )
        )
    if not config_value(config, "general.timezone"):
        todo.append(
            ReadinessMessage(
                N_(
                    "EOS has no time zone for this location. Check latitude and longitude or "
                    "set {setting}."
                ),
                setting="general.timezone_override",
            )
        )
    return todo


def check_horizon(config: ConfigDict) -> list[str]:
    """Report what is still to do for the horizons and the energy management."""
    todo: list[str] = []
    algorithm = str(config_value(config, "optimization.algorithm", "")).lower()
    horizon_name = f"optimization.{algorithm}.horizon_hours"
    horizon = config_value(config, horizon_name)
    prediction = config_value(config, "prediction.hours")
    if isinstance(horizon, (int, float)) and (prediction is None or prediction < horizon):
        todo.append(
            ReadinessMessage(
                N_(
                    "prediction.hours ({prediction}) is shorter than {horizon_name} "
                    "({horizon}). Optimization runs fail until the predictions cover the "
                    "optimization horizon."
                ),
                prediction=prediction,
                horizon_name=horizon_name,
                horizon=horizon,
            )
        )
    if config_value(config, "ems.mode") == "DISABLED":
        todo.append(
            ReadinessMessage(
                N_(
                    "ems.mode is DISABLED: EOS does not run the energy management. Set it to "
                    "OPTIMIZATION to get a plan, or to PREDICTION to only update the predictions."
                )
            )
        )
    return todo


def check_pv(config: ConfigDict, addon: bool = False) -> list[str]:
    """Report what is still to do for the PV system.

    Args:
        config: The configuration as the AEOZ application reports it.
        addon: Whether the AEOZ application runs as a Home Assistant add-on.
    """
    provider = config_value(config, "pvforecast.provider")
    if not provider:
        return [
            ReadinessMessage(
                N_(
                    "No PV forecast provider is selected, but EOS can not plan without a PV "
                    "forecast. If you have no PV system, select PVForecastImport and import a "
                    "forecast of zeros."
                )
            )
        ]
    todo = _provider_requirements(config, "pvforecast", provider)
    plane_names = PLANE_REQUIREMENTS.get(provider, ())
    if provider == "PVForecastAkkudoktor" and (
        config_value(config, "pvforecast.akkudoktor.backend") == "local"
    ):
        plane_names = ()
    if plane_names:
        # The forecast is calculated for every plane
        for index, plane in enumerate(_planes(config)):
            missing = [name for name in plane_names if _is_empty(plane.get(name))]
            if missing:
                todo.append(
                    ReadinessMessage(
                        N_("Plane {index} of {planes} has no {fields}."),
                        index=index,
                        planes=PV_PLANES,
                        fields=", ".join(missing),
                    )
                )
    if provider == "PVForecastAdaptiveAkkudoktor":
        # Each plane learns from its own measurement, or all from the total
        total = config_value(config, "pvforecast.adaptive.total_measurement_key")
        keys = [
            plane.get("measurement_key") or f"plane_{index}"
            for index, plane in enumerate(_planes(config))
        ]
        if _is_empty(total) and any(not plane.get("measurement_key") for plane in _planes(config)):
            todo.append(
                ReadinessMessage(
                    N_(
                        "PVForecastAdaptiveAkkudoktor needs "
                        "pvforecast.adaptive.total_measurement_key, or a measurement_key for "
                        "each plane of {planes}."
                    ),
                    planes=PV_PLANES,
                )
            )
        if len(keys) != len(set(keys)) or (not _is_empty(total) and total in keys):
            todo.append(
                ReadinessMessage(
                    N_(
                        "The measurement keys of the planes in {planes} and "
                        "pvforecast.adaptive.total_measurement_key must be distinct."
                    ),
                    planes=PV_PLANES,
                )
            )
    if provider == "PVForecastPVNode" and _is_empty(
        config_value(config, "pvforecast.pvnode.site_id")
    ):
        if not any(
            all(
                plane.get(key) is not None
                for key in ("peakpower", "surface_tilt", "surface_azimuth")
            )
            for plane in _planes(config)
        ):
            todo.append(
                ReadinessMessage(
                    N_(
                        "PVForecastPVNode needs pvforecast.pvnode.site_id, or a plane with "
                        "peakpower, surface_tilt and surface_azimuth in {planes}."
                    ),
                    planes=PV_PLANES,
                )
            )
    if provider == "PVForecastHomeAssistant":
        todo += _homeassistant_access(config, "pvforecast.homeassistant", addon)
    return todo


def check_weather(config: ConfigDict) -> list[str]:
    """Report what is still to do for the weather forecast."""
    provider = config_value(config, "weather.provider")
    if not provider:
        return [ReadinessMessage(N_("No weather provider is selected."))]
    return _provider_requirements(config, "weather", provider)


def check_prices(config: ConfigDict) -> list[str]:
    """Report what is still to do for prices, fees and the feed-in tariff."""
    todo: list[str] = []
    provider = config_value(config, "elecprice.provider")
    if not provider:
        todo.append(
            ReadinessMessage(
                N_(
                    "No electricity price provider is selected. EOS needs the price of "
                    "electricity from the grid to optimize."
                )
            )
        )
    else:
        todo += _provider_requirements(config, "elecprice", provider)

    provider = config_value(config, "elecfee.provider")
    if provider:
        todo += _provider_requirements(config, "elecfee", provider)
        if provider == "ElecFeeFixed" and all(
            _is_empty(config_value(config, name)) for name in ELECFEE_FIXED_FEES
        ):
            todo.append(ReadinessMessage(N_("ElecFeeFixed is selected, but no fee is set.")))

    provider = config_value(config, "feedintariff.provider")
    if provider:
        todo += _provider_requirements(config, "feedintariff", provider)
    # Tibber prices and feed-in share their access token: report it once
    return list(dict.fromkeys(todo))


def hint_prices(config: ConfigDict) -> list[str]:
    """Advise on the optional settings of prices: a feed-in tariff is not needed to plan."""
    if config_value(config, "feedintariff.provider"):
        return []
    return [
        ReadinessMessage(
            N_(
                "No feed-in tariff provider is selected, so EOS plans with a feed-in tariff of "
                "0. Select one if you are paid for the energy you feed into the grid."
            )
        )
    ]


def check_load(config: ConfigDict) -> list[str]:
    """Report what is still to do for the load forecast."""
    provider = config_value(config, "load.provider")
    if not provider:
        return [
            ReadinessMessage(
                N_(
                    "No load provider is selected. EOS needs a forecast of your consumption to "
                    "optimize."
                )
            )
        ]
    todo = _provider_requirements(config, "load", provider)
    # The meter readings come from the measurement or from the control adapter.
    if provider == "LoadAkkudoktorAdjusted" and all(
        _is_empty(config_value(config, name))
        for name in ("measurement.load_emr_keys", "adapter.control.load_emr_data_keys")
    ):
        todo.append(
            ReadinessMessage(
                N_(
                    "No load meter readings are configured (measurement.load_emr_keys or "
                    "adapter.control.load_emr_data_keys)."
                )
            )
        )
    return todo


def check_devices(config: ConfigDict) -> list[str]:
    """Report what is still to do for the devices."""
    if not any(
        _device_ids(config, kind) for kind in ("batteries", "electric_vehicles", "home_appliances")
    ):
        return [
            ReadinessMessage(
                N_(
                    "No battery, electric vehicle or home appliance is configured, so there is "
                    "nothing EOS can schedule."
                )
            )
        ]
    # The packaged profiles are generic: the unit has to give its size
    todo: list[str] = []
    for kind, setting in (
        ("batteries", "nominal_capacity_wh"),
        ("electric_vehicles", "nominal_capacity_wh"),
        ("inverters", "nominal_power_w"),
    ):
        devices = config_value(config, f"devices.{kind}") or {}
        for device_id, device in devices.items():
            if isinstance(device, Mapping) and device.get(f"effective_{setting}") is None:
                todo.append(
                    ReadinessMessage(
                        N_(
                            "{device_id} has no {setting}: its profile does not give one. Set "
                            "profile_adjustment.{setting}, or select a profile that has it."
                        ),
                        device_id=device_id,
                        setting=setting,
                    )
                )

    # The planning needs an inverter, and each battery exactly one inverter
    inverters = config_value(config, "devices.inverters")
    inverters = inverters if isinstance(inverters, Mapping) else {}
    if not inverters:
        todo.append(
            ReadinessMessage(
                N_(
                    "No inverter is configured. EOS needs one to plan the energy flows of PV, "
                    "battery and grid."
                )
            )
        )
    batteries = _device_ids(config, "batteries")
    attached: dict[str, list[str]] = {}
    for inverter_id, inverter in inverters.items():
        battery_id = inverter.get("battery_id") if isinstance(inverter, Mapping) else None
        if battery_id is None:
            continue
        if battery_id not in batteries:
            todo.append(
                ReadinessMessage(
                    N_(
                        "{inverter_id} refers to battery {battery_id}, which is not configured "
                        "in devices.batteries."
                    ),
                    inverter_id=inverter_id,
                    battery_id=battery_id,
                )
            )
        attached.setdefault(battery_id, []).append(inverter_id)
    for battery_id in batteries:
        if battery_id not in attached:
            todo.append(
                ReadinessMessage(
                    N_("{battery_id} has no inverter: set battery_id of an inverter to it."),
                    battery_id=battery_id,
                )
            )
        elif len(attached[battery_id]) > 1:
            todo.append(
                ReadinessMessage(
                    N_(
                        "{battery_id} has more than one inverter ({inverters}). "
                        'See "Several inverters at one battery" in the documentation.'
                    ),
                    battery_id=battery_id,
                    inverters=", ".join(attached[battery_id]),
                )
            )
    return todo


def check_measurements(config: ConfigDict) -> list[str]:
    """Report what is still to do for measurements and the home automation."""
    providers = config_value(config, "adapter.provider") or []
    device_ids = [
        device_id
        for kind in ("batteries", "electric_vehicles")
        for device_id in _device_ids(config, kind)
    ]
    if not providers:
        if device_ids:
            return [
                ReadinessMessage(
                    N_(
                        "No adapter is selected, so no source for the state of charge of "
                        "{devices} is known. Select an adapter, or make sure your own system "
                        "sends the state of charge with PUT /v1/measurement/value."
                    ),
                    devices=", ".join(device_ids),
                )
            ]
        return [
            ReadinessMessage(
                N_(
                    "No adapter is selected, so no source for the state of charge is known. "
                    "Select an adapter, or make sure your own system sends the state of charge "
                    "with PUT /v1/measurement/value."
                )
            )
        ]
    # The mapping of the Home Assistant adapter is checked in its own area
    return []


def _adapter_selected(config: ConfigDict, provider_id: str) -> bool:
    """Whether the adapter with this provider id is selected in ``adapter.provider``."""
    return provider_id in (config_value(config, "adapter.provider") or [])


def _homeassistant_mapped_keys(config: ConfigDict) -> set[str]:
    """Return the device measurement keys the Home Assistant adapter maps to an entity."""
    entity_ids = config_value(config, "adapter.homeassistant.device_measurement_entity_ids")
    entity_ids = entity_ids if isinstance(entity_ids, Mapping) else {}
    registered = set(config_value(config, "devices.measurement_keys") or [])
    # Legacy keys with underscores are mapped as the adapter does
    return {
        _resolve_measurement_key(key, registered)
        for key, entity_id in entity_ids.items()
        if entity_id
    }


def _resolve_measurement_key(key: str, registered: set[str]) -> str:
    """Resolve a legacy key with underscores to one registered device measurement key.

    The same as the Home Assistant adapter does, see
    ``HomeAssistantAdapter._resolve_device_measurement_key``.
    """
    if key in registered:
        return key
    aliases = {name for name in registered if name.replace("-", "_") == key}
    return next(iter(aliases)) if len(aliases) == 1 else key


def check_homeassistant(config: ConfigDict, addon: bool) -> list[str]:
    """Report what is still to do for the Home Assistant adapter.

    Nothing is to do if the Home Assistant adapter is not selected.

    Args:
        config: The configuration as the AEOZ application reports it.
        addon: Whether the AEOZ application runs as a Home Assistant add-on.
    """
    if not _adapter_selected(config, "HomeAssistant"):
        return []

    todo = _homeassistant_access(config, "adapter.homeassistant", addon)

    mapped = _homeassistant_mapped_keys(config)
    for kind in ("batteries", "electric_vehicles"):
        for device_id in _device_ids(config, kind):
            key = f"{device_id}-soc-factor"
            if key not in mapped:
                todo.append(
                    ReadinessMessage(
                        N_(
                            "No Home Assistant entity is set for the state of charge of "
                            "{device_id} ({key}) in "
                            "adapter.homeassistant.device_measurement_entity_ids."
                        ),
                        device_id=device_id,
                        key=key,
                    )
                )

    if _is_empty(config_value(config, "adapter.homeassistant.device_instruction_entity_ids")):
        todo.append(
            ReadinessMessage(
                N_(
                    "adapter.homeassistant.device_instruction_entity_ids is not set, so EOS "
                    "writes no instructions to Home Assistant and your automations get nothing "
                    "to act on."
                )
            )
        )
    return todo


# Settings of the control adapter that name readings of the controllers ``<device_id>:<key>``
CONTROL_DATA_KEY_LISTS = tuple(
    f"adapter.control.{role}_emr_data_keys"
    for role in ("load", "pv_production", "grid_import", "grid_export")
)
CONTROL_DEVICE_MEASUREMENTS = "adapter.control.device_measurement_data_keys"


def _control_data_keys(config: ConfigDict) -> dict[str, list[str]]:
    """Return the shared data keys the control adapter settings name, by setting."""
    keys: dict[str, list[str]] = {}
    for name in CONTROL_DATA_KEY_LISTS:
        value = config_value(config, name)
        keys[name] = [str(key) for key in value] if isinstance(value, list) else []
    measurements = config_value(config, CONTROL_DEVICE_MEASUREMENTS)
    keys[CONTROL_DEVICE_MEASUREMENTS] = (
        [str(key) for key in measurements.values()] if isinstance(measurements, Mapping) else []
    )
    return keys


def check_control(config: ConfigDict) -> list[str]:
    """Report what is still to do for the control adapter.

    Nothing is to do if the control adapter is not selected.

    Args:
        config: The configuration as the AEOZ application reports it.
    """
    if not _adapter_selected(config, "Control"):
        return []
    controllers = config_value(config, "adapter.control.controllers")
    device_ids = set(controllers) if isinstance(controllers, Mapping) else set()
    if not device_ids:
        return [
            ReadinessMessage(
                N_(
                    "No device controller is configured in adapter.control.controllers, so the "
                    "control adapter has nothing to read or control."
                )
            )
        ]
    todo: list[str] = []
    for name, keys in _control_data_keys(config).items():
        for key in keys:
            device_id = key.split(":", 1)[0]
            if device_id not in device_ids:
                todo.append(
                    ReadinessMessage(
                        N_(
                            "{name} names {key}, but there is no device controller "
                            "{device_id} in adapter.control.controllers."
                        ),
                        name=name,
                        key=key,
                        device_id=device_id,
                    )
                )
    return todo


def hint_control(config: ConfigDict) -> list[str]:
    """Advise on the state of charge no controller feeds; it may come from another source.

    A state of charge the Home Assistant adapter maps, if it is selected, needs no hint.

    Args:
        config: The configuration as the AEOZ application reports it.
    """
    if not _adapter_selected(config, "Control"):
        return []
    measurements = config_value(config, CONTROL_DEVICE_MEASUREMENTS)
    fed_measurement_keys = set(measurements) if isinstance(measurements, Mapping) else set()
    if _adapter_selected(config, "HomeAssistant"):
        fed_measurement_keys |= _homeassistant_mapped_keys(config)
    hints: list[str] = []
    for kind in ("batteries", "electric_vehicles"):
        for device_id in _device_ids(config, kind):
            key = f"{device_id}-soc-factor"
            if key not in fed_measurement_keys:
                hints.append(
                    ReadinessMessage(
                        N_(
                            "No device controller feeds the state of charge of {device_id} "
                            "({key}); map it in {name} unless another adapter or your own "
                            "system sends it."
                        ),
                        device_id=device_id,
                        key=key,
                        name=CONTROL_DEVICE_MEASUREMENTS,
                    )
                )
    return hints


def config_readiness(
    config: ConfigDict,
    *,
    default_location: Optional[tuple[Any, Any]],
    addon: bool,
) -> ConfigReadiness:
    """Report what EOS still needs, by area.

    Args:
        config: The configuration as the AEOZ application reports it.
        default_location: Default latitude and longitude of the configuration.
        addon: Whether the AEOZ application runs as a Home Assistant add-on.
    """
    checks: dict[str, Callable[[], list[str]]] = {
        "location": lambda: check_location(config, default_location),
        "horizon": lambda: check_horizon(config),
        "pv": lambda: check_pv(config, addon),
        "weather": lambda: check_weather(config),
        "prices": lambda: check_prices(config),
        "load": lambda: check_load(config),
        "devices": lambda: check_devices(config),
        "control": lambda: check_control(config),
        "measurements": lambda: check_measurements(config),
        "homeassistant": lambda: check_homeassistant(config, addon),
    }
    areas = {area: check() for area, check in checks.items()}
    hints: dict[str, list[str]] = {area: [] for area in areas}
    hints["prices"] = hint_prices(config)
    hints["control"] = hint_control(config)
    return ConfigReadiness(
        ready=not any(areas.values()),
        areas=areas,
        hints=hints,
        area_items=readiness_items(areas),
        hint_items=readiness_items(hints),
    )
