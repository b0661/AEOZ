"""Reported absences ("away from ... until ..."): presence provider, bands and request plumbing."""

import math
from typing import Any

import pytest

from akkudoktoreos.core.pydantic import ValidationError
from akkudoktoreos.measurement.quality import MeasurementSample, SampleQuality
from akkudoktoreos.prediction.presence import (
    PresenceAbsence,
    PresenceCommonSettings,
    PresenceEstimate,
    forecast_presence,
)
from akkudoktoreos.thermal.thermalcomfort import (
    DEFAULT_ABSENCE_MINIMUM_C,
    comfort_bands_from_presence,
    reported_absence_band,
)
from akkudoktoreos.thermal.thermalmodels import ThermalComfortBand
from akkudoktoreos.utils.datetimeutil import Duration, to_datetime

TZN = "Europe/Berlin"
KEY = "motion"
MONDAY = to_datetime("2026-07-06T00:00:00", in_timezone=TZN)
LIVE: dict[str, Any] = dict(
    absence_delay_seconds=900, allow_provisional_setback=True, absence_probability_threshold=0.4
)


def sample(ts, value):
    return MeasurementSample(
        date_time=to_datetime(ts, in_timezone="UTC"),
        key=KEY,
        value=value,
        quality=SampleQuality(status="measured"),
    )


def history(days, absent, start=MONDAY):
    out = []
    for d in range(days):
        day = start + Duration(days=d)
        for m in range(1440):
            out.append(
                sample((day + Duration(minutes=m)).timestamp(), 0.0 if absent(d, day, m) else 1.0)
            )
    return out


def office(d, day, m):
    return day.weekday() < 5 and 450 <= m < 1020


def run(samples, now, hours=48, absences=None, **cfg):
    now_utc = to_datetime(now, in_timezone="UTC")
    first = math.ceil(now_utc.timestamp() / 900) * 900
    starts = [to_datetime(first + 900 * i, in_timezone="UTC") for i in range(hours * 4)]
    return forecast_presence(
        samples,
        measurement_key=KEY,
        now=now_utc,
        starts=starts,
        timezone_name=TZN,
        settings=PresenceCommonSettings(**cfg),
        absences=absences,
    )


def until(data, now):
    limit = to_datetime(now, in_timezone="UTC")
    return [s for s in data if s.date_time <= limit]


NOW = MONDAY + Duration(days=28, hours=9, minutes=5)  # Monday 09:05 after four weeks
DATA = until(history(29, office), NOW)


def at(estimates, when):
    return next(e for e in estimates if e.date_time == to_datetime(when, in_timezone="UTC"))


# ---- 5. nothing changes without an entry --------------------------------------------------


# ---- 1. input: time zones, open end, validation ---------------------------------------------


# ---- 2. priority over the learned pattern, return comfort -------------------------------------


# ---- 4. learning: a reported absence must not distort the weekly pattern ----------------------


# ---- 3. minimum temperature -------------------------------------------------------------------
OCC = ThermalComfortBand(min_temperature_c=20.7, target_temperature_c=21.0, max_temperature_c=24.0)
UNOCC = ThermalComfortBand(
    min_temperature_c=16.0, target_temperature_c=16.3, max_temperature_c=21.5
)


def _estimates(kinds):
    t0 = to_datetime("2026-11-14T14:00:00Z", in_timezone="UTC")
    out = []
    for i, kind in enumerate(kinds):
        comfort = kind in ("comfort", "reported_return")
        out.append(
            PresenceEstimate(
                date_time=t0 + Duration(minutes=15 * i),
                probability=1.0 if comfort else 0.0,
                probability_upper=1.0 if comfort else 0.0,
                require_comfort=comfort,
                source="history" if kind == "comfort" else kind,
            )
        )
    return out


class TestPresenceCommonSettings:
    """Tests of ``PresenceCommonSettings``."""

    def test_settings_default_to_no_absences(self):
        s = PresenceCommonSettings()
        assert s.absences == [] and s.absence_return_hold_minutes == 120

    def test_absences_load_from_the_configuration_dictionary(self):
        s = PresenceCommonSettings.model_validate(
            {
                "absences": [
                    {"start": "2026-11-14T13:55:00", "end": "2026-11-15T14:00:00", "label": "Reise"}
                ]
            }
        )
        assert s.absences[0].label == "Reise"
        again = PresenceCommonSettings.model_validate(s.model_dump())
        assert [a.model_dump() for a in again.absences] == [a.model_dump() for a in s.absences]


class TestPresenceAbsence:
    """Tests of ``PresenceAbsence``."""

    def test_naive_times_use_the_installation_zone_and_offsets_are_exact(self):
        a = PresenceAbsence.model_validate(
            {"start": "2026-11-14T13:55:00", "end": "2026-11-15T14:00:00"}
        )
        start, end = a.resolve(TZN)
        assert start == to_datetime("2026-11-14T13:55:00", in_timezone=TZN).timestamp()
        assert end == to_datetime("2026-11-15T14:00:00", in_timezone=TZN).timestamp()
        b = PresenceAbsence.model_validate(
            {"start": "2026-11-14T12:55:00Z", "end": "2026-11-15T13:00:00+00:00"}
        )
        assert b.resolve("Asia/Tokyo")[0] == start  # an offset ignores the installation zone
        assert (
            PresenceAbsence.model_validate({"start": "2026-11-14T13:55:00"}).resolve(TZN)[1] is None
        )  # open end

    def test_a_naive_time_in_the_repeated_autumn_hour_is_the_first_occurrence(self):
        # 2026-10-25 02:30 Europe/Berlin happens twice; a naive entry means summer time (+02:00).
        start, _ = PresenceAbsence.model_validate({"start": "2026-10-25T02:30:00"}).resolve(TZN)
        assert start == to_datetime("2026-10-25T02:30:00+02:00").timestamp()

    def test_the_absence_store_reads_a_naive_time_the_same_way(self, tmp_path):
        from akkudoktoreos.thermal.thermalabsences import AbsenceStore

        store = AbsenceStore(tmp_path / "absences.json", TZN)
        naive = PresenceAbsence.model_validate({"start": "2026-10-25T02:30:00"}).start
        assert (
            store._aware(naive).timestamp() == to_datetime("2026-10-25T02:30:00+02:00").timestamp()
        )
        assert store.local(to_datetime("2026-07-01T10:00:00Z")) == "2026-07-01T12:00:00+02:00"

    def test_invalid_absences_are_rejected(self):
        with pytest.raises(ValidationError):
            PresenceAbsence.model_validate(
                {"start": "2026-11-15T00:00:00", "end": "2026-11-14T00:00:00"}
            )
        with pytest.raises(ValidationError):
            PresenceAbsence.model_validate(
                {
                    "start": to_datetime("2026-11-14T00:00:00Z", in_timezone="UTC"),
                    "end": "2026-11-15T00:00:00",
                }
            )
        with pytest.raises(ValidationError):
            PresenceCommonSettings(absence_return_hold_minutes=-1)


class TestForecastPresence:
    """Tests of ``forecast_presence``."""

    def test_reported_absence_beats_the_learned_pattern_and_the_return_gets_comfort(self):
        end = NOW + Duration(hours=24)
        absence = [PresenceAbsence(start=NOW - Duration(hours=1), end=end)]
        plain = run(DATA, NOW, **LIVE)
        est = run(DATA, NOW, absences=absence, **LIVE)
        # Monday 17:30 would be learned as present ...
        evening = NOW.replace(hour=18, minute=0)
        assert (
            at(plain, evening).require_comfort
            and not at(plain, evening).source == "reported_absence"
        )
        # ... but the report wins: reduction until the return
        assert (
            at(est, evening).source == "reported_absence" and not at(est, evening).require_comfort
        )
        assert at(est, evening).probability == 0.0
        # the slot with the return and the two hours after it need comfort
        ret = end.replace(minute=0, second=0, microsecond=0)
        for k in range(0, 8):
            slot = at(est, ret + Duration(minutes=15 * k))
            assert slot.require_comfort and slot.source == "reported_return"
        after = at(est, ret + Duration(hours=2, minutes=30))
        assert after.source != "reported_return"
        # the slot just before the return stays an absence slot
        assert at(est, ret - Duration(minutes=15)).source == "reported_absence"

    def test_return_slot_straddling_a_quarter_hour_is_comfortable(self):
        end = NOW + Duration(hours=10, minutes=7)  # not on the grid
        est = run(
            DATA, NOW, absences=[PresenceAbsence(start=NOW - Duration(hours=1), end=end)], **LIVE
        )
        straddle = (NOW + Duration(hours=10, minutes=0)).replace(second=0, microsecond=0)
        straddle = straddle.replace(minute=(straddle.minute // 15) * 15)
        assert at(est, straddle).source in ("reported_return", "reported_absence")
        first_after = [e for e in est if e.source == "reported_return"][0]
        assert (
            first_after.date_time
            <= to_datetime(end, in_timezone="UTC")
            < first_after.date_time + Duration(minutes=15)
        )

    def test_open_ended_absence_covers_the_whole_horizon_without_a_return(self):
        est = run(
            DATA, NOW, absences=[PresenceAbsence(start=NOW - Duration(hours=1))], hours=72, **LIVE
        )
        assert all(e.source == "reported_absence" for e in est[2:]) and not any(
            e.require_comfort for e in est[2:]
        )
        assert not any(e.source == "reported_return" for e in est)

    def test_a_future_absence_only_covers_its_own_period(self):
        start = (NOW + Duration(hours=6)).replace(minute=0)
        est = run(
            DATA,
            NOW,
            absences=[PresenceAbsence(start=start, end=start + Duration(hours=5))],
            **LIVE,
        )
        kinds = [e.source for e in est]
        assert "reported_absence" in kinds and "reported_return" in kinds
        assert kinds[0] != "reported_absence"
        assert at(est, start + Duration(minutes=15)).source == "reported_absence"
        assert at(est, start - Duration(minutes=15)).source != "reported_absence"

    def test_two_back_to_back_absences_do_not_force_comfort_in_between(self):
        a = PresenceAbsence(start=NOW - Duration(hours=1), end=NOW + Duration(hours=5))
        b = PresenceAbsence(start=NOW + Duration(hours=5), end=NOW + Duration(hours=9))
        est = run(DATA, NOW, absences=[a, b], **LIVE)
        joint = (NOW + Duration(hours=5)).replace(minute=0, second=0, microsecond=0)
        assert at(est, joint + Duration(minutes=15)).source == "reported_absence"

    def test_someone_at_home_right_now_is_not_overruled_by_a_report(self):
        present = DATA + [sample(NOW.timestamp(), 1.0)]  # replaces the 09:05 sample (last wins)
        est = run(
            present,
            NOW,
            absences=[PresenceAbsence(start=NOW - Duration(hours=1), end=NOW + Duration(hours=24))],
            **LIVE,
        )
        assert est[0].source == "sensor_present" and est[0].require_comfort
        assert est[20].source == "reported_absence"

    def test_zone_filter_and_manual_comfort_priority(self):
        a = PresenceAbsence(
            start=NOW - Duration(hours=1), end=NOW + Duration(hours=24), zone_ids=["other"]
        )
        assert a.zone_ids == ["other"]
        from akkudoktoreos.prediction.presence import PresenceCorrection

        absence = [PresenceAbsence(start=NOW - Duration(hours=1), end=NOW + Duration(hours=24))]
        corr = PresenceCorrection(
            zone_id="z",
            kind="comfort",
            issued_at=NOW - Duration(minutes=1),
            valid_until=NOW + Duration(hours=3),
        )
        now_utc = to_datetime(NOW, in_timezone="UTC")
        starts = [now_utc + Duration(minutes=15 * i) for i in range(8)]
        est = forecast_presence(
            DATA,
            measurement_key=KEY,
            now=now_utc,
            starts=starts,
            timezone_name=TZN,
            settings=PresenceCommonSettings(**LIVE),
            correction=corr,
            absences=absence,
        )
        assert all(e.source == "manual_comfort" and e.require_comfort for e in est[:6])

    def test_reported_absence_days_do_not_enter_the_learned_pattern(self):
        # Week 3 the household is away all day (including evenings), reported as an absence.
        def away_week(d, day, m):
            return office(d, day, m) or (14 <= d < 19)

        polluted = until(history(29, away_week), NOW)
        window_start = to_datetime(MONDAY + Duration(days=14), in_timezone="UTC")
        window_end = to_datetime(MONDAY + Duration(days=19), in_timezone="UTC")
        clean = [s for s in polluted if not (window_start <= s.date_time < window_end)]
        report = [PresenceAbsence(start=MONDAY + Duration(days=14), end=MONDAY + Duration(days=19))]
        a = run(clean, NOW, **LIVE)
        ignoring = run(polluted, NOW, absences=report, **LIVE)
        naive = run(polluted, NOW, **LIVE)
        assert [e.model_dump() for e in a] == [e.model_dump() for e in ignoring]
        assert [e.model_dump() for e in a] != [e.model_dump() for e in naive]  # the report mattered


class TestReportedAbsenceBand:
    """Tests of ``reported_absence_band``."""

    def test_absence_band_minimum_order_and_default(self):
        assert reported_absence_band(OCC, UNOCC, None) == UNOCC
        low = reported_absence_band(OCC, UNOCC, 12.0)
        assert low.min_temperature_c == 12.0 and low.max_temperature_c == 21.5
        none = reported_absence_band(OCC, None, None)
        assert none.min_temperature_c == DEFAULT_ABSENCE_MINIMUM_C == 14.0
        assert none.min_temperature_c < none.target_temperature_c <= none.max_temperature_c
        assert (
            reported_absence_band(OCC, None, 30.0).min_temperature_c == OCC.min_temperature_c
        )  # never above comfort

    def test_bands_use_the_absence_minimum_and_warm_up_before_the_return_even_without_zone_band(
        self,
    ):
        est = _estimates(["reported_absence"] * 8 + ["reported_return"] * 2)
        reported = reported_absence_band(OCC, None, None)
        bands = comfort_bands_from_presence(
            est, OCC, None, preheat_seconds=3600, reported_absence=reported
        )
        assert bands[0] == reported  # far from the return: protection minimum only
        assert (
            bands[5].min_temperature_c == reported.min_temperature_c
            and bands[5].target_temperature_c == OCC.target_temperature_c
        )
        assert bands[8] == OCC and bands[9] == OCC
        # learned reductions keep the occupied band when the zone has no absence band
        learned = comfort_bands_from_presence(
            _estimates(["history"] * 2), OCC, None, reported_absence=reported
        )
        assert learned == (OCC, OCC)


class TestComfortBandsFromPresence:
    """Tests of ``comfort_bands_from_presence``."""

    def test_default_arguments_keep_the_old_band_conversion(self):
        est = _estimates(["reported_absence"] * 3 + ["comfort"] * 2)
        old = comfort_bands_from_presence(est, OCC, UNOCC, preheat_seconds=900)
        same = comfort_bands_from_presence(
            est, OCC, UNOCC, preheat_seconds=900, reported_absence=None
        )
        assert old == same
        assert comfort_bands_from_presence(est, OCC, None) == tuple(OCC for _ in est)
