"""Causal solar response, model weather weighting and frozen-candidate selection."""

import numpy as np
import pandas as pd
import pytest

from aeoz.prediction.pvakkuadaptresponse import (
    RESPONSE_VERSION,
    fit_solar_response,
    fit_weather_response,
    pair_row,
    paired_rows,
    select_responses,
    solar_basis,
    solar_factors,
)


def test_paired_rows_reject_late_missing_and_curtailment_labels_and_deduplicate():
    time = pd.Timestamp("2026-09-01T12:00Z")
    truth = pd.DataFrame(
        dict(
            micro=[1000.0], micro_eligible=[True], micro_available=[time + pd.Timedelta(minutes=20)]
        ),
        index=[time],
    )
    row = dict(
        target_ms=int(time.timestamp() * 1000),
        issued_ms=int((time - pd.Timedelta(hours=4)).timestamp() * 1000),
        planes=dict(micro=dict(calibrated=1200.0, solar=1100.0, weather=1000.0, sky=1500.0)),
        members=dict(icon_d2=dict(micro=None)),
        response_version=1,
    )
    cutoff = pd.Timestamp("2026-09-02T00:00Z")
    paired = paired_rows([row] * 20, truth, ["micro"], cutoff, "Europe/Berlin")
    assert len(paired) == 1
    assert np.isnan(paired[0]["members"]["icon_d2"])
    assert not fit_weather_response(paired, 3, 32)["2-6h"]["fitted"]
    truth["micro_eligible"] = False
    assert paired_rows([row], truth, ["micro"], cutoff, "Europe/Berlin") == []
    truth["micro_eligible"] = True
    truth["micro_available"] = cutoff + pd.Timedelta(days=1)
    assert paired_rows([row], truth, ["micro"], cutoff, "Europe/Berlin") == []


def solar_history(scale: float) -> pd.DataFrame:
    """Shaded, cloudy history of a plant whose powers are ``scale`` times 1 W per unit."""
    index = pd.date_range("2026-09-01T06:00Z", "2026-09-10T16:00Z", freq="15min")
    index = index[(index.hour >= 6) & (index.hour < 17)]
    basis = solar_basis(index, 51.0, 7.4)
    shade = 1 - 0.35 * basis[:, 5:20].sum(axis=1)
    clouds = 0.55 + 0.4 * (np.sin(np.arange(len(index)) * 0.4) + 1) / 2
    return pd.DataFrame(
        dict(
            base=scale,
            actual=scale * clouds * shade,
            common=clouds,
            available_at=index + pd.Timedelta(minutes=20),
        ),
        index=index,
    )


def long_row(time: pd.Timestamp, version: int, power: float, sky: float) -> dict:
    return dict(
        target_ms=int(time.timestamp() * 1000),
        issued_ms=int((time - pd.Timedelta(hours=4)).timestamp() * 1000),
        planes=dict(micro=dict(calibrated=power, solar=power, weather=power, sky=sky)),
        members={},
        response_version=version,
    )


def truth_at(time: pd.Timestamp, actual: float) -> pd.DataFrame:
    return pd.DataFrame(
        dict(
            micro=[actual],
            micro_eligible=[True],
            micro_available=[time + pd.Timedelta(minutes=20)],
        ),
        index=[time],
    )


class TestPairRow:
    """Response version 2: version filter and scale-free power thresholds."""

    TIME = pd.Timestamp("2026-09-01T12:00Z")
    CUTOFF = pd.Timestamp("2026-09-02T00:00Z")

    def pair(self, row: dict, actual: float, **kwargs) -> dict | None:
        return pair_row(
            row, truth_at(self.TIME, actual), ["micro"], self.CUTOFF, "Europe/Berlin", **kwargs
        )

    def test_versions_1_and_2_pair_unless_one_is_required(self) -> None:
        assert RESPONSE_VERSION == 2
        for version in (1, 2):
            assert self.pair(long_row(self.TIME, version, 1200.0, 1500.0), 1000.0) is not None
        assert self.pair(long_row(self.TIME, 3, 1200.0, 1500.0), 1000.0) is None
        assert self.pair(long_row(self.TIME, 1, 1200.0, 1500.0), 1000.0, response_version=2) is None

    def test_a_small_plant_pairs_and_power_below_2_percent_of_clear_sky_does_not(self) -> None:
        # Version 1 dropped everything below 50 W, i.e. every hour of a 40 W plant.
        assert self.pair(long_row(self.TIME, 2, 30.0, 40.0), 25.0) is not None
        assert self.pair(long_row(self.TIME, 2, 0.5, 40.0), 0.5) is None
        assert self.pair(long_row(self.TIME, 2, 30.0, 0.0), 25.0) is None
        assert self.pair(long_row(self.TIME, 2, 30.0, 40.0), -1.0) is None

    def test_validation_never_uses_another_candidate_version(self) -> None:
        truth = pd.DataFrame(
            dict(
                micro=[100.0],
                micro_eligible=[True],
                micro_available=[self.TIME + pd.Timedelta(minutes=20)],
            ),
            index=[self.TIME],
        )
        row = dict(
            target_ms=int(self.TIME.timestamp() * 1000),
            issued_ms=int((self.TIME - pd.Timedelta(hours=4)).timestamp() * 1000),
            planes=dict(micro=dict(calibrated=120.0, solar=110.0, weather=100.0, sky=150.0)),
            members=dict(a=dict(micro=120.0)),
            response_version=1,
        )
        cutoff = self.TIME + pd.Timedelta(days=1)
        assert paired_rows([row], truth, ["micro"], cutoff, "UTC")
        assert not paired_rows([row], truth, ["micro"], cutoff, "UTC", response_version=2)
        assert paired_rows(
            [{**row, "response_version": 2}], truth, ["micro"], cutoff, "UTC", response_version=2
        )


class TestFitSolarResponse:
    """Response version 2: scale-free weights and support-day gating."""

    def test_solar_response_learns_repeatable_shape_without_learning_common_cloud_error(
        self,
    ) -> None:
        index = pd.date_range("2026-09-01T06:00Z", "2026-09-10T16:00Z", freq="15min")
        index = index[(index.hour >= 6) & (index.hour < 17)]
        basis = solar_basis(index, 51.0, 7.4)
        shade = 1 - 0.35 * basis[:, 5:20].sum(axis=1)
        clouds = 0.55 + 0.4 * (np.sin(np.arange(len(index)) * 0.4) + 1) / 2
        history = pd.DataFrame(
            dict(
                base=1000,
                actual=1000 * clouds * shade,
                common=clouds,
                available_at=index + pd.Timedelta(minutes=20),
            ),
            index=index,
        )
        cutoff = pd.Timestamp("2026-09-11T00:00Z")
        fit = fit_solar_response(history, cutoff, "Europe/Berlin", 51.0, 7.4, 5)
        assert fit["fitted"] and fit["days"] >= 5
        future = pd.date_range("2026-09-12T06:00Z", periods=40, freq="15min")
        future_basis = solar_basis(future, 51.0, 7.4)
        truth = 1 - 0.35 * future_basis[:, 5:20].sum(axis=1)
        predicted = solar_factors(future_basis, fit)
        assert np.mean(abs(predicted - truth)) < np.mean(abs(1 - truth)) * 0.6
        history["actual"] = 1000 * clouds
        neutral = fit_solar_response(history, cutoff, "Europe/Berlin", 51.0, 7.4, 5)
        assert np.allclose(solar_factors(future_basis, neutral), 1)
        history["available_at"] = cutoff + pd.Timedelta(days=1)
        assert not fit_solar_response(history, cutoff, "Europe/Berlin", 51.0, 7.4, 5)["fitted"]

    CUTOFF = pd.Timestamp("2026-09-11T00:00Z")

    def test_the_fit_does_not_depend_on_the_plant_size(self) -> None:
        large = fit_solar_response(
            solar_history(1000.0), self.CUTOFF, "Europe/Berlin", 51.0, 7.4, 5
        )
        small = fit_solar_response(solar_history(40.0), self.CUTOFF, "Europe/Berlin", 51.0, 7.4, 5)
        assert large["fitted"] and small["fitted"]
        np.testing.assert_allclose(small["coefficients"], large["coefficients"], atol=1e-9)

    def test_directions_seen_on_too_few_days_keep_the_prior(self) -> None:
        fit = fit_solar_response(solar_history(1000.0), self.CUTOFF, "Europe/Berlin", 51.0, 7.4, 5)
        support = fit["support_days"]
        assert len(support) == len(fit["coefficients"])
        assert any(days < 5 for days in support)
        assert all(
            coefficient == 0 for coefficient, days in zip(fit["coefficients"], support) if days < 5
        )

    def test_the_fit_does_not_depend_on_a_scale_of_the_history(self) -> None:
        index = pd.date_range("2026-09-01T07:00Z", "2026-09-10T16:00Z", freq="15min")
        index = index[(index.hour >= 7) & (index.hour < 16)]
        history = pd.DataFrame(
            dict(
                base=1000.0, actual=800.0, common=1.0, available_at=index + pd.Timedelta(minutes=20)
            ),
            index=index,
        )
        args = (pd.Timestamp("2026-09-11T00:00Z"), "UTC", 51.0, 7.4, 5)
        reference = fit_solar_response(history, *args)
        history[["base", "actual"]] *= 0.001
        scaled = fit_solar_response(history, *args)
        assert scaled["fitted"]
        assert scaled["coefficients"] == pytest.approx(reference["coefficients"])


class TestFitWeatherResponse:
    """Weather families, scale-free errors and regime bias in days (response version 2)."""

    @staticmethod
    def scaled_pairs(scale: float) -> list[dict]:
        return [
            dict(
                bucket="6-24h",
                day=f"2026-09-0{day}",
                actual=500.0 * scale,
                sky=1500.0 * scale,
                members=dict(icon_d2=600.0 * scale, icon_seamless=1000.0 * scale),
            )
            for day in range(1, 6)
            for _ in range(10)
        ]

    def test_the_weights_do_not_depend_on_the_plant_size(self) -> None:
        large = fit_weather_response(self.scaled_pairs(1.0), 5, 32)["6-24h"]["weights"]
        small = fit_weather_response(self.scaled_pairs(0.01), 5, 32)["6-24h"]["weights"]
        for name in large:
            assert small[name] == pytest.approx(large[name])

    def test_the_regime_factor_shrinks_to_one_by_the_prior_days(self) -> None:
        pairs = [dict(row, members=dict(icon_d2=600.0)) for row in self.scaled_pairs(1.0)]
        fitted = fit_weather_response(pairs, 5, 32)["6-24h"]
        ((name, factor),) = fitted["regimes"].items()
        assert fitted["regime_days"][name] == 5 and fitted["prior_days"] == 5
        # Five days with measured / predicted = 500 / 600, shrunk by five prior days of 1.
        assert factor == pytest.approx((5 * 500 / 600 + 5) / (5 + 5))

    def test_weather_weights_are_trained_by_horizon_on_matching_members(self) -> None:
        pairs = [
            dict(
                bucket="6-24h",
                day=f"2026-09-0{day}",
                actual=500.0,
                sky=1500.0,
                members=dict(icon_d2=600.0, icon_seamless=1000.0),
            )
            for day in range(1, 6)
            for _ in range(10)
        ]
        fitted = fit_weather_response(pairs, 5, 32)
        assert fitted["6-24h"]["fitted"]
        assert fitted["6-24h"]["weights"]["icon_d2"] > fitted["6-24h"]["weights"]["icon_seamless"]
        assert not fitted["24-48h"]["fitted"]
        assert abs(sum(fitted["6-24h"]["weights"].values()) - 1) < 1e-9

    def test_equal_members_share_one_family_weight(self) -> None:
        pairs = [
            dict(
                bucket="6-24h",
                day=f"2026-09-0{day}",
                actual=500.0,
                sky=1500.0,
                members=dict(icon_d2=600.0, icon_eu=600.0, icon_seamless=1000.0),
            )
            for day in range(1, 6)
            for _ in range(10)
        ]
        fitted = fit_weather_response(pairs, 5, 32)["6-24h"]
        assert ["icon_d2", "icon_eu"] in fitted["member_groups"]
        weights = fitted["weights"]
        assert weights["icon_d2"] == weights["icon_eu"]
        assert weights["icon_d2"] + weights["icon_eu"] > weights["icon_seamless"]
        assert abs(sum(weights.values()) - 1) < 1e-9

    @staticmethod
    def slot_pairs(scale: float = 1.0, duplicate: bool = False) -> list[dict]:
        pairs = []
        for day in range(10):
            for slot in range(12):
                members = dict(a=(900 + slot * 20) * scale, b=(1200 + slot * 10) * scale)
                if duplicate:
                    members["copy"] = members["a"]
                pairs.append(
                    dict(
                        bucket="6-24h",
                        day=str(day),
                        actual=(600 + slot * 15) * scale,
                        sky=1500 * scale,
                        members=members,
                    )
                )
        return pairs

    @pytest.mark.parametrize("scale", [0.001, 0.1, 10, 1000])
    def test_weights_and_regimes_do_not_depend_on_the_plant_size(self, scale: float) -> None:
        reference = fit_weather_response(self.slot_pairs(), 5, 32)["6-24h"]
        scaled = fit_weather_response(self.slot_pairs(scale), 5, 32)["6-24h"]
        assert scaled["weights"] == pytest.approx(reference["weights"])
        assert scaled["regimes"] == pytest.approx(reference["regimes"])

    def test_a_duplicate_member_adds_no_weight_and_the_inputs_stay_unchanged(self) -> None:
        pairs = self.slot_pairs()
        before = repr(pairs)
        fitted = fit_weather_response(pairs, 5, 32)["6-24h"]
        copied = fit_weather_response(self.slot_pairs(duplicate=True), 5, 32)["6-24h"]
        assert repr(pairs) == before
        assert copied["weights"]["a"] + copied["weights"]["copy"] == pytest.approx(
            fitted["weights"]["a"]
        )
        assert copied["weights"]["b"] == pytest.approx(fitted["weights"]["b"])
        assert copied["regimes"] == pytest.approx(fitted["regimes"])


class TestSelectResponses:
    """Response version 2: a candidate needs a positive two-standard-error day margin."""

    def test_response_validation_needs_independent_days_and_does_not_reward_frequency(self) -> None:
        pairs = [
            dict(
                bucket="6-24h",
                day=f"2026-09-0{day}",
                actual=1000.0,
                calibrated=1300.0,
                solar=1100.0,
                weather=1050.0,
            )
            for day in range(1, 5)
            for _ in range(10)
        ]
        choice = select_responses(pairs, 3, 32, 0.02)["6-24h"]
        assert choice["method"] == "weather"
        assert choice["validated"] and choice["days"] == 4
        assert select_responses(pairs[:10] * 50, 3, 32, 0.02)["6-24h"]["method"] == "calibrated"
        assert (
            select_responses(pairs, 3, 32, 0.02, ("calibrated",))["6-24h"]["method"] == "calibrated"
        )
        # A better MAE alone must not worsen energy bias.
        pairs = [
            dict(
                bucket="6-24h",
                day=f"2026-09-0{day}",
                actual=1000.0,
                calibrated=1000.0 + sign * 300,
                solar=1100.0,
                weather=1100.0,
            )
            for day in range(1, 5)
            for sign in (-1, 1)
            for _ in range(5)
        ]
        assert select_responses(pairs, 3, 32, 0.02)["6-24h"]["method"] == "calibrated"

    @staticmethod
    def pairs(weather_by_day: list[float]) -> list[dict]:
        return [
            dict(
                bucket="6-24h",
                day=f"2026-09-{day + 1:02d}",
                actual=1000.0,
                calibrated=1300.0,
                solar=1300.0,
                weather=weather,
            )
            for day, weather in enumerate(weather_by_day)
            for _ in range(10)
        ]

    def test_a_consistent_improvement_is_selected_with_its_evidence(self) -> None:
        choice = select_responses(self.pairs([1050.0] * 6), 3, 32, 0.02)["6-24h"]
        assert choice["method"] == "weather"
        assert choice["evidence"]["weather"]["recent_improvement_w"] > 0

    def test_an_erratic_improvement_is_not_selected(self) -> None:
        # Better MAE, wins 5 of 6 days and the last 3 days, energy not worse: only the
        # two-standard-error margin of the daily improvement rejects it.
        erratic = [1900.0, 1000.0, 1000.0, 1000.0, 1000.0, 1000.0]
        choice = select_responses(self.pairs(erratic), 3, 32, 0.02)["6-24h"]
        evidence = choice["evidence"]["weather"]
        assert evidence["recent_improvement_w"] > 0
        assert evidence["lower_margin_w"] < 0.02 * choice["mae_w"]["calibrated"]
        assert choice["method"] == "calibrated"

    def test_unstable_and_recently_failing_candidates_are_not_selected(self) -> None:
        # Aggregate MAE and most days improve, but one bad day makes the gain uncertain.
        pairs = [
            dict(
                bucket="6-24h",
                day=f"2026-09-{day:02d}",
                actual=1000.0,
                calibrated=1100.0,
                solar=1000.0 + (90 if day < 7 else 140),
                weather=1100.0,
            )
            for day in range(1, 8)
            for _ in range(12)
        ]
        assert select_responses(pairs, 3, 32, 0.02)["6-24h"]["method"] == "calibrated"
        # A formerly strong method must not survive a sustained recent reversal.
        for row in pairs:
            row["solar"] = 1000.0 if str(row["day"]) < "2026-09-05" else 1110.0
        assert select_responses(pairs, 3, 32, 0.02)["6-24h"]["method"] == "calibrated"


class TestSolarBasis:
    """Response version 2: the azimuth basis covers the full circle."""

    def test_the_midnight_sun_in_the_north_has_its_own_direction(self) -> None:
        # Tromso near midnight in June: sun at azimuth 344..355 degrees, a few degrees high.
        index = pd.date_range("2026-06-21T21:30Z", periods=4, freq="15min")
        azimuth_weights = solar_basis(index, 69.65, 18.96).reshape(len(index), 9, 5).sum(axis=2)
        north, north_west = azimuth_weights[:, 0], azimuth_weights[:, 8]  # 0 and 320 degrees
        assert (north > 0.4).all()
        assert (north > north_west).all()

    def test_the_basis_is_periodic_at_north_and_works_in_the_southern_hemisphere(self) -> None:
        times = pd.date_range("2026-12-21T01:00Z", periods=3, freq="min")
        basis = solar_basis(times, -33.8, 151.2)
        assert basis.shape == (3, 45)
        assert np.allclose(basis.sum(axis=1), 1)
        # Crossing north must not jump between opposite edges of an azimuth grid.
        assert np.max(np.abs(np.diff(basis, axis=0))) < 0.01
        assert basis[:, :5].sum() > basis[:, 20:25].sum()
