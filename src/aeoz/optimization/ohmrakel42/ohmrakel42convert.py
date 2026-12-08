"""Conversion of an OHMRAKEL42 result into the optimization solution and the plan.

From the optimization parameters and the result of a run this module builds the
``OptimizationSolution`` (time series per slot) and the ``EnergyManagementPlan`` (instructions).
A plan can be read back from the series and from the instructions without loss
(``plan_from_frames``, ``plan_from_instructions``).

Controls and operation modes
----------------------------
The plan decides per battery and slot a grid charge level ``g``, a discharge ceiling ``d``, PV
charging ``p`` (0 or 1) and an export level ``e``; the existing operation modes carry them as:

====================  ======================  ======================  ==========
mode                  grid, discharge, PV     export                  factor
====================  ======================  ======================  ==========
IDLE                  ``g=0, d=0, p=0``       ``e=0``                 1.0
NON_EXPORT            ``g=0, d=0, p=1``       ``e=0``                 1.0
SELF_CONSUMPTION      ``g=0, d>0, p=1``       ``e=0``                 ``d``
FORCED_CHARGE         ``g>0, d=0, p=1``       ``e=0``                 ``g``
GRID_SUPPORT_EXPORT   ``g=0, d=1, p=0``       ``e>0``                 ``e``
====================  ======================  ======================  ==========

SELF_CONSUMPTION is the discharge ceiling as factor of the rated discharge power (the battery
covers at most this share of the maximum load power, never more than the load). A vehicle
charges with GRID_SUPPORT_IMPORT and the charge level as factor (level 0: IDLE); an appliance
is RUN while a cycle or a run in progress occupies the slot, else OFF.

GRID_SUPPORT_EXPORT means PV charging off: the PV surplus and the battery feed in side by side
(the former implementation refuses export together with charging as well). Not expressible:
discharging without export with PV charging switched off (``p=0`` with ``d>0``, ``e=0``; the
former implementation maps it to SELF_CONSUMPTION, so the output could not tell it apart) and
export with a discharge ceiling below 1. The search never chooses them (its action
sets and its check, ``optimization.search``); if such a plan reaches this module anyway, a
``ValueError`` names the slot as a safeguard; no mode is guessed.
"""

from typing import Any, Optional

import numpy as np
import pandas as pd

from aeoz.core.emplan import (
    DDBCInstruction,
    EnergyManagementPlan,
    FRBCInstruction,
)
from aeoz.core.pydantic import PydanticDateTimeDataFrame
from aeoz.devices.devicesabc import (
    ApplianceOperationMode,
    BatteryOperationMode,
)
from aeoz.optimization.ohmrakel42.ohmrakel42objective import ObjectiveBreakdown
from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
    Ohmrakel42Parameters,
    PlanningTask,
)
from aeoz.optimization.ohmrakel42.ohmrakel42problem import Plan
from aeoz.optimization.ohmrakel42.ohmrakel42result import (
    Ohmrakel42Result,
    appliance_running,
    energy_management_plan_id,
    optimization_solution_id,
)
from aeoz.optimization.ohmrakel42.ohmrakel42simulate import SimulationResult
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.utils.datetimeutil import DateTime

LEVEL_TOLERANCE = 1e-9


def battery_operation(
    grid_charge: float, discharge_limit: float, pv_charge: float, export: float
) -> tuple[BatteryOperationMode, float]:
    """Return the operation mode and factor of the controls of one battery and slot.

    Raises:
        ValueError: For a combination the operation modes cannot carry (see the module
            documentation) or an illegal one (grid charging with discharging or export).
    """
    g, d, p, e = grid_charge, discharge_limit, pv_charge, export
    pv_on = p > 0.5
    if g > 0.0:
        if d > 0.0 or e > 0.0 or not pv_on:
            raise ValueError(
                f"Grid charging together with discharging, export or no PV charging is illegal "
                f"(g={g}, d={d}, p={p}, e={e})."
            )
        return BatteryOperationMode.FORCED_CHARGE, g
    if e > 0.0:
        if pv_on or abs(d - 1.0) > LEVEL_TOLERANCE:
            raise ValueError(
                "No operation mode carries export with PV charging on or with a "
                f"discharge ceiling below 1 (d={d}, p={p}, e={e})."
            )
        return BatteryOperationMode.GRID_SUPPORT_EXPORT, e
    if d > 0.0:
        if not pv_on:
            raise ValueError(
                "No operation mode carries discharging with PV charging switched off "
                f"(d={d}); disable pv_charge_switchable of the battery."
            )
        return BatteryOperationMode.SELF_CONSUMPTION, d
    if pv_on:
        return BatteryOperationMode.NON_EXPORT, 1.0
    return BatteryOperationMode.IDLE, 1.0


def battery_controls(mode: str, factor: float) -> tuple[float, float, float, float]:
    """Return ``(grid charge, discharge ceiling, PV charge, export)`` of a mode and factor.

    The inverse of ``battery_operation``.

    Raises:
        ValueError: For a mode the optimizer does not use.
    """
    if mode == BatteryOperationMode.IDLE:
        return 0.0, 0.0, 0.0, 0.0
    if mode == BatteryOperationMode.NON_EXPORT:
        return 0.0, 0.0, 1.0, 0.0
    if mode == BatteryOperationMode.SELF_CONSUMPTION:
        return 0.0, float(factor), 1.0, 0.0
    if mode == BatteryOperationMode.FORCED_CHARGE:
        return float(factor), 0.0, 1.0, 0.0
    if mode == BatteryOperationMode.GRID_SUPPORT_EXPORT:
        return 0.0, 1.0, 0.0, float(factor)
    raise ValueError(f"The operation mode {mode!r} is not used for batteries of this optimizer.")


def vehicle_operation(level: float) -> tuple[BatteryOperationMode, float]:
    """Return the operation mode and factor of the charge level of a vehicle."""
    if level > 0.0:
        return BatteryOperationMode.GRID_SUPPORT_IMPORT, level
    return BatteryOperationMode.IDLE, 1.0


def vehicle_level(mode: str, factor: float) -> float:
    """Return the charge level of a vehicle's operation mode (the inverse)."""
    if mode == BatteryOperationMode.GRID_SUPPORT_IMPORT:
        return float(factor)
    if mode == BatteryOperationMode.IDLE:
        return 0.0
    raise ValueError(f"The operation mode {mode!r} is not used for vehicles of this optimizer.")


def appliance_starts_from_running(task: PlanningTask, index: int, running: np.ndarray) -> list[int]:
    """Return the cycle starts that give a running mask (the inverse of ``appliance_running``).

    The slots of a run in progress are not cycles. A stretch of running slots is split into
    runs of the length of the profile; since runs cannot overlap, the split is unique.

    Raises:
        ValueError: If a stretch is no whole number of runs.
    """
    length = len(task.problem.appliances[index].run_energy_wh)
    mask = np.array(running, dtype=bool)
    mask[: task.appliance_pinned_end_slots[index]] = False
    starts: list[int] = []
    slot = 0
    while slot < len(mask):
        if not mask[slot]:
            slot += 1
            continue
        end = slot
        while end < len(mask) and mask[end]:
            end += 1
        count, rest = divmod(end - slot, length)
        if rest:
            raise ValueError(
                f"The running slots {slot}..{end - 1} of appliance {task.appliance_ids[index]} "
                f"are no whole number of runs of {length} slots."
            )
        starts.extend(slot + length * k for k in range(count))
        slot = end
    return starts


def _mode_columns(
    frame: dict[str, list[float]], device: str, modes: list[tuple[str, float]], all_modes: Any
) -> None:
    """Add the ``<device>_<mode>_op_mode`` and ``_op_factor`` columns of every mode."""
    for mode in all_modes:
        frame[f"{device}_{mode.lower()}_op_mode"] = [1.0 if m == mode else 0.0 for m, _ in modes]
        frame[f"{device}_{mode.lower()}_op_factor"] = [f if m == mode else 0.0 for m, f in modes]


def battery_modes(task: PlanningTask, plan: Plan, index: int) -> list[tuple[str, float]]:
    """Return the operation mode and factor per slot of a battery."""
    modes: list[tuple[str, float]] = []
    for slot in range(task.problem.slots):
        try:
            modes.append(
                battery_operation(
                    float(plan.battery_grid_charge[index, slot]),
                    float(plan.battery_discharge_limit[index, slot]),
                    float(plan.battery_pv_charge[index, slot]),
                    float(plan.battery_export[index, slot]),
                )
            )
        except ValueError as exc:
            raise ValueError(f"Battery {task.battery_ids[index]}, slot {slot}: {exc}") from exc
    return modes


def vehicle_modes(plan: Plan, index: int) -> list[tuple[str, float]]:
    """Return the operation mode and factor per slot of a vehicle."""
    return [vehicle_operation(float(level)) for level in plan.vehicle_charge[index]]


def appliance_energy(task: PlanningTask, plan: Plan, index: int) -> np.ndarray:
    """Return the energy of one appliance per slot [Wh]: cycles of the plan and a run in progress."""
    params = task.problem.appliances[index]
    slots = task.problem.slots
    energy = np.zeros(slots)
    if params.pinned_load_wh is not None:
        length = min(slots, len(params.pinned_load_wh))
        energy[:length] += np.asarray(params.pinned_load_wh[:length])
    profile = np.asarray(params.run_energy_wh)
    for start in plan.appliance_starts[index]:
        if start >= 0:
            end = min(int(start) + len(profile), slots)
            energy[int(start) : end] += profile[: end - int(start)]
    return energy


def solution_frames(
    task: PlanningTask, plan: Plan, result: SimulationResult
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return the solution frame and the prediction frame of a plan, one row per slot.

    The solution frame holds the figures of the house, per device the state of charge, the
    operation modes (``<id>_<mode>_op_mode`` and ``_op_factor`` like the former optimizer) and
    the appliance energy. The prediction frame holds the forecasts and, per heat source, the
    planned heat and electric power and the room temperature.
    """
    grid = task.grid
    slots = task.problem.slots
    index = pd.date_range(start=grid.start, periods=slots, freq=f"{grid.interval_seconds}s")
    frame: dict[str, Any] = {
        "load_energy_wh": result.load_wh.tolist(),
        "grid_feedin_energy_wh": result.grid_export_wh.tolist(),
        "grid_consumption_energy_wh": result.grid_import_wh.tolist(),
        "costs_amt": result.cost_eur.tolist(),
        "revenue_amt": result.revenue_eur.tolist(),
        "losses_energy_wh": result.losses_wh.tolist(),
    }
    for number, device in enumerate(task.battery_ids):
        frame[f"{device}_soc_factor"] = (result.soc_pct[number] / 100.0).tolist()
        _mode_columns(frame, device, battery_modes(task, plan, number), BatteryOperationMode)
    for number, device in enumerate(task.vehicle_ids):
        frame[f"{device}_soc_factor"] = (result.vehicle_soc_pct[number] / 100.0).tolist()
        frame[f"{device}_energy_wh"] = result.charge_raw_wh[len(task.battery_ids) + number].tolist()
        _mode_columns(frame, device, vehicle_modes(plan, number), BatteryOperationMode)
    for number, device in enumerate(task.appliance_ids):
        frame[f"{device}_energy_wh"] = appliance_energy(task, plan, number).tolist()
        running = appliance_running(task, plan, number)
        modes = [
            (ApplianceOperationMode.RUN if run else ApplianceOperationMode.OFF, 1.0)
            for run in running
        ]
        for mode in (ApplianceOperationMode.RUN, ApplianceOperationMode.OFF):
            frame[f"{device}_{mode.lower()}_op_mode"] = [
                1.0 if m == mode else 0.0 for m, _ in modes
            ]
            frame[f"{device}_{mode.lower()}_op_factor"] = [
                1.0 if m == mode else 0.0 for m, _ in modes
            ]
    # Old solution entities remain usable when their unqualified device is unique.
    if len(task.battery_ids) <= 1:

        def battery_column(values: np.ndarray) -> list[float]:
            return values[0].tolist() if task.battery_ids else [0.0] * slots

        frame["genetic_ac_charge_factor"] = battery_column(plan.battery_grid_charge)
        frame["genetic_dc_charge_factor"] = battery_column(plan.battery_pv_charge)
        frame["genetic_discharge_allowed_factor"] = battery_column(
            (plan.battery_discharge_limit > 0).astype(float)
        )
        frame["genetic_battery_grid_export_allowed_factor"] = battery_column(plan.battery_export)
    if len(task.vehicle_ids) <= 1:
        frame["genetic_ev_charge_factor"] = (
            plan.vehicle_charge[0].tolist() if task.vehicle_ids else [0.0] * slots
        )
    solution = pd.DataFrame(frame, index=index)
    solution.insert(0, "date_time", index)

    forecasts = task.forecasts
    control = forecasts.control_slots
    prediction: dict[str, Any] = {
        "pvforecast_ac_energy_wh": forecasts.pv_wh[:control].tolist(),
        "loadforecast_energy_wh": forecasts.load_wh[:control].tolist(),
        "elec_price_amt_kwh": (forecasts.price_per_wh[:control] * 1000).tolist(),
        "feed_in_tariff_amt_kwh": (forecasts.tariff_per_wh[:control] * 1000).tolist(),
    }
    if task.thermal:
        prediction["weather_air_temp_celcius"] = task.thermal[0].params.outdoor_c.tolist()
    thermal = result.thermal
    for number, info in enumerate(task.thermal):
        hours = info.params.slot_hours
        prediction[f"{info.source_id}_planned_heat_w"] = plan.thermal_heat_w[number].tolist()
        if info.presence_probability is not None:
            prediction[f"{info.source_id}_presence_probability"] = pd.Series(
                info.presence_probability, index=index, dtype=object
            )
        if info.presence_comfort_weight is not None:
            prediction[f"{info.source_id}_presence_comfort_weight"] = (
                info.presence_comfort_weight.tolist()
            )
        if thermal is not None:
            prediction[f"{info.source_id}_planned_electric_w"] = (
                thermal.electric_wh[number] / hours
            ).tolist()
            prediction[f"{info.source_id}_room_temperature_c"] = thermal.temperature_c[number][
                :slots, 0
            ].tolist()
    predictions = pd.DataFrame(prediction, index=index)
    predictions.insert(0, "date_time", index)
    return solution, predictions


def optimization_solution_of(
    task: PlanningTask,
    plan: Plan,
    result: SimulationResult,
    breakdown: ObjectiveBreakdown,
    generated_at: DateTime,
) -> OptimizationSolution:
    """Return the plan as the general optimization solution.

    Args:
        task: The planning task.
        plan: The plan.
        result: Its simulation.
        breakdown: Its objective.
        generated_at: Time the run built its outcome; part of the ID.

    Returns:
        The optimization solution.
    """
    solution, prediction = solution_frames(task, plan, result)
    end = task.grid.slot_start(task.problem.slots)
    return OptimizationSolution(
        id=optimization_solution_id(generated_at),
        generated_at=generated_at,
        comment="OHMRAKEL42 optimization solution.",
        valid_from=task.grid.start,
        valid_until=end,
        total_losses_energy_wh=float(result.total_losses_wh),
        total_revenues_amt=float(result.total_revenue_eur),
        total_costs_amt=float(result.total_cost_eur),
        fitness_score={float(breakdown.total_eur)},
        prediction=PydanticDateTimeDataFrame.from_dataframe(prediction),
        solution=PydanticDateTimeDataFrame.from_dataframe(solution),
    )


def energy_management_plan_of(
    task: PlanningTask, plan: Plan, generated_at: DateTime
) -> EnergyManagementPlan:
    """Return the plan as instructions: a new one only where the mode or factor changes.

    Args:
        task: The planning task.
        plan: The plan.
        generated_at: Time the run built its outcome; part of the ID.

    Returns:
        The energy management plan.
    """
    start = task.grid.start
    interval = task.grid.interval_seconds
    result = EnergyManagementPlan(
        id=energy_management_plan_id(generated_at),
        generated_at=generated_at,
        instructions=[],
        comment="OHMRAKEL42 energy management plan.",
    )

    def add(
        resource: str,
        modes: list[tuple[str, float]],
        kind: type,
        first_execution: Optional[DateTime] = None,
        stops: Optional[dict[int, DateTime]] = None,
        **fields: Any,
    ) -> None:
        def emit(moment: DateTime, mode: str, factor: float) -> None:
            result.add_instruction(
                kind(
                    resource_id=resource,
                    execution_time=moment,
                    actuator_id=resource,
                    operation_mode_id=mode,
                    operation_mode_factor=factor,
                    **fields,
                )
            )

        last: Optional[tuple[str, float]] = None
        for slot, (mode, factor) in enumerate(modes):
            if (mode, factor) != last:
                last = (mode, factor)
                moment = first_execution if slot == 0 else None
                emit(moment or start.add(seconds=interval * slot), mode, factor)
            if stops and slot in stops:
                last = (ApplianceOperationMode.OFF, 1.0)
                emit(stops[slot], *last)

    for number, device in enumerate(task.battery_ids):
        # A battery that shaves peaks carries the grid import limit for its controller.
        shaves = task.problem.batteries[number].peak_shaving
        threshold = task.problem.grid.import_limit_w if shaves else None
        add(
            device,
            battery_modes(task, plan, number),
            FRBCInstruction,
            peak_shaving_threshold_w=threshold,
        )
    for number, device in enumerate(task.vehicle_ids):
        add(device, vehicle_modes(plan, number), FRBCInstruction)
    for number, device in enumerate(task.appliance_ids):
        running = appliance_running(task, plan, number)
        modes: list[tuple[str, float]] = [
            (ApplianceOperationMode.RUN if run else ApplianceOperationMode.OFF, 1.0)
            for run in running
        ]
        first, stops = _appliance_moments(task, plan, number)
        add(device, modes, DDBCInstruction, first_execution=first, stops=stops)
    if not result.instructions:
        result.valid_from = start
    # Mode instructions last until superseded, within the horizon of this plan.
    result.valid_until = task.grid.slot_start(task.problem.slots)
    return result


def _plan_from_modes(
    task: PlanningTask,
    battery_modes_by_id: dict[str, list[tuple[str, float]]],
    vehicle_modes_by_id: dict[str, list[tuple[str, float]]],
    running_by_id: dict[str, np.ndarray],
    heat_by_id: dict[str, np.ndarray],
) -> Plan:
    plan = Plan.idle(task.problem)
    for number, device in enumerate(task.battery_ids):
        for slot, (mode, factor) in enumerate(battery_modes_by_id[device]):
            g, d, p, e = battery_controls(mode, factor)
            plan.battery_grid_charge[number, slot] = g
            plan.battery_discharge_limit[number, slot] = d
            plan.battery_pv_charge[number, slot] = p
            plan.battery_export[number, slot] = e
    for number, device in enumerate(task.vehicle_ids):
        for slot, (mode, factor) in enumerate(vehicle_modes_by_id[device]):
            plan.vehicle_charge[number, slot] = vehicle_level(mode, factor)
    for number, device in enumerate(task.appliance_ids):
        starts = appliance_starts_from_running(task, number, running_by_id[device])
        plan.appliance_starts[number, :] = -1
        if len(starts) > plan.appliance_starts.shape[1]:
            raise ValueError(f"Appliance {device} has more runs than planned cycles.")
        plan.appliance_starts[number, : len(starts)] = starts
    for number, info in enumerate(task.thermal):
        plan.thermal_heat_w[number] = heat_by_id[info.source_id]
    return plan


def plan_from_frames(
    task: PlanningTask, solution: pd.DataFrame, prediction: Optional[pd.DataFrame] = None
) -> Plan:
    """Read the plan back from the solution frame (and the planned heat of the prediction frame)."""
    slots = task.problem.slots

    def modes_of(device: str, all_modes: Any) -> list[tuple[str, float]]:
        modes: list[tuple[str, float]] = []
        for slot in range(slots):
            active = [
                (mode, float(solution[f"{device}_{mode.lower()}_op_factor"].iloc[slot]))
                for mode in all_modes
                if solution[f"{device}_{mode.lower()}_op_mode"].iloc[slot] == 1.0
            ]
            if len(active) != 1:
                raise ValueError(
                    f"{device}, slot {slot}: exactly one operation mode must be active."
                )
            modes.append(active[0])
        return modes

    running = {
        device: solution[f"{device}_run_op_mode"].to_numpy() == 1.0 for device in task.appliance_ids
    }
    heat: dict[str, np.ndarray] = {}
    for info in task.thermal:
        if prediction is None:
            raise ValueError("The prediction frame carries the planned heat of the heat sources.")
        heat[info.source_id] = prediction[f"{info.source_id}_planned_heat_w"].to_numpy(dtype=float)
    return _plan_from_modes(
        task,
        {d: modes_of(d, BatteryOperationMode) for d in task.battery_ids},
        {d: modes_of(d, BatteryOperationMode) for d in task.vehicle_ids},
        running,
        heat,
    )


def _appliance_moments(
    task: PlanningTask, plan: Plan, index: int
) -> tuple[Optional[DateTime], dict[int, DateTime]]:
    """Return when the first instruction of an appliance applies and where its runs stop.

    A run that starts in the slot of the run time starts at the run time. A run that ends
    within its last slot gets an OFF instruction at its end.

    Returns:
        The moment of the first instruction (None: the start of slot 0) and the end of each run
        that ends within a slot, by that slot.
    """
    grid = task.grid
    start = grid.start
    first: Optional[DateTime] = None
    stops: dict[int, DateTime] = {}
    if index >= len(task.appliance_run_seconds):
        return first, stops
    duration = task.appliance_run_seconds[index]
    run_slots = len(task.problem.appliances[index].run_energy_wh)
    started_late = grid.observation.timestamp() > start.timestamp()
    for planned in plan.appliance_starts[index]:
        if planned < 0:
            continue
        slot = int(planned)
        if slot == 0 and grid.first_slot_fraction < 1:
            first = grid.observation
        if slot == 0 and run_slots == 1 and started_late:
            end = grid.observation.add(seconds=duration)
        else:
            end = start.add(seconds=slot * grid.interval_seconds + duration)
        last_slot = slot + run_slots - 1
        if end.timestamp() < grid.slot_start(last_slot + 1).timestamp():
            stops[last_slot] = end
    return first, stops


def plan_from_instructions(
    task: PlanningTask,
    instructions: EnergyManagementPlan,
    heat: Optional[dict[str, np.ndarray]] = None,
) -> Plan:
    """Read the plan back from the instructions: the last one at or before a slot holds."""
    slots = task.problem.slots
    starts = [task.grid.slot_start(slot).timestamp() for slot in range(slots)]
    if starts and task.grid.first_slot_fraction < 1.0:
        starts[0] = task.grid.observation.timestamp()

    def per_slot(device: str) -> list[tuple[str, float]]:
        own = sorted(
            (i for i in instructions.instructions if i.resource_id == device),
            key=lambda i: i.execution_time.timestamp(),
        )
        if not own:
            raise ValueError(f"The plan has no instruction for {device}.")
        modes: list[tuple[str, float]] = []
        for moment in starts:
            held = [i for i in own if i.execution_time.timestamp() <= moment + 1e-6]
            if not held:
                raise ValueError(f"No instruction for {device} at the start of the plan.")
            chosen = held[-1]
            if not isinstance(chosen, (FRBCInstruction, DDBCInstruction)):
                raise ValueError(f"Unexpected instruction type for {device}.")
            modes.append((str(chosen.operation_mode_id), float(chosen.operation_mode_factor)))
        return modes

    running = {
        device: np.array([mode == ApplianceOperationMode.RUN for mode, _ in per_slot(device)])
        for device in task.appliance_ids
    }
    heat_by_id = {
        info.source_id: np.asarray((heat or {}).get(info.source_id, np.zeros(slots)), dtype=float)
        for info in task.thermal
    }
    return _plan_from_modes(
        task,
        {d: per_slot(d) for d in task.battery_ids},
        {d: per_slot(d) for d in task.vehicle_ids},
        running,
        heat_by_id,
    )


async def convert(
    parameters: Ohmrakel42Parameters, result: Ohmrakel42Result
) -> tuple[OptimizationSolution, EnergyManagementPlan]:
    """Convert the result of a run into the optimization solution and the plan.

    Args:
        parameters: The optimization parameters of the run.
        result: The result of the run.

    Returns:
        The optimization solution and the energy management plan.

    Raises:
        ValueError: For a control no operation mode carries; no mode is guessed.
    """
    outcome = result.outcome
    return (
        optimization_solution_of(
            outcome.task, outcome.plan, outcome.result, outcome.breakdown, outcome.generated_at
        ),
        energy_management_plan_of(outcome.task, outcome.plan, outcome.generated_at),
    )
