"""Read SMA Energy Meter EMETER-20 measurements from Speedwire UDP.

The energy meter protocol (protocol ID 0x6069) on top of the Speedwire envelope of
``smaspeedwire``: OBIS records of the meters and Sunny Home Managers, and the listener of the
``sma:energy-meter`` controller.

Protocol reference:
    SMA, "SMA Energy Meter Meter Protocol", EMETER-Protocol-TI-en-10.
    https://developer.sma.de/fileadmin/content/www.developer.sma.de/docs/EMETER-Protokoll-TI-en-10.pdf

This implementation is independently written against the published protocol
description and uses only the Python standard library.

To see the meters on the network, run the device discovery from the command line:
``python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery``.
"""

import struct
from dataclasses import dataclass
from typing import Iterator

from loguru import logger

from aeoz.adapter.controllers.sma.smaspeedwire import (
    ANY_INTERFACE_IP,
    MULTICAST_ADDRESS,
    SMA_SIGNATURE,
    SPEEDWIRE_PORT,
    TAG_SMA_NET2,
    SpeedwireDecodeError,
    SpeedwireSocket,
    data_payloads,
    read_tags,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime

ENERGY_METER_PROTOCOL_ID = 0x6069

# OBIS measurement index C -> (name, instantaneous unit, energy unit)
# The meter's type-4 values are instantaneous values; type-8 values are
# energy counters. Counter values are transmitted in watt-seconds (or the
# corresponding var-seconds / VA-seconds for reactive/apparent energy).
_OBIS: dict[int, tuple[str, str, str]] = {
    1: ("active_power_import", "W", "kWh"),
    2: ("active_power_export", "W", "kWh"),
    3: ("reactive_power_import", "var", "kvarh"),
    4: ("reactive_power_export", "var", "kvarh"),
    9: ("apparent_power_import", "VA", "kVAh"),
    10: ("apparent_power_export", "VA", "kVAh"),
    13: ("power_factor", "", ""),
    21: ("l1_active_power_import", "W", "kWh"),
    22: ("l1_active_power_export", "W", "kWh"),
    23: ("l1_reactive_power_import", "var", "kvarh"),
    24: ("l1_reactive_power_export", "var", "kvarh"),
    29: ("l1_apparent_power_import", "VA", "kVAh"),
    30: ("l1_apparent_power_export", "VA", "kVAh"),
    31: ("l1_current", "A", ""),
    32: ("l1_voltage", "V", ""),
    41: ("l2_active_power_import", "W", "kWh"),
    42: ("l2_active_power_export", "W", "kWh"),
    43: ("l2_reactive_power_import", "var", "kvarh"),
    44: ("l2_reactive_power_export", "var", "kvarh"),
    49: ("l2_apparent_power_import", "VA", "kVAh"),
    50: ("l2_apparent_power_export", "VA", "kVAh"),
    51: ("l2_current", "A", ""),
    52: ("l2_voltage", "V", ""),
    61: ("l3_active_power_import", "W", "kWh"),
    62: ("l3_active_power_export", "W", "kWh"),
    63: ("l3_reactive_power_import", "var", "kvarh"),
    64: ("l3_reactive_power_export", "var", "kvarh"),
    69: ("l3_apparent_power_import", "VA", "kVAh"),
    70: ("l3_apparent_power_export", "VA", "kVAh"),
    71: ("l3_current", "A", ""),
    72: ("l3_voltage", "V", ""),
}


@dataclass(frozen=True, slots=True)
class ObisCode:
    """The four fields carried by an SMA OBIS identifier."""

    channel: int
    index: int
    measurement_type: int
    tariff: int

    @property
    def text(self) -> str:
        """Return the common ``B:C.D.E`` representation (class A is 1)."""
        return f"1:{self.index}.{self.measurement_type}.{self.tariff}"


@dataclass(frozen=True, slots=True)
class Measurement:
    """A decoded measurement, retaining its original OBIS fields and value."""

    obis: ObisCode
    raw_value: int
    name: str
    value: float
    unit: str


@dataclass(frozen=True, slots=True)
class MeterTelegram:
    """Decoded contents of one SMA Energy Meter protocol telegram."""

    susy_id: int
    serial_number: int
    ticker_ms: int
    measurements: tuple[Measurement, ...]
    source_ip: str | None = None
    received_at: DateTime | None = None

    @property
    def device_address(self) -> str:
        """Return the six-byte SMA device address as hexadecimal."""
        return f"{self.susy_id:04x}{self.serial_number:08x}"

    def by_name(self) -> dict[str, Measurement]:
        """Return recognized measurements keyed by name.

        If a telegram contains repeated recognized names, the last record wins.
        For retaining all records (including duplicate tariffs/channels), use
        ``measurements`` directly.
        """
        return {item.name: item for item in self.measurements}

    def values(self) -> dict[str, float]:
        """Return recognized numeric values keyed by name."""
        return {item.name: item.value for item in self.measurements}


def _decode_record(payload: bytes, pos: int) -> tuple[Measurement | None, int]:
    """Decode one OBIS record at pos and return (measurement, next_pos)."""
    if len(payload) - pos < 4:
        raise SpeedwireDecodeError("Truncated OBIS identifier")

    obis = ObisCode(*payload[pos : pos + 4])
    pos += 4

    # The specification defines the manufacturer-specific software version
    # (B=144) as a four-byte value, irrespective of the standard D meanings.
    if obis.channel == 144:
        value_length = 4
    elif obis.measurement_type == 4:
        value_length = 4
    elif obis.measurement_type == 8:
        value_length = 8
    else:
        raise SpeedwireDecodeError(
            f"Unsupported OBIS measurement type {obis.measurement_type} for identifier {obis.text}"
        )

    if len(payload) - pos < value_length:
        raise SpeedwireDecodeError(f"Truncated value for OBIS {obis.text}")

    raw = int.from_bytes(payload[pos : pos + value_length], "big", signed=False)
    pos += value_length

    if obis.channel == 144:
        # Firmware-version payload is Major, Minor, Build, Revision byte.
        # Keep it available as a raw measurement; revision character decoding
        # is manufacturer-specific and not a numeric physical quantity.
        measurement = Measurement(
            obis=obis,
            raw_value=raw,
            name="manufacturer_144_value",
            value=float(raw),
            unit="",
        )
        return measurement, pos

    definition = _OBIS.get(obis.index)
    if definition is None:
        # Unknown standard/vendor record is skipped after safely consuming it.
        return None, pos

    base_name, instant_unit, energy_unit = definition
    if obis.measurement_type == 8:
        name = base_name + "_energy"
        unit = energy_unit or "Ws"
        value = raw / 3_600_000.0
    else:
        name = base_name
        unit = instant_unit
        # Power values (W/var/VA) are transmitted with 0.1 resolution
        # (raw 11451 = 1145.1 W); current and voltage are milliamps and
        # millivolts, and power factor has 0.001 resolution.
        if instant_unit in ("W", "var", "VA"):
            value = raw / 10.0
        else:
            value = raw / 1000.0

    return Measurement(obis, raw, name, value, unit), pos


def decode_datagram(
    packet: bytes,
    *,
    source_ip: str | None = None,
    received_at: DateTime | None = None,
) -> MeterTelegram:
    """Decode one full Speedwire UDP datagram containing an EMETER telegram.

    Unknown outer tags are ignored. A matching SMA Net 2 tag must contain
    protocol ID 0x6069 followed by the 6-byte meter address, a 32-bit
    millisecond ticker, and zero or more OBIS/value records.
    """
    matching: list[bytes] = []
    for payload in data_payloads(packet):
        if len(payload) >= 2 and int.from_bytes(payload[:2], "big") == ENERGY_METER_PROTOCOL_ID:
            matching.append(payload)

    if len(matching) != 1:
        raise SpeedwireDecodeError(
            "Expected exactly one SMA Energy Meter protocol payload (0x6069)"
        )

    payload = matching[0]
    if len(payload) < 12:
        raise SpeedwireDecodeError("Truncated EMETER protocol header")

    # The two-byte protocol ID is followed by a 6-byte SMA address and
    # a four-byte ticker in milliseconds (which wraps around).
    susy_id = int.from_bytes(payload[2:4], "big")
    serial_number = int.from_bytes(payload[4:8], "big")
    ticker_ms = int.from_bytes(payload[8:12], "big")

    measurements: list[Measurement] = []
    pos = 12
    while pos < len(payload):
        measurement, pos = _decode_record(payload, pos)
        if measurement is not None:
            measurements.append(measurement)

    return MeterTelegram(
        susy_id=susy_id,
        serial_number=serial_number,
        ticker_ms=ticker_ms,
        measurements=tuple(measurements),
        source_ip=source_ip,
        received_at=received_at,
    )


def is_energy_meter_datagram(packet: bytes) -> bool:
    """Whether a datagram carries an energy meter telegram.

    One of its SMA Net 2 data tags starts with the protocol ID 0x6069 (EMETER protocol); the tags
    are read as ``decode_datagram`` reads them. Other Speedwire traffic, e.g. the device discovery, has no
    such tag. An SMA datagram whose tags cannot be read counts as a malformed meter telegram, so
    that decoding it reports the error.
    """
    if packet[:4] != SMA_SIGNATURE:
        return False
    meter_protocol = struct.pack(">H", ENERGY_METER_PROTOCOL_ID)
    try:
        return any(
            tag_id == TAG_SMA_NET2 and payload[:2] == meter_protocol
            for tag_id, payload in read_tags(packet)
        )
    except SpeedwireDecodeError:
        return True


class SpeedwireListener(SpeedwireSocket):
    """Receive and decode EMETER Speedwire multicast telegrams."""

    def __init__(
        self,
        interface_ip: str = ANY_INTERFACE_IP,
        *,
        multicast_address: str = MULTICAST_ADDRESS,
        port: int = SPEEDWIRE_PORT,
        timeout: float = 3.0,
        expected_serial: int | None = None,
        bind_address: str = "",
    ) -> None:
        """Configure the listener.

        Args:
            interface_ip: Local IPv4 address to join multicast on. Use
                ``0.0.0.0`` for the OS-selected default interface.
            multicast_address: Speedwire multicast group.
            port: UDP port (normally 9522).
            timeout: Socket timeout in seconds.
            expected_serial: Optional meter serial number filter.
            bind_address: Local address the socket binds to, see ``SpeedwireSocket``.
        """
        super().__init__(
            interface_ip,
            multicast_address=multicast_address,
            port=port,
            timeout=timeout,
            bind_address=bind_address,
        )
        self.expected_serial = expected_serial
        self._last_decode_error: str | None = None

    def __enter__(self) -> "SpeedwireListener":
        self.open()
        return self

    def receive(self) -> MeterTelegram | None:
        """Receive one telegram; return None on timeout, other traffic or malformed packets.

        Datagrams that are no energy meter telegram, e.g. a Speedwire device discovery, are
        skipped without a warning.
        """
        datagram = self.receive_datagram()
        if datagram is None:
            return None
        packet, source_ip = datagram
        if not is_energy_meter_datagram(packet):
            logger.debug("Speedwire datagram of {} is no energy meter telegram", source_ip)
            return None

        try:
            telegram = decode_datagram(
                packet,
                source_ip=source_ip,
                received_at=to_datetime(in_timezone="UTC"),
            )
        except SpeedwireDecodeError as exc:
            if str(exc) != self._last_decode_error:
                self._last_decode_error = str(exc)
                logger.warning(f"Speedwire decode error: {exc}")
            return None

        if self.expected_serial is not None and telegram.serial_number != self.expected_serial:
            return None
        return telegram

    def listen(self) -> Iterator[MeterTelegram]:
        """Yield valid telegrams indefinitely, ignoring timeouts and bad packets."""
        while True:
            telegram = self.receive()
            if telegram is not None:
                yield telegram
