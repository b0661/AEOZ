"""Device discovery ``sunspec:modbus``: hints, address range, scan and identification."""

import json
import socket
import sys
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from test_adaptcontrolsunspecmodbus import STP_SE_BODIES, Registers, body, device, text

from aeoz.adapter.control import (
    controller_settings_classes,
    controller_types,
    discovery_methods,
)
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryRun,
    InvalidHints,
    SettingsProposal,
    complete_hints,
    result_json,
    run_discovery,
)
from aeoz.adapter.controllers.sma.smastpe import SmaStpeSettings
from aeoz.adapter.controllers.sunspec import sunspecdiscovery as sd
from aeoz.adapter.controllers.sunspec.sunspecmodbus import ModbusExceptionAnswer

METHOD = sd.SunSpecModbusDiscovery
INVERTER = SmaStpeSettings(
    controller_type="sma:sunny-tripower-smart-energy",
    host="192.0.2.6",
    battery_id="battery1",
    grid_power_key="meter1:grid_power_w",
)


class FakeResponse:
    def __init__(self, registers: list[int], code: int = 0) -> None:
        self.registers, self.exception_code = registers, code

    def isError(self) -> bool:  # noqa: N802 - the pymodbus name
        return bool(self.exception_code)


class FakeClient:
    """Modbus TCP client of recorded hosts: ``{(host, port): {unit: Registers or None}}``.

    A unit a host lacks is silent, or answers the exception of ``absent`` (a gateway: 11).
    """

    hosts: dict[tuple[str, int], Optional[dict[int, Optional[Registers]]]] = {}
    absent: dict[tuple[str, int], int] = {}
    opened: list[tuple[str, int]] = []
    asked: list[tuple[tuple[str, int], int, float]] = []  # host, unit, request timeout

    def __init__(self, host: str, port: int, timeout: float = 3.0, **kwargs: Any) -> None:
        self.key, self.connected = (host, port), False
        self.comm_params = SimpleNamespace(timeout_connect=timeout)

    def connect(self) -> bool:
        FakeClient.opened.append(self.key)
        self.connected = FakeClient.hosts.get(self.key) is not None  # None: refused
        return self.connected

    def close(self) -> None:
        self.connected = False

    def read_holding_registers(self, address: int, count: int, **unit: int) -> FakeResponse:
        unit_id = next(iter(unit.values()))
        FakeClient.asked.append((self.key, unit_id, self.comm_params.timeout_connect))
        registers = (FakeClient.hosts[self.key] or {}).get(unit_id)
        if registers is None and self.key in FakeClient.absent:
            return FakeResponse([], FakeClient.absent[self.key])
        if registers is None:  # a unit that does not answer
            raise sd.ModbusException("timeout")
        try:
            return FakeResponse(registers.read(address, count))
        except ModbusExceptionAnswer as exc:
            return FakeResponse([], exc.code)


class Mute(Registers):
    """A unit that never answers within the request timeout."""

    def read(self, address: int, count: int) -> list[int]:
        raise TimeoutError("no answer")


class Gateway(Registers):
    """A Modbus TCP gateway whose device does not answer: exception 11 for every read."""

    def read(self, address: int, count: int) -> list[int]:
        raise ModbusExceptionAnswer(11)


def hints(**values: Any) -> sd.SunSpecModbusHints:
    return sd.SunSpecModbusHints(**{"networks": ["192.0.2.0/28"], **values})


class TestSunSpecModbusHints:
    def test_defaults_registry_and_estimate(self) -> None:
        """Registered; configured hosts come from default_hints, never from the user."""
        registered = discovery_methods()["sunspec:modbus"]
        assert registered is METHOD
        # the types that declare SUNSPEC_MATCHES; the method itself names none
        assert METHOD.proposed_controller_types(controller_types()) == (
            "sma:sunny-tripower-smart-energy",
        )
        complete = complete_hints(METHOD, {"networks": ["192.0.2.0/24"]}, {"inv": INVERTER})
        assert isinstance(complete, sd.SunSpecModbusHints)
        assert (complete.ports, complete.unit_ids) == ([502, 1502], [1, 2, 3, 126])
        assert complete.configured_hosts == ["192.0.2.6"]
        with pytest.raises(InvalidHints) as refused:
            complete_hints(METHOD, {"configured_hosts": []}, {"inv": INVERTER})
        assert refused.value.method_id == "sunspec:modbus"
        # 254 addresses x 2 ports, 32 at a time, 0.5 s each, and the reserve
        assert METHOD.estimate_s(complete) == 16 * 0.5 + sd.IDENTIFY_RESERVE_S + 300  # unit scans
        assert sd.unit_range(" 200, 1-3,2 ") == [1, 2, 3, 200] and sd.unit_range("") == []
        with pytest.raises(ValueError, match="at least one unit id"):
            sd.SunSpecModbusHints(rtu_unit_ids=" ")
        with pytest.raises(ValueError, match="networks and gateways have 1025 addresses"):
            sd.SunSpecModbusHints(networks=["10.0.0.0/22"], gateways=["198.51.100.1:502"])
        schema = METHOD.Hints.model_json_schema()["properties"]
        assert schema["duration_s"]["readOnly"] and schema["configured_hosts"]["readOnly"]
        assert schema["duration_s"]["description"].startswith("Not used")

    @pytest.mark.parametrize(
        ("values", "error"),
        [
            ({"networks": ["192.0.2.0/21"]}, "2048 addresses"),
            ({"networks": ["192.0.2.0/22", "198.51.100.1"]}, "1025 addresses"),
            ({"networks": ["224.0.0.0/24"]}, "no network"),
            ({"ports": [0]}, "port"),
            ({"unit_ids": [248]}, "unit id"),
            ({"exclude": ["192.0.2"]}, "octets"),
            ({"rtu_unit_ids": "1-16,248"}, "not in 1 to 247"),
            ({"gateways": ["192.0.2.20:0"]}, "port"),
        ],
    )
    def test_invalid_hints(self, values: dict, error: str) -> None:
        with pytest.raises(ValueError, match=error):
            sd.SunSpecModbusHints(**values)

    def test_address_range(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Networks without network and broadcast address; else the /24 of the interface."""
        assert sd.SunSpecModbusHints(networks=["192.0.2.0/22"]).networks  # 1024: the limit
        # Overlaps count once: 1024 addresses
        assert sd.SunSpecModbusHints(networks=["192.0.2.0/22", "192.0.2.7", "192.0.2.0/22"])
        assert sd.scan_addresses(hints(networks=["192.0.2.0/30", "192.0.2.9/32"])) == [
            "192.0.2.1",
            "192.0.2.2",
            "192.0.2.9",
        ]
        monkeypatch.setattr(sd, "default_interface_ip", lambda: "198.51.100.77")
        addresses = sd.scan_addresses(sd.SunSpecModbusHints())
        assert (addresses[0], addresses[-1], len(addresses)) == (
            "198.51.100.1",
            "198.51.100.254",
            254,
        )
        monkeypatch.setattr(sd, "default_interface_ip", lambda: sd.ANY_INTERFACE_IP)
        result = METHOD().discover(sd.SunSpecModbusHints(), DiscoveryRun())
        assert result.notes == ("No default route to an IPv4 network; give networks.",)


class TestSunSpecModbusDiscovery:
    @pytest.fixture
    def network(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict]:
        """Recorded hosts instead of the network; every recorded host accepts."""
        monkeypatch.setattr(FakeClient, "hosts", {})
        monkeypatch.setattr(FakeClient, "opened", [])
        monkeypatch.setattr(FakeClient, "absent", {})
        monkeypatch.setattr(FakeClient, "asked", [])
        monkeypatch.setattr(sd, "ModbusTcpClient", FakeClient)
        monkeypatch.setattr(
            sd, "_accepts", lambda host, port, timeout: (host, port) in FakeClient.hosts
        )
        yield FakeClient.hosts

    def test_scan_connects_on_the_local_host(self) -> None:
        """A real TCP connect: the listening port accepts, a closed one does not."""
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                closed = probe.getsockname()[1]
            run = DiscoveryRun()
            accepting = METHOD._scan([("127.0.0.1", port), ("127.0.0.1", closed)], 0.5, run)
        assert accepting == [("127.0.0.1", port)]

    def test_devices_hosts_and_notes(self, network: dict) -> None:
        """Units, ports, no SunSpec, unreadable models; configured hosts are not asked."""
        stp = device()
        network[("192.0.2.5", 502)] = {3: stp, 126: stp, 1: Registers(), 2: None}
        network[("192.0.2.5", 1502)] = {126: stp}  # the same device: reported once
        refusing = device()
        refusing.refuse = (*refusing.refuse, 40004)  # refuses the common model
        network[("192.0.2.8", 502)] = {126: refusing}
        network[("192.0.2.7", 1502)] = {
            1: Registers(),
            2: Registers(),
            3: Registers(),
            126: Registers(),
        }
        network[("192.0.2.9", 502)] = {1: Registers(), 2: None, 3: Registers(), 126: None}
        gateway = Gateway()
        network[("192.0.2.10", 502)] = dict.fromkeys((1, 2, 3, 126), gateway)  # nothing behind it
        network[("192.0.2.6", 502)] = {126: device()}  # the configured inverter
        network[("192.0.2.11", 502)] = None  # accepts the scan, refuses Modbus
        run = DiscoveryRun()
        configured = hints().model_copy(
            update={"configured_hosts": ["192.0.2.6", "inverter..lan"]}  # a typo: noted
        )

        result = METHOD().discover(configured, run)

        assert [d.address for d in run.devices] == ["192.0.2.5:502/3"]
        (sunspec,) = run.devices
        assert (sunspec.vendor, sunspec.product, sunspec.serial) == (
            "SMA",
            "STP10.0-3SE-40",
            "3015596511",
        )
        assert dict(sunspec.facts) == {
            "unit_ids": "3, 126",
            "base_address": "40000",
            "models": "1, 11, 12, 103, 120, 121, 122, 123, 64870, 160, 701, 702, 703, 704, 705, "
            "706, 707, 708, 709, 710, 711, 713, 714",
            "version": "4.08.39.R",
        }
        assert ("192.0.2.6", 502) not in FakeClient.opened
        assert result.notes == (
            "The host inverter..lan of a configured controller has no address.",
            "1 address was not asked: hosts of configured controllers and excluded ones.",
            "192.0.2.8:502/126: SunSpec marker at 40000, but the unit refused a read of its "
            "models (Modbus exception 2).",
            "192.0.2.9:502 answers Modbus TCP without SunSpec, but unit ids 2, 126 gave no answer "
            "within 1 s. Is the device on another unit id?",
            # A gateway (exception 11) with nothing behind it: scanned, no advice.
            "192.0.2.10:502: no device answered on the scanned unit ids 1-247.",
            "192.0.2.11:502 accepted TCP during the scan, but refused the Modbus connection.",
            # A note, not a found device: the next search replaces it.
            "Modbus TCP without SunSpec on unit ids 1, 2, 3, 126: 192.0.2.7:1502.",
        )
        assert result_json(result)["notes"] == list(result.notes)

    def test_proposals(self, network: dict) -> None:
        """STP SE: controller, inverter and battery; another vendor: by its ratings only."""
        # SunSpec unit 126 is the SMA unit 3, the default; run_discovery checks the proposals.
        stp_se = device(bodies=STP_SE_BODIES)
        network[("192.0.2.5", 502)] = {1: stp_se, 126: stp_se}  # unit 1 cannot be an SMA unit id
        other = device(models=[(120, 26)], bodies={120: body(26, _1=50, _2=2)})
        other.put(40004, text("Fronius", 16)).put(40052, text("27100001", 16))  # Mn, SN
        network[("192.0.2.7", 1502)] = {1: other}

        result = run_discovery(
            "sunspec:modbus",
            {"networks": ["192.0.2.0/28"], "unit_ids": [1, 126]},
            methods=discovery_methods(),
            settings_classes=controller_settings_classes(),
            configured={},
        )

        stp, fronius = result.devices
        assert stp.proposals == (
            SettingsProposal("sma:sunny-tripower-smart-energy", {"host": "192.0.2.5"}, ("host",)),
            SettingsProposal(
                None,
                {"profile_adjustment": {"nominal_power_w": 10000.0}},
                (),
                None,
                "devices.inverters",
            ),
            SettingsProposal(
                None,
                {"profile_adjustment": {"nominal_capacity_wh": 20500}},
                (),
                None,
                "devices.batteries",
            ),
        )
        assert (stp.facts["rated_power_w"], stp.facts["rated_capacity_wh"]) == ("10000", "20500")
        assert fronius.vendor == "Fronius"
        assert [p.config_key for p in fronius.proposals] == [
            "devices.inverters"
        ]  # 5 kW, no battery

    def test_command_line(
        self, network: dict, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The command line proposes the controller types of the registered controllers."""
        network[("192.0.2.5", 502)] = {126: device(bodies=STP_SE_BODIES)}
        monkeypatch.setattr(sys, "argv", ["sd", "--network", "192.0.2.5", "--unit-id", "126"])
        assert sd.main() == 0
        (found,) = json.loads(capsys.readouterr().out)["devices"]
        assert found["proposals"][0]["controller_type"] == "sma:sunny-tripower-smart-energy"

    def test_modbus_gateways(self, network: dict, monkeypatch: pytest.MonkeyPatch) -> None:
        """The unit scan: the STP SE is no gateway, a Fronius-like host is one, the hint, the budget."""
        # The STP SE of the probe answers absent units with exception 11 in 20 ms: scanned, one
        # identity, no gateway.
        network[("192.0.2.5", 502)] = {126: device(bodies=STP_SE_BODIES)}
        FakeClient.absent[("192.0.2.5", 502)] = 11
        run = DiscoveryRun()
        result = METHOD().discover(hints(ports=[502], unit_ids=[1, 2, 3, 126]), run)
        (stp_se,) = run.devices
        assert "via" not in stp_se.facts and result.notes == ()
        scanned = [(unit, timeout) for _, unit, timeout in FakeClient.asked]
        assert {unit for unit, _ in scanned} == set(range(1, 248))
        assert (247, 1.0) in scanned and scanned.count(
            (200, 1.0)
        ) == 1  # one request per absent unit
        # A Fronius-like inverter on unit 1 with its meter on unit 200: a gateway.
        meter = device(models=[(203, 105)]).put(40052, text("27100002", 16))
        network.clear()
        network[("192.0.2.7", 502)] = {1: device(), 200: meter}
        FakeClient.absent = {("192.0.2.7", 502): 11}
        run = DiscoveryRun()
        METHOD().discover(hints(ports=[502], unit_ids=[1]), run)
        gateway, inverter, behind = run.devices
        assert (gateway.vendor, gateway.address, gateway.proposals) == (
            "Modbus gateway",
            "192.0.2.7:502",
            (),
        )
        assert gateway.facts == {"bus_units": "1, 200"}
        assert inverter.facts["via"] == behind.facts["via"] == "192.0.2.7:502"
        assert behind.address == "192.0.2.7:502/200"
        # The same gateway on a second port: scanned and listed once.
        network[("192.0.2.7", 1502)] = network[("192.0.2.7", 502)]
        FakeClient.absent[("192.0.2.7", 1502)] = 11
        FakeClient.asked.clear()
        run = DiscoveryRun()
        METHOD().discover(hints(unit_ids=[1]), run)
        assert [d.address for d in run.devices] == [
            "192.0.2.7:502",
            "192.0.2.7:502/1",
            "192.0.2.7:502/200",
        ]
        assert {u for k, u, _ in FakeClient.asked if k == ("192.0.2.7", 1502)} == {1}
        # Both identities on the configured unit ids of both ports: still one gateway entry.
        run = DiscoveryRun()
        METHOD().discover(hints(unit_ids=[1, 200]), run)
        assert [d.address for d in run.devices] == [
            "192.0.2.7:502",
            "192.0.2.7:502/1",
            "192.0.2.7:502/200",
        ]
        del network[("192.0.2.7", 1502)]
        # A port named in the hint is scanned, also after another port of the host was.
        network[("192.0.2.12", 502)] = {126: device(bodies=STP_SE_BODIES)}
        network[("192.0.2.12", 1502)] = {200: meter}
        FakeClient.absent.update({("192.0.2.12", 502): 11, ("192.0.2.12", 1502): 11})
        run = DiscoveryRun()
        METHOD().discover(
            hints(networks=["192.0.2.12"], unit_ids=[126], gateways=["192.0.2.12:1502"]), run
        )
        # Named, with one device behind it: a gateway too.
        assert [d.address for d in run.devices] == [
            "192.0.2.12:502/126",
            "192.0.2.12:1502",
            "192.0.2.12:1502/200",
        ]
        assert run.devices[2].facts["via"] == "192.0.2.12:1502"
        # An inverter named for its bus, which is empty: no gateway of itself.
        run = DiscoveryRun()
        METHOD().discover(
            hints(networks=["192.0.2.12"], ports=[502], unit_ids=[126], gateways=["192.0.2.12"]),
            run,
        )
        assert [(d.address, d.facts.get("via")) for d in run.devices] == [
            ("192.0.2.12:502/126", None)
        ]
        # A named converter with its one meter on unit 247: a bus unit, not the probe.
        network[("192.0.2.12", 502)] = {247: meter}
        run = DiscoveryRun()
        METHOD().discover(
            hints(
                networks=["192.0.2.12"],
                ports=[502],
                rtu_unit_ids="240-247",
                gateways=["192.0.2.12"],
            ),
            run,
        )
        assert [(d.address, d.facts.get("via")) for d in run.devices] == [
            ("192.0.2.12:502", None),
            ("192.0.2.12:502/247", "192.0.2.12:502"),
        ]
        # A named host whose first port accepts TCP but stays silent: scanned on the other port.
        network[("192.0.2.13", 502)] = {}
        network[("192.0.2.13", 1502)] = {1: device(), 200: meter}
        FakeClient.absent[("192.0.2.13", 1502)] = 11
        run = DiscoveryRun()
        METHOD().discover(
            hints(
                networks=["192.0.2.13"],
                unit_ids=[1],
                rtu_unit_ids="1-5,200",
                gateways=["192.0.2.13"],
            ),
            run,
        )
        assert [d.address for d in run.devices] == [
            "192.0.2.13:1502",
            "192.0.2.13:1502/1",
            "192.0.2.13:1502/200",
        ]
        del network[("192.0.2.13", 502)], network[("192.0.2.13", 1502)]
        del network[("192.0.2.12", 502)], network[("192.0.2.12", 1502)]
        # A silent gateway outside the networks, named in the hint: scanned for rtu_unit_ids.
        network[("198.51.100.9", 502)] = {1: device(), 7: meter}
        run = DiscoveryRun()
        METHOD().discover(
            hints(
                networks=["192.0.2.0/30"],
                gateways=["198.51.100.9:502"],
                rtu_unit_ids="1-8",
            ),
            run,
        )
        gateway_key = ("198.51.100.9", 502)
        assert FakeClient.opened.count(gateway_key) == 1  # one connection for the unit scan too
        assert [d.address for d in run.devices] == [
            "198.51.100.9:502",
            "198.51.100.9:502/1",
            "198.51.100.9:502/7",
        ]
        # Gateways without SunSpec devices: the notes name what the scan found, no advice to try
        # other unit ids; units that time out next to gateway answers are named.
        network.clear()
        network[("192.0.2.9", 502)] = {}  # answers every unit with exception 11
        network[("192.0.2.10", 502)] = {5: Registers()}  # a device without SunSpec on unit 5
        network[("192.0.2.11", 502)] = {u: Mute() for u in (4, 5)}  # its bus is too slow there
        FakeClient.absent = {key: 11 for key in network}
        result = METHOD().discover(hints(ports=[502], rtu_unit_ids="1-8"), DiscoveryRun())
        assert result.notes == (
            "192.0.2.9:502: no device answered on the scanned unit ids 1-8.",
            "192.0.2.10:502: units 5 answer Modbus TCP without SunSpec.",
            "192.0.2.11:502: 2 of the scanned units gave no answer within 1 s, while the gateway "
            "answered for others: a bus that answers slower may hide devices.",
            "192.0.2.11:502: no device answered on the scanned unit ids 1-8.",
        )
        # rtu_budget_s 0: no unit scan, no note.
        network.clear()
        network[("192.0.2.7", 502)] = {1: device(), 200: meter}
        run = DiscoveryRun()
        result = METHOD().discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        assert [d.address for d in run.devices] == ["192.0.2.7:502/1"] and result.notes == ()
        # The budget runs out: each scanned unit takes 2 s of a 10 s budget; the second gateway is not
        # even probed and is named too.
        clock = [0.0]
        monkeypatch.setattr(sd.time, "monotonic", lambda: clock[0])
        network[("192.0.2.8", 502)] = {1: device().put(40052, text("3015590002", 16)), 200: meter}
        network[("192.0.2.9", 502)] = {}  # no device; the budget is gone before its scan
        FakeClient.absent = {key: 11 for key in network}
        read = FakeClient.read_holding_registers

        def slow(client: FakeClient, address: int, count: int, **unit: int) -> FakeResponse:
            if next(iter(unit.values())) != 1:  # the scanned units, not the configured one
                clock[0] += 2.0
            return read(client, address, count, **unit)

        monkeypatch.setattr(FakeClient, "read_holding_registers", slow)
        run = DiscoveryRun()
        result = METHOD().discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=10), run)
        assert [d.address for d in run.devices] == ["192.0.2.7:502/1", "192.0.2.8:502/1"]
        assert result.notes == (  # 192.0.2.9 not "no device answered on the scanned unit ids"
            "192.0.2.9:502 accepts TCP, but gave no Modbus answer on unit id 1 within 1 s: no "
            "Modbus TCP, or the device is on another unit id.",
            "The unit scan budget of 10 s ran out: 192.0.2.7:502, 192.0.2.8:502, 192.0.2.9:502 "
            "were not scanned for all units. Raise rtu_budget_s or narrow rtu_unit_ids.",
        )
        # The overall deadline during a scan: the time-ran-out note, the scan stops.
        clock[0] = 0.0
        network.clear()
        network[("192.0.2.7", 502)] = {1: device(), 200: meter}
        FakeClient.asked.clear()

        def late(client: FakeClient, address: int, count: int, **unit: int) -> FakeResponse:
            if next(iter(unit.values())) == 1:  # identification: 100 s, outside the budget
                clock[0] = max(clock[0], 100.0)
            else:  # each scanned unit 2 s: the deadline (359.5 s) comes before the budget
                clock[0] += 2.0
            return read(client, address, count, **unit)

        monkeypatch.setattr(FakeClient, "read_holding_registers", late)
        run = DiscoveryRun()
        result = METHOD().discover(hints(ports=[502], unit_ids=[1]), run)
        assert [d.address for d in run.devices] == ["192.0.2.7:502/1"]  # 200 not reached
        assert 100 < max(u for _, u, _ in FakeClient.asked if u != 247) < 200
        assert result.notes == (
            "The time ran out: 1 of 1 hosts and ports with Modbus TCP were not asked completely. "
            "Give fewer networks, ports or unit ids.",
        )

    def test_cancelled_out_of_time_and_nothing_found(
        self, network: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cancel = threading.Event()
        cancel.set()
        network[("192.0.2.5", 502)] = {126: device()}
        result = METHOD().discover(hints(), DiscoveryRun(cancel))
        assert FakeClient.opened == [] and result.notes == ()
        # Cancelled while the STP SE is asked: unit 1 refuses, SunSpec on 126 is not reached.
        cancel.clear()
        unit1 = Registers()
        refuse = unit1.read

        def cancelling_read(address: int, count: int) -> list[int]:
            cancel.set()
            return refuse(address, count)

        monkeypatch.setattr(unit1, "read", cancelling_read)
        network[("192.0.2.5", 502)] = {1: unit1, 126: device()}
        stopped = DiscoveryRun(cancel)
        result = METHOD().discover(hints(ports=[502], unit_ids=[1, 126]), stopped)
        assert stopped.devices == [] and result.notes == ()  # not "without SunSpec"
        assert len(unit1.reads) == 1  # no further request after the cancel
        cancel.clear()
        # The clock jumps past the estimate during unit 1, whose models cannot be read.
        refusing = device()
        refusing.refuse = (*refusing.refuse, 40004)
        network[("192.0.2.5", 502)] = {1: refusing, 126: device()}
        clock = [0.0]
        monkeypatch.setattr(sd.time, "monotonic", lambda: clock[0])
        read = refusing.read

        def slow_read(address: int, count: int) -> list[int]:
            if address == 40004:  # the refused read of the common model takes long
                clock[0] = 1e4
            return read(address, count)

        monkeypatch.setattr(refusing, "read", slow_read)
        late = DiscoveryRun()
        result = METHOD().discover(hints(ports=[502], unit_ids=[1, 126]), late)
        assert late.devices == [] and result.notes == (
            "192.0.2.5:502/1: SunSpec marker at 40000, but the unit refused a read of its models "
            "(Modbus exception 2).",
            "The time ran out: 1 of 1 hosts and ports with Modbus TCP were not asked completely. "
            "Give fewer networks, ports or unit ids.",
        )
        excluded = METHOD().discover(hints(networks=["192.0.2.6"], exclude=["192.0.2.6"]), late)
        assert excluded.notes == (  # nothing to ask: no advice to enable Modbus TCP
            "1 address was not asked: hosts of configured controllers and excluded ones.",
        )
        empty = METHOD().discover(hints(networks=["192.0.2.0/30"]), DiscoveryRun())
        assert empty.notes == (
            "No host of the 2 addresses accepted Modbus TCP on port 502, 1502: enable Modbus "
            "TCP on the device, or give its network.",
        )
