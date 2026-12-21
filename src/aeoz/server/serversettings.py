"""Server Settings Module."""

from aeoz.applications.aeoz.aeozsettings import AEOZServerSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field


class ServerCommonSettings(SettingsBaseModel):
    """Server Configuration."""

    aeoz: AEOZServerSettings = Field(
        default_factory=AEOZServerSettings,
        json_schema_extra={"description": "AEOZ energy optimization system (EOS) server settings."},
    )

    aeozdash: AEOZdashServerSettings = Field(
        default_factory=AEOZdashServerSettings,
        json_schema_extra={"description": "AEOZdash settings."},
    )
