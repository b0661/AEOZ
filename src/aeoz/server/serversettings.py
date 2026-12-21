"""Server Settings Module."""

from aeoz.applications.aeoz.aeozsettings import AEOZServerSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field


class ServerCommonSettings(SettingsBaseModel):
    """Server Configuration."""

    aeoz: AEOZServerSettings = Field(
        default_factory=AEOZServerSettings,
        json_schema_extra={"description": "Settings of the AEOZ application server."},
    )

    aeozdash: AEOZdashServerSettings = Field(
        default_factory=AEOZdashServerSettings,
        json_schema_extra={"description": "AEOZdash settings."},
    )
