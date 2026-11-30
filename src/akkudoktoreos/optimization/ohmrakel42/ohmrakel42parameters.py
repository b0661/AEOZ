"""The optimization parameters of OHMRAKEL42: everything a run needs.

``PlanningTask`` is the planning problem with its objective and search settings and the names
of its devices; ``Ohmrakel42Parameters`` adds the plan of the last run and what this run plans
first.
"""

from dataclasses import dataclass, field
from typing import Any, Optional

from akkudoktoreos.optimization.ohmrakel42.devices.ohmrakel42thermal import (
    ThermalParams,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42grid import (
    Forecasts,
    TimeGrid,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42objective import ObjectiveSettings
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42problem import (
    Plan,
    PlanningProblem,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42report import PlanningWarning
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42searchspace import (
    SearchSettings,
    SearchSpace,
)
from akkudoktoreos.thermal.thermalmodels import ThermalComfortBand
from akkudoktoreos.utils.datetimeutil import DateTime


@dataclass(frozen=True, slots=True, eq=False)
class ThermalDeviceInfo:
    """A thermal device of the problem with what the solution needs to describe its plan.

    Attributes:
        source_id: Device id of the heat source.
        zone_id: Id of the thermal zone it heats.
        params: The device of the planning problem.
        bands: Comfort band per slot (minimum, target, maximum room temperature).
        comfort_eur_per_kh: Price of a Kelvin hour outside the comfort band.
        protection_eur_per_kh: Additional price of a Kelvin hour below the protection minimum.
    """

    source_id: str
    zone_id: str
    params: ThermalParams
    bands: tuple[ThermalComfortBand, ...]
    comfort_eur_per_kh: float
    protection_eur_per_kh: float


@dataclass(frozen=True, slots=True, eq=False)
class PlanningTask:
    """A planning task with its objective, search settings and the names of its devices.

    Attributes:
        problem: The given data: grid, forecasts, devices, grid connection.
        objective: Weights and targets of the objective.
        search: Control levels and effort limits of the search.
        space: Start slots the appliances may use.
        grid: The time grid (start of slot 0, interval, horizon).
        forecasts: The forecast series as read (control horizon plus tail, slot 0 not reduced).
        battery_ids: Device ids of the batteries, in plan order.
        vehicle_ids: Device ids of the vehicles.
        inverter_ids: Device ids of the inverters.
        appliance_ids: Device ids of the appliances.
        appliance_pinned_end_slots: First slot after the run in progress of each appliance (0 none).
        thermal: The thermal devices with the comfort bands they were built from.
        warnings: Parts the request left out or adjusted (heat pumps that could not be set up,
            a vehicle deadline moved to the first slot), copied into the solution.
    """

    problem: PlanningProblem
    objective: ObjectiveSettings
    search: SearchSettings
    space: SearchSpace
    grid: TimeGrid
    forecasts: Forecasts
    battery_ids: tuple[str, ...] = ()
    vehicle_ids: tuple[str, ...] = ()
    inverter_ids: tuple[str, ...] = ()
    appliance_ids: tuple[str, ...] = ()
    appliance_pinned_end_slots: tuple[int, ...] = ()
    thermal: tuple[ThermalDeviceInfo, ...] = field(default_factory=tuple)
    warnings: tuple[PlanningWarning, ...] = ()


@dataclass(frozen=True, slots=True, eq=False)
class WarmStart:
    """The plan of the last run, kept to start the next one from.

    Attributes:
        plan: The plan.
        start: Start of its slot 0.
        interval_seconds: Slot duration [s].
        signature: Devices and number of slots the plan belongs to.
    """

    plan: Plan
    start: DateTime
    interval_seconds: int
    signature: tuple[Any, ...]


@dataclass(frozen=True, slots=True, eq=False)
class Ohmrakel42Parameters:
    """The optimization parameters of one OHMRAKEL42 run.

    Attributes:
        task: The planning task.
        warm_start: The plan of the last run, moved by the elapsed slots as start plan.
        changed_devices: Ids of devices an event concerns; they are planned first.
        plan_ttl_seconds: Lease of the thermal plans [s].
    """

    task: PlanningTask
    warm_start: Optional[WarmStart] = None
    changed_devices: tuple[str, ...] = ()
    plan_ttl_seconds: int = 1800
