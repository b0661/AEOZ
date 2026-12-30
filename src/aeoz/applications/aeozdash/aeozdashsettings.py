"""Settings for AEOZdash.

- ``AEOZdashSettings``: the AEOZdash configuration, the settings only AEOZdash uses. AEOZdash
  keeps it itself, in its user data directory (``aeozdashconfig``, ADR 0022).
- ``AEOZdashServerSettings``: where AEOZdash is served. Part of the configuration of the AEOZ
  application (``server/aeozdash``), which starts AEOZdash and redirects to it.

Kept in an extra module to avoid cyclic dependencies on package import.
"""

from typing import Annotated, Any, Literal, Optional
from urllib.parse import urlsplit

from aeoz.config.configabc import SettingsBaseModel, is_home_assistant_addon
from aeoz.core.pydantic import ConfigDict, Field, StringConstraints, field_validator
from aeoz.server.server import (
    get_default_host,
    get_default_port,
    validate_ip_or_hostname,
)

# Settings key prefix of an EMS plan command (operation mode), e.g. "mode_SELF_CONSUMPTION"
AEOZDASH_MODE_KEY_PREFIX = "mode_"
AEOZDASH_ALIAS_MAX_LEN = 32
AEOZDASH_LINE_WIDTH_MAX = 5

HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
Alias = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=AEOZDASH_ALIAS_MAX_LEN)
]
LineWidth = Annotated[int, Field(ge=1, le=AEOZDASH_LINE_WIDTH_MAX)]


class AEOZdashPlanSettings(SettingsBaseModel):
    """AEOZdash plan page settings.

    Keys are the columns of the optimization solution chart (e.g. ``battery1_soc_factor``)
    or EMS plan commands (operation modes) with the prefix ``mode_``
    (e.g. ``mode_SELF_CONSUMPTION``). A command applies to the plan timeline and to the
    operation mode factor columns of all devices. Only choices of the user are stored,
    everything else uses the defaults of AEOZdash.
    """

    # A misspelt setting in an edited or uploaded file is refused, not ignored.
    model_config = ConfigDict(extra="forbid")

    visible: dict[str, bool] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Visibility of solution chart columns and commands.",
            "examples": [{"grid_feedin_energy_wh": False}],
        },
    )
    alias: dict[str, Alias] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Display names of solution chart columns and commands.",
            "examples": [{"mode_SELF_CONSUMPTION": "Self consumption"}],
        },
    )
    color: dict[str, HexColor] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Colors of solution chart columns and commands (#RRGGBB).",
            "examples": [{"battery1_soc_factor": "#DAA520"}],
        },
    )
    style: dict[str, Literal["line", "bar"]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Chart type of solution chart columns and commands.",
            "examples": [{"pvforecast_ac_energy_wh": "bar"}],
        },
    )
    width: dict[str, LineWidth] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Line width (1..5) of solution chart columns and commands.",
            "examples": [{"loadforecast_energy_wh": 3}],
        },
    )
    line_dash: dict[str, Literal["solid", "dashed", "dotted"]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Line dash of solution chart columns and commands.",
            "examples": [{"elec_price_amt_kwh": "dotted"}],
        },
    )
    device_alias: dict[str, Alias] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": "Display names of devices (device id -> name) on the plan page.",
            "examples": [{"battery1": "House battery"}],
        },
    )
    plan_table_open: bool = Field(
        default=False,
        json_schema_extra={
            "description": "Energy management plan table open on page load. Defaults to False."
        },
    )
    energy_kwh: bool = Field(
        default=True,
        json_schema_extra={
            "description": "Energy in kWh instead of Wh in the solution chart. Defaults to True."
        },
    )
    factor_percent: bool = Field(
        default=True,
        json_schema_extra={
            "description": "Factors in % instead of 0.0..1.0 in the solution chart. Defaults to True."
        },
    )
    price_minor_unit: bool = Field(
        default=True,
        json_schema_extra={
            "description": (
                "Electricity price in the minor unit of the currency per kWh (e.g. ct/kWh for "
                "EUR, Rp./kWh for CHF) instead of currency/kWh in the solution chart. Has no "
                "effect for currencies without a minor unit. Defaults to True."
            )
        },
    )


def _public_url(value: Optional[str], setting: str) -> Optional[str]:
    """Validate a browser-facing base URL and strip trailing slashes."""
    if value is None:
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or "?" in value
        or "#" in value
        or "\\" in value
        or any(character.isspace() or ord(character) < 32 for character in value)
    ):
        raise ValueError(f"{setting} must be an absolute HTTP(S) base URL.")
    # Accessing port also validates its numeric range.
    if parsed.port == 0:
        raise ValueError(f"{setting} port must be positive.")
    return value.rstrip("/")


class AEOZdashLinkSettings(SettingsBaseModel):
    """Public addresses used by the browser."""

    model_config = ConfigDict(extra="forbid")
    aeoz_public_url: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": "Public base URL of the AEOZ application for the footer link.",
            "diagnostics": "omit",
        },
    )

    @field_validator("aeoz_public_url")
    @classmethod
    def validate_public_url(cls, value: Optional[str]) -> Optional[str]:
        """Accept a base URL with an optional proxy prefix."""
        return _public_url(value, "aeoz_public_url")


class AEOZdashSettings(SettingsBaseModel):
    """The AEOZdash configuration: the settings only AEOZdash uses.

    AEOZdash keeps it in ``AEOZdash.config.json`` in its user data directory (ADR 0022). The
    settings where AEOZdash is served stay in the configuration of the AEOZ application
    (``server/aeozdash``).
    """

    # A misspelt setting in an edited or uploaded file is refused, not ignored.
    model_config = ConfigDict(extra="forbid")

    version: str = Field(
        default="",
        json_schema_extra={
            "description": "AEOZ version that wrote the file. Set when AEOZdash writes it."
        },
    )
    links: AEOZdashLinkSettings = Field(default_factory=AEOZdashLinkSettings)
    plan: AEOZdashPlanSettings = Field(
        default_factory=AEOZdashPlanSettings,
        json_schema_extra={"description": "Plan page settings."},
    )


class AEOZdashServerSettings(SettingsBaseModel):
    """AEOZ Dasboard Server Settings."""

    host: str = Field(
        default=get_default_host(),
        json_schema_extra={
            "diagnostics": "omit",
            "description": "AEOZdash IP address. Defaults to the IP address of the AEOZ application.",
            "examples": ["127.0.0.1", "localhost"],
        },
    )
    port: int = Field(
        default=get_default_port() + 1,
        json_schema_extra={
            "diagnostics": "omit",
            "description": "AEOZdash IP port number. Defaults to 8604.",
            "examples": [
                8604,
            ],
        },
    )
    public_url: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
            "description": (
                "Public AEOZdash base URL for redirects and error-page links, "
                "including an optional proxy path prefix. Set this for reverse proxies or mapped "
                "ports; it does not change the bind address. Without it, direct access uses the "
                "request host and AEOZdash port. Raw forwarded headers are not used."
            ),
            "examples": ["https://energy.example.com/dashboard"],
        },
    )

    @field_validator("public_url")
    @classmethod
    def validate_public_url(cls, value: Optional[str]) -> Optional[str]:
        """Require an absolute HTTP(S) base URL without credentials or query data."""
        return _public_url(value, "AEOZdash public URL")

    @field_validator("host", mode="before")
    def validate_host(cls, value: Optional[str]) -> Optional[str]:
        if isinstance(value, str):
            value = validate_ip_or_hostname(value)
        return value

    @field_validator("port", mode="before")
    def validate_port(cls, value: Any) -> int:
        default_port = get_default_port() + 1
        if value is None:
            return default_port
        value = int(value)
        if is_home_assistant_addon() and value != default_port:
            raise ValueError(
                f"AEOZdash port number `{default_port}` for Home Assistant add-on can not be changed."
            )
        if not (1024 <= value <= 49151):
            raise ValueError("AEOZdash port number must be between 1024 and 49151.")
        return value
