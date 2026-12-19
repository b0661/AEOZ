"""Server Settings Module."""

import sys
from typing import Any, Optional
from urllib.parse import urlsplit

try:
    # Only available on Linux/Unix type systems
    import grp
    import pwd
except ModuleNotFoundError:
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]


from aeoz.applications.aeoz.aeozsettings import AEOZServerSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.config.configabc import SettingsBaseModel, is_home_assistant_addon
from aeoz.core.pydantic import Field, field_validator
from aeoz.server.server import (
    get_default_host,
    get_default_port,
    validate_ip_or_hostname,
    validate_mdns_host,
)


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

    host: str = Field(
        default=get_default_host(),
        json_schema_extra={
            "description": "EOS server IP address. Defaults to 127.0.0.1.",
            "examples": ["127.0.0.1", "localhost"],
        },
    )
    port: int = Field(
        default=get_default_port(),
        json_schema_extra={
            "description": "EOS server IP port number. Defaults to 8603.",
            "examples": [
                8603,
            ],
        },
    )
    verbose: Optional[bool] = Field(
        default=False, json_schema_extra={"description": "Enable debug output"}
    )
    startup_eosdash: Optional[bool] = Field(
        default=True,
        json_schema_extra={"description": "EOS server to start EOSdash server. Defaults to True."},
    )
    eosdash_host: str = Field(
        default=get_default_host(),
        json_schema_extra={
            "description": "EOSdash server IP address. Defaults to EOS server IP address.",
            "examples": ["127.0.0.1", "localhost"],
        },
    )
    eosdash_port: int = Field(
        default=get_default_port() + 1,
        json_schema_extra={
            "description": "EOSdash server IP port number. Defaults to 8604.",
            "examples": [
                8604,
            ],
        },
    )
    eosdash_public_url: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "Public EOSdash base URL for redirects and error-page links, including an "
                "optional proxy path prefix. Set this for reverse proxies or mapped ports; "
                "it does not change the bind address. Without it, direct access uses the "
                "request host and EOSdash port. Raw forwarded headers are not used."
            ),
            "examples": ["https://energy.example.com/dashboard"],
        },
    )
    eosdash_supervise_interval_sec: int = Field(
        default=10,
        json_schema_extra={
            "description": "Supervision interval for EOS server to supervise EOSdash [seconds].",
            "examples": [
                10,
            ],
        },
    )
    run_as_user: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "The name of the target user to switch to. If ``None`` (default), the current "
                "effective user is used and no privilege change is attempted."
            ),
            "examples": [
                None,
                "user",
            ],
        },
    )
    reload: Optional[bool] = Field(
        default=False,
        json_schema_extra={
            "description": (
                "Enable server auto-reload for debugging or development. Default is False. "
                "Monitors the package directory for changes and reloads the server."
            ),
            "examples": [
                True,
            ],
        },
    )

    mdns_enabled: bool = Field(
        default=False,
        json_schema_extra={
            "description": (
                "Announce the EOS server via mDNS/DNS-SD (Zeroconf) as `_aeoz._tcp`, so clients "
                "on the local network find it. Defaults to False: nothing is announced and no "
                "mDNS socket (UDP port 5353) is opened. Switched on, the EOS server announces only "
                "an address it listens on, never the loopback address (127.0.0.1, the "
                "default `host`): with `host` 0.0.0.0 or :: only the address of the network "
                "interface of the default route. It joins the mDNS multicast group and multicasts "
                "only on the interface of the announced address; its socket on UDP port 5353 is "
                "bound to all addresses, so allow that port in a host firewall only on that "
                "interface. A failing "
                "announcement is logged, retried and does not stop the EOS server. Changes take "
                "effect after a restart of the EOS server."
            ),
            "examples": [False, True],
        },
    )
    mdns_host: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "IP address to announce via mDNS instead of the detected one. Defaults to "
                "None: the address the EOS server listens on (`host`), or for 0.0.0.0 and :: the "
                "address of the default route. Set it if clients reach the EOS server on another "
                "address, e.g. a local reverse proxy on the same port. If it is not an address "
                "of this host, mDNS uses only the interface of `host` (of the default route "
                "for 0.0.0.0 and ::), and announces nothing if `host` is a loopback address. "
                "Multicast still has to reach the network: a Docker bridge network does not "
                "forward it. Changes take effect after a restart of the EOS server."
            ),
            "examples": [None, "198.51.100.10"],
        },
    )

    @field_validator("mdns_host")
    @classmethod
    def check_mdns_host(cls, value: Optional[str]) -> Optional[str]:
        """Require an IP address that other hosts can reach, or None."""
        return validate_mdns_host(value)

    @field_validator("eosdash_public_url")
    @classmethod
    def validate_eosdash_public_url(cls, value: Optional[str]) -> Optional[str]:
        """Require an absolute HTTP(S) base URL without credentials or query data."""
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
            raise ValueError("EOSdash public URL must be an absolute HTTP(S) base URL.")
        # Accessing port also validates its numeric range.
        if parsed.port == 0:
            raise ValueError("EOSdash public URL port must be positive.")
        return value.rstrip("/")

    @field_validator("host", "eosdash_host", mode="before")
    def validate_server_host(cls, value: Optional[str]) -> Optional[str]:
        if isinstance(value, str):
            value = validate_ip_or_hostname(value)
        return value

    @field_validator("port", mode="before")
    def validate_server_port(cls, value: Any) -> int:
        default_port = get_default_port()
        if value is None:
            return default_port
        value = int(value)
        if is_home_assistant_addon() and value != default_port:
            raise ValueError(
                f"Server port number `{default_port}` for Home Assistant add-on can not be changed."
            )
        if not (1024 <= value <= 49151):
            raise ValueError("Server port number must be between 1024 and 49151.")
        return value

    @field_validator("eosdash_port", mode="before")
    def validate_eosdash_port(cls, value: Any) -> int:
        default_port = get_default_port() + 1
        if value is None:
            return default_port
        value = int(value)
        if is_home_assistant_addon() and value != default_port:
            raise ValueError(
                f"EOSdash port number `{default_port}` for Home Assistant add-on can not be changed."
            )
        if not (1024 <= value <= 49151):
            raise ValueError("EOSdash port number must be between 1024 and 49151.")
        return value

    @field_validator("run_as_user")
    def validate_user(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            if pwd is None:
                raise ValueError(f"User privilege switching is not supported on `{sys.platform}`.")
            # Resolve target user info
            try:
                pw_record = pwd.getpwnam(value)
            except KeyError:
                raise ValueError(f"User '{value}' does not exist.")
        return value
