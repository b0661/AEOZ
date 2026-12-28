"""Tests for the SMA Speedwire inverter protocol (unicast discovery and device query).

The packets are captures documented in RalfOGit/libspeedwire
(https://github.com/RalfOGit/libspeedwire, MIT, Copyright (c) 2021 RalfOGit):
``src/SpeedwireDiscoveryProtocol.cpp`` and ``src/SpeedwireCommand.cpp``. They come from a
Sunny Tripower 5.0-3AV-40 (SUSy-ID 378, serial 3010538116).
"""

from collections.abc import Callable

import pytest

from aeoz.adapter.controllers.sma import smaspeedwireinverter as inv
from aeoz.adapter.controllers.sma.smaspeedwire import SpeedwireDecodeError


def hexbytes(text: str) -> bytes:
    return bytes.fromhex(text.replace(" ", ""))


DEVICE = inv.SpeedwireAddress(378, 3010538116)
DISCOVERY_REQUEST = hexbytes(
    "534d4100000402a00000000100260010 606509a0 ffffffffffff0000 7d0052be283a0000"
    " 000000000180 00020000 00000000 00000000 00000000"
)
DISCOVERY_ANSWER = hexbytes(
    "534d4100000402a000000001004e0010 606513a0 7d0052be283a00c0 7a01842a71b30000"
    " 000000000180 01020000 00000000 00000000 00030000 00ff0000 00000000 01007a01"
    " 842a71b3 00000a00 0c000000 00000000 00000000 01010000 00000000"
)
QUERY_REQUEST = hexbytes(
    "534d4100000402a00000000100260010 606509a0 7a01842a71b30001 7d0042be283a0001"
    " 000000000480 00020058 001e8200 ff208200 00000000"
)
QUERY_ANSWER = hexbytes(
    "534d4100000402a000000001009e0010 606527a0 7d0042be283a00a1 7a01842a71b30001"
    " 000000000480 01020058 01000000 03000000"
    " 011e8210 6f89e95f 534e3a20 33303130 35333831 31360000 00000000 00000000 00000000 00000000"
    " 011f8208 6f89e95f 411f0001 feffff00 00000000 00000000 00000000 00000000 00000000 00000000"
    " 01208208 6f89e95f 96240000 80240000 81240001 82240000 feffff00 00000000 00000000 00000000"
    " 00000000"
)


class TestRequests:
    @pytest.mark.parametrize(
        ("built", "captured"),
        [
            (
                lambda: inv.discovery_request(inv.SpeedwireAddress(0x7D, 0x3A28BE52), 1),
                DISCOVERY_REQUEST,
            ),
            (
                lambda: inv.device_query(inv.SpeedwireAddress(0x7D, 0x3A28BE42), DEVICE, 4),
                QUERY_REQUEST,
            ),
        ],
    )
    def test_match_the_captures(self, built: Callable[[], bytes], captured: bytes) -> None:
        assert built() == captured


class TestAnswers:
    def test_discovery_answer_names_the_device(self) -> None:
        packet = inv.parse_inverter_packet(DISCOVERY_ANSWER)
        assert packet is not None
        assert (packet.source, packet.packet_id, packet.command, packet.error) == (
            DEVICE,
            1,
            0x201,
            0,
        )
        assert packet.destination == inv.SpeedwireAddress(0x7D, 0x3A28BE52)

    def test_device_query_answer(self) -> None:
        packet = inv.parse_inverter_packet(QUERY_ANSWER)
        assert packet is not None and packet.command == inv.COMMAND_DEVICE_QUERY | inv.ANSWER_BIT
        assert inv.parse_device_type(packet.records) == inv.DeviceType(8001, 9345, "SN: 3010538116")

    @pytest.mark.parametrize(
        "records",
        [
            b"",
            QUERY_ANSWER[58:90],  # a record cut short
            bytes((1, 0x1F, 0x82, 0x08))
            + bytes(4)
            + bytes.fromhex("feffff00")
            + bytes(28),  # none selected
            bytes((1, 0x1F, 0x82, 0x77)) + bytes(36),  # unknown record type
        ],
    )
    def test_device_query_answer_without_values(self, records: bytes) -> None:
        assert inv.parse_device_type(records) == inv.DeviceType(None, None, None)

    def test_other_packets_are_no_inverter_packets(self) -> None:
        """A meter telegram has no 0x6065 tag; a short one has no header; a broken one raises."""
        meter = DISCOVERY_REQUEST[:16] + b"\x60\x69" + DISCOVERY_REQUEST[18:]
        assert inv.parse_inverter_packet(meter) is None
        short = hexbytes("534d4100000402a00000000100040010 606509a0 00000000")
        assert inv.parse_inverter_packet(short) is None
        with pytest.raises(SpeedwireDecodeError):
            inv.parse_inverter_packet(DISCOVERY_REQUEST[:-6])
