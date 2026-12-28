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

Every address that answered and is not a meter, and every address in ``hosts``, is then asked
for its identity over Modbus TCP, read only and in parallel, within ``PROBE_BUDGET_S``: device
class (30051), device type (30053) and serial number (30057). Through a bridge network of a
container multicast does not arrive, but Modbus TCP to an address in ``hosts`` does.

The request and its answer follow the SMA Speedwire discovery as EOS-Energiezentrale
(https://github.com/Akkudoktor-EOS/EOS-Energiezentrale, ``bridge/speedwire.py``, Apache-2.0)
implements it. Nothing is written to a device.

Usage, without a running AEOZ application::

    python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery --host 192.168.1.20
"""

import argparse
import ipaddress
import json
import os
import selectors
import socket
import sys
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any, ClassVar, Optional

from loguru import logger
from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from aeoz.adapter.controllers.controlabc import ControllerBaseSettings
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryResult,
    FoundDevice,
    SettingsProposal,
)
from aeoz.adapter.controllers.controlmodbus import UNIT_KWARG
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.adapter.controllers.sma.smaspeedwire import (
    ANY_INTERFACE_IP,
    MULTICAST_ADDRESS,
    SPEEDWIRE_PORT,
    MeterTelegram,
    SpeedwireDecodeError,
    SpeedwireListener,
    decode_datagram,
    is_energy_meter_datagram,
)
from aeoz.core.pydantic import Field, ValidationError, field_validator

METHOD_ID = "sma:speedwire"
METER_TYPE = "sma:energy-meter"
INVERTER_TYPE = "sma:sunny-tripower-smart-energy"

#: Speedwire discovery request: "SMA\0", tag 0x02A0 group 0xFFFFFFFF, discovery tag.
REQUEST = bytes.fromhex("534d4100000402a0ffffffff0000002000000000")
#: Start of an answer: "SMA\0", tag 0x02A0 group 1, then the discovery tag.
ANSWER_PREFIX = bytes.fromhex("534d4100000402a000000001000200000001")
#: The request is sent at the start and once more after this time; UDP may lose a packet.
REPEAT_S = 0.5
#: Time for the Modbus probes after the listening; the margin of the method contract.
PROBE_BUDGET_S = 2.0
#: A probe makes one connection and three reads, each with a quarter of the budget, so that its
#: thread ends with the budget.
PROBE_STEPS = 4
MAX_HOSTS = 16
#: At most this many addresses are probed (as EOS-Energiezentrale caps its answers).
MAX_PROBES = 32

MODBUS_PORT = 502
MODBUS_UNIT_ID = 3
REGISTER_DEVICE_CLASS = 30051
REGISTER_DEVICE_TYPE = 30053
REGISTER_SERIAL = 30057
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
#: Products of device types (register 30053, "Nameplate.Model"): parameter list of the STP SE.
DEVICE_TYPES: dict[int, str] = {
    19048: "Sunny Tripower 5.0 SE",
    19049: "Sunny Tripower 6.0 SE",
    19050: "Sunny Tripower 8.0 SE",
    19051: "Sunny Tripower 10.0 SE",
}

#: Only the group's datagrams: a meter's unicast telegrams stay with its running controller.
#: Windows cannot bind to a multicast address.
METER_BIND_ADDRESS = "" if os.name == "nt" else MULTICAST_ADDRESS

MODBUS_UNREACHABLE = "Modbus TCP not reachable: enable it in the inverter."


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


@dataclass(frozen=True)
class InverterIdentity:
    """What an SMA device tells over Modbus TCP about itself.

    Attributes:
        device_class: Device class (register 30051), None if the device does not have it.
        device_type: Device type (register 30053), None if the device does not have it.
        serial: Serial number (register 30057), None if the device does not have it.
    """

    device_class: Optional[int]
    device_type: Optional[int]
    serial: Optional[int]


def probe_inverter(host: str, timeout: float) -> InverterIdentity:
    """Read device class, type and serial number of an SMA device over Modbus TCP; read only.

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
            value = (response.registers[0] << 16) | response.registers[1]
            values.append(None if value == U32_NAN else value)
        return InverterIdentity(*values)
    finally:
        client.close()


class SmaSpeedwireDiscovery(DiscoveryMethod):
    """Finds SMA energy meters, Sunny Home Managers and inverters over Speedwire."""

    METHOD_ID: ClassVar[str] = METHOD_ID
    DESCRIPTION: ClassVar[str] = (
        "Finds SMA energy meters by their Speedwire telegrams and SMA inverters by the "
        "Speedwire discovery request, then asks inverters for their type over Modbus TCP."
    )
    Hints: ClassVar[type[DiscoveryHints]] = SmaSpeedwireHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = (METER_TYPE, INVERTER_TYPE)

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

    def discover(self, hints: DiscoveryHints) -> DiscoveryResult:
        """Listen and ask for ``duration_s``, then probe the inverters within the probe budget."""
        if not isinstance(hints, SmaSpeedwireHints):
            raise TypeError(f"{METHOD_ID} needs SmaSpeedwireHints")
        telegrams, meter_addresses, answers = self._listen(hints)
        ordered = [
            address
            for address in dict.fromkeys([*answers, *hints.hosts])
            if address not in meter_addresses
        ]
        # The addresses the user named are always asked; answers fill the rest of the probes.
        named = [address for address in ordered if address in hints.hosts]
        unnamed = [address for address in ordered if address not in hints.hosts]
        kept = set(named + unnamed[: max(MAX_PROBES - len(named), 0)])
        candidates = [address for address in ordered if address in kept]
        identities = self._probe(candidates)

        devices = [self._meter(telegram, hints, meter_addresses) for telegram in telegrams.values()]
        notes: list[str] = []
        skipped = [address for address in ordered if address not in kept]
        if skipped:
            devices_text = "device" if len(skipped) == 1 else "devices"
            notes.append(
                f"{len(skipped)} further SMA {devices_text} answered but were not asked over "
                f"Modbus TCP: {', '.join(skipped)}. Give their addresses in hosts."
            )
        addresses_of: dict[int, list[str]] = {}  # one device per serial, e.g. LAN and WLAN
        for address in candidates:
            identity = identities.get(address)
            if identity is not None and identity.serial is not None:
                addresses_of.setdefault(identity.serial, []).append(address)
        for address in candidates:
            identity = identities.get(address)
            if identity is not None:
                others = (
                    addresses_of.get(identity.serial, [address])
                    if identity.serial is not None
                    else []
                )
                if others and others[0] != address:
                    continue  # reported with the first address of this serial
                devices.append(self._inverter(address, identity, others[1:]))
            elif address in answers:
                devices.append(
                    FoundDevice(
                        METHOD_ID,
                        "SMA",
                        product="SMA device",
                        address=address,
                        facts={"modbus": MODBUS_UNREACHABLE},
                    )
                )
            else:
                notes.append(f"{address} answered neither the Speedwire request nor Modbus TCP.")
        if not devices:
            notes.append(
                "No SMA device answered. In a container with a bridge network Speedwire "
                "multicast does not arrive: use the host network or give the device addresses "
                "in hosts."
            )
        elif not candidates:
            notes.append(
                "No SMA inverter answered: inverters answer only with Speedwire enabled; give "
                "their addresses in hosts."
            )
        return DiscoveryResult(devices=tuple(devices), notes=tuple(notes))

    def _listen(
        self, hints: SmaSpeedwireHints
    ) -> tuple[dict[int, MeterTelegram], dict[str, int], list[str]]:
        """Collect meter telegrams by serial, the meter serial by address and the answers."""
        telegrams: dict[int, MeterTelegram] = {}
        meter_addresses: dict[str, int] = {}
        answers: list[str] = []
        targets = [self.request_target, *((host, self.request_target[1]) for host in hints.hosts)]
        with (
            SpeedwireListener(
                hints.interface_ip,
                port=self.meter_port,
                timeout=0.1,
                bind_address=METER_BIND_ADDRESS,
            ) as listener,
            _request_socket(hints.interface_ip) as request_socket,
            selectors.DefaultSelector() as selector,
        ):
            selector.register(listener, selectors.EVENT_READ)
            selector.register(request_socket, selectors.EVENT_READ)
            start = time.monotonic()
            deadline = start + hints.duration_s
            sends = [start, start + REPEAT_S]
            while (now := time.monotonic()) < deadline:
                if sends and now >= sends[0]:
                    sends.pop(0)
                    _send_request(request_socket, targets)
                timeout = min([deadline, *sends[:1]]) - now
                for key, _events in selector.select(max(timeout, 0.0)):
                    datagram = (
                        listener.receive_datagram()
                        if key.fileobj is listener
                        else request_socket.receive_datagram()
                    )
                    if datagram is None:
                        continue
                    packet, address = datagram
                    if packet.startswith(ANSWER_PREFIX):  # to the sender or to the group
                        if address not in answers:
                            answers.append(address)
                    elif key.fileobj is listener and is_energy_meter_datagram(packet):
                        try:
                            telegram = decode_datagram(packet, source_ip=address)
                        except SpeedwireDecodeError as exc:
                            logger.debug("Device discovery {}: {}", METHOD_ID, exc)
                            continue
                        telegrams.setdefault(telegram.serial_number, telegram)
                        meter_addresses.setdefault(address, telegram.serial_number)
        return telegrams, meter_addresses, answers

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
        address: str, identity: InverterIdentity, other_addresses: Sequence[str] = ()
    ) -> FoundDevice:
        facts: dict[str, str] = {}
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
        proposals: tuple[SettingsProposal, ...] = ()
        if identity.device_class == HYBRID_INVERTER_CLASS:
            proposals = (SettingsProposal(INVERTER_TYPE, {"host": address}, ("host",)),)
        return FoundDevice(
            METHOD_ID,
            "SMA",
            product=product,
            serial=None if identity.serial is None else str(identity.serial),
            address=address,
            proposals=proposals,
            facts=facts,
        )


class _RequestSocket:
    """UDP socket for the discovery request, bound to the interface on an ephemeral port."""

    def __init__(self, interface_ip: str) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            # The meter controllers of this host need not see the request.
            self._socket.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 0)
            self._socket.bind((interface_ip, 0))
            if interface_ip != ANY_INTERFACE_IP:
                self._socket.setsockopt(
                    socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface_ip)
                )
            self._socket.setblocking(False)
        except OSError:
            self._socket.close()
            raise

    def fileno(self) -> int:
        return self._socket.fileno()

    def sendto(self, data: bytes, target: tuple[str, int]) -> None:
        self._socket.sendto(data, target)

    def receive_datagram(self) -> tuple[bytes, str] | None:
        """One datagram and its sender address; None if none is waiting."""
        try:
            packet, address = self._socket.recvfrom(1500)
        except OSError:
            return None
        return packet, str(address[0])

    def __enter__(self) -> "_RequestSocket":
        return self

    def __exit__(self, *exc: object) -> None:
        self._socket.close()


def _request_socket(interface_ip: str) -> _RequestSocket:
    return _RequestSocket(interface_ip)


def _send_request(request_socket: _RequestSocket, targets: Sequence[tuple[str, int]]) -> None:
    for target in targets:
        try:
            request_socket.sendto(REQUEST, target)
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
                    {"controller_type": p.controller_type, "settings": dict(p.settings)}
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
        result = SmaSpeedwireDiscovery().discover(hints)
    except OSError as exc:
        print(f"ERROR: discovery not possible: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result_json(result), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
