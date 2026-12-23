from typing import Optional, Union

from aeoz.adapter.adapterabc import AdapterContainer
from aeoz.adapter.control import (
    ControlAdapter,
    ControlAdapterCommonSettings,
)
from aeoz.adapter.homeassistant import (
    HomeAssistantAdapter,
    HomeAssistantAdapterCommonSettings,
)
from aeoz.adapter.mqtt import MQTTAdapter, MQTTAdapterCommonSettings
from aeoz.adapter.nodered import NodeREDAdapter, NodeREDAdapterCommonSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field, computed_field, field_validator


class AdapterCommonSettings(SettingsBaseModel):
    """Adapter Configuration."""

    provider: Optional[list[str]] = Field(
        default=None,
        json_schema_extra={
            "description": ("List of adapter provider id(s) of provider(s) to be used."),
            "examples": [
                ["HomeAssistant"],
                ["Control", "HomeAssistant", "NodeRED"],
                ["HomeAssistant", "MQTT"],
            ],
        },
    )

    control: ControlAdapterCommonSettings = Field(
        default_factory=ControlAdapterCommonSettings,
        json_schema_extra={"description": "Device control adapter settings."},
    )

    homeassistant: HomeAssistantAdapterCommonSettings = Field(
        default_factory=HomeAssistantAdapterCommonSettings,
        json_schema_extra={"description": "Home Assistant adapter settings."},
    )

    nodered: NodeREDAdapterCommonSettings = Field(
        default_factory=NodeREDAdapterCommonSettings,
        json_schema_extra={"description": "NodeRED adapter settings."},
    )

    mqtt: MQTTAdapterCommonSettings = Field(
        default_factory=MQTTAdapterCommonSettings,
        json_schema_extra={"description": "MQTT adapter settings."},
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def providers(self) -> list[str]:
        """Available adapter provider ids."""
        adapter_provider_ids = [provider.provider_id() for provider in adapter_providers()]
        return adapter_provider_ids

    # Validators
    @field_validator("provider", mode="after")
    @classmethod
    def validate_provider(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        if value is None:
            return value
        adapter_provider_ids = [provider.provider_id() for provider in adapter_providers()]
        for provider_id in value:
            if provider_id not in adapter_provider_ids:
                raise ValueError(
                    f"Provider '{value}' is not a valid adapter provider: {adapter_provider_ids}."
                )
        return value


# Initialize adapter providers, all are singletons.
homeassistant_adapter = HomeAssistantAdapter()
control_adapter = ControlAdapter()
nodered_adapter = NodeREDAdapter()
mqtt_adapter = MQTTAdapter()


def adapter_providers() -> list[
    Union["ControlAdapter", "HomeAssistantAdapter", "NodeREDAdapter", "MQTTAdapter"]
]:
    """Return list of adapter providers."""
    global homeassistant_adapter, inverter_adapter, nodered_adapter, mqtt_adapter

    return [
        control_adapter,
        homeassistant_adapter,
        nodered_adapter,
        mqtt_adapter,
    ]


class Adapter(
    AdapterContainer[ControlAdapter | HomeAssistantAdapter | NodeREDAdapter | MQTTAdapter]
):
    """Adapter container to manage multiple adapter providers."""

    providers: list[
        Union[
            ControlAdapter,
            HomeAssistantAdapter,
            NodeREDAdapter,
            MQTTAdapter,
        ]
    ] = Field(
        default_factory=adapter_providers,
        json_schema_extra={"description": "List of adapter providers"},
    )
