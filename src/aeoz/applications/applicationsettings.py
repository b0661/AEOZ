"""Settings of the independent AEOZ applications in the configuration of the AEOZ application.

The settings of the AEOZ application that are not server settings. Server settings are in
``server/aeoz`` and ``server/aeozdash``. AEOZdash keeps its own settings itself, in the AEOZdash
configuration (ADR 0022).

Kept in an extra module to avoid cyclic dependencies on package import.
"""

from aeoz.applications.aeoz.aeozsettings import AEOZCommonSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field


class ApplicationsCommonSettings(SettingsBaseModel):
    """AEOZ applications configuration."""

    aeoz: AEOZCommonSettings = Field(
        default_factory=AEOZCommonSettings,
        json_schema_extra={"description": "AEOZ application settings."},
    )
