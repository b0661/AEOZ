"""Run OHMRAKEL42 through the energy management, its REST endpoints and the adapters."""

import time
from collections.abc import Mapping
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_ohmrakel42planningdevices import MANY_DEVICES
from test_ohmrakel42planningthermal import DEVICES as THERMAL_DEVICES
from test_ohmrakel42planningthermal import NOW as THERMAL_NOW
from test_ohmrakel42planningthermal import thermal_world_fixture  # noqa: F401
from test_ohmrakel42planningthermal import (
    THERMAL,
    stale_power,
)
from test_requestfixtures import (  # noqa: F401  (fake_measurement_fixture registers the fixture)
    BATTERY,
    DISHWASHER,
    INVERTER,
    VEHICLE,
    fake_measurement_fixture,
    forecast_series,
)

from aeoz.config.config import ConfigEOS
from aeoz.core import ems as ems_module
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.ems import (
    EnergyManagement,
    EnergyManagementStage,
)
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.optimization.ohmrakel42 import ohmrakel42api
from aeoz.optimization.ohmrakel42.ohmrakel42api import Ohmrakel42Solution
from aeoz.optimization.ohmrakel42.ohmrakel42prepare import PlanningResolver
from aeoz.optimization.ohmrakel42.ohmrakel42request import (
    Ohmrakel42ForecastsRequest,
    Ohmrakel42Request,
)
from aeoz.optimization.ohmrakel42.prepare import (
    ohmrakel42prepareforecast as forecast_module,
)
from aeoz.optimization.optimization import OptimizationAlgorithm
from aeoz.thermal.thermalmodels import ThermalPlan
from aeoz.utils.datetimeutil import to_datetime

START = to_datetime("2026-09-16T10:00:00+02:00", in_timezone="Europe/Berlin")
SIMPLE_DEVICES: dict[str, Any] = {
    "batteries": {"bat1": BATTERY},
    "electric_vehicles": {"ev1": VEHICLE},
    "inverters": {"inv1": INVERTER},
    "home_appliances": {"dishwasher": DISHWASHER},
}
SIMPLE_SOC = {"bat1": 55, "ev1": 10}
NO_PV_SWITCH = {
    key: {**value, "pv_charge_switchable": False}
    for key, value in MANY_DEVICES["batteries"].items()
}


@pytest.fixture
def ems_world(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch, fake_measurement: Any) -> Any:
    """A clean energy management without prediction or adapter input/output."""
    cls = EnergyManagement
    for name in (
        "_start_datetime",
        "_observation_datetime",
        "_last_run_datetime",
        "_plan",
        "_optimization_solution",
        "_run_log",
        "_optimization_run_log",
    ):
        monkeypatch.setattr(cls, name, None)
    monkeypatch.setattr(cls, "_optimizer_runs", {})
    monkeypatch.setattr(cls, "_stage", EnergyManagementStage.IDLE)
    monkeypatch.setattr(cls, "prediction", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(cls, "adapter", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(ems_module, "CacheEnergyManagementStore", Mock())
    return cls()


def configure(
    config: ConfigEOS,
    devices: dict[str, Any],
    *,
    interval: int = 3600,
    horizon: int = 24,
    extra: Any = None,
) -> None:
    settings: dict[str, Any] = {
        "prediction": {"hours": 48},
        "optimization": {
            "algorithm": "OHMRAKEL42",
            "ohmrakel42": {
                "horizon_hours": horizon,
                "tail_horizon_hours": 0,
                "terminal_value_mode": "FIXED",
                "interval_sec": interval,
            },
        },
        "devices": devices,
    }
    settings.update(extra or {})
    config.merge_settings_from_dict(settings)


def request_for(interval: int, soc: Mapping[str, float], **kwargs: Any) -> Ohmrakel42Request:
    series = forecast_series("optimize_input_1.json", interval)
    return Ohmrakel42Request(
        soc=dict(soc), forecasts=Ohmrakel42ForecastsRequest(**series), **kwargs
    )


async def run(ems: EnergyManagement, start: Any, request: Ohmrakel42Request) -> Optional[Any]:
    """Run the energy management with OHMRAKEL42; the result, or None for a failed run."""
    return await ems.run(
        start_datetime=start,
        mode=EnergyManagementMode.OPTIMIZATION,
        algorithm=OptimizationAlgorithm.OHMRAKEL42,
        request=request,
    )


def native(ems: EnergyManagement) -> Optional[Ohmrakel42Solution]:
    """The native solution of the latest published OHMRAKEL42 run."""
    latest = ems.optimizer_run("OHMRAKEL42")
    return None if latest is None else ohmrakel42api.solution_of(latest.result)


def thermal_plans(ems: EnergyManagement) -> list[ThermalPlan]:
    """The thermal plans of the latest published OHMRAKEL42 run."""
    latest = ems.optimizer_run("OHMRAKEL42")
    assert latest is not None
    return list(ohmrakel42api.thermal_plans(latest.parameters, latest.result))


class TestEnergyManagement:
    """Tests of ``EnergyManagement``."""

    @pytest.mark.asyncio
    async def test_two_batteries_two_vehicles_and_a_heat_pump(
        self,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        thermal_world: dict[str, Any],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        devices = {
            **MANY_DEVICES,
            "batteries": NO_PV_SWITCH,
            "heat_sources": THERMAL_DEVICES["heat_sources"],
        }
        # The next run starts only after the validity of the thermal plan has ended.
        configure(config_eos, devices, extra={**THERMAL, "ems": {"interval": 1800}})
        soc = {"bat1": 40, "bat2": 70, "ev1": 20, "ev2": 30}
        begun = time.perf_counter()
        assert await run(ems_world, THERMAL_NOW, request_for(3600, soc)) is not None
        solution = native(ems_world)
        seconds = time.perf_counter() - begun
        print(f"E2E 2 batteries, 2 vehicles, heat pump, 2 appliances: {seconds:.1f} s")
        assert isinstance(solution, Ohmrakel42Solution)
        assert solution.battery_ids == ["bat1", "bat2"] and solution.thermal_ids == ["hp1"]
        plan = ems_world.plan()
        assert plan is not None
        assert {i.resource_id for i in plan.instructions} == {
            "bat1",
            "bat2",
            "ev1",
            "ev2",
            "dishwasher",
            "washer",
        }
        thermal = thermal_plans(ems_world)
        assert len(thermal) == 1 and thermal[0].zone_id == "living"
        assert (
            "thermal plan is valid for 1800 s, but the next run starts after 1800 s" in caplog.text
        )
        # The search checks its plan against the allowed values; the solution carries no violation
        # and no penalty for the comfort band.
        assert solution.objective["comfort_penalty_eur"] == pytest.approx(0.0, abs=1e-6)
        assert solution.objective["total_eur"] <= solution.start_objective_eur + 1e-9
        frame = ems_world.optimization_solution().solution.to_dataframe()  # type: ignore[union-attr]
        assert "bat2_soc_factor" in frame.columns and "ev2_soc_factor" in frame.columns

    @pytest.mark.asyncio
    async def test_a_stale_heat_pump_measurement_does_not_stop_the_electrical_planning(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, thermal_world: dict[str, Any]
    ) -> None:
        devices = {
            **MANY_DEVICES,
            "batteries": NO_PV_SWITCH,
            "heat_sources": THERMAL_DEVICES["heat_sources"],
        }
        configure(config_eos, devices, extra=stale_power(thermal_world))
        soc = {"bat1": 40, "bat2": 70, "ev1": 20, "ev2": 30}
        assert await run(ems_world, THERMAL_NOW, request_for(3600, soc)) is not None
        solution = native(ems_world)
        assert isinstance(solution, Ohmrakel42Solution)
        assert solution.battery_ids == ["bat1", "bat2"] and solution.thermal_ids == []
        assert [(w.code, w.devices) for w in solution.warnings] == [
            ("thermal_not_planned", ["hp1"])
        ]
        assert "electric power of hp1" in solution.warnings[0].message
        plan = ems_world.plan()
        assert plan is not None
        assert {"bat1", "bat2", "ev1", "ev2"} <= {i.resource_id for i in plan.instructions}
        assert thermal_plans(ems_world) == []

    @pytest.mark.asyncio
    async def test_a_second_run_starts_from_the_first_plan(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        configure(config_eos, SIMPLE_DEVICES, interval=900)

        async def planned(start: Any) -> Ohmrakel42Solution:
            assert await run(ems_world, start, request_for(900, SIMPLE_SOC)) is not None
            solution = native(ems_world)
            assert solution is not None
            return solution

        first = await planned(START)
        assert not first.warm_started
        later = START.add(minutes=15)
        warm = await planned(later)
        assert warm.warm_started
        assert warm.objective["total_eur"] <= warm.start_objective_eur + 1e-9
        # The same run from scratch: the warm start is checked against the cold search, so it is
        # not worse (beyond the margin that keeps the plan calm) and costs about as much time.
        assert warm.statistics["winner"] in ("warm", "cold")
        EnergyManagement._optimizer_runs.pop("OHMRAKEL42")
        cold = await planned(later)
        assert not cold.warm_started and cold.statistics["winner"] == "cold"
        assert warm.statistics["seconds"] <= cold.statistics["seconds"] * 2.0 + 0.5
        assert warm.objective["total_eur"] <= cold.objective["total_eur"] + 0.01 + 1e-9
        # The plan stays consistent: the vehicle charges the same amount over the horizon.
        assert sum(warm.controls["ev1_charge"]) == pytest.approx(
            sum(cold.controls["ev1_charge"]), rel=0.5, abs=8.0
        )

    @pytest.mark.asyncio
    async def test_a_changed_device_is_planned_first_and_an_unknown_one_is_ignored(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        configure(config_eos, SIMPLE_DEVICES)

        async def planned(**kwargs: Any) -> Optional[Ohmrakel42Solution]:
            if await run(ems_world, START, request_for(3600, SIMPLE_SOC, **kwargs)) is None:
                return None
            return native(ems_world)

        first = await planned()
        event = await planned(changed_devices=["ev1"])
        assert first is not None and event is not None
        assert event.warm_started
        assert event.objective["total_eur"] <= first.objective["total_eur"] + 1e-6
        # An unknown device is ignored (logged): the run plans the known ones first.
        ignored = await planned(changed_devices=["ghost", "ev1"])
        assert ignored is not None and ignored.warm_started
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_configuration_without_inverter_still_gives_a_plan(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        """The preparation never fails: grid energy only, the battery is left out."""
        configure(config_eos, {**SIMPLE_DEVICES, "inverters": {}})
        # A penalty of another version has no effect; the run log names it.
        config_eos.merge_settings_from_dict(
            {"optimization": {"ohmrakel42": {"penalties": {"ev_soc_mis": 5}}}}
        )
        assert await run(ems_world, START, request_for(3600, SIMPLE_SOC)) is not None
        solution = native(ems_world)
        assert solution is not None and solution.battery_ids == []
        assert solution.vehicle_ids == ["ev1"] and solution.appliance_ids == ["dishwasher"]
        plan = ems_world.plan()
        assert plan is not None
        assert {i.resource_id for i in plan.instructions} == {"ev1", "dishwasher"}
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE
        # The preparation log tells why the battery and PV are missing from the plan.
        log = ems_world.optimization_run_log()
        assert log is not None and log.algorithm == "OHMRAKEL42"
        entries = [(i.severity, i.component, i.consequence) for i in log.issues]
        assert (
            "ERROR",
            "devices.inverters",
            "Planning grid energy only, without PV and batteries.",
        ) in entries
        assert ("ERROR", "devices.batteries.bat1", "Left out.") in entries
        assert ("WARNING", "optimization.ohmrakel42", "Ignored.") in entries

    @pytest.mark.asyncio
    @pytest.mark.parametrize("supports_limit, expected", [(False, 1.0), (True, 0.4)])
    async def test_the_adapters_read_the_new_solution_without_a_change(
        self,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
        supports_limit: bool,
        expected: float,
    ) -> None:
        from aeoz.adapter.homeassistant import HomeAssistantAdapter
        from aeoz.adapter.nodered import NodeREDAdapter

        battery = {
            **BATTERY,
            "adapter_supports_discharge_limit": supports_limit,
            "discharge_rates": [0.4],
        }
        configure(config_eos, {**SIMPLE_DEVICES, "batteries": {"bat1": battery}})
        assert await run(ems_world, START, request_for(3600, SIMPLE_SOC)) is not None
        plan = ems_world.plan()
        solution = ems_world.optimization_solution()
        assert plan is not None and solution is not None
        # What is active at the start of the plan.
        latest = native(ems_world)
        assert latest is not None
        limits = latest.controls["bat1_discharge_limit"]
        assert set(limits) <= {0.0, expected}
        assert expected in limits
        slot = limits.index(expected)
        moment = START.add(hours=slot, minutes=5)
        active = {i.resource_id: i for i in plan.get_active_instructions(moment)}
        assert set(active) == {"bat1", "ev1", "dishwasher"}

        ems = MagicMock()
        ems.stage.return_value = EnergyManagementStage.CONTROL_DISPATCH
        active_plan = MagicMock()
        active_plan.get_active_instructions.return_value = list(active.values())
        ems.plan.return_value = active_plan
        ems.optimization_solution.return_value = solution

        # Node-RED: operation mode and factor per resource.
        config_eos.set_nested_value("adapter/provider", ["NodeRED"])
        node = NodeREDAdapter()
        monkeypatch.setitem(node.__dict__, "ems", ems)
        with (
            patch("requests.post") as post,
        ):
            post.return_value.status_code = 200
            await node.update_data(force_enable=True)
        sent = post.call_args.kwargs["json"]
        for device in ("bat1", "ev1", "dishwasher"):
            assert f"{device}_op_mode" in sent and f"{device}_op_factor" in sent
        assert sent["bat1_op_mode"] == "SELF_CONSUMPTION"
        assert sent["bat1_op_factor"] == expected
        assert sent["dishwasher_op_mode"] in ("RUN", "OFF", "run", "off")

        # Home Assistant: a solution column and the active instruction of a device.
        config_eos.set_nested_value("adapter/provider", ["HomeAssistant"])
        config_eos.merge_settings_from_dict(
            {
                "adapter": {
                    "homeassistant": {
                        "solution_entity_ids": ["sensor.eos_bat1_soc_factor"],
                        "device_instruction_entity_ids": ["sensor.eos_bat1", "sensor.eos_ev1"],
                    }
                }
            }
        )
        assistant = HomeAssistantAdapter()
        monkeypatch.setitem(assistant.__dict__, "ems", ems)
        states: dict[str, Any] = {}
        with (
            patch.object(
                HomeAssistantAdapter,
                "set_entity_state",
                lambda self, entity, state, attributes=None: states.update(
                    {entity: (state, attributes)}
                ),
            ),
            patch("pandas.Timestamp.now", return_value=solution.solution.to_dataframe().index[3]),
        ):
            await assistant.update_data(force_enable=True)
        assert "sensor.eos_bat1_soc_factor" in states
        assert 0.0 <= float(states["sensor.eos_bat1_soc_factor"][0]) <= 1.0
        assert states["sensor.eos_bat1"] == (
            "self_consumption",
            {"operation_mode_factor": expected},
        )
        assert states["sensor.eos_ev1"][0] in {"idle", "grid_support_import"}

    @pytest.mark.asyncio
    async def test_force_enable_does_not_run_adapters_that_are_not_selected(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        """It is about prediction providers: an adapter changes settings and controls devices."""
        await ems_world.run(mode=EnergyManagementMode.PREDICTION, force_enable=True)
        assert ems_world.prediction.update_data.await_args.kwargs["force_enable"] is True
        ems_world.adapter.update_data.assert_awaited_once_with()


class TestOhmrakel42Api:
    """Tests of ``Ohmrakel42Api``."""

    RUN_PATH = "/v1/energy-management/optimization/run/OHMRAKEL42"

    @pytest.mark.asyncio
    async def test_the_run_endpoint_plans_with_runtime_values(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        """A run with runtime values is published and reproducible from its parameters."""
        from aeoz.applications.aeoz import main as aeoz_main
        from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
            parameters_from_dict,
            parameters_to_dict,
        )

        configure(config_eos, SIMPLE_DEVICES)
        client = TestClient(aeoz_main.app)
        body = {"soc": SIMPLE_SOC, "forecasts": forecast_series("optimize_input_1.json", 3600)}

        response = client.post(self.RUN_PATH, json=body)

        assert response.status_code == 200, response.text
        solution = Ohmrakel42Solution.model_validate(response.json())
        assert solution.battery_ids == ["bat1"] and not solution.warm_started
        assert solution.storage_limits["bat1"].initial_soc_percentage == SIMPLE_SOC["bat1"]
        plan = client.get("/v1/energy-management/plan").json()
        assert plan["id"] == solution.energy_management_plan_id
        latest = ems_world.optimizer_run("OHMRAKEL42")
        assert latest is not None
        stored = parameters_to_dict(latest.parameters)
        assert parameters_to_dict(parameters_from_dict(stored)) == stored

        # An event: the vehicle is planned first, starting from the last plan.
        again = client.post(self.RUN_PATH, json={**body, "changed_devices": ["ev1"]})
        assert again.status_code == 200, again.text
        assert again.json()["warm_started"]
        latest = ems_world.optimizer_run("OHMRAKEL42")
        assert latest is not None and latest.parameters.changed_devices == ("ev1",)

    @pytest.mark.asyncio
    async def test_query_parameters_and_an_invalid_body_are_problems_422(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS
    ) -> None:
        """Settings belong in the configuration; a body that does not validate is rejected."""
        from aeoz.applications.aeoz import main as aeoz_main

        configure(config_eos, SIMPLE_DEVICES)
        client = TestClient(aeoz_main.app)
        query = client.post(f"{self.RUN_PATH}?horizon_hours=6", json={})
        assert query.status_code == 422
        assert query.json()["title"] == "Invalid optimization query"
        invalid = client.post(self.RUN_PATH, json={"soc": {"bat1": 150}})
        assert invalid.status_code == 422
        assert ems_world.optimizer_run("OHMRAKEL42") is None

    @pytest.mark.asyncio
    async def test_a_failed_run_is_a_problem_503(
        self,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A run that produces no solution answers 503; the cause is in the log."""
        from aeoz.applications.aeoz import main as aeoz_main
        from aeoz.optimization.ohmrakel42.ohmrakel42optimizer import (
            Ohmrakel42Optimizer,
        )

        def broken(self: Any, parameters: Any) -> Any:
            raise RuntimeError("solver crashed")

        monkeypatch.setattr(Ohmrakel42Optimizer, "run", broken)
        configure(config_eos, SIMPLE_DEVICES)
        response = TestClient(aeoz_main.app).post(self.RUN_PATH, json={})
        assert response.status_code == 503
        assert response.json()["title"] == "OHMRAKEL42 optimization failed"

    @pytest.mark.asyncio
    async def test_the_endpoints_deliver_the_types(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aeoz.applications.aeoz import main as aeoz_main

        configure(config_eos, SIMPLE_DEVICES)
        client = TestClient(aeoz_main.app)
        notify = Mock()
        monkeypatch.setattr(ems_module, "notify_optimization_completed", notify)
        solution_path = "/v1/energy-management/optimization/solution/OHMRAKEL42"
        thermal_path = f"{solution_path}/thermal-plan"
        # Before any run there is nothing to deliver.
        assert client.get(solution_path).status_code == 404
        assert client.get(thermal_path).status_code == 404

        assert await run(ems_world, START, request_for(3600, SIMPLE_SOC)) is not None
        plan = EnergyManagementPlan.model_validate(client.get("/v1/energy-management/plan").json())
        assert plan.id.startswith("plan-ohmrakel42@")
        assert {i.resource_id for i in plan.instructions} == {"bat1", "ev1", "dishwasher"}

        solution = client.get(solution_path)
        assert solution.status_code == 200
        native_solution = Ohmrakel42Solution.model_validate(solution.json())
        assert native_solution.battery_ids == ["bat1"] and not native_solution.warm_started
        assert native_solution.id.startswith("ohmrakel42@")
        assert native_solution.energy_management_plan_id == plan.id
        assert notify.call_args.args[1]["algorithm"] == "OHMRAKEL42"

        results = client.get("/v1/energy-management/optimization/solution")
        assert results.status_code == 200
        assert results.json()["id"].startswith("optimization-ohmrakel42@")
        assert native_solution.optimization_solution_id == results.json()["id"]
        assert client.get(thermal_path).json() == []

        # A second run with an event starts from the first plan.
        again = request_for(3600, SIMPLE_SOC, changed_devices=["ev1"])
        assert await run(ems_world, START, again) is not None
        assert client.get(solution_path).json()["warm_started"]

    @pytest.mark.asyncio
    async def test_the_thermal_plan_endpoint(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, thermal_world: dict[str, Any]
    ) -> None:
        from aeoz.applications.aeoz import main as aeoz_main

        devices = {k: THERMAL_DEVICES[k] for k in THERMAL_DEVICES}
        configure(config_eos, devices, extra=THERMAL)
        assert await run(ems_world, THERMAL_NOW, request_for(3600, {"bat1": 50})) is not None
        response = TestClient(aeoz_main.app).get(
            "/v1/energy-management/optimization/solution/OHMRAKEL42/thermal-plan"
        )
        assert response.status_code == 200
        plans = response.json()
        assert len(plans) == 1 and plans[0]["zone_id"] == "living"
        assert len(plans[0]["intervals"]) == 24


class TestPredictionUpdateFailure:
    """A failing prediction provider does not stop the planning."""

    FAILURE = RuntimeError("Provider BrightSky fails on update\n502 Server Error: Bad Gateway")

    def held_predictions(
        self, monkeypatch: pytest.MonkeyPatch, *, missing: tuple[str, ...] = ()
    ) -> Mock:
        """Providers that fail on update while the prediction container still holds data."""
        series = forecast_series("optimize_input_1.json", 3600)
        by_key = {
            "pvforecast_ac_power": series["pv_forecast_wh"],
            "loadforecast_power_w": series["total_load"],
            "elecprice_marketprice_wh": series["electricity_price_per_wh"],
            "feed_in_tariff_wh": series["feed_in_tariff_per_wh"],
        }

        async def read(_prediction: Any, *, key: str, **kwargs: Any) -> Any:
            values = np.asarray(by_key[key], dtype=float)
            return np.full_like(values, np.nan) if key in missing else values

        prediction = Mock(update_data=AsyncMock(side_effect=self.FAILURE))
        monkeypatch.setattr(EnergyManagement, "prediction", prediction)
        monkeypatch.setattr(PlanningResolver, "prediction", prediction)
        monkeypatch.setattr(forecast_module, "bounded_forecast_array", read)
        return prediction

    @pytest.mark.asyncio
    async def test_the_run_plans_with_the_data_held_and_says_so(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure(config_eos, SIMPLE_DEVICES)
        prediction = self.held_predictions(monkeypatch)
        assert await run(ems_world, START, Ohmrakel42Request(soc=dict(SIMPLE_SOC))) is not None
        solution = native(ems_world)
        assert solution is not None
        failed = [w for w in solution.warnings if w.code == "prediction_update_failed"]
        assert len(failed) == 1 and "BrightSky" in failed[0].message
        assert "Bad Gateway" not in failed[0].message  # first line only, no traceback
        plan = ems_world.plan()
        assert plan is not None and {"bat1", "ev1"} <= {i.resource_id for i in plan.instructions}
        log = EnergyManagement.optimization_run_log()
        assert log is not None
        assert any(
            issue.severity == "ERROR" and "Prediction update failed" in issue.message
            for issue in log.issues
        )
        # The EMS run and the planning each try the update once.
        assert prediction.update_data.await_count == 2

    @pytest.mark.asyncio
    async def test_missing_data_in_the_control_horizon_gets_a_fallback(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Unlike the parent project, AEOZ plans with a fallback: the parameters are valid."""
        configure(config_eos, SIMPLE_DEVICES)
        self.held_predictions(monkeypatch, missing=("elecprice_marketprice_wh",))
        assert await run(ems_world, START, Ohmrakel42Request(soc=dict(SIMPLE_SOC))) is not None
        assert native(ems_world) is not None and ems_world.plan() is not None

    @pytest.mark.asyncio
    async def test_supplied_forecasts_skip_the_update(
        self, ems_world: EnergyManagement, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure(config_eos, SIMPLE_DEVICES)
        prediction = self.held_predictions(monkeypatch)
        assert await run(ems_world, START, request_for(3600, SIMPLE_SOC)) is not None
        solution = native(ems_world)
        assert solution is not None
        assert all(w.code != "prediction_update_failed" for w in solution.warnings)
        assert prediction.update_data.await_count == 1  # only the EMS run


class TestPredictionRefresh:
    """One successful update of the predictions per run of the energy management."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("first_update_fails", [False, True])
    async def test_the_run_updates_the_predictions_once(
        self,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
        first_update_fails: bool,
    ) -> None:
        """A failed update is tried once more by the planning; standalone requests update."""
        configure(config_eos, SIMPLE_DEVICES)
        series = forecast_series("optimize_input_1.json", 3600)
        by_key = {
            "pvforecast_ac_power": series["pv_forecast_wh"],
            "loadforecast_power_w": series["total_load"],
            "elecprice_marketprice_wh": series["electricity_price_per_wh"],
            "feed_in_tariff_wh": series["feed_in_tariff_per_wh"],
        }

        async def read(_prediction: Any, *, key: str, **kwargs: Any) -> Any:
            return np.asarray(by_key[key], dtype=float)

        update = AsyncMock(
            side_effect=[RuntimeError("provider unavailable"), None] if first_update_fails else None
        )
        prediction = Mock(update_data=update)
        monkeypatch.setattr(EnergyManagement, "prediction", prediction)
        monkeypatch.setattr(PlanningResolver, "prediction", prediction)
        monkeypatch.setattr(forecast_module, "bounded_forecast_array", read)

        assert await run(ems_world, START, Ohmrakel42Request(soc=dict(SIMPLE_SOC))) is not None
        assert update.await_count == (2 if first_update_fails else 1)

        # A preparation outside of the energy management updates the predictions every time.
        update.side_effect = None
        update.reset_mock()
        for _ in range(2):
            await PlanningResolver(Ohmrakel42Request(soc=dict(SIMPLE_SOC)), START, START).resolve()
        assert update.await_count == 2
