"""Device discovery ``sunspec:modbus``: SunSpec devices over Modbus TCP (ADR 0030, ADR 0031).

The method scans an IPv4 address range for hosts that accept a TCP connection on the Modbus
ports, at most ``MAX_PARALLEL_CONNECTS`` at a time. It asks each host that accepts on one Modbus
connection, one request at a time, for the SunSpec marker on the unit ids of the hints and
reads the identity of each SunSpec device it finds (``sunspecmodbus``). A device that answers on
several unit ids is one found device, by its serial number. Hosts that answer Modbus but have no
SunSpec device are named in a note. Nothing is written. A device that a controller type declares
(``SUNSPEC_MATCHES``) gets that controller proposed; every device with ratings gets its inverter
and battery device proposed.

The address range is ``networks`` or, without it, the /24 network of ``interface_ip`` (of the
default interface for 0.0.0.0), at most ``MAX_ADDRESSES`` addresses. The hosts of configured
controllers are never asked: they may allow only one Modbus connection, the controller's.

Usage, without a running AEOZ application::

    python -m aeoz.adapter.controllers.sunspec.sunspecdiscovery --network 192.168.1.0/24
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
from dataclasses import dataclass, field
from typing import Any, ClassVar, Optional

from loguru import logger
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from aeoz.adapter.controllers.controlabc import (
    ControllerBase,
    ControllerBaseSettings,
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

METHOD_ID = "sunspec:modbus"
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
#: A documentation address (RFC 5737): a UDP socket "connected" to it names the local address of
#: the default route; no packet is sent.
ROUTE_PROBE_ADDRESS = "192.0.2.1"


def _ipv4(value: str) -> str:
    """A single IPv4 address as text, or a ValueError."""
    return str(ipaddress.IPv4Address(value.strip()))


def _mark_unused_read_only(schema: dict[str, Any]) -> None:
    """``duration_s`` does not apply, ``configured_hosts`` is set by the AEOZ application."""
    for name in ("duration_s", "configured_hosts"):
        prop = schema.get("properties", {}).get(name)
        if prop is not None:
            prop["readOnly"] = True
    duration = schema.get("properties", {}).get("duration_s")
    if duration is not None:
        duration["description"] = "Not used by this method: it does not listen."


class SunSpecModbusHints(DiscoveryHints):
    """Hints of the SunSpec discovery over Modbus TCP."""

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
    configured_hosts: list[str] = Field(
        default_factory=list,
        description=(
            "Hosts of the configured controllers, never asked; set by the AEOZ application."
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

    @model_validator(mode="after")
    def _refuse_configured_hosts(self) -> "SunSpecModbusHints":
        # Validation only sees the hints the user gave; default_hints builds its own.
        if "configured_hosts" in self.model_fields_set:
            raise ValueError("configured_hosts is set by the AEOZ application.")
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


def default_interface_ip() -> str:
    """Local IPv4 address of the default route; 0.0.0.0 if there is none."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((ROUTE_PROBE_ADDRESS, 9))
            return str(probe.getsockname()[0])
        except OSError:
            return ANY_INTERFACE_IP


def scan_addresses(hints: SunSpecModbusHints) -> list[str]:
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


def _accepts(host: str, port: int, timeout_s: float) -> bool:
    """Whether the host accepts a TCP connection on the port."""
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


class _OutOfTime(Exception):
    """The time of the estimate is used up."""


class _Cancelled(Exception):
    """The run was cancelled."""


def _reader(client: ModbusTcpClient, unit: int, deadline: float, run: DiscoveryRun) -> Read:
    """``read(address, count)`` of one unit, as ``sunspecmodbus`` expects it.

    A read after the run was cancelled raises ``_Cancelled``; one that could end past
    ``deadline`` (``time.monotonic``) raises ``_OutOfTime``.
    """
    kwargs: dict[str, Any] = {UNIT_KWARG: unit}

    def read(address: int, count: int) -> list[int]:
        if run.cancelled:
            raise _Cancelled()
        if time.monotonic() + REQUEST_TIMEOUT_S > deadline:
            raise _OutOfTime()
        if not client.connected and not client.connect():
            raise ConnectionError("Modbus TCP connection lost")
        try:
            response = client.read_holding_registers(address, count=count, **kwargs)
        except ModbusException as exc:  # e.g. no answer within the timeout
            raise OSError(str(exc)) from exc
        if response.isError():
            code = int(getattr(response, "exception_code", 0) or 0)
            if code in GATEWAY_NO_ANSWER:  # the device behind a gateway did not answer
                raise OSError(f"gateway: no answer from unit {unit} (Modbus exception {code})")
            raise ModbusExceptionAnswer(code)
        return list(response.registers)

    return read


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
        settings: dict[str, Any] = {"host": host}
        fields = self.settings_class.model_fields
        if "port" in fields and port != fields["port"].default:
            settings["port"] = port
        if self.match.unit_id_offset is not None:
            unit_id = unit + self.match.unit_id_offset
            if not 0 <= unit_id <= 255:
                return None
            if "unit_id" not in fields or unit_id != fields["unit_id"].default:
                settings["unit_id"] = unit_id
        return settings


@dataclass(frozen=True)
class _Seen:
    """A SunSpec device as one host answered it.

    Attributes:
        host: Host name or IPv4 address.
        port: Modbus TCP port.
        units: Unit ids the device answered on, in the order asked.
        device: The device, as ``identify`` returned it on the first of them.
        ratings: Its ratings; empty if it tells none or they could not be read.
    """

    host: str
    port: int
    units: tuple[int, ...]
    device: SunSpecDevice
    ratings: Ratings


def _controller_matches(
    controllers: Mapping[str, type[ControllerBase]],
) -> tuple[ControllerMatch, ...]:
    """The SunSpec matches of the controller types, in the order they are tried."""
    return tuple(
        ControllerMatch(controller_type, match, controller_class.Settings)
        for controller_type, controller_class in controllers.items()
        for match in controller_class.SUNSPEC_MATCHES
    )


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
    return FoundDevice(
        METHOD_ID,
        common.manufacturer or "SunSpec",
        product=common.model or None,
        serial=common.serial or None,
        address=f"{seen.host}:{seen.port}/{seen.units[0]}",
        proposals=_proposals(seen, matches),
        facts=facts,
    )


class SunSpecModbusDiscovery(DiscoveryMethod):
    """Finds SunSpec devices by an address-range scan over Modbus TCP."""

    METHOD_ID: ClassVar[str] = METHOD_ID
    DESCRIPTION: ClassVar[str] = (
        "Scans the local network for SunSpec devices over Modbus TCP (e.g. inverters, batteries "
        "and meters of many vendors), names them by their SunSpec common model and proposes "
        "inverter and battery devices by their ratings, and the controller where a controller type "
        "drives the device. Takes a minute or more; the hosts of configured controllers are not "
        "asked."
    )
    Hints: ClassVar[type[DiscoveryHints]] = SunSpecModbusHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = ()
    DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ("devices.batteries", "devices.inverters")

    @classmethod
    def proposed_controller_types(
        cls, controllers: Mapping[str, type[ControllerBase]]
    ) -> tuple[str, ...]:
        """The controller types that declare ``SUNSPEC_MATCHES``; the method knows no vendor."""
        return tuple(dict.fromkeys(m.controller_type for m in _controller_matches(controllers)))

    @classmethod
    def default_hints(cls, configured: Mapping[str, ControllerBaseSettings]) -> DiscoveryHints:
        """The model defaults, and the hosts of the configured controllers to leave alone."""
        hosts = sorted(
            {
                str(host).strip()
                for settings in configured.values()
                if (host := getattr(settings, "host", None))
            }
        )
        # Built without validation: the validator refuses configured_hosts the user gives.
        return SunSpecModbusHints.model_construct(configured_hosts=hosts)

    @classmethod
    def estimate_s(cls, hints: DiscoveryHints) -> float:
        """The connects, ``MAX_PARALLEL_CONNECTS`` at a time, and a reserve for asking hosts."""
        if not isinstance(hints, SunSpecModbusHints):
            return IDENTIFY_RESERVE_S
        try:
            count = len(scan_addresses(hints))
        except OSError:  # no interface: the scan ends at once
            count = 0
        rounds = math.ceil(count * len(hints.ports) / MAX_PARALLEL_CONNECTS)
        return rounds * hints.connect_timeout_s + IDENTIFY_RESERVE_S

    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        """Scan, ask the hosts that accept and report each SunSpec device when identified."""
        if not isinstance(hints, SunSpecModbusHints):
            raise TypeError(f"{METHOD_ID} needs SunSpecModbusHints, not {type(hints).__name__}.")
        # Identification stops in time to return within the estimate.
        deadline = time.monotonic() + self.estimate_s(hints) - 1.0
        notes: list[str] = []
        try:
            addresses = scan_addresses(hints)
        except OSError as exc:
            return DiscoveryResult(notes=(str(exc),))
        skipped = self._skipped_hosts(hints, notes)
        targets = [address for address in addresses if address not in skipped]
        left_out = len(addresses) - len(targets)
        if left_out:
            were = "address was" if left_out == 1 else "addresses were"
            notes.append(
                f"{left_out} {were} not asked: hosts of configured controllers and excluded ones."
            )
        accepting = self._scan(targets, hints.ports, hints.connect_timeout_s, run)
        matches = _controller_matches(self.controllers)
        reported: set[str] = set()  # serials: a device on two ports is one device
        without_sunspec: list[str] = []  # host:port that answered every unit id, no SunSpec
        for index, (host, port) in enumerate(accepting):
            if run.cancelled:
                break
            run.progress("identification", index, len(accepting))
            result = self._ask_host(host, port, hints.unit_ids, run, deadline, matches)
            for device in result.devices:
                if device.serial is not None:
                    if device.serial in reported:
                        continue
                    reported.add(device.serial)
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
            if not result.devices and not result.sunspec and result.silent:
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
            elif not result.devices and result.answered and not result.sunspec:
                without_sunspec.append(f"{host}:{port}")
        # A note, not found devices: a note is replaced by the next search, it cannot go stale
        # when a later search with other unit ids finds a SunSpec device there.
        if without_sunspec:
            notes.append(
                f"Modbus TCP without SunSpec on unit ids "
                f"{', '.join(str(u) for u in hints.unit_ids)}: {', '.join(without_sunspec)}."
            )
        if not run.cancelled:
            run.progress("identification", len(accepting), len(accepting))
        if targets and not accepting and not run.cancelled:
            notes.append(
                f"No host of the {len(targets)} "
                f"{'address' if len(targets) == 1 else 'addresses'} accepted Modbus TCP on port "
                f"{', '.join(str(p) for p in hints.ports)}: enable Modbus TCP on the device, or "
                "give its network."
            )
        return DiscoveryResult(notes=tuple(notes))

    @staticmethod
    def _skipped_hosts(hints: SunSpecModbusHints, notes: list[str]) -> set[str]:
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
        addresses: Sequence[str], ports: Sequence[int], timeout_s: float, run: DiscoveryRun
    ) -> list[tuple[str, int]]:
        """The (host, port) pairs that accept a TCP connection, in address order."""
        if run.cancelled:
            return []
        pairs = [(address, port) for address in addresses for port in ports]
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
    ) -> _HostResult:
        """The SunSpec devices of one host, merged by serial number over the unit ids."""
        result = _HostResult()
        client = ModbusTcpClient(host, port=port, timeout=REQUEST_TIMEOUT_S, retries=0)
        by_identity: dict[tuple[str, ...], tuple[SunSpecDevice, list[int]]] = {}
        ratings: dict[tuple[str, ...], Ratings] = {}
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
            for unit in unit_ids:
                if run.cancelled:
                    break
                try:
                    device = identify(_reader(client, unit, deadline, run))
                except _Cancelled:
                    break
                except _OutOfTime:
                    result.out_of_time = True
                    break
                except ModbusExceptionAnswer:
                    result.answered = True
                    continue
                except SunSpecError as exc:
                    result.answered = result.sunspec = True
                    result.notes.append(f"{host}:{port}/{unit}: {exc}")
                    continue
                except OSError as exc:  # no answer on this unit
                    logger.debug(
                        "Device discovery {}: {}:{}/{}: {}", METHOD_ID, host, port, unit, exc
                    )
                    result.silent.append(unit)
                    continue
                result.answered = True
                if device is None:
                    continue
                common = device.common
                key = (
                    ("serial", common.serial)
                    if common.serial
                    else ("common", common.manufacturer, common.model, common.version)
                )
                if key in by_identity:
                    by_identity[key][1].append(unit)
                    continue
                by_identity[key] = (device, [unit])
                try:  # the ratings are optional: the device counts without them
                    ratings[key] = read_ratings(_reader(client, unit, deadline, run), device)
                except _Cancelled:
                    break
                except _OutOfTime:
                    result.out_of_time = True
                    break
                except OSError as exc:
                    logger.debug(
                        "Device discovery {}: {}:{}/{}: no ratings: {}",
                        METHOD_ID,
                        host,
                        port,
                        unit,
                        exc,
                    )
        finally:
            client.close()
        result.devices = [
            _device(_Seen(host, port, tuple(units), device, ratings.get(key, Ratings())), matches)
            for key, (device, units) in by_identity.items()
        ]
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
    args = parser.parse_args(argv)
    values: dict[str, Any] = {
        "interface_ip": args.interface_ip,
        "networks": args.network,
        "exclude": args.exclude,
        "connect_timeout_s": args.connect_timeout,
    }
    if args.port:
        values["ports"] = args.port
    if args.unit_id:
        values["unit_ids"] = args.unit_id
    try:
        hints = SunSpecModbusHints(**values)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    # The registered controllers tell the types to propose; imported here, at run time, because
    # the registry imports this module.
    from aeoz.adapter.control import controller_types

    run = DiscoveryRun()
    result = SunSpecModbusDiscovery(controller_types()).discover(hints, run)
    print(json.dumps(result_json(DiscoveryResult(tuple(run.devices), result.notes)), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
