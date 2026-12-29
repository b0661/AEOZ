"""Device discovery of SMA devices over Speedwire (discovery method ``sma:speedwire``).

For ``duration_s`` one loop serves two sockets:

- The energy meter telegrams on UDP 9522 (multicast group 239.12.255.254), shared with running
  ``sma:energy-meter`` controllers. Every meter and Sunny Home Manager sends one about every
  second with its SUSy-ID and serial number. The socket binds to the group address (except on
  Windows), so a meter that sends by unicast to this host keeps reaching its running controller
  and is not found.
- The Speedwire discovery request, sent twice from an own socket by multicast and by unicast to
  every address in ``hosts``. SMA devices answer it to the sender's port, with their address
  only.

Every answering address and every address in ``hosts`` also gets the unicast discovery of the
inverter protocol (``smaspeedwireinverter``) within the same time: its answer names the SUSy-ID
and serial number, and a device query then the device class and type, without a login. Devices
identified so need no Modbus TCP; a hybrid inverter is still checked for Modbus TCP, because its
controller needs it.

Every other address that answered and is not a meter, and every address in ``hosts``, is then
asked for its identity over Modbus TCP, read only and in parallel, within ``PROBE_BUDGET_S``:
device class (30051), device type (30053) and serial number (30057); a hybrid or battery inverter
also for the ratings of its battery (40187 capacity, 40189 and 40191 maximum charge and discharge
power), also when it was identified over Speedwire. Through a bridge network of a container
multicast does not arrive, but unicast Speedwire and Modbus TCP to an address in ``hosts`` do.

A hybrid inverter is proposed as an ``sma:sunny-tripower-smart-energy`` controller; a hybrid or
battery inverter also as an inverter device with the inverter profile of its type
(``INVERTER_PROFILES``) and, with a battery, as a battery device with its ratings.

The request and its answer follow the SMA Speedwire discovery as EOS-Energiezentrale
(https://github.com/Akkudoktor-EOS/EOS-Energiezentrale, ``bridge/speedwire.py``, Apache-2.0)
implements it. The inverter protocol facts, the meaning of error 0x0017 and the device type names
beyond the STP SE come from RalfOGit/libspeedwire (https://github.com/RalfOGit/libspeedwire, MIT,
Copyright (c) 2021 RalfOGit). Nothing is written to a device, and the discovery never logs in.

Usage, without a running AEOZ application::

    python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery --host 192.168.1.20
"""

import argparse
import ipaddress
import json
import os
import random
import selectors
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from typing import Any, ClassVar, Optional

from loguru import logger
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from aeoz.adapter.controllers.controlabc import ControllerBaseSettings
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryResult,
    DiscoveryRun,
    FoundDevice,
    SettingsProposal,
)
from aeoz.adapter.controllers.controlmodbus import UNIT_KWARG
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.adapter.controllers.sma.smaspeedwire import (
    ANY_INTERFACE_IP,
    DISCOVERY_ANSWER_PREFIX,
    DISCOVERY_REQUEST,
    MULTICAST_ADDRESS,
    SPEEDWIRE_PORT,
    SpeedwireDecodeError,
    SpeedwireRequestSocket,
    SpeedwireSocket,
)
from aeoz.adapter.controllers.sma.smaspeedwireemeter import (
    MeterTelegram,
    decode_datagram,
    is_energy_meter_datagram,
)
from aeoz.adapter.controllers.sma.smaspeedwireinverter import (
    ANSWER_BIT,
    APP_SUSY_ID,
    COMMAND_DEVICE_QUERY,
    COMMAND_DISCOVERY,
    DeviceType,
    SpeedwireAddress,
    device_query,
    discovery_request,
    parse_device_type,
    parse_inverter_packet,
)
from aeoz.core.pydantic import Field, ValidationError, field_validator

METHOD_ID = "sma:speedwire"
METER_TYPE = "sma:energy-meter"
INVERTER_TYPE = "sma:sunny-tripower-smart-energy"

#: The request is sent at the start and once more after this time; UDP may lose a packet.
REPEAT_S = 0.5
#: Time for the Modbus probes after the listening; the margin of the method contract.
PROBE_BUDGET_S = 2.0
#: Longest wait for a datagram before the listening loop looks whether the run was cancelled.
CANCEL_POLL_S = 0.2
#: A probe makes one connection and at most four reads (identity, battery ratings), each with a
#: fifth of the budget, so that its thread ends with the budget.
PROBE_STEPS = 5
MAX_HOSTS = 16
#: At most this many addresses are probed (as EOS-Energiezentrale caps its answers).
MAX_PROBES = 32

MODBUS_PORT = 502
MODBUS_UNIT_ID = 3
REGISTER_DEVICE_CLASS = 30051
REGISTER_DEVICE_TYPE = 30053
REGISTER_SERIAL = 30057
#: Battery ratings, holding registers U32: 40187 rated capacity (Wh, "Bat.CapacRtgWh"), 40189
#: maximum charge power (W, "Inverter.WMaxCha"), 40191 maximum discharge power (W,
#: "Inverter.WMaxDsch"); read as one block, as ``smastpe`` does.
REGISTER_BATTERY_RATINGS = 40187
#: A U32 register the device does not have ("NaN" of the SMA Modbus profile).
U32_NAN = 0xFFFFFFFF

#: Products of the SUSy-IDs in energy meter telegrams. 270: SMA, EMETER-Protocol-TI-en-10, 1.3
#: "Terms". The others are not in an SMA document; libspeedwire and ioBroker.sma-em use them.
METER_PRODUCTS: dict[int, str] = {
    270: "Energy Meter",
    349: "Energy Meter 2.0",
    502: "Energy Meter 2.0",
    372: "Sunny Home Manager 2.0",
    501: "Sunny Home Manager 2.0",
}
#: Device classes (register 30051, "Nameplate.MainModel"): SMA, ClusterController_MODBUS-TI-en-18,
#: assignment table of 30051; 8009 from the parameter list of the STP SE (PARAMETER-HTML_STPxx-3SE-40).
DEVICE_CLASSES: dict[int, str] = {
    8001: "PV inverter",
    8002: "Wind power inverter",
    8007: "Battery inverter",
    8009: "Hybrid inverter",
    8033: "Load",
    8064: "Sensor",
    8065: "Energy meter",
    8128: "Communication product",
}
#: Device class of the devices an ``sma:sunny-tripower-smart-energy`` controller drives.
HYBRID_INVERTER_CLASS = 8009
#: Device classes with a battery: their battery ratings are read, they are proposed as devices.
BATTERY_INVERTER_CLASSES = frozenset({8007, HYBRID_INVERTER_CLASS})
#: Products of device types (register 30053 "Nameplate.Model", the same over Speedwire): 19048-19051
#: from the parameter list of the STP SE; the others from libspeedwire (no SMA document), for the
#: product name only.
DEVICE_TYPES: dict[int, str] = {
    19048: "Sunny Tripower 5.0 SE",
    19049: "Sunny Tripower 6.0 SE",
    19050: "Sunny Tripower 8.0 SE",
    19051: "Sunny Tripower 10.0 SE",
    9307: "Energy Meter",
    9327: "Energy Meter 2.0",
    9343: "Sunny Home Manager 2.0",
    9324: "Sunny Boy Storage 1.5",
    9325: "Sunny Boy Storage 2.0",
    9326: "Sunny Boy Storage 2.5",
    9344: "Sunny Tripower 4.0",
    9345: "Sunny Tripower 5.0",
    9346: "Sunny Tripower 6.0",
}

#: Inverter profiles (``src/aeoz/data/profile/inverter``) of device types: the STP SE from the
#: parameter list of the STP SE; the Sunny Boy Storage 2.5 from libspeedwire's type name (no SMA
#: document), not checked on a device.
INVERTER_PROFILES: dict[int, str] = {
    19048: "stp5.0-3se-40",
    19049: "stp6.0-3se-40",
    19050: "stp8.0-3se-40",
    19051: "stp10.0-3se-40",
    9326: "sbs2.5-1vl-10",
}

#: Only the group's datagrams: a meter's unicast telegrams stay with its running controller.
#: Windows cannot bind to a multicast address.
METER_BIND_ADDRESS = "" if os.name == "nt" else MULTICAST_ADDRESS

MODBUS_UNREACHABLE = "Modbus TCP not reachable: enable it in the inverter."
#: For a hybrid inverter identified over Speedwire: its controller needs Modbus TCP.
MODBUS_NEEDED = "Modbus TCP not reachable: enable it, the controller needs it."
#: Error of a device query that needs a login (libspeedwire: "not authenticated"). A Sunny
#: Tripower Smart Energy answers so; the discovery never logs in and asks Modbus TCP instead.
QUERY_NEEDS_LOGIN = 0x0017


def _ipv4(value: str) -> str:
    address = ipaddress.IPv4Address(value.strip())
    return str(address)


class SmaSpeedwireHints(DiscoveryHints):
    """Hints of the SMA Speedwire discovery."""

    interface_ip: str = Field(
        default=ANY_INTERFACE_IP,
        description=(
            "Local IPv4 address of the network interface to listen and ask on; 0.0.0.0 selects "
            "the default interface."
        ),
        examples=[ANY_INTERFACE_IP, "192.168.1.10"],
    )
    hosts: list[str] = Field(
        default_factory=list,
        max_length=MAX_HOSTS,
        description=(
            "IPv4 addresses of SMA devices to ask directly, e.g. when multicast does not reach "
            "them (container with a bridge network). Single addresses, no ranges."
        ),
        examples=[["192.168.1.20"]],
    )

    @field_validator("interface_ip")
    @classmethod
    def _check_interface_ip(cls, value: str) -> str:
        return _ipv4(value)

    @field_validator("hosts")
    @classmethod
    def _check_hosts(cls, value: list[str]) -> list[str]:
        hosts: list[str] = []
        for host in value:
            address = ipaddress.IPv4Address(host.strip())
            if address.is_multicast or address.is_unspecified:
                raise ValueError(f"{host} is no address of a device")
            if str(address) not in hosts:
                hosts.append(str(address))
        return hosts


@dataclass
class _Heard:
    """What the listening found.

    Attributes:
        telegrams: Meter telegrams by serial, the first of each.
        meter_addresses: Meter serial by source address.
        answers: Addresses that answered a discovery request, in order.
        speedwire: Speedwire address (SUSy-ID, serial) by address, from unicast answers.
        device_types: Device query answers by address.
        query_errors: Error code of a refused device query by address, e.g. 0x0017.
    """

    telegrams: dict[int, MeterTelegram] = field(default_factory=dict)
    meter_addresses: dict[str, int] = field(default_factory=dict)
    answers: list[str] = field(default_factory=list)
    speedwire: dict[str, SpeedwireAddress] = field(default_factory=dict)
    device_types: dict[str, DeviceType] = field(default_factory=dict)
    query_errors: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class BatteryRatings:
    """Ratings of the battery of an SMA inverter (registers 40187, 40189, 40191).

    Attributes:
        capacity_wh: Rated capacity in Wh.
        max_charge_w: Maximum charge power in W, None if the device does not have it.
        max_discharge_w: Maximum discharge power in W, None if the device does not have it.
    """

    capacity_wh: int
    max_charge_w: Optional[int] = None
    max_discharge_w: Optional[int] = None


@dataclass(frozen=True)
class InverterIdentity:
    """What an SMA device tells over Modbus TCP about itself.

    Attributes:
        device_class: Device class (register 30051), None if the device does not have it.
        device_type: Device type (register 30053), None if the device does not have it.
        serial: Serial number (register 30057), None if the device does not have it.
        battery: Ratings of the battery of a hybrid or battery inverter; None without a battery,
            for other devices and if they could not be read.
    """

    device_class: Optional[int]
    device_type: Optional[int]
    serial: Optional[int]
    battery: Optional[BatteryRatings] = None


def _u32(registers: Sequence[int]) -> Optional[int]:
    """A U32 of two registers, None for the "NaN" of the SMA Modbus profile."""
    value = (registers[0] << 16) | registers[1]
    return None if value == U32_NAN else value


def _battery_ratings(client: ModbusTcpClient, unit: Mapping[str, Any]) -> Optional[BatteryRatings]:
    """Battery ratings of a hybrid or battery inverter; None without battery or if not readable."""
    try:
        response = client.read_holding_registers(REGISTER_BATTERY_RATINGS, count=6, **unit)
    except ModbusException as exc:
        logger.debug("Device discovery {}: battery ratings not read: {}", METHOD_ID, exc)
        return None
    if response.isError() or len(response.registers) != 6:
        return None
    capacity, charge, discharge = (_u32(response.registers[i : i + 2]) for i in (0, 2, 4))
    if not capacity:  # no battery: "NaN" (or 0)
        return None
    return BatteryRatings(capacity, charge or None, discharge or None)


def probe_inverter(host: str, timeout: float) -> InverterIdentity:
    """Read device class, type and serial number of an SMA device over Modbus TCP; read only.

    A hybrid or battery inverter is also asked for the ratings of its battery.

    Args:
        host: IPv4 address of the device.
        timeout: Seconds for the connection and each request.

    Returns:
        The identity of the device.

    Raises:
        OSError: If the device cannot be reached or does not answer.
    """
    client = ModbusTcpClient(host, port=MODBUS_PORT, timeout=timeout, retries=0)
    try:
        if not client.connect():
            raise ConnectionError(f"Modbus TCP connection to {host}:{MODBUS_PORT} failed")
        unit: dict[str, Any] = {UNIT_KWARG: MODBUS_UNIT_ID}
        values: list[Optional[int]] = []
        for address in (REGISTER_DEVICE_CLASS, REGISTER_DEVICE_TYPE, REGISTER_SERIAL):
            try:
                response = client.read_input_registers(address, count=2, **unit)
            except ModbusException as exc:
                raise OSError(f"Modbus read {address} of {host} failed: {exc}") from exc
            if response.isError() or len(response.registers) != 2:
                raise OSError(f"Modbus read {address} of {host} failed: {response}")
            values.append(_u32(response.registers))
        device_class, device_type, serial = values
        battery = (
            _battery_ratings(client, unit) if device_class in BATTERY_INVERTER_CLASSES else None
        )
        return InverterIdentity(device_class, device_type, serial, battery)
    finally:
        client.close()


class SmaSpeedwireDiscovery(DiscoveryMethod):
    """Finds SMA energy meters, Sunny Home Managers and inverters over Speedwire."""

    METHOD_ID: ClassVar[str] = METHOD_ID
    DESCRIPTION: ClassVar[str] = (
        "Finds SMA energy meters by their Speedwire telegrams and SMA inverters by the "
        "Speedwire discovery request, and identifies inverters over Speedwire, else over "
        "Modbus TCP."
    )
    Hints: ClassVar[type[DiscoveryHints]] = SmaSpeedwireHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = (METER_TYPE, INVERTER_TYPE)
    DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ("devices.batteries", "devices.inverters")

    #: Where the request goes and where meter telegrams arrive; tests use local ports.
    request_target: ClassVar[tuple[str, int]] = (MULTICAST_ADDRESS, SPEEDWIRE_PORT)
    meter_port: ClassVar[int] = SPEEDWIRE_PORT

    @classmethod
    def default_hints(cls, configured: Mapping[str, ControllerBaseSettings]) -> DiscoveryHints:
        """Listen on the interface of the configured energy meter, if there is exactly one."""
        meters = [
            settings
            for settings in configured.values()
            if isinstance(settings, SmaEnergyMeterSettings)
        ]
        if len(meters) == 1:
            try:
                return SmaSpeedwireHints(interface_ip=meters[0].interface_ip)
            except ValidationError:  # e.g. "10.1", which the meter's socket call accepts
                pass
        return SmaSpeedwireHints()

    @classmethod
    def estimate_s(cls, hints: DiscoveryHints) -> float:
        """Listening time, probe budget and a second for the sockets."""
        return float(hints.duration_s) + PROBE_BUDGET_S + 1.0

    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        """Listen and ask for ``duration_s``, then probe the inverters within the probe budget.

        A cancelled run stops listening, probes nothing and reports only the energy meters it
        heard, which their telegrams identify in full. The devices are reported in the result, at
        the end.
        """
        if not isinstance(hints, SmaSpeedwireHints):
            raise TypeError(f"{METHOD_ID} needs SmaSpeedwireHints")
        heard = self._listen(hints, run)
        telegrams, meter_addresses, answers = heard.telegrams, heard.meter_addresses, heard.answers
        ordered = [
            address
            for address in dict.fromkeys([*answers, *hints.hosts])
            if address not in meter_addresses
        ]
        # Identified over Speedwire: no Modbus probe, except for a hybrid inverter, whose
        # controller needs Modbus TCP, and a battery inverter: their battery ratings.
        spoken = {
            address: InverterIdentity(kind.device_class, kind.device_type, sw_address.serial)
            for address, kind in heard.device_types.items()
            if kind.device_class is not None and (sw_address := heard.speedwire.get(address))
        }
        # Identity probes before the probes of battery inverters known over Speedwire.
        to_probe = [address for address in ordered if address not in spoken] + [
            address
            for address in ordered
            if address in spoken and spoken[address].device_class in BATTERY_INVERTER_CLASSES
        ]
        # The addresses the user named are always asked; answers fill the rest of the probes.
        named = [address for address in to_probe if address in hints.hosts]
        unnamed = [address for address in to_probe if address not in hints.hosts]
        probed = set(named + unnamed[: max(MAX_PROBES - len(named), 0)])
        for address in to_probe:
            if address not in spoken and address in probed:
                logger.debug(
                    "Device discovery {}: {} not identified over Speedwire, asking Modbus TCP",
                    METHOD_ID,
                    address,
                )
        devices = [self._meter(telegram, hints, meter_addresses) for telegram in telegrams.values()]
        if run.cancelled:
            # The inverters are only known in full after their probes: an entry without them
            # would replace a complete one of an earlier search in the report.
            return DiscoveryResult(
                devices=tuple(devices),
                notes=("The search was cancelled before the inverters were identified.",),
            )
        modbus = self._probe([a for a in to_probe if a in probed])
        notes: list[str] = []
        skipped = [
            address for address in to_probe if address not in probed and address not in spoken
        ]
        if skipped:
            devices_text = "device" if len(skipped) == 1 else "devices"
            notes.append(
                f"{len(skipped)} further SMA {devices_text} answered but were not asked over "
                f"Modbus TCP: {', '.join(skipped)}. Give their addresses in hosts."
            )
        unchecked: list[str] = []  # hybrids beyond the probe cap, reachable nowhere

        def serial_of(address: str) -> Optional[int]:
            identity = spoken.get(address) or modbus.get(address)
            if identity is not None and identity.serial is not None:
                return identity.serial
            sw_address = heard.speedwire.get(address)
            return None if sw_address is None else sw_address.serial

        def speedwire_facts(addresses: Sequence[str]) -> dict[str, str]:
            """SUSy-ID from the unicast answer, and why a device query gave nothing."""
            facts: dict[str, str] = {}
            for a in addresses:
                if a in heard.speedwire and "susy_id" not in facts:
                    facts["susy_id"] = str(heard.speedwire[a].susy_id)
                error = heard.query_errors.get(a)
                if error is not None and "speedwire_query" not in facts:
                    reason = "needs a login" if error == QUERY_NEEDS_LOGIN else "error"
                    facts["speedwire_query"] = f"refused, {reason} (0x{error:04x})"
            return facts

        # One device per serial (e.g. LAN and WLAN); an address without serial is its own group.
        groups: dict[object, list[str]] = {}
        for address in ordered:
            if address in skipped:
                continue
            serial = serial_of(address)
            groups.setdefault(address if serial is None else serial, []).append(address)
        for addresses in groups.values():
            identity = next(
                (spoken[a] for a in addresses if a in spoken),
                next((modbus[a] for a in addresses if a in modbus), None),
            )
            if identity is None:
                heard_from = [a for a in addresses if a in answers or a in heard.speedwire]
                if not heard_from:
                    notes.extend(
                        f"{a} answered neither the Speedwire request nor Modbus TCP."
                        for a in addresses
                    )
                    continue
                serial = serial_of(heard_from[0])
                facts = {**speedwire_facts(heard_from), "modbus": MODBUS_UNREACHABLE}
                if len(heard_from) > 1:
                    facts["other_addresses"] = ", ".join(heard_from[1:])
                devices.append(
                    FoundDevice(
                        METHOD_ID,
                        "SMA",
                        product="SMA device",
                        serial=None if serial is None else str(serial),
                        address=heard_from[0],
                        facts=facts,
                    )
                )
                continue
            # A hybrid inverter is proposed with an address where Modbus TCP answers.
            reachable = [a for a in addresses if a in modbus]
            address = addresses[0]
            if identity.device_class == HYBRID_INVERTER_CLASS and reachable:
                address = reachable[0]
            facts = {
                **speedwire_facts(addresses),
                "identified_by": "speedwire" if any(a in spoken for a in addresses) else "modbus",
            }
            asked = any(a in probed for a in addresses)  # beyond the probe cap: not asked
            if identity.device_class == HYBRID_INVERTER_CLASS and not reachable:
                if asked:
                    facts["modbus"] = MODBUS_NEEDED
                else:
                    unchecked.append(address)
            others = [a for a in addresses if a != address]
            battery = next(
                (modbus[a].battery for a in addresses if a in modbus and modbus[a].battery), None
            )
            identity = replace(identity, battery=battery)
            devices.append(self._inverter(address, identity, others, facts))
        if unchecked:
            if len(unchecked) == 1:
                text = "1 SMA inverter was not checked for Modbus TCP, which its controller needs"
            else:
                text = (
                    f"{len(unchecked)} SMA inverters were not checked for Modbus TCP, which their "
                    "controller needs"
                )
            notes.append(f"{text}: {', '.join(unchecked)}. Give the addresses in hosts.")
        if not devices:
            notes.append(
                "No SMA device answered. In a container with a bridge network Speedwire "
                "multicast does not arrive: use the host network or give the device addresses "
                "in hosts."
            )
        elif not ordered:  # nothing but meters: no address to ask
            notes.append(
                "No SMA inverter answered: inverters answer only with Speedwire enabled; give "
                "their addresses in hosts."
            )
        return DiscoveryResult(devices=tuple(devices), notes=tuple(notes))

    def _listen(self, hints: SmaSpeedwireHints, run: DiscoveryRun) -> _Heard:
        """Listen and ask for ``duration_s``, or until the run is cancelled; identify devices."""
        heard = _Heard()
        port = self.request_target[1]
        targets = [self.request_target, *((host, port) for host in hints.hosts)]
        # Our address in the inverter protocol: a random serial, so that no other tool on the
        # network gets our answers and we not theirs; answers must name it and a packet ID.
        me = SpeedwireAddress(APP_SUSY_ID, random.randint(0x10000000, 0xFFFFFFFE))  # noqa: S311
        pending: dict[int, tuple[str, int]] = {}
        asked: set[str] = set()
        packet_ids = iter(range(random.randint(1, 0x6FFF), 0x8000))  # noqa: S311
        with (
            SpeedwireSocket(
                hints.interface_ip,
                port=self.meter_port,
                timeout=0.1,
                bind_address=METER_BIND_ADDRESS,
            ) as listener,
            SpeedwireRequestSocket(hints.interface_ip) as request_socket,
            selectors.DefaultSelector() as selector,
        ):

            def ask(address: str, command: int, device: Optional[SpeedwireAddress] = None) -> None:
                packet_id = next(packet_ids, None)
                if packet_id is None:
                    return
                pending[packet_id] = (address, command)
                if device is None:
                    request = discovery_request(me, packet_id)
                else:
                    request = device_query(me, device, packet_id)
                _send(request_socket, request, (address, port))

            selector.register(listener, selectors.EVENT_READ)
            selector.register(request_socket, selectors.EVENT_READ)
            start = time.monotonic()
            deadline = start + hints.duration_s
            sends = [start, start + REPEAT_S]
            while (now := time.monotonic()) < deadline and not run.cancelled:
                if sends and now >= sends[0]:
                    sends.pop(0)
                    for target in targets:
                        _send(request_socket, DISCOVERY_REQUEST, target)
                    for host in hints.hosts:
                        if host not in asked:
                            asked.add(host)
                            ask(host, COMMAND_DISCOVERY)
                # At most CANCEL_POLL_S, so that a cancel is seen soon.
                timeout = min([deadline, *sends[:1], now + CANCEL_POLL_S]) - now
                for key, _events in selector.select(max(timeout, 0.0)):
                    datagram = (
                        listener.receive_datagram()
                        if key.fileobj is listener
                        else request_socket.receive_datagram()
                    )
                    if datagram is None:
                        continue
                    packet, address = datagram
                    if packet.startswith(DISCOVERY_ANSWER_PREFIX):  # to the sender or to the group
                        if address not in heard.answers:
                            heard.answers.append(address)
                        if address not in asked:
                            asked.add(address)
                            ask(address, COMMAND_DISCOVERY)
                    elif key.fileobj is listener and is_energy_meter_datagram(packet):
                        try:
                            telegram = decode_datagram(packet, source_ip=address)
                        except SpeedwireDecodeError as exc:
                            logger.debug("Device discovery {}: {}", METHOD_ID, exc)
                            continue
                        heard.telegrams.setdefault(telegram.serial_number, telegram)
                        heard.meter_addresses.setdefault(address, telegram.serial_number)
                    elif key.fileobj is request_socket:
                        self._answer(heard, me, pending, packet, address, ask)
        return heard

    @staticmethod
    def _answer(
        heard: _Heard,
        me: SpeedwireAddress,
        pending: dict[int, tuple[str, int]],
        packet: bytes,
        address: str,
        ask: Callable[[str, int, Optional[SpeedwireAddress]], None],
    ) -> None:
        """Take an inverter protocol answer to one of our requests; ignore anything else."""
        try:
            reply = parse_inverter_packet(packet)
        except SpeedwireDecodeError as exc:
            logger.debug("Device discovery {}: {}: {}", METHOD_ID, address, exc)
            return
        if reply is None or reply.destination.serial != me.serial:
            return
        request = pending.get(reply.packet_id)
        if request is None or request != (address, reply.command & ~ANSWER_BIT):
            return
        if not reply.command & ANSWER_BIT:
            return
        del pending[reply.packet_id]
        if reply.error:
            logger.debug(
                "Device discovery {}: {} refused command 0x{:08x} with error 0x{:04x}",
                METHOD_ID,
                address,
                request[1],
                reply.error,
            )
            if request[1] == COMMAND_DEVICE_QUERY:  # e.g. 0x0017: needs a login, which we never do
                heard.query_errors[address] = reply.error
            return
        if request[1] == COMMAND_DISCOVERY:
            heard.speedwire.setdefault(address, reply.source)
            if address not in heard.answers:
                heard.answers.append(address)
            ask(address, COMMAND_DEVICE_QUERY, reply.source)
        else:
            heard.device_types[address] = parse_device_type(reply.records)

    @staticmethod
    def _probe(addresses: Sequence[str]) -> dict[str, InverterIdentity]:
        """Identities of the addresses that answered Modbus TCP within the probe budget."""
        if not addresses:
            return {}
        executor = ThreadPoolExecutor(max_workers=len(addresses))
        futures: dict[str, Future[InverterIdentity]] = {
            address: executor.submit(probe_inverter, address, PROBE_BUDGET_S / PROBE_STEPS)
            for address in addresses
        }
        wait(futures.values(), timeout=PROBE_BUDGET_S)
        executor.shutdown(wait=False, cancel_futures=True)
        identities: dict[str, InverterIdentity] = {}
        for address, future in futures.items():
            if not future.done() or future.cancelled():
                continue
            try:
                identities[address] = future.result()
            except OSError as exc:
                logger.debug("Device discovery {}: {}: {}", METHOD_ID, address, exc)
        return identities

    @staticmethod
    def _meter(
        telegram: MeterTelegram, hints: SmaSpeedwireHints, meter_addresses: Mapping[str, int]
    ) -> FoundDevice:
        settings: dict[str, Any] = {"serial": telegram.serial_number}
        if hints.interface_ip != ANY_INTERFACE_IP:
            settings["interface_ip"] = hints.interface_ip
        facts = {"susy_id": str(telegram.susy_id)}
        others = [
            address
            for address, serial in meter_addresses.items()
            if serial == telegram.serial_number and address != telegram.source_ip
        ]
        if others:
            facts["other_addresses"] = ", ".join(others)
        return FoundDevice(
            METHOD_ID,
            "SMA",
            product=METER_PRODUCTS.get(telegram.susy_id),
            serial=str(telegram.serial_number),
            address=telegram.source_ip,
            proposals=(SettingsProposal(METER_TYPE, settings, ("serial",)),),
            facts=facts,
        )

    @staticmethod
    def _inverter(
        address: str,
        identity: InverterIdentity,
        other_addresses: Sequence[str] = (),
        known_facts: Optional[Mapping[str, str]] = None,
    ) -> FoundDevice:
        facts: dict[str, str] = dict(known_facts or {})
        if other_addresses:
            facts["other_addresses"] = ", ".join(other_addresses)
        if identity.device_class is not None:
            name = DEVICE_CLASSES.get(identity.device_class, "unknown")
            facts["device_class"] = f"{identity.device_class} ({name})"
        if identity.device_type is not None:
            facts["device_type"] = str(identity.device_type)
        product = DEVICE_TYPES.get(identity.device_type or -1) or DEVICE_CLASSES.get(
            identity.device_class or -1
        )
        return FoundDevice(
            METHOD_ID,
            "SMA",
            product=product,
            serial=None if identity.serial is None else str(identity.serial),
            address=address,
            proposals=_inverter_proposals(address, identity),
            facts=facts,
        )


def _inverter_proposals(address: str, identity: InverterIdentity) -> tuple[SettingsProposal, ...]:
    """Controller of a hybrid; inverter device by its profile and battery device by its ratings."""
    proposals: list[SettingsProposal] = []
    if identity.device_class == HYBRID_INVERTER_CLASS:
        proposals.append(SettingsProposal(INVERTER_TYPE, {"host": address}, ("host",)))
    if identity.device_class not in BATTERY_INVERTER_CLASSES:
        return tuple(proposals)
    profile = INVERTER_PROFILES.get(identity.device_type or -1)
    if profile is not None:
        proposals.append(
            SettingsProposal(None, {"inverter_profile": profile}, config_key="devices.inverters")
        )
    ratings = identity.battery
    if ratings is not None:
        adjustment = {
            key: value
            for key, value in (
                ("nominal_capacity_wh", ratings.capacity_wh),
                ("max_charge_power_w", ratings.max_charge_w),
                ("max_discharge_power_w", ratings.max_discharge_w),
            )
            if value
        }
        proposals.append(
            SettingsProposal(
                None, {"profile_adjustment": adjustment}, config_key="devices.batteries"
            )
        )
    return tuple(proposals)


def _send(request_socket: SpeedwireRequestSocket, request: bytes, target: tuple[str, int]) -> None:
    try:
        request_socket.sendto(request, target)
    except OSError as exc:  # e.g. no route for multicast: the other targets still count
        logger.debug("Device discovery {}: request to {} failed: {}", METHOD_ID, target, exc)


def result_json(result: DiscoveryResult) -> dict[str, Any]:
    """JSON compatible view of a discovery result, for the command line."""
    return {
        "devices": [
            {
                "vendor": device.vendor,
                "product": device.product,
                "serial": device.serial,
                "address": device.address,
                "proposals": [
                    {
                        "config_key": p.config_key,
                        "controller_type": p.controller_type,
                        "settings": dict(p.settings),
                    }
                    for p in device.proposals
                ],
                "facts": dict(device.facts),
            }
            for device in result.devices
        ],
        "notes": list(result.notes),
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the discovery once and print what it found as JSON.

    Args:
        argv: Command line arguments without the program name.

    Returns:
        0 if the discovery ran, 1 if it could not run, 2 for invalid arguments.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--interface-ip", default=ANY_INTERFACE_IP, help="local IPv4 address")
    parser.add_argument("--host", action="append", default=[], help="device address to ask")
    parser.add_argument("--duration", type=float, default=3.0, help="seconds to listen")
    args = parser.parse_args(argv)
    try:
        hints = SmaSpeedwireHints(
            interface_ip=args.interface_ip, hosts=args.host, duration_s=args.duration
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    try:
        result = SmaSpeedwireDiscovery().discover(hints, DiscoveryRun())
    except OSError as exc:
        print(f"ERROR: discovery not possible: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result_json(result), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
