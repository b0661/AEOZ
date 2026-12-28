"""Tests for the independent SMA Speedwire / EMETER decoder."""

import socket
import struct
import unittest

import pytest

from aeoz.adapter.controllers.sma.smaspeedwire import SpeedwireDecodeError
from aeoz.adapter.controllers.sma.smaspeedwireemeter import (
    ENERGY_METER_PROTOCOL_ID,
    SpeedwireListener,
    decode_datagram,
)


def make_packet(
    records: bytes, *, susy_id: int = 270, serial: int = 258, ticker: int = 3_451_005
) -> bytes:
    """Build a synthetic documented Speedwire tag envelope."""
    protocol_payload = (
        struct.pack(">H", ENERGY_METER_PROTOCOL_ID)
        + struct.pack(">HI", susy_id, serial)
        + struct.pack(">I", ticker)
        + records
    )
    tag0 = struct.pack(">HHI", 4, 0x02A0, 1)
    data_tag = struct.pack(">HH", len(protocol_payload), 0x0010) + protocol_payload
    end_tag = struct.pack(">HH", 0, 0)
    return b"SMA\x00" + tag0 + data_tag + end_tag


def record(channel: int, index: int, kind: int, tariff: int, value: int) -> bytes:
    length = 8 if kind == 8 else 4
    return bytes((channel, index, kind, tariff)) + value.to_bytes(length, "big")


class TestDecodeDatagram(unittest.TestCase):
    def test_power_import_and_export(self) -> None:
        packet = make_packet(
            record(0, 1, 4, 0, 2350) + record(0, 2, 4, 0, 0) + record(0, 21, 4, 0, 1600)
        )
        result = decode_datagram(packet, source_ip="192.0.2.10")
        values = result.by_name()
        self.assertEqual(result.susy_id, 270)
        self.assertEqual(result.serial_number, 258)
        self.assertEqual(result.ticker_ms, 3_451_005)
        self.assertEqual(result.source_ip, "192.0.2.10")
        self.assertEqual(values["active_power_import"].value, 235.0)
        self.assertEqual(values["active_power_export"].value, 0.0)
        self.assertEqual(values["l1_active_power_import"].value, 160.0)

    def test_energy_counter_is_watt_seconds_converted_to_kwh(self) -> None:
        # 3,600,000 Ws = 1 kWh.
        packet = make_packet(record(0, 1, 8, 0, 3_600_000))
        result = decode_datagram(packet)
        self.assertEqual(result.by_name()["active_power_import_energy"].value, 1.0)
        self.assertEqual(result.by_name()["active_power_import_energy"].unit, "kWh")

    def test_current_and_voltage_scaling(self) -> None:
        packet = make_packet(record(0, 31, 4, 0, 12_345) + record(0, 32, 4, 0, 230_100))
        values = decode_datagram(packet).by_name()
        self.assertEqual(values["l1_current"].value, 12.345)
        self.assertEqual(values["l1_voltage"].value, 230.1)

    def test_empty_measurement_payload_is_valid(self) -> None:
        result = decode_datagram(make_packet(b""))
        self.assertEqual(result.measurements, ())

    def test_bad_signature_rejected(self) -> None:
        with self.assertRaises(SpeedwireDecodeError):
            decode_datagram(b"NOPE" + b"\x00" * 20)

    def test_truncated_record_rejected(self) -> None:
        packet = make_packet(bytes((0, 1, 4, 0, 0, 0)))
        with self.assertRaises(SpeedwireDecodeError):
            decode_datagram(packet)

    def test_unsupported_measurement_type_rejected(self) -> None:
        packet = make_packet(bytes((0, 1, 7, 0)) + b"\x00" * 4)
        with self.assertRaises(SpeedwireDecodeError):
            decode_datagram(packet)


class TestSpeedwireListener:
    def test_other_speedwire_traffic_is_skipped_without_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A device discovery answer is no meter telegram: no warning; a broken telegram warns."""
        discovery_answer = bytes.fromhex("534d4100000402a000000001000200000001") + bytes(4)
        tag0, rest = make_packet(b"")[:12], make_packet(b"")[12:]
        extra_tag = (
            tag0 + struct.pack(">HH", 2, 0x0070) + b"\x00\x01" + rest
        )  # an unknown outer tag is ignored
        # An inverter payload (0x6065) in a first SMA Net 2 tag, the meter's in a second one.
        second_net2 = tag0 + struct.pack(">HH", 2, 0x0010) + b"\x60\x65" + rest
        broken_telegram = make_packet(record(0, 1, 4, 0, 1))[:-6] + bytes((0, 0, 0, 0))
        with (
            SpeedwireListener("0.0.0.0", port=0, timeout=0.5) as listener,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
        ):
            port = listener._socket.getsockname()[1]  # type: ignore[union-attr]
            for packet in (
                discovery_answer,
                make_packet(b""),
                extra_tag,
                second_net2,
                broken_telegram,
                b"SMA\x00\x00\x04",
            ):
                sender.sendto(packet, ("127.0.0.1", port))
            assert listener.receive() is None
            for _ in range(3):  # plain, with an unknown outer tag, in a second SMA Net 2 tag
                telegram = listener.receive()
                assert telegram is not None and telegram.serial_number == 258
            assert listener.receive() is None
            assert listener.receive() is None  # too short for the header: still a warning
        warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        assert len(set(warnings)) == 2 and all("decode error" in w for w in warnings)


if __name__ == "__main__":
    unittest.main()
