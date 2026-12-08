"""The forecast tail after the control horizon: what the report says about it.

The report names the configured tail and what shortened it: the forecast duration
(``prediction.hours``) or the forecast series that end too early.
"""

from dataclasses import replace
from typing import Any, Optional

import pytest
from test_requestfixtures import (  # noqa: F401  (registers the fixture)
    INVERTER,
    fake_measurement_fixture,
    resolve_task,
)

from aeoz.config.config import ConfigEOS
from aeoz.optimization.ohmrakel42.devices.ohmrakel42inverter import InverterParams
from aeoz.optimization.ohmrakel42.devices.ohmrakel42storage import StorageParams
from aeoz.optimization.ohmrakel42.ohmrakel42algorithm import run_planning
from aeoz.optimization.ohmrakel42.ohmrakel42parameters import PlanningTask

START = "2026-09-05T00:00:00+02:00"


def battery(power_w: float = 1000.0, efficiency: float = 1.0, lcos: float = 0.0) -> StorageParams:
    """Return a half full battery of 1 kWh."""
    return StorageParams(
        capacity_wh=1000.0,
        initial_soc_pct=50.0,
        charging_efficiency=efficiency,
        discharging_efficiency=efficiency,
        max_charge_power_w=power_w,
        max_discharge_power_w=power_w,
        lcos_per_kwh=lcos,
        charge_rates=(0.0, 0.5, 1.0),
    )


async def task_with_tail(
    config_eos: ConfigEOS,
    *,
    start: str = START,
    interval: int = 3600,
    horizon: int = 24,
    tail: int = 48,
    direct: bool = False,
    forecasts: Optional[dict[str, list[float]]] = None,
    devices: Optional[dict[str, Any]] = None,
    soc: Optional[dict[str, float]] = None,
    prediction_hours: Optional[int] = None,
) -> PlanningTask:
    """Resolve a task with the half full 1 kWh battery without losses.

    Without given forecasts the import price is 0.20 EUR/kWh and all other series are 0.
    """
    per_hour = 3600 // interval
    if forecasts is None:
        count = (horizon + tail + 24) * per_hour
        forecasts = {
            "pv_forecast_wh": [0.0] * count,
            "total_load": [0.0] * count,
            "electricity_price_per_wh": [0.0002] * count,
            "feed_in_tariff_per_wh": [0.0] * count,
        }
    task = await resolve_task(
        config_eos,
        {
            "batteries": {
                "bat1": {
                    "profile_adjustment": {"nominal_capacity_wh": 1000, "max_charge_power_w": 1000}
                }
            },
            "inverters": {"inv1": INVERTER},
            **(devices or {}),
        },
        {"bat1": 50, **(soc or {})},
        interval=interval,
        forecasts=forecasts,
        start=start,
        extra={
            "prediction": {"hours": prediction_hours or horizon + tail},
            "optimization": {
                "algorithm": "OHMRAKEL42",
                "ohmrakel42": {
                    "interval_sec": interval,
                    "horizon_hours": horizon,
                    "tail_horizon_hours": tail,
                    "terminal_value_mode": "AUTO",
                },
            },
            "feedintariff": {"direct_marketing_enabled": direct},
        },
    )
    problem = replace(
        task.problem,
        batteries=(battery(),),
        inverters=(InverterParams(max_power_w=5000.0),),
    )
    return replace(task, problem=problem)


class TestTailReport:
    """The report names the configured tail and what shortened it, without changing the plan."""

    @staticmethod
    def forecasts(prices: int = 72, tariffs: int = 72) -> dict[str, list[float]]:
        """Return hourly series of 72 h, the prices and tariffs as long as given."""
        return {
            "pv_forecast_wh": [0.0] * 72,
            "total_load": [0.0] * 72,
            "electricity_price_per_wh": [0.0002] * prices,
            "feed_in_tariff_per_wh": [0.0001] * tariffs,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("prediction_hours", "effective_h", "lookahead"), [(36, 12.0, True), (24, 0.0, False)]
    )
    async def test_the_forecast_duration_shortens_the_tail(
        self,
        config_eos: ConfigEOS,
        fake_measurement: Any,
        prediction_hours: int,
        effective_h: float,
        lookahead: bool,
    ) -> None:
        task = await task_with_tail(
            config_eos, forecasts=self.forecasts(), prediction_hours=prediction_hours
        )
        # The planning still uses the tail the forecast duration allows.
        assert task.grid.requested_tail_slots == effective_h
        assert task.objective.terminal_value.lookahead is lookahead
        report = run_planning(task).terminal_value
        assert report is not None
        assert (report.requested_tail_hours, report.effective_tail_hours) == (48.0, effective_h)
        assert "requested 48 h" in report.reason
        assert "limited by prediction.hours" in report.reason

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("lengths", "cause"),
        [
            ({"prices": 52}, "import price"),
            ({"tariffs": 52}, "feed-in tariff"),
            ({"prices": 52, "tariffs": 60}, "import price, feed-in tariff"),
        ],
    )
    async def test_only_the_series_that_end_too_early_are_named(
        self,
        config_eos: ConfigEOS,
        fake_measurement: Any,
        caplog: pytest.LogCaptureFixture,
        lengths: dict[str, int],
        cause: str,
    ) -> None:
        task = await task_with_tail(config_eos, forecasts=self.forecasts(**lengths))
        assert task.forecasts.tail_slots == 28
        assert f"requested 48 h, effective 28 h; limited by {cause}." in caplog.text
        report = run_planning(task).terminal_value
        assert report is not None
        assert (report.requested_tail_hours, report.effective_tail_hours) == (48.0, 28.0)
        assert f"limited by {cause}" in report.reason
