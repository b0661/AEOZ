"""Tests for the AEOZdash card "Find devices" (device discovery, adding device controllers)."""

import json
from typing import Any, Optional
from unittest.mock import MagicMock

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
    AeozConfigChanged,
)
from aeoz.applications.aeozdash.components import devicediscovery as dd
from aeoz.applications.aeozdash.components.networktree import NetworkTree, network_tree

METHOD: dict[str, Any] = {
    "method_id": "sma:speedwire",
    "description": "Finds SMA devices.",
    "controller_types": ["sma:energy-meter", "sma:sunny-tripower-smart-energy"],
    "hints_schema": {
        "properties": {
            "duration_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
            "interface_ip": {"type": "string", "description": "Local IPv4 address."},
            "hosts": {"type": "array", "items": {"type": "string"}},
            "secret": {"type": "object"},  # not offered by the form
            "ports": {"type": "array", "items": {"type": "integer"}},
            "configured": {"type": "array", "items": {"type": "string"}, "readOnly": True},
        }
    },
    "default_hints": {"duration_s": 3.0, "interface_ip": "0.0.0.0", "hosts": []},
}
FOUND: dict[str, Any] = {
    "devices": [
        {
            "vendor": "SMA",
            "product": "Energy Meter 2.0",
            "serial": "1900123456",
            "address": "192.0.2.30",
            "proposals": [
                {
                    "controller_type": "sma:energy-meter",
                    "settings": {"serial": 1900123456},
                    "configured_as": "meter1",
                }
            ],
            "facts": {"susy_id": "349"},
        },
        {
            "vendor": "SMA",
            "product": "Sunny Tripower 10.0 SE",
            "serial": "3015000000",
            "address": "192.0.2.6",
            "identity": "sma:speedwire/serial:3015000000",
            "proposals": [
                {
                    "config_key": "adapter.control.controllers",
                    "controller_type": "sma:sunny-tripower-smart-energy",
                    "settings": {"host": "192.0.2.6"},
                    "configured_as": None,
                },
                {
                    "config_key": "devices.inverters",
                    "controller_type": None,
                    "settings": {"inverter_profile": "stp10.0-3se-40"},
                    "configured_as": None,
                },
                {
                    "config_key": "devices.batteries",
                    "controller_type": None,
                    "settings": {"profile_adjustment": {"nominal_capacity_wh": 10240}},
                    "configured_as": None,
                },
            ],
            "facts": {},
        },
        {"vendor": "SMA", "product": "SMA device", "address": "192.0.2.7", "proposals": []},
    ],
    "notes": ["A note."],
}


#: The report the AEOZ application keeps: FOUND plus the time and hints of the last search.
REPORT: dict[str, Any] = {
    **FOUND,
    "method_id": "sma:speedwire",
    "time": "2026-12-28T10:00:00+00:00",
    "hints": {"hosts": ["192.0.2.6"]},
}


def client(**answers: Any) -> MagicMock:
    aeoz = MagicMock(spec=AeozClient)
    aeoz.discovery_methods.return_value = [METHOD]
    aeoz.discovery_report.return_value = None
    aeoz.discovery_job.return_value = None
    for name, value in answers.items():
        setattr(
            getattr(aeoz, name),
            "side_effect" if isinstance(value, Exception) else "return_value",
            value,
        )
    return aeoz


def attribute(tag: Any, selector: str, name: str = "value") -> str:
    """Attribute of the first element that matches ``selector``."""
    found = tag.select_one(selector)
    assert found is not None, selector
    return str(found[name])


def taken(controllers: Optional[set[str]] = None, batteries: Optional[set[str]] = None) -> dict:
    """Configured device ids by configuration list."""
    return {
        "adapter.control.controllers": set(controllers or ()),
        "devices.batteries": set(batteries or ()),
        "devices.inverters": set(),
    }


def summary(node: Any) -> str:
    """Text of the summary line of a tree node."""
    return " ".join(node.select_one(":scope > summary").get_text(" ").split())


def render(card: Any) -> BeautifulSoup:
    return BeautifulSoup(to_xml(card), "html.parser")


#: Prefix of the hint inputs of the method in the search form.
HINT = dd.hint_prefix("sma:speedwire")


def hint(name: str) -> str:
    """CSS selector of the input of a hint of the method."""
    return f"[name='{HINT}{name}']"


class TestHintsFromForm:
    @pytest.mark.parametrize(
        ("posted", "expected"),
        [
            ({f"{HINT}duration_s": "5"}, {"duration_s": 5.0}),
            ({f"{HINT}duration_s": "five"}, {"duration_s": "five"}),  # AEOZ names what is wrong
            ({f"{HINT}duration_s": " "}, {}),  # empty: the default applies
            ({f"{HINT}hosts": "192.0.2.6\n\n 192.0.2.7 "}, {"hosts": ["192.0.2.6", "192.0.2.7"]}),
            ({f"{HINT}ports": "502\n1502"}, {"ports": ["502", "1502"]}),  # AEOZ converts
            ({f"{HINT}configured": "192.0.2.6"}, {}),  # read only: not the user's
            # Another method's hint and other inputs are not this method's.
            (
                {f"{HINT}interface_ip": "1.2.3.4", "hint_x:y:hosts": "x"},
                {"interface_ip": "1.2.3.4"},
            ),
        ],
    )
    def test_converts_by_schema(self, posted: dict[str, str], expected: dict[str, Any]) -> None:
        assert dd.hints_from_form(METHOD["hints_schema"], posted, HINT) == expected


class TestDeviceDiscoveryCard:
    def test_search_form_report_and_manual_add(self) -> None:
        aeoz = client(
            discovery_report=REPORT,
            controller_types=[
                {"controller_type": "sma:energy-meter", "validated_with": "Energy Meter 2.0"},
                {"controller_type": "sma:sunny-tripower-smart-energy", "validated_with": None},
            ],
        )
        page = render(
            dd.DeviceDiscoveryCard(aeoz, "/wizard", taken({"meter1", "inverter1"}, {"battery1"}))
        )

        aeoz.discovery_report.assert_called_once_with("sma:speedwire")
        # The job first: one that ends in between still polls, so the reports are reloaded.
        calls = [name for name, _args, _kwargs in aeoz.mock_calls]
        assert calls.index("discovery_job") < calls.index("discovery_report")
        chosen = page.select_one("input[name=discovery_methods][value='sma:speedwire']")
        assert chosen is not None and chosen.has_attr("checked")
        duration = page.select_one(f"input{hint('duration_s')}")
        assert duration is not None and duration["type"] == "number" and duration["max"] == "10"
        assert duration["value"] == "3.0" and duration["min"] == "0"  # exclusiveMinimum
        hosts = page.select_one(f"textarea{hint('hosts')}")
        assert hosts is not None and hosts.text == "192.0.2.6"  # hints of the report
        assert page.select_one(hint("secret")) is None
        assert page.select_one(hint("ports")) is not None  # a list of numbers, one per line
        assert page.select_one(hint("configured")) is None  # read only
        job = page.select_one("#discovery-job")
        assert job is not None and job.text.strip() == ""  # no job ran
        assert "A note." in page.text and "ago" in page.text
        clear = page.select_one("form:has(input[name=action][value=clear_discovery])")
        assert clear is not None

        assert "Configured as meter1." in page.text  # a proposal without config_key: a controller
        # One tree of the found devices by host, numerically; the meter's host is configured.
        nodes = page.select("#discovery-reports .aeozdash-tree > details")
        assert [n["data-host"] for n in nodes] == ["192.0.2.6", "192.0.2.7", "192.0.2.30"]
        assert [n.has_attr("open") for n in nodes] == [True, True, True]
        assert ["configured" in summary(n) for n in nodes] == [False, False, True]
        found = page.select("form:has(input[name=proposals])")
        assert len(found) == 2 and found[1].select_one("button") is None  # all configured
        inverter = found[0]
        assert [attribute(inverter, f"input[name=device_id_{n}]") for n in range(3)] == [
            "inverter2",  # controllers: inverter1 taken
            "inverter1",  # devices.inverters: none taken
            "battery2",  # devices.batteries: battery1 taken
        ]
        proposals = json.loads(attribute(inverter, "input[name=proposals]"))
        assert [p["config_key"] for p in proposals] == [
            "adapter.control.controllers",
            "devices.inverters",
            "devices.batteries",
        ]
        names = {i["name"] for i in inverter.select("input[name^=setting_]")}
        assert names == {"setting_0_grid_power_key"}  # battery_id: the device's own battery
        assert attribute(inverter, "input[name=discovered_as]") == "sma:speedwire/serial:3015000000"
        assert "AEOZ cannot add this device." in page.text
        # Not validated on a real device: the STP SE controller, not the meter.
        assert len(inverter.select(".aeozdash-not-validated")) == 1
        assert found[1].select_one(".aeozdash-not-validated") is None

        manual = page.select("form")[-1]
        assert [o["value"] for o in manual.select("select[name=controller_type] option")] == [
            "sma:energy-meter",
            "sma:sunny-tripower-smart-energy",
            "byd:battery-box-premium",
            "ebyte:na111-a",
        ]
        assert [o.text for o in manual.select("select[name=controller_type] option")][:2] == [
            "sma:energy-meter",
            "sma:sunny-tripower-smart-energy (not validated)",
        ]
        enabled = [f for f in manual.select("fieldset") if not f.has_attr("disabled")]
        assert [f["data-controller-type"] for f in enabled] == ["sma:energy-meter"]
        assert attribute(enabled[0], "input[name=device_id]") == "meter2"
        inverter_by_hand = manual.select_one("fieldset[data-controller-type$=smart-energy]")
        assert attribute(inverter_by_hand, "input[name=device_id]") == "inverter3"  # 2 suggested

    def test_two_found_devices_get_different_ids(self) -> None:
        meter = FOUND["devices"][1] | {
            "proposals": [{"controller_type": "sma:energy-meter", "settings": {"serial": 1}}]
        }
        report = REPORT | {"devices": [meter, meter], "notes": []}
        page = render(
            dd.DeviceDiscoveryCard(client(discovery_report=report), "/w", taken({"meter1"}))
        )
        ids = [i["value"] for i in page.select("input[name=device_id_0]")]
        assert ids == ["meter2", "meter3"]

    def test_tree_of_two_methods(self) -> None:
        reports = {r["method_id"]: r for r in NETWORK_REPORTS}
        aeoz = client(discovery_methods=[METHOD, METHOD | {"method_id": "modbus:tcp"}])
        aeoz.discovery_report.side_effect = reports.get
        page = render(dd.DeviceDiscoveryCard(aeoz, "/w", taken()))

        # One header per method with its "Clear results", above one tree.
        clear = page.select("#discovery-reports input[name=discovery_method]")
        assert [c["value"] for c in clear] == ["sma:speedwire", "modbus:tcp"]
        gateway = page.select_one("details[data-host='192.0.2.5']")
        assert gateway is not None and "Modbus gateway, Eastron SDM72D-M" in summary(gateway)
        bus = gateway.select_one("details:-soup-contains('Bus behind the gateway')")
        assert bus is not None and bus.has_attr("open") and "Unit 3" in bus.text
        assert "SDM72D-M" in bus.text
        inverter = page.select_one("details[data-host='192.0.2.6']")
        assert inverter is not None
        assert (
            "Same device as SMA STP10.0-3SE-40 (modbus:tcp, 192.0.2.6:1502/126)." in inverter.text
        )
        also = page.select_one("details[data-host='192.0.2.8']")
        assert also is not None and "Also seen here: SMA Sunny Tripower 10.0 SE" in also.text
        assert summary(page.select("#discovery-reports details")[-1]) == "No address"
        ids = [i["id"] for i in page.select("[id^=discovery-found-]")]
        assert len(ids) == len(set(ids))  # each device's inputs have ids of their own

    def test_posted_hosts_are_shown_one_per_line(self) -> None:
        posted = {f"{HINT}hosts": "192.0.2.6\n192.0.2.7"}  # as the form posts them, unchecked
        page = render(
            dd.DeviceDiscoveryCard(client(discovery_report=REPORT), "/w", taken(), None, posted)
        )
        textarea = page.select_one(f"textarea{hint('hosts')}")
        assert textarea is not None and textarea.text == "192.0.2.6\n192.0.2.7"
        chosen = page.select_one("input[name=discovery_methods]")
        assert chosen is not None and not chosen.has_attr("checked")

    def test_methods_unavailable(self) -> None:
        page = render(
            dd.DeviceDiscoveryCard(client(discovery_methods=AeozClientError("down")), "/w", taken())
        )
        assert "Device discovery is unavailable" in page.text
        assert page.select_one("select[name=controller_type]") is not None  # adding by hand


#: Reports of two methods: a gateway with its bus, a device by its web page, a device both found.
INVERTER = {
    "vendor": "SMA",
    "product": "Sunny Tripower 10.0 SE",
    "serial": "3015000000",
    "facts": {"other_addresses": "192.0.2.8"},
    "proposals": [{"controller_type": "sma:energy-meter", "settings": {"serial": 1}}],
}
NETWORK_REPORTS: list[dict[str, Any]] = [
    {
        "method_id": "modbus:tcp",
        "time": "2026-12-28T10:00:00+00:00",
        "devices": [
            {
                "vendor": "Ebyte",
                "product": "NA111-A",
                "address": "192.0.2.10:80",
                "proposals": [{"controller_type": "ebyte:na111-a", "settings": {}}],
            },
            {"vendor": "Modbus device", "proposals": []},  # without an address
            {
                "vendor": "SMA",
                "product": "STP10.0-3SE-40",
                "serial": "3015000000",
                "address": "192.0.2.6:1502/126",
            },
            {"vendor": "SMA", "product": "Unit 3", "address": "192.0.2.6:502/3"},
            {
                "vendor": "Eastron",
                "product": "SDM72D-M",
                "address": "192.0.2.5:8887/3",
                "facts": {"via": "192.0.2.5:8887"},
            },
            {"vendor": "Modbus gateway", "address": "192.0.2.5:8887", "facts": {"bus_units": "3"}},
        ],
    },
    {
        "method_id": "sma:speedwire",
        "time": "2026-12-28T10:00:00+00:00",
        "devices": [INVERTER | {"address": "192.0.2.6"}],
    },
]


def places(tree: NetworkTree) -> list[tuple[str, ...]]:
    """Every entry of the tree as (host, port, bus or unit, unit, name); "" where not given."""
    found: list[tuple[str, ...]] = []
    for host in tree.hosts:
        found += [(host.host, "", "", "", e.name) for e in host.entries]
        found += [(host.host, "", "", "also", e.name) for e in host.also]
        for port in host.ports:
            found += [(host.host, port.port, "", "", e.name) for e in port.entries]
            for group, units in (("unit", port.units), ("bus", port.bus)):
                found += [
                    (host.host, port.port, group, u.unit, e.name) for u in units for e in u.entries
                ]
    return found + [("", "", "", "", e.name) for e in tree.unaddressed]


class TestNetworkTree:
    def test_groups_by_host_port_and_unit(self) -> None:
        tree = network_tree(NETWORK_REPORTS)

        # Hosts, ports and units in numeric order; the bus behind the gateway apart.
        assert places(tree) == [
            ("192.0.2.5", "8887", "", "", "Modbus gateway"),
            ("192.0.2.5", "8887", "bus", "3", "Eastron SDM72D-M"),
            ("192.0.2.6", "", "", "", "SMA Sunny Tripower 10.0 SE"),
            ("192.0.2.6", "502", "unit", "3", "SMA Unit 3"),
            ("192.0.2.6", "1502", "unit", "126", "SMA STP10.0-3SE-40"),
            ("192.0.2.8", "", "", "also", "SMA Sunny Tripower 10.0 SE"),
            ("192.0.2.10", "80", "", "", "Ebyte NA111-A"),
            ("", "", "", "", "Modbus device"),
        ]
        # Not merged: each method's entry names the other one with the same serial number.
        speedwire = tree.hosts[1].entries[0]
        modbus = tree.hosts[1].ports[1].units[0].entries[0]
        assert (speedwire.method_id, modbus.method_id) == ("sma:speedwire", "modbus:tcp")
        assert speedwire.same_as == [modbus] and modbus.same_as == [speedwire]
        assert tree.hosts[1].ports[0].units[0].entries[0].same_as == []

    @pytest.mark.parametrize(
        ("address", "expected"),
        [
            ("192.0.2.6", ("192.0.2.6", "", "", "")),
            ("192.0.2.5:8887", ("192.0.2.5", "8887", "", "")),
            ("192.0.2.5:8887/3", ("192.0.2.5", "8887", "unit", "3")),
            ("[2001:db8::1]:502/1", ("2001:db8::1", "502", "unit", "1")),
            ("2001:db8::1", ("2001:db8::1", "", "", "")),  # bare IPv6: no port
            ("inverter.local:502/3", ("inverter.local", "502", "unit", "3")),
            ("", ("", "", "", "")),
            (None, ("", "", "", "")),
        ],
    )
    def test_reads_the_address(self, address: Optional[str], expected: tuple[str, ...]) -> None:
        report = {"method_id": "m", "devices": [{"vendor": "V", "address": address}]}
        assert places(network_tree([report])) == [(*expected, "V")]


class TestSearchDevices:
    CHOSEN = {"discovery_methods": "sma:speedwire", f"{HINT}duration_s": "1"}

    @pytest.mark.parametrize(
        ("data", "estimate_s", "start", "message"),
        [
            (CHOSEN, 5.0, {}, None),  # short: started at once
            ({f"{HINT}duration_s": "1"}, 5.0, {}, "Choose at least one discovery method."),
            ({"discovery_methods": "other"}, 5.0, {}, "Unknown discovery method 'other'."),
            (CHOSEN, 600.0, {}, "This search takes about 10 min."),  # long: confirm first
            (CHOSEN | {"confirmed_estimate_s": "600.0"}, 600.0, {}, None),  # confirmed
            (CHOSEN | {"confirmed_estimate_s": "60"}, 600.0, {}, "takes about 10 min"),
            (CHOSEN, 5.0, AeozClientError("busy", status_code=409), "A search is running already"),
        ],
    )
    def test_search(
        self, data: dict, estimate_s: float, start: Any, message: Optional[str]
    ) -> None:
        aeoz = client(discovery_estimate={"estimate_s": estimate_s}, start_discovery_job=start)
        status = dd.search_devices(aeoz, data, "/w")
        if message is None:
            assert status is None
            aeoz.start_discovery_job.assert_called_once_with({"sma:speedwire": {"duration_s": 1.0}})
            return
        assert message in BeautifulSoup(to_xml(status), "html.parser").text
        if "takes about" in message:  # the confirmation posts the same search again
            aeoz.start_discovery_job.assert_not_called()
            form = render(status).select_one("form")
            assert form is not None
            assert attribute(form, "input[name=confirmed_estimate_s]") == "600.0"
            assert attribute(form, f"input{hint('duration_s')}") == "1"
            assert attribute(form, "input[name=discovery_methods]") == "sma:speedwire"

    @pytest.mark.parametrize(
        ("cancel", "message"),
        [
            ({"status": "cancelling"}, "The search stops"),
            (None, "No search is running."),
            (AeozClientError("x"), "could not be cancelled"),
        ],
    )
    def test_cancel(self, cancel: Any, message: str) -> None:
        aeoz = client(cancel_discovery_job=cancel)
        assert message in to_xml(dd.cancel_discovery_job(aeoz, {}))

    @pytest.mark.parametrize(
        ("error", "message"),
        [(None, "Results cleared."), (AeozClientError("x"), "could not be cleared")],
    )
    def test_clear(self, error: Optional[Exception], message: str) -> None:
        aeoz = client(**({"clear_discovery_report": error} if error else {}))
        assert message in to_xml(dd.clear_discovery(aeoz, {"discovery_method": "sma:speedwire"}))
        aeoz.clear_discovery_report.assert_called_once_with("sma:speedwire")


RUNNING_JOB: dict[str, Any] = {
    "job_id": "j1",
    "status": "running",
    "found": 2,
    "remaining_s": 130,
    "ended": None,
    "methods": [
        {"method_id": "sma:speedwire", "status": "done", "found": 1, "notes": ["A note."]},
        {
            "method_id": "modbus:tcp",
            "status": "running",
            "phase": "address scan",
            "done": 17,
            "total": 254,
            "found": 1,
        },
    ],
}
FINISHED_JOB = RUNNING_JOB | {"status": "finished", "ended": "2026-12-28T10:00:00+00:00"}


class TestDiscoveryJobBlock:
    @pytest.mark.parametrize(
        ("job", "seen", "polls", "reloads"),
        [
            (RUNNING_JOB, None, True, False),  # a new page
            (RUNNING_JOB, {"job_id": "j1", "found": "2", "running": "1"}, True, False),
            (RUNNING_JOB, {"job_id": "j1", "found": "1", "running": "1"}, True, True),  # found more
            (RUNNING_JOB, {"job_id": "j0", "found": "2", "running": "1"}, True, True),  # new job
            (FINISHED_JOB, {"job_id": "j1", "found": "2", "running": "1"}, False, True),  # ended
            (FINISHED_JOB, None, False, False),
        ],
    )
    def test_polls_while_running_and_reloads_on_news(
        self, job: dict, seen: Optional[dict], polls: bool, reloads: bool
    ) -> None:
        block = render(dd.DiscoveryJobBlock(client(discovery_job=job), "/w", seen))
        root = block.select_one("#discovery-job")
        assert root is not None
        assert (root.get("hx-trigger") == "every 5s") is polls
        reload = block.select_one("[hx-trigger=load]")
        assert (reload is not None) is reloads
        if reload is not None:  # the results alone, the forms keep what was typed
            assert reload["hx-target"] == "#discovery-reports"
            assert json.loads(str(reload["hx-vals"])) == {"action": "discovery_reports"}
        assert ("Cancel search" in block.text) is polls
        assert "address scan 17/254" in block.text and "A note." in block.text
        if polls:
            assert json.loads(str(root["hx-vals"])) == {
                "action": "discovery_job_status",
                "job_id": "j1",
                "found": "2",
                "running": "1",
            }
            assert "about 2 min left" in block.text

    def test_no_job_and_unavailable(self) -> None:
        """No job: empty. Unavailable: an error; the poll of a running job keeps polling."""
        assert render(dd.DiscoveryJobBlock(client(), "/w")).text.strip() == ""
        down = client(discovery_job=AeozClientError("down"))
        page = render(dd.DiscoveryJobBlock(down, "/w"))
        assert "unavailable" in page.text
        assert page.select_one("#discovery-job[hx-trigger]") is None
        seen = {"job_id": "j1", "found": "2", "running": "1"}
        polled = render(dd.DiscoveryJobBlock(down, "/w", seen)).select_one("#discovery-job")
        assert polled is not None and polled.get("hx-trigger") == "every 5s"
        assert json.loads(str(polled["hx-vals"])) == {"action": "discovery_job_status", **seen}
        # Back after a restart, the job is gone: the results are reloaded once, nothing polls.
        gone = render(dd.DiscoveryJobBlock(client(), "/w", seen))
        assert gone.select_one("[hx-trigger=load]") is not None
        assert gone.select_one("[hx-trigger^=every]") is None


class TestAddDevice:
    DATA = {
        "controller_type": "sma:sunny-tripower-smart-energy",
        "device_id": "inverter2",
        "settings": json.dumps({"host": "192.0.2.6"}),
        "setting_battery_id": "battery1",
        "setting_grid_power_key": "meter1:grid_net_w",
    }

    @staticmethod
    def added(aeoz: MagicMock, group: dict) -> dict:
        key, change = aeoz.change_config.call_args.args
        assert key == "adapter.control.controllers"
        return change(group)

    def test_adds_defaults_proposal_and_typed_settings(self) -> None:
        aeoz = client()
        message = to_xml(dd.add_device(aeoz, self.DATA))
        assert "inverter2 was added" in message
        group = self.added(aeoz, {"meter1": {"controller_type": "sma:energy-meter"}})
        entry = group["inverter2"]
        assert entry["controller_type"] == "sma:sunny-tripower-smart-energy"
        assert (entry["host"], entry["battery_id"], entry["port"]) == ("192.0.2.6", "battery1", 502)
        assert group["meter1"] == {"controller_type": "sma:energy-meter"}  # kept

    def test_typed_numbers_are_numbers(self) -> None:
        aeoz = client()
        data = {"controller_type": "sma:energy-meter", "device_id": "m", "setting_serial": "42"}
        dd.add_device(aeoz, data)
        assert self.added(aeoz, {})["m"]["serial"] == 42

    @pytest.mark.parametrize(
        ("data", "error", "message"),
        [
            ({"controller_type": "x"}, None, "Unknown controller type 'x'."),
            ({"settings": "[1]"}, None, "The proposed settings are not valid."),
            ({}, AeozConfigChanged("changed meanwhile"), "Nothing was added"),
            ({}, AeozClientError("500: down"), "Could not add inverter2"),
        ],
    )
    def test_refused(self, data: dict, error: Optional[Exception], message: str) -> None:
        aeoz = client(**({"change_config": error} if error else {}))
        assert message in to_xml(dd.add_device(aeoz, {**self.DATA, **data}))

    def test_never_replaces_a_configured_controller(self) -> None:
        aeoz = client()
        dd.add_device(aeoz, self.DATA)
        with pytest.raises(ValueError, match="already configured"):
            self.added(aeoz, {"inverter2": {"controller_type": "sma:energy-meter"}})


class TestAddFoundDevice:
    PROPOSALS = FOUND["devices"][1]["proposals"]
    DATA = {
        "proposals": json.dumps(PROPOSALS),
        "discovered_as": "sma:speedwire/serial:3015000000",
        "device_id_0": "inverter2",
        "setting_0_grid_power_key": "meter1:grid_net_w",
        "device_id_1": "inverter1",
        "device_id_2": "battery2",
    }

    @staticmethod
    def changes(aeoz: MagicMock) -> list[tuple[str, dict]]:
        """Configuration list and added entry of each change, applied to an empty list."""
        result = []
        for call in aeoz.change_config.call_args_list:
            key, change = call.args
            ((device_id, entry),) = change({}).items()
            result.append((key, {"id": device_id, **entry}))
        return result

    def test_battery_inverter_and_controller_are_added_linked(self) -> None:
        aeoz = client()
        message = to_xml(dd.add_device(aeoz, self.DATA))
        assert "Added: battery2 (devices.batteries), inverter1 (devices.inverters)" in message
        (bat_key, battery), (inv_key, inverter), (ctl_key, controller) = self.changes(aeoz)
        assert (bat_key, inv_key, ctl_key) == (
            "devices.batteries",
            "devices.inverters",
            "adapter.control.controllers",
        )
        assert battery["device_id"] == battery["id"] == "battery2"
        assert (
            battery["discovered_as"]
            == inverter["discovered_as"]
            == ["sma:speedwire/serial:3015000000"]
        )
        assert "discovered_as" not in controller  # a controller matches by its settings
        assert battery["profile_adjustment"] == {"nominal_capacity_wh": 10240}
        assert battery["min_soc_percentage"] == 0  # the defaults of the model
        assert (inverter["device_id"], inverter["inverter_profile"]) == (
            "inverter1",
            "stp10.0-3se-40",
        )
        assert inverter["battery_id"] == controller["battery_id"] == "battery2"
        assert (controller["controller_type"], controller["grid_power_key"]) == (
            "sma:sunny-tripower-smart-energy",
            "meter1:grid_net_w",
        )

    def test_a_configured_battery_is_linked_not_added(self) -> None:
        proposals = [
            p | {"configured_as": "bat"} if p["config_key"] == "devices.batteries" else p
            for p in self.PROPOSALS
        ]
        aeoz = client()
        dd.add_device(aeoz, self.DATA | {"proposals": json.dumps(proposals)})
        changes = self.changes(aeoz)
        assert [key for key, _entry in changes] == [
            "devices.inverters",
            "adapter.control.controllers",
        ]
        assert {entry["battery_id"] for _key, entry in changes} == {"bat"}

    def test_without_a_battery_the_typed_one_is_linked(self) -> None:
        """No battery found: the battery_id typed for the controller goes to the inverter too."""
        proposals = self.PROPOSALS[:2]
        data = {key: value for key, value in self.DATA.items() if key != "device_id_2"} | {
            "proposals": json.dumps(proposals),
            "setting_0_battery_id": "battery1",
        }
        aeoz = client()
        dd.add_device(aeoz, data)
        changes = self.changes(aeoz)
        assert [key for key, _entry in changes] == [
            "devices.inverters",
            "adapter.control.controllers",
        ]
        assert {entry["battery_id"] for _key, entry in changes} == {"battery1"}

    def test_without_a_battery_the_configured_controllers_battery_is_linked(self) -> None:
        proposals = [self.PROPOSALS[0] | {"configured_as": "inverter1"}, self.PROPOSALS[1]]
        aeoz = client(config_value={"inverter1": {"battery_id": "bat1"}})
        dd.add_device(aeoz, self.DATA | {"proposals": json.dumps(proposals)})
        aeoz.config_value.assert_called_once_with("adapter.control.controllers")
        ((key, inverter),) = self.changes(aeoz)
        assert (key, inverter["battery_id"]) == ("devices.inverters", "bat1")

    def test_a_failed_change_names_what_was_added(self) -> None:
        aeoz = client()
        aeoz.change_config.side_effect = [None, AeozClientError("412: changed")]
        message = to_xml(dd.add_device(aeoz, self.DATA))
        assert "Added: battery2 (devices.batteries)." in message
        assert "Not added: devices.inverters, adapter.control.controllers: 412: changed" in message

    def test_invalid_proposals(self) -> None:
        assert "not valid" in to_xml(dd.add_device(client(), {"proposals": "{"}))


class TestFreeDeviceId:
    def test_suggestions(self) -> None:
        assert dd.free_device_id("sma:energy-meter", set()) == "meter1"
        assert dd.free_device_id("sma:energy-meter", {"meter1", "meter2"}) == "meter3"
        assert dd.free_device_id("acme:heat-pump", set()) == "heat-pump1"
