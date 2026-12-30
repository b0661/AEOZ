"""Device discovery ``modbus:tcp``: hints, address range, scan and identification."""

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
from aeoz.adapter.controllers.controlabc import (
    HttpAnswer,
    HttpProbe,
    ModbusProbe,
    ModbusRead,
    ProbeIdentity,
)
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryRun,
    InvalidHints,
    SettingsProposal,
    complete_hints,
    result_json,
    run_discovery,
)
from aeoz.adapter.controllers.modbus import modbusdiscovery as md
from aeoz.adapter.controllers.sma.smastpe import SmaStpeSettings
from aeoz.adapter.controllers.sunspec.sunspecmodbus import ModbusExceptionAnswer

METHOD = md.ModbusTcpDiscovery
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
            raise md.ModbusException("timeout")
        try:
            return FakeResponse(registers.read(address, count))
        except ModbusExceptionAnswer as exc:
            return FakeResponse([], exc.code)

    def read_input_registers(self, address: int, count: int, **unit: int) -> FakeResponse:
        registers = (FakeClient.hosts[self.key] or {}).get(next(iter(unit.values())))
        inputs = getattr(registers, "inputs", None) or Registers()
        try:
            return FakeResponse(inputs.read(address, count))
        except ModbusExceptionAnswer as exc:
            return FakeResponse([], exc.code)


class ModbusTcpTestServer:
    """A Modbus TCP server on 127.0.0.1 that answers like recorded units, for the real client.

    It serves the units of ``FakeClient`` over real sockets, so a test or a reviewer can run the
    real pymodbus client against them: ``{unit: Registers or None}``, the input registers of a
    unit in its attribute ``inputs``. A ``ModbusExceptionAnswer`` of ``Registers.read`` is answered
    as that Modbus exception, a ``TimeoutError`` (``Mute``, ``Quiet``) not at all. A unit the
    server lacks is silent, or answers the exception ``absent`` (a gateway: 10 or 11). Read
    functions 3 and 4 are served; others answer exception 1. Use it as a context manager::

        with ModbusTcpTestServer({126: device()}, absent=11) as server:
            client = ModbusTcpClient("127.0.0.1", port=server.port)

    Attributes:
        units: The units by unit id; may be changed while the server runs.
        absent: Exception code for units it lacks; None: silent.
        requests: ``(unit, function, address, count)`` of each request, in order.
    """

    def __init__(self, units: dict[int, Optional[Registers]], absent: Optional[int] = None) -> None:
        self.units, self.absent = units, absent
        self.requests: list[tuple[int, int, int, int]] = []
        self._socket = socket.create_server(("127.0.0.1", 0))
        self._socket.settimeout(0.1)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    @property
    def port(self) -> int:
        """The port the server listens on."""
        return int(self._socket.getsockname()[1])

    def __enter__(self) -> "ModbusTcpTestServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._socket.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._socket.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            threading.Thread(target=self._answer, args=(connection,), daemon=True).start()

    def _answer(self, connection: socket.socket) -> None:
        connection.settimeout(0.1)
        buffer = b""
        with connection:
            while not self._stop.is_set():
                try:
                    data = connection.recv(260)
                except TimeoutError:
                    continue
                except OSError:
                    return
                if not data:
                    return
                buffer += data
                while len(buffer) >= 6 and len(buffer) >= 6 + int.from_bytes(buffer[4:6], "big"):
                    end = 6 + int.from_bytes(buffer[4:6], "big")
                    frame, buffer = buffer[:end], buffer[end:]
                    reply = self._reply(frame)
                    if reply is not None:
                        connection.sendall(reply)

    def _reply(self, frame: bytes) -> Optional[bytes]:
        """The answer to one request frame (MBAP header and PDU); None: no answer."""
        transaction, unit, function = frame[:2], frame[6], frame[7]
        address = int.from_bytes(frame[8:10], "big")
        count = int.from_bytes(frame[10:12], "big")
        self.requests.append((unit, function, address, count))

        def answer(pdu: bytes) -> bytes:
            return transaction + b"\0\0" + (len(pdu) + 1).to_bytes(2, "big") + bytes([unit]) + pdu

        registers = self.units.get(unit)
        if registers is None:
            return None if self.absent is None else answer(bytes([function | 0x80, self.absent]))
        if function == 4:
            registers = getattr(registers, "inputs", None) or Registers()
        elif function != 3:
            return answer(bytes([function | 0x80, 1]))
        try:
            words = registers.read(address, count)
        except ModbusExceptionAnswer as exc:
            return answer(bytes([function | 0x80, exc.code]))
        except TimeoutError:
            return None
        data = b"".join(word.to_bytes(2, "big") for word in words)
        return answer(bytes([function, len(data)]) + data)


class Mute(Registers):
    """A unit that never answers within the request timeout."""

    def read(self, address: int, count: int) -> list[int]:
        raise TimeoutError("no answer")


class Gateway(Registers):
    """A Modbus TCP gateway whose device does not answer: exception 11 for every read."""

    def read(self, address: int, count: int) -> list[int]:
        raise ModbusExceptionAnswer(11)


def hints(**values: Any) -> md.ModbusTcpHints:
    return md.ModbusTcpHints(**{"networks": ["192.0.2.0/28"], **values})


class TestModbusTcpHints:
    def test_defaults_registry_and_estimate(self) -> None:
        """Registered; configured hosts come from default_hints, never from the user."""
        registered = discovery_methods()["modbus:tcp"]
        assert registered is METHOD
        # the types that declare SUNSPEC_MATCHES or probes; the method itself names none
        assert METHOD.proposed_controller_types(controller_types()) == (
            "sma:sunny-tripower-smart-energy",
            "ebyte:na111-a",
        )
        complete = complete_hints(METHOD, {"networks": ["192.0.2.0/24"]}, {"inv": INVERTER})
        assert isinstance(complete, md.ModbusTcpHints)
        assert (complete.ports, complete.unit_ids) == ([502, 1502], [1, 2, 3, 126])
        assert complete.configured_hosts == ["192.0.2.6"]
        with pytest.raises(InvalidHints) as refused:
            complete_hints(METHOD, {"configured_hosts": []}, {"inv": INVERTER})
        assert refused.value.method_id == "modbus:tcp"
        # 254 addresses x 2 ports, 32 at a time, 0.5 s each, and the reserve
        # connects, identification, probes, unit scans
        assert (
            METHOD.estimate_s(complete)
            == 16 * 0.5 + md.IDENTIFY_RESERVE_S + md.PROBE_RESERVE_S + 300
        )
        assert md.unit_range(" 200, 1-3,2 ") == [1, 2, 3, 200] and md.unit_range("") == []
        with pytest.raises(ValueError, match="at least one unit id"):
            md.ModbusTcpHints(rtu_unit_ids=" ")
        with pytest.raises(ValueError, match="networks and gateways have 1025 addresses"):
            md.ModbusTcpHints(networks=["10.0.0.0/22"], gateways=["198.51.100.1:502"])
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
            md.ModbusTcpHints(**values)

    def test_address_range(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Networks without network and broadcast address; else the /24 of the interface."""
        assert md.ModbusTcpHints(networks=["192.0.2.0/22"]).networks  # 1024: the limit
        # Overlaps count once: 1024 addresses
        assert md.ModbusTcpHints(networks=["192.0.2.0/22", "192.0.2.7", "192.0.2.0/22"])
        assert md.scan_addresses(hints(networks=["192.0.2.0/30", "192.0.2.9/32"])) == [
            "192.0.2.1",
            "192.0.2.2",
            "192.0.2.9",
        ]
        monkeypatch.setattr(md, "default_interface_ip", lambda: "198.51.100.77")
        addresses = md.scan_addresses(md.ModbusTcpHints())
        assert (addresses[0], addresses[-1], len(addresses)) == (
            "198.51.100.1",
            "198.51.100.254",
            254,
        )
        monkeypatch.setattr(md, "default_interface_ip", lambda: md.ANY_INTERFACE_IP)
        result = METHOD().discover(md.ModbusTcpHints(), DiscoveryRun())
        assert result.notes == ("No default route to an IPv4 network; give networks.",)


class TestModbusTcpDiscovery:
    @pytest.fixture
    def network(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict]:
        """Recorded hosts instead of the network; every recorded host accepts."""
        monkeypatch.setattr(FakeClient, "hosts", {})
        monkeypatch.setattr(FakeClient, "opened", [])
        monkeypatch.setattr(FakeClient, "absent", {})
        monkeypatch.setattr(FakeClient, "asked", [])
        monkeypatch.setattr(md, "ModbusTcpClient", FakeClient)
        monkeypatch.setattr(
            md, "_accepts", lambda host, port, timeout: (host, port) in FakeClient.hosts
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

    def test_real_client_on_a_local_server(self) -> None:
        """The real pymodbus client against a Modbus TCP server: SunSpec and exceptions."""
        with ModbusTcpTestServer({126: device(), 3: Gateway()}) as server:
            port, run = server.port, DiscoveryRun()
            METHOD().discover(
                md.ModbusTcpHints(
                    networks=["127.0.0.1/32"],
                    ports=[port],
                    unit_ids=[3, 126],
                    rtu_budget_s=0,
                ),
                run,
            )
        (found,) = run.devices
        assert (found.address, found.serial) == (f"127.0.0.1:{port}/126", "3015596511")
        assert {(unit, function) for unit, function, _a, _c in server.requests} >= {
            (3, 3),
            (126, 3),
        }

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
            "modbus:tcp",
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
        monkeypatch.setattr(sys, "argv", ["md", "--network", "192.0.2.5", "--unit-id", "126"])
        assert md.main() == 0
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
        monkeypatch.setattr(md.time, "monotonic", lambda: clock[0])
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
            if next(iter(unit.values())) == 1:  # identification: 160 s, outside the budget
                clock[0] = max(clock[0], 160.0)
            else:  # each scanned unit 2 s: the deadline (419.5 s) comes before the budget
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

    def test_modbus_probes(self, network: dict, monkeypatch: pytest.MonkeyPatch) -> None:
        """Probes of controller types identify units without SunSpec; a conflict gives candidates."""
        with pytest.raises(ValueError, match="function 3 or 4"):
            ModbusRead(6, 0, 1)
        with pytest.raises(ValueError, match="1 to 64 registers"):
            ModbusRead(3, 0, 65)
        with pytest.raises(ValueError, match="1 to 2 reads"):
            ModbusProbe((), lambda words: None)

        def meter_identity(words: tuple[tuple[int, ...], ...]) -> Optional[ProbeIdentity]:
            serial_high, serial_low, code = words[0]  # serial number, meter code 0x0089
            if code != 0x0089:
                return None
            return ProbeIdentity("Eastron", "SDM72D-M", serial=str(serial_high << 16 | serial_low))

        def broken(words: tuple[tuple[int, ...], ...]) -> Optional[ProbeIdentity]:
            raise ValueError("not mine")

        def controller(*probes: ModbusProbe) -> Any:
            return type(
                "Probed",
                (),
                {
                    "Settings": SmaStpeSettings,
                    "SUNSPEC_MATCHES": (),
                    "MODBUS_PROBES": probes,
                    "HTTP_PROBES": (),
                },
            )

        meter_probe = ModbusProbe((ModbusRead(3, 0xFC00, 3),), meter_identity)
        controllers = {
            "test:broken": controller(ModbusProbe((ModbusRead(3, 0xFC00, 3),), broken)),
            "test:meter": controller(meter_probe),
        }
        assert METHOD.proposed_controller_types(controllers) == ("test:broken", "test:meter")
        meter = Registers().put(0xFC00, [0x1234, 0x5678, 0x0089])  # no SunSpec at 40000
        network[("192.0.2.7", 502)] = {1: meter}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        (found,) = run.devices
        assert (found.vendor, found.product, found.serial, found.address) == (
            "Eastron",
            "SDM72D-M",
            str(0x12345678),
            "192.0.2.7:502/1",
        )
        assert found.proposals == (  # SmaStpeSettings: unit_id 3 by default
            SettingsProposal("test:meter", {"host": "192.0.2.7", "unit_id": 1}, ("host",)),
        )
        # Two types claim the unit: candidates, no proposal.
        controllers["test:twin"] = controller(meter_probe)
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        (found,) = run.devices
        assert (found.vendor, found.serial, found.proposals) == ("Modbus device", None, ())
        assert found.facts["candidates"] == (
            "test:meter (Eastron SDM72D-M), test:twin (Eastron SDM72D-M)"
        )
        del network[("192.0.2.7", 502)]

        # Input registers, retried after the declared pause; a probe that identifies a gateway
        # makes the host a gateway: its bus is scanned and its devices name it under via.
        class Sleepy(Registers):
            def read(self, address: int, count: int) -> list[int]:
                if not self.reads:
                    self.reads.append((address, count))
                    raise TimeoutError("no answer")
                return super().read(address, count)

        inverter = Registers()
        inverter.inputs = Sleepy().put(23, [0x4142, 0x3132])  # type: ignore[attr-defined]
        gateway = Registers().put(100, [0xEB])
        paused: list[float] = []
        monkeypatch.setattr(md, "_sleep", paused.append)

        def inverter_identity(words: tuple[tuple[int, ...], ...]) -> Optional[ProbeIdentity]:
            serial = "".join(chr(w >> 8) + chr(w & 0xFF) for w in words[0])
            return ProbeIdentity("Growatt", "MIN", serial=serial) if serial == "AB12" else None

        controllers = {
            "test:gateway": controller(
                ModbusProbe(
                    (ModbusRead(3, 100, 1),),
                    lambda words: (
                        ProbeIdentity("Ebyte", "NA111", unique="02-00-00-00-00-01")
                        if words == ((0xEB,),)
                        else None
                    ),
                    gateway=True,
                )
            ),
            "test:inverter": controller(
                ModbusProbe((ModbusRead(4, 23, 2, retry_after_s=1.0),), inverter_identity)
            ),
        }
        network[("192.0.2.8", 502)] = {1: gateway, 200: inverter}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_unit_ids="1-5,200"), run)
        entry, bus = run.devices
        assert (entry.vendor, entry.serial, entry.facts["unique"], entry.address) == (
            "Ebyte",
            None,  # the unique value is no serial number: it groups only on one host and port
            "02-00-00-00-00-01",
            "192.0.2.8:502",
        )
        assert entry.facts["bus_units"] == "200" and entry.proposals[0].controller_type == (
            "test:gateway"
        )
        assert (bus.vendor, bus.serial, bus.address, bus.facts["via"]) == (
            "Growatt",
            "AB12",
            "192.0.2.8:502/200",
            "192.0.2.8:502",
        )
        assert paused == [1.0]
        del network[("192.0.2.8", 502)]

        # A web probe identifies a gateway whose bus stays silent: listed with its proposal,
        # scanned; one GET per host, also on two ports.
        with pytest.raises(ValueError, match="plain path"):
            HttpProbe(80, "//evil.example/", lambda answer: None)
        gets: list[tuple[str, int, str]] = []

        def fake_get(
            host: str, port: int, path: str, *, stop: threading.Event
        ) -> Optional[HttpAnswer]:
            gets.append((host, port, path))
            return HttpAnswer(200, {}, "EbyteNetConfig", "<html>")

        monkeypatch.setattr(md, "http_get", fake_get)
        controllers = {
            "test:web": controller(),
        }
        controllers["test:web"].HTTP_PROBES = (
            HttpProbe(
                80,
                "/",
                lambda answer: (
                    ProbeIdentity("Ebyte", "NA111", unique="02-00-00-00-00-01")
                    if answer.title == "EbyteNetConfig"
                    else None
                ),
                gateway=True,
            ),
        )
        network[("192.0.2.9", 8887)] = {}
        network[("192.0.2.9", 502)] = {}
        run = DiscoveryRun()
        result = METHOD(controllers).discover(
            hints(ports=[502, 8887], unit_ids=[1], rtu_unit_ids="1-3"), run
        )
        (entry,) = run.devices
        assert (entry.vendor, entry.address, "bus_units" in entry.facts) == (
            "Ebyte",
            "192.0.2.9:502",
            False,  # an empty bus
        )
        assert entry.proposals == (SettingsProposal("test:web", {"host": "192.0.2.9"}, ("host",)),)
        assert gets == [("192.0.2.9", 80, "/")]
        assert {u for k, u, _ in FakeClient.asked if k == ("192.0.2.9", 502)} == {1, 2, 3}
        assert result.notes == ()  # the gateway entry shows its empty bus
        # A silent first port: the entry of the port where a bus device answers is kept.
        network[("192.0.2.9", 8887)] = {2: device()}
        run = DiscoveryRun()
        METHOD(controllers).discover(
            hints(ports=[502, 8887], unit_ids=[1], rtu_unit_ids="1-3"), run
        )
        assert [(d.vendor, d.address, d.facts.get("via")) for d in run.devices] == [
            ("Ebyte", "192.0.2.9:8887", None),
            ("SMA", "192.0.2.9:8887/2", "192.0.2.9:8887"),
        ]
        assert run.devices[0].facts["bus_units"] == "2"
        # Also when its Modbus port refuses the connection after the scan.
        network[("192.0.2.9", 502)] = None
        del network[("192.0.2.9", 8887)]
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_unit_ids="1-3"), run)
        assert [(d.vendor, d.address) for d in run.devices] == [("Ebyte", "192.0.2.9:502")]
        del network[("192.0.2.9", 502)]

        # A web probe that recognises the host itself, no gateway: it is no second identity of a
        # SunSpec device there, and it is listed once, also with two Modbus ports.
        controllers["test:web"].HTTP_PROBES = (
            HttpProbe(80, "/", lambda answer: ProbeIdentity("Acme", "Inverter")),
        )
        network[("192.0.2.10", 502)] = network[("192.0.2.10", 1502)] = {1: device()}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(unit_ids=[1], rtu_budget_s=0), run)
        assert [(d.vendor, d.address, "via" in d.facts) for d in run.devices] == [
            ("SMA", "192.0.2.10:502/1", False),
            ("Acme", "192.0.2.10:80", False),  # at its web port, apart from a gateway entry
        ]
        # With the serial of the SunSpec device, the SunSpec entry (unit id, facts) is kept.
        serial = run.devices[0].serial
        controllers["test:web"].HTTP_PROBES = (
            HttpProbe(80, "/", lambda answer: ProbeIdentity("Acme", "Inverter", serial=serial)),
        )
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(unit_ids=[1], rtu_budget_s=0), run)
        assert [(d.vendor, d.address) for d in run.devices] == [("SMA", "192.0.2.10:502/1")]
        controllers["test:web"].HTTP_PROBES = (
            HttpProbe(80, "/", lambda answer: ProbeIdentity("Acme", "Inverter")),
        )
        # Also when the first Modbus port refuses the connection after the scan.
        network[("192.0.2.10", 502)] = None
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(unit_ids=[1], rtu_budget_s=0), run)
        assert [d.vendor for d in run.devices] == ["SMA", "Acme"]
        # The SunSpec entry is kept also when it comes from the later port.
        controllers["test:web"].HTTP_PROBES = (
            HttpProbe(80, "/", lambda answer: ProbeIdentity("Acme", "Inverter", serial=serial)),
        )
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(unit_ids=[1], rtu_budget_s=0), run)
        assert [(d.vendor, d.address) for d in run.devices] == [("SMA", "192.0.2.10:1502/1")]
        # Cancelled during the web probes: no device identified in part, no Modbus connection.
        cancel = threading.Event()
        controllers["test:web2"] = controller()
        controllers["test:web2"].HTTP_PROBES = (
            HttpProbe(80, "/info", lambda answer: ProbeIdentity("Other", "Box")),
        )

        def cancelling_get(
            host: str, port: int, path: str, *, stop: threading.Event
        ) -> Optional[HttpAnswer]:
            assert stop is cancel  # a cancel ends the GET's retry pause
            if path == "/info":
                cancel.set()
            return HttpAnswer(200, {}, "Box", "<html>")

        monkeypatch.setattr(md, "http_get", cancelling_get)
        opened = len(FakeClient.opened)
        run = DiscoveryRun(cancel)
        METHOD(controllers).discover(hints(unit_ids=[1], rtu_budget_s=0), run)
        assert run.devices == [] and len(FakeClient.opened) == opened
        del controllers["test:web2"]
        del network[("192.0.2.10", 502)], network[("192.0.2.10", 1502)]

        # One type recognises the host by its web page and by a probe with the same unique value:
        # one device. A web device of a host that is a gateway too: apart from the gateway entry.
        mac = "02-00-00-00-00-02"
        monkeypatch.setattr(md, "http_get", fake_get)
        inverter = controller(
            ModbusProbe(
                (ModbusRead(3, 0, 1),),
                lambda words: (
                    ProbeIdentity("Acme", "Inverter", unique=mac) if words[0][0] == 7 else None
                ),
            )
        )
        inverter.HTTP_PROBES = (
            HttpProbe(
                80, "/", lambda answer: ProbeIdentity("Acme", "Inverter", serial="SN9", unique=mac)
            ),
        )
        meter = controller(
            ModbusProbe(
                (ModbusRead(3, 0, 1),),
                lambda words: (
                    ProbeIdentity("Acme", "Meter", serial=f"S{words[0][0]}")
                    if words[0][0] in (8, 9)
                    else None
                ),
            )
        )
        controllers = {"test:inverter": inverter}
        network[("192.0.2.13", 502)] = {1: Registers().put(0, [7])}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        # The serial number its web page tells comes with the probe's entry.
        assert [(d.address, d.serial) for d in run.devices] == [("192.0.2.13:502/1", "SN9")]
        inverter.MODBUS_PROBES = ()
        controllers["test:meter"] = meter
        network[("192.0.2.13", 502)] = {1: Registers().put(0, [8]), 2: Registers().put(0, [9])}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1, 2], rtu_budget_s=0), run)
        assert [(d.vendor, d.address) for d in run.devices] == [
            ("Modbus gateway", "192.0.2.13:502"),
            ("Acme", "192.0.2.13:502/1"),
            ("Acme", "192.0.2.13:502/2"),
            ("Acme", "192.0.2.13:80"),
        ]
        # A silent first port: the web device is proposed for the port that answers Modbus.
        network[("192.0.2.13", 502)] = {}
        network[("192.0.2.13", 1502)] = {1: Registers().put(0, [8])}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502, 1502], unit_ids=[1], rtu_budget_s=0), run)
        web = next(d for d in run.devices if d.address == "192.0.2.13:80")
        assert web.proposals[0].settings["port"] == 1502
        del network[("192.0.2.13", 502)], network[("192.0.2.13", 1502)]

        # A unit that answers fewer registers than a probe reads, or a probe that fails otherwise
        # on an answer it does not expect: not its device, the search goes on.
        def strict(words: tuple[tuple[int, ...], ...]) -> Optional[ProbeIdentity]:
            return ProbeIdentity("Strict", str(words[0][3]))  # IndexError on a short answer

        controllers = {"test:strict": controller(ModbusProbe((ModbusRead(3, 0, 4),), strict))}
        short = Registers().put(0, [1, 2])

        class Short(Registers):
            def read(self, address: int, count: int) -> list[int]:
                return short.read(address, 2)

        network[("192.0.2.11", 502)] = {1: Short()}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        assert run.devices == []
        # A device that answers on every unit id, its probe without serial: one device, no gateway.
        controllers["test:any"] = controller(
            ModbusProbe(
                (ModbusRead(3, 0, 2),),
                lambda words: ProbeIdentity("Acme", "Meter") if words[0][0] == 0x1234 else None,
            )
        )
        anywhere = Registers().put(0, [0x1234, 1])
        network[("192.0.2.12", 502)] = {unit: anywhere for unit in (1, 2, 3, md.PROBE_UNIT_ID)}
        run = DiscoveryRun()
        METHOD(controllers).discover(
            hints(ports=[502], unit_ids=[1, 2, 3], rtu_unit_ids="1-3"), run
        )
        assert [(d.vendor, d.product) for d in run.devices] == [("Acme", "Meter")]
        # Also when probes of two types claim it: one device with the candidates.
        controllers["test:twin"] = controllers["test:any"]
        run = DiscoveryRun()
        METHOD(controllers).discover(
            hints(ports=[502], unit_ids=[1, 2, 3], rtu_unit_ids="1-3"), run
        )
        assert [(d.vendor, "candidates" in d.facts) for d in run.devices] == [
            ("Modbus device", True)
        ]
        del controllers["test:twin"]
        # Two meters of one type without serial behind a gateway: two devices.
        network[("192.0.2.12", 502)] = {1: anywhere, 2: anywhere}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1, 2], rtu_unit_ids="1-3"), run)
        assert [(d.vendor, d.address) for d in run.devices] == [
            ("Modbus gateway", "192.0.2.12:502"),
            ("Acme", "192.0.2.12:502/1"),
            ("Acme", "192.0.2.12:502/2"),
        ]
        # Cancelled between the probes of one unit: the claims of that unit do not count, the
        # probes of another type might have claimed it too.
        cancel = threading.Event()

        class Cancelling(Registers):
            def read(self, address: int, count: int) -> list[int]:
                if address == 100:  # the read of the first probe
                    cancel.set()
                return [1] * count

        any_type = controller(
            ModbusProbe((ModbusRead(3, 100, 1),), lambda words: ProbeIdentity("Acme", "Box"))
        )
        controllers = {"test:a": any_type, "test:b": any_type}
        network[("192.0.2.12", 502)] = {1: Cancelling()}
        run = DiscoveryRun(cancel)
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        assert run.devices == []

        # A blank serial is none: the meters on two hosts are two devices.
        def blank(words: tuple[tuple[int, ...], ...]) -> Optional[ProbeIdentity]:
            return ProbeIdentity("Acme", "Meter", serial="") if words[0][0] == 0x1234 else None

        controllers = {"test:blank": controller(ModbusProbe((ModbusRead(3, 0, 1),), blank))}
        del network[("192.0.2.12", 502)]
        network[("192.0.2.7", 502)] = network[("192.0.2.8", 502)] = {1: anywhere}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        assert [(d.address, d.serial) for d in run.devices] == [
            ("192.0.2.7:502/1", None),
            ("192.0.2.8:502/1", None),
        ]
        del network[("192.0.2.7", 502)]

        # A gateway probe that claims several units: one gateway entry. With an empty bus it has
        # no bus_units, and it is in no note of hosts without SunSpec.
        box = Registers().put(100, [0xEB])
        controllers = {
            "test:gateway": controller(
                ModbusProbe(
                    (ModbusRead(3, 100, 1),),
                    lambda words: ProbeIdentity("Ebyte", "NA111") if words[0][0] == 0xEB else None,
                    gateway=True,
                )
            )
        }
        network[("192.0.2.8", 502)] = {unit: box for unit in (1, 2, 3)}
        run = DiscoveryRun()
        result = METHOD(controllers).discover(
            hints(ports=[502], unit_ids=[1], rtu_unit_ids="1-3"), run
        )
        assert [(d.vendor, d.address) for d in run.devices] == [("Ebyte", "192.0.2.8:502")]
        assert not any("192.0.2.8" in note for note in result.notes), result.notes
        network[("192.0.2.8", 502)] = {1: box}
        run = DiscoveryRun()
        result = METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_budget_s=0), run)
        assert [("bus_units" in d.facts) for d in run.devices] == [False]
        assert not any("192.0.2.8" in note for note in result.notes), result.notes
        # Also with a silent configured unit; and a gateway that answers as itself only on unit
        # 247, after the scan decided: its bus is scanned all the same.
        network[("192.0.2.8", 502)] = {1: box, 2: Mute()}
        run = DiscoveryRun()
        result = METHOD(controllers).discover(
            hints(ports=[502], unit_ids=[1, 2], rtu_budget_s=0), run
        )
        assert not any("192.0.2.8" in note for note in result.notes), result.notes
        controllers["test:meter"] = controller(meter_probe)
        meter_registers = Registers().put(0xFC00, [0x1234, 0x5678, 0x0089])
        network[("192.0.2.8", 502)] = {1: Mute(), md.PROBE_UNIT_ID: box, 5: meter_registers}
        run = DiscoveryRun()
        METHOD(controllers).discover(hints(ports=[502], unit_ids=[1], rtu_unit_ids="1-10"), run)
        assert [(d.vendor, d.address) for d in run.devices] == [
            ("Ebyte", "192.0.2.8:502"),
            ("Eastron", "192.0.2.8:502/5"),
        ]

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
        monkeypatch.setattr(md.time, "monotonic", lambda: clock[0])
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
