"""Tests for the device discovery core (aeoz.adapter.controllers.controldiscovery)."""

from collections.abc import Callable, Mapping
from typing import Any, ClassVar, Optional

import pytest

from aeoz.adapter.control import controller_settings_classes, discovery_methods
from aeoz.adapter.controllers.controlabc import ControllerBaseSettings
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryBusy,
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryResult,
    DiscoveryUnavailable,
    FoundDevice,
    InvalidHints,
    SettingsProposal,
    UnknownDiscoveryMethod,
    discovery_registry,
    run_discovery,
)
from aeoz.adapter.controllers.sma.smaenergymeter import SmaEnergyMeterSettings
from aeoz.core.pydantic import ConfigDict, Field, PydanticBaseModel, computed_field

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

    def discover(self, hints: DiscoveryHints) -> DiscoveryResult:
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

    def test_one_run_per_method(self, fake: type[FakeMethod]) -> None:
        """A second run of the method while the first runs is refused; afterwards it runs."""
        fake.action = lambda: run()
        with pytest.raises(DiscoveryBusy):
            run()
        fake.action = None
        assert run().notes == ("note",)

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


class TestDiscoveryRegistry:
    def test_checks_the_methods(self) -> None:
        """Ids are unique and proposed controller types are registered."""
        assert discovery_registry([FakeMethod], [METER]) == {"fake:protocol": FakeMethod}
        assert isinstance(discovery_methods(), dict)
        with pytest.raises(ValueError, match="twice"):
            discovery_registry([FakeMethod, FakeMethod], [METER])
        with pytest.raises(ValueError, match="unknown controller types"):
            discovery_registry([FakeMethod], [INVERTER])

        class NoDefault(FakeHints):
            host: str

        class NoDefaultMethod(FakeMethod):
            Hints: ClassVar[type[DiscoveryHints]] = NoDefault

        with pytest.raises(ValueError, match="without a default"):
            discovery_registry([NoDefaultMethod], [METER])

        class PlainMethod(FakeMethod):
            Hints = PydanticBaseModel  # type: ignore[assignment]

        with pytest.raises(ValueError, match="no DiscoveryHints"):
            discovery_registry([PlainMethod], [METER])
