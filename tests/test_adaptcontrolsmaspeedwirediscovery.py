"""Tests for the SMA Speedwire device discovery (sma:speedwire)."""

import json
import socket
import struct
import sys
import threading
from collections.abc import Iterator
from typing import Any, Optional

import pytest

from aeoz.adapter.control import discovery_methods
from aeoz.adapter.controllers.controldiscovery import DiscoveryResult, DiscoveryRun
from aeoz.adapter.controllers.sma import smaspeedwirediscovery as sw
from aeoz.adapter.controllers.sma import smaspeedwireinverter as inv
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.adapter.controllers.sma.smaspeedwire import (
    DISCOVERY_ANSWER_PREFIX,
    DISCOVERY_REQUEST,
    SpeedwireDecodeError,
)
from aeoz.adapter.controllers.sma.smaspeedwireemeter import (
    ENERGY_METER_PROTOCOL_ID,
    SpeedwireListener,
    decode_datagram,
)
from aeoz.core.pydantic import ValidationError

INVERTER_IP = "127.0.0.2"
METER_IP = "127.0.0.3"
HYBRID = sw.InverterIdentity(
    sw.HYBRID_INVERTER_CLASS, 19048, 3012345678, sw.BatteryRatings(10000, 5000, None)
)


def controller_settings(device: Any) -> list[dict[str, Any]]:
    """Settings of the controller proposals of a found device."""
    return [dict(p.settings) for p in device.proposals if p.controller_type is not None]


def meter_telegram(serial: int = 1900123456, susy_id: int = 349) -> bytes:
    """An energy meter telegram without measurements."""
    payload = struct.pack(">HHII", ENERGY_METER_PROTOCOL_ID, susy_id, serial, 1000)
    tag0 = struct.pack(">HHI", 4, 0x02A0, 1)
    data_tag = struct.pack(">HH", len(payload), 0x0010) + payload
    return b"SMA\x00" + tag0 + data_tag + struct.pack(">HH", 0, 0)


INVERTER_ADDRESS = inv.SpeedwireAddress(378, 3012345678)


def status_record(record_id: int, value: int) -> bytes:
    """A status record whose selected value is ``value``."""
    values = value.to_bytes(3, "little") + b"\x01" + bytes.fromhex("feffff00")
    header = bytes((1,)) + record_id.to_bytes(2, "little") + b"\x08" + bytes(4)
    return header + values.ljust(32, b"\x00")


def free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FakeNetwork:
    """An SMA inverter that answers the request and a meter that sends a telegram then."""

    def __init__(self, meter_port: int) -> None:
        self.meter_port = meter_port
        self.answer = True
        self.answer_to_meter_port = False
        self.meter = True
        # Device class and type the inverter tells over Speedwire; None: it ignores unicast.
        self.speedwire: Optional[tuple[int, int]] = None
        # Error of the device query answer, e.g. 0x0017 (needs a login) as an STP SE answers.
        self.query_error = 0
        self.inverter = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.inverter.bind((INVERTER_IP, 0))
        self.inverter.settimeout(0.05)
        self.meter_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.meter_socket.bind((METER_IP, 0))
        self.requests: list[bytes] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def target(self) -> tuple[str, int]:
        return (INVERTER_IP, int(self.inverter.getsockname()[1]))

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                data, sender = self.inverter.recvfrom(1500)
            except OSError:
                continue
            self.requests.append(data)
            try:
                request = inv.parse_inverter_packet(data)
            except SpeedwireDecodeError:  # the multicast discovery request has no data tag
                request = None
            if request is not None:
                if self.speedwire is not None:
                    self.inverter.sendto(self._speedwire_answer(request), sender)
                continue
            if self.answer:
                to = ("127.0.0.1", self.meter_port) if self.answer_to_meter_port else sender
                self.inverter.sendto(DISCOVERY_ANSWER_PREFIX + bytes(4), to)  # + end tag
            if self.meter:
                self.meter_socket.sendto(meter_telegram(), ("127.0.0.1", self.meter_port))

    def _speedwire_answer(self, request: inv.InverterPacket) -> bytes:
        assert self.speedwire is not None
        device_class, device_type = self.speedwire
        records = bytes(40)  # the discovery answer's records carry nothing we read
        if request.command == inv.COMMAND_DEVICE_QUERY:
            records = status_record(inv.RECORD_DEVICE_CLASS, device_class) + status_record(
                inv.RECORD_DEVICE_TYPE, device_type
            )
        if request.command == inv.COMMAND_DEVICE_QUERY and self.query_error:
            records = b""
        answer = inv.build_request(
            INVERTER_ADDRESS,
            request.source,
            request.packet_id,
            request.command | inv.ANSWER_BIT,
            records=records,
        )
        if request.command == inv.COMMAND_DEVICE_QUERY and self.query_error:
            answer = answer[:36] + self.query_error.to_bytes(2, "little") + answer[38:]
        return answer

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self.inverter.close()
        self.meter_socket.close()


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeNetwork]:
    """The fake devices; the discovery asks them and listens on a free meter port, by unicast."""
    try:
        fake = FakeNetwork(free_udp_port())
    except OSError as exc:  # macOS has only 127.0.0.1 on its loopback interface
        pytest.skip(f"needs the loopback addresses {INVERTER_IP} and {METER_IP}: {exc}")
    monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "request_target", fake.target)
    monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "meter_port", fake.meter_port)
    monkeypatch.setattr(sw, "METER_BIND_ADDRESS", "")
    yield fake
    fake.close()


@pytest.fixture
def probes(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Modbus probe results by address: an identity, an exception or a callable."""
    results: dict[str, Any] = {}

    def probe(host: str, timeout: float) -> sw.InverterIdentity:
        results.setdefault("probed", []).append(host)
        result = results.get(host, ConnectionRefusedError(f"{host}: refused"))
        if callable(result) and not isinstance(result, BaseException):
            result = result()
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(sw, "probe_inverter", probe)
    return results


TWO_ADDRESS_A, TWO_ADDRESS_B = "192.0.2.10", "192.0.2.11"
TWO_ADDRESS_SERIAL = 3012345678


def discover_heard(
    monkeypatch: pytest.MonkeyPatch, heard: sw._Heard, **hints: Any
) -> DiscoveryResult:
    """Discover with what ``_listen`` would have heard, without a network."""
    monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "_listen", lambda self, hints, run: heard)
    return discover(**hints)


def discover(**hints: Any) -> DiscoveryResult:
    return sw.SmaSpeedwireDiscovery().discover(
        sw.SmaSpeedwireHints(duration_s=0.3, **hints), DiscoveryRun()
    )


class TestDiscover:
    @pytest.mark.parametrize("answer_to_meter_port", [False, True])
    def test_meter_and_inverter(
        self, network: FakeNetwork, probes: dict[str, Any], answer_to_meter_port: bool
    ) -> None:
        """A meter by its telegram, an inverter by its answer (to sender or group) and Modbus."""
        network.answer_to_meter_port = answer_to_meter_port
        probes[INVERTER_IP] = HYBRID

        result = discover()

        meter, inverter = result.devices
        assert (meter.serial, meter.address, meter.product, meter.facts["susy_id"]) == (
            "1900123456",
            METER_IP,
            "Energy Meter 2.0",
            "349",
        )
        assert [(p.controller_type, dict(p.settings), p.match_keys) for p in meter.proposals] == [
            ("sma:energy-meter", {"serial": 1900123456}, ("serial",))
        ]
        assert (inverter.serial, inverter.address, inverter.product) == (
            "3012345678",
            INVERTER_IP,
            "Sunny Tripower 5.0 SE",
        )
        assert [
            (p.config_key, p.controller_type, dict(p.settings)) for p in inverter.proposals
        ] == [
            (
                "adapter.control.controllers",
                "sma:sunny-tripower-smart-energy",
                {"host": INVERTER_IP},
            ),
            ("devices.inverters", None, {"inverter_profile": "stp5.0-3se-40"}),
            (
                "devices.batteries",
                None,
                {"profile_adjustment": {"nominal_capacity_wh": 10000, "max_charge_power_w": 5000}},
            ),
        ]
        assert inverter.facts["identified_by"] == "modbus"  # silent to unicast Speedwire
        assert result.notes == ()
        assert network.requests[0] == DISCOVERY_REQUEST

    @pytest.mark.parametrize(
        ("probe", "product", "facts"),
        [
            (sw.InverterIdentity(None, None, None), None, {"identified_by": "modbus"}),
            (ConnectionRefusedError("refused"), "SMA device", {"modbus": sw.MODBUS_UNREACHABLE}),
        ],
    )
    def test_answering_device_without_proposal(
        self,
        network: FakeNetwork,
        probes: dict[str, Any],
        probe: Any,
        product: Optional[str],
        facts: dict[str, str],
    ) -> None:
        network.meter = False
        probes[INVERTER_IP] = probe

        (device,) = discover().devices

        assert (device.address, device.product, device.proposals) == (INVERTER_IP, product, ())
        assert dict(device.facts) == facts

    def test_hosts_are_asked_and_probed(self, network: FakeNetwork, probes: dict[str, Any]) -> None:
        """Addresses in hosts are probed without a Speedwire answer; silent ones give a note."""
        network.answer = network.meter = False
        probes["192.0.2.5"] = HYBRID

        result = discover(hosts=["192.0.2.5", "192.0.2.6"])

        assert [d.address for d in result.devices] == ["192.0.2.5"]
        assert result.notes == ("192.0.2.6 answered neither the Speedwire request nor Modbus TCP.",)

    def test_a_cancelled_run_reports_only_the_meters(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancelled: no probes, and no inverter half identified that would spoil the report."""
        telegram = decode_datagram(meter_telegram(), source_ip="192.0.2.30")
        heard = sw._Heard(
            telegrams={1900123456: telegram},
            meter_addresses={"192.0.2.30": 1},
            answers=["192.0.2.5"],
        )
        monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "_listen", lambda self, hints, run: heard)
        probes["192.0.2.5"] = HYBRID
        cancel = threading.Event()
        cancel.set()

        result = sw.SmaSpeedwireDiscovery().discover(
            sw.SmaSpeedwireHints(duration_s=10, hosts=["192.0.2.5"]), DiscoveryRun(cancel)
        )

        assert "probed" not in probes
        assert [d.address for d in result.devices] == ["192.0.2.30"]
        assert result.notes == ("The search was cancelled before the inverters were identified.",)

    def test_nothing_found_explains_the_bridge_network(
        self, network: FakeNetwork, probes: dict[str, Any]
    ) -> None:
        network.answer = network.meter = False
        (note,) = discover().notes
        assert "bridge network" in note

    def test_probes_end_with_the_budget(
        self, network: FakeNetwork, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A probe that has not answered within the budget counts as unreachable."""
        network.meter = False
        monkeypatch.setattr(sw, "PROBE_BUDGET_S", 0.1)
        released = threading.Event()

        def blocked() -> sw.InverterIdentity:
            released.wait()  # answers only after the discovery has returned
            return HYBRID

        probes[INVERTER_IP] = blocked
        try:
            (device,) = discover().devices
        finally:
            released.set()

        assert (device.product, dict(device.facts)) == (
            "SMA device",
            {"modbus": sw.MODBUS_UNREACHABLE},
        )

    @pytest.mark.parametrize(
        ("speedwire", "modbus", "expected"),
        [
            # A PV inverter identified over Speedwire: no Modbus probe at all.
            ((8001, 9345), None, ("Sunny Tripower 5.0", [], {}, False)),
            # A hybrid inverter: proposed, and checked for Modbus TCP, which its controller needs.
            (
                (8009, 19048),
                None,
                ("Sunny Tripower 5.0 SE", [INVERTER_IP], {"modbus": sw.MODBUS_NEEDED}, True),
            ),
            ((8009, 19048), HYBRID, ("Sunny Tripower 5.0 SE", [INVERTER_IP], {}, True)),
        ],
    )
    def test_identified_over_speedwire(
        self,
        network: FakeNetwork,
        probes: dict[str, Any],
        speedwire: tuple[int, int],
        modbus: Optional[sw.InverterIdentity],
        expected: tuple[str, list[str], dict[str, str], bool],
    ) -> None:
        """SUSy-ID, serial, class and type over Speedwire alone; Modbus only for a hybrid."""
        product, probed, modbus_fact, proposed = expected
        network.meter = False
        network.speedwire = speedwire
        if modbus is not None:
            probes[INVERTER_IP] = modbus

        (device,) = discover().devices

        assert (device.product, device.serial) == (product, str(INVERTER_ADDRESS.serial))
        assert device.facts["identified_by"] == "speedwire"
        assert {k: v for k, v in device.facts.items() if k == "modbus"} == modbus_fact
        assert probes.get("probed", []) == probed
        assert bool(device.proposals) == proposed

    def test_query_needing_a_login_falls_back_to_modbus(
        self, network: FakeNetwork, probes: dict[str, Any]
    ) -> None:
        """As a Sunny Tripower Smart Energy answers: serial over Speedwire, type by Modbus."""
        network.meter = False
        network.speedwire = (8009, 19048)
        network.query_error = sw.QUERY_NEEDS_LOGIN
        probes[INVERTER_IP] = HYBRID

        (device,) = discover().devices

        assert {k: device.facts[k] for k in ("identified_by", "susy_id", "speedwire_query")} == {
            "identified_by": "modbus",
            "susy_id": str(INVERTER_ADDRESS.susy_id),
            "speedwire_query": "refused, needs a login (0x0017)",
        }
        assert controller_settings(device) == [{"host": INVERTER_IP}]

    def test_named_hosts_are_probed_beyond_the_cap(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With more answers than probes, hosts are still asked and the rest is named in a note."""
        answers = [f"192.0.2.{i}" for i in range(1, sw.MAX_PROBES + 1)]
        monkeypatch.setattr(
            sw.SmaSpeedwireDiscovery,
            "_listen",
            lambda self, hints, run: sw._Heard(answers=answers),
        )
        probes["198.51.100.7"] = HYBRID

        result = discover(hosts=["198.51.100.7"])

        assert "198.51.100.7" in [d.address for d in result.devices]
        assert len(result.devices) == sw.MAX_PROBES
        (note,) = result.notes
        assert note.startswith("1 further SMA device answered") and answers[-1] in note

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot bind to a group address")
    def test_runs_beside_a_running_meter_controller(
        self, network: FakeNetwork, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The meter port is shared, and a meter's unicast telegrams stay with its controller."""
        monkeypatch.setattr(sw, "METER_BIND_ADDRESS", sw.MULTICAST_ADDRESS)
        network.answer = False
        with SpeedwireListener(port=network.meter_port, timeout=0.5) as controller:
            assert [d.serial for d in discover().devices] == []  # unicast: not for the discovery
            telegram = controller.receive()
        assert telegram is not None and telegram.serial_number == 1900123456

    def test_one_device_per_serial(self, network: FakeNetwork, probes: dict[str, Any]) -> None:
        """An inverter on two addresses (LAN and WLAN) is one device; the second is a fact."""
        network.meter = False
        probes[INVERTER_IP] = probes["192.0.2.7"] = HYBRID

        (device,) = discover(hosts=["192.0.2.7"]).devices

        assert (device.address, device.facts["other_addresses"]) == (INVERTER_IP, "192.0.2.7")
        assert len(controller_settings(device)) == 1

    def test_serial_from_the_unicast_answer_merges(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A device known at A only by its unicast answer and at B by Modbus is one device."""
        heard = sw._Heard(
            answers=[TWO_ADDRESS_A, TWO_ADDRESS_B],
            speedwire={TWO_ADDRESS_A: inv.SpeedwireAddress(378, TWO_ADDRESS_SERIAL)},
        )
        probes[TWO_ADDRESS_B] = sw.InverterIdentity(8009, 19048, TWO_ADDRESS_SERIAL)

        (device,) = discover_heard(monkeypatch, heard).devices

        assert (device.serial, device.facts["other_addresses"]) == (
            str(TWO_ADDRESS_SERIAL),
            TWO_ADDRESS_A,
        )

    def test_hybrid_is_proposed_where_modbus_answers(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        heard = sw._Heard(
            answers=[TWO_ADDRESS_A, TWO_ADDRESS_B],
            speedwire={TWO_ADDRESS_A: inv.SpeedwireAddress(378, TWO_ADDRESS_SERIAL)},
            device_types={TWO_ADDRESS_A: inv.DeviceType(8009, 19048, None)},
        )
        probes[TWO_ADDRESS_B] = sw.InverterIdentity(8009, 19048, TWO_ADDRESS_SERIAL)

        (device,) = discover_heard(monkeypatch, heard).devices

        assert controller_settings(device) == [{"host": TWO_ADDRESS_B}]
        assert "modbus" not in device.facts

    def test_a_silent_named_host_gets_only_its_note(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A meter and a silent host: no advice to name addresses that the user named."""
        telegram = decode_datagram(meter_telegram(), source_ip="192.0.2.30")
        heard = sw._Heard(telegrams={1900123456: telegram}, meter_addresses={"192.0.2.30": 1})

        result = discover_heard(monkeypatch, heard, hosts=["192.0.2.50"])

        assert result.notes == (
            "192.0.2.50 answered neither the Speedwire request nor Modbus TCP.",
        )

    def test_identity_probes_come_before_reachability_checks(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """At the cap, an unidentified device is asked before hybrids known over Speedwire."""
        hybrids = [f"192.0.2.{i}" for i in range(1, sw.MAX_PROBES + 1)]
        unknown = "198.51.100.9"
        heard = sw._Heard(
            answers=[*hybrids, unknown],
            speedwire={a: inv.SpeedwireAddress(378, 1000 + i) for i, a in enumerate(hybrids)},
            device_types={a: inv.DeviceType(8009, 19048, None) for a in hybrids},
        )

        discover_heard(monkeypatch, heard)

        # Probes run in parallel threads: check that it was asked, not when.
        assert unknown in probes["probed"] and len(probes["probed"]) == sw.MAX_PROBES

    def test_no_unchecked_note_for_a_hybrid_reachable_elsewhere(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Known over Speedwire at A beyond the cap, answering Modbus at B: proposed at B."""
        others = [f"198.51.100.{i}" for i in range(1, sw.MAX_PROBES)]
        heard = sw._Heard(
            answers=[TWO_ADDRESS_A, TWO_ADDRESS_B, *others],
            speedwire={TWO_ADDRESS_A: inv.SpeedwireAddress(378, TWO_ADDRESS_SERIAL)},
            device_types={TWO_ADDRESS_A: inv.DeviceType(8009, 19048, None)},
        )
        probes[TWO_ADDRESS_B] = sw.InverterIdentity(8009, 19048, TWO_ADDRESS_SERIAL)

        result = discover_heard(monkeypatch, heard)

        (inverter,) = [d for d in result.devices if d.proposals]
        assert controller_settings(inverter) == [{"host": TWO_ADDRESS_B}]
        assert not any("not checked" in note for note in result.notes)

    def test_speedwire_identified_devices_are_not_capped(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The probe cap applies only to addresses that need a Modbus probe."""
        answers = [f"192.0.2.{i}" for i in range(1, sw.MAX_PROBES + 3)]
        heard = sw._Heard(
            answers=answers,
            speedwire={a: inv.SpeedwireAddress(378, 1000 + i) for i, a in enumerate(answers)},
            # Hybrids all need the Modbus check; the last two lie beyond the probe cap.
            device_types={a: inv.DeviceType(8009, 19048, None) for a in answers},
        )
        for i, address in enumerate(answers):
            probes[address] = sw.InverterIdentity(8009, 19048, 1000 + i)

        result = discover_heard(monkeypatch, heard)

        assert len(result.devices) == len(answers)
        assert len(probes["probed"]) == sw.MAX_PROBES
        (note,) = result.notes
        assert note.startswith("2 SMA inverters were not checked for Modbus TCP")
        assert all("modbus" not in d.facts for d in result.devices)


class TestMeterDevice:
    def test_interface_and_further_addresses(self) -> None:
        """The proposal names a chosen interface; further source addresses become a fact."""
        telegram = decode_datagram(meter_telegram(), source_ip="192.168.1.30")
        hints = sw.SmaSpeedwireHints(interface_ip="192.168.1.10")
        addresses = {"192.168.1.30": 1900123456, "192.168.2.30": 1900123456, "10.0.0.9": 1}

        device = sw.SmaSpeedwireDiscovery._meter(telegram, hints, addresses)

        (proposal,) = device.proposals
        assert dict(proposal.settings) == {"serial": 1900123456, "interface_ip": "192.168.1.10"}
        assert device.facts["other_addresses"] == "192.168.2.30"


class TestHints:
    @pytest.mark.parametrize(
        ("hints", "expected"),
        [
            ({"hosts": [" 192.168.1.20", "192.168.1.20"]}, ["192.168.1.20"]),  # normalized, once
            ({"hosts": ["224.0.0.1"]}, None),  # multicast: no device
            ({"hosts": ["192.168.1.0/24"]}, None),  # no ranges
            ({"hosts": [f"192.168.1.{i}" for i in range(17)]}, None),  # at most 16
            ({"interface_ip": "eth0"}, None),
        ],
    )
    def test_hosts_and_interface(
        self, hints: dict[str, Any], expected: Optional[list[str]]
    ) -> None:
        if expected is None:
            with pytest.raises(ValidationError):
                sw.SmaSpeedwireHints(**hints)
        else:
            assert sw.SmaSpeedwireHints(**hints).hosts == expected

    def test_registered(self) -> None:
        assert discovery_methods()["sma:speedwire"] is sw.SmaSpeedwireDiscovery

    def test_default_interface_of_the_one_meter(self) -> None:
        meter = SmaEnergyMeterSettings(
            controller_type="sma:energy-meter", serial=1, interface_ip="192.168.1.10"
        )
        defaults = sw.SmaSpeedwireDiscovery.default_hints
        assert defaults({"m1": meter}).model_dump()["interface_ip"] == "192.168.1.10"
        assert defaults({"m1": meter, "m2": meter}).model_dump()["interface_ip"] == "0.0.0.0"
        meter.interface_ip = "10.1"  # the meter's socket call accepts it, the hints do not
        assert defaults({"m1": meter}).model_dump()["interface_ip"] == "0.0.0.0"


NAN = [0xFFFF, 0xFFFF]


class FakeResponse:
    def __init__(self, registers: list[int], error: bool = False) -> None:
        self.registers = registers
        self._error = error

    def isError(self) -> bool:  # noqa: N802 - pymodbus API
        return self._error


class TestProbeInverter:
    @pytest.mark.parametrize(
        ("connects", "registers", "expected"),
        [
            (True, {30051: [0, 8009], 30053: [0, 19048], 30057: [1, 2]}, (8009, 19048, 65538)),
            (
                True,
                {30051: [0, 8007], 30053: [0, 1], 30057: [0, 2], 40187: [0, 9000, 0, 4000] + NAN},
                (8007, 1, 2, sw.BatteryRatings(9000, 4000, None)),
            ),
            (True, {30051: [0, 8009], 30053: [0, 1], 30057: [0, 2], 40187: NAN * 3}, (8009, 1, 2)),
            (True, {30051: [0xFFFF, 0xFFFF], 30053: [0, 1], 30057: [0, 2]}, (None, 1, 2)),  # NaN
            (False, {}, None),
            (True, {30051: None}, None),  # error response
        ],
    )
    def test_reads_identity(
        self,
        monkeypatch: pytest.MonkeyPatch,
        connects: bool,
        registers: dict[int, Optional[list[int]]],
        expected: Optional[tuple[Any, ...]],
    ) -> None:
        """Read the identity, the battery ratings of a battery inverter; NaN is None; OSError."""
        calls: list[tuple[str, Any]] = []

        class FakeClient:
            def __init__(self, host: str, **kwargs: Any) -> None:
                calls.append(("init", kwargs["port"]))

            def connect(self) -> bool:
                return connects

            def read_input_registers(self, address: int, **kwargs: Any) -> FakeResponse:
                calls.append(("read", address))
                words = registers.get(address)
                return FakeResponse(words or [], error=words is None)

            def read_holding_registers(self, address: int, **kwargs: Any) -> FakeResponse:
                return self.read_input_registers(address, **kwargs)

            def close(self) -> None:
                calls.append(("close", None))

        monkeypatch.setattr(sw, "ModbusTcpClient", FakeClient)
        if expected is None:
            with pytest.raises(OSError):
                sw.probe_inverter("192.0.2.5", 1.0)
        else:
            assert sw.probe_inverter("192.0.2.5", 1.0) == sw.InverterIdentity(*expected)
        assert calls[0] == ("init", 502) and calls[-1] == ("close", None)
        assert all(
            address in (30051, 30053, 30057, 40187) for kind, address in calls if kind == "read"
        )


class TestCommandLine:
    def test_prints_found_devices(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seen: list[sw.SmaSpeedwireHints] = []

        def fake_discover(
            self: Any, hints: sw.SmaSpeedwireHints, run: DiscoveryRun
        ) -> DiscoveryResult:
            seen.append(hints)
            return DiscoveryResult(notes=("note",))

        monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "discover", fake_discover)
        assert sw.main(["--host", "192.168.1.20", "--duration", "1"]) == 0
        assert json.loads(capsys.readouterr().out) == {"devices": [], "notes": ["note"]}
        assert (seen[0].hosts, seen[0].duration_s) == (["192.168.1.20"], 1.0)
        assert sw.main(["--host", "0.0.0.0"]) == 2
