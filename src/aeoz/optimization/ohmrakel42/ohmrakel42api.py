"""REST API of OHMRAKEL42 (ADR 0005, 0011): its router and public response models.

The router fetches nothing itself: the generic server fills the placeholder dependencies
``last_run()`` and ``run()`` through ``app.dependency_overrides``. The response models are built
from the optimization parameters and the result of a run: the native solution
(``Ohmrakel42Solution``) and one ``ThermalPlan`` per heat source.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any, Optional

import numpy as np
from fastapi import APIRouter, Body, Depends, Request

from aeoz.core.pydantic import ConfigDict, Field, PydanticBaseModel
from aeoz.optimization.ohmrakel42.ohmrakel42request import Ohmrakel42Request
from aeoz.optimization.optimizer import (
    OptimizerApi,
    OptimizerProblem,
    OptimizerRun,
    RunTrigger,
)
from aeoz.thermal.thermalmodels import TemperatureInterval, ThermalPlan
from aeoz.utils.datetimeutil import DateTime

if TYPE_CHECKING:
    # The run's types: importing them loads numba, which the server must not do at start.
    from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
        Ohmrakel42Parameters,
        PlanningTask,
    )
    from aeoz.optimization.ohmrakel42.ohmrakel42problem import Plan
    from aeoz.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result
    from aeoz.optimization.ohmrakel42.ohmrakel42simulate import (
        SimulationResult,
    )

PLAN_SOURCE = "EOS OHMRAKEL42 optimizer"

# Margin below the planned room temperature of a slot from which an executor heats [K].
PLAN_MARGIN_K = 0.2


# ----------------------------------------------------------------------------------------------
# Response models
# ----------------------------------------------------------------------------------------------


class Ohmrakel42StorageControlLimits(PydanticBaseModel):
    """Storage limits and reference state used to interpret the solution factors."""

    capacity_wh: float
    initial_soc_percentage: float
    min_soc_percentage: float
    max_charge_power_w: float
    max_discharge_power_w: float
    max_grid_charge_power_dc_w: float | None = None
    discharging_efficiency: float


class Ohmrakel42Warning(PydanticBaseModel):
    """A machine readable note that part of the planning was left out or degraded.

    Codes: ``thermal_not_planned`` (the heat pumps listed in ``devices`` are not planned; the
    electrical planning ran without them, ``message`` names the cause);
    ``thermal_heat_plan_failed`` (the solver could not compute the heat plan of the heat pumps
    listed in ``devices`` during the search, the heat plan of the other results was kept,
    ``message`` gives how often; or the heat plan violated the allowed values and was replaced
    by the last valid heat plan or by no heat, ``message`` names the device);
    ``thermal_protection_violated`` (the planned room temperature of the zone of the heat pump
    listed in ``devices`` falls below its protection minimum, for example during a long heating
    block; ``message`` names the zone, the first slot and the lowest temperature);
    ``vehicle_target_unreachable`` (the plan charges the vehicle as much as it can but does not
    reach its target, ``message`` gives the state reached and the shortfall);
    ``vehicle_deadline_adjusted`` (the deadline of the vehicle has passed or is shorter than a
    slot and is judged at the end of the first slot);
    ``battery_soc_missing`` and ``vehicle_soc_missing`` (neither the request nor a fresh
    measurement gave the state of charge; the device is planned as 0 %);
    ``appliance_not_planned`` and ``appliance_cycles_reduced`` (no run or not all cycles of the
    home appliance fit its windows, deadline, minimum gap and the horizon, or none of its cycle windows has an index);
    ``appliance_count_invalid`` (the reported count of completed cycles is invalid);
    ``appliance_rule_strict`` (an order that an earlier run may have served is left out);
    ``prediction_update_failed`` (a prediction provider failed on update; the plan uses the
    predictions held from earlier updates, ``message`` names the cause).
    """

    code: str = Field(json_schema_extra={"description": "Stable identifier of the kind of note."})
    message: str = Field(json_schema_extra={"description": "Cause in plain words."})
    devices: list[str] = Field(
        default_factory=list, json_schema_extra={"description": "Device ids concerned."}
    )


class Ohmrakel42TailPlanSlot(PydanticBaseModel):
    """One slot of the optimal battery path inside the tail (diagnostic, never a control).

    The fields are those of the tail plan of the former optimizer; ``hour_from_start`` counts
    from the start of the control horizon's slot 0. ``load_wh`` includes the expected load of the
    appliances and of the planned heat pumps.
    """

    slot: int
    hour_from_start: float
    action: str
    alternative_action: str = ""
    decision_margin_euro: float = 0.0
    soc_start_percentage: float
    soc_end_percentage: float
    pv_wh: float
    load_wh: float
    grid_import_wh: float
    grid_export_wh: float
    battery_charge_wh: float
    battery_discharge_wh: float
    import_price_euro_per_kwh: float
    feed_in_tariff_euro_per_kwh: float
    slot_value_euro: float
    remaining_value_euro: float
    ac_charge_factor: float
    dc_charge_allowed: int
    discharge_allowed: int
    battery_grid_export_factor: float


class Ohmrakel42TailDiagnostics(PydanticBaseModel):
    """Forecast summary of the tail."""

    slots: int = 0
    slot_hours: float = 0.0
    soc_grid_points: int = 0
    min_import_price_euro_per_kwh: float = 0.0
    max_import_price_euro_per_kwh: float = 0.0
    min_feed_in_tariff_euro_per_kwh: float = 0.0
    max_feed_in_tariff_euro_per_kwh: float = 0.0
    negative_import_price_slots: int = 0
    positive_battery_export_slots: int = 0


class Ohmrakel42TerminalValueCurve(PydanticBaseModel):
    """Value of the usable battery energy at the end of the control horizon."""

    energy_wh: list[float]
    value_euro: list[float]
    operating_value_euro: list[float]
    continuation_value_euro: list[float]
    marginal_euro_per_kwh: list[float]
    residual_energy_wh: float
    window_slots: int


class Ohmrakel42TerminalValueReport(PydanticBaseModel):
    """What the planning credited for the battery energy at the end of the control horizon.

    The names are those of ``terminal_value`` of the former optimizer, so the consumers of that
    record keep working. ``tail_plan`` is the battery path in the tail after the control
    horizon, derived from the value curve; it stays empty without a tail (``effective_tail_hours``
    is 0), and ``reason`` then says why the tail is shorter than requested.
    """

    control_horizon_hours: float
    requested_tail_hours: float
    effective_tail_hours: float
    tail_end_hour: float
    continuation_mode: str
    mode: str
    battery_energy_wh: float
    credited_euro: float
    tail_operating_euro: float = 0.0
    continuation_value_euro: float = 0.0
    curve: Optional[Ohmrakel42TerminalValueCurve] = None
    continuation_curve: Optional[Ohmrakel42TerminalValueCurve] = None
    tail_diagnostics: Optional[Ohmrakel42TailDiagnostics] = None
    tail_plan: list[Ohmrakel42TailPlanSlot] = Field(default_factory=list)
    reason: str = ""


class Ohmrakel42Solution(PydanticBaseModel):
    """The native OHMRAKEL42 solution with the plan and its figures."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(json_schema_extra={"description": "Unique ID of the solution."})
    generated_at: DateTime = Field(json_schema_extra={"description": "Time of the solution."})
    start_datetime: DateTime = Field(
        json_schema_extra={"description": "Start of slot 0 (the run time rounded to the grid)."}
    )
    observation_datetime: DateTime = Field(
        json_schema_extra={"description": "Moment of the run, within slot 0."}
    )
    interval_seconds: int = Field(json_schema_extra={"description": "Duration of a slot [s]."})
    first_slot_fraction: float = Field(
        json_schema_extra={"description": "Part of slot 0 that was still ahead of the run."}
    )
    battery_ids: list[str] = Field(default_factory=list)
    vehicle_ids: list[str] = Field(default_factory=list)
    appliance_ids: list[str] = Field(default_factory=list)
    thermal_ids: list[str] = Field(default_factory=list)
    energy_management_plan_id: str | None = None
    optimization_solution_id: str | None = None
    storage_limits: dict[str, Ohmrakel42StorageControlLimits] = Field(
        default_factory=dict,
        description="Exact model inputs for the battery and vehicle controls, by device ID.",
    )
    controls: dict[str, list[float]] = Field(
        default_factory=dict,
        json_schema_extra={
            "description": (
                "The plan: per device and control one value per slot, keyed "
                "'<device id>_<control>' (grid_charge, discharge_limit, pv_charge, export, "
                "charge, heat_w); appliance starts are slots (-1 = not run) per cycle."
            )
        },
    )
    objective: dict[str, float] = Field(
        default_factory=dict,
        json_schema_extra={"description": "The parts of the objective of the plan [EUR]."},
    )
    start_objective_eur: float = Field(
        default=0.0, json_schema_extra={"description": "Objective of the start plan [EUR]."}
    )
    statistics: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={"description": "Search effort: passes, moves, simulations, time."},
    )
    terminal_value: Optional[Ohmrakel42TerminalValueReport] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "Valuation of the battery energy at the end of the control horizon with the "
                "tail after it: curve, figures and the battery path of the tail (null without "
                "a battery)."
            )
        },
    )
    warm_started: bool = Field(
        default=False, json_schema_extra={"description": "The search started from the last plan."}
    )
    warnings: list[Ohmrakel42Warning] = Field(
        default_factory=list,
        json_schema_extra={
            "description": (
                "Parts of the planning that were left out, degraded or adjusted, for example "
                "heat pumps that could not be planned (code thermal_not_planned) while the "
                "rest was, or a vehicle target that is out of reach "
                "(code vehicle_target_unreachable)."
            )
        },
    )


# ----------------------------------------------------------------------------------------------
# Building the responses
# ----------------------------------------------------------------------------------------------


def solution_of(result: Ohmrakel42Result) -> Ohmrakel42Solution:
    """Return the native solution of a run.

    Args:
        result: The result of the run.

    Returns:
        The native solution with the IDs of the optimization solution and the plan.
    """
    from aeoz.optimization.ohmrakel42.ohmrakel42result import (
        controls_of,
        energy_management_plan_id,
        optimization_solution_id,
        solution_id,
    )

    outcome = result.outcome
    task = outcome.task
    grid_charge_limit = {
        task.battery_ids[inverter.battery_index]: (
            inverter.max_ac_charge_power_w * inverter.ac_to_dc_efficiency
        )
        for inverter in task.problem.inverters
        if inverter.battery_index is not None and inverter.max_ac_charge_power_w is not None
    }
    terminal_value = outcome.terminal_value
    return Ohmrakel42Solution(
        id=solution_id(outcome.generated_at),
        generated_at=outcome.generated_at,
        start_datetime=task.grid.start,
        observation_datetime=task.grid.observation,
        interval_seconds=task.grid.interval_seconds,
        first_slot_fraction=task.grid.first_slot_fraction,
        battery_ids=list(task.battery_ids),
        vehicle_ids=list(task.vehicle_ids),
        appliance_ids=list(task.appliance_ids),
        thermal_ids=[info.source_id for info in task.thermal],
        energy_management_plan_id=energy_management_plan_id(outcome.generated_at),
        optimization_solution_id=optimization_solution_id(outcome.generated_at),
        storage_limits={
            device_id: Ohmrakel42StorageControlLimits(
                capacity_wh=storage.capacity_wh,
                initial_soc_percentage=storage.initial_soc_pct,
                min_soc_percentage=storage.min_soc_pct,
                max_charge_power_w=storage.max_charge_power_w,
                max_discharge_power_w=0.0 if storage.is_vehicle else storage.max_discharge_power_w,
                max_grid_charge_power_dc_w=grid_charge_limit.get(device_id),
                discharging_efficiency=storage.discharging_efficiency,
            )
            for device_id, storage in zip(
                task.battery_ids + task.vehicle_ids, task.problem.batteries + task.problem.vehicles
            )
        },
        controls=controls_of(task, outcome.plan),
        objective=dict(outcome.objective),
        start_objective_eur=outcome.start_objective_eur,
        statistics=outcome.statistics,
        warm_started=outcome.warm_started,
        terminal_value=(
            None
            if terminal_value is None
            else Ohmrakel42TerminalValueReport.model_validate(dataclasses.asdict(terminal_value))
        ),
        warnings=[
            Ohmrakel42Warning.model_validate(dataclasses.asdict(warning))
            for warning in outcome.warnings
        ],
    )


def thermal_plans_of(
    task: PlanningTask, plan: Plan, result: SimulationResult, ttl_seconds: int
) -> tuple[ThermalPlan, ...]:
    """Return one ``ThermalPlan`` per heat source: temperature targets and limits per slot.

    The target of a slot is the planned room temperature at its END, held within the comfort
    operating band of the FOLLOWING slot (the plan preheats for it, and lets the room fall
    towards a lower one). When heating is available the target also respects the protection
    minimum of the current slot. The limits are the band of the slot, widened where the target
    lies outside of it. In a barred slot the heat pump cannot raise the end temperature. Its target
    and lower limit may then fall below protection and ``heating_allowed`` is False.
    The device regulates towards the target during the slot, so the planned temperature at the
    start (which the room has already) would never ask it to heat or to lower the temperature. The
    heat and electric power are forecast columns of the solution, not set points.

    The current operating band's minimum caps the executor's lower limit. With tiered shortfall
    prices, the planned room temperature may fall below this band. The lower limit then allows
    ``PLAN_MARGIN_K`` below the lowest planned temperature, down to the current protection
    minimum when heating is available. The occupied comfort minimum prices the shortfall in
    the optimization. With a presence forecast the operating band uses the protection minimum.
    """
    thermal = result.thermal
    plans: list[ThermalPlan] = []
    if thermal is None:
        return ()
    now = task.grid.observation  # the run moment: the plan is issued for it
    slots = task.problem.slots
    for number, info in enumerate(task.thermal):
        room = thermal.temperature_c[number][: slots + 1, 0]  # at slot boundaries
        tiered = info.params.tiered
        protection = info.params.protection_min_c
        if protection is None:
            protection = np.full(slots, -np.inf)
        intervals = []
        # Defrost columns only with frost_physics (expected defrosts at the planned heat).
        frost = getattr(info.params, "defrost_rate_per_hour", None) is not None
        heat_plan = plan.thermal_heat_w[number] if frost else None
        for slot in range(slots):
            defrost = (
                None if heat_plan is None else info.params.defrost_at(slot, float(heat_plan[slot]))
            )
            band = info.bands[slot]
            next_slot = min(slot + 1, slots - 1)
            following = info.bands[next_slot]
            barred = info.params.heat_range_w(slot) is None  # the heat pump must not run
            current_protection = float(protection[slot])
            target_min = following.min_temperature_c
            floor = band.min_temperature_c
            if tiered:
                target_min = float(protection[next_slot])
                planned_low = min(room[slot], room[slot + 1])
                floor = max(current_protection, min(floor, planned_low - PLAN_MARGIN_K))
            target = float(min(room[slot + 1], following.max_temperature_c))
            if not barred:
                target = max(target, target_min, current_protection)
            intervals.append(
                TemperatureInterval(
                    min_temperature_c=min(floor, target),
                    target_temperature_c=target,
                    max_temperature_c=max(band.max_temperature_c, target),
                    start_datetime=task.grid.slot_start(slot),
                    end_datetime=task.grid.slot_start(slot + 1),
                    heating_allowed=not barred,
                    defrost_rate_per_run_hour=None if defrost is None else defrost[0],
                    defrost_extra_electric_w=None if defrost is None else defrost[1],
                    defrost_probability=None if defrost is None else defrost[2],
                )
            )
        last_end = intervals[-1].end_datetime
        valid_until = min(now.add(seconds=ttl_seconds), last_end)
        plans.append(
            ThermalPlan(
                zone_id=info.zone_id,
                plan_id=f"{info.source_id}@{now.to_iso8601_string()}",
                source=PLAN_SOURCE,
                revision=0,
                basis_control_revision=0,
                issued_at=now,
                valid_until=valid_until,
                intervals=tuple(intervals),
                defrost_flags=tuple(getattr(info.params, "defrost_flags", ())),
            )
        )
    return tuple(plans)


def thermal_plans(
    parameters: Ohmrakel42Parameters, result: Ohmrakel42Result
) -> tuple[ThermalPlan, ...]:
    """Return the thermal plans of a run, one per planned heat source.

    Args:
        parameters: The optimization parameters of the run.
        result: The result of the run.

    Returns:
        The thermal plans; empty when the run planned no heat source.
    """
    outcome = result.outcome
    return thermal_plans_of(outcome.task, outcome.plan, outcome.result, parameters.plan_ttl_seconds)


# ----------------------------------------------------------------------------------------------
# Router
# ----------------------------------------------------------------------------------------------

router = APIRouter()


def last_run() -> Optional[OptimizerRun[Any, Any]]:
    """Placeholder dependency: the latest OHMRAKEL42 run, filled by the server.

    Raises:
        NotImplementedError: The server did not fill the placeholder.
    """
    raise NotImplementedError("Filled by the server through app.dependency_overrides.")


def run() -> RunTrigger:
    """Placeholder dependency: starts an OHMRAKEL42 run, filled by the server.

    Raises:
        NotImplementedError: The server did not fill the placeholder.
    """
    raise NotImplementedError("Filled by the server through app.dependency_overrides.")


def api() -> OptimizerApi:
    """The REST API of OHMRAKEL42 for the server.

    Returns:
        The router and its placeholder dependencies.
    """
    return OptimizerApi(router=router, last_run=last_run, run=run)


@router.get("/v1/energy-management/optimization/solution/OHMRAKEL42", tags=["energy-management"])
async def fastapi_energy_management_optimization_solution_ohmrakel42_get(
    latest: Optional[OptimizerRun[Any, Any]] = Depends(last_run),
) -> Ohmrakel42Solution:
    """Get the latest native OHMRAKEL42 solution."""
    if latest is None:
        raise OptimizerProblem(
            status=404,
            title="Algorithm specific optimization solution retrieval failed",
            detail=(
                "Can not get the 'OHMRAKEL42' optimization solution.\n"
                "Did you configure automatic 'OHMRAKEL42' optimization?\n"
                "Did you run the optimization/ energy management?"
            ),
        )
    return solution_of(latest.result)


@router.get(
    "/v1/energy-management/optimization/solution/OHMRAKEL42/thermal-plan",
    tags=["energy-management"],
)
async def fastapi_energy_management_optimization_solution_ohmrakel42_thermal_plan_get(
    latest: Optional[OptimizerRun[Any, Any]] = Depends(last_run),
) -> list[ThermalPlan]:
    """Get the latest thermal plans, one per heat source with a zone.

    Each plan holds the room temperature target and limits per slot. The planned heat and
    electric power are forecast columns of the optimization solution
    (`<source id>_planned_heat_w`, `<source id>_planned_electric_w`), not set points.
    The list is empty when the latest run planned no heat source.
    """
    if latest is None:
        raise OptimizerProblem(
            status=404,
            title="Thermal plan retrieval failed",
            detail=(
                "Can not get the thermal plan.\n"
                "Did you run the energy management with the 'OHMRAKEL42' algorithm?"
            ),
        )
    return list(thermal_plans(latest.parameters, latest.result))


@router.post("/v1/energy-management/optimization/run/OHMRAKEL42", tags=["energy-management"])
async def fastapi_energy_management_optimization_run_ohmrakel42_post(
    request: Request,
    parameters: Ohmrakel42Request = Body(default_factory=Ohmrakel42Request),
    trigger: RunTrigger = Depends(run),
) -> Ohmrakel42Solution:
    """Run OHMRAKEL42 now with the stored configuration and optional runtime values.

    The body may carry the state of charge per device (`soc`), forecast series from local
    midnight (`forecasts`), the plug-in times of vehicles (`vehicle_available`), periods in
    which a heat source must not run (`heat_source_blocks`), reported absences (`absences`) and
    the devices an event concerns (`changed_devices`; they are planned first, starting from the
    last plan). An empty body runs with the configured providers and measurements. Hardware,
    tariffs and schedules belong in the configuration; query parameters are rejected.

    The run is published like an automatic one (plan, solution, thermal plans) and is
    reproducible from its stored optimization parameters.
    """
    from aeoz.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result

    if request.query_params:
        raise OptimizerProblem(
            status=422,
            title="Invalid optimization query",
            detail="Configure optimization settings; query overrides are not supported.",
        )
    result = await trigger(request=parameters)
    if result is None:
        raise OptimizerProblem(
            status=503,
            title="OHMRAKEL42 optimization failed",
            detail="No new solution was produced; the log names the cause.",
        )
    if not isinstance(result, Ohmrakel42Result):
        raise OptimizerProblem(
            status=500,
            title="Unexpected optimization algorithm result",
            detail="OHMRAKEL42 did not return its native result type.",
        )
    return solution_of(result)
