"""Settings of the independent AEOZ applications.

The settings of the AEOZ application and of AEOZdash that are not server settings. Server
settings are in ``server/aeoz`` and ``server/aeozdash``.

Kept in an extra module to avoid cyclic dependencies on package import.
"""

from aeoz.applications.aeoz.aeozsettings import AEOZCommonSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashCommonSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field


class ApplicationsCommonSettings(SettingsBaseModel):
    """AEOZ applications configuration."""

    aeoz: AEOZCommonSettings = Field(
        default_factory=AEOZCommonSettings,
        json_schema_extra={"description": "AEOZ application settings."},
    )

    aeozdash: AEOZdashCommonSettings = Field(
        default_factory=AEOZdashCommonSettings,
        json_schema_extra={"description": "AEOZdash settings."},
    )
