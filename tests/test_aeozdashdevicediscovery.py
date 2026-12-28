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
            "proposals": [
                {
                    "controller_type": "sma:sunny-tripower-smart-energy",
                    "settings": {"host": "192.0.2.6"},
                    "configured_as": None,
                }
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


def render(card: Any) -> BeautifulSoup:
    return BeautifulSoup(to_xml(card), "html.parser")


class TestHintsFromForm:
    @pytest.mark.parametrize(
        ("posted", "expected"),
        [
            ({"hint_duration_s": "5"}, {"duration_s": 5.0}),
            ({"hint_duration_s": "five"}, {"duration_s": "five"}),  # AEOZ names what is wrong
            ({"hint_duration_s": " "}, {}),  # empty: the default applies
            ({"hint_hosts": "192.0.2.6\n\n 192.0.2.7 "}, {"hosts": ["192.0.2.6", "192.0.2.7"]}),
            ({"hint_interface_ip": "192.0.2.1", "other": "x"}, {"interface_ip": "192.0.2.1"}),
        ],
    )
    def test_converts_by_schema(self, posted: dict[str, str], expected: dict[str, Any]) -> None:
        assert dd.hints_from_form(METHOD["hints_schema"], posted) == expected


class TestDeviceDiscoveryCard:
    def test_search_form_report_and_manual_add(self) -> None:
        aeoz = client(discovery_report=REPORT)
        page = render(dd.DeviceDiscoveryCard(aeoz, "/wizard", {"meter1", "inverter1"}))

        aeoz.discovery_report.assert_called_once_with("sma:speedwire")
        duration = page.select_one("input[name=hint_duration_s]")
        assert duration is not None and duration["type"] == "number" and duration["max"] == "10"
        assert duration["value"] == "3.0" and duration["min"] == "0"  # exclusiveMinimum
        hosts = page.select_one("textarea[name=hint_hosts]")
        assert hosts is not None and hosts.text == "192.0.2.6"  # hints of the report
        assert page.select_one("[name=hint_secret]") is None
        assert "A note." in page.text and "ago" in page.text
        clear = page.select_one("form:has(input[name=action][value=clear_discovery])")
        assert clear is not None

        assert "Configured as meter1." in page.text
        found_forms = [f for f in page.select("form") if f.select_one("input[name=settings]")]
        inverter = found_forms[0]
        assert attribute(inverter, "input[name=device_id]") == "inverter2"  # 1 taken
        assert json.loads(attribute(inverter, "input[name=settings]")) == {"host": "192.0.2.6"}
        names = {i["name"] for i in inverter.select("input[name^=setting_]")}
        assert names == {"setting_battery_id", "setting_grid_power_key"}  # not proposed
        assert "No controller type of AEOZ drives this device." in page.text

        manual = found_forms[-1]
        assert [o["value"] for o in manual.select("select[name=controller_type] option")] == [
            "sma:energy-meter",
            "sma:sunny-tripower-smart-energy",
            "byd:battery-box-premium",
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
        page = render(dd.DeviceDiscoveryCard(client(discovery_report=report), "/w", {"meter1"}))
        ids = [
            i["value"] for i in page.select("form:has(input[name=settings]) input[name=device_id]")
        ]
        assert ids[:2] == ["meter2", "meter3"]

    def test_posted_hosts_are_shown_one_per_line(self) -> None:
        posted = ("sma:speedwire", {"hosts": "192.0.2.6\n192.0.2.7"})  # as the form posts them
        page = render(
            dd.DeviceDiscoveryCard(client(discovery_report=REPORT), "/w", set(), None, posted)
        )
        textarea = page.select_one("textarea[name=hint_hosts]")
        assert textarea is not None and textarea.text == "192.0.2.6\n192.0.2.7"

    def test_methods_unavailable(self) -> None:
        page = render(
            dd.DeviceDiscoveryCard(client(discovery_methods=AeozClientError("down")), "/w", set())
        )
        assert "Device discovery is unavailable" in page.text
        assert page.select_one("select[name=controller_type]") is not None  # adding by hand


class TestSearchDevices:
    @pytest.mark.parametrize(
        ("data", "discover", "message"),
        [
            ({"discovery_method": "sma:speedwire", "hint_duration_s": "1"}, FOUND, None),
            (
                {"discovery_method": "sma:speedwire"},
                {"devices": [], "notes": []},
                "This search found no devices.",
            ),
            ({"discovery_method": "other"}, FOUND, "Unknown discovery method 'other'."),
            ({"discovery_method": "sma:speedwire"}, AeozClientError("409: busy"), "409: busy"),
        ],
    )
    def test_search(self, data: dict, discover: Any, message: Optional[str]) -> None:
        aeoz = client(discover=discover)
        status = dd.search_devices(aeoz, data)
        if message is None:
            assert status is None
            aeoz.discover.assert_called_once_with("sma:speedwire", {"duration_s": 1.0})
        else:
            assert message in to_xml(status)

    @pytest.mark.parametrize(
        ("error", "message"),
        [(None, "Results cleared."), (AeozClientError("x"), "could not be cleared")],
    )
    def test_clear(self, error: Optional[Exception], message: str) -> None:
        aeoz = client(**({"clear_discovery_report": error} if error else {}))
        assert message in to_xml(dd.clear_discovery(aeoz, {"discovery_method": "sma:speedwire"}))
        aeoz.clear_discovery_report.assert_called_once_with("sma:speedwire")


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


class TestFreeDeviceId:
    def test_suggestions(self) -> None:
        assert dd.free_device_id("sma:energy-meter", set()) == "meter1"
        assert dd.free_device_id("sma:energy-meter", {"meter1", "meter2"}) == "meter3"
        assert dd.free_device_id("acme:heat-pump", set()) == "heat-pump1"
