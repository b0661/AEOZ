"""The planning request takes over every configured battery, vehicle, inverter and appliance.

Several of each are resolved at once; the inverter belongs to its battery by ``battery_id``;
the grid connection limits, the search levels per battery, the vehicle targets and the plug-in
times reach the task. The task runs through the search without a violation. Incomplete or
inconsistent configurations and forecasts are errors that name the cause.
"""

from typing import Any

import numpy as np
import pytest
from conftest import ohmrakel42_resolver, ohmrakel42_views
from test_requestfixtures import (  # noqa: F401  (registers the fixture)
    BATTERY,
    DISHWASHER,
    VEHICLE,
    ems_eos,
    fake_measurement_fixture,
    forecast_series,
    resolve_task,
)

from akkudoktoreos.config.config import ConfigEOS
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42algorithm import run_planning
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42objective import Objective
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42prepare import (
    FALLBACK_LOAD_W,
    PlanningResolver,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42problem import Plan
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42request import (
    Ohmrakel42ForecastsRequest,
    Ohmrakel42Request,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42search import DeviceSearch
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42searchchecks import check_plan
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42simulate import simulate
from akkudoktoreos.utils.datetimeutil import to_datetime

MANY_DEVICES: dict[str, Any] = {
    "batteries": {
        "bat1": {
            **BATTERY,
            "discharge_rates": [0.5, 1.0],
            "adapter_supports_discharge_limit": True,
            "grid_export_rates": [],
            "pv_charge_switchable": True,
            "levelized_cost_of_storage_amt_kwh": 0.02,
        },
        "bat2": {
            "profile_adjustment": {"nominal_capacity_wh": 5000, "max_charge_power_w": 3000},
            "charge_rates": [0.0, 0.5, 1.0],
            "discharge_rates": [],
            "levelized_cost_of_storage_amt_kwh": 0.05,
        },
    },
    "electric_vehicles": {
        "ev1": {**VEHICLE, "min_soc_max_duration_h": 6.0},
        "ev2": {
            "profile_adjustment": {"nominal_capacity_wh": 40000, "max_charge_power_w": 11000},
            "charge_rates": [0.0, 0.5, 1.0],
            "min_soc_percentage": 60,
        },
    },
    "inverters": {
        "inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}},
        "inv2": {"battery_id": "bat2", "profile_adjustment": {"nominal_power_w": 5000}},
        "inv3": {"profile_adjustment": {"nominal_power_w": 3000}},
    },
    "home_appliances": {
        "dishwasher": DISHWASHER,
        "washer": {"consumption_wh": 900, "duration_h": 1},
    },
    "grid_connection": {
        "import_limit_w": 9000,
        "export_limit_w": 6000,
        "import_limit_penalty_eur_per_kwh": 20.0,
    },
}
SOC = {"bat1": 40, "bat2": 70, "ev1": 20, "ev2": 30}


def configuration_fallback(name: str) -> Any:
    """Return ``(devices, soc, expected device ids, logged message)`` of a broken configuration.

    The expected device ids are ``(batteries, inverters, appliances)``.
    """
    devices = {k: dict(v) for k, v in MANY_DEVICES.items()}
    all_inverters = ("inv1", "inv2", "inv3")
    appliances = ("dishwasher", "washer")
    if name == "unknown_battery":
        devices["inverters"] = {
            **devices["inverters"],
            "inv1": {"battery_id": "nobattery", "profile_adjustment": {"nominal_power_w": 8000}},
        }
        # inv1 runs without battery; bat1 has no inverter then and is left out.
        return devices, SOC, (("bat2",), all_inverters, appliances), "refers to battery 'nobattery'"
    if name == "battery_without_inverter":
        devices["inverters"] = {"inv1": devices["inverters"]["inv1"]}
        return devices, SOC, (("bat1",), ("inv1",), appliances), "Battery bat2 has no inverter"
    if name == "two_inverters_one_battery":
        devices["inverters"] = {
            **devices["inverters"],
            "inv4": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 2000}},
        }
        expected = (("bat1", "bat2"), (*all_inverters, "inv4"), appliances)
        return devices, SOC, expected, "more than one inverter"
    if name == "no_inverter":
        devices["batteries"] = {}
        devices["electric_vehicles"] = {}
        devices["inverters"] = {}
        return devices, {}, ((), (), appliances), "No inverter"
    if name == "soc_for_unknown_device":
        return devices, {**SOC, "ghost": 50}, (("bat1", "bat2"), all_inverters, appliances), "SoC supplied for unconfigured devices"
    if name == "duplicate_ids":
        devices["home_appliances"] = {"bat1": DISHWASHER}
        return devices, SOC, (("bat1", "bat2"), all_inverters, ()), "used more than once"
    raise KeyError(name)


CHARGER_11KW = {
    **VEHICLE,
    "profile_adjustment": {"nominal_capacity_wh": 60000, "max_charge_power_w": 11000},
    "charge_rates": [0.0, 1.0],
}


def vehicle_devices(vehicle: dict[str, Any]) -> dict[str, Any]:
    """A house battery and one vehicle."""
    return {
        "batteries": {"bat1": BATTERY},
        "electric_vehicles": {"ev1": vehicle},
        "inverters": {
            "inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}}
        },
    }


class TestDeviceResolver:
    """Tests of ``DeviceResolver``."""

    @pytest.mark.asyncio
    async def test_all_batteries_vehicles_and_inverters_are_taken_over(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        task = await resolve_task(config_eos, MANY_DEVICES, SOC)
        problem = task.problem
        assert task.battery_ids == ("bat1", "bat2")
        assert task.vehicle_ids == ("ev1", "ev2")
        assert task.inverter_ids == ("inv1", "inv2", "inv3")
        assert task.appliance_ids == ("dishwasher", "washer")
        assert [b.capacity_wh for b in problem.batteries] == [8000.0, 5000.0]
        assert [b.max_charge_power_w for b in problem.batteries] == [5000.0, 3000.0]
        assert [b.initial_soc_pct for b in problem.batteries] == [40.0, 70.0]
        assert [b.lcos_per_kwh for b in problem.batteries] == [0.02, 0.05]
        assert [v.capacity_wh for v in problem.vehicles] == [60000.0, 40000.0]
        assert [v.initial_soc_pct for v in problem.vehicles] == [20.0, 30.0]
        assert all(v.is_vehicle and v.min_soc_pct == 0.0 for v in problem.vehicles)
        assert [i.battery_index for i in problem.inverters] == [0, 1, None]
        assert [i.max_power_w for i in problem.inverters] == [8000.0, 5000.0, 3000.0]
        assert len(problem.appliances) == 2
        # Targets and deadlines: 6 h from now for the first vehicle, the horizon end for the second.
        targets = task.objective.vehicle_targets
        assert [(t.target_soc_pct, t.deadline_slot) for t in targets] == [(80.0, 6), (60.0, None)]
        # The grid connection and the price of exceeding the import limit.
        assert problem.grid.import_limit_w == 9000.0 and problem.grid.export_limit_w == 6000.0
        assert task.objective.import_limit_eur_per_kwh == 20.0
        # Discharge levels and PV switching per battery.
        assert task.search.battery_discharge_levels == ((0.5, 1.0), (1.0,))
        assert task.search.battery_pv_switchable == (True, False)
        assert task.search.discharge_levels_of(0) == (0.5, 1.0)
        assert task.search.export_levels_of(0) == ()
        assert task.search.export_levels_of(1) == (0.25, 0.5, 0.75, 1.0)
        assert task.search.discharge_levels_of(1) == (1.0,)
        assert task.search.pv_switchable_of(0) and not task.search.pv_switchable_of(1)

    @pytest.mark.asyncio
    async def test_vehicle_plug_in_times_are_taken_from_the_request(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "electric_vehicles", "inverters")}
        window = [slot < 10 for slot in range(24)]
        series = forecast_series("optimize_input_1.json", 3600)
        config_eos.merge_settings_from_dict(
            {
                "prediction": {"hours": 48},
                "devices": devices,
                "optimization": {"ohmrakel42": {"horizon_hours": 24, "tail_horizon_hours": 0}},
            }
        )
        ems_eos.set_start_datetime(
            to_datetime("2026-09-16T10:00:00+02:00", in_timezone="Europe/Berlin"), 3600
        )
        task = await ohmrakel42_resolver(
            soc={"bat1": 50, "bat2": 50},
            forecasts=Ohmrakel42ForecastsRequest(**series),
            vehicle_available={"ev2": window},
        ).resolve()
        assert task.problem.vehicles[0].available is None
        assert task.problem.vehicles[1].available == tuple(window)
        # Plug-in times of the wrong length or of an unknown vehicle are ignored.
        task = await ohmrakel42_resolver(
            soc={"bat1": 50, "bat2": 50},
            forecasts=Ohmrakel42ForecastsRequest(**series),
            vehicle_available={"ev2": [True] * 5, "ghost": window},
        ).resolve()
        assert task.problem.vehicles[1].available is None
        errors = logged_errors(caplog)
        assert any("Plug-in times of ev2 need 24 values" in m for m in errors), errors
        assert any("unconfigured vehicles: ['ghost']" in m for m in errors), errors

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "name",
        [
            "unknown_battery",
            "battery_without_inverter",
            "two_inverters_one_battery",
            "no_inverter",
            "soc_for_unknown_device",
            "duplicate_ids",
        ],
    )
    async def test_a_configuration_error_leaves_the_device_out_and_is_logged(
        self, name: str, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        devices, soc, (batteries, inverters, appliances), message = configuration_fallback(name)
        task = await resolve_task(config_eos, devices, soc)
        assert (task.battery_ids, task.inverter_ids, task.appliance_ids) == (
            batteries,
            inverters,
            appliances,
        )
        assert any(
            record.levelname == "ERROR" and message in record.getMessage()
            for record in caplog.records
        ), [record.getMessage() for record in caplog.records]
        if not inverters:
            # Grid energy only: without an inverter no PV reaches the house.
            assert not task.problem.pv_wh.any() and not task.problem.tail_pv_wh.any()
        # The task plans without a violation.
        outcome = run_planning(task)
        assert outcome.plan is not None

    @pytest.mark.asyncio
    async def test_missing_or_invalid_forecast_values_get_fallbacks(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        """PV 0, the load fallback, the last known price: the run is never cancelled."""
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "inverters")}
        soc = {"bat1": 40, "bat2": 70}
        series = forecast_series("optimize_input_1.json", 3600)
        # Slot 0 of the task is 10:00; the series start at midnight.
        short = {key: values[:20] for key, values in series.items()}
        task = await resolve_task(config_eos, devices, soc, forecasts=short)
        problem = task.problem
        assert problem.slots == 24
        assert not problem.pv_wh[10:].any()
        assert problem.load_wh[10:] == pytest.approx([FALLBACK_LOAD_W] * 14)
        last_price = short["electricity_price_per_wh"][19]
        assert problem.import_price_per_wh[10:] == pytest.approx([last_price] * 14)
        with_gap = {key: list(values) for key, values in series.items()}
        with_gap["pv_forecast_wh"][14] = float("nan")
        with_gap["electricity_price_per_wh"][15] = float("inf")
        task = await resolve_task(config_eos, devices, soc, forecasts=with_gap)
        assert task.problem.pv_wh[4] == 0.0
        assert task.problem.import_price_per_wh[5] == with_gap["electricity_price_per_wh"][14]
        negative = {key: list(values) for key, values in series.items()}
        negative["total_load"][12] = -5.0
        task = await resolve_task(config_eos, devices, soc, forecasts=negative)
        assert task.problem.load_wh[2] == 0.0
        logged = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
        for name in ("PV forecast", "load forecast", "electricity price", "feed-in tariff"):
            assert any(name in message for message in logged), (name, logged)

    @pytest.mark.asyncio
    async def test_an_unknown_vehicle_soc_is_reported_like_a_battery_soc(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        devices = vehicle_devices(CHARGER_11KW)
        task = await resolve_task(config_eos, devices, {"bat1": 50})
        assert task.problem.vehicles[0].initial_soc_pct == 0.0
        assert [(w.code, w.devices) for w in task.warnings] == [("vehicle_soc_missing", ("ev1",))]
        task = await resolve_task(config_eos, devices, {"bat1": 50, "ev1": 30})
        assert task.warnings == ()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("deadline", "expected", "warned"),
        [
            ({"min_soc_deadline_datetime": "2026-09-16T10:20:00+02:00"}, 1, False),  # in slot 0
            ({"min_soc_deadline_datetime": "2026-09-16T08:00:00+02:00"}, 1, True),  # passed
            ({"min_soc_max_duration_h": 0.5}, 1, True),  # less than a slot (3600 s)
            ({"min_soc_max_duration_h": 1.5}, 1, False),
            ({"min_soc_deadline_datetime": "2026-09-16T13:00:00+02:00"}, 3, False),
            ({"min_soc_max_duration_h": 24.0}, None, False),  # at the horizon end
        ],
    )
    async def test_a_deadline_in_the_first_slot_is_judged_at_the_end_of_that_slot(
        self,
        deadline: dict[str, Any],
        expected: Any,
        warned: bool,
        config_eos: ConfigEOS,
        fake_measurement: Any,
    ) -> None:
        """The state at the start of slot 0 cannot change, so such a deadline moves to slot 1."""
        devices = {
            "batteries": {"bat1": BATTERY},
            "electric_vehicles": {"ev1": {**VEHICLE, **deadline}},
            "inverters": {
                "inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}}
            },
        }
        messages: list[str] = []

        async def resolve() -> Any:
            return await resolve_task(config_eos, devices, {"bat1": 50, "ev1": 30})

        from loguru import logger

        handler = logger.add(lambda message: messages.append(str(message)), level="WARNING")
        try:
            task = await resolve()
        finally:
            logger.remove(handler)
        target = task.objective.vehicle_targets[0]
        assert target is not None and target.deadline_slot == expected
        assert any("ev1" in m and "as early as possible" in m for m in messages) is warned
        adjusted = [w for w in task.warnings if w.code == "vehicle_deadline_adjusted"]
        assert [w.devices for w in adjusted] == ([("ev1",)] if warned else [])
        assert all("as early as possible" in w.message for w in adjusted)


class TestCheckPlan:
    """Tests of ``check_plan``."""

    @pytest.mark.asyncio
    async def test_the_task_runs_through_the_search_without_a_violation(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        task = await resolve_task(config_eos, MANY_DEVICES, SOC)
        problem = task.problem
        search = DeviceSearch(problem, Objective(problem, task.objective), task.space, task.search)
        result = search.solve()
        assert result.violations == []
        assert check_plan(problem, result.plan, task.space, task.search) == []
        assert result.objective.total_eur <= result.start_objective.total_eur
        assert np.isfinite(simulate(problem, Plan.idle(problem)).total_balance_eur)
        # Every appliance cycle that has to run is placed in one of its allowed slots.
        for index, schedule in enumerate(task.space.appliances):
            starts = [int(s) for s in result.plan.appliance_starts[index] if s >= 0]
            assert len(starts) == len(schedule.allowed_starts)
            for start, allowed in zip(starts, schedule.allowed_starts):
                assert start in allowed


class TestRunPlanning:
    """Tests of ``run_planning``."""

    @pytest.mark.asyncio
    async def test_an_unknown_soc_starts_at_zero_percent(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "inverters")}
        task = await resolve_task(config_eos, devices, {"bat1": 33.125})
        assert [b.initial_soc_pct for b in task.problem.batteries] == [33.125, 0.0]
        # A fresh measurement is used, a stale one is not.
        now = ems_eos.observation_datetime
        fake_measurement.histories["bat2-soc-factor"] = [(now.subtract(seconds=60), 0.615125)]
        task = await resolve_task(config_eos, devices, {"bat1": 33})
        assert task.problem.batteries[1].initial_soc_pct == pytest.approx(61.5125)
        fake_measurement.histories["bat2-soc-factor"] = [(now.subtract(seconds=3000), 0.61)]
        task = await resolve_task(config_eos, devices, {"bat1": 33})
        assert task.problem.batteries[1].initial_soc_pct == 0.0
        # Each fallback is reported, a supplied or measured state of charge is not.
        assert [(w.code, w.devices) for w in task.warnings] == [("battery_soc_missing", ("bat2",))]
        assert "0 %" in task.warnings[0].message
        solution = ohmrakel42_views(run_planning(task)).solution
        assert [(w.code, w.message, tuple(w.devices)) for w in solution.warnings] == [
            (w.code, w.message, w.devices) for w in task.warnings
        ]
        fake_measurement.histories["bat2-soc-factor"] = [(now.subtract(seconds=60), 0.5)]
        assert (await resolve_task(config_eos, devices, {"bat1": 33})).warnings == ()

    @pytest.mark.asyncio
    async def test_model_limits_identify_the_reference_for_control_factors(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "electric_vehicles", "inverters")}
        task = await resolve_task(config_eos, devices, {**SOC, "ev1": 47.90643})
        limits = ohmrakel42_views(run_planning(task)).solution.storage_limits

        assert set(limits) == set(task.battery_ids + task.vehicle_ids)
        assert limits["ev1"].initial_soc_percentage == 47.90643
        assert limits["ev1"].max_discharge_power_w == 0
        assert limits["ev1"].max_charge_power_w == task.problem.vehicles[0].max_charge_power_w
        assert (
            limits["bat1"].max_discharge_power_w == task.problem.batteries[0].max_discharge_power_w
        )
        assert limits["bat1"].min_soc_percentage == task.problem.batteries[0].min_soc_pct

    @pytest.mark.asyncio
    async def test_a_vehicle_with_its_deadline_in_the_first_slot_charges_at_once(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        """Minimal case of the review: 60 kWh, 30 % to 80 %, 11 kW, departure within slot 0."""
        vehicle = {
            **VEHICLE,
            "profile_adjustment": {"nominal_capacity_wh": 60000, "max_charge_power_w": 11000},
            "charge_rates": [0.0, 1.0],
            "min_soc_deadline_datetime": "2026-09-16T10:20:00+02:00",
        }
        devices = {
            "batteries": {"bat1": BATTERY},
            "electric_vehicles": {"ev1": vehicle},
            "inverters": {
                "inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}}
            },
        }
        task = await resolve_task(config_eos, devices, {"bat1": 50, "ev1": 30})
        outcome = run_planning(task)
        assert outcome.plan.vehicle_charge[0, 0] > 0.0  # it charges in slot 0 instead of not at all

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "deadline",
        [
            {"min_soc_max_duration_h": 2.0},  # 30 kWh needed, two slots of 11 kW at most
            {"min_soc_deadline_datetime": "2026-09-16T08:00:00+02:00"},  # passed
            {"min_soc_max_duration_h": 0.5},  # shorter than a slot
        ],
    )
    async def test_a_vehicle_target_out_of_reach_is_charged_as_far_as_possible_and_reported(
        self, deadline: dict[str, Any], config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        devices = vehicle_devices({**CHARGER_11KW, **deadline})
        task = await resolve_task(config_eos, devices, {"bat1": 50, "ev1": 30})
        outcome = run_planning(task)
        assert outcome.plan.vehicle_charge[0, 0] > 0.0  # it still charges, as early as it can
        target = task.objective.vehicle_targets[0]
        assert target is not None and target.deadline_slot is not None
        reached = float(outcome.result.vehicle_soc_pct[0, target.deadline_slot])
        assert reached < 80.0 - 1.0
        unreachable = [
            w
            for w in ohmrakel42_views(outcome).solution.warnings
            if w.code == "vehicle_target_unreachable"
        ]
        assert len(unreachable) == 1
        assert unreachable[0].devices == ["ev1"]
        assert f"reaches {reached:.1f} %" in unreachable[0].message
        assert f"short by {80.0 - reached:.1f} percentage points" in unreachable[0].message
        assert ohmrakel42_views(outcome).solution.objective["vehicle_target_penalty_eur"] > 0.0

    @pytest.mark.asyncio
    async def test_a_target_without_deadline_that_the_horizon_cannot_deliver_is_reported(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        slow = {
            **CHARGER_11KW,
            "profile_adjustment": {"nominal_capacity_wh": 60000, "max_charge_power_w": 500},
        }
        task = await resolve_task(config_eos, vehicle_devices(slow), {"bat1": 50, "ev1": 30})
        warnings = ohmrakel42_views(run_planning(task)).solution.warnings
        assert [w.code for w in warnings] == ["vehicle_target_unreachable"]
        assert "by the end of the horizon" in warnings[0].message

    @pytest.mark.asyncio
    async def test_a_reachable_target_gives_no_warning(
        self, config_eos: ConfigEOS, fake_measurement: Any
    ) -> None:
        for deadline in ({}, {"min_soc_max_duration_h": 6.0}):
            devices = vehicle_devices({**CHARGER_11KW, **deadline})
            task = await resolve_task(config_eos, devices, {"bat1": 50, "ev1": 30})
            assert ohmrakel42_views(run_planning(task)).solution.warnings == []
        # A target at or below the state of charge is not open at all.
        task = await resolve_task(
            config_eos,
            vehicle_devices({**CHARGER_11KW, "min_soc_percentage": 20}),
            {"bat1": 50, "ev1": 30},
        )
        assert ohmrakel42_views(run_planning(task)).solution.warnings == []


def logged_errors(caplog: Any) -> list[str]:
    """The messages logged at error level."""
    return [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]


class TestPlanningResolver:
    """The preparation never fails: invalid inputs get fallbacks and an error log (D6)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("horizon", "prediction_hours", "slots", "logged"),
        [
            (0, 12, 24, "prediction.hours 12 is shorter than the control horizon, using 24"),
            (24, None, 24, "prediction.hours None is not set or not positive, using 48"),
        ],
    )
    async def test_a_nonpositive_horizon_and_a_missing_prediction_horizon_get_defaults(
        self,
        horizon: int,
        prediction_hours: Any,
        slots: int,
        logged: str,
        config_eos: ConfigEOS,
        fake_measurement: Any,
        caplog: Any,
    ) -> None:
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "inverters")}
        task = await resolve_task(
            config_eos,
            devices,
            {"bat1": 40, "bat2": 70},
            horizon=horizon,
            extra={"prediction": {"hours": prediction_hours}},
        )
        assert task.problem.slots == slots
        errors = logged_errors(caplog)
        assert any(logged in m for m in errors), errors
        if horizon == 0:
            assert any("horizon_hours 0 is not positive, using 24" in m for m in errors), errors

    @pytest.mark.asyncio
    async def test_an_unreadable_prediction_counts_as_missing(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any, monkeypatch: Any
    ) -> None:
        """A failing update uses the stored data; a series that cannot be read gets fallbacks."""

        class BrokenPrediction:
            async def update_data(self) -> None:
                raise RuntimeError("provider down")

            def __getattr__(self, name: str) -> Any:
                raise RuntimeError(f"no {name}")

        monkeypatch.setattr(PlanningResolver, "prediction", BrokenPrediction())
        devices = {k: MANY_DEVICES[k] for k in ("batteries", "inverters")}
        task = await resolve_task(config_eos, devices, {"bat1": 40, "bat2": 70}, forecasts={})
        problem = task.problem
        assert not problem.pv_wh.any() and not problem.import_price_per_wh.any()
        assert problem.load_wh[1:] == pytest.approx([FALLBACK_LOAD_W] * 23)
        assert not problem.feed_in_tariff_per_wh.any()
        errors = logged_errors(caplog)
        assert any("Prediction update failed, using stored data: provider down" in m for m in errors)
        for key in ("pvforecast_ac_power", "loadforecast_power_w", "elecprice_marketprice_wh"):
            assert any(f"Prediction '{key}' not readable" in m for m in errors), (key, errors)
        assert any("feed-in tariff missing or invalid" in m for m in errors), errors

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("broken", "batteries", "vehicles", "inverters", "logged"),
        [
            ("bat2", ("bat1",), ("ev1", "ev2"), ("inv1", "inv2", "inv3"), "Battery bat2 cannot"),
            ("ev2", ("bat1", "bat2"), ("ev1",), ("inv1", "inv2", "inv3"), "Vehicle ev2 cannot"),
            ("inv3", ("bat1", "bat2"), ("ev1", "ev2"), ("inv1", "inv2"), "Inverter inv3 cannot"),
        ],
    )
    async def test_a_device_that_cannot_be_resolved_is_left_out(
        self,
        broken: str,
        batteries: tuple[str, ...],
        vehicles: tuple[str, ...],
        inverters: tuple[str, ...],
        logged: str,
        config_eos: ConfigEOS,
        fake_measurement: Any,
        caplog: Any,
        monkeypatch: Any,
    ) -> None:
        from akkudoktoreos.devices.settings.batterysettings import (
            BatteriesCommonSettings,
        )
        from akkudoktoreos.devices.settings.invertersettings import (
            InverterCommonSettings,
        )

        for cls in (BatteriesCommonSettings, InverterCommonSettings):
            original = cls.resolve_current_operating_parameters_or_defaults

            async def resolve(self: Any, *args: Any, _original: Any = original, **kwargs: Any) -> Any:
                if self.device_id == broken:
                    raise RuntimeError("profile file unreadable")
                return await _original(self, *args, **kwargs)

            monkeypatch.setattr(cls, "resolve_current_operating_parameters_or_defaults", resolve)
        task = await resolve_task(config_eos, MANY_DEVICES, SOC)
        assert (task.battery_ids, task.vehicle_ids, task.inverter_ids) == (
            batteries,
            vehicles,
            inverters,
        )
        if broken == "bat2":
            # inv2 refers to the battery left out: it runs without battery.
            assert task.problem.inverters[1].battery_index is None
        assert any(
            logged in m and "profile file unreadable" in m for m in logged_errors(caplog)
        ), logged_errors(caplog)

    @pytest.mark.asyncio
    async def test_devices_above_the_configured_maximum_are_left_out(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        devices = {**MANY_DEVICES, "max_home_appliances": 1}
        task = await resolve_task(config_eos, devices, SOC)
        assert task.appliance_ids == ("dishwasher",)
        assert any("max_home_appliances 1" in m for m in logged_errors(caplog))

    @pytest.mark.asyncio
    async def test_an_invalid_completed_cycle_count_counts_as_none_completed(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        moment = to_datetime("2026-09-16T08:00:00+02:00", in_timezone="Europe/Berlin")
        fake_measurement.histories["dishwasher.cycles_completed"] = [(moment, 7.5)]
        task = await resolve_task(config_eos, MANY_DEVICES, SOC)
        assert "dishwasher" in task.appliance_ids
        assert any("completed cycle count" in m for m in logged_errors(caplog))

    @pytest.mark.asyncio
    async def test_an_appliance_that_cannot_be_planned_is_left_out(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        strict = {
            **DISHWASHER,
            "deadline_datetime": "2026-09-16T10:30:00+02:00",  # a 2 h run cannot end by then
            "deadline_policy": "STRICT",
        }
        devices = {**MANY_DEVICES, "home_appliances": {"dishwasher": strict, **{
            "washer": MANY_DEVICES["home_appliances"]["washer"]}}}
        task = await resolve_task(config_eos, devices, SOC)
        assert task.appliance_ids == ("washer",)
        assert any("dishwasher" in m and "left out" in m for m in logged_errors(caplog))

    @pytest.mark.asyncio
    async def test_unknown_changed_devices_are_dropped(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        from akkudoktoreos.optimization.ohmrakel42.ohmrakel42prepare import (
            prepare_from_request,
        )

        await resolve_task(config_eos, MANY_DEVICES, SOC)  # configures, sets the run start
        series = forecast_series("optimize_input_1.json", 3600)
        request = Ohmrakel42Request(
            soc={key: float(value) for key, value in SOC.items()},
            forecasts=Ohmrakel42ForecastsRequest(**series),
            changed_devices=["ev1", "ghost"],
        )
        start = to_datetime("2026-09-16T10:00:00+02:00", in_timezone="Europe/Berlin")
        parameters = await prepare_from_request(request, start, start, None)
        assert parameters.changed_devices == ("ev1",)
        assert any("ghost" in m for m in logged_errors(caplog))
        run_planning(parameters.task, None, parameters.changed_devices)  # no error

    @pytest.mark.asyncio
    async def test_without_any_known_price_no_battery_charges_from_the_grid(
        self, config_eos: ConfigEOS, fake_measurement: Any, caplog: Any
    ) -> None:
        series = forecast_series("optimize_input_1.json", 3600)
        series["electricity_price_per_wh"] = [float("nan")] * len(series["electricity_price_per_wh"])
        task = await resolve_task(config_eos, MANY_DEVICES, SOC, forecasts=series)
        assert not task.problem.import_price_per_wh.any()
        assert all(inverter.max_ac_charge_power_w == 0.0 for inverter in task.problem.inverters)
        assert any("No electricity price known" in m for m in logged_errors(caplog))
