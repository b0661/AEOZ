"""Settings of the AEOZ application."""

import sys
from typing import Any, Optional

try:
    # Only available on Linux/Unix type systems
    import grp
    import pwd
except ModuleNotFoundError:
    grp = None  # type: ignore[assignment]
    pwd = None  # type: ignore[assignment]


from aeoz.config.configabc import SettingsBaseModel, is_home_assistant_addon
from aeoz.core.pydantic import Field, field_validator
from aeoz.server.server import (
    get_default_host,
    get_default_port,
    validate_ip_or_hostname,
    validate_mdns_host,
)


class AEOZCommonSettings(SettingsBaseModel):
    """AEOZ application settings.

    Settings of the AEOZ application that are not server settings. Server settings are in
    ``server/aeoz``. There are none yet.
    """


class AEOZServerSettings(SettingsBaseModel):
    """Server settings of the AEOZ application (``server/aeoz``)."""

    host: str = Field(
        default=get_default_host(),
        json_schema_extra={
            "diagnostics": "omit",
            "description": "AEOZ application IP address. Defaults to 127.0.0.1.",
            "examples": ["127.0.0.1", "localhost"],
        },
    )
    port: int = Field(
        default=get_default_port(),
        json_schema_extra={
            "diagnostics": "omit",
            "description": "AEOZ application IP port number. Defaults to 8603.",
            "examples": [
                8603,
            ],
        },
    )
    public_url: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
            "description": (
                "Public base URL of the AEOZ application for browser-origin checks behind a "
                "reverse proxy. Set this when the proxy rewrites the host."
            ),
            "examples": ["https://energy.example.com/api"],
        },
    )
    verbose: Optional[bool] = Field(
        default=False, json_schema_extra={"description": "Enable debug output"}
    )
    startup_aeozdash: Optional[bool] = Field(
        default=True,
        json_schema_extra={"description": "AEOZ application starts AEOZdash. Defaults to True."},
    )
    aeozdash_supervise_interval_sec: int = Field(
        default=10,
        json_schema_extra={
            "description": "Supervision interval of the AEOZ application to supervise AEOZdash [seconds].",
            "examples": [
                10,
            ],
        },
    )
    run_as_user: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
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
                "Announce the AEOZ application via mDNS/DNS-SD (Zeroconf) as `_aeoz._tcp`, so clients "
                "on the local network find it. Defaults to False: nothing is announced and no "
                "mDNS socket (UDP port 5353) is opened. Switched on, the AEOZ application announces only "
                "an address it listens on, never the loopback address (127.0.0.1, the "
                "default `host`): with `host` 0.0.0.0 or :: only the address of the network "
                "interface of the default route. It joins the mDNS multicast group and multicasts "
                "only on the interface of the announced address; its socket on UDP port 5353 is "
                "bound to all addresses, so allow that port in a host firewall only on that "
                "interface. A failing "
                "announcement is logged, retried and does not stop the AEOZ application. Changes take "
                "effect after a restart of the AEOZ application."
            ),
            "examples": [False, True],
        },
    )
    mdns_host: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "diagnostics": "omit",
            "description": (
                "IP address to announce via mDNS instead of the detected one. Defaults to "
                "None: the address the AEOZ application listens on (`host`), or for 0.0.0.0 and :: the "
                "address of the default route. Set it if clients reach the AEOZ application on another "
                "address, e.g. a local reverse proxy on the same port. If it is not an address "
                "of this host, mDNS uses only the interface of `host` (of the default route "
                "for 0.0.0.0 and ::), and announces nothing if `host` is a loopback address. "
                "Multicast still has to reach the network: a Docker bridge network does not "
                "forward it. Changes take effect after a restart of the AEOZ application."
            ),
            "examples": [None, "198.51.100.10"],
        },
    )

    @field_validator("mdns_host")
    @classmethod
    def check_mdns_host(cls, value: Optional[str]) -> Optional[str]:
        """Require an IP address that other hosts can reach, or None."""
        return validate_mdns_host(value)

    @field_validator("host", mode="before")
    def validate_host(cls, value: Optional[str]) -> Optional[str]:
        """Check that the host is an IP address or a resolvable host name."""
        if isinstance(value, str):
            value = validate_ip_or_hostname(value)
        return value

    @field_validator("port", mode="before")
    def validate_port(cls, value: Any) -> int:
        """Default the port, keep it fixed for the Home Assistant add-on and in the user range."""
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

    @field_validator("run_as_user")
    def validate_user(cls, value: Optional[str]) -> Optional[str]:
        """Check that the user to run as exists and that this platform can switch to it."""
        if value is not None:
            if pwd is None:
                raise ValueError(f"User privilege switching is not supported on `{sys.platform}`.")
            # Resolve target user info
            try:
                pw_record = pwd.getpwnam(value)
            except KeyError:
                raise ValueError(f"User '{value}' does not exist.")
        return value
