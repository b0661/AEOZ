"""Device discovery ``modbus:tcp``: devices over Modbus TCP (ADR 0030, ADR 0031).

The method scans an IPv4 address range for hosts that accept a TCP connection on the Modbus
ports, at most ``MAX_PARALLEL_CONNECTS`` at a time. It asks each host that accepts on one Modbus
connection, one request at a time, for the SunSpec marker on the unit ids of the hints and
reads the identity of each SunSpec device it finds (``sunspecmodbus``). A device that answers on
several unit ids is one found device, by its serial number. Hosts that answer Modbus but have no
SunSpec device are named in a note. Nothing is written. A host that answers an absent unit with a
gateway exception, or that the ``gateways`` hint names, is scanned for the units of
``rtu_unit_ids`` within the shared budget ``rtu_budget_s``; a host with devices of different
identities is a Modbus gateway, reported as information-only found device, and its devices carry
the fact ``via``. Units that answer without SunSpec are asked by the Modbus probes of the
controller types (``MODBUS_PROBES``), and the web interface of each host by their web probes
(``HTTP_PROBES``); a probe may identify a gateway. A device that a controller type declares
(``SUNSPEC_MATCHES``, ``MODBUS_PROBES`` or ``HTTP_PROBES``) gets that controller proposed; every
device with ratings gets its inverter and battery device proposed.

The address range is ``networks`` or, without it, the /24 network of ``interface_ip`` (of the
default interface for 0.0.0.0), at most ``MAX_ADDRESSES`` addresses. The hosts of configured
controllers are never asked: they may allow only one Modbus connection, the controller's.

Usage, without a running AEOZ application::

    python -m aeoz.adapter.controllers.modbus.modbusdiscovery --network 192.168.1.0/24
"""

import argparse
import ipaddress
import json
import math
import socket
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Optional, Union

from loguru import logger
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from aeoz.adapter.controllers.controlabc import (
    ControllerBase,
    ControllerBaseSettings,
    HttpAnswer,
    HttpProbe,
    ModbusProbe,
    ProbeIdentity,
    SunSpecMatch,
)
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryResult,
    DiscoveryRun,
    FoundDevice,
    SettingsProposal,
    result_json,
)
from aeoz.adapter.controllers.controlhttp import (
    HTTP_RETRY_AFTER_S,
    HTTP_TIMEOUT_S,
    http_get,
)
from aeoz.adapter.controllers.controlmodbus import UNIT_KWARG
from aeoz.adapter.controllers.sunspec.sunspecmodbus import (
    ModbusExceptionAnswer,
    Ratings,
    Read,
    SunSpecDevice,
    SunSpecError,
    identify,
    read_ratings,
)
from aeoz.core.pydantic import ConfigDict, Field, field_validator, model_validator

METHOD_ID = "modbus:tcp"
ANY_INTERFACE_IP = "0.0.0.0"  # noqa: S104 - a hint value meaning "the default interface", no bind
#: Most addresses a scan may cover.
MAX_ADDRESSES = 1024
#: Most TCP connects at the same time.
MAX_PARALLEL_CONNECTS = 32
#: Seconds a Modbus request may take.
REQUEST_TIMEOUT_S = 1.0
#: Modbus exceptions of a gateway whose device did not answer: gateway path unavailable, gateway
#: target device failed to respond. The unit counts as silent, not as one without SunSpec.
GATEWAY_NO_ANSWER = (10, 11)
#: Seconds the estimate keeps for asking the hosts that accept.
IDENTIFY_RESERVE_S = 60.0
#: Reserve of the estimate for the probes of the controller types (and their retry delays).
PROBE_RESERVE_S = 60.0
#: Highest Modbus unit id of a device.
MAX_UNIT_ID = 247
#: Unit id asked to find out whether a host is a gateway: a gateway answers a unit without a
#: device with exception 10 or 11.
PROBE_UNIT_ID = MAX_UNIT_ID
#: Most hosts the ``gateways`` hint may name.
MAX_GATEWAYS = 16
#: A documentation address (RFC 5737): a UDP socket "connected" to it names the local address of
#: the default route; no packet is sent.
ROUTE_PROBE_ADDRESS = "192.0.2.1"


def _ipv4(value: str) -> str:
    """A single IPv4 address as text, or a ValueError."""
    return str(ipaddress.IPv4Address(value.strip()))


def unit_range(text: str) -> list[int]:
    """The unit ids of a range text such as "1-16,100,200-247", sorted; empty text: none.

    Raises:
        ValueError: If a part is no unit id or range of unit ids in 1 to ``MAX_UNIT_ID``.
    """
    units: set[int] = set()
    for part in (part.strip() for part in text.split(",")):
        if not part:
            continue
        first, _, last = part.partition("-")
        try:
            low, high = int(first), int(last or first)
        except ValueError:
            raise ValueError(f"{part!r} is no unit id or range like 1-247.") from None
        if not 1 <= low <= high <= MAX_UNIT_ID:
            raise ValueError(f"{part!r} is not in 1 to {MAX_UNIT_ID}.")
        units.update(range(low, high + 1))
    return sorted(units)


def _gateway(value: str) -> str:
    """An IPv4 address with an optional port, e.g. "192.168.1.20:502", or a ValueError."""
    host, colon, port = value.strip().rpartition(":")
    if not colon:
        return _ipv4(value)
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ValueError(f"{value!r} has no port in 1 to 65535.")
    return f"{_ipv4(host)}:{int(port)}"


def _mark_unused_read_only(schema: dict[str, Any]) -> None:
    """``duration_s`` does not apply, ``configured_hosts`` is set by the AEOZ application."""
    for name in ("duration_s", "configured_hosts"):
        prop = schema.get("properties", {}).get(name)
        if prop is not None:
            prop["readOnly"] = True
    duration = schema.get("properties", {}).get("duration_s")
    if duration is not None:
        duration["description"] = "Not used by this method: it does not listen."


class ModbusTcpHints(DiscoveryHints):
    """Hints of the device discovery over Modbus TCP: SunSpec and probes."""

    model_config = ConfigDict(extra="forbid", json_schema_extra=_mark_unused_read_only)

    interface_ip: str = Field(
        default=ANY_INTERFACE_IP,
        description=(
            "Local IPv4 address of the network interface whose /24 network is scanned when no "
            "networks are given; 0.0.0.0 selects the default interface."
        ),
        examples=[ANY_INTERFACE_IP, "192.168.1.10"],
    )
    networks: list[str] = Field(
        default_factory=list,
        description=(
            f"IPv4 networks to scan, e.g. 192.168.1.0/24 or a single address; at most "
            f"{MAX_ADDRESSES} addresses together. Empty: the /24 network of the interface."
        ),
        examples=[["192.168.1.0/24"]],
    )
    ports: list[int] = Field(
        default_factory=lambda: [502, 1502],
        min_length=1,
        max_length=8,
        description="TCP ports of Modbus TCP to try.",
        examples=[[502, 1502]],
    )
    unit_ids: list[int] = Field(
        default_factory=lambda: [1, 2, 3, 126],
        min_length=1,
        max_length=16,
        description=(
            "Modbus unit ids to ask for SunSpec, e.g. 126 for an SMA inverter (its Modbus unit "
            "+ 123)."
        ),
        examples=[[1, 2, 3, 126]],
    )
    exclude: list[str] = Field(
        default_factory=list,
        max_length=MAX_ADDRESSES,
        description="IPv4 addresses never to ask.",
        examples=[["192.168.1.30"]],
    )
    connect_timeout_s: float = Field(
        default=0.5,
        gt=0,
        le=5.0,
        description="Seconds to wait for a TCP connection.",
        examples=[0.5],
    )
    rtu_unit_ids: str = Field(
        default=f"1-{MAX_UNIT_ID}",
        description=(
            "Unit ids to scan on a Modbus gateway, e.g. 1-16,100,200-247. "
            "A host is scanned when it answers one of unit_ids, or else unit "
            f"{PROBE_UNIT_ID}, with a gateway exception, or when it is named in gateways."
        ),
        examples=[f"1-{MAX_UNIT_ID}", "1-16,200-247"],
    )
    rtu_budget_s: float = Field(
        default=300.0,
        ge=0.0,
        le=1800.0,
        description=(
            "Seconds all unit scans of a search may take together, each unit up to "
            f"{REQUEST_TIMEOUT_S:g} s; the rest of the units is not asked, and a note names the "
            "hosts. 0: no unit scan."
        ),
        examples=[300.0],
    )
    gateways: list[str] = Field(
        default_factory=list,
        max_length=MAX_GATEWAYS,
        description=(
            "Modbus gateways to scan for units even if they answer without a gateway exception, "
            "as IPv4 address or address:port; also asked when outside the networks."
        ),
        examples=[["192.168.1.20", "192.168.1.21:502"]],
    )
    configured_hosts: list[str] = Field(
        default_factory=list,
        description=(
            "Hosts of the configured controllers, never asked; not those of gateway monitors. "
            "Set by the AEOZ application."
        ),
    )

    @field_validator("networks")
    @classmethod
    def _check_networks(cls, value: list[str]) -> list[str]:
        networks: list[str] = []
        covered: set[int] = set()  # overlapping networks count each address once
        for text in value:
            network = ipaddress.IPv4Network(text.strip(), strict=False)
            if network.is_multicast or network.is_unspecified:
                raise ValueError(f"{text} is no network of devices")
            if str(network) in networks:
                continue
            networks.append(str(network))
            if network.num_addresses > MAX_ADDRESSES:  # too large to count them
                raise ValueError(
                    f"{network} has {network.num_addresses} addresses, at most {MAX_ADDRESSES}."
                )
            first = int(network.network_address)
            covered.update(range(first, first + network.num_addresses))
        total = len(covered)
        if total > MAX_ADDRESSES:
            raise ValueError(f"The networks have {total} addresses, at most {MAX_ADDRESSES}.")
        return networks

    @field_validator("ports")
    @classmethod
    def _check_ports(cls, value: list[int]) -> list[int]:
        if any(not 1 <= port <= 65535 for port in value):
            raise ValueError("A port is not in 1 to 65535.")
        return list(dict.fromkeys(value))

    @field_validator("unit_ids")
    @classmethod
    def _check_unit_ids(cls, value: list[int]) -> list[int]:
        if any(not 1 <= unit <= 247 for unit in value):
            raise ValueError("A unit id is not in 1 to 247.")
        return list(dict.fromkeys(value))

    @field_validator("interface_ip")
    @classmethod
    def _check_interface_ip(cls, value: str) -> str:
        return _ipv4(value)

    @field_validator("exclude")
    @classmethod
    def _check_exclude(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(_ipv4(host) for host in value))

    @field_validator("rtu_unit_ids")
    @classmethod
    def _check_rtu_unit_ids(cls, value: str) -> str:
        if not unit_range(value):
            raise ValueError("Name at least one unit id; rtu_budget_s 0 turns the unit scan off.")
        return value.strip()

    @field_validator("gateways")
    @classmethod
    def _check_gateways(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(_gateway(gateway) for gateway in value))

    @model_validator(mode="after")
    def _refuse_configured_hosts(self) -> "ModbusTcpHints":
        # Validation only sees the hints the user gave; default_hints builds its own.
        if "configured_hosts" in self.model_fields_set:
            raise ValueError("configured_hosts is set by the AEOZ application.")
        return self

    @model_validator(mode="after")
    def _limit_addresses(self) -> "ModbusTcpHints":
        # Gateways outside the networks are asked too: together at most MAX_ADDRESSES (ADR 0031).
        # Without networks the /24 of the interface and MAX_GATEWAYS stay below the limit.
        if not self.networks:
            return self
        covered: set[int] = set()
        for text in self.networks:
            network = ipaddress.IPv4Network(text)
            first = int(network.network_address)
            covered.update(range(first, first + network.num_addresses))
        hosts = {int(ipaddress.IPv4Address(g.partition(":")[0])) for g in self.gateways}
        total = len(covered | hosts)
        if total > MAX_ADDRESSES:
            raise ValueError(
                f"The networks and gateways have {total} addresses, at most {MAX_ADDRESSES}."
            )
        return self


@dataclass
class _HostResult:
    """What one host on one port told."""

    devices: list[FoundDevice] = field(default_factory=list)
    answered: bool = False  # any Modbus answer, also an exception
    sunspec: bool = False  # a SunSpec marker, also of a device that could not be read
    out_of_time: bool = False
    silent: list[int] = field(default_factory=list)  # unit ids without an answer
    notes: list[str] = field(default_factory=list)
    scan_incomplete: bool = False  # the unit scan stopped when its budget ran out
    scanned: bool = False  # the unit scan ran, also in part
    other_units: list[int] = field(default_factory=list)  # units without SunSpec
    scan_silent: int = 0  # scanned units without an answer within the request timeout
    scan_gateway_answers: int = 0  # scanned units the gateway answered for at once
    gateway: Optional[FoundDevice] = None  # the host:port is a Modbus gateway
    gateway_answered: bool = False  # a unit of the gateway answered, or it answered for one


@dataclass
class _UnitScan:
    """The unit scan of the gateways of one search; ``remaining_s`` is shared by all hosts."""

    units: tuple[int, ...]
    remaining_s: float
    gateways: frozenset[str] = frozenset()
    #: Hosts scanned on one port already: a gateway on two ports is scanned once.
    scanned_hosts: set[str] = field(default_factory=set)

    def named(self, host: str, port: int) -> bool:
        """Whether the ``gateways`` hint names the host, or the host on this port."""
        return host in self.gateways or f"{host}:{port}" in self.gateways


def default_interface_ip() -> str:
    """Local IPv4 address of the default route; 0.0.0.0 if there is none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((ROUTE_PROBE_ADDRESS, 9))
            return str(probe.getsockname()[0])
        except OSError:
            return ANY_INTERFACE_IP


def scan_addresses(hints: ModbusTcpHints) -> list[str]:
    """The addresses the hints cover, in order; without network and broadcast below /31.

    Raises:
        OSError: If no network is given and there is no default route to find one.
    """
    if hints.networks:
        networks = [ipaddress.IPv4Network(text) for text in hints.networks]
    else:
        interface_ip = hints.interface_ip
        if interface_ip == ANY_INTERFACE_IP:
            interface_ip = default_interface_ip()
        if interface_ip == ANY_INTERFACE_IP:
            raise OSError("No default route to an IPv4 network; give networks.")
        networks = [ipaddress.IPv4Network(f"{interface_ip}/24", strict=False)]
    addresses: dict[str, None] = {}
    for network in networks:
        hosts = network.hosts() if network.prefixlen < 31 else iter(network)
        addresses.update((str(address), None) for address in hosts)
    return list(addresses)


def _scan_pairs(addresses: Sequence[str], hints: ModbusTcpHints) -> list[tuple[str, int]]:
    """The (host, port) pairs to connect to: the addresses on every port, then the gateways."""
    pairs: dict[tuple[str, int], None] = {
        (address, port): None for address in addresses for port in hints.ports
    }
    for gateway in hints.gateways:
        host, _, port = gateway.partition(":")
        for gateway_port in [int(port)] if port else hints.ports:
            pairs[(host, gateway_port)] = None
    return list(pairs)


def _accepts(host: str, port: int, timeout_s: float) -> bool:
    """Whether the host accepts a TCP connection on the port."""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


class _OutOfTime(Exception):
    """The time of the estimate is used up."""


class _GatewayNoAnswer(OSError):
    """A gateway answered for its unit: no device answered there (Modbus exception 10 or 11)."""


class _Cancelled(Exception):
    """The run was cancelled."""


def _reader(
    client: ModbusTcpClient, unit: int, deadline: float, run: DiscoveryRun, function: int = 3
) -> Read:
    """``read(address, count)`` of one unit, as ``sunspecmodbus`` expects it.

    It reads holding registers, or input registers for ``function`` 4. A read after the run was
    cancelled raises ``_Cancelled``; one that could end past ``deadline`` (``time.monotonic``)
    raises ``_OutOfTime``; a gateway exception raises ``_GatewayNoAnswer``.
    """
    kwargs: dict[str, Any] = {UNIT_KWARG: unit}
    request = client.read_input_registers if function == 4 else client.read_holding_registers

    def read(address: int, count: int) -> list[int]:
        if run.cancelled:
            raise _Cancelled()
        if time.monotonic() + REQUEST_TIMEOUT_S > deadline:
            raise _OutOfTime()
        if not client.connected and not client.connect():
            raise ConnectionError("Modbus TCP connection lost")
        try:
            response = request(address, count=count, **kwargs)
        except ModbusException as exc:  # e.g. no answer within the timeout
            raise OSError(str(exc)) from exc
        if response.isError():
            code = int(getattr(response, "exception_code", 0) or 0)
            if code in GATEWAY_NO_ANSWER:  # the device behind a gateway did not answer
                raise _GatewayNoAnswer(
                    f"gateway: no answer from unit {unit} (Modbus exception {code})"
                )
            raise ModbusExceptionAnswer(code)
        return list(response.registers)

    return read


def _sleep(seconds: float) -> None:
    """Wait; tests replace it."""
    time.sleep(seconds)


def _controller_settings(
    settings_class: type[ControllerBaseSettings],
    unit_id_offset: Optional[int],
    host: str,
    port: int,
    unit: int,
) -> Optional[dict[str, Any]]:
    """The controller settings for a device at ``host:port/unit``; None if the unit does not fit.

    ``host``, and ``port`` and ``unit_id`` (the unit id plus ``unit_id_offset``) where they differ
    from the defaults of the settings.
    """
    settings: dict[str, Any] = {"host": host}
    fields = settings_class.model_fields
    if "port" in fields and port != fields["port"].default:
        settings["port"] = port
    if unit_id_offset is not None:
        unit_id = unit + unit_id_offset
        if not 0 <= unit_id <= 255:
            return None
        if "unit_id" not in fields or unit_id != fields["unit_id"].default:
            settings["unit_id"] = unit_id
    return settings


@dataclass(frozen=True)
class ControllerMatch:
    """A controller type that drives the SunSpec devices of ``match``.

    Attributes:
        controller_type: The controller type, e.g. "sma:sunny-tripower-smart-energy".
        match: The SunSpec devices it drives.
        settings_class: Its settings, for the defaults of ``port`` and ``unit_id``.
    """

    controller_type: str
    match: SunSpecMatch
    settings_class: type[ControllerBaseSettings]

    def settings(self, host: str, port: int, unit: int) -> Optional[dict[str, Any]]:
        """The controller settings for a device at ``host:port/unit``; None if no unit fits."""
        return _controller_settings(
            self.settings_class, self.match.unit_id_offset, host, port, unit
        )


@dataclass(frozen=True)
class ProbeMatch:
    """A controller type that recognises its device on a Modbus unit by ``probe``.

    Attributes:
        controller_type: The controller type, e.g. "ebyte:na111-a".
        probe: How it recognises its device.
        settings_class: Its settings, for the defaults of ``port`` and ``unit_id``.
    """

    controller_type: str
    probe: ModbusProbe
    settings_class: type[ControllerBaseSettings]

    def settings(self, host: str, port: int, unit: int) -> Optional[dict[str, Any]]:
        """The controller settings for its device at ``host:port/unit``; None if no unit fits."""
        return _controller_settings(
            self.settings_class, self.probe.unit_id_offset, host, port, unit
        )


@dataclass(frozen=True)
class HttpMatch:
    """A controller type that recognises its device by the web interface of a host.

    Attributes:
        controller_type: The controller type, e.g. "ebyte:na111-a".
        probe: How it recognises its device.
        settings_class: Its settings, for the default of ``port``.
    """

    controller_type: str
    probe: HttpProbe
    settings_class: type[ControllerBaseSettings]

    def settings(self, host: str, port: int, unit: int) -> Optional[dict[str, Any]]:
        """The controller settings for its device at ``host:port``; the unit does not count."""
        return _controller_settings(self.settings_class, None, host, port, unit)


@dataclass(frozen=True)
class _Claim:
    """A probe that identified the device on a unit, or by the web interface of its host."""

    match: Union[ProbeMatch, HttpMatch]
    identity: ProbeIdentity


#: Errors of a probe's ``identify`` on an answer it does not expect: the device is not its own.
PROBE_ERRORS = (ValueError, LookupError, TypeError, AttributeError, ArithmeticError)


@dataclass(frozen=True)
class _Seen:
    """A SunSpec device as one host answered it.

    Attributes:
        host: Host name or IPv4 address.
        port: Modbus TCP port.
        units: Unit ids the device answered on, in the order asked.
        device: The device, as ``identify`` returned it on the first of them.
        ratings: Its ratings; empty if it tells none or they could not be read.
        via: The gateway ``host:port`` the device answered behind; None: not behind a gateway.
    """

    host: str
    port: int
    units: tuple[int, ...]
    device: SunSpecDevice
    ratings: Ratings
    via: Optional[str] = None


def _controller_matches(
    controllers: Mapping[str, type[ControllerBase]],
) -> tuple[ControllerMatch, ...]:
    """The SunSpec matches of the controller types, in the order they are tried."""
    return tuple(
        ControllerMatch(controller_type, match, controller_class.Settings)
        for controller_type, controller_class in controllers.items()
        for match in controller_class.SUNSPEC_MATCHES
    )


def _probe_matches(controllers: Mapping[str, type[ControllerBase]]) -> tuple[ProbeMatch, ...]:
    """The Modbus probes of the controller types, in the order they are tried."""
    return tuple(
        ProbeMatch(controller_type, probe, controller_class.Settings)
        for controller_type, controller_class in controllers.items()
        for probe in controller_class.MODBUS_PROBES
    )


def _http_matches(controllers: Mapping[str, type[ControllerBase]]) -> tuple[HttpMatch, ...]:
    """The web probes of the controller types, in the order they are tried."""
    return tuple(
        HttpMatch(controller_type, probe, controller_class.Settings)
        for controller_type, controller_class in controllers.items()
        for probe in controller_class.HTTP_PROBES
    )


def _watches_gateway(controller_class: Optional[type[ControllerBase]]) -> bool:
    """Whether the controller type watches a Modbus gateway: it declares a gateway probe."""
    if controller_class is None:
        return False
    return any(probe.gateway for probe in controller_class.MODBUS_PROBES) or any(
        probe.gateway for probe in controller_class.HTTP_PROBES
    )


def _web_claims(
    host: str, matches: Sequence[HttpMatch], deadline: float, run: DiscoveryRun
) -> list[_Claim]:
    """Ask the web interface of a host: one GET per port and path, in time and unless cancelled.

    Stopped before all probes ran, nothing counts: another type might have claimed the host too.
    """
    claims: list[_Claim] = []
    answers: dict[tuple[int, str], Optional[HttpAnswer]] = {}
    for match in matches:
        if run.cancelled:
            return []
        if time.monotonic() + 2 * HTTP_TIMEOUT_S + HTTP_RETRY_AFTER_S > deadline:
            return []
        key = (match.probe.port, match.probe.path)
        if key not in answers:
            answers[key] = http_get(host, *key, stop=run.cancel_event)
        answer = answers[key]
        if answer is None:
            continue
        try:
            identity = match.probe.identify(answer)
        except PROBE_ERRORS as exc:
            logger.debug(
                "Device discovery {}: {}: web probe of {}: {}",
                METHOD_ID,
                host,
                match.controller_type,
                type(exc).__name__,  # the type only: the message may hold page content (DC9)
            )
            identity = None
        if identity is not None:
            claims.append(_Claim(match, identity))
    return [] if run.cancelled else claims  # cancelled during the last GET: in part only


def _probed_devices(
    host: str,
    port: int,
    claims: Mapping[Optional[int], Sequence[_Claim]],
    via: Optional[str],
) -> tuple[list[FoundDevice], Optional[FoundDevice]]:
    """The devices the probes identified, and the gateway among them.

    A device that answers on several units is one device by its serial number or its unique value.
    Without them, each unit is a device of its own (two meters of one type behind a gateway),
    unless the host also answers the absent unit ``PROBE_UNIT_ID`` the same way: then it ignores the
    unit id and its units are one device, also when probes of several types claim them. A unit that
    probes of several controller types claim is shown with the candidates and no controller
    proposal. The claims of web probes are under the unit None: the device is the host itself, at
    ``host:<web port>``, a gateway at ``host:port``. The unique value groups only here, on one host
    and port (``discover`` drops a web device a Modbus probe of the host found by the same value);
    ``serial`` of the found device is the serial number alone.
    """

    def same(unit_claims: Sequence[_Claim]) -> tuple[str, ...]:
        """What a unit tells, without a serial number or unique value."""
        types = sorted({claim.match.controller_type for claim in unit_claims})
        if len(types) > 1:
            return ("candidates", *types)
        identity = unit_claims[0].identity
        return (types[0], identity.vendor, identity.model, identity.version or "")

    absent = same(claims[PROBE_UNIT_ID]) if claims.get(PROBE_UNIT_ID) else None
    devices: dict[tuple[str, ...], tuple[_Claim, list[Optional[int]]]] = {}
    gateway: Optional[FoundDevice] = None
    for unit, unit_claims in claims.items():
        claim = unit_claims[0]
        name = claim.identity.serial or claim.identity.unique
        key = same(unit_claims)
        if key[0] != "candidates" and claim.match.probe.gateway:
            key = ("gateway", key[0])  # the host itself, on whichever units it answers
        elif key[0] == "candidates" or not name:
            if key != absent:  # a device of its own on each unit
                key = (*key, "unit", str(unit))
        else:
            key = (claim.match.controller_type, name)
        if key in devices:
            devices[key][1].append(unit)
        else:
            devices[key] = (claim, [unit])
    found: list[FoundDevice] = []
    for claim, units in devices.values():
        unit_claims = claims[units[0]]
        identity = claim.identity
        facts: dict[str, str] = {}
        if units[0] is not None:
            facts["unit_ids"] = ", ".join(str(u) for u in units)
        if identity.version:
            facts["version"] = identity.version
        if identity.unique:
            facts["unique"] = identity.unique
        proposals: tuple[SettingsProposal, ...] = ()
        conflict = len({c.match.controller_type for c in unit_claims}) > 1
        if conflict:
            facts["candidates"] = ", ".join(
                f"{c.match.controller_type} ({c.identity.vendor} {c.identity.model})"
                for c in unit_claims
            )
        else:
            settings = next(
                (
                    s
                    for unit in units
                    if (s := claim.match.settings(host, port, unit or 0)) is not None
                ),
                None,
            )
            if settings is not None:
                proposals = (SettingsProposal(claim.match.controller_type, settings, ("host",)),)
        is_gateway = not conflict and claim.match.probe.gateway
        if via is not None and not is_gateway:
            facts["via"] = via
        device = FoundDevice(
            METHOD_ID,
            "Modbus device" if conflict else identity.vendor,
            product=None if conflict else identity.model,
            serial=None if conflict else (identity.serial or None),  # "": none
            # The host itself by its web interface: at the web port it was recognised on, apart
            # from the gateway entry of the host at its Modbus port.
            address=(
                f"{host}:{port}"
                if is_gateway
                else f"{host}:{claim.match.probe.port}"
                if isinstance(claim.match.probe, HttpProbe)
                else f"{host}:{port}/{units[0]}"
            ),
            proposals=proposals,
            facts=facts,
        )
        if is_gateway and gateway is None:
            gateway = device
        else:
            found.append(device)
    return found, gateway


def _proposals(seen: _Seen, matches: Sequence[ControllerMatch]) -> tuple[SettingsProposal, ...]:
    """The controller of the first matching type, and the inverter and battery by the ratings."""
    proposals: list[SettingsProposal] = []
    common = seen.device.common
    ratings = seen.ratings
    # The first matching type, on the first unit id its settings can take (SMA: SunSpec unit 126,
    # not another unit id the device also answers on).
    for controller in matches:
        if not controller.match.matches(common.manufacturer, common.model):
            continue
        settings = next(
            (
                s
                for unit in seen.units
                if (s := controller.settings(seen.host, seen.port, unit)) is not None
            ),
            None,
        )
        if settings is not None:
            proposals.append(SettingsProposal(controller.controller_type, settings, ("host",)))
            break
    if ratings.power_w is not None:
        adjustment: dict[str, Any] = {"nominal_power_w": ratings.power_w}
        proposals.append(
            SettingsProposal(
                None, {"profile_adjustment": adjustment}, config_key="devices.inverters"
            )
        )
    if ratings.capacity_wh is not None:
        adjustment = {"nominal_capacity_wh": round(ratings.capacity_wh)}
        proposals.append(
            SettingsProposal(
                None, {"profile_adjustment": adjustment}, config_key="devices.batteries"
            )
        )
    return tuple(proposals)


def _device(seen: _Seen, matches: Sequence[ControllerMatch]) -> FoundDevice:
    device, ratings = seen.device, seen.ratings
    common = device.common
    facts = {
        "unit_ids": ", ".join(str(unit) for unit in seen.units),
        "base_address": str(device.base_address),
        "models": ", ".join(str(model.model_id) for model in device.models),
    }
    if device.swapped:
        facts["word_order"] = "swapped"
    if common.version:
        facts["version"] = common.version
    if common.options:
        facts["options"] = common.options
    if ratings.power_w is not None:
        facts["rated_power_w"] = f"{ratings.power_w:g}"
    if ratings.capacity_wh is not None:
        facts["rated_capacity_wh"] = f"{ratings.capacity_wh:g}"
    if seen.via is not None:
        facts["via"] = seen.via
    return FoundDevice(
        METHOD_ID,
        common.manufacturer or "SunSpec",
        product=common.model or None,
        serial=common.serial or None,
        address=f"{seen.host}:{seen.port}/{seen.units[0]}",
        proposals=_proposals(seen, matches),
        facts=facts,
    )


def _gateway_device(
    host: str, port: int, bus_units: Sequence[int], other_units: Sequence[int]
) -> FoundDevice:
    """A Modbus gateway: information only, identified by its address."""
    facts = {"bus_units": ", ".join(str(unit) for unit in bus_units)} if bus_units else {}
    if other_units:
        facts["units_without_sunspec"] = ", ".join(str(unit) for unit in other_units)
    return FoundDevice(METHOD_ID, "Modbus gateway", address=f"{host}:{port}", facts=facts)


class ModbusTcpDiscovery(DiscoveryMethod):
    """Finds Modbus devices by an address-range scan over Modbus TCP: SunSpec and probes."""

    METHOD_ID: ClassVar[str] = METHOD_ID
    DESCRIPTION: ClassVar[str] = (
        "Scans the local network for SunSpec devices over Modbus TCP (e.g. inverters, batteries "
        "and meters of many vendors), names them by their SunSpec common model and proposes "
        "inverter and battery devices by their ratings, and the controller where a controller type "
        "drives the device. Recognises devices without SunSpec by the probes of the controller "
        "types and scans the units of Modbus gateways. Takes a minute or more; the hosts of "
        "configured controllers are not asked."
    )
    Hints: ClassVar[type[DiscoveryHints]] = ModbusTcpHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = ()
    DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ("devices.batteries", "devices.inverters")

    @classmethod
    def proposed_controller_types(
        cls, controllers: Mapping[str, type[ControllerBase]]
    ) -> tuple[str, ...]:
        """The types that declare SunSpec matches, Modbus or web probes; no vendor is known."""
        return tuple(
            dict.fromkeys(
                [m.controller_type for m in _controller_matches(controllers)]
                + [p.controller_type for p in _probe_matches(controllers)]
                + [h.controller_type for h in _http_matches(controllers)]
            )
        )

    @classmethod
    def default_hints(cls, configured: Mapping[str, ControllerBaseSettings]) -> DiscoveryHints:
        """The model defaults, and the hosts of the configured controllers to leave alone.

        A controller of a gateway (a type with a gateway probe) leaves its host to the search:
        else a configured gateway monitor would hide the bus behind the gateway.
        """
        hosts = sorted(
            {
                str(host).strip()
                for settings in configured.values()
                if (host := getattr(settings, "host", None))
                and not _watches_gateway(type(settings).__controller_class__)
            }
        )
        # Built without validation: the validator refuses configured_hosts the user gives.
        return ModbusTcpHints.model_construct(configured_hosts=hosts)

    @classmethod
    def estimate_s(cls, hints: DiscoveryHints) -> float:
        """The connects, reserves for asking the hosts and for probes, and the unit scans."""
        if not isinstance(hints, ModbusTcpHints):
            return IDENTIFY_RESERVE_S
        try:
            addresses = scan_addresses(hints)
        except OSError:  # no interface: the scan ends at once
            addresses = []
        count = len(_scan_pairs(addresses, hints))
        rounds = math.ceil(count / MAX_PARALLEL_CONNECTS)
        return (
            rounds * hints.connect_timeout_s
            + IDENTIFY_RESERVE_S
            + PROBE_RESERVE_S
            + hints.rtu_budget_s
        )

    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        """Scan, ask the hosts that accept and report each device when identified."""
        if not isinstance(hints, ModbusTcpHints):
            raise TypeError(f"{METHOD_ID} needs ModbusTcpHints, not {type(hints).__name__}.")
        # Identification stops in time to return within the estimate.
        deadline = time.monotonic() + self.estimate_s(hints) - 1.0
        notes: list[str] = []
        try:
            addresses = scan_addresses(hints)
        except OSError as exc:
            if not hints.gateways:
                return DiscoveryResult(notes=(str(exc),))
            notes.append(str(exc))
            addresses = []
        skipped = self._skipped_hosts(hints, notes)
        pairs = _scan_pairs(addresses, hints)
        targets = list(dict.fromkeys(host for host, _ in pairs if host not in skipped))
        left_out = len({host for host, _ in pairs}) - len(targets)
        if left_out:
            were = "address was" if left_out == 1 else "addresses were"
            notes.append(
                f"{left_out} {were} not asked: hosts of configured controllers and excluded ones."
            )
        accepting = self._scan(
            [pair for pair in pairs if pair[0] not in skipped], hints.connect_timeout_s, run
        )
        matches = _controller_matches(self.controllers)
        probes = _probe_matches(self.controllers)
        http_probes = _http_matches(self.controllers)
        web_of: dict[str, list[_Claim]] = {}  # host: what its web interface told, asked once
        # A host's devices and gateway by its web interface are reported after all hosts were
        # asked: a SunSpec or probe entry with the same serial, from any port, keeps its unit id
        # and facts, and a gateway entry from a port that answered Modbus wins.
        port_of: dict[str, int] = {}  # host: the Modbus port its web devices are proposed for
        answered_of: set[str] = set()  # hosts that answered Modbus on a port
        silent_gateway: dict[str, FoundDevice] = {}  # host: its gateway entry from a silent port
        unique_of: set[tuple[str, str]] = set()  # (host, unique value) a Modbus probe found
        scan = (
            _UnitScan(
                tuple(unit_range(hints.rtu_unit_ids)), hints.rtu_budget_s, frozenset(hints.gateways)
            )
            if hints.rtu_budget_s > 0
            else None
        )
        not_scanned: list[str] = []  # host:port whose unit scan the budget cut short
        reported: set[str] = set()  # serials: a device on two ports is one device
        gateway_of: dict[str, str] = {}  # host: the host:port of its listed gateway entry
        without_sunspec: list[str] = []  # host:port that answered every unit id, no SunSpec
        for index, (host, port) in enumerate(accepting):
            if run.cancelled:
                break
            run.progress("identification", index, len(accepting))
            first_port = host not in web_of
            if first_port:
                web_of[host] = _web_claims(host, http_probes, deadline, run) if http_probes else []
                if run.cancelled:  # no Modbus connection after a cancel during the web probes
                    break
            result = self._ask_host(
                host, port, hints.unit_ids, run, deadline, matches, scan, probes, web_of[host]
            )
            if result.scan_incomplete:
                not_scanned.append(f"{host}:{port}")
            if first_port:
                port_of[host] = port  # the port of its web devices, unless one answers Modbus
            if result.answered and host not in answered_of:
                answered_of.add(host)
                port_of[host] = port  # a proposal names the port that answered Modbus
            if result.gateway is not None and host not in gateway_of:  # once per host
                if result.gateway_answered:
                    gateway_of[host] = f"{host}:{port}"
                    run.found(result.gateway)
                else:  # a silent port: a later port of the host that answers wins
                    silent_gateway.setdefault(host, result.gateway)
            for device in [result.gateway, *result.devices]:
                if device is not None and "unique" in device.facts:  # its web device is the same
                    unique_of.add((host, device.facts["unique"]))
            # The serial number its web page tells, for a device a probe found by the same unique
            # value without one: the web entry is not listed then (unique_of).
            web_serial = {
                c.identity.unique: c.identity.serial
                for c in web_of[host]
                if c.identity.unique and c.identity.serial
            }
            for device in result.devices:
                unique = device.facts.get("unique")
                if device.serial is None and unique in web_serial:
                    device = replace(device, serial=web_serial[unique])
                if device.serial is not None:
                    if device.serial in reported:
                        continue
                    reported.add(device.serial)
                if "via" in device.facts and host in gateway_of:
                    device = replace(device, facts={**device.facts, "via": gateway_of[host]})
                run.found(device)
            notes.extend(result.notes)
            if result.out_of_time:
                left = len(accepting) - index
                notes.append(
                    f"The time ran out: {left} of {len(accepting)} hosts and ports with Modbus TCP "
                    "were not asked completely. Give fewer networks, ports or unit ids."
                )
                break
            if run.cancelled:  # the host was not asked completely
                break
            if result.scanned and result.scan_silent and result.scan_gateway_answers:
                # A gateway whose bus answers later than the request timeout: its late answers
                # delay the next requests, so devices may be missed.
                notes.append(
                    f"{host}:{port}: {result.scan_silent} of the scanned units gave no answer "
                    f"within {REQUEST_TIMEOUT_S:g} s, while the gateway answered for others: a "
                    "bus that answers slower may hide devices."
                )
            if result.scanned:  # every unit id was asked: no advice to try another one
                if not result.devices and not result.sunspec and result.other_units:
                    units = ", ".join(str(u) for u in result.other_units)
                    notes.append(f"{host}:{port}: units {units} answer Modbus TCP without SunSpec.")
                elif (
                    not result.devices
                    and result.gateway is None  # a probed gateway shows its bus itself
                    and not result.sunspec
                    and not result.scan_incomplete
                ):
                    # Silent units or gateway exceptions only: nothing on the bus.
                    notes.append(
                        f"{host}:{port}: no device answered on the scanned unit ids "
                        f"{hints.rtu_unit_ids}."
                    )
            elif (
                not result.devices
                and result.gateway is None
                and not result.sunspec
                and result.silent
            ):
                # Maybe a slow SunSpec unit, or one on another unit id: not without SunSpec.
                ids = "unit id" if len(result.silent) == 1 else "unit ids"
                silent = f"{ids} {', '.join(str(u) for u in result.silent)}"
                if result.answered:
                    notes.append(
                        f"{host}:{port} answers Modbus TCP without SunSpec, but {silent} gave no "
                        f"answer within {REQUEST_TIMEOUT_S:g} s. Is the device on another unit id?"
                    )
                else:  # maybe no Modbus at all, e.g. a web server
                    notes.append(
                        f"{host}:{port} accepts TCP, but gave no Modbus answer on {silent} within "
                        f"{REQUEST_TIMEOUT_S:g} s: no Modbus TCP, or the device is on another "
                        "unit id."
                    )
            elif (
                not result.devices
                and result.gateway is None
                and result.answered
                and not result.sunspec
            ):
                without_sunspec.append(f"{host}:{port}")
        for host, entry in silent_gateway.items():
            if host not in gateway_of:
                gateway_of[host] = str(entry.address)
                run.found(entry)
        for host, claims in web_of.items():
            if not claims or host not in port_of:
                continue
            web_devices, web_gateway = _probed_devices(host, port_of[host], {None: claims}, None)
            if web_gateway is not None and host not in gateway_of:  # no port took a connection
                gateway_of[host] = str(web_gateway.address)
                run.found(web_gateway)
            for device in web_devices:
                if (host, device.facts.get("unique")) in unique_of:  # found by a Modbus probe
                    continue
                if device.serial is not None:
                    if device.serial in reported:
                        continue
                    reported.add(device.serial)
                run.found(device)
        # A note, not found devices: a note is replaced by the next search, it cannot go stale
        # when a later search with other unit ids finds a SunSpec device there.
        if without_sunspec:
            notes.append(
                f"Modbus TCP without SunSpec on unit ids "
                f"{', '.join(str(u) for u in hints.unit_ids)}: {', '.join(without_sunspec)}."
            )
        if not_scanned:
            notes.append(
                f"The unit scan budget of {hints.rtu_budget_s:g} s ran out: "
                f"{', '.join(not_scanned)} {'was' if len(not_scanned) == 1 else 'were'} not "
                "scanned for all units. Raise rtu_budget_s or narrow rtu_unit_ids."
            )
        if not run.cancelled:
            run.progress("identification", len(accepting), len(accepting))
        if targets and not accepting and not run.cancelled:
            notes.append(
                f"No host of the {len(targets)} "
                f"{'address' if len(targets) == 1 else 'addresses'} accepted Modbus TCP on port "
                f"{', '.join(str(p) for p in dict.fromkeys(p for _, p in pairs))}: enable Modbus "
                "TCP on the device, or "
                "give its network."
            )
        return DiscoveryResult(notes=tuple(notes))

    @staticmethod
    def _skipped_hosts(hints: ModbusTcpHints, notes: list[str]) -> set[str]:
        """Addresses never to ask: excluded ones and those of configured controllers."""
        skipped = set(hints.exclude)
        for host in hints.configured_hosts:
            try:
                skipped.add(_ipv4(host))
                continue
            except ValueError:
                pass
            try:  # a host name: every address it has
                infos = socket.getaddrinfo(host, None, socket.AF_INET)
            except (OSError, UnicodeError):  # UnicodeError: a malformed name, e.g. "a..b"
                notes.append(f"The host {host} of a configured controller has no address.")
                continue
            skipped.update(str(info[4][0]) for info in infos)
        return skipped

    @staticmethod
    def _scan(
        pairs: Sequence[tuple[str, int]], timeout_s: float, run: DiscoveryRun
    ) -> list[tuple[str, int]]:
        """The (host, port) pairs that accept a TCP connection, in the given order."""
        if run.cancelled:
            return []
        total = len(pairs)
        run.progress("address scan", 0, total)
        accepting: set[tuple[str, int]] = set()
        done = 0
        pending_pairs = iter(pairs)
        executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL_CONNECTS)
        running: dict[Future[bool], tuple[str, int]] = {}
        try:

            def submit(count: int) -> None:
                for pair in _take(pending_pairs, count):
                    running[executor.submit(_accepts, pair[0], pair[1], timeout_s)] = pair

            submit(MAX_PARALLEL_CONNECTS)
            while running and not run.cancelled:
                finished, _ = wait(list(running), timeout=0.2, return_when=FIRST_COMPLETED)
                for future in finished:
                    pair = running.pop(future)
                    if future.result():
                        accepting.add(pair)
                    done += 1
                if finished:
                    run.progress("address scan", done, total)
                    submit(len(finished))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        return [pair for pair in pairs if pair in accepting]

    @staticmethod
    def _ask_host(
        host: str,
        port: int,
        unit_ids: Sequence[int],
        run: DiscoveryRun,
        deadline: float,
        matches: Sequence[ControllerMatch] = (),
        scan: Optional[_UnitScan] = None,
        probes: Sequence[ProbeMatch] = (),
        web: Sequence[_Claim] = (),
    ) -> _HostResult:
        """The SunSpec devices of one host, merged by serial number over the unit ids.

        After the configured unit ids, a host that answers for an absent unit with a gateway
        exception, or that the ``gateways`` hint names, is scanned for the units of ``scan``.
        A host with devices of different identities, or a named host whose scan found a device
        on a unit outside the configured unit ids, is a Modbus gateway. Units that answer without
        SunSpec are asked by the ``probes`` of the controller types; ``web`` holds what the web
        probes identified on the host. A probe that identifies a gateway makes the host a gateway
        too.
        """
        result = _HostResult()
        client = ModbusTcpClient(host, port=port, timeout=REQUEST_TIMEOUT_S, retries=0)
        by_identity: dict[tuple[str, ...], tuple[SunSpecDevice, list[int]]] = {}
        ratings: dict[tuple[str, ...], Ratings] = {}
        asked: set[int] = set()
        gateway_answers: set[int] = set()  # units a gateway answered for: no device there
        other_units: list[int] = []  # units that answered without SunSpec
        claims: dict[Optional[int], list[_Claim]] = {}  # units the probes identified
        if web:
            claims[None] = list(web)
        probed: set[int] = set()
        # A probe identified the host as a gateway: a web probe of one controller type only.
        probe_gateway = len({c.match.controller_type for c in web}) == 1 and any(
            c.match.probe.gateway for c in web
        )

        def probe_read(
            unit: int, function: int, address: int, count: int, retry: Optional[float]
        ) -> list[int]:
            """One read of a probe, once more after ``retry`` s when the unit gave no answer."""
            read = _reader(client, unit, deadline, run, function)
            try:
                return read(address, count)
            except _GatewayNoAnswer:
                raise
            except OSError:
                if retry is None:
                    raise
                if time.monotonic() + retry + REQUEST_TIMEOUT_S > deadline:
                    raise _OutOfTime() from None
                _sleep(retry)
                return read(address, count)

        def probe_unit(unit: int) -> bool:
            """Run every probe on a unit; False: stop asking this host.

            The claims count only when all probes ran: stopped in between, another type might
            have claimed the unit too.
            """
            nonlocal probe_gateway
            probed.add(unit)
            unit_claims: list[_Claim] = []
            for match in probes:
                try:
                    words = tuple(
                        tuple(probe_read(unit, r.function, r.address, r.count, r.retry_after_s))
                        for r in match.probe.reads
                    )
                except _Cancelled:
                    return False
                except _OutOfTime:
                    result.out_of_time = True
                    return False
                except (ModbusExceptionAnswer, OSError):  # not its registers, or no answer
                    continue
                if any(len(w) != r.count for w, r in zip(words, match.probe.reads)):
                    continue  # fewer registers than asked: not its device
                try:
                    identity = match.probe.identify(words)
                except PROBE_ERRORS as exc:
                    # The type only: the message may hold register values (DC9).
                    logger.debug(
                        "Device discovery {}: {}:{}/{}: probe of {}: {}",
                        METHOD_ID,
                        host,
                        port,
                        unit,
                        match.controller_type,
                        type(exc).__name__,
                    )
                    identity = None
                if identity is not None:
                    unit_claims.append(_Claim(match, identity))
            if unit_claims:
                claims[unit] = unit_claims
                probe_gateway = probe_gateway or any(c.match.probe.gateway for c in unit_claims)
            return True

        def run_probes() -> bool:
            """Probe the units that answered without SunSpec and were not probed yet."""
            for unit in sorted(set(other_units) - probed):
                if run.cancelled or not probe_unit(unit):
                    return False
            return True

        def ask(unit: int, configured: bool) -> bool:
            """Identify the device on a unit; False: stop asking this host."""
            asked.add(unit)
            try:
                device = identify(_reader(client, unit, deadline, run))
            except _Cancelled:
                return False
            except _OutOfTime:
                result.out_of_time = True
                return False
            except ModbusExceptionAnswer:
                result.answered = True
                other_units.append(unit)
                return True
            except SunSpecError as exc:
                result.answered = result.sunspec = True
                result.notes.append(f"{host}:{port}/{unit}: {exc}")
                return True
            except _GatewayNoAnswer as exc:
                logger.debug("Device discovery {}: {}:{}/{}: {}", METHOD_ID, host, port, unit, exc)
                gateway_answers.add(unit)
                if configured:
                    result.silent.append(unit)
                else:
                    result.answered = True
                return True
            except OSError as exc:  # no answer on this unit
                logger.debug("Device discovery {}: {}:{}/{}: {}", METHOD_ID, host, port, unit, exc)
                if configured:
                    result.silent.append(unit)
                return True
            result.answered = True
            if device is None:
                other_units.append(unit)
                return True
            common = device.common
            key = (
                ("serial", common.serial)
                if common.serial
                else ("common", common.manufacturer, common.model, common.version)
            )
            if key in by_identity:
                by_identity[key][1].append(unit)
                return True
            by_identity[key] = (device, [unit])
            try:  # the ratings are optional: the device counts without them
                ratings[key] = read_ratings(_reader(client, unit, deadline, run), device)
            except _Cancelled:
                return False
            except _OutOfTime:
                result.out_of_time = True
                return False
            except OSError as exc:
                logger.debug(
                    "Device discovery {}: {}:{}/{}: no ratings: {}",
                    METHOD_ID,
                    host,
                    port,
                    unit,
                    exc,
                )
            return True

        def present(unit: int) -> Optional[bool]:
            """Whether a device answers on the unit during the scan; None: stop asking."""
            try:
                _reader(client, unit, deadline, run)(40000, 2)
            except _Cancelled:
                return None
            except _OutOfTime:
                result.out_of_time = True
                return None
            except _GatewayNoAnswer:
                gateway_answers.add(unit)
                result.answered = True
                result.scan_gateway_answers += 1
                return False
            except ModbusExceptionAnswer:  # a device without SunSpec at 40000, maybe elsewhere
                return True
            except OSError:  # silent: no device there
                result.scan_silent += 1
                return False
            return True

        def scan_units(scan: _UnitScan) -> bool:
            """The unit scan; False: stop asking this host."""
            if host in scan.scanned_hosts and f"{host}:{port}" not in scan.gateways:
                return True  # scanned on another port; a port named in the hint is scanned too
            named = scan.named(host, port) or probe_gateway
            if not named and not gateway_answers and PROBE_UNIT_ID not in asked:
                asked.add(PROBE_UNIT_ID)
                if scan.remaining_s < REQUEST_TIMEOUT_S:  # no budget left to find out
                    result.scan_incomplete = True
                    return True
                started = time.monotonic()
                answer = present(PROBE_UNIT_ID)
                scan.remaining_s -= time.monotonic() - started
                if answer is None:
                    return False
                if answer:  # a device answers there: ask it like a configured unit
                    if not ask(PROBE_UNIT_ID, configured=False):
                        return False
            if not named and not gateway_answers:
                return True  # no gateway
            try:
                for unit in scan.units:
                    if unit in asked:
                        continue
                    if scan.remaining_s < REQUEST_TIMEOUT_S:
                        result.scan_incomplete = True
                        return True
                    started = time.monotonic()
                    asked.add(unit)
                    result.scanned = True
                    answer = present(unit)
                    going = answer is not None
                    if answer:
                        going = ask(unit, configured=False)
                    scan.remaining_s -= time.monotonic() - started
                    if not going:
                        return False
                return True
            finally:
                # The host's one scan: only on a port that answered. A named port that accepts
                # TCP but stays silent leaves the scan to the host's other ports.
                if result.answered or gateway_answers:
                    scan.scanned_hosts.add(host)

        try:
            if time.monotonic() + REQUEST_TIMEOUT_S > deadline:
                result.out_of_time = True
                return result
            if not client.connect():  # e.g. its only connection is not free yet
                result.notes.append(
                    f"{host}:{port} accepted TCP during the scan, but refused the Modbus "
                    "connection."
                )
                return result
            going = True
            for unit in unit_ids:
                if run.cancelled or not ask(unit, configured=True):
                    going = False
                    break
            if going and probes and not run.cancelled:
                going = run_probes()
            if going and scan is not None and not run.cancelled:
                going = scan_units(scan)
            if going and probes and not run.cancelled:
                going = run_probes()
                # A gateway its probe identified on unit 247 after the scan decided: scan its bus.
                if going and probe_gateway and scan is not None and not result.scanned:
                    if not run.cancelled and scan_units(scan) and not run.cancelled:
                        run_probes()
        finally:
            client.close()
        result.other_units = sorted(set(other_units) - set(claims))
        # A gateway: different identities, or a host named in the hint whose unit scan found a
        # device on its bus. A device first found on a configured unit id may be the host itself,
        # e.g. an inverter named for its empty RS485 bus. A named host is not probed: unit 247 is
        # a bus unit there.
        own_units = set(unit_ids)
        probe_units = [
            unit
            for unit, c in claims.items()
            if unit is not None and not (len(c) == 1 and c[0].match.probe.gateway)
        ]
        bus_device = any(units[0] not in own_units for _, units in by_identity.values()) or any(
            unit not in own_units for unit in probe_units
        )
        # The host itself, by its web interface: no device of its bus, it never counts as one.
        web_claims: dict[Optional[int], list[_Claim]] = (
            {None: claims[None]} if None in claims else {}
        )
        unit_claims: dict[Optional[int], list[_Claim]] = {
            u: c for u, c in claims.items() if u is not None
        }
        _, web_gateway = _probed_devices(host, port, web_claims, None)  # devices: by discover
        probed_devices, probed_gateway = _probed_devices(host, port, unit_claims, None)
        probed_gateway = probed_gateway or web_gateway
        named_gateway = scan is not None and scan.named(host, port) and bus_device
        identities = len(by_identity) + len(probed_devices)
        via = (
            f"{host}:{port}"
            if identities > 1 or named_gateway or probed_gateway is not None
            else None
        )
        if via is not None:
            probed_devices, unit_gateway = _probed_devices(host, port, unit_claims, via)
            probed_gateway = unit_gateway or web_gateway
        result.devices = [
            _device(
                _Seen(host, port, tuple(units), device, ratings.get(key, Ratings()), via), matches
            )
            for key, (device, units) in by_identity.items()
        ] + probed_devices
        result.gateway_answered = result.answered or bool(gateway_answers) or bool(by_identity)
        if via is not None:
            bus_units = sorted(
                [unit for _, units in by_identity.values() for unit in units] + probe_units
            )
            entry = _gateway_device(host, port, bus_units, result.other_units)
            if probed_gateway is not None:  # the gateway the probe identified, with its proposal
                entry = replace(probed_gateway, facts={**probed_gateway.facts, **entry.facts})
            result.gateway = entry
        return result


def _take(pairs: Iterable[tuple[str, int]], count: int) -> list[tuple[str, int]]:
    """The next ``count`` items of an iterator."""
    taken: list[tuple[str, int]] = []
    iterator = iter(pairs)
    for _ in range(count):
        item = next(iterator, None)
        if item is None:
            break
        taken.append(item)
    return taken


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the discovery once and print what it found as JSON.

    Args:
        argv: Command line arguments without the program name.

    Returns:
        0 if the discovery ran, 2 for invalid arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--interface-ip", default=ANY_INTERFACE_IP, help="local IPv4 address")
    parser.add_argument("--network", action="append", default=[], help="IPv4 network to scan")
    parser.add_argument("--port", action="append", type=int, default=[], help="Modbus TCP port")
    parser.add_argument("--unit-id", action="append", type=int, default=[], help="unit id to ask")
    parser.add_argument("--exclude", action="append", default=[], help="address never to ask")
    parser.add_argument("--connect-timeout", type=float, default=0.5, help="seconds per connect")
    parser.add_argument(
        "--rtu-unit-ids", default=f"1-{MAX_UNIT_ID}", help="units to scan on a gateway, e.g. 1-16"
    )
    parser.add_argument("--rtu-budget", type=float, default=300.0, help="seconds of all unit scans")
    parser.add_argument("--gateway", action="append", default=[], help="gateway to scan, ip[:port]")
    args = parser.parse_args(argv)
    values: dict[str, Any] = {
        "interface_ip": args.interface_ip,
        "networks": args.network,
        "exclude": args.exclude,
        "connect_timeout_s": args.connect_timeout,
        "rtu_unit_ids": args.rtu_unit_ids,
        "rtu_budget_s": args.rtu_budget,
        "gateways": args.gateway,
    }
    if args.port:
        values["ports"] = args.port
    if args.unit_id:
        values["unit_ids"] = args.unit_id
    try:
        hints = ModbusTcpHints(**values)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    # The registered controllers tell the types to propose; imported here, at run time, because
    # the registry imports this module.
    from aeoz.adapter.control import controller_types

    run = DiscoveryRun()
    result = ModbusTcpDiscovery(controller_types()).discover(hints, run)
    print(json.dumps(result_json(DiscoveryResult(tuple(run.devices), result.notes)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
