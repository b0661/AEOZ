"""Tests for the settings and the deadline of the periodic full charge of a battery."""

import dataclasses
from typing import Any

import numpy as np
import pytest

from aeoz.core.pydantic import ValidationError
from aeoz.devices.profile.batteryprofile import BatteryProfileSettings
from aeoz.devices.profile.batteryprofileruntime import BatteryProfile
from aeoz.devices.profile.profilestore import get_profile_store
from aeoz.devices.settings.batteryresolution import (
    BatteryFullCharge,
    resolve_full_charge,
)
from aeoz.devices.settings.batterysettings import (
    BatteriesCommonSettings,
    BatteryProfileAdjustment,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparefullcharge import (
    FULL_CHARGE_MIN_LEAD_HOURS,
    completion_counter_deadline,
    enforced_full_charge_deadline,
    full_charge_deadline,
    full_charge_held_since,
    full_charge_hold_start,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime, to_duration

# A fixed zone: the deadlines count elapsed time across the DST change in October.
NOW = to_datetime("2026-11-20T12:00:00", in_timezone="Europe/Berlin")


def _daily(days: int, value: float, now: DateTime = NOW) -> list[tuple[DateTime, Any]]:
    """One SoC sample per day for the last ``days`` days, oldest first."""
    return [(now.subtract(days=day), value) for day in range(days, 0, -1)]


def _profile(**changes: Any) -> BatteryProfile:
    """The generic LFP profile with changed fields."""
    return dataclasses.replace(
        get_profile_store().get(BatteryProfileSettings, "generic-lfp"), **changes
    )


class TestFullCharge:
    """Tests of the full charge deadline rules."""

    def test_deadline_counts_from_last_full_charge(self) -> None:
        samples = _daily(21, 0.4) + [(NOW.subtract(days=3), 0.995)]
        assert full_charge_deadline(samples, NOW, 21, 99) == NOW.subtract(days=3).add(days=21)

    def test_deadline_uses_the_latest_of_several_full_charges(self) -> None:
        samples = [(NOW.subtract(days=10), 1.0), (NOW.subtract(days=4), 1.0)] + _daily(21, 0.4)
        assert full_charge_deadline(samples, NOW, 21, 99) == NOW.subtract(days=4).add(days=21)

    def test_detect_threshold_decides_what_counts_as_full(self) -> None:
        samples = _daily(21, 0.4) + [(NOW.subtract(days=2), 0.98)]
        # 98 % is not full with the default threshold: the whole window is history
        # without a full charge, so the interval counts from the oldest sample.
        assert full_charge_deadline(samples, NOW, 21, 99) == NOW
        assert full_charge_deadline(samples, NOW, 21, 98) == NOW.subtract(days=2).add(days=21)

    def test_overdue_deadline_stays_in_the_past(self) -> None:
        """The real deadline decides whether a full charge is due."""
        samples = [(NOW.subtract(days=30), 1.0)] + _daily(29, 0.4)
        # The interval is elapsed time: 21 x 24 h, across the DST change in October.
        expected = NOW.subtract(days=30) + to_duration("21 days")
        assert full_charge_deadline(samples, NOW, 21, 99) == expected
        assert expected.timestamp() < NOW.timestamp()

    def test_enforced_deadline_leaves_lead_time(self) -> None:
        lead = NOW.add(hours=FULL_CHARGE_MIN_LEAD_HOURS)
        assert enforced_full_charge_deadline(NOW.subtract(days=9), NOW) == lead
        assert enforced_full_charge_deadline(NOW.add(hours=5), NOW) == lead
        assert enforced_full_charge_deadline(NOW.add(days=3), NOW) == NOW.add(days=3)

    def test_short_history_without_full_charge_counts_from_oldest_sample(self) -> None:
        """A fresh installation is not forced into a full charge on day one."""
        samples = _daily(3, 0.4)
        assert full_charge_deadline(samples, NOW, 21, 99) == NOW.subtract(days=3).add(days=21)

    @pytest.mark.parametrize("value", [None, np.nan, np.inf, "1.0"])
    def test_invalid_and_future_samples_are_ignored(self, value: Any) -> None:
        samples = [(NOW.subtract(days=2), value), (NOW.add(minutes=5), 1.0)] + _daily(5, 0.4)
        assert full_charge_deadline(samples, NOW, 21, 99) == NOW.subtract(days=5).add(days=21)

    def test_no_history_gives_no_deadline(self) -> None:
        assert full_charge_deadline([], NOW, 21, 99) is None
        assert full_charge_deadline([(NOW.subtract(days=1), None)], NOW, 21, 99) is None

    def test_fractional_interval(self) -> None:
        samples = [(NOW.subtract(days=1), 1.0)]
        assert full_charge_deadline(samples, NOW, 2.5, 99) == NOW.subtract(days=1).add(hours=60)

    def test_settings_defaults_disable_the_feature(self, config_eos):
        settings = BatteriesCommonSettings(device_id="battery1")
        assert settings.profile_adjustment.full_charge_interval_days is None
        assert settings.profile_adjustment.full_charge_detect_percentage is None
        assert settings.full_charge_soc_percentage == 100
        assert settings.full_charge_allow_grid is False
        # The default profile sets no interval.
        assert settings.effective_full_charge_interval_days is None
        assert settings.effective_full_charge_detect_percentage == 99

    def test_profile_adjustment_sets_the_full_charge(self, config_eos):
        settings = BatteriesCommonSettings(
            device_id="battery1",
            profile_adjustment=BatteryProfileAdjustment(
                full_charge_interval_days=21, full_charge_detect_percentage=98
            ),
        )
        assert settings.effective_full_charge_interval_days == 21
        assert settings.effective_full_charge_detect_percentage == 98

    @pytest.mark.parametrize(
        "extra",
        [
            {"profile_adjustment": {"full_charge_interval_days": 0}},
            {"profile_adjustment": {"full_charge_interval_days": -1}},
            {"profile_adjustment": {"full_charge_detect_percentage": 0}},
            {"profile_adjustment": {"full_charge_detect_percentage": 101}},
            {"full_charge_soc_percentage": 0},
            {"full_charge_soc_percentage": 101},
            {
                "full_charge_soc_percentage": 95,
                "profile_adjustment": {"full_charge_detect_percentage": 99},
            },
        ],
    )
    def test_invalid_settings_are_rejected(self, extra):
        with pytest.raises(ValidationError):
            BatteriesCommonSettings(device_id="battery1", **extra)

    def test_resolve_full_charge_from_profile(self, config_eos):
        settings = BatteriesCommonSettings(device_id="battery1")
        profile = _profile(full_charge_interval_days=14.0, full_charge_detect_percentage=97)
        assert resolve_full_charge(settings, profile) == BatteryFullCharge(
            interval_days=14.0, soc_percentage=100, detect_percentage=97
        )

    def test_resolve_full_charge_adjustment_wins_over_profile(self, config_eos):
        settings = BatteriesCommonSettings(
            device_id="battery1",
            profile_adjustment=BatteryProfileAdjustment(
                full_charge_interval_days=30, full_charge_detect_percentage=98
            ),
        )
        profile = _profile(full_charge_interval_days=14.0, full_charge_detect_percentage=97)
        assert resolve_full_charge(settings, profile) == BatteryFullCharge(
            interval_days=30, soc_percentage=100, detect_percentage=98
        )

    def test_resolve_full_charge_without_profile_uses_adjustment_and_defaults(self, ):
        settings = BatteriesCommonSettings(
            device_id="battery1",
            profile_adjustment=BatteryProfileAdjustment(full_charge_interval_days=21),
        )
        assert resolve_full_charge(settings, None) == BatteryFullCharge(
            interval_days=21, soc_percentage=100, detect_percentage=99
        )

    def test_resolve_full_charge_caps_target_and_threshold(self, config_eos):
        """The target stays within the technical bounds, the threshold below the target."""
        settings = BatteriesCommonSettings(device_id="battery1")
        profile = _profile(full_charge_interval_days=21.0, technical_max_soc_percent=95.5)
        assert resolve_full_charge(settings, profile) == BatteryFullCharge(
            interval_days=21.0, soc_percentage=95, detect_percentage=95
        )

    @pytest.mark.parametrize(
        ("counter", "reference_days_ago"),
        [
            ([0, 0, 1, 1, 1], 3),  # last increase
            ([0, 1, 1, 2, 2], 2),  # the latest of several increases
            ([3, 3, 3, 3, 3], 5),  # no increase: oldest reading
            ([2, 3, 0, 0, 0], 4),  # a reset is no full charge
            ([np.nan, 1, None, 1, 1], 4),  # invalid readings are ignored
            ([0, True, 1, 1, 1], 3),  # a boolean is no counter reading
        ],
    )
    def test_completion_counter_deadline(
        self, counter: list[Any], reference_days_ago: int
    ) -> None:
        samples = [(NOW.subtract(days=5 - index), value) for index, value in enumerate(counter)]
        samples.append((NOW.add(hours=1), 99))  # in the future
        deadline = completion_counter_deadline(samples, now=NOW, interval_days=21)
        assert deadline == NOW.subtract(days=reference_days_ago).add(days=21)
        assert completion_counter_deadline([], now=NOW, interval_days=21) is None

    @pytest.mark.parametrize(
        ("soc", "start_hours_ago"),
        [
            ([0.5, 0.99, 1.0, 0.99], 3),  # full since the second sample
            ([0.99, 0.5, 1.0, 1.0], 2),  # an interruption restarts the hold
            ([1.0, 1.0, 1.0, 0.5], None),  # not full now
        ],
    )
    def test_full_charge_hold_start(self, soc: list[float], start_hours_ago: Any) -> None:
        samples = [(NOW.subtract(hours=4 - index), value) for index, value in enumerate(soc)]
        start = full_charge_hold_start(samples, now=NOW, detect_percentage=99)
        expected = None if start_hours_ago is None else NOW.subtract(hours=start_hours_ago)
        assert start == expected

    @pytest.mark.parametrize(
        ("soc", "held_hours"),
        [
            ([], None),  # no sample: the safety limit cannot be checked
            ([0.5, 0.99, 1.0, 0.99], 3),  # full since the second sample
            ([1.0, 1.0, 1.0, 1.0], 5),  # full at every sample: may have been full before
            ([0.99, 0.5, 0.4, 0.5], 1),  # the latest sample is not full: full after it
        ],
    )
    def test_full_charge_held_since(self, soc: list[float], held_hours: Any) -> None:
        """Hourly samples from 4 h ago up to 1 h ago, the window starts 5 h ago."""
        samples = [(NOW.subtract(hours=4 - index), value) for index, value in enumerate(soc)]
        samples.append((NOW.subtract(hours=6), 0.4))  # before the window
        since = full_charge_held_since(
            samples, now=NOW, detect_percentage=99, window_start=NOW.subtract(hours=5)
        )
        assert since == (None if held_hours is None else NOW.subtract(hours=held_hours))
