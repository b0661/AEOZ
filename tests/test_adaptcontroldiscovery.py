"""Tests for the device discovery core (aeoz.adapter.controllers.controldiscovery)."""

import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, ClassVar, Optional

import pytest

from aeoz.adapter.control import controller_settings_classes, discovery_methods
from aeoz.adapter.controllers.controlabc import ControllerBase, ControllerBaseSettings
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryBusy,
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryReports,
    DiscoveryResult,
    DiscoveryRun,
    DiscoveryUnavailable,
    FoundDevice,
    InvalidHints,
    SettingsProposal,
    UnknownDiscoveryMethod,
    device_identity,
    discovery_registry,
    run_discovery,
)
from aeoz.adapter.controllers.controldiscoveryjob import (
    DiscoveryContext,
    DiscoveryJob,
    DiscoveryJobRunner,
    plan_methods,
)
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.adapter.controllers.sma.smastpe import SmaStpeSettings
from aeoz.core.pydantic import ConfigDict, Field, PydanticBaseModel, computed_field
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.devices.settings.invertersettings import InverterCommonSettings
from aeoz.utils.datetimeutil import to_datetime

METER = "sma:energy-meter"
INVERTER = "sma:sunny-tripower-smart-energy"


class FakeHints(DiscoveryHints):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    interface_ip: str = Field(default="0.0.0.0")
    port: int = Field(default=9522, alias="sendPort")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def duration_ms(self) -> float:
        return self.duration_s * 1000


class FakeMethod(DiscoveryMethod):
    """Finds the devices of ``found``; ``discover`` runs ``action`` first, if set."""

    METHOD_ID: ClassVar[str] = "fake:protocol"
    DESCRIPTION: ClassVar[str] = "Fake discovery for tests."
    Hints: ClassVar[type[DiscoveryHints]] = FakeHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = (METER,)

    found: ClassVar[tuple[FoundDevice, ...]] = ()
    action: ClassVar[Optional[Callable[[], Any]]] = None
    seen_hints: ClassVar[list[DiscoveryHints]] = []

    @classmethod
    def default_hints(cls, configured: Mapping[str, ControllerBaseSettings]) -> DiscoveryHints:
        meters = [s for s in configured.values() if isinstance(s, SmaEnergyMeterSettings)]
        return FakeHints(interface_ip=meters[0].interface_ip) if meters else FakeHints()

    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        type(self).seen_hints.append(hints)
        action = type(self).action
        if action is not None:
            action()
        return DiscoveryResult(devices=type(self).found, notes=("note",))


def meter(serial: Any, match_keys: tuple[str, ...] = ("serial",), **more: Any) -> SettingsProposal:
    return SettingsProposal(METER, {"serial": serial, **more}, match_keys)


CONFIGURED = {
    "meter1": SmaEnergyMeterSettings(
        controller_type="sma:energy-meter", serial=1900123456, interface_ip="192.168.1.10"
    ),
}


def run(hints: Optional[dict[str, Any]] = None) -> DiscoveryResult:
    return run_discovery(
        FakeMethod.METHOD_ID,
        hints or {},
        methods={FakeMethod.METHOD_ID: FakeMethod},
        settings_classes=controller_settings_classes(),
        configured=CONFIGURED,
    )


class TestRunDiscovery:
    @pytest.fixture
    def fake(self, monkeypatch: pytest.MonkeyPatch) -> type[FakeMethod]:
        """The fake method with fresh class state."""
        monkeypatch.setattr(FakeMethod, "found", ())
        monkeypatch.setattr(FakeMethod, "action", None)
        monkeypatch.setattr(FakeMethod, "seen_hints", [])
        return FakeMethod

    def test_checks_proposals_and_marks_configured_devices(self, fake: type[FakeMethod]) -> None:
        """Valid proposals stay (values converted), invalid ones go, the device stays."""
        fake.found = (
            FoundDevice(
                "fake:protocol",
                "SMA",
                serial="1900123456",
                proposals=(
                    meter("1900123456"),  # configured as meter1, value converted to int
                    meter(1900999999),  # not configured
                    meter(1900123456, match_keys=()),  # no identity: never "configured"
                    meter(1, rejoin_after=0),  # violates gt=0
                    meter(1, grid_power_key="meter1:x"),  # no setting of the meter
                    meter(1, match_keys=("interface_ip",)),  # match key not in the settings
                    SettingsProposal(INVERTER, {"host": "192.168.1.6"}, ("host",)),  # not allowed
                ),
            ),
        )

        (device,) = run().devices

        assert [(p.settings["serial"], p.configured_as) for p in device.proposals] == [
            (1900123456, "meter1"),
            (1900999999, None),
            (1900123456, None),
        ]
        assert device.serial == "1900123456"

    @pytest.mark.parametrize(
        ("hints", "expected"),
        [
            # Defaults of the method; an alias and a computed field survive the merge.
            ({}, {"duration_s": 3.0, "interface_ip": "192.168.1.10", "sendPort": 9522}),
            (
                {"duration_s": 10, "interface_ip": "0.0.0.0", "sendPort": 1},
                {"duration_s": 10.0, "interface_ip": "0.0.0.0", "sendPort": 1},
            ),
            # By field name; the defaults are not validated again next to it.
            ({"port": 7}, {"duration_s": 3.0, "interface_ip": "192.168.1.10", "sendPort": 7}),
            ({"duration_s": 10.5}, None),  # above the cap
            ({"duration_s": 0}, None),
            ({"interface": "eth0"}, None),  # misspelt hint
        ],
    )
    def test_hints(
        self, fake: type[FakeMethod], hints: dict[str, Any], expected: Optional[dict[str, Any]]
    ) -> None:
        """Missing hints take the method's defaults; invalid or unknown hints are rejected."""
        if expected is None:
            with pytest.raises(InvalidHints) as raised:
                run(hints)
            assert fake.seen_hints == []
            assert all("input" not in error for error in raised.value.errors)
        else:
            run(hints)
            seen = fake.seen_hints[0]
            assert seen.model_dump(by_alias=True, include_computed_fields=False) == expected

    def test_the_duration_limit_holds_for_every_method(self, fake: type[FakeMethod]) -> None:
        """A mixin's duration_s without limit does not let the user wait longer than 10 s."""

        class NetworkHints(PydanticBaseModel):
            duration_s: float = 5.0

        class MixinHints(NetworkHints, DiscoveryHints):
            pass

        class MixinMethod(FakeMethod):
            Hints: ClassVar[type[DiscoveryHints]] = MixinHints

            @classmethod
            def default_hints(cls, configured: Any) -> DiscoveryHints:
                return MixinHints()

        def run_mixin(hints: dict[str, Any]) -> DiscoveryResult:
            return run_discovery(
                "fake:protocol",
                hints,
                methods={"fake:protocol": MixinMethod},
                settings_classes=controller_settings_classes(),
                configured=CONFIGURED,
            )

        with pytest.raises(InvalidHints):
            run_mixin({"duration_s": 100})
        run_mixin({"duration_s": 4})
        assert fake.seen_hints[0].duration_s == 4

    def test_unknown_method_and_socket_error(
        self, fake: type[FakeMethod], caplog: pytest.LogCaptureFixture
    ) -> None:
        """An unknown id and an OSError of the method get their own exceptions."""
        with pytest.raises(UnknownDiscoveryMethod):
            run_discovery(
                "other:protocol", {}, methods={}, settings_classes={}, configured=CONFIGURED
            )

        def fail() -> None:
            raise OSError("Address already in use")

        fake.action = fail
        with pytest.raises(DiscoveryUnavailable, match="already in use"):
            run()
        # conftest captures loguru twice, so compare the set of levels
        assert {r.levelname for r in caplog.records if "not possible" in r.getMessage()} == {
            "WARNING"
        }

    @pytest.mark.parametrize(
        ("defaults", "error"),
        [
            (DiscoveryHints(), TypeError),  # not the method's Hints
            (FakeHints.model_construct(duration_s=60.0), ValueError),  # built without validation
        ],
    )
    def test_default_hints_are_checked(
        self,
        fake: type[FakeMethod],
        monkeypatch: pytest.MonkeyPatch,
        defaults: DiscoveryHints,
        error: type[Exception],
    ) -> None:
        """Defaults of the wrong class or beyond the duration cap never reach discover()."""
        monkeypatch.setattr(
            FakeMethod, "default_hints", classmethod(lambda cls, configured: defaults)
        )
        with pytest.raises(error):
            run()
        assert fake.seen_hints == []


def battery(**settings: Any) -> SettingsProposal:
    return SettingsProposal(None, settings, config_key="devices.batteries")


class HybridMethod(FakeMethod):
    """Proposes a controller, a battery and an inverter device for one hybrid inverter."""

    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = (METER, INVERTER)
    DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ("devices.batteries", "devices.inverters")


class TestDeviceProposals:
    HYBRID = FoundDevice(
        "fake:protocol",
        "SMA",
        address="192.168.1.6",
        proposals=(
            SettingsProposal(INVERTER, {"host": "192.168.1.6"}, ("host",)),
            battery(
                profile_adjustment={"nominal_capacity_wh": "10000", "max_charge_power_w": 5000}
            ),
            SettingsProposal(
                None, {"inverter_profile": "stp10.0-3se-40"}, config_key="devices.inverters"
            ),
            battery(profile_adjustment={"nominal_capacity_wh": 0}),  # violates gt=0
            battery(profile_adjustment={"capacity": 1}),  # no nested setting
            battery(device_id="battery9"),  # the identity is the user's
            SettingsProposal(METER, {}, config_key="devices.batteries"),  # no controller type here
            SettingsProposal(None, {}, config_key="devices.home_appliances"),  # not allowed
        ),
    )
    STPE = SmaStpeSettings(
        controller_type="sma:sunny-tripower-smart-energy",
        host="192.168.1.6",
        battery_id="battery1",
        grid_power_key="meter1:grid_power_w",
    )

    def run(self, configured_devices: Optional[dict[str, dict[str, Any]]]) -> FoundDevice:
        HybridMethod.found = (self.HYBRID,)
        (device,) = run_discovery(
            HybridMethod.METHOD_ID,
            {},
            methods={HybridMethod.METHOD_ID: HybridMethod},
            settings_classes=controller_settings_classes(),
            configured={"inverter1": self.STPE},
            configured_devices=configured_devices,
        ).devices
        return device

    def test_checked_and_configured_through_the_controller(self) -> None:
        """Nested settings are checked key by key; battery and inverter match via battery_id."""
        devices: dict[str, dict[str, Any]] = {
            "devices.batteries": {"battery1": BatteriesCommonSettings(device_id="battery1")},
            "devices.inverters": {
                "inv0": InverterCommonSettings(device_id="inv0"),
                "inv1": InverterCommonSettings(device_id="inv1", battery_id="battery1"),
            },
        }
        device = self.run(devices)
        assert [(p.config_key, p.configured_as) for p in device.proposals] == [
            ("adapter.control.controllers", "inverter1"),
            ("devices.batteries", "battery1"),
            ("devices.inverters", "inv1"),
        ]
        assert device.proposals[1].settings == {
            "profile_adjustment": {"nominal_capacity_wh": 10000, "max_charge_power_w": 5000}
        }
        # The controller's battery is not configured: neither is the device's battery.
        assert [p.configured_as for p in self.run(None).proposals] == ["inverter1", None, None]

    def test_configured_by_discovered_as_without_a_controller(self) -> None:
        """A battery and inverter added from this found device match by their discovered_as."""
        identity = ["other:method/serial:1", "fake:protocol/address:192.168.1.6"]
        devices: dict[str, dict[str, Any]] = {
            "devices.batteries": {
                "bat": BatteriesCommonSettings(device_id="bat", discovered_as=identity)
            },
            "devices.inverters": {
                "inv": InverterCommonSettings(device_id="inv", discovered_as=identity[1:])
            },
        }
        HybridMethod.found = (self.HYBRID,)
        (device,) = run_discovery(
            HybridMethod.METHOD_ID,
            {},
            methods={HybridMethod.METHOD_ID: HybridMethod},
            settings_classes=controller_settings_classes(),
            configured={},
            configured_devices=devices,
        ).devices
        assert [p.configured_as for p in device.proposals] == [None, "bat", "inv"]


class TestDiscoveryRegistry:
    def test_checks_the_methods(self) -> None:
        """Ids are unique and proposed controller types are registered."""
        assert discovery_registry([FakeMethod], {METER: ControllerBase}) == {
            "fake:protocol": FakeMethod
        }
        assert isinstance(discovery_methods(), dict)
        with pytest.raises(ValueError, match="twice"):
            discovery_registry([FakeMethod, FakeMethod], {METER: ControllerBase})
        with pytest.raises(ValueError, match="unknown controller types"):
            discovery_registry([FakeMethod], {INVERTER: ControllerBase})

        class HeatMethod(FakeMethod):
            DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ("devices.heat_sources",)

        with pytest.raises(ValueError, match="unknown device sections"):
            discovery_registry([HeatMethod], {METER: ControllerBase})

        class NoDefault(FakeHints):
            host: str

        class NoDefaultMethod(FakeMethod):
            Hints: ClassVar[type[DiscoveryHints]] = NoDefault

        with pytest.raises(ValueError, match="without a default"):
            discovery_registry([NoDefaultMethod], {METER: ControllerBase})

        class PlainMethod(FakeMethod):
            Hints = PydanticBaseModel  # type: ignore[assignment]

        with pytest.raises(ValueError, match="no DiscoveryHints"):
            discovery_registry([PlainMethod], {METER: ControllerBase})


def sw_reports(folder: Path) -> DiscoveryReports:
    return DiscoveryReports(folder / "devicediscovery")


def sw_identity(device: FoundDevice) -> str:
    return device_identity(device)


class TestDiscoveryReports:
    T1 = to_datetime("2026-12-28 10:00:00+00:00")
    T2 = to_datetime("2026-12-28 11:00:00+00:00")
    T3 = to_datetime("2026-12-28 12:00:00+00:00")

    @staticmethod
    def found(serial: Optional[str], address: str, product: str = "P") -> FoundDevice:
        return FoundDevice(
            "fake:protocol",
            "SMA",
            product=product,
            serial=serial,
            address=address,
            proposals=(meter(1),),
            facts={"susy_id": "349"},
        )

    def test_a_partial_run_updates_the_report(self, tmp_path: Path) -> None:
        """Found again: replaced; new: added; not found: kept with its last_seen."""
        reports = sw_reports(tmp_path)
        first = DiscoveryResult(
            devices=(self.found("1", "192.0.2.1"), self.found(None, "192.0.2.2")), notes=("a",)
        )
        reports.merge("fake:protocol", {"duration_s": 5}, first, self.T1)
        second = DiscoveryResult(
            devices=(self.found("1", "192.0.2.9", "Q"), self.found("3", "192.0.2.3")), notes=()
        )
        reports.merge("fake:protocol", {"hosts": ["192.0.2.3"]}, second, self.T2)

        report = reports.load("fake:protocol")

        assert report is not None
        assert [(d.serial, d.address, d.product) for d in report.devices] == [
            ("1", "192.0.2.9", "Q"),
            (None, "192.0.2.2", "P"),
            ("3", "192.0.2.3", "P"),
        ]
        assert [report.last_seen[sw_identity(d)] for d in report.devices] == [
            self.T2,
            self.T1,
            self.T2,
        ]
        assert (report.time, dict(report.hints), report.notes) == (
            self.T2,
            {"hosts": ["192.0.2.3"]},
            (),
        )
        assert dict(report.devices[0].proposals[0].settings) == {"serial": 1}
        # A device found while a run goes on: the time, hints and notes wait for its end.
        during = DiscoveryResult(devices=(self.found("4", "192.0.2.4"),), notes=("b",))
        report = reports.merge("fake:protocol", {}, during, self.T1, devices_only=True)
        assert report.devices[-1].serial == "4"
        assert (report.time, dict(report.hints), report.notes) == (
            self.T2,
            {"hosts": ["192.0.2.3"]},
            (),
        )

    def test_a_serial_found_later_or_lost_keeps_one_entry(self, tmp_path: Path) -> None:
        """The same address without and with its serial is one device, in its place.

        Heard again without its serial, the entry stays as it was (product, proposals) and only
        counts as seen.
        """
        reports = sw_reports(tmp_path)
        other = self.found("9", "192.0.2.9")
        runs = [
            ((self.found(None, "192.0.2.5", "SMA device"), other), self.T1),
            ((self.found("1", "192.0.2.5", "STP"),), self.T2),
            ((replace(self.found(None, "192.0.2.5", "SMA device"), proposals=()),), self.T3),
        ]
        for devices, time in runs:
            reports.merge("fake:protocol", {}, DiscoveryResult(devices=devices), time)
        report = reports.load("fake:protocol")

        assert report is not None
        assert [(d.serial, d.address, d.product) for d in report.devices] == [
            ("1", "192.0.2.5", "STP"),
            ("9", "192.0.2.9", "P"),
        ]
        assert len(report.devices[0].proposals) == 1
        assert report.last_seen[sw_identity(report.devices[0])] == self.T3

    def test_lan_and_wlan_heard_without_serial(self, tmp_path: Path) -> None:
        """Both addresses of a known device, heard without serial: no phantom entry."""
        reports = sw_reports(tmp_path)
        known = replace(self.found("1", "10.0.0.2"), facts={"other_addresses": "10.0.0.3"})
        reports.merge("fake:protocol", {}, DiscoveryResult(devices=(known,)), self.T1)
        silent = tuple(self.found(None, a, "SMA device") for a in ("10.0.0.2", "10.0.0.3"))
        reports.merge("fake:protocol", {}, DiscoveryResult(devices=silent), self.T2)
        report = reports.load("fake:protocol")
        assert report is not None and [d.serial for d in report.devices] == ["1"]
        assert report.last_seen[sw_identity(report.devices[0])] == self.T2

    @pytest.mark.parametrize(
        "runs",
        [
            # LAN and WLAN both heard without serial, then identified on both
            [
                [(None, "10.0.0.2"), (None, "10.0.0.3")],
                [("1", "10.0.0.2", "10.0.0.3")],
            ],
            # moved to a new address in a run that lost its answer, then found there
            [[("1", "10.0.0.2")], [(None, "10.0.0.7")], [("1", "10.0.0.7")]],
        ],
    )
    def test_entries_without_serial_go_into_the_identified_device(
        self, tmp_path: Path, runs: list[list[tuple[Any, ...]]]
    ) -> None:
        reports = sw_reports(tmp_path)
        for number, run in enumerate(runs):
            devices = tuple(
                replace(
                    self.found(serial, address),
                    facts={"other_addresses": other[0]} if other else {},
                )
                for serial, address, *other in run
            )
            time = to_datetime(f"2026-12-28 1{number}:00:00+00:00")
            reports.merge("fake:protocol", {}, DiscoveryResult(devices=devices), time)
        report = reports.load("fake:protocol")
        assert report is not None and [d.serial for d in report.devices] == ["1"]

    def test_addresses_swapped_by_the_router(self, tmp_path: Path) -> None:
        """A device with serial at a new address is applied first, whatever the run's order."""
        reports = sw_reports(tmp_path)
        x, y = self.found("X", "10.0.0.2"), self.found("Y", "10.0.0.5")
        reports.merge("fake:protocol", {}, DiscoveryResult(devices=(x, y)), self.T1)
        swapped = (self.found(None, "10.0.0.2", "SMA device"), self.found("X", "10.0.0.5"))
        reports.merge("fake:protocol", {}, DiscoveryResult(devices=swapped), self.T2)
        report = reports.load("fake:protocol")
        assert report is not None
        assert [(d.serial, d.address) for d in report.devices] == [
            ("X", "10.0.0.5"),
            ("Y", "10.0.0.5"),  # not seen this run: kept as it was
            (None, "10.0.0.2"),  # the device now at X's old address
        ]

    @pytest.mark.parametrize(
        "change",
        [
            {"facts": []},
            {"proposals": [{"controller_type": "x", "settings": {}, "match_keys": "serial"}]},
            {"proposals": [{"controller_type": "x", "settings": []}]},
            {
                "proposals": [
                    {"config_key": "devices.batteries", "controller_type": "x", "settings": {}}
                ]
            },
            {"last_seen": None},  # would read as now
            {"proposals": {}},
            {"vendor": None},
            {"serial": {"a": 1}},
        ],
    )
    def test_a_hand_edited_file_counts_as_no_report(
        self, tmp_path: Path, change: dict[str, Any]
    ) -> None:
        reports = sw_reports(tmp_path)
        reports.merge(
            "fake:protocol", {}, DiscoveryResult(devices=(self.found("1", "a"),)), self.T1
        )
        path = reports.path("fake:protocol")
        data = json.loads(path.read_text(encoding="utf-8"))
        data["devices"][0].update(change)
        path.write_text(json.dumps(data), encoding="utf-8")
        assert reports.load("fake:protocol") is None
        reports.merge("fake:protocol", {}, DiscoveryResult(), self.T2)  # a search still works

    def test_device_proposals_and_files_written_before(self, tmp_path: Path) -> None:
        """Device proposals keep their section; a proposal without one is a controller's."""
        reports = sw_reports(tmp_path)
        device = replace(self.found("1", "a"), proposals=(meter(1), battery(min_soc_percentage=5)))
        reports.merge("fake:protocol", {}, DiscoveryResult(devices=(device,)), self.T1)
        path = reports.path("fake:protocol")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["devices"][0]["proposals"][0]["config_key"]
        path.write_text(json.dumps(data), encoding="utf-8")
        report = reports.load("fake:protocol")
        assert report is not None
        assert [(p.config_key, p.controller_type) for p in report.devices[0].proposals] == [
            ("adapter.control.controllers", METER),
            ("devices.batteries", None),
        ]

    def test_method_ids_never_share_a_file(self, tmp_path: Path) -> None:
        reports = sw_reports(tmp_path)
        ids = ["sma:speedwire", "sma-speedwire", ":0", "\u03a0"]
        assert len({reports.path(i) for i in ids}) == len(ids)

    def test_file_lies_where_the_os_puts_the_folder(
        self, tmp_path: Path, symlink_or_skip: Callable[[Path, Path], None]
    ) -> None:
        """A linked folder is its target; a linked report file is the link, not its target."""
        (tmp_path / "real").mkdir()
        symlink_or_skip(tmp_path / "link", tmp_path / "real")
        reports = DiscoveryReports(tmp_path / "link" / "data")
        reports.merge("fake:protocol", {}, DiscoveryResult(), self.T1)
        assert reports.load("fake:protocol") is not None
        data = tmp_path / "real" / "data"
        assert data.is_dir()
        other = data / "other.json"
        other.write_text("{}", encoding="utf-8")
        reports.path("fake:protocol").unlink()
        symlink_or_skip(data / "fake_3a_protocol.json", tmp_path / "outside.json")
        assert reports.load("fake:protocol") is None
        reports.clear("fake:protocol")
        symlink_or_skip(data / "fake_3a_protocol.json", other)
        reports.clear("fake:protocol")
        assert other.exists()

    def test_clear_and_unreadable(self, tmp_path: Path) -> None:
        reports = sw_reports(tmp_path)
        assert reports.load("fake:protocol") is None
        reports.merge("fake:protocol", {}, DiscoveryResult(), self.T1)
        reports.clear("fake:protocol")
        reports.clear("fake:protocol")  # nothing to clear: no error
        assert reports.load("fake:protocol") is None
        reports.path("fake:protocol").write_text("{broken", encoding="utf-8")
        assert reports.load("fake:protocol") is None


class JobMethod(FakeMethod):
    """A method of a job test: ``behaviour`` of its id says what ``discover`` does with the run."""

    ESTIMATE: ClassVar[float] = 1.0
    behaviour: ClassVar[dict[str, Callable[[DiscoveryRun], DiscoveryResult]]] = {}

    @classmethod
    def estimate_s(cls, hints: DiscoveryHints) -> float:
        return cls.ESTIMATE

    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        return JobMethod.behaviour[self.METHOD_ID](run)


def job_methods(**estimates: float) -> dict[str, type[DiscoveryMethod]]:
    """Job methods ``fake:<name>`` with their estimates."""
    return {
        f"fake:{name}": type(
            f"JobMethod_{name}", (JobMethod,), {"METHOD_ID": f"fake:{name}", "ESTIMATE": estimate}
        )
        for name, estimate in estimates.items()
    }


class TestDiscoveryJobRunner:
    @pytest.fixture
    def reports(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DiscoveryReports:
        monkeypatch.setattr(JobMethod, "behaviour", {})
        return DiscoveryReports(tmp_path)

    @staticmethod
    def start(
        runner: DiscoveryJobRunner,
        methods: dict[str, type[DiscoveryMethod]],
        reports: DiscoveryReports,
        requested: Optional[dict[str, dict[str, Any]]] = None,
    ) -> DiscoveryJob:
        return runner.start(
            plan_methods(requested or {}, methods=methods, configured=CONFIGURED),
            DiscoveryContext(methods, controller_settings_classes(), CONFIGURED, {}, reports),
        )

    def test_fastest_first_and_devices_reported_at_once(self, reports: DiscoveryReports) -> None:
        """Methods run by their estimates; a device is in the report before its method ends."""
        methods = job_methods(slow=30.0, fast=2.0)
        order: list[str] = []
        in_report_while_running: list[bool] = []

        def slow(run: DiscoveryRun) -> DiscoveryResult:
            order.append("slow")
            run.progress("address scan", 3, 4)
            run.found(FoundDevice("fake:slow", "SMA", serial="1", proposals=(meter("1900123456"),)))
            in_report_while_running.append(reports.load("fake:slow") is not None)
            return DiscoveryResult(notes=("slow note",))

        def fast(run: DiscoveryRun) -> DiscoveryResult:
            order.append("fast")
            return DiscoveryResult(devices=(FoundDevice("fake:fast", "SMA", serial="2"),))

        JobMethod.behaviour.update({"fake:slow": slow, "fake:fast": fast})
        runner = DiscoveryJobRunner()

        started = self.start(runner, methods, reports)

        assert [m.method_id for m in started.methods] == ["fake:fast", "fake:slow"]
        assert started.estimate_s == 32.0
        assert runner.join(5)
        job = runner.job()
        assert job is not None
        assert (order, in_report_while_running) == (["fast", "slow"], [True])
        assert (job.status, job.remaining_s, job.found) == ("finished", 0.0, 2)
        assert [(m.status, m.found, m.phase, m.notes) for m in job.methods] == [
            ("done", 1, None, ()),
            ("done", 1, None, ("slow note",)),
        ]
        report = reports.load("fake:slow")
        assert report is not None
        assert report.notes == ("slow note",)
        assert report.devices[0].proposals[0].settings["serial"] == 1900123456  # checked
        with pytest.raises(InvalidHints) as raised:
            plan_methods({"fake:fast": {"duration_s": 0}}, methods=methods, configured=CONFIGURED)
        assert raised.value.method_id == "fake:fast"

    def test_one_job_at_a_time_and_cancel(self, reports: DiscoveryReports) -> None:
        """A second start is refused; a cancelled job keeps what it found, later methods wait."""
        methods = job_methods(first=1.0, second=5.0)
        running, released = threading.Event(), threading.Event()
        cancelled_seen: list[tuple[bool, bool]] = []

        def first(run: DiscoveryRun) -> DiscoveryResult:
            run.found(FoundDevice("fake:first", "SMA", serial="1"))
            running.set()
            released.wait(5)
            cancelled_seen.append((run.cancelled, run.cancel_event.is_set()))  # also ends pauses
            return DiscoveryResult()

        JobMethod.behaviour.update(
            {"fake:first": first, "fake:second": lambda run: DiscoveryResult()}
        )
        runner = DiscoveryJobRunner()
        assert runner.cancel() is None  # nothing to cancel

        self.start(runner, methods, reports)
        assert running.wait(5)
        with pytest.raises(DiscoveryBusy):
            self.start(runner, methods, reports)
        cancelling = runner.cancel()
        released.set()

        assert cancelling is not None and cancelling.status == "cancelling"
        assert runner.join(5)
        job = runner.job()
        assert job is not None
        assert cancelled_seen == [(True, True)]
        assert job.status == "cancelled"
        assert [(m.status, m.found) for m in job.methods] == [("cancelled", 1), ("cancelled", 0)]
        report = reports.load("fake:first")
        assert report is not None and len(report.devices) == 1
        assert runner.cancel() is None
        self.start(runner, methods, reports)  # the next job may start
        assert runner.join(5)

    @pytest.mark.parametrize(
        ("error", "status", "finds"),
        [
            (OSError("Address already in use"), "unavailable", False),
            (ValueError("bug"), "failed", False),
            (ValueError("bug"), "failed", True),  # after it reported a device
        ],
    )
    def test_a_method_that_cannot_run_does_not_stop_the_job(
        self, reports: DiscoveryReports, error: Exception, status: str, finds: bool
    ) -> None:
        def broken(run: DiscoveryRun) -> DiscoveryResult:
            if finds:
                run.found(FoundDevice("fake:broken", "SMA", serial="1"))
            raise error

        methods = job_methods(broken=1.0, fine=2.0)
        JobMethod.behaviour.update(
            {"fake:broken": broken, "fake:fine": lambda run: DiscoveryResult()}
        )
        runner = DiscoveryJobRunner()

        self.start(runner, methods, reports)

        assert runner.join(5)
        job = runner.job()
        assert job is not None
        assert job.status == "finished"
        assert [(m.status, m.error) for m in job.methods] == [
            (status, str(error) if status == "unavailable" else f"ValueError: {error}"),
            ("done", None),
        ]
        report = reports.load("fake:broken")
        if not finds:
            assert report is None  # no search ran: no report
        else:  # the device stays, the report says why the search stopped
            assert report is not None and len(report.devices) == 1
            assert report.notes == ("The search stopped: ValueError: bug",)

    def test_the_time_limit_cancels_the_job(self, reports: DiscoveryReports) -> None:
        """After max_job_s the running method is told to stop; the job ends cancelled."""
        clock = [0.0]

        def long(run: DiscoveryRun) -> DiscoveryResult:
            assert not run.cancelled
            clock[0] = 100.0  # the method ran past the limit
            assert run.cancelled
            return DiscoveryResult()

        methods = job_methods(long=1.0, later=2.0)
        JobMethod.behaviour.update({"fake:long": long, "fake:later": lambda run: DiscoveryResult()})
        runner = DiscoveryJobRunner(clock=lambda: clock[0], max_job_s=60.0)

        self.start(runner, methods, reports)

        assert runner.join(5)
        job = runner.job()
        assert job is not None
        assert job.status == "cancelled"
        assert [(m.status, m.notes) for m in job.methods] == [
            ("cancelled", ("Time limit of the discovery job reached.",)),
            ("cancelled", ()),
        ]
