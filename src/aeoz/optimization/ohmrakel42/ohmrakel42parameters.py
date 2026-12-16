"""The optimization parameters of OHMRAKEL42: everything a run needs.

``PlanningTask`` is the planning problem with its objective and search settings and the names
of its devices; ``Ohmrakel42Parameters`` adds the plan of the last run and what this run plans
first.

``parameters_to_dict()`` and ``parameters_from_dict()`` turn the parameters into plain JSON
values and back, losslessly, for replay files: a run reproduces from them alone.
"""

import dataclasses
import math
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Optional, Union

import numpy as np

from aeoz.optimization.ohmrakel42.devices.ohmrakel42thermal import (
    ThermalParams,
)
from aeoz.optimization.ohmrakel42.ohmrakel42grid import (
    Forecasts,
    TimeGrid,
)
from aeoz.optimization.ohmrakel42.ohmrakel42objective import ObjectiveSettings
from aeoz.optimization.ohmrakel42.ohmrakel42problem import (
    Plan,
    PlanningProblem,
)
from aeoz.optimization.ohmrakel42.ohmrakel42report import PlanningWarning
from aeoz.optimization.ohmrakel42.ohmrakel42searchspace import (
    SearchSettings,
    SearchSpace,
)
from aeoz.thermal.thermalmodels import ThermalComfortBand
from aeoz.utils.datetimeutil import DateTime, to_datetime

# A run that starts at most this many seconds after its slot began counts as started at the
# slot start: windows, earliest start and deadline are checked from the slot start. A planning
# begins a little after its slot, and the plan is dispatched at its end.
START_GRACE_SECONDS = 120.0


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
        presence_probability: Forecast probability per slot, possibly missing.
        presence_comfort_weight: Presence probability used to price comfort, including safety
            overrides.
    """

    source_id: str
    zone_id: str
    params: ThermalParams
    bands: tuple[ThermalComfortBand, ...]
    comfort_eur_per_kh: float
    protection_eur_per_kh: float
    presence_probability: Optional[tuple[Optional[float], ...]] = None
    presence_comfort_weight: Optional[np.ndarray] = None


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
        appliance_run_seconds: Duration of one run of each appliance [s]; a run can end within
            its last slot.
        appliance_pinned_end_times: Expected end of the run in progress of each appliance, None
            without one.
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
    appliance_run_seconds: tuple[float, ...] = ()
    appliance_pinned_end_times: tuple[Optional[DateTime], ...] = ()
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


# ----------------------------------------------------------------------------------------------
# Replay files
# ----------------------------------------------------------------------------------------------

# Version of the layout ``parameters_to_dict()`` writes.
REPLAY_FORMAT = 1

# Non-finite floats, which JSON has no numbers for.
_NON_FINITE = {"nan": math.nan, "inf": math.inf, "-inf": -math.inf}


def parameters_to_dict(parameters: Ohmrakel42Parameters) -> dict[str, Any]:
    """Serialize the parameters into plain JSON values, e.g. for a replay file.

    The layout follows the dataclasses field by field: arrays keep their dtype and shape,
    date-times their named time zone, non-finite floats become ``"nan"``, ``"inf"`` or
    ``"-inf"``. Caches (fields not set by the constructor) are left out.

    Args:
        parameters: The parameters to serialize.

    Returns:
        A dictionary that ``parameters_from_dict()`` turns back into the same parameters.
    """
    return {"format": REPLAY_FORMAT, "parameters": _encode(parameters, Ohmrakel42Parameters)}


def parameters_from_dict(data: Mapping[str, Any]) -> Ohmrakel42Parameters:
    """Deserialize parameters written by ``parameters_to_dict()``.

    Args:
        data: The serialized parameters.

    Returns:
        The parameters.

    Raises:
        ValueError: For a layout of another format version.
    """
    if data.get("format") != REPLAY_FORMAT:
        raise ValueError(
            f"Replay format {data.get('format')!r} is not supported; expected {REPLAY_FORMAT}."
        )
    return _decode(data["parameters"], Ohmrakel42Parameters)


def _float_to_json(value: float) -> Union[float, str]:
    if math.isfinite(value):
        return value
    return "nan" if math.isnan(value) else ("inf" if value > 0 else "-inf")


def _float_from_json(value: Union[float, int, str]) -> float:
    return _NON_FINITE[value] if isinstance(value, str) else float(value)


def _optional_of(tp: Any) -> Any:
    """Return ``X`` of ``Optional[X]``; other unions have no replay encoding."""
    members = [arg for arg in typing.get_args(tp) if arg is not type(None)]
    if len(members) != 1:
        raise TypeError(f"No replay encoding for the union {tp!r}.")
    return members[0]


def _encode(value: Any, tp: Any) -> Any:
    """Encode ``value`` of the declared type ``tp`` into JSON values."""
    if value is None:
        return None
    origin = typing.get_origin(tp)
    if origin is Union:
        return _encode(value, _optional_of(tp))
    if tp is Any:
        return _encode_any(value)
    if origin is tuple:
        args = typing.get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return [_encode(item, args[0]) for item in value]
        return [_encode(item, arg) for item, arg in zip(value, args, strict=True)]
    if origin is typing.Literal:
        return value
    if tp is np.ndarray:
        array = np.asarray(value)
        flat = array.ravel().tolist()
        if array.dtype.kind == "f":
            flat = [_float_to_json(item) for item in flat]
        return {"dtype": array.dtype.str, "shape": list(array.shape), "data": flat}
    if isinstance(tp, type) and issubclass(tp, DateTime):
        # The offset alone would lose daylight saving time; keep the named zone as well.
        zone = value.timezone_name
        return {"datetime": to_datetime(value, as_string=True, in_timezone=zone), "timezone": zone}
    if dataclasses.is_dataclass(tp):
        hints = typing.get_type_hints(tp)
        return {
            f.name: _encode(getattr(value, f.name), hints[f.name])
            for f in dataclasses.fields(tp)
            if f.init
        }
    if hasattr(tp, "model_dump"):  # a shared Pydantic model, e.g. ThermalComfortBand
        return value.model_dump(mode="json")
    if tp is float:
        return _float_to_json(float(value))
    if tp in (int, bool, str):
        return tp(value)
    raise TypeError(f"No replay encoding for type {tp!r}.")


def _decode(data: Any, tp: Any) -> Any:
    """Decode JSON values written by ``_encode`` into the declared type ``tp``."""
    if data is None:
        return None
    origin = typing.get_origin(tp)
    if origin is Union:
        return _decode(data, _optional_of(tp))
    if tp is Any:
        return _decode_any(data)
    if origin is tuple:
        args = typing.get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(item, args[0]) for item in data)
        return tuple(_decode(item, arg) for item, arg in zip(data, args, strict=True))
    if origin is typing.Literal:
        return data
    if tp is np.ndarray:
        dtype = np.dtype(data["dtype"])
        flat = data["data"]
        if dtype.kind == "f":
            flat = [_float_from_json(item) for item in flat]
        return np.asarray(flat, dtype=dtype).reshape(data["shape"])
    if isinstance(tp, type) and issubclass(tp, DateTime):
        return to_datetime(data["datetime"], in_timezone=data["timezone"])
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        hints = typing.get_type_hints(tp)
        return tp(
            **{
                f.name: _decode(data[f.name], hints[f.name])
                for f in dataclasses.fields(tp)
                if f.init
            }
        )
    if hasattr(tp, "model_validate"):
        return tp.model_validate(data)
    if tp is float:
        return _float_from_json(data)
    if tp in (int, bool, str):
        return tp(data)
    raise TypeError(f"No replay decoding for type {tp!r}.")


def _encode_any(value: Any) -> Any:
    """Encode an untyped value (the warm start's signature): nested tuples of plain values."""
    if isinstance(value, (tuple, list)):
        return [_encode_any(item) for item in value]
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    if isinstance(value, (float, np.floating)):
        return _float_to_json(float(value))
    if isinstance(value, np.integer):
        return int(value)
    raise TypeError(f"No replay encoding for the untyped value {value!r}.")


def _decode_any(data: Any) -> Any:
    """Decode an untyped value: lists become tuples again."""
    if isinstance(data, list):
        return tuple(_decode_any(item) for item in data)
    return data
