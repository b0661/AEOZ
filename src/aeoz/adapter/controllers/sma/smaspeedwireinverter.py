"""SMA Speedwire inverter protocol (protocol ID 0x6065): identify an SMA device, read only.

On top of the Speedwire envelope of ``smaspeedwire`` this module builds and reads the two
requests the device discovery needs, both without a login:

- The **unicast discovery** (command 0x00000200) to one address: the answer (0x00000201) names
  the SUSy-ID and serial number of the device in its source address.
- The **device query** (command 0x58000200) of the records 0x821E-0x8220: the type label, the
  device class (e.g. 8009 hybrid inverter) and the device type (e.g. 19048), the same values as
  the SMA Modbus registers 30051 and 30053.

The inverter part of a data tag follows the protocol ID, a word count and a control byte; its
fields are little-endian::

    destination  SUSy-ID (2) serial (4) control (2)
    source       SUSy-ID (2) serial (4) control (2)
    error (2) fragment (2) packet ID (2, bit 15 set) command (4) first record (4) last record (4)
    records      header (channel 1, record ID 2, type 1), time (4), values

A status record (type 0x08) holds 4-byte values of 24 bits plus a flag; the value with flag 1 is
the selected one, 0xFFFFFE ends the list. A text record (type 0x10) holds 32 bytes of text.

SMA does not publish this protocol. The layout and the captures in the tests come from
RalfOGit/libspeedwire (https://github.com/RalfOGit/libspeedwire, MIT, Copyright (c) 2021
RalfOGit); this implementation is written independently from those facts. A device with
Speedwire encryption may not answer; the discovery then falls back to Modbus TCP.
"""

import struct
from dataclasses import dataclass
from typing import Optional

from aeoz.adapter.controllers.sma.smaspeedwire import (
    SMA_SIGNATURE,
    TAG0,
    TAG_END,
    TAG_SMA_NET2,
    data_payloads,
)

INVERTER_PROTOCOL_ID = 0x6065
COMMAND_DISCOVERY = 0x00000200
COMMAND_DEVICE_QUERY = 0x58000200
#: An answer carries the command of its request with bit 0 set.
ANSWER_BIT = 0x00000001
RECORD_TYPE_LABEL = 0x821E
RECORD_DEVICE_CLASS = 0x821F
RECORD_DEVICE_TYPE = 0x8220
#: SUSy-ID of a requesting application, as SMA tools and libspeedwire use it.
APP_SUSY_ID = 0x007D
ANY_SUSY_ID = 0xFFFF
ANY_SERIAL = 0xFFFFFFFF
#: Control fields of a device query (unicast to one device); the discovery uses 0.
QUERY_CONTROL = 0x0100
PACKET_ID_FLAG = 0x8000

_HEADER = struct.Struct("<HIHHIHHHHIII")  # destination, source, error ... last record
_HEADER_OFFSET = 4  # after the protocol ID (2), the word count (1) and the control byte (1)
_CONTROL_BYTE = 0xA0
_RECORD_TYPE_STATUS = 0x08
_RECORD_TYPE_TEXT = 0x10
_RECORD_SIZES = {_RECORD_TYPE_STATUS: 40, _RECORD_TYPE_TEXT: 40, 0x00: 28, 0x40: 28}
_STATUS_END = 0xFFFFFE


@dataclass(frozen=True)
class SpeedwireAddress:
    """Address of a device in the inverter protocol."""

    susy_id: int
    serial: int


@dataclass(frozen=True)
class InverterPacket:
    """The inverter part of a datagram.

    Attributes:
        destination: Address the packet is for.
        source: Address of the sender.
        error: Error code, 0 if none.
        packet_id: Packet ID without the flag bit 15.
        command: Command, with ``ANSWER_BIT`` set in an answer.
        records: The record bytes after the header.
    """

    destination: SpeedwireAddress
    source: SpeedwireAddress
    error: int
    packet_id: int
    command: int
    records: bytes


@dataclass(frozen=True)
class DeviceType:
    """What a device query tells about a device; None for what it did not tell."""

    device_class: Optional[int]
    device_type: Optional[int]
    label: Optional[str]


def build_request(
    source: SpeedwireAddress,
    destination: SpeedwireAddress,
    packet_id: int,
    command: int,
    first_record: int = 0,
    last_record: int = 0,
    control: int = 0,
    records: bytes = b"",
) -> bytes:
    """Return a whole Speedwire datagram with one inverter protocol packet.

    Args:
        source: Our address (``APP_SUSY_ID`` and a serial of our choice).
        destination: The device, or ``ANY_SUSY_ID``/``ANY_SERIAL`` for the discovery.
        packet_id: Packet ID, 0 to 0x7FFF; bit 15 is set here.
        command: ``COMMAND_DISCOVERY`` or ``COMMAND_DEVICE_QUERY``.
        first_record: First record ID of a query.
        last_record: Last record ID of a query.
        control: Control field of both addresses (``QUERY_CONTROL`` for a query).
        records: Record data after the header; empty in a request.

    Returns:
        The datagram, from the SMA signature to the end tag.
    """
    header = _HEADER.pack(
        destination.susy_id,
        destination.serial,
        control,
        source.susy_id,
        source.serial,
        control,
        0,  # error
        0,  # fragment
        (packet_id & 0x7FFF) | PACKET_ID_FLAG,
        command,
        first_record,
        last_record,
    )
    payload_length = 2 + 2 + len(header) + len(records)
    payload = (
        struct.pack(">H", INVERTER_PROTOCOL_ID)
        + bytes(((payload_length - 2) // 4, _CONTROL_BYTE))
        + header
        + records
    )
    return (
        SMA_SIGNATURE
        + struct.pack(">HHI", 4, TAG0, 1)
        + struct.pack(">HH", len(payload), TAG_SMA_NET2)
        + payload
        + struct.pack(">HH", 0, TAG_END)
    )


def discovery_request(source: SpeedwireAddress, packet_id: int) -> bytes:
    """Unicast discovery request to any device at the address it is sent to."""
    return build_request(
        source, SpeedwireAddress(ANY_SUSY_ID, ANY_SERIAL), packet_id, COMMAND_DISCOVERY
    )


def device_query(source: SpeedwireAddress, device: SpeedwireAddress, packet_id: int) -> bytes:
    """Request of the type label, device class and device type of a device."""
    return build_request(
        source,
        device,
        packet_id,
        COMMAND_DEVICE_QUERY,
        RECORD_TYPE_LABEL << 8,
        (RECORD_DEVICE_TYPE << 8) | 0xFF,
        control=QUERY_CONTROL,
    )


def parse_inverter_packet(packet: bytes) -> Optional[InverterPacket]:
    """Return the inverter part of a datagram, or None if it has none.

    Raises:
        SpeedwireDecodeError: If the Speedwire envelope cannot be read.
    """
    for payload in data_payloads(packet):
        if payload[:2] != struct.pack(">H", INVERTER_PROTOCOL_ID):
            continue
        if len(payload) < _HEADER_OFFSET + _HEADER.size:
            return None
        (
            dst_susy,
            dst_serial,
            _dst_control,
            src_susy,
            src_serial,
            _src_control,
            error,
            _fragment,
            packet_id,
            command,
            _first,
            _last,
        ) = _HEADER.unpack_from(payload, _HEADER_OFFSET)
        return InverterPacket(
            destination=SpeedwireAddress(dst_susy, dst_serial),
            source=SpeedwireAddress(src_susy, src_serial),
            error=error,
            packet_id=packet_id & 0x7FFF,
            command=command,
            records=payload[_HEADER_OFFSET + _HEADER.size :],
        )
    return None


def _selected(values: bytes) -> Optional[int]:
    for pos in range(0, len(values) - 3, 4):
        value = int.from_bytes(values[pos : pos + 3], "little")
        if value == _STATUS_END:
            break
        if values[pos + 3] == 1:
            return value
    return None


def parse_device_type(records: bytes) -> DeviceType:
    """Read the type label, device class and device type from the records of a query answer."""
    device_class: Optional[int] = None
    device_type: Optional[int] = None
    label: Optional[str] = None
    pos = 0
    while pos + 8 <= len(records):
        record_id = int.from_bytes(records[pos + 1 : pos + 3], "little")
        record_type = records[pos + 3]
        size = _RECORD_SIZES.get(record_type)
        if size is None or pos + size > len(records):
            break
        values = records[pos + 8 : pos + size]
        if record_id == RECORD_DEVICE_CLASS and record_type == _RECORD_TYPE_STATUS:
            device_class = _selected(values)
        elif record_id == RECORD_DEVICE_TYPE and record_type == _RECORD_TYPE_STATUS:
            device_type = _selected(values)
        elif record_id == RECORD_TYPE_LABEL and record_type == _RECORD_TYPE_TEXT:
            label = values.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip() or None
        pos += size
    return DeviceType(device_class, device_type, label)
