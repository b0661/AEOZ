"""An inverter whose profile allows no power (e.g. because it is too hot) is planned with 0 W.

OHMRAKEL42 plans such an inverter with 0 W; the simulation, the objective, the search and the
energy management work with it, also if no inverter has any power. The shared resolution keeps
the parameters at the reference temperature for the other optimizers.
"""

from dataclasses import replace
from typing import Any

import numpy as np
import pytest
from test_ohmrakel42ems import ems_world  # noqa: F401  (registers the fixture)
from test_ohmrakel42ems import (
    SIMPLE_DEVICES,
    SIMPLE_SOC,
    START,
    configure,
    native,
    request_for,
    run,
)
from test_ohmrakel42invariants import battery, make_problem, random_plan, vehicle
from test_requestfixtures import (  # noqa: F401  (registers the fixture)
    fake_measurement_fixture,
)

from aeoz.config.config import ConfigEOS
from aeoz.core.emplan import FRBCInstruction
from aeoz.core.ems import EnergyManagement
from aeoz.devices.settings.inverterresolution import InverterOperatingPoint
from aeoz.devices.settings.invertersettings import (
    InverterCommonSettings,
    InverterProfileAdjustment,
)
from aeoz.optimization.ohmrakel42.devices.ohmrakel42inverter import InverterParams
from aeoz.optimization.ohmrakel42.ohmrakel42convert import battery_operation
from aeoz.optimization.ohmrakel42.ohmrakel42objective import (
    Objective,
    ObjectiveSettings,
    VehicleTarget,
)
from aeoz.optimization.ohmrakel42.ohmrakel42problem import Plan, PlanningProblem
from aeoz.optimization.ohmrakel42.ohmrakel42search import DeviceSearch
from aeoz.optimization.ohmrakel42.ohmrakel42searchchecks import check_plan, repair_plan
from aeoz.optimization.ohmrakel42.ohmrakel42searchspace import SearchSettings
from aeoz.optimization.ohmrakel42.ohmrakel42simulate import simulate, simulate_batch
from aeoz.optimization.ohmrakel42.ohmrakel42warmstart import shift_plan

CURVE = ((0.0, 0.85), (0.5, 0.96), (1.0, 0.95))

# The ambient temperature at which the generic inverter profile allows no power.
HOT = InverterOperatingPoint(temperature_degC=70.0)


def site(powers: tuple[float, ...], batteries: int = 1, curve: bool = True) -> PlanningProblem:
    """The first inverters have a battery each, the others only PV; the first one has curves."""
    inverters = tuple(
        InverterParams(
            max_power_w=power,
            battery_index=index if index < batteries else None,
            dc_to_ac_efficiency=0.95,
            ac_to_dc_efficiency=0.94,
            dc_to_ac_efficiency_curve=CURVE if curve and index == 0 else None,
            ac_to_dc_efficiency_curve=CURVE if curve and index == 0 else None,
            max_ac_charge_power_w=min(power, 3500.0),
        )
        for index, power in enumerate(powers)
    )
    problem = make_problem(
        tuple(battery(soc=50.0 + 20.0 * index) for index in range(batteries)),
        (vehicle(20.0),),
        inverters=inverters,
        first_slot_fraction=0.6,
    )
    return replace(
        problem,
        pv_wh=problem.pv_wh[32:48],
        load_wh=problem.load_wh[32:48],
        import_price_per_wh=problem.import_price_per_wh[32:48],
        feed_in_tariff_per_wh=problem.feed_in_tariff_per_wh[32:48],
    )


# The power of each inverter, the number of batteries and whether the first one has curves.
SITES: list[tuple[tuple[float, ...], int, bool]] = [
    ((0.0,), 1, False),
    ((0.0,), 1, True),
    ((0.0,), 0, True),
    ((0.0, 0.0), 2, True),
    ((0.0, 3000.0), 1, True),
    ((3000.0, 0.0), 1, True),
    ((0.0, 3000.0), 2, True),
    ((3000.0, 0.0), 2, True),
    ((0.0, 0.0, 0.0), 2, True),
    ((0.0, 0.0, 3000.0), 2, True),
]


class TestInverterResolution:
    """The shared resolution of an inverter derated to zero power."""

    def test_the_other_optimizers_keep_the_parameters_at_the_reference_temperature(self) -> None:
        settings = InverterCommonSettings(
            device_id="inv1", profile_adjustment=InverterProfileAdjustment(nominal_power_w=8000)
        )
        parameters = settings.resolve_operating_parameters_or_defaults(HOT, report=False)
        reference = settings.resolve_operating_parameters_or_defaults(report=False)
        assert parameters.max_power_w == reference.max_power_w > 0.0

    def test_ohmrakel42_gets_zero_power(self) -> None:
        settings = InverterCommonSettings(
            device_id="inv1", profile_adjustment=InverterProfileAdjustment(nominal_power_w=8000)
        )
        parameters = settings.resolve_operating_parameters_or_defaults(
            HOT, report=False, allow_zero_power=True
        )
        assert parameters.max_power_w == 0.0
        assert parameters.max_ac_charge_power_w == 0.0
        assert np.isfinite(parameters.dc_to_ac_efficiency)
        assert np.isfinite(parameters.ac_to_dc_efficiency)


class TestSimulate:
    """The simulation passes no AC energy through an inverter without power."""

    @pytest.mark.parametrize(("powers", "batteries", "curve"), SITES)
    @pytest.mark.parametrize("seed", range(4))
    def test_no_ac_energy_passes_an_inverter_without_power(
        self, powers: tuple[float, ...], batteries: int, curve: bool, seed: int
    ) -> None:
        problem = site(powers, batteries, curve)
        plan = random_plan(problem, seed)
        plan.vehicle_charge[:] = np.random.default_rng(seed).choice(
            [0.0, 0.5, 1.0], problem.slots
        )
        result = simulate(problem, plan)
        assert np.isfinite(result.total_balance_eur)
        assert np.max(np.abs(result.energy_balance_residual_wh)) <= 1e-9
        for inverter in problem.inverters:
            if inverter.max_power_w == 0.0 and inverter.battery_index is not None:
                index = inverter.battery_index
                assert result.battery_discharge_ac_wh[index].sum() == 0.0
                assert result.battery_grid_charge_ac_wh[index].sum() == 0.0
                assert result.discharge_raw_wh[index].sum() == 0.0
        if sum(powers) == 0.0:
            assert result.grid_export_wh.sum() == 0.0
            np.testing.assert_allclose(result.grid_import_wh, result.load_wh, rtol=0, atol=1e-9)
        # A tiny power gives the same flows, so there is no jump at zero.
        tiny = simulate(site(tuple(max(power, 1e-9) for power in powers), batteries, curve), plan)
        for name in ("grid_import_wh", "grid_export_wh", "soc_wh", "battery_pv_charge_wh"):
            np.testing.assert_allclose(
                getattr(result, name), getattr(tiny, name), rtol=0, atol=1e-4
            )
        batch = simulate_batch(problem, [plan, plan])
        np.testing.assert_allclose(batch.total_balance_eur, result.total_balance_eur, atol=1e-9)


class TestDeviceSearch:
    """The search plans an inverter without power."""

    @pytest.mark.parametrize(("powers", "batteries", "curve"), SITES)
    def test_the_search_plans_an_inverter_without_power(
        self, powers: tuple[float, ...], batteries: int, curve: bool
    ) -> None:
        """From scratch and from the last plan, with all pair moves and a refined search."""
        problem = site(powers, batteries, curve)
        pairs = ("eb", "bb") if len(problem.batteries) > 1 else ("eb",)
        settings = SearchSettings(pair_moves=pairs, refine_factor=2, random_starts=1)
        chosen = ObjectiveSettings(vehicle_targets=(VehicleTarget(25.0, 12),))
        objective = Objective(problem, chosen)
        search = DeviceSearch(problem, objective, settings=settings)
        cold = search.solve()
        start = shift_plan(problem, cold.plan, 1)
        warm = DeviceSearch(problem, objective, settings=settings).solve(start)
        for found in (cold, warm):
            assert found.violations == []
            assert check_plan(problem, found.plan, search.space, settings) == []
            assert np.isfinite(found.objective.total_eur)
            result = simulate(problem, found.plan)
            for inverter in problem.inverters:
                if inverter.max_power_w == 0.0 and inverter.battery_index is not None:
                    assert result.battery_discharge_ac_wh[inverter.battery_index].sum() == 0.0
                    assert result.battery_grid_charge_ac_wh[inverter.battery_index].sum() == 0.0
                    # The controls do not ask for it either.
                    assert not found.plan.battery_grid_charge[inverter.battery_index].any()
                    assert not found.plan.battery_export[inverter.battery_index].any()
            totals = objective.evaluate_batch([found.plan, found.plan]).total_eur
            np.testing.assert_allclose(totals, found.objective.total_eur, atol=1e-9)
        assert warm.objective.total_eur <= cold.objective.total_eur + 0.01 + 1e-9

    @pytest.mark.parametrize(
        ("powers", "batteries", "curve"),
        [site_ for site_ in SITES if 0.0 in site_[0][: site_[1]]],
    )
    def test_a_plan_from_before_the_derating_exports_nothing(
        self, powers: tuple[float, ...], batteries: int, curve: bool
    ) -> None:
        """The last plan exported, with all inverters working. Other batteries keep their export."""

        def marketed(problem: PlanningProblem) -> PlanningProblem:
            tariff = np.full(problem.slots, 1e-3)
            return replace(problem, direct_marketing=True, feed_in_tariff_per_wh=tariff)

        before = marketed(site(tuple(3000.0 for _ in powers), batteries, curve))
        last = Plan.idle(before)
        last.battery_discharge_limit[:] = 1.0
        last.battery_pv_charge[:] = 0.0
        last.battery_export[:] = 1.0
        assert check_plan(before, last) == []

        problem = marketed(site(powers, batteries, curve))
        hot = [index for index in range(batteries) if powers[index] == 0.0]
        assert {found.index for found in check_plan(problem, last)} == set(hot)
        repaired = repair_plan(problem, last)
        for index in range(batteries):
            assert set(repaired.battery_export[index]) == ({0.0} if index in hot else {1.0})
            assert set(repaired.battery_discharge_limit[index]) == {1.0}
        found = DeviceSearch(problem, Objective(problem)).solve(last)
        assert found.violations == []
        for index in hot:
            controls = zip(
                found.plan.battery_grid_charge[index],
                found.plan.battery_discharge_limit[index],
                found.plan.battery_pv_charge[index],
                found.plan.battery_export[index],
            )
            modes = {battery_operation(*map(float, row))[0].value for row in controls}
            assert not modes & {"GRID_SUPPORT_EXPORT", "FORCED_CHARGE"}, modes


class TestEnergyManagement:
    """A hot inverter in a run of the energy management."""

    @pytest.mark.asyncio
    async def test_a_hot_inverter_is_planned_and_reported(
        self,
        ems_world: EnergyManagement,  # noqa: F811
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Both runs are valid; the second one starts from the plan of the first one."""

        async def hot(self: InverterCommonSettings, target_datetime: Any = None) -> Any:
            return HOT

        monkeypatch.setattr(InverterCommonSettings, "measure_operating_point", hot)
        configure(config_eos, SIMPLE_DEVICES)
        solution = None
        for _ in range(2):
            assert await run(ems_world, START, request_for(3600, SIMPLE_SOC)) is not None
            solution = native(ems_world)
            assert solution is not None
            warnings = [w for w in solution.warnings if w.code == "inverter_no_power"]
            assert [list(w.devices) for w in warnings] == [["inv1"]]
            latest = ems_world.optimizer_run("OHMRAKEL42")
            assert latest is not None
            outcome = latest.result.outcome
            result = outcome.result
            assert result.battery_discharge_ac_wh.sum() == 0.0
            assert result.battery_grid_charge_ac_wh.sum() == 0.0
            assert result.grid_export_wh.sum() == 0.0
            # The instructions neither charge the battery from the grid nor export from it.
            assert not outcome.plan.battery_grid_charge.any()
            assert not outcome.plan.battery_export.any()
            plan = ems_world.plan()
            assert plan is not None
            modes = {
                instruction.operation_mode_id
                for instruction in plan.instructions
                if isinstance(instruction, FRBCInstruction) and instruction.resource_id == "bat1"
            }
            assert modes
            assert not any("GRID_SUPPORT" in mode or "FORCED" in mode for mode in modes), modes
        assert solution is not None and solution.warm_started
