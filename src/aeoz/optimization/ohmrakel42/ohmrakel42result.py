"""The result of an OHMRAKEL42 run: the best plan with its simulation and objective.

``build_outcome`` collects what a planning produced; ``ohmrakel42convert`` builds the
optimization solution and the plan from it, ``ohmrakel42api`` the native solution and the thermal
plans.
"""

from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from aeoz.optimization.ohmrakel42.ohmrakel42objective import ObjectiveBreakdown
from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
    PlanningTask,
    WarmStart,
)
from aeoz.optimization.ohmrakel42.ohmrakel42problem import Plan
from aeoz.optimization.ohmrakel42.ohmrakel42report import (
    VEHICLE_TARGET_UNREACHABLE,
    PlanningWarning,
    TailDiagnostics,
    TailPlanSlot,
    TerminalValueCurveReport,
    TerminalValueReport,
)
from aeoz.optimization.ohmrakel42.ohmrakel42simulate import SimulationResult
from aeoz.optimization.ohmrakel42.ohmrakel42tailvalue import (
    tail_diagnostics,
    tail_plan,
)
from aeoz.optimization.ohmrakel42.ohmrakel42terminalvalue import ValueCurve
from aeoz.utils.datetimeutil import DateTime, to_datetime
from aeoz.utils.deterministicmath import interpolate

# Shortfall of a vehicle target below which it counts as reached [percentage points].
VEHICLE_TARGET_TOLERANCE_PCT = 0.1


def solution_id(generated_at: DateTime) -> str:
    """Return the ID of the native solution of a run built at ``generated_at``."""
    return f"ohmrakel42@{to_datetime(generated_at, as_string=True)}"


def optimization_solution_id(generated_at: DateTime) -> str:
    """Return the ID of the optimization solution of a run built at ``generated_at``."""
    return f"optimization-ohmrakel42@{to_datetime(generated_at, as_string=True)}"


def energy_management_plan_id(generated_at: DateTime) -> str:
    """Return the ID of the energy management plan of a run built at ``generated_at``."""
    return f"plan-ohmrakel42@{to_datetime(generated_at, as_string=True)}"


def appliance_running(task: PlanningTask, plan: Plan, index: int) -> np.ndarray:
    """Return per slot whether an appliance runs: a cycle of the plan or a run in progress."""
    slots = task.problem.slots
    length = len(task.problem.appliances[index].run_energy_wh)
    running = np.zeros(slots, dtype=bool)
    running[: task.appliance_pinned_end_slots[index]] = True
    for start in plan.appliance_starts[index]:
        if start >= 0:
            running[int(start) : int(start) + length] = True
    return running


def controls_of(task: PlanningTask, plan: Plan) -> dict[str, list[float]]:
    """Return the plan as the serializable table of ``Ohmrakel42Solution.controls``."""
    controls: dict[str, list[float]] = {}
    for index, device in enumerate(task.battery_ids):
        controls[f"{device}_grid_charge"] = plan.battery_grid_charge[index].tolist()
        controls[f"{device}_discharge_limit"] = plan.battery_discharge_limit[index].tolist()
        controls[f"{device}_pv_charge"] = plan.battery_pv_charge[index].tolist()
        controls[f"{device}_export"] = plan.battery_export[index].tolist()
    for index, device in enumerate(task.vehicle_ids):
        controls[f"{device}_charge"] = plan.vehicle_charge[index].tolist()
    for index, device in enumerate(task.appliance_ids):
        controls[f"{device}_starts"] = [float(s) for s in plan.appliance_starts[index]]
    for index, info in enumerate(task.thermal):
        controls[f"{info.source_id}_heat_w"] = plan.thermal_heat_w[index].tolist()
    return controls


def vehicle_target_warnings(task: PlanningTask, result: SimulationResult) -> list[PlanningWarning]:
    """Return a warning for each vehicle whose charge target the plan does not reach.

    The plan charges as much as it can (the shortfall is priced in the objective); a target that
    is out of reach (deadline too close, passed, not plugged in long enough, more energy than
    the charger delivers) is reported with the state of charge the plan reaches at the deadline
    and the shortfall. The state is that at the start of the deadline slot, or after the last
    slot without a deadline, as the objective judges it.
    """
    warnings: list[PlanningWarning] = []
    targets = task.objective.vehicle_targets
    for index, vehicle_id in enumerate(task.vehicle_ids):
        target = targets[index] if index < len(targets) else None
        unit = task.problem.vehicles[index]
        if target is None or target.target_soc_pct <= unit.initial_soc_pct:
            continue
        series = result.vehicle_soc_pct[index]
        deadline = target.deadline_slot
        if deadline is not None and 0 <= deadline - result.start_slot < len(series):
            reached = float(series[deadline - result.start_slot])
            when = f"by {task.grid.slot_start(deadline)}"
        else:
            reached = (
                float(result.final_soc_wh[len(task.battery_ids) + index])
                / (unit.capacity_wh)
                * 100.0
            )
            when = "by the end of the horizon"
        shortfall = target.target_soc_pct - reached
        if shortfall > VEHICLE_TARGET_TOLERANCE_PCT:
            warnings.append(
                PlanningWarning(
                    code=VEHICLE_TARGET_UNREACHABLE,
                    message=(
                        f"The target of {vehicle_id} ({target.target_soc_pct:.1f} %) is not "
                        f"reached {when}: the plan charges as much as possible and reaches "
                        f"{reached:.1f} % (short by {shortfall:.1f} percentage points)."
                    ),
                    devices=(vehicle_id,),
                )
            )
    return warnings


def terminal_value_of(
    task: PlanningTask,
    breakdown: ObjectiveBreakdown,
    terminal_energy_wh: float,
    curve: Optional[ValueCurve],
) -> Optional[TerminalValueReport]:
    """Report the valuation of the battery energy at the control end and the tail after it.

    The tail plan is derived forwards from the value curve the search already used; the report
    changes neither the plan nor the objective.
    """
    if not task.battery_ids:
        return None
    mode = task.objective.terminal_value.mode
    slot_h = task.grid.slot_duration_h
    control_hours = task.problem.slots * slot_h
    requested = task.grid.configured_tail_slots * slot_h
    effective = task.forecasts.tail_slots * slot_h
    value_curve: Optional[TerminalValueCurveReport] = None
    operating: Optional[float] = None
    continuation: Optional[float] = None
    plan: tuple[TailPlanSlot, ...] = ()
    diagnostics: Optional[TailDiagnostics] = None
    if curve is not None and not curve.empty:
        widths = np.diff(curve.energy_wh)
        steps = 1000 * np.diff(curve.value_eur)
        # A segment without width (minimum and maximum SoC equal) adds no energy to value.
        marginal = np.divide(steps, widths, out=np.zeros_like(steps), where=widths > 0)
        value_curve = TerminalValueCurveReport(
            energy_wh=tuple(curve.energy_wh.tolist()),
            value_euro=tuple(curve.value_eur.tolist()),
            operating_value_euro=tuple(curve.operating_eur.tolist()),
            continuation_value_euro=tuple(curve.continuation_eur.tolist()),
            marginal_euro_per_kwh=tuple(marginal.tolist()),
            residual_energy_wh=curve.residual_energy_wh,
            window_slots=task.objective.terminal_value.window_slots,
        )
        if curve.operating_eur.size:
            operating = float(interpolate(terminal_energy_wh, curve.energy_wh, curve.operating_eur))
        if curve.continuation_eur.size:
            continuation = float(
                interpolate(terminal_energy_wh, curve.energy_wh, curve.continuation_eur)
            )
        plan = tuple(tail_plan(curve, terminal_energy_wh, control_hours))
        diagnostics = tail_diagnostics(curve)
    reasons: list[str] = []
    cause = ", ".join(task.forecasts.tail_limited_by) or "prediction.hours"
    if requested <= 0:
        reasons.append("No tail requested (tail_horizon_hours is 0).")
    elif effective <= 0:
        reasons.append(
            f"No tail: the forecasts end with the control horizon (requested {requested:g} h, "
            f"limited by {cause}); the continuation value starts there."
        )
    elif effective < requested:
        reasons.append(
            f"Tail shortened: requested {requested:g} h, effective {effective:g} h "
            f"(limited by {cause}); the continuation value starts at the tail end."
        )
    return TerminalValueReport(
        control_horizon_hours=control_hours,
        requested_tail_hours=requested,
        effective_tail_hours=effective,
        tail_end_hour=control_hours + effective,
        continuation_mode=mode,
        mode="TAIL" if operating is not None else mode,
        curve=value_curve,
        continuation_curve=value_curve if mode == "AUTO" and operating is None else None,
        tail_operating_euro=operating if operating is not None else 0.0,
        continuation_value_euro=continuation if continuation is not None else 0.0,
        battery_energy_wh=terminal_energy_wh,
        credited_euro=breakdown.terminal_value_eur,
        tail_diagnostics=diagnostics,
        tail_plan=plan,
        reason=" ".join(reasons),
    )


@dataclass(frozen=True, slots=True, eq=False)
class PlanningOutcome:
    """Everything one planning produces.

    Attributes:
        task: The planning task (without the heat pumps if they were left out).
        plan: The best plan.
        result: Its simulation.
        breakdown: Its objective.
        objective: The parts of the objective of the plan [EUR].
        start_objective_eur: Objective of the start plan [EUR].
        statistics: Search effort: passes, moves, simulations, time.
        warm_started: The search started from the last plan.
        terminal_value: Valuation of the battery energy at the control end, None without battery.
        warnings: Parts of the planning that were left out, degraded or adjusted.
        generated_at: Time the outcome was built; part of the IDs of its representations.
    """

    task: PlanningTask
    plan: Plan
    result: SimulationResult
    breakdown: ObjectiveBreakdown
    objective: dict[str, float]
    start_objective_eur: float
    statistics: dict[str, Any]
    warm_started: bool
    terminal_value: Optional[TerminalValueReport]
    warnings: tuple[PlanningWarning, ...]
    generated_at: DateTime = field(default_factory=to_datetime)


def build_outcome(
    task: PlanningTask,
    plan: Plan,
    result: SimulationResult,
    breakdown: ObjectiveBreakdown,
    start_breakdown: ObjectiveBreakdown,
    statistics: dict[str, Any],
    *,
    warm_started: bool,
    terminal_value: Optional[TerminalValueReport] = None,
) -> PlanningOutcome:
    """Collect what a planning produced.

    Args:
        task: The planning task.
        plan: The best plan.
        result: Its simulation.
        breakdown: Its objective.
        start_breakdown: The objective of the start plan.
        statistics: Search effort.
        warm_started: The search started from the last plan.
        terminal_value: Valuation of the battery energy at the control end.

    Returns:
        The outcome.
    """
    parts = {
        "balance_eur": breakdown.balance_eur,
        "terminal_value_eur": breakdown.terminal_value_eur,
        "vehicle_target_penalty_eur": breakdown.vehicle_target_penalty_eur,
        "vehicle_value_eur": breakdown.vehicle_value_eur,
        "full_charge_penalty_eur": breakdown.full_charge_penalty_eur,
        "ac_break_even_penalty_eur": breakdown.ac_break_even_penalty_eur,
        "import_limit_penalty_eur": breakdown.import_limit_penalty_eur,
        "comfort_penalty_eur": breakdown.comfort_penalty_eur,
        "protection_penalty_eur": breakdown.protection_penalty_eur,
        "heat_terminal_eur": breakdown.heat_terminal_eur,
        "total_eur": breakdown.total_eur,
    }
    if any(target is not None for target in task.objective.reserve_targets):
        # Only with a reserve, so the objective of other plans stays as it was.
        parts["reserve_penalty_eur"] = breakdown.reserve_penalty_eur
    return PlanningOutcome(
        task=task,
        plan=plan,
        result=result,
        breakdown=breakdown,
        objective={k: float(v) for k, v in parts.items()},
        start_objective_eur=float(start_breakdown.total_eur),
        statistics=statistics,
        warm_started=warm_started,
        terminal_value=terminal_value,
        warnings=(*task.warnings, *vehicle_target_warnings(task, result)),
    )


@dataclass(frozen=True, slots=True, eq=False)
class Ohmrakel42Result:
    """The result of an OHMRAKEL42 run.

    Attributes:
        outcome: The best plan with its simulation, objective and reports.
        warm_start: The plan the next run starts from.
    """

    outcome: PlanningOutcome
    warm_start: WarmStart
