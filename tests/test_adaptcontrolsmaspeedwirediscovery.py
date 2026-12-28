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
from aeoz.adapter.controllers.controldiscovery import DiscoveryResult
from aeoz.adapter.controllers.sma import smaspeedwirediscovery as sw
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.adapter.controllers.sma.smaspeedwire import (
    DISCOVERY_ANSWER_PREFIX,
    DISCOVERY_REQUEST,
)
from aeoz.adapter.controllers.sma.smaspeedwireemeter import (
    ENERGY_METER_PROTOCOL_ID,
    SpeedwireListener,
    decode_datagram,
)
from aeoz.core.pydantic import ValidationError

INVERTER_IP = "127.0.0.2"
METER_IP = "127.0.0.3"
HYBRID = sw.InverterIdentity(sw.HYBRID_INVERTER_CLASS, 19048, 3012345678)


def meter_telegram(serial: int = 1900123456, susy_id: int = 349) -> bytes:
    """An energy meter telegram without measurements."""
    payload = struct.pack(">HHII", ENERGY_METER_PROTOCOL_ID, susy_id, serial, 1000)
    tag0 = struct.pack(">HHI", 4, 0x02A0, 1)
    data_tag = struct.pack(">HH", len(payload), 0x0010) + payload
    return b"SMA\x00" + tag0 + data_tag + struct.pack(">HH", 0, 0)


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
            if self.answer:
                to = ("127.0.0.1", self.meter_port) if self.answer_to_meter_port else sender
                self.inverter.sendto(DISCOVERY_ANSWER_PREFIX + bytes(4), to)  # + end tag
            if self.meter:
                self.meter_socket.sendto(meter_telegram(), ("127.0.0.1", self.meter_port))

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
        result = results.get(host, ConnectionRefusedError(f"{host}: refused"))
        if callable(result) and not isinstance(result, BaseException):
            result = result()
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(sw, "probe_inverter", probe)
    return results


def discover(**hints: Any) -> DiscoveryResult:
    return sw.SmaSpeedwireDiscovery().discover(sw.SmaSpeedwireHints(duration_s=0.3, **hints))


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
        assert [(p.controller_type, dict(p.settings)) for p in inverter.proposals] == [
            ("sma:sunny-tripower-smart-energy", {"host": INVERTER_IP})
        ]
        assert result.notes == ()
        assert network.requests[0] == DISCOVERY_REQUEST

    @pytest.mark.parametrize(
        ("probe", "product", "facts"),
        [
            (sw.InverterIdentity(None, None, None), None, {}),  # no class: no proposal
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

    def test_named_hosts_are_probed_beyond_the_cap(
        self, probes: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With more answers than probes, hosts are still asked and the rest is named in a note."""
        answers = [f"192.0.2.{i}" for i in range(1, sw.MAX_PROBES + 1)]
        monkeypatch.setattr(
            sw.SmaSpeedwireDiscovery, "_listen", lambda self, hints: ({}, {}, answers)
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
        assert len(device.proposals) == 1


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
        expected: Optional[tuple[Optional[int], ...]],
    ) -> None:
        """Read only the three identity registers; NaN is None; failures are OSError."""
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

            def close(self) -> None:
                calls.append(("close", None))

        monkeypatch.setattr(sw, "ModbusTcpClient", FakeClient)
        if expected is None:
            with pytest.raises(OSError):
                sw.probe_inverter("192.0.2.5", 1.0)
        else:
            assert sw.probe_inverter("192.0.2.5", 1.0) == sw.InverterIdentity(*expected)
        assert calls[0] == ("init", 502) and calls[-1] == ("close", None)
        assert all(address in (30051, 30053, 30057) for kind, address in calls if kind == "read")


class TestCommandLine:
    def test_prints_found_devices(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        seen: list[sw.SmaSpeedwireHints] = []

        def fake_discover(self: Any, hints: sw.SmaSpeedwireHints) -> DiscoveryResult:
            seen.append(hints)
            return DiscoveryResult(notes=("note",))

        monkeypatch.setattr(sw.SmaSpeedwireDiscovery, "discover", fake_discover)
        assert sw.main(["--host", "192.168.1.20", "--duration", "1"]) == 0
        assert json.loads(capsys.readouterr().out) == {"devices": [], "notes": ["note"]}
        assert (seen[0].hosts, seen[0].duration_s) == (["192.168.1.20"], 1.0)
        assert sw.main(["--host", "0.0.0.0"]) == 2
