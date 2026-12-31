"""The electrical devices of a planning request: batteries, vehicles, inverters, appliances.

Every configured house battery, electric vehicle and inverter is taken over (the inverter is
assigned to its battery by ``battery_id``); the former optimizer accepted one of each. The
state of charge comes from the request or from a fresh measurement; where neither exists the
device starts at 0 % and a warning says so (as the former optimizer did).
"""

import itertools
import math
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any, Iterable, NamedTuple, Optional, Sequence

import numpy as np
import pandas as pd
from loguru import logger

from aeoz.core.coreabc import (
    ConfigMixin,
    MeasurementMixin,
)
from aeoz.devices.devicesabc import ApplianceOperationMode, BatteryOperationMode
from aeoz.devices.settings.batteryresolution import BatteryOperatingParameters
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.devices.settings.homeappliancesettings import (
    HomeApplianceCommonSettings,
)
from aeoz.devices.settings.inverterresolution import (
    InverterOperatingParameters,
)
from aeoz.devices.settings.invertersettings import InverterCommonSettings
from aeoz.optimization.ohmrakel42.devices.ohmrakel42appliance import (
    ApplianceParams,
)
from aeoz.optimization.ohmrakel42.devices.ohmrakel42inverter import (
    InverterParams,
)
from aeoz.optimization.ohmrakel42.devices.ohmrakel42storage import (
    DEFAULT_CHARGE_RATES,
    StorageParams,
)
from aeoz.optimization.ohmrakel42.ohmrakel42grid import TimeGrid
from aeoz.optimization.ohmrakel42.ohmrakel42objective import (
    FullChargeTarget,
    ReserveTargets,
    VehicleTarget,
)
from aeoz.optimization.ohmrakel42.ohmrakel42report import (
    APPLIANCE_COUNT_INVALID,
    APPLIANCE_CYCLES_REDUCED,
    APPLIANCE_NOT_PLANNED,
    APPLIANCE_RULE_STRICT,
    PlanningWarning,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42prepareappliancehistory import (
    MAX_EXACT_APPLIANCES,
    MAX_EXACT_CYCLES,
    OpenOrders,
    count_of_day,
    run_ends,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42prepareappliances import (
    AppliancePlanInput,
    ApplianceTimes,
    daily_run_has_no_room,
    plan_appliance,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparefullcharge import (
    completion_counter_deadline,
    enforced_full_charge_deadline,
    full_charge_deadline,
    full_charge_held_since,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparereserve import (
    default_reserve_time_windows,
    reserve_load_margin_wh,
    reserve_targets,
    reserve_window_percent,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparethermal import (
    SYSTEM_ERRORS,
)
from aeoz.optimization.preparationlog import report_preparation_issue
from aeoz.utils.datetimeutil import (
    DateTime,
    start_of_day,
    to_datetime,
)

# Problems the preparation meets go to the preparation log and to the application log.
_report = partial(report_preparation_issue, log_prefix="OHMRAKEL42: ")

# Codes of the warnings for a storage whose state of charge is unknown and assumed to be 0 %.
BATTERY_SOC_MISSING = "battery_soc_missing"
VEHICLE_SOC_MISSING = "vehicle_soc_missing"

# Code of the warning for a vehicle deadline that was moved to the first slot.
VEHICLE_DEADLINE_ADJUSTED = "vehicle_deadline_adjusted"

# Code of the warning for an inverter whose profile allows no power, e.g. because it is too hot.
INVERTER_NO_POWER = "inverter_no_power"

# How far back the latest "run started" report of a home appliance is looked up.
RUN_STARTED_LOOKBACK_HOURS = 48


# The names the results of the house are published under, per table: the controls of the
# plan, the columns of the optimization solution and those of its prediction frame.
HOUSE_OUTPUT_NAMES: dict[str, tuple[str, ...]] = {
    "controls": (),
    "solution": (
        "date_time",
        "load_energy_wh",
        "grid_feedin_energy_wh",
        "grid_consumption_energy_wh",
        "costs_amt",
        "revenue_amt",
        "losses_energy_wh",
        "genetic_ac_charge_factor",
        "genetic_dc_charge_factor",
        "genetic_discharge_allowed_factor",
        "genetic_battery_grid_export_allowed_factor",
        "genetic_ev_charge_factor",
    ),
    "prediction": (
        "date_time",
        "pvforecast_ac_energy_wh",
        "loadforecast_energy_wh",
        "elec_price_amt_kwh",
        "feed_in_tariff_amt_kwh",
        "weather_air_temp_celcius",
    ),
}


def device_output_names(group: str, device_id: str) -> dict[str, tuple[str, ...]]:
    """Return the names the results of a device are published under, per table.

    Args:
        group: The device group in ``devices``: ``batteries``, ``electric_vehicles``,
            ``home_appliances`` or ``heat_sources``; any other group publishes nothing.
        device_id: The id of the device.

    Returns:
        The names per table, with the tables of ``HOUSE_OUTPUT_NAMES``.
    """

    def modes(all_modes: Any) -> tuple[str, ...]:
        return tuple(
            f"{device_id}_{mode.lower()}_{part}"
            for mode in all_modes
            for part in ("op_mode", "op_factor")
        )

    def own(*parts: str) -> tuple[str, ...]:
        return tuple(f"{device_id}_{part}" for part in parts)

    names: dict[str, tuple[str, ...]] = {"controls": (), "solution": (), "prediction": ()}
    if group == "batteries":
        names["controls"] = own("grid_charge", "discharge_limit", "pv_charge", "export")
        names["solution"] = own("soc_factor") + modes(BatteryOperationMode)
    elif group == "electric_vehicles":
        names["controls"] = own("charge")
        names["solution"] = own("soc_factor", "energy_wh") + modes(BatteryOperationMode)
    elif group == "home_appliances":
        names["controls"] = own("starts")
        names["solution"] = own("energy_wh") + modes(ApplianceOperationMode)
    elif group == "heat_sources":
        names["controls"] = own("heat_w")
        names["prediction"] = own(
            "planned_heat_w",
            "presence_probability",
            "presence_comfort_weight",
            "planned_electric_w",
            "room_temperature_c",
        )
    return names


def storage_params(
    device: BatteriesCommonSettings,
    operating_parameters: Optional[BatteryOperatingParameters],
    use_profile_tables: bool,
    *,
    initial_soc_percentage: float,
    is_vehicle: bool = False,
) -> StorageParams:
    """Return the storage parameters of a battery or an electric vehicle.

    Args:
        device: The battery or vehicle settings.
        operating_parameters: Resolved snapshot to convert, e.g. from
            ``resolve_current_operating_parameters_or_defaults``.
        use_profile_tables: Whether to add the SoC dependent power limits and efficiency
            curves of the profile (False for a snapshot resolved without profile).
        initial_soc_percentage: State of charge at the start of the horizon [%].
        is_vehicle: Convert an electric vehicle: it has no minimum state of charge (the
            configured minimum is its charge target, see ``VehicleTarget``), no storage
            cost and no discharging.

    Returns:
        The storage parameters.

    Raises:
        BatteryResolutionError: See ``resolve_operating_parameters``.
    """
    p, profile = device.snapshot_with_profile(operating_parameters, use_profile_tables)
    power = device.power_and_efficiency_fields(p, profile)

    def table(values: Optional[list[float]]) -> Optional[tuple[float, ...]]:
        return None if values is None else tuple(float(v) for v in values)

    def curve(
        points: Optional[list[tuple[float, float]]],
    ) -> Optional[tuple[tuple[float, float], ...]]:
        return None if points is None else tuple((float(a), float(b)) for a, b in points)

    max_charge = power["max_charge_power_w"]
    max_charge = float(p.capacity_wh) if max_charge is None else float(max_charge)
    max_discharge = power.get("max_discharge_power_w")
    rates = (
        tuple(float(r) for r in np.unique(np.asarray(device.charge_rates, dtype=float)))
        if device.charge_rates is not None and len(device.charge_rates)
        else DEFAULT_CHARGE_RATES
    )
    # Levels the device cannot run are no choice of the plan (0 = no charging stays).
    least_w = device.min_charge_power_w or 0.0
    rates = tuple(
        r for r in rates if r == 0.0 or (max_charge > 0.0 and r * max_charge >= least_w - 1e-6)
    ) or (0.0,)
    return StorageParams(
        capacity_wh=float(p.capacity_wh),
        initial_soc_pct=float(initial_soc_percentage),
        min_soc_pct=0.0 if is_vehicle else float(p.min_soc_percentage),
        max_soc_pct=float(p.max_soc_percentage),
        charging_efficiency=float(p.charging_efficiency),
        discharging_efficiency=float(p.discharging_efficiency),
        max_charge_power_w=max_charge,
        max_discharge_power_w=max_charge if max_discharge is None else float(max_discharge),
        lcos_per_kwh=0.0 if is_vehicle else float(device.levelized_cost_of_storage_amt_kwh),
        charge_rates=rates,
        peak_shaving=device.adapter_supports_peak_shaving and not is_vehicle,
        charge_power_step_w=device.charge_power_step_w,
        charge_power_limit_w_by_soc=table(power.get("charge_power_limit_w_by_soc")),
        discharge_power_limit_w_by_soc=table(power.get("discharge_power_limit_w_by_soc")),
        charging_efficiency_curve=curve(power.get("charging_efficiency_curve")),
        discharging_efficiency_curve=curve(power.get("discharging_efficiency_curve")),
        is_vehicle=is_vehicle,
    )


def inverter_params(
    device: InverterCommonSettings,
    operating_parameters: Optional[InverterOperatingParameters] = None,
    battery_index: Optional[int] = None,
) -> InverterParams:
    """Return the inverter parameters.

    Args:
        device: The inverter settings.
        operating_parameters: Resolved snapshot to convert, e.g. from
            ``resolve_current_operating_parameters_or_defaults``. None resolves at the
            reference operating point.
        battery_index: Index of the attached battery in the list of batteries of the plan,
            None for an inverter without battery.

    Returns:
        The inverter parameters.

    Raises:
        InverterResolutionError: If the snapshot is resolved here and the inverter cannot
            be resolved.
    """
    p = operating_parameters or device.resolve_operating_parameters()

    def curve(points: Any) -> Optional[tuple[tuple[float, float], ...]]:
        return tuple((float(a), float(b)) for a, b in points) if points else None

    return InverterParams(
        max_power_w=float(p.max_power_w),
        battery_index=battery_index,
        dc_to_ac_efficiency=float(p.dc_to_ac_efficiency),
        ac_to_dc_efficiency=float(p.ac_to_dc_efficiency),
        dc_to_ac_efficiency_curve=curve(p.dc_to_ac_efficiency_curve),
        ac_to_dc_efficiency_curve=curve(p.ac_to_dc_efficiency_curve),
        max_ac_charge_power_w=p.max_ac_charge_power_w,
        ac_charge_limits_total_charge=p.ac_charge_limits_total_charge,
        standby_power_w=p.standby_power_w,
        dc_to_ac_efficiency_reference_load_fraction=float(
            device.dc_to_ac_efficiency_reference_load_fraction
        ),
    )


class FullChargeDue(NamedTuple):
    """A periodic full charge of a battery that is due within the horizon.

    Attributes:
        target_pct: State of charge to lift the upper limit to [%].
        enforced: The enforced target with its deadline slot and hold window, None where grid
            charging is not allowed for it and PV surplus only may fill the battery.
        hold_slots: Slots from slot 0 in which a full charge that waits for its completion
            counter is held (0: none).
    """

    target_pct: float
    enforced: Optional[FullChargeTarget]
    hold_slots: int


# How far beyond the age limit an outdated SoC measurement is looked up, only to name its age.
OUTDATED_SOC_LOOKBACK_HOURS = 24


@dataclass
class ElectricDevices:
    """The electrical devices of the planning problem, in plan order.

    Attributes:
        batteries: House batteries.
        battery_ids: Their device ids.
        vehicles: Electric vehicles.
        vehicle_ids: Their device ids.
        inverters: Inverters, each attached to its battery by index.
        inverter_ids: Their device ids.
        appliances: Parameters of the household appliances.
        appliance_inputs: Their runs and allowed start slots.
        appliance_ids: Their device ids.
        vehicle_targets: Charge target per vehicle (None where none is active).
        full_charge_targets: Periodic full charge per battery (None where not due).
        reserve_targets: Reserve for unplanned consumption per battery (None where it has none
            or no reserve window lies in the control horizon, and with ``reserve_mode =
            "load_margin"``); set by ``apply_battery_reserves``.
        load_margin_wh: Load per control slot that stands for the reserves of the batteries
            with ``reserve_mode = "load_margin"`` [Wh]; empty without such a battery. Slot 0
            holds the part still ahead. Set by ``apply_battery_reserves``.
        battery_settings: Settings behind the batteries (for the search levels).
        vehicle_settings: Settings behind the vehicles.
        charge_rates: Positive grid charge levels of the batteries together, ascending, see
            ``pooled_charge_rates``.
        warnings: Notes on inputs that were replaced or adjusted while resolving.
        no_inverter: No inverter is configured or resolvable: grid energy only, PV is 0.
    """

    batteries: list[StorageParams] = field(default_factory=list)
    battery_ids: list[str] = field(default_factory=list)
    vehicles: list[StorageParams] = field(default_factory=list)
    vehicle_ids: list[str] = field(default_factory=list)
    inverters: list[InverterParams] = field(default_factory=list)
    inverter_ids: list[str] = field(default_factory=list)
    appliances: list[ApplianceParams] = field(default_factory=list)
    appliance_inputs: list[AppliancePlanInput] = field(default_factory=list)
    appliance_ids: list[str] = field(default_factory=list)
    vehicle_targets: list[Optional[VehicleTarget]] = field(default_factory=list)
    full_charge_targets: list[Optional[FullChargeTarget]] = field(default_factory=list)
    reserve_targets: list[Optional[ReserveTargets]] = field(default_factory=list)
    load_margin_wh: list[float] = field(default_factory=list)
    battery_settings: list[BatteriesCommonSettings] = field(default_factory=list)
    vehicle_settings: list[BatteriesCommonSettings] = field(default_factory=list)
    charge_rates: tuple[float, ...] = (1.0,)
    warnings: list[PlanningWarning] = field(default_factory=list)
    no_inverter: bool = False


def pooled_charge_rates(batteries: Sequence[StorageParams]) -> tuple[float, ...]:
    """Return the positive grid charge levels of all batteries together, ascending.

    Batteries with the same levels give these. Otherwise each battery takes its highest level up
    to the common one, so the batteries together never charge at a power that one of them may not
    have. Empty if no battery may charge from the grid.
    """
    own = [sorted({r for r in unit.charge_rates if r > 0.0}) for unit in batteries]
    common = sorted({rate for rates in own for rate in rates})
    power_w = sum(unit.max_charge_power_w for unit in batteries)
    if power_w <= 0.0 or all(rates == common for rates in own):
        return tuple(common)
    pooled = {
        sum(
            unit.max_charge_power_w * max((r for r in rates if r <= level), default=0.0)
            for unit, rates in zip(batteries, own, strict=True)
        )
        / power_w
        for level in common
    }
    return tuple(sorted(rate for rate in pooled if rate > 0.0))


def configured_devices(config: Any) -> dict[str, list[Any]]:
    """Return the configured device groups within their maxima, with unique ids.

    Devices beyond a group's configured maximum, devices whose id an earlier device already
    uses and devices whose results would overwrite those of an earlier device or of the house
    are left out, with an error log (the parameters are always valid).

    Args:
        config: The configuration.

    Returns:
        The device settings per group.
    """
    devices = config.devices
    groups: dict[str, list[Any]] = {}
    for name in ("batteries", "electric_vehicles", "inverters", "home_appliances"):
        entries = list((getattr(devices, name) or {}).values())
        maximum = getattr(devices, "max_" + name)
        if maximum is not None and len(entries) > maximum:
            _report(
                "ERROR",
                f"devices.{name}",
                f"devices.{name} holds {len(entries)} devices, max_{name} {maximum}.",
                parameter=f"max_{name}",
                consequence=f"Left out: {[device.device_id for device in entries[maximum:]]}.",
            )
            entries = entries[:maximum]
        groups[name] = entries
    groups["heat_sources"] = list((devices.heat_sources or {}).values())
    seen: set[str] = set()
    for name, entries in groups.items():
        unique = []
        for device in entries:
            if device.device_id in seen:
                _report(
                    "ERROR",
                    f"devices.{name}.{device.device_id}",
                    f"Device id {device.device_id!r} is used more than once.",
                    parameter="device_id",
                    consequence=f"The {name} entry is left out.",
                )
                continue
            seen.add(device.device_id)
            unique.append(device)
        groups[name] = unique
    return _without_overwriting_outputs(groups)


def _without_overwriting_outputs(groups: dict[str, list[Any]]) -> dict[str, list[Any]]:
    """Return the device groups without devices whose results would overwrite others.

    Battery ``bat`` and vehicle ``bat_grid``, for example, both publish the control
    ``bat_grid_charge``. The later device in the order of the planning (batteries, vehicles,
    appliances, heat sources) is left out, with an error log.
    """
    owners: dict[str, dict[str, str]] = {
        table: dict.fromkeys(names, "") for table, names in HOUSE_OUTPUT_NAMES.items()
    }
    order = ("batteries", "electric_vehicles", "inverters", "home_appliances", "heat_sources")
    for name in sorted(groups, key=lambda group: order.index(group) if group in order else 99):
        kept = []
        for device in groups[name]:
            names = device_output_names(name, device.device_id)
            clash = next(
                (
                    (table, output)
                    for table, outputs in names.items()
                    for output in outputs
                    if output in owners[table]
                ),
                None,
            )
            if clash is not None:
                other = owners[clash[0]][clash[1]]
                _report(
                    "ERROR",
                    f"devices.{name}.{device.device_id}",
                    f"The results of device {device.device_id!r} would overwrite those of "
                    + (f"device {other!r}" if other else "the house")
                    + f": the name {clash[1]!r} is not unique. Change a device id.",
                    parameter="device_id",
                    consequence=f"The {name} entry is left out.",
                )
                continue
            for table, outputs in names.items():
                owners[table].update(dict.fromkeys(outputs, device.device_id))
            kept.append(device)
        groups[name] = kept
    return groups


def _seconds(value: Any) -> float:
    """Return a reported value as a number, NaN if it is none or too large."""
    try:
        return float(value)
    except (OverflowError, TypeError, ValueError):
        return math.nan


def latest_value(
    dates: list[Any], values: list[Any], observation: DateTime
) -> Optional[tuple[Any, Any]]:
    """Return the newest record at or before the observation that carries a value, else None."""
    samples = [
        (date, value)
        for date, value in zip(dates, values)
        if date.timestamp() <= observation.timestamp() and value is not None and value is not pd.NA
    ]
    if not samples:
        return None
    return max(samples, key=lambda sample: sample[0].timestamp())


def battery_reserve(
    device: BatteriesCommonSettings,
    unit: StorageParams,
    grid: TimeGrid,
    import_price_per_wh: Optional[Iterable[float]],
) -> Optional[ReserveTargets]:
    """Return the reserve for unplanned consumption of a battery in this run.

    The reserve is kept within the state of charge range of the resolved battery (the profile
    may narrow the configured one).

    Args:
        device: The battery settings.
        unit: The resolved battery.
        grid: Time grid of the planning.
        import_price_per_wh: Import price per slot from slot 0 [EUR/Wh]; lets a reserve that was
            used inside its window refill at the cheapest price (``reserve_targets``).

    Returns:
        The reserve, None without a reserve or without a reserve window in the control horizon.
    """
    windows = device.reserve_soc_time_windows
    reserve = device.reserve_soc_percentage
    if reserve is None and (
        windows is None or all(window.value is None for window in windows.windows)
    ):
        return None
    per_slot = reserve_window_percent(
        windows or default_reserve_time_windows(),
        None if reserve is None else float(reserve),
        grid.start,
        0,
        grid.control_slots,
        grid.interval_seconds,
    )
    in_window = [value is not None for value in per_slot]
    if not any(in_window):
        return None
    percent = [
        min(max(value, unit.min_soc_pct), unit.max_soc_pct) if value is not None else 0.0
        for value in per_slot
    ]
    targets = reserve_targets(
        percent,
        in_window,
        unit.initial_soc_pct,
        import_price_per_wh=import_price_per_wh,
        round_trip_efficiency=unit.charging_efficiency * unit.discharging_efficiency,
    )
    logger.debug(
        "Battery reserve of {}: {}-{}% in {} of {} slots; {} slots hold the start SoC.",
        device.device_id,
        min(value for value, inside in zip(percent, in_window) if inside),
        max(value for value, inside in zip(percent, in_window) if inside),
        sum(in_window),
        len(in_window),
        targets.relaxed_slots,
    )
    return targets


def battery_load_margin(
    device: BatteriesCommonSettings, unit: StorageParams, grid: TimeGrid
) -> list[float]:
    """Return the load per control slot that stands for the reserve of a battery [Wh].

    For ``reserve_mode = "load_margin"``: the energy between the minimum SoC and the reserve of
    the resolved battery, spread over the reserve windows ahead (``reserve_load_margin_wh``).

    Args:
        device: The battery settings.
        unit: The resolved battery.
        grid: Time grid of the planning.

    Returns:
        The margin per control slot; empty without a reserve or without a reserve window that
        begins after the run in the control horizon.
    """
    windows = device.reserve_soc_time_windows
    reserve = device.reserve_soc_percentage
    if reserve is None and (
        windows is None or all(window.value is None for window in windows.windows)
    ):
        return []
    margin = reserve_load_margin_wh(
        windows=windows or default_reserve_time_windows(),
        reserve_percent=None if reserve is None else float(reserve),
        min_soc_percent=unit.min_soc_pct,
        max_soc_percent=unit.max_soc_pct,
        capacity_wh=unit.capacity_wh,
        slot0_datetime=grid.start,
        start_slot=0,
        end_slot=grid.control_slots,
        slot_seconds=grid.interval_seconds,
        first_slot_fraction=grid.first_slot_fraction,
    )
    if not any(value > 0.0 for value in margin):
        return []
    logger.debug(
        "Battery reserve of {} as load margin: {:.0f} Wh in {} of {} slots.",
        device.device_id,
        sum(margin),
        sum(value > 0.0 for value in margin),
        len(margin),
    )
    return margin


def apply_battery_reserves(
    devices: ElectricDevices,
    grid: TimeGrid,
    import_price_per_wh: Optional[Iterable[float]],
) -> None:
    """Set the reserve for unplanned consumption of every battery; never fails.

    Planned discharge stops at the reserve (``StorageParams.discharge_floor_pct``), the battery
    itself does not. A battery with ``reserve_mode = "load_margin"`` gets no floor; its reserve
    is added to the load of the windows ahead instead (``ElectricDevices.load_margin_wh``). Runs once the import prices are known, which the resolution of the devices
    precedes. A reserve that cannot be computed is left out, with an error log.

    Args:
        devices: The resolved devices; their batteries and ``reserve_targets`` are updated.
        grid: Time grid of the planning.
        import_price_per_wh: Import price per slot from slot 0 [EUR/Wh].
    """
    for index, (device, unit) in enumerate(zip(devices.battery_settings, devices.batteries)):
        try:
            if device.reserve_mode == "load_margin":
                # The reserve is consumption the forecast may miss: no floor, no target.
                reserve = None
                margin = battery_load_margin(device, unit, grid)
                if margin:
                    held = devices.load_margin_wh or [0.0] * len(margin)
                    devices.load_margin_wh = [a + b for a, b in zip(held, margin)]
            else:
                reserve = battery_reserve(device, unit, grid, import_price_per_wh)
        except SYSTEM_ERRORS:
            raise
        except Exception as exc:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"Reserve of battery {device.device_id} cannot be computed: {exc}",
                parameter="reserve_soc_percentage",
                consequence="Planned without.",
            )
            reserve = None
        if reserve is not None:
            devices.batteries[index] = replace(unit, discharge_floor_pct=reserve.floor_percent)
        devices.reserve_targets[index] = reserve


class DeviceResolver(ConfigMixin, MeasurementMixin):
    """Resolve the electrical devices of one planning from configuration and measurements."""

    def __init__(
        self,
        grid: TimeGrid,
        soc: dict[str, float],
        vehicle_available: dict[str, list[bool]],
        max_age_seconds: int,
    ) -> None:
        """Prepare the resolver.

        Args:
            grid: Time grid of the planning.
            soc: State of charge per device id [%] that replaces the measurement.
            vehicle_available: Plugged in per slot (from slot 0) per vehicle id; a vehicle
                without an entry is plugged in all the time.
            max_age_seconds: Oldest SoC measurement that still counts [s].
        """
        self.grid = grid
        self.soc = soc
        self.vehicle_available = vehicle_available
        self.max_age_seconds = max_age_seconds
        self.warnings: list[PlanningWarning] = []
        self.many_appliances = False

    async def _soc(self, device: BatteriesCommonSettings, *, is_vehicle: bool = False) -> float:
        """Return the state of charge of a storage [%]: request, fresh measurement, else 0.

        Without either the storage is planned as empty, which is not a measurement: the cause is
        logged and reported as a ``battery_soc_missing`` or ``vehicle_soc_missing`` warning.
        """
        if device.device_id in self.soc:
            return self.soc[device.device_id]
        observation = self.grid.observation
        try:
            dates, values = await self.measurement.key_to_lists(
                key=device.measurement_key_soc_factor,
                start_datetime=observation.subtract(seconds=self.max_age_seconds),
                end_datetime=observation.add(seconds=1),
                dropna=False,
            )
            # A record without SoC (a meter reading stored by an adapter, pandas NA) must not
            # hide an older SoC within the age limit. An explicit NaN stays an invalid sample.
            latest = latest_value(dates, values, observation)
            if latest is None:
                raise ValueError(await self._no_fresh_soc_cause(device.measurement_key_soc_factor))
            date, value = latest
            age_seconds = observation.timestamp() - date.timestamp()
            if age_seconds > self.max_age_seconds:
                raise ValueError(self._outdated_soc_cause(age_seconds))
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"the measured value {value} is not a factor from 0 to 1")
            return float(value) * 100.0
        except (ValueError, KeyError) as exc:
            cause = "no measurement channel" if isinstance(exc, KeyError) else str(exc)
            message = (
                f"No usable fresh state of charge for {device.device_id}; it is planned as "
                f"0 % (not a measurement): {cause}."
            )
            _report(
                "ERROR",
                f"devices.{'electric_vehicles' if is_vehicle else 'batteries'}.{device.device_id}",
                message,
                parameter="measurement_key_soc_factor",
            )
            self.warnings.append(
                PlanningWarning(
                    code=VEHICLE_SOC_MISSING if is_vehicle else BATTERY_SOC_MISSING,
                    message=message,
                    devices=(device.device_id,),
                )
            )
            return 0

    def _outdated_soc_cause(self, age_seconds: float) -> str:
        """Name the age of the latest SoC measurement and the limit it exceeds."""
        return (
            f"the latest measurement is {math.ceil(age_seconds)} s old, limit "
            f"optimization.ohmrakel42.measurement_max_age_seconds = {self.max_age_seconds} s"
        )

    async def _no_fresh_soc_cause(self, key: str) -> str:
        """Say whether the latest SoC measurement is outdated or there is none at all."""
        observation = self.grid.observation
        lookback_seconds = self.max_age_seconds + OUTDATED_SOC_LOOKBACK_HOURS * 3600
        try:
            dates, values = await self._history(key, observation.subtract(seconds=lookback_seconds))
        except Exception as exc:
            # This read only words the warning: a storage error must not stop the planning.
            logger.warning(f"Cannot look up the latest SoC measurement of {key}: {exc}")
            return f"no measurement in the last {self.max_age_seconds} s"
        latest = latest_value(dates, values, observation)
        if latest is None:
            return f"no measurement in the last {lookback_seconds} s"
        return self._outdated_soc_cause(observation.timestamp() - latest[0].timestamp())

    async def _history(self, key: str, start: DateTime) -> tuple[list[Any], list[Any]]:
        """Return the measured values of ``key`` from ``start`` up to now, empty if unknown."""
        try:
            return await self.measurement.key_to_lists(
                key=key,
                start_datetime=start,
                end_datetime=self.grid.observation.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            return [], []

    async def _full_charge(
        self, device: BatteriesCommonSettings, soc_percentage: float
    ) -> Optional[FullChargeDue]:
        """Return the periodic full charge of a battery if one is due within the horizon.

        Args:
            device: The battery.
            soc_percentage: Its state of charge at the start of the horizon [%].

        Returns:
            None if none is due, else the due full charge.
        """
        policy = device.resolve_full_charge()
        interval_days = policy.interval_days
        if interval_days is None:
            return None
        grid = self.grid
        observation = grid.observation
        dates, values = await self._history(
            device.measurement_key_soc_factor,
            observation.subtract(days=math.ceil(interval_days)),
        )
        counter = device.full_charge_completion == "measurement"
        if counter:
            # One extra day, so that an increase right at the start of the interval is still
            # seen as an increase.
            counter_dates, counter_values = await self._history(
                device.measurement_key_full_charge_completed,
                observation.subtract(days=math.ceil(interval_days) + 1),
            )
            deadline = completion_counter_deadline(
                zip(counter_dates, counter_values),
                now=observation,
                interval_days=interval_days,
            )
            if deadline is None:
                _report(
                    "WARNING",
                    f"devices.batteries.{device.device_id}",
                    "No readings of the full charge completion counter "
                    f"{device.measurement_key_full_charge_completed} of {device.device_id}.",
                    parameter="measurement_key_full_charge_completed",
                    consequence="Counting the interval from the oldest state of charge sample.",
                )
                # A threshold above 100 % never counts a sample as full.
                deadline = full_charge_deadline(
                    zip(dates, values),
                    now=observation,
                    interval_days=interval_days,
                    detect_percentage=101,
                )
        else:
            deadline = full_charge_deadline(
                zip(dates, values),
                now=observation,
                interval_days=interval_days,
                detect_percentage=policy.detect_percentage,
            )
        if deadline is None:
            _report(
                "WARNING",
                f"devices.batteries.{device.device_id}",
                f"No state of charge history for {device.device_id}.",
                parameter="measurement_key_soc_factor",
                consequence="Cannot schedule its periodic full charge.",
            )
            return None
        horizon_end = grid.start.add(seconds=grid.control_slots * grid.interval_seconds)
        if deadline.timestamp() > horizon_end.timestamp():
            return None
        target = policy.soc_percentage
        if not device.full_charge_allow_grid:
            logger.info(
                "Periodic full charge of {} to {}% due by {}; PV surplus only.",
                device.device_id,
                target,
                deadline,
            )
            return FullChargeDue(target_pct=float(target), enforced=None, hold_slots=0)
        enforced = enforced_full_charge_deadline(deadline, observation)
        logger.info(
            "Periodic full charge of {} to {}% due by {}; enforced by {}.",
            device.device_id,
            target,
            deadline,
            enforced,
        )
        hold_until: Optional[DateTime] = None
        hold_hours = None
        if counter:
            hold_until, hold_hours = await self._full_charge_hold(
                device, policy.detect_percentage, soc_percentage
            )
            if hold_until is not None:
                logger.info(
                    "Holding the full charge of {} until {} at the earliest; waiting for {} to "
                    "increase.",
                    device.device_id,
                    hold_until,
                    device.measurement_key_full_charge_completed,
                )
        slot = min(max(self.grid.slot_of(enforced), 0), grid.control_slots)
        window = 0
        if hold_hours:
            window = min(
                math.ceil(hold_hours * 3600 / grid.interval_seconds - 1e-9), grid.control_slots
            )
        held = 0
        if hold_until is not None:
            seconds = hold_until.timestamp() - grid.start.timestamp()
            held = min(
                max(1, math.ceil(seconds / grid.interval_seconds - 1e-9)), grid.control_slots
            )
        return FullChargeDue(
            target_pct=float(target),
            enforced=FullChargeTarget(float(target), slot, window),
            hold_slots=held,
        )

    async def _full_charge_hold(
        self, device: BatteriesCommonSettings, detect_percentage: int, soc_percentage: float
    ) -> tuple[Optional[DateTime], Optional[float]]:
        """Return the hold of a full charge that waits for its completion counter.

        Returns:
            ``(hold_until, remaining_hold_hours)``. ``hold_until`` is None if the battery is
            not being held. ``remaining_hold_hours`` is the planning estimate still to go, None
            without an estimate.
        """
        observation = self.grid.observation
        estimate = device.full_charge_hold_hours
        if soc_percentage < detect_percentage:
            return None, estimate
        max_hold_hours = device.full_charge_max_hold_hours
        # One hour more than the limit, so that a run of full samples longer than the limit is
        # not cut at the window start.
        window_start = observation.subtract(seconds=round((max_hold_hours + 1) * 3600))
        dates, values = await self._history(device.measurement_key_soc_factor, window_start)
        started = full_charge_held_since(
            zip(dates, values),
            now=observation,
            detect_percentage=detect_percentage,
            window_start=window_start,
        )
        if started is None:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"No state of charge measurement of {device.device_id} since {window_start}; "
                "cannot check full_charge_max_hold_hours.",
                parameter="measurement_key_soc_factor",
                consequence="Its full charge is not held.",
            )
            return None, None
        held_hours = (observation.timestamp() - started.timestamp()) / 3600
        if held_hours >= max_hold_hours:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"Full charge of {device.device_id} held for {held_hours:.1f} h without an "
                f"increase of {device.measurement_key_full_charge_completed}.",
                parameter="full_charge_max_hold_hours",
                consequence=f"No longer holding it (full_charge_max_hold_hours = "
                f"{max_hold_hours} h).",
            )
            return None, None
        limit = started.add(seconds=round(max_hold_hours * 3600))
        remaining = None
        hold_until = observation
        if estimate is not None:
            remaining = max(estimate - held_hours, 0.0)
            hold_until = observation.add(seconds=round(remaining * 3600))
        if hold_until.timestamp() > limit.timestamp():
            hold_until = limit
        return hold_until, remaining

    def _deadline_adjusted(
        self,
        device: BatteriesCommonSettings,
        cause: str,
        effect: str = "is charged as early as possible",
    ) -> None:
        """Log and report that a vehicle deadline is moved (default: to the end of slot 0)."""
        message = f"The target of {device.device_id} {effect}: {cause}."
        _report("WARNING", f"devices.electric_vehicles.{device.device_id}", message)
        self.warnings.append(
            PlanningWarning(
                code=VEHICLE_DEADLINE_ADJUSTED, message=message, devices=(device.device_id,)
            )
        )

    def _charge_start(self, device: BatteriesCommonSettings) -> Optional[DateTime]:
        """Return the earliest charge start of a vehicle, None where it can charge from now on."""
        moment = device.charge_start_datetime
        if moment is None or moment.timestamp() <= self.grid.observation.timestamp():
            return None
        return moment

    def _vehicle_available(self, device: BatteriesCommonSettings) -> Optional[tuple[bool, ...]]:
        """Return per slot whether a vehicle can charge, None where it always can.

        It can charge while it is plugged in (``vehicle_available``, default: always) and from
        its earliest charge start on. A slot that begins before the charge start is not used:
        a plan for it would charge before the vehicle may. Plug-in times of the wrong length
        are ignored with an error log: the vehicle counts as plugged in.
        """
        grid = self.grid
        window = self.vehicle_available.get(device.device_id)
        if window is not None and len(window) != grid.control_slots:
            _report(
                "ERROR",
                "request",
                f"Plug-in times of {device.device_id} need {grid.control_slots} values (one per "
                f"slot), got {len(window)}.",
                parameter="vehicle_available",
                consequence="Ignored, the vehicle counts as plugged in.",
            )
            window = None
        charge_start = self._charge_start(device)
        if charge_start is None:
            return None if window is None else tuple(bool(v) for v in window)
        first = grid.slot_of(charge_start, round_up=True)
        return tuple(
            slot >= first and (window is None or bool(window[slot]))
            for slot in range(grid.control_slots)
        )

    def _vehicle_deadline_slot(self, device: BatteriesCommonSettings) -> Optional[int]:
        """Return the slot by which a vehicle has to reach its target, None for the horizon end.

        The deadline may be an absolute moment, a maximum duration from now, or both; the
        earlier one wins. The target is judged on the state of charge at the start of the
        deadline slot (the departure inside a slot cannot credit that whole slot, so the slot
        is rounded down). The state at the start of slot 0 is the initial state and cannot be
        changed, so a deadline in slot 0 (a departure still ahead but within the running slot,
        a deadline in the past, or a duration shorter than a slot) is judged at the end of slot
        0: the vehicle charges as early as possible. A deadline already passed or shorter than
        a slot is logged and reported as a ``vehicle_deadline_adjusted`` warning.

        No plan can meet a deadline at or before the earliest charge start. The target then
        applies at the end of the horizon, with the same warning; otherwise the vehicle would
        not be charged at all. A later deadline is kept, also where no whole slot is left
        between the charge start and the deadline.
        """
        grid = self.grid
        charge_start = self._charge_start(device)
        if charge_start is not None:
            # Seconds from now: a long maximum duration may lie beyond the last possible date.
            now = grid.observation.timestamp()
            deadlines: list[tuple[float, str]] = []
            if device.min_soc_deadline_datetime is not None:
                moment = device.min_soc_deadline_datetime
                deadlines.append((moment.timestamp() - now, str(moment)))
            if device.min_soc_max_duration_h is not None:
                duration_h = device.min_soc_max_duration_h
                deadlines.append((duration_h * 3600, f"{duration_h} h from now"))
            if deadlines:
                seconds, deadline = min(deadlines)
                # Equal up to a millisecond: 1.1 h are 3960.0000000000005 s as a float.
                if seconds <= charge_start.timestamp() - now + 1e-3:
                    self._deadline_adjusted(
                        device,
                        f"its deadline ({deadline}) is not after its charge start ({charge_start})",
                        "applies at the end of the horizon",
                    )
                    return None
        candidates: list[int] = []
        if device.min_soc_deadline_datetime is not None:
            moment = device.min_soc_deadline_datetime
            if moment.timestamp() < grid.observation.timestamp():
                self._deadline_adjusted(device, f"its deadline ({moment}) has passed")
            candidates.append(grid.slot_of(moment))
        if device.min_soc_max_duration_h is not None:
            if device.min_soc_max_duration_h * 3600 < grid.interval_seconds:
                self._deadline_adjusted(
                    device,
                    f"its deadline ({device.min_soc_max_duration_h} h) is shorter than one slot "
                    f"({grid.interval_seconds} s)",
                )
            # From now on, not from the start of slot 0: the slots count from there.
            elapsed = grid.observation.timestamp() - grid.start.timestamp()
            end = elapsed + device.min_soc_max_duration_h * 3600
            candidates.append(math.floor(end / grid.interval_seconds + 1e-9))
        if not candidates:
            return None
        slot = max(min(candidates), 1)
        if slot >= grid.control_slots:
            return None
        return slot

    async def resolve(self) -> ElectricDevices:
        """Resolve all electrical devices; never fails.

        A device that cannot be resolved is left out, an input that does not fit is ignored,
        each with an error log: an inverter whose battery is not configured runs without
        battery, a battery without inverter is left out, without any inverter the run plans
        grid energy only (``no_inverter``), SoC or plug-in times for unknown devices and
        plug-in series of the wrong length are ignored, an appliance that cannot be planned is
        left out.

        Returns:
            The electrical devices.
        """
        config = self.config
        grid = self.grid
        groups = configured_devices(config)
        batteries, vehicles = groups["batteries"], groups["electric_vehicles"]
        unknown = set(self.soc) - {device.device_id for device in batteries + vehicles}
        if unknown:
            _report(
                "ERROR",
                "request",
                f"SoC supplied for unconfigured devices: {sorted(unknown)}.",
                parameter="soc",
                consequence="Ignored.",
            )
        unknown = set(self.vehicle_available) - {device.device_id for device in vehicles}
        if unknown:
            _report(
                "ERROR",
                "request",
                f"Plug-in times supplied for unconfigured vehicles: {sorted(unknown)}.",
                parameter="vehicle_available",
                consequence="Ignored.",
            )
        result = ElectricDevices()
        observation = grid.observation

        # Batteries are numbered once their inverters are known: a battery without inverter is
        # left out, which shifts the indices of the batteries after it.
        resolved: list[
            tuple[BatteriesCommonSettings, StorageParams, Optional[FullChargeTarget]]
        ] = []
        for device in batteries:
            try:
                (
                    parameters,
                    use_tables,
                ) = await device.resolve_current_operating_parameters_or_defaults(observation)
                soc = await self._soc(device)
                due = await self._full_charge(device, soc)
                unit = storage_params(device, parameters, use_tables, initial_soc_percentage=soc)
            except SYSTEM_ERRORS:
                raise
            except Exception as exc:
                _report(
                    "ERROR",
                    f"devices.batteries.{device.device_id}",
                    f"Battery {device.device_id} cannot be resolved: {exc}",
                    consequence="Left out.",
                )
                continue
            target: Optional[FullChargeTarget] = None
            if due is not None:
                # Due within the horizon: lift the upper limit so the battery can reach the
                # target; the target is enforced only if grid charging is allowed for it. It
                # lies within the technical SoC bounds. A full charge that waits for its
                # completion counter is held in the first slots.
                unit = replace(
                    unit,
                    max_soc_pct=max(unit.max_soc_pct, due.target_pct),
                    full_charge_hold_slots=due.hold_slots,
                )
                target = due.enforced
            resolved.append((device, unit, target))

        for device in vehicles:
            try:
                (
                    parameters,
                    use_tables,
                ) = await device.resolve_current_operating_parameters_or_defaults(observation)
                unit = storage_params(
                    device,
                    parameters,
                    use_tables,
                    initial_soc_percentage=await self._soc(device, is_vehicle=True),
                    is_vehicle=True,
                )
            except SYSTEM_ERRORS:
                raise
            except Exception as exc:
                _report(
                    "ERROR",
                    f"devices.electric_vehicles.{device.device_id}",
                    f"Vehicle {device.device_id} cannot be resolved: {exc}",
                    consequence="Left out.",
                )
                continue
            available = self._vehicle_available(device)
            if available is not None:
                unit = replace(unit, available=available)
            # The plan never charges a vehicle above its configured maximum, also where the
            # technical bounds of the profile replaced an empty SoC range.
            target_pct = float(parameters.min_soc_percentage)
            configured_max = float(device.max_soc_percentage)
            if unit.max_soc_pct > configured_max:
                _report(
                    "ERROR",
                    f"devices.electric_vehicles.{device.device_id}",
                    f"Vehicle {device.device_id} resolved to a maximum SoC of "
                    f"{unit.max_soc_pct} % above its max_soc_percentage {configured_max} %.",
                    parameter="max_soc_percentage",
                    consequence=f"Planned up to {configured_max} %.",
                )
                unit = replace(unit, max_soc_pct=configured_max)
            if target_pct > unit.max_soc_pct:
                _report(
                    "ERROR",
                    f"devices.electric_vehicles.{device.device_id}",
                    f"Target SoC {target_pct} % of vehicle {device.device_id} lies above its "
                    f"maximum {unit.max_soc_pct} %.",
                    parameter="target_soc_percentage",
                    consequence=f"The target is {unit.max_soc_pct} %.",
                )
                target_pct = unit.max_soc_pct
            result.vehicles.append(unit)
            result.vehicle_ids.append(device.device_id)
            result.vehicle_settings.append(device)
            result.vehicle_targets.append(
                VehicleTarget(
                    target_pct,
                    self._vehicle_deadline_slot(device),
                    tuple(device.soc_value_steps or ()),
                )
            )

        # The value of all full vehicles must stay a finite number in the objective.
        valued = [
            (index, unit.capacity_wh / 1000.0 * target.value_steps[0][1])
            for index, (unit, target) in enumerate(zip(result.vehicles, result.vehicle_targets))
            if target is not None and target.value_steps
        ]
        if not math.isfinite(sum(value for _, value in valued)):
            names = ", ".join(
                f"devices.electric_vehicles.{result.vehicle_ids[index]}.soc_value_steps"
                for index, _ in valued
            )
            _report(
                "ERROR",
                "devices.electric_vehicles",
                f"{names}: the amounts are too large for the capacity of the vehicles. Check "
                "them and the capacities (profile_adjustment.nominal_capacity_wh or the battery "
                "profile).",
                parameter="soc_value_steps",
                consequence="Planned without a value of the energy above the targets.",
            )
            for index, _ in valued:
                vehicle_target = result.vehicle_targets[index]
                if vehicle_target is not None:
                    result.vehicle_targets[index] = replace(vehicle_target, value_steps=())

        known = {device.device_id for device, _, _ in resolved}
        attached: dict[str, str] = {}  # battery id -> inverter id
        inverters: list[
            tuple[InverterCommonSettings, InverterOperatingParameters, Optional[str]]
        ] = []
        for device in groups["inverters"]:
            battery_id = device.battery_id
            if battery_id is not None and battery_id not in known:
                _report(
                    "ERROR",
                    f"devices.inverters.{device.device_id}",
                    f"Inverter {device.device_id} refers to battery {battery_id!r}, which is not "
                    "configured in devices.batteries (or cannot be resolved).",
                    parameter="battery_id",
                    consequence="Inverter without battery.",
                )
                battery_id = None
            if battery_id is not None and battery_id in attached:
                _report(
                    "ERROR",
                    f"devices.inverters.{device.device_id}",
                    f"Battery {battery_id} has more than one inverter. "
                    'See "Several inverters at one battery" in the documentation.',
                    parameter="battery_id",
                    consequence=f"{attached[battery_id]} keeps it, {device.device_id} runs "
                    "without battery.",
                )
                battery_id = None
            try:
                # The derating of the inverter profile applies at the measured ambient
                # temperature, 45 degC without a measurement. An inverter derated to zero
                # power is planned with 0 W.
                parameters = await device.resolve_current_operating_parameters_or_defaults(
                    observation, allow_zero_power=True
                )
            except SYSTEM_ERRORS:
                raise
            except Exception as exc:
                _report(
                    "ERROR",
                    f"devices.inverters.{device.device_id}",
                    f"Inverter {device.device_id} cannot be resolved: {exc}",
                    consequence="Left out.",
                )
                continue
            if parameters.max_power_w == 0.0:
                message = (
                    f"The profile of inverter {device.device_id} allows no power at its "
                    "ambient temperature. It is planned with 0 W AC power: its own battery is "
                    "planned without discharging and without grid charging. The plan does not "
                    "lock the battery. Other inverters and their batteries are planned as usual."
                )
                _report("WARNING", f"devices.inverters.{device.device_id}", message)
                self.warnings.append(
                    PlanningWarning(
                        code=INVERTER_NO_POWER,
                        message=message,
                        devices=(device.device_id,),
                    )
                )
            if battery_id is not None:
                attached[battery_id] = device.device_id
            inverters.append((device, parameters, battery_id))
        if not inverters:
            _report(
                "ERROR",
                "devices.inverters",
                "No inverter.",
                consequence="Planning grid energy only, without PV and batteries.",
            )
            result.no_inverter = True

        for device, unit, target in resolved:
            if device.device_id not in attached:
                _report(
                    "ERROR",
                    f"devices.batteries.{device.device_id}",
                    f"Battery {device.device_id} has no inverter (set battery_id of an inverter "
                    "to it).",
                    consequence="Left out.",
                )
                continue
            result.batteries.append(unit)
            result.battery_ids.append(device.device_id)
            result.battery_settings.append(device)
            result.full_charge_targets.append(target)
            # Set once the prices are known, see apply_battery_reserves.
            result.reserve_targets.append(None)
        index_of = {device_id: index for index, device_id in enumerate(result.battery_ids)}
        for device, parameters, battery_id in inverters:
            result.inverters.append(
                inverter_params(
                    device, parameters, None if battery_id is None else index_of[battery_id]
                )
            )
            result.inverter_ids.append(device.device_id)

        self.many_appliances = len(groups["home_appliances"]) > MAX_EXACT_APPLIANCES
        for device in groups["home_appliances"]:
            try:
                appliance = await self._appliance(device)
            except SYSTEM_ERRORS:
                raise
            except Exception as exc:
                _report(
                    "ERROR",
                    f"devices.home_appliances.{device.device_id}",
                    f"Home appliance {device.device_id} cannot be planned: {exc}",
                    consequence="Left out.",
                )
                continue
            if appliance is None:
                continue
            planned = appliance
            times = planned.model
            result.appliance_ids.append(device.device_id)
            result.appliance_inputs.append(planned)
            result.appliances.append(
                ApplianceParams(
                    run_energy_wh=tuple(float(v) for v in times.run_energy_wh),
                    pinned_load_wh=(
                        tuple(float(v) for v in times.pinned_load)
                        if times.run_in_progress
                        else None
                    ),
                )
            )

        result.charge_rates = pooled_charge_rates(result.batteries)
        result.warnings = list(self.warnings)
        return result

    async def _run_started(
        self, device: HomeApplianceCommonSettings, observation: DateTime
    ) -> Optional[DateTime]:
        """Return the start of the appliance's run in progress from its measurement, or None.

        The latest report at or before the observation holds the run start as UNIX seconds, 0
        when the device reported the run as finished. If several starts are reported since the
        last 0, the newest is in progress, in whatever order they were reported. An invalid
        latest report is logged and treated as no run in progress.
        """
        key = device.run_started_measurement_key or f"{device.device_id}.run_started_at"
        try:
            dates, values = await self.measurement.key_to_lists(
                key=key,
                start_datetime=observation.subtract(hours=RUN_STARTED_LOOKBACK_HOURS),
                end_datetime=observation.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            return None
        # Of reports at the same time the newest start counts, whatever their order.
        reports = sorted(
            zip(dates, values),
            key=lambda report: (
                -math.inf if math.isnan(_seconds(report[1])) else _seconds(report[1])
            ),
            reverse=True,
        )
        latest = latest_value(
            [date for date, _ in reports], [value for _, value in reports], observation
        )
        if latest is None:
            return None
        value = latest[1]
        seconds = _seconds(value)
        if seconds == 0:
            return None
        # A run is over when the next one starts, also if the older start is reported later.
        stopped = max(
            (
                date.timestamp()
                for date, zero in reports
                if _seconds(zero) == 0 and date.timestamp() <= observation.timestamp()
            ),
            default=-math.inf,
        )
        if math.isfinite(seconds) and 0 < seconds <= observation.timestamp():
            seconds = max(
                _seconds(start)
                for date, start in reports
                if stopped <= date.timestamp() <= observation.timestamp()
                and 0 < _seconds(start) <= observation.timestamp()
            )
        if not math.isfinite(seconds) or seconds < 0 or seconds > observation.timestamp():
            _report(
                "ERROR",
                f"devices.home_appliances.{device.device_id}",
                f"Invalid run start {value!r} in '{key}' for home appliance '{device.device_id}'.",
                parameter="run_started_measurement_key",
                consequence="Planned as not running.",
            )
            return None
        started = to_datetime(seconds)
        timezone = observation.timezone
        return started.in_timezone(timezone) if timezone is not None else started

    async def _run_starts(
        self, device: HomeApplianceCommonSettings, observation: DateTime
    ) -> tuple[list[DateTime], dict[float, float], list[float]]:
        """Return the reported runs of the appliance up to the observation.

        Every report above 0 is a start. A later 0 or a newer start does not take it back.

        Returns:
            The starts, the time stamp of the last report of each by the one of its start, and
            the time stamps of the reports as finished (0).
        """
        key = device.run_started_measurement_key or f"{device.device_id}.run_started_at"
        try:
            dates, values = await self.measurement.key_to_lists(
                key=key,
                start_datetime=observation.subtract(hours=RUN_STARTED_LOOKBACK_HOURS),
                end_datetime=observation.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            return [], {}, []
        starts: dict[float, DateTime] = {}
        reports: dict[float, float] = {}
        finished: list[float] = []
        for date, value in zip(dates, values):
            report = date.timestamp()
            if report > observation.timestamp() or value is None or value is pd.NA:
                continue
            seconds = _seconds(value)
            if math.isfinite(seconds) and 0 < seconds <= observation.timestamp():
                started, timezone = to_datetime(seconds), observation.timezone
                started = started.in_timezone(timezone) if timezone is not None else started
                start = started.timestamp()
                starts[start] = started
                reports[start] = max(report, reports.get(start, report))
            elif seconds == 0:
                finished.append(report)
        return list(starts.values()), reports, finished

    async def _completed_cycles(
        self, device: HomeApplianceCommonSettings, num_cycles: int
    ) -> tuple[Optional[int], Optional[str], Optional[float]]:
        """Return the cycles the appliance completed today, and what the reports tell.

        Without a report the count is 0. A count above the appliance's cycles means that all are
        done. Any other invalid count is replaced by the last valid one of the day. Without one
        the count is None: taking it as 0 could start a finished appliance again.

        Returns:
            The count, why a report was not used, and until when all reports of the day were 0
            (time stamp, None if the first report is not 0).
        """
        observation = self.grid.observation
        key = device.cycles_completed_measurement_key or f"{device.device_id}.cycles_completed"
        try:
            dates, counts = await self.measurement.key_to_lists(
                key=key,
                start_datetime=start_of_day(observation),
                end_datetime=observation.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            return 0, None, None
        reports = [
            (date.timestamp(), count)
            for date, count in zip(dates, counts)
            if date.timestamp() <= observation.timestamp()
            and count is not None
            and count is not pd.NA
        ]
        reports.sort(key=lambda report: report[0])
        none_until = None
        for moment, _ in itertools.takewhile(lambda report: _seconds(report[1]) == 0, reports):
            none_until = moment
        return *count_of_day([count for _, count in reports], num_cycles), none_until

    def _report_windows_without_value(
        self, device: HomeApplianceCommonSettings, running: bool
    ) -> None:
        """Report cycle windows without a cycle index; without any index nothing is planned."""
        sequence = device.cycle_time_windows
        windows = [] if sequence is None else sequence.windows
        ignored = sum(window.value is None for window in windows)
        if not ignored:
            return
        name = device.device_id
        path = f"devices/home_appliances/{name}/cycle_time_windows"
        if ignored < len(windows):
            _report(
                "WARNING",
                f"devices.home_appliances.{name}",
                f"{ignored} of {len(windows)} cycle windows of home appliance {name} have no value "
                f"(the cycle index) and are ignored. See {path}.",
            )
            return
        planned = "Only the run in progress" if running else "No run"
        message = (
            f"{planned} of home appliance {name} is planned: none of its cycle windows has a value "
            f"(the cycle index, 0 for the first cycle). See {path}."
        )
        _report("ERROR", f"devices.home_appliances.{name}", message, parameter="cycle_time_windows")
        code = APPLIANCE_CYCLES_REDUCED if running else APPLIANCE_NOT_PLANNED
        self.warnings.append(PlanningWarning(code=code, message=message, devices=(name,)))

    async def _appliance(self, device: HomeApplianceCommonSettings) -> Optional[AppliancePlanInput]:
        """Return the runs to plan of an appliance, None if it is left out.

        If not all runs fit the windows, the deadline, the minimum gap and the horizon, as many
        as fit together are planned; a STRICT deadline is never missed. Without any run the
        appliance is left out, but not if it is running, has completed a cycle or is a daily
        one. A run in progress is always kept, also if there is no valid count of the completed
        cycles; then no further run is planned, and without a run in progress the appliance is
        left out. A warning names what is not planned and the configuration path: the field if
        it alone is the cause, else the appliance. The other devices are planned.
        """
        grid = self.grid
        started = await self._run_started(device, grid.observation)
        starts, reports, finished = await self._run_starts(device, grid.observation)
        num_cycles = device.effective_num_cycles
        count, invalid, none_until = await self._completed_cycles(device, num_cycles)
        # Without any valid count nothing but a run in progress is planned.
        completed = num_cycles if count is None else count

        def plan(ignore_deadline: bool = False, ignore_gap: bool = False) -> AppliancePlanInput:
            times = ApplianceTimes(
                device,
                grid.slot_duration_h,
                grid.control_slots,
                completed_cycles=completed,
                run_started=started,
                ignore_deadline=ignore_deadline,
                ignore_gap=ignore_gap,
            )
            times.reported_starts = starts
            times.reported_ends = run_ends(reports, finished, times.run_duration_seconds)
            times.none_completed_until = none_until
            times.pin_run_in_progress(grid.start, grid.observation)
            return plan_appliance(
                times, grid.start, allow_missing=True, strict=self.many_appliances
            )

        def complete(planned: AppliancePlanInput) -> bool:
            return not planned.missing_runs and not daily_run_has_no_room(planned, grid.start)

        planned = plan()
        name = device.device_id
        if invalid is not None:
            if count is not None:
                used = f"{count} completed cycles are assumed"
            elif planned.model.run_in_progress:
                used = "only its run in progress is planned"
            else:
                used = "it is left out of the plan"
            message = (
                f"The count of completed cycles of home appliance {name} is {invalid}; {used}. "
                f"See devices/home_appliances/{name}/cycles_completed_measurement_key."
            )
            _report(
                "ERROR",
                f"devices.home_appliances.{name}",
                message,
                parameter="cycles_completed_measurement_key",
            )
            self.warnings.append(
                PlanningWarning(code=APPLIANCE_COUNT_INVALID, message=message, devices=(name,))
            )
        if count is None:
            if not planned.model.run_in_progress:
                return None
            return replace(planned, runs=(), missing_runs=0, open_orders=OpenOrders(num_cycles, 0))
        self._report_windows_without_value(device, planned.model.run_in_progress)
        if planned.strict_rule:
            message = (
                f"Home appliance {name} is planned with the strict rule, as it has more than "
                f"{MAX_EXACT_CYCLES} cycles per day or there are more than {MAX_EXACT_APPLIANCES} "
                "appliances: an order that an earlier run may have served is left out. "
                f"See devices/home_appliances/{name}."
            )
            _report("WARNING", f"devices.home_appliances.{name}", message)
            self.warnings.append(
                PlanningWarning(code=APPLIANCE_RULE_STRICT, message=message, devices=(name,))
            )
        if complete(planned):
            return planned

        causes = []
        if device.deadline_datetime is not None and complete(plan(ignore_deadline=True)):
            causes.append("/deadline_datetime")
        if device.min_cycle_gap_h > 0 and complete(plan(ignore_gap=True)):
            causes.append("/min_cycle_gap_h")
        path = f"devices/home_appliances/{name}{causes[0] if len(causes) == 1 else ''}"
        limits = "its windows, the deadline, the horizon and the minimum gap"
        runs = len(planned.runs)
        code = APPLIANCE_CYCLES_REDUCED
        keep = True
        if runs and not planned.missing_runs:
            # Only the runs of later days are planned: today's window is open, but too short.
            message = (
                f"No run of home appliance {name} is planned today: no run fits {limits}. "
                "Its runs on the next days are planned."
            )
        elif runs:
            message = (
                f"Only {runs} of {runs + planned.missing_runs} cycles of home appliance {name} "
                f"are planned: the others do not fit {limits}."
            )
        elif planned.model.run_in_progress:
            message = (
                f"Only the run in progress of home appliance {name} is planned: no further run "
                f"fits {limits}."
            )
        elif completed and planned.missing_runs:
            message = (
                f"No further run of home appliance {name} is planned after its completed cycles: "
                f"no run fits {limits}."
            )
        elif planned.missing_runs:
            code, keep = APPLIANCE_NOT_PLANNED, False
            message = (
                f"Home appliance {name} is left out of the plan: no valid start within {limits}."
            )
        else:
            code = APPLIANCE_NOT_PLANNED
            message = f"No run of home appliance {name} is planned: no run fits {limits}."
        message = f"{message} See {path}."
        _report("ERROR", f"devices.home_appliances.{name}", message, parameter="num_cycles")
        self.warnings.append(PlanningWarning(code=code, message=message, devices=(name,)))
        return planned if keep else None
