"""Tests of the Ebyte NA111-A monitor and its web probe."""

import socket
import threading
from typing import Any, Iterator, Optional

import pytest
from test_adaptcontrolmodbusdiscovery import FakeClient, md

from aeoz.adapter.control import controller_settings_classes, discovery_methods
from aeoz.adapter.controllers.controlabc import (
    ControlDiagnosticLog,
    ControlSharedDataStore,
    HttpAnswer,
    ProbeIdentity,
)
from aeoz.adapter.controllers.controldiscovery import run_discovery
from aeoz.adapter.controllers.ebyte import ebytena111a as na
from aeoz.core.pydantic import ValidationError

#: ``/3.json`` of an NA111-A, firmware 9013-2-12, as the device sends it: JavaScript that sets a
#: string with the first fields of the settings. Recorded read-only; every field but the three
#: the controller keeps is removed, the MAC address is a documentation value.
INFO_PAGE = (
    "downLoadList['3json']=true;\n"
    'var dat0=\'{"__02":"NA111","__04":"9013-2-12","__05":"02-00-00-00-00-01",\''
)


def page(text: str = INFO_PAGE, status: int = 200) -> HttpAnswer:
    return HttpAnswer(status, {"content-type": "text/javascript"}, None, text)


def test_decode_and_identify() -> None:
    """Only model, firmware and MAC address are taken; the web probe recognises the gateway."""
    secret = INFO_PAGE.replace('"__02"', '"pass":"secret","__02"')
    assert na.decode_info(secret) == na.Na111Info("NA111", "9013-2-12", "02-00-00-00-00-01")
    for broken in (INFO_PAGE.replace('"__05":"02-00-00-00-00-01"', '"__05":""'), "<html>"):
        with pytest.raises(ValueError, match="__0"):
            na.decode_info(broken)
    with pytest.raises(ValueError, match="not NA111"):
        na.decode_info(INFO_PAGE.replace('"NA111"', '"NA112"'))
    assert na.identify(page()) == ProbeIdentity(
        "Ebyte", "NA111-A", version="9013-2-12", unique="02-00-00-00-00-01"
    )
    assert na.identify(page(status=404)) is None
    (probe,) = na.EbyteNa111a.HTTP_PROBES
    assert (probe.port, probe.path, probe.gateway) == (80, "/3.json", True)


def test_settings_and_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """A check: TCP to the Modbus port, one GET; failures raise; at most once a minute."""
    settings = na.EbyteNa111aSettings(controller_type="ebyte:na111-a", host="192.0.2.5")
    assert (settings.port, settings.web_port, settings.poll_interval) == (8887, 80, 60.0)
    with pytest.raises(ValidationError):
        na.EbyteNa111aSettings(controller_type="ebyte:na111-a", host="192.0.2.5", poll_interval=10)
    assert na.EbyteNa111a.PROVIDED_DATA_KEYS == ()

    connected: list[tuple[str, int]] = []
    answers: list[Optional[HttpAnswer]] = []
    gets: list[tuple[str, int, str]] = []

    class Connection:
        def __enter__(self) -> "Connection":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

    def connect(address: tuple[str, int], timeout: float) -> Connection:
        if address[1] != 8887:
            raise ConnectionRefusedError("refused")
        connected.append(address)
        return Connection()

    def get(
        host: str, port: int, path: str, *, timeout_s: float, stop: threading.Event
    ) -> Optional[HttpAnswer]:
        assert timeout_s == na.CONNECT_TIMEOUT_S and stop is thread._stop_event  # stops in time
        gets.append((host, port, path))
        return answers.pop(0)

    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(na, "http_get", get)
    thread = na.EbyteNa111aThread(
        "gw1", ControlSharedDataStore(), ControlDiagnosticLog(0), host="192.0.2.5"
    )
    assert thread.reconnect_backoff == (60.0,)  # also after a failure, once a minute
    answers.append(page())
    assert thread._read_status() == {
        "modbus_port": "reachable",
        "web_interface": "reachable",
        "model": "NA111",
        "firmware": "9013-2-12",
        "mac": "02-00-00-00-00-01",
    }
    assert connected == [("192.0.2.5", 8887)] and gets == [("192.0.2.5", 80, "/3.json")]
    answers.extend([None, page(status=404)])
    with pytest.raises(ConnectionError, match="web interface"):
        thread.check()
    with pytest.raises(ValueError, match="HTTP 404"):
        thread.check()
    refused = na.EbyteNa111aThread(
        "gw1", ControlSharedDataStore(), ControlDiagnosticLog(0), host="192.0.2.5", port=502
    )
    with pytest.raises(OSError):
        refused.check()


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict]:
    monkeypatch.setattr(FakeClient, "hosts", {})
    monkeypatch.setattr(FakeClient, "opened", [])
    monkeypatch.setattr(FakeClient, "absent", {})
    monkeypatch.setattr(FakeClient, "asked", [])
    monkeypatch.setattr(md, "ModbusTcpClient", FakeClient)
    monkeypatch.setattr(
        md, "_accepts", lambda host, port, timeout: (host, port) in FakeClient.hosts
    )
    yield FakeClient.hosts


def test_discovery_finds_the_gateway(network: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    """modbus:tcp lists the NA111-A as a gateway; its configured monitor hides not its bus."""
    monkeypatch.setattr(md, "http_get", lambda host, port, path, stop: page())
    network[("192.0.2.5", 8887)] = {}  # an empty bus: every unit is silent
    for configured in (
        {},
        {"gw": na.EbyteNa111aSettings(controller_type="ebyte:na111-a", host="192.0.2.5")},
    ):
        FakeClient.asked.clear()
        result = run_discovery(
            "modbus:tcp",
            {"networks": ["192.0.2.0/29"], "ports": [8887], "unit_ids": [1], "rtu_unit_ids": "1-2"},
            methods=discovery_methods(),
            settings_classes=controller_settings_classes(),
            configured=configured,
        )
        (gateway,) = result.devices
        assert (gateway.vendor, gateway.product, gateway.address) == (
            "Ebyte",
            "NA111-A",
            "192.0.2.5:8887",
        )
        (proposal,) = gateway.proposals
        assert (proposal.controller_type, proposal.settings) == (
            "ebyte:na111-a",
            {"host": "192.0.2.5"},
        )
        assert proposal.configured_as == ("gw" if configured else None)
        assert {unit for _, unit, _ in FakeClient.asked} >= {1, 2}  # the bus is scanned
