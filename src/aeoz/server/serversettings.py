"""Server Settings Module."""

import re
from typing import Optional

from aeoz.applications.aeoz.aeozsettings import AEOZServerSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field, field_validator

_HOST_NAME = r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?"


class ServerCommonSettings(SettingsBaseModel):
    """Server configuration shared by the AEOZ application and AEOZdash."""

    trusted_hosts: Optional[list[str]] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
            "description": (
                "Host names that the AEOZ application and AEOZdash may be reached by, as "
                "protection against DNS rebinding. Defaults to None: no check. With a list, "
                "requests to any other host name are refused. IP addresses, localhost, the "
                "computer or container name, the configured server hosts and public URL hosts "
                "are always allowed. List other names in use, such as a Home Assistant Ingress "
                "host or Docker service name."
            ),
            "examples": [None, ["homeassistant.local", "aeoz"]],
        },
    )
    frame_ancestors: Optional[list[str]] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
            "description": (
                "Origins of pages that may show the AEOZ application or AEOZdash in a frame, "
                "as protection against clickjacking. Defaults to None: every page. With a list, "
                "browsers allow the same origin and the listed origins."
            ),
            "examples": [None, ["http://homeassistant.local:8123"]],
        },
    )

    aeoz: AEOZServerSettings = Field(
        default_factory=AEOZServerSettings,
        json_schema_extra={"description": "Settings of the AEOZ application server."},
    )

    aeozdash: AEOZdashServerSettings = Field(
        default_factory=AEOZdashServerSettings,
        json_schema_extra={"description": "AEOZdash settings."},
    )

    @field_validator("trusted_hosts")
    @classmethod
    def validate_trusted_hosts(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        """Require host names without schemes, paths or wildcard syntax."""
        for host in value or []:
            if not re.fullmatch(rf"{_HOST_NAME}(?::[0-9]{{1,5}})?", host):
                raise ValueError(
                    f"Not a host name such as 'homeassistant.local': '{host}'. Enter it without "
                    "scheme, path and wildcard. IP addresses need no entry."
                )
        return value

    @field_validator("frame_ancestors")
    @classmethod
    def validate_frame_ancestors(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        """Require HTTP(S) origins without paths or wildcard syntax."""
        for origin in value or []:
            match = re.fullmatch(rf"https?://{_HOST_NAME}(?::([0-9]{{1,5}}))?", origin)
            if not match or not 0 < int(match[1] or 80) <= 65535:
                raise ValueError(
                    f"Not an origin such as 'http://homeassistant.local:8123': '{origin}'. Enter "
                    "it without path and wildcard. IPv6 addresses are not supported here."
                )
        return value
