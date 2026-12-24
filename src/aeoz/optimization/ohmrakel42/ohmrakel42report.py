"""What a run reports besides the plan: warnings and the valuation of the tail.

Frozen dataclasses of the run; ``ohmrakel42api`` renders them as the response models of the
solution endpoint with the same field names.
"""

from dataclasses import dataclass
from typing import Optional

# Code of the warning for a heat source that is left out of the planning.
THERMAL_NOT_PLANNED = "thermal_not_planned"

# Code of the warning for a heat plan that the solver could not compute.
THERMAL_HEAT_PLAN_FAILED = "thermal_heat_plan_failed"

# Code of the warning for a room that falls below its protection minimum in the plan.
THERMAL_PROTECTION_VIOLATED = "thermal_protection_violated"

# Codes of the warnings for an appliance of which no run or not all cycles are planned.
APPLIANCE_NOT_PLANNED = "appliance_not_planned"
APPLIANCE_CYCLES_REDUCED = "appliance_cycles_reduced"
APPLIANCE_RULE_STRICT = "appliance_rule_strict"
APPLIANCE_COUNT_INVALID = "appliance_count_invalid"

# Code of the warning for a vehicle whose target the plan cannot reach.
VEHICLE_TARGET_UNREACHABLE = "vehicle_target_unreachable"

# Code of the warning for predictions that could not be updated; the plan uses those held.
PREDICTION_UPDATE_FAILED = "prediction_update_failed"


@dataclass(frozen=True, slots=True)
class PlanningWarning:
    """A part of the planning that was left out, degraded or adjusted.

    See ``ohmrakel42api.Ohmrakel42Warning`` for the codes.

    Attributes:
        code: Stable identifier of the kind of note.
        message: Cause in plain words.
        devices: Device ids concerned.
    """

    code: str
    message: str
    devices: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TailPlanSlot:
    """One slot of the battery path in the tail after the control horizon.

    The fields are those of the tail plan of the former optimizer; ``hour_from_start`` counts
    from the start of the control horizon's slot 0. ``load_wh`` includes the expected load of the
    appliances and of the planned heat pumps.
    """

    slot: int
    hour_from_start: float
    action: str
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
    alternative_action: str = ""
    decision_margin_euro: float = 0.0


@dataclass(frozen=True, slots=True)
class TailDiagnostics:
    """Figures of the forecast tail the value curve was solved on."""

    slots: int = 0
    slot_hours: float = 0.0
    soc_grid_points: int = 0
    min_import_price_euro_per_kwh: float = 0.0
    max_import_price_euro_per_kwh: float = 0.0
    min_feed_in_tariff_euro_per_kwh: float = 0.0
    max_feed_in_tariff_euro_per_kwh: float = 0.0
    negative_import_price_slots: int = 0
    positive_battery_export_slots: int = 0


@dataclass(frozen=True, slots=True)
class TerminalValueCurveReport:
    """The value of the battery energy at the control end, per energy level."""

    energy_wh: tuple[float, ...]
    value_euro: tuple[float, ...]
    operating_value_euro: tuple[float, ...]
    continuation_value_euro: tuple[float, ...]
    marginal_euro_per_kwh: tuple[float, ...]
    residual_energy_wh: float
    window_slots: int


@dataclass(frozen=True, slots=True)
class TerminalValueReport:
    """Valuation of the battery energy at the end of the control horizon.

    The names are those of ``terminal_value`` of the former optimizer. ``tail_plan`` is the
    battery path in the tail after the control horizon, derived from the value curve; it stays
    empty without a tail (``effective_tail_hours`` is 0), and ``reason`` then says why the tail
    is shorter than requested.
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
    curve: Optional[TerminalValueCurveReport] = None
    continuation_curve: Optional[TerminalValueCurveReport] = None
    tail_diagnostics: Optional[TailDiagnostics] = None
    tail_plan: tuple[TailPlanSlot, ...] = ()
    reason: str = ""
