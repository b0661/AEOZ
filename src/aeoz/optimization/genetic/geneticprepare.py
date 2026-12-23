"""Parameter preparation of GENETIC (ADR 0003, 0006).

The only part of GENETIC that reads configuration, predictions and measurements. It completes
the optimization parameters once before each run; the energy management passes the run start,
the observation time, the warm start and run-time overrides as arguments.

The preparation always creates a valid parameter set (energy-domain skill, "Optimization
parameters are always valid"): it never fails, never cancels the run, never writes the
configuration and never invents devices. A missing or invalid input is replaced by a fallback
value, logged at error level with the input and the substitute.
"""

import math
import numbers
from collections.abc import Mapping
from functools import partial
from typing import Any, NamedTuple, Optional

import pandas as pd
from loguru import logger

from aeoz.core.coreabc import get_config, get_measurement, get_prediction
from aeoz.devices.settings.batteryresolution import (
    BatteryFullCharge,
    BatteryOperatingParameters,
)
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.devices.settings.homeappliancesettings import (
    HomeApplianceCommonSettings,
)
from aeoz.devices.settings.inverterresolution import (
    InverterOperatingParameters,
)
from aeoz.devices.settings.invertersettings import InverterCommonSettings
from aeoz.optimization.genetic.devices.genetichomeappliance import (
    GeneticHomeAppliance,
)
from aeoz.optimization.genetic.geneticappliancelayout import (
    build_appliance_layout,
)
from aeoz.optimization.genetic.geneticforecast import bounded_forecast_array
from aeoz.optimization.genetic.geneticfullcharge import (
    completion_counter_deadline,
    enforced_full_charge_deadline,
    full_charge_deadline,
    full_charge_held_since,
)
from aeoz.optimization.genetic.geneticparameters import (
    GeneticParameters,
    GeneticRunSettings,
)
from aeoz.optimization.genetic.geneticrequest import (
    GeneticBatteryRequest,
    GeneticElectricVehicleRequest,
    GeneticEnergyManagementRequest,
    GeneticHomeApplianceRequest,
    GeneticInverterRequest,
    GeneticOptimizationParameters,
    GeneticRequest,
)
from aeoz.optimization.genetic.geneticresult import GeneticResult
from aeoz.optimization.genetic.geneticsettings import TerminalValueMode
from aeoz.optimization.optimizer import RunClock
from aeoz.optimization.preparationlog import (
    ForecastSource,
    fill_fallback,
    forecast_source,
    report_forecast_coverage,
    report_preparation_issue,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime, to_duration

# Problems the preparation meets go to the preparation log and to the application log.
_report = partial(report_preparation_issue, log_prefix="GENETIC: ")

# Settings that a run can override.
OVERRIDE_KEYS = ("generations", "individuals", "seed")

# How far back the latest "run started" report of a home appliance is looked up.
RUN_STARTED_LOOKBACK_HOURS = 48

# Fallback values of the preparation (energy-domain skill). Settings use their defaults.
FALLBACK_PREDICTION_HOURS = 48
FALLBACK_HORIZON_HOURS = 24
FALLBACK_INDIVIDUALS = 300
FALLBACK_GENERATIONS = 400
# No load forecast: 3000 kWh per year, spread evenly over the hours of the year.
FALLBACK_LOAD_W = 3000.0 * 1000.0 / 8760.0


def run_clock() -> RunClock:
    """The configured slot length; runs follow the site's local day.

    Returns:
        The clock of the next GENETIC run.
    """
    config = get_config()
    return RunClock(
        slot_seconds=config.optimization.genetic.interval_sec,
        timezone=config.general.timezone,
    )


async def prepare(
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[GeneticResult],
    overrides: Optional[Mapping[str, Any]] = None,
    *,
    predictions_updated: bool = False,
) -> GeneticParameters:
    """Prepare the parameters of a run from configuration, predictions and measurements.

    Args:
        start_datetime: Start of the run's first slot.
        observation_datetime: Unrounded moment of the run that measurements refer to.
        warm_start: Result of the previous GENETIC run, if any.
        overrides: Run-time overrides of ``generations``, ``individuals`` and ``seed``.
        predictions_updated: The energy management has updated the predictions in this run;
            they are not updated again.

    Returns:
        The optimization parameters of the run; always valid, never ``None``.
    """
    request = await resolve_request(
        GeneticRequest(),
        start_datetime,
        observation_datetime,
        warm_start,
        predictions_updated=predictions_updated,
    )
    return _complete(request, start_datetime, observation_datetime, overrides, warm_start)


async def prepare_from_request(
    request: GeneticRequest,
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[GeneticResult],
    overrides: Optional[Mapping[str, Any]] = None,
    *,
    predictions_updated: bool = False,
) -> GeneticParameters:
    """Complete a client's optimization request into the parameters of a run.

    Args:
        request: Runtime inputs of the client; omitted inputs come from the configured devices
            and providers.
        start_datetime: Start of the run's first slot.
        observation_datetime: Unrounded moment of the run that measurements refer to.
        warm_start: Result of the previous GENETIC run, if any.
        overrides: Run-time overrides of ``generations``, ``individuals`` and ``seed``.
        predictions_updated: The energy management has updated the predictions in this run;
            they are not updated again.

    Returns:
        The optimization parameters of the run; always valid. Inputs of the request that cannot
        serve the run are replaced like those of the configuration.
    """
    parameters = await resolve_request(
        request,
        start_datetime,
        observation_datetime,
        warm_start,
        predictions_updated=predictions_updated,
    )
    return _complete(parameters, start_datetime, observation_datetime, overrides, warm_start)


def run_settings(
    start_datetime: DateTime,
    observation_datetime: DateTime,
    overrides: Optional[Mapping[str, Any]] = None,
) -> GeneticRunSettings:
    """Resolve the algorithm settings and run clock of a run from the configuration.

    Args:
        start_datetime: Start of the run's first slot.
        observation_datetime: Unrounded moment of the run that measurements refer to.
        overrides: Run-time overrides of ``generations``, ``individuals`` and ``seed``.

    Returns:
        The settings of the run.
    """
    config = get_config()
    genetic = config.optimization.genetic
    chosen: dict[str, Any] = {
        "generations": genetic.generations,
        "individuals": genetic.individuals,
        "seed": genetic.seed,
    }
    for key, value in (overrides or {}).items():
        if key not in OVERRIDE_KEYS:
            _report(
                "ERROR",
                "optimization.genetic",
                f"Unknown override '{key}'.",
                parameter=key,
                consequence="Ignored.",
            )
        elif value is not None:
            chosen[key] = value
    if chosen["generations"] is None:
        chosen["generations"] = FALLBACK_GENERATIONS
        _report(
            "ERROR",
            "optimization.genetic",
            "optimization.genetic.generations not set.",
            parameter="generations",
            consequence=f"Using {chosen['generations']}.",
        )
    if chosen["individuals"] is None:
        chosen["individuals"] = FALLBACK_INDIVIDUALS
        _report(
            "ERROR",
            "optimization.genetic",
            "optimization.genetic.individuals not set.",
            parameter="individuals",
            consequence=f"Using {chosen['individuals']}.",
        )
    battery = next(iter((config.devices.batteries or {}).values()), None)
    ev = next(iter((config.devices.electric_vehicles or {}).values()), None)
    return GeneticRunSettings(
        interval_sec=genetic.interval_sec,
        horizon_hours=_horizon_hours(),
        tail_horizon_hours=genetic.tail_horizon_hours,
        prediction_hours=_prediction_hours(),
        individuals=chosen["individuals"],
        generations=chosen["generations"],
        seed=chosen["seed"],
        penalties=dict(genetic.penalties),
        workers=genetic.workers,
        pin_workers=genetic.pin_workers,
        fitness_cache_max_entries=genetic.fitness_cache_max_entries,
        terminal_value_mode=TerminalValueMode(genetic.terminal_value_mode),
        terminal_value_window_hours=genetic.terminal_value_window_hours,
        direct_marketing_enabled=bool(config.feedintariff.direct_marketing_enabled),
        battery_charge_rates=_rates(None if battery is None else battery.charge_rates),
        battery_grid_export_rates=_rates(None if battery is None else battery.grid_export_rates),
        ev_charge_rates=_rates(None if ev is None else ev.charge_rates),
        start_datetime=start_datetime,
        observation_datetime=observation_datetime,
        timezone=config.general.timezone,
        verbose=bool(config.server.aeoz.verbose),
    )


def _horizon_hours() -> int:
    """The control horizon in hours; positive.

    Returns:
        ``optimization.genetic.horizon_hours``, its default if not positive.
    """
    hours = get_config().optimization.genetic.horizon_hours
    if hours <= 0:
        _report(
            "ERROR",
            "optimization.genetic",
            f"optimization.genetic.horizon_hours {hours} is not positive.",
            parameter="horizon_hours",
            consequence=f"Using {FALLBACK_HORIZON_HOURS}.",
        )
        hours = FALLBACK_HORIZON_HOURS
    return hours


def _prediction_hours() -> int:
    """The forecast budget in hours; at least the control horizon.

    Returns:
        ``prediction.hours``, its default if unset, the control horizon if shorter.
    """
    config = get_config()
    hours = config.prediction.hours
    if hours is None:
        hours = FALLBACK_PREDICTION_HOURS
        _report(
            "ERROR",
            "prediction",
            "prediction.hours not set.",
            parameter="hours",
            consequence=f"Using {hours}.",
        )
    horizon_hours = _horizon_hours()
    if hours < horizon_hours:
        _report(
            "ERROR",
            "prediction",
            f"prediction.hours {hours} is shorter than the control horizon.",
            parameter="hours",
            consequence=f"Using {horizon_hours}.",
        )
        hours = horizon_hours
    return hours


def _rates(values: Optional[list[float]]) -> Optional[tuple[float, ...]]:
    return None if values is None else tuple(values)


def _complete(
    request: GeneticOptimizationParameters,
    start_datetime: DateTime,
    observation_datetime: DateTime,
    overrides: Optional[Mapping[str, Any]],
    warm_start: Optional[GeneticResult],
) -> GeneticParameters:
    start_solution_time = request.start_solution_datetime
    if (
        start_solution_time is None
        and request.start_solution is not None
        and warm_start is not None
        and warm_start.start_solution is not None
        and list(warm_start.start_solution) == list(request.start_solution)
    ):
        # A client that only echoes the genome of this server's last solution.
        start_solution_time = warm_start.start_solution_datetime
    settings = run_settings(start_datetime, observation_datetime, overrides)
    return GeneticParameters(
        request=_schedulable_appliances(request, settings),
        start_hour=start_datetime.hour,
        settings=settings,
        start_solution_datetime=start_solution_time,
    )


def _schedulable_appliances(
    request: GeneticOptimizationParameters, settings: GeneticRunSettings
) -> GeneticOptimizationParameters:
    """The request with only the home appliances the run can schedule.

    An appliance that cannot run all its cycles within its windows, deadline, minimum gaps and
    the control horizon runs as many as fit; one that fits none is left out (a STRICT deadline
    is never missed). The run checks with the same rules (``geneticappliancelayout``).

    Args:
        request: Forecast and device parameters of the run.
        settings: Algorithm settings and run clock of the run.

    Returns:
        The request; unchanged if every appliance can be scheduled.
    """
    appliances = request.resolved_home_appliances()
    kept: list[GeneticHomeApplianceRequest] = []
    for appliance in appliances:
        cycles = next(
            (
                cycles
                for cycles in range(appliance.num_cycles, 0, -1)
                if cycles >= appliance.completed_cycles and _fits(appliance, cycles, settings)
            ),
            None,
        )
        if cycles is None:
            _report(
                "ERROR",
                f"devices.home_appliances.{appliance.device_id}",
                f"Home appliance '{appliance.device_id}' cannot be scheduled within its windows, "
                "deadline and the control horizon.",
                consequence="Left out.",
            )
            continue
        if cycles < appliance.num_cycles:
            _report(
                "ERROR",
                f"devices.home_appliances.{appliance.device_id}",
                f"Home appliance '{appliance.device_id}' fits {cycles} of its "
                f"{appliance.num_cycles} cycles within its windows, deadline and the control "
                "horizon.",
                parameter="num_cycles",
                consequence=f"Planning {cycles}.",
            )
            appliance = appliance.model_copy(update={"num_cycles": cycles})
        kept.append(appliance)
    if kept == appliances:
        return request
    return request.model_copy(update={"home_appliances": kept})


def _fits(
    appliance: GeneticHomeApplianceRequest, cycles: int, settings: GeneticRunSettings
) -> bool:
    """Whether the run can schedule ``cycles`` cycles of the appliance.

    Builds the appliance as the run does and lays out its genes.
    """
    horizon_slots = settings.horizon_hours * 3600 // settings.interval_sec
    slot_duration_h = settings.interval_sec / 3600
    try:
        device = GeneticHomeAppliance(
            parameters=appliance.model_copy(update={"num_cycles": cycles}).to_parameters(),
            optimization_hours=settings.horizon_hours,
            prediction_hours=horizon_slots,
            slot_duration_h=slot_duration_h,
        )
        device.pin_run_in_progress(settings.start_datetime, settings.observation_datetime)
        build_appliance_layout(
            [device],
            settings.start_datetime,
            start_slot=0,
            horizon_end_slot=horizon_slots,
            control_end_slot=horizon_slots,
            slot_duration_h=slot_duration_h,
            order_cache={},
        )
    except Exception as error:
        logger.debug(
            "GENETIC: {} cycle(s) of '{}' do not fit: {}", cycles, appliance.device_id, error
        )
        return False
    return True


async def _run_started(device: Any, observation_time: DateTime) -> Optional[DateTime]:
    """Start of the appliance's run in progress from its measurement, or None.

    The latest report at or before the observation time holds the run start
    as UNIX seconds, 0 when the device reported the run as finished. An
    invalid report is logged and treated as no run in progress, so the
    preparation never fails on it.

    Args:
        device: Home appliance settings.
        observation_time: Moment of the optimization run.

    Returns:
        The run start, or None when no run is in progress.
    """
    key = device.run_started_measurement_key or f"{device.device_id}.run_started_at"
    try:
        dates, values = await get_measurement().key_to_lists(
            key=key,
            start_datetime=observation_time.subtract(hours=RUN_STARTED_LOOKBACK_HOURS),
            end_datetime=observation_time.add(seconds=1),
            dropna=False,
        )
    except KeyError:
        return None
    except Exception as error:
        _report(
            "ERROR",
            f"devices.home_appliances.{device.device_id}",
            f"Run start '{key}' of home appliance '{device.device_id}' not readable: {error}",
            parameter="run_started_measurement_key",
            consequence="Planned as not running.",
        )
        return None
    # Skip records without a value (e.g. an adapter's meter reading, #1447).
    samples = [
        (date, value)
        for date, value in zip(dates, values)
        if date.timestamp() <= observation_time.timestamp()
        and value is not None
        and value is not pd.NA
    ]
    if not samples:
        return None
    value = max(samples, key=lambda sample: sample[0].timestamp())[1]
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        seconds = math.nan
    if seconds == 0:
        return None
    if not math.isfinite(seconds) or seconds < 0 or seconds > observation_time.timestamp():
        _report(
            "ERROR",
            f"devices.home_appliances.{device.device_id}",
            f"Invalid run start {value!r} in '{key}' for home appliance '{device.device_id}'.",
            parameter="run_started_measurement_key",
            consequence="Planned as not running.",
        )
        return None
    started = to_datetime(seconds)
    timezone = observation_time.timezone
    return started.in_timezone(timezone) if timezone is not None else started


async def resolve_request(
    request: GeneticRequest,
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[GeneticResult],
    *,
    predictions_updated: bool = False,
) -> GeneticOptimizationParameters:
    """Complete a request with configured devices, measurements and forecasts.

    Args:
        request: Runtime inputs of a client; omitted inputs come from the configured devices,
            measurements and prediction providers.
        start_datetime: Start of the run's first slot.
        observation_datetime: Unrounded moment of the run that measurements refer to.
        warm_start: Result of the previous GENETIC run of this server, if any. Its genome and
            start datetime seed the run when the request carries no genome. A request that
            echoes the genome without a start datetime keeps it as sent; the run parameters
            get the start datetime of that run (``_complete()``).
        predictions_updated: The energy management has updated the predictions in this run;
            they are not updated again. Otherwise they are updated once if a forecast is read.

    Returns:
        The forecast and device parameters of the run; always valid.
    """
    config = get_config()
    settings = config.optimization.genetic
    config.validate_optimization_horizons()
    start = start_datetime
    observation_time = observation_datetime
    measurement = get_measurement()
    prediction = get_prediction()
    horizon_slots = _horizon_hours() * 3600 // settings.interval_sec
    devices = config.devices
    groups = _device_groups(devices)
    storage = groups["batteries"] + groups["electric_vehicles"]
    supplied_soc = dict(request.soc)
    for device_id in sorted(set(supplied_soc) - {device.device_id for device in storage}):
        _report(
            "ERROR",
            "request",
            f"SoC {supplied_soc.pop(device_id)}% supplied for unconfigured device '{device_id}'.",
            parameter="soc",
            consequence="Ignored.",
        )

    async def state(device: BatteriesCommonSettings) -> int:
        if device.device_id in supplied_soc:
            return supplied_soc[device.device_id]
        try:
            dates, values = await measurement.key_to_lists(
                key=device.measurement_key_soc_factor,
                start_datetime=observation_time.subtract(
                    seconds=settings.measurement_max_age_seconds
                ),
                end_datetime=observation_time.add(seconds=1),
                dropna=False,
            )
            # Records without a SoC value (e.g. a meter reading stored by an
            # adapter, or pandas NA) must not hide an older SoC within the age
            # limit (#1447). An explicit NaN stays an invalid sample.
            samples = [
                (date, value)
                for date, value in zip(dates, values)
                if date.timestamp() <= observation_time.timestamp()
                and value is not None
                and value is not pd.NA
            ]
            if not samples:
                reason = "no measurement"
            else:
                date, value = max(samples, key=lambda sample: sample[0].timestamp())
                age_seconds = observation_time.timestamp() - date.timestamp()
                if age_seconds > settings.measurement_max_age_seconds:
                    reason = (
                        f"latest measurement {int(age_seconds)} s old, "
                        f"limit {settings.measurement_max_age_seconds} s"
                    )
                elif (
                    not isinstance(value, numbers.Real)
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                ):
                    reason = f"measured SoC factor {value!r} not a number within 0 to 1"
                else:
                    return int(value * 100)
        except Exception as exc:
            reason = f"measurement not readable: {exc}"
        _report(
            "ERROR",
            _device_component(groups, device.device_id),
            f"No usable fresh SoC for {device.device_id} ({reason}).",
            parameter="measurement_key_soc_factor",
            consequence="Assuming 0% initial SoC for this optimization (not a measurement).",
        )
        return 0

    async def history(key: str, start_datetime: DateTime) -> tuple[list[DateTime], list[Any]]:
        """Measured values of ``key`` from ``start_datetime`` up to now, empty if unknown."""
        try:
            return await measurement.key_to_lists(
                key=key,
                start_datetime=start_datetime,
                end_datetime=observation_time.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            return [], []

    async def full_charge(
        device: BatteriesCommonSettings, policy: BatteryFullCharge
    ) -> Optional[DateTime]:
        """Deadline of the next periodic full charge, None if disabled or unknown."""
        interval_days = policy.interval_days
        if interval_days is None:
            return None
        dates, values = await history(
            device.measurement_key_soc_factor,
            observation_time.subtract(days=math.ceil(interval_days)),
        )
        try:
            if device.full_charge_completion == "measurement":
                # One extra day, so that an increase right at the start of the
                # interval is still seen as an increase.
                counter_dates, counter_values = await history(
                    device.measurement_key_full_charge_completed,
                    observation_time.subtract(days=math.ceil(interval_days) + 1),
                )
                deadline = completion_counter_deadline(
                    zip(counter_dates, counter_values),
                    now=observation_time,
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
                        now=observation_time,
                        interval_days=interval_days,
                        detect_percentage=101,
                    )
            else:
                deadline = full_charge_deadline(
                    zip(dates, values),
                    now=observation_time,
                    interval_days=interval_days,
                    detect_percentage=policy.detect_percentage,
                )
        except Exception as error:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"State of charge history of {device.device_id} not usable: {error}",
                parameter="measurement_key_soc_factor",
                consequence="No periodic full charge scheduled.",
            )
            return None
        if deadline is None:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"No state of charge history for {device.device_id}.",
                parameter="measurement_key_soc_factor",
                consequence="Cannot schedule its periodic full charge.",
            )
        return deadline

    async def full_charge_hold(
        device: BatteriesCommonSettings, policy: BatteryFullCharge, soc_percentage: int
    ) -> tuple[Optional[DateTime], Optional[float]]:
        """Hold of a full charge that waits for its completion counter.

        Returns:
            ``(hold_until, remaining_hold_hours)``. ``hold_until`` is None if
            the battery is not being held. ``remaining_hold_hours`` is the
            planning estimate still to go, None without an estimate.
        """
        estimate = device.full_charge_hold_hours
        if soc_percentage < policy.detect_percentage:
            return None, estimate
        max_hold_hours = device.full_charge_max_hold_hours
        # One hour more than the limit, so that a run of full samples longer
        # than the limit is not cut at the window start.
        window_start = observation_time.subtract(seconds=round((max_hold_hours + 1) * 3600))
        dates, values = await history(device.measurement_key_soc_factor, window_start)
        started = full_charge_held_since(
            zip(dates, values),
            now=observation_time,
            detect_percentage=policy.detect_percentage,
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
        held_hours = (observation_time.timestamp() - started.timestamp()) / 3600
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
        hold_until = observation_time
        if estimate is not None:
            remaining = max(estimate - held_hours, 0.0)
            hold_until = observation_time.add(seconds=round(remaining * 3600))
        if hold_until.timestamp() > limit.timestamp():
            hold_until = limit
        return hold_until, remaining

    # A battery configuration error does not cancel the run: the battery gets
    # default values for what cannot be resolved, and an error is logged. A battery
    # whose parameters cannot be derived at all is left out.
    battery = None
    if groups["batteries"]:
        device = groups["batteries"][0]
        try:
            (
                operating_parameters,
                use_profile_tables,
            ) = await device.resolve_current_operating_parameters_or_defaults(observation_time)
            battery = battery_request(device, operating_parameters, use_profile_tables)
        except Exception as error:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"Battery '{device.device_id}' cannot be resolved: {error}",
                consequence="Left out.",
            )
    if battery is not None:
        device = groups["batteries"][0]
        battery.initial_soc_percentage = await state(device)
        try:
            policy = device.resolve_full_charge()
            deadline = await full_charge(device, policy)
        except Exception as error:
            _report(
                "ERROR",
                f"devices.batteries.{device.device_id}",
                f"Periodic full charge of {device.device_id} not resolvable: {error}",
                consequence="None scheduled.",
            )
            deadline = None
        horizon_end = start.add(seconds=horizon_slots * settings.interval_sec)
        if deadline is not None and deadline.timestamp() <= horizon_end.timestamp():
            # Due within the horizon: lift the upper limit so the battery may
            # reach the target, and enforce the target only if grid charging
            # is allowed for it. The target is within the technical SOC bounds.
            target = policy.soc_percentage
            battery.max_soc_percentage = max(battery.max_soc_percentage, target)
            if device.full_charge_allow_grid:
                enforced = enforced_full_charge_deadline(deadline, observation_time)
                battery.full_charge_soc_percentage = target
                battery.full_charge_deadline_datetime = enforced
                logger.info(
                    "Periodic full charge of {} to {}% due by {}; enforced by {}.",
                    device.device_id,
                    target,
                    deadline,
                    enforced,
                )
                if device.full_charge_completion == "measurement":
                    try:
                        hold_until, hold_hours = await full_charge_hold(
                            device, policy, battery.initial_soc_percentage
                        )
                    except Exception as error:
                        _report(
                            "ERROR",
                            f"devices.batteries.{device.device_id}",
                            f"Full charge hold of {device.device_id} not resolvable: {error}",
                            consequence="Not held.",
                        )
                        hold_until, hold_hours = None, None
                    battery.full_charge_hold_hours = hold_hours
                    battery.full_charge_hold_until_datetime = hold_until
                    if hold_until is not None:
                        logger.info(
                            "Holding the full charge of {} until {} at the earliest; "
                            "waiting for {} to increase.",
                            device.device_id,
                            hold_until,
                            device.measurement_key_full_charge_completed,
                        )
            else:
                logger.info(
                    "Periodic full charge of {} to {}% due by {}; PV surplus only.",
                    device.device_id,
                    target,
                    deadline,
                )
    ev = None
    if groups["electric_vehicles"]:
        device = groups["electric_vehicles"][0]
        try:
            (
                operating_parameters,
                use_profile_tables,
            ) = await device.resolve_current_operating_parameters_or_defaults(observation_time)
            ev = electric_vehicle_request(device, operating_parameters, use_profile_tables)
        except Exception as error:
            _report(
                "ERROR",
                f"devices.electric_vehicles.{device.device_id}",
                f"Electric vehicle '{device.device_id}' cannot be resolved: {error}",
                consequence="Left out.",
            )
        if ev is not None:
            ev.initial_soc_percentage = await state(device)
    inverter = None
    if groups["inverters"]:
        device = groups["inverters"][0]
        try:
            # The derating of the inverter profile applies at the measured
            # ambient temperature, 45 degC without a measurement.
            inverter = inverter_request(
                device,
                await device.resolve_current_operating_parameters_or_defaults(observation_time),
            )
        except Exception as error:
            _report(
                "ERROR",
                f"devices.inverters.{device.device_id}",
                f"Inverter '{device.device_id}' cannot be resolved: {error}",
                consequence="Left out.",
            )
    if inverter is None:
        _report(
            "ERROR",
            "devices.inverters",
            "No usable inverter.",
            consequence="Planning grid energy only, without PV and battery.",
        )
    if battery is not None and (inverter is None or inverter.battery_id != battery.device_id):
        # The battery is only reachable through its inverter.
        _report(
            "ERROR",
            f"devices.batteries.{battery.device_id}",
            f"Battery '{battery.device_id}' is not connected to the inverter (battery_id "
            f"{None if inverter is None else inverter.battery_id}).",
            consequence="Left out.",
        )
        battery = None
    elif battery is None and inverter is not None and inverter.battery_id is not None:
        _report(
            "ERROR",
            f"devices.inverters.{inverter.device_id}",
            f"Battery '{inverter.battery_id}' of inverter '{inverter.device_id}' is not available.",
            parameter="battery_id",
            consequence="Inverter without battery.",
        )
    resolved: list[tuple[Any, Any]] = []
    for device in groups["home_appliances"]:
        try:
            resolved.append((device, home_appliance_request(device)))
        except Exception as error:
            _report(
                "ERROR",
                f"devices.home_appliances.{device.device_id}",
                f"Home appliance '{device.device_id}' cannot be resolved: {error}",
                consequence="Left out.",
            )
    groups["home_appliances"] = [device for device, _ in resolved]
    appliances = [appliance for _, appliance in resolved]
    for device, appliance in zip(groups["home_appliances"], appliances):
        key = device.cycles_completed_measurement_key or f"{device.device_id}.cycles_completed"
        try:
            dates, counts = await measurement.key_to_lists(
                key=key,
                start_datetime=observation_time.start_of("day"),
                end_datetime=observation_time.add(seconds=1),
                dropna=False,
            )
        except KeyError:
            continue
        except Exception as error:
            _report(
                "ERROR",
                f"devices.home_appliances.{device.device_id}",
                f"Completed cycles '{key}' of home appliance '{device.device_id}' not "
                f"readable: {error}",
                parameter="cycles_completed_measurement_key",
                consequence="Ignored.",
            )
            continue
        # Skip records without a count (e.g. an adapter's meter reading, #1447).
        samples = [
            (date, count)
            for date, count in zip(dates, counts)
            if date.timestamp() <= observation_time.timestamp()
            and count is not None
            and count is not pd.NA
        ]
        if not samples:
            continue
        reported = max(samples, key=lambda item: item[0].timestamp())[1]
        try:
            count = float(reported)
        except (TypeError, ValueError):
            count = math.nan
        if (
            not math.isfinite(count)
            or int(count) != count
            or not 0 <= count <= appliance.num_cycles
        ):
            _report(
                "ERROR",
                f"devices.home_appliances.{device.device_id}",
                f"Invalid completed cycle count {reported!r} in '{key}' for home appliance "
                f"'{device.device_id}'.",
                parameter="cycles_completed_measurement_key",
                consequence="Ignored.",
            )
            continue
        appliance.completed_cycles = int(count)
    for device, appliance in zip(groups["home_appliances"], appliances):
        appliance.run_started_datetime = await _run_started(device, observation_time)

    origin = start.start_of("day")
    end = start.add(hours=_prediction_hours())
    interval = to_duration(settings.interval_sec)
    updated = predictions_updated

    async def forecast(
        supplied: Optional[list[float]], key: str, energy: bool = False
    ) -> list[float]:
        nonlocal updated
        if supplied is not None:
            return list(supplied)
        if not updated:
            updated = True
            try:
                await prediction.update_data()
            except Exception as error:
                _report(
                    "ERROR",
                    "prediction",
                    f"Prediction update failed: {error}",
                    consequence="Using stored data.",
                )
        try:
            values = await bounded_forecast_array(
                prediction, key=key, start_datetime=origin, end_datetime=end, interval=interval
            )
        except Exception as error:
            _report(
                "ERROR",
                "prediction",
                f"Prediction '{key}' not readable: {error}",
                parameter=key,
                consequence="Treated as missing.",
            )
            return []
        if energy:
            values = values * (settings.interval_sec / 3600)
        return values.tolist()

    supplied = request.forecasts
    pv = await forecast(supplied.pv_forecast_wh, "pvforecast_ac_power", energy=True)
    load = await forecast(supplied.total_load, "loadforecast_power_w", energy=True)
    prices = await forecast(supplied.electricity_price_per_wh, "elecprice_marketprice_wh")
    tariffs = await forecast(supplied.feed_in_tariff_per_wh, "feed_in_tariff_wh")
    first = int((start - origin).total_seconds() / settings.interval_sec)
    last = first + horizon_slots
    # The series share the shortest length, at least the end of the control horizon.
    length = max(min(len(pv), len(load), len(prices), len(tariffs)), last)
    span = _Span(origin, settings.interval_sec, first, last)
    pv = _fill(
        span,
        "PV forecast",
        pv[:length],
        length,
        constant=0.0,
        source=forecast_source(
            "pv_forecast",
            "pvforecast_ac_power",
            config.pvforecast.provider,
            supplied.pv_forecast_wh is not None,
        ),
    )
    load = _fill(
        span,
        "load forecast",
        load[:length],
        length,
        constant=FALLBACK_LOAD_W * settings.interval_sec / 3600,
        source=forecast_source(
            "load", "loadforecast_power_w", config.load.provider, supplied.total_load is not None
        ),
    )
    price_unknown = not any(math.isfinite(value) for value in prices[:length])
    prices = _fill(
        span,
        "electricity price",
        prices[:length],
        length,
        source=forecast_source(
            "elec_price",
            "elecprice_marketprice_wh",
            config.elecprice.provider,
            supplied.electricity_price_per_wh is not None,
        ),
    )
    if price_unknown and inverter is not None and inverter.max_ac_charge_power_w != 0:
        # With the fallback price of 0 charging from the grid would look free.
        _report(
            "ERROR",
            "elecprice",
            "No electricity price known.",
            consequence=f"No charging from the grid in this run (inverter "
            f"'{inverter.device_id}' max_ac_charge_power_w 0).",
        )
        inverter = inverter.model_copy(update={"max_ac_charge_power_w": 0.0})
    tariffs = _fill(
        span,
        "feed-in tariff",
        tariffs[:length],
        length,
        source=forecast_source(
            "feed_in_tariff",
            "feed_in_tariff_wh",
            config.feedintariff.provider,
            supplied.feed_in_tariff_per_wh is not None,
        ),
    )
    start_solution = _genome(request.start_solution, "start_solution of the request")
    start_solution_time = request.start_solution_datetime
    if warm_start is not None:
        if start_solution is None:
            start_solution = _genome(warm_start.start_solution, "start_solution of the last run")
            start_solution_time = warm_start.start_solution_datetime
    return GeneticOptimizationParameters(
        forecast_interval_seconds=settings.interval_sec,
        ems=GeneticEnergyManagementRequest(
            pv_forecast_wh=pv,
            total_load=load,
            electricity_price_per_wh=prices,
            feed_in_tariff_per_wh=tariffs,
            price_per_wh_battery=settings.terminal_value_euro_per_kwh / 1000,
        ),
        pv_battery=battery,
        ev=ev,
        inverter=inverter,
        home_appliances=appliances,
        temperature_forecast=(
            (supplied.temperature_forecast[:length] + [None] * length)[:length]
            if supplied.temperature_forecast is not None
            else None
        ),
        start_solution=start_solution,
        start_solution_datetime=start_solution_time,
    )


def _device_component(groups: Mapping[str, list[Any]], device_id: str) -> str:
    """The configuration section of a device, e.g. ``devices.batteries.battery1``.

    Args:
        groups: The devices by group name, as ``_device_groups()`` gives them.
        device_id: ID of the device.

    Returns:
        The section of the group the device is in, ``devices`` if it is in none.
    """
    for name, devices in groups.items():
        if any(device.device_id == device_id for device in devices):
            return f"devices.{name}.{device_id}"
    return "devices"


def _device_groups(devices: Any) -> dict[str, list[Any]]:
    """The configured devices of each group that GENETIC simulates.

    GENETIC simulates at most one battery, one electric vehicle and one inverter, and at most
    ``devices.max_<group>`` devices of a group. Device IDs must be unique across the groups.
    The devices beyond that are left out, each logged at error level.

    Args:
        devices: The device configuration (``config.devices``).

    Returns:
        The devices by group name.
    """
    groups: dict[str, list[Any]] = {}
    seen: set[str] = set()
    for name in ("batteries", "electric_vehicles", "inverters", "home_appliances"):
        entries = list((getattr(devices, name) or {}).values())
        maximum = getattr(devices, "max_" + name)
        if name != "home_appliances":
            maximum = 1 if maximum is None else min(maximum, 1)
        kept: list[Any] = []
        for device in entries:
            if device.device_id in seen:
                _report(
                    "ERROR",
                    f"devices.{name}.{device.device_id}",
                    f"Device ID '{device.device_id}' in devices.{name} is not unique.",
                    parameter="device_id",
                    consequence="Device left out.",
                )
            elif maximum is not None and len(kept) >= maximum:
                _report(
                    "ERROR",
                    f"devices.{name}",
                    f"devices.{name} holds more than {maximum} device(s).",
                    parameter=f"max_{name}",
                    consequence=f"'{device.device_id}' left out.",
                )
            else:
                kept.append(device)
                seen.add(device.device_id)
        groups[name] = kept
    return groups


class _Span(NamedTuple):
    """The slots of the forecast series and the control horizon within them."""

    origin: DateTime
    interval_sec: int
    first: int
    last: int


def _fill(
    span: _Span,
    name: str,
    values: list[float],
    length: int,
    constant: Optional[float] = None,
    source: Optional[ForecastSource] = None,
) -> list[float]:
    """Replace missing or invalid values within the control horizon.

    A value is missing if it is NaN or infinite, or the series ends before the control horizon
    does; a negative energy (``constant`` given) is invalid. Outside the control horizon a missing
    value stays missing (an infinite one becomes NaN): the run shortens a tail that has none.

    Args:
        span: The slots of the series and the control horizon.
        name: The input, for the log.
        values: The series from the start of the day.
        length: Length of the result; the series is extended with NaN to it.
        constant: Substitute of an energy series. Without it, a missing value is the last known
            value before it, else the next known one, else 0.
        source: Source of the series; given, its coverage of the control horizon is reported
            to the run log.

    Returns:
        The series, valid within the control horizon.
    """
    filled = list(values) + [math.nan] * (length - len(values))
    replaced = []
    for index in range(span.first, span.last):
        value = filled[index]
        if math.isfinite(value) and (constant is None or value >= 0):
            continue
        if constant is not None:
            substitute = 0.0 if math.isfinite(value) else constant
        else:
            before = [v for v in filled[:index] if math.isfinite(v)]
            after = [v for v in filled[index + 1 :] if math.isfinite(v)]
            substitute = before[-1] if before else (after[0] if after else 0.0)
        filled[index] = substitute
        replaced.append((index, value, substitute))
    filled = [
        value if span.first <= index < span.last or not math.isinf(value) else math.nan
        for index, value in enumerate(filled)
    ]
    if replaced:
        index, value, substitute = replaced[0]
        left = span.origin.add(seconds=index * span.interval_sec)
        _report(
            "ERROR",
            "prediction",
            f"{name} missing or invalid in {len(replaced)} slot(s) of the control horizon, "
            f"first at {left.isoformat()} ({value}).",
            parameter=name,
            consequence=f"Replaced by {substitute}.",
        )
    if source is not None:
        report_forecast_coverage(
            source.input,
            values,
            origin=span.origin,
            interval_seconds=span.interval_sec,
            first=span.first,
            last=span.last,
            filled_slots=len(replaced),
            fallback=fill_fallback(constant),
            keys=source.keys,
            provider=source.provider,
            non_negative=constant is not None,
        )
    return filled


def _genome(genome: Optional[list[float]], name: str) -> Optional[list[float]]:
    """A warm start genome, or ``None`` if it has fewer than the two genes a genome needs.

    Args:
        genome: The genome.
        name: The input, for the log.

    Returns:
        The genome, or ``None``.
    """
    if genome is not None and len(genome) < 2:
        _report(
            "ERROR",
            "request",
            f"{name} {genome} has fewer than two genes.",
            parameter="start_solution",
            consequence="No warm start genome.",
        )
        return None
    return genome


def battery_request(
    settings: BatteriesCommonSettings,
    operating_parameters: Optional[BatteryOperatingParameters] = None,
    use_profile_tables: bool = True,
) -> GeneticBatteryRequest:
    """GENETIC parameters of a stationary battery from its settings.

    Args:
        settings: The battery settings.
        operating_parameters: Resolved snapshot to convert, e.g. from
            ``resolve_current_operating_parameters``. None resolves at the
            reference operating point.
        use_profile_tables: Whether to add the SoC dependent power limits
            and efficiency curves of the profile. False for a snapshot
            resolved without profile (see
            ``resolve_operating_parameters_or_defaults``); requires
            ``operating_parameters``.

    Returns:
        The battery request.

    Raises:
        BatteryResolutionError: See ``resolve_operating_parameters``.
    """
    p, profile = settings.snapshot_with_profile(operating_parameters, use_profile_tables)
    # The profile may narrow the SoC range the reserve was set for.
    reserve = settings.reserve_soc_percentage
    if reserve is not None:
        reserve = min(max(reserve, p.min_soc_percentage), p.max_soc_percentage)
    windows = settings.reserve_soc_time_windows
    if windows is not None:
        windows = windows.model_copy(
            update={
                "windows": [
                    window
                    if window.value is None
                    else window.model_copy(
                        update={
                            "value": min(
                                max(window.value, p.min_soc_percentage), p.max_soc_percentage
                            )
                        }
                    )
                    for window in windows.windows
                ]
            }
        )
    return GeneticBatteryRequest(
        device_id=settings.device_id,
        capacity_wh=p.capacity_wh,
        charging_efficiency=p.charging_efficiency,
        discharging_efficiency=p.discharging_efficiency,
        min_soc_percentage=p.min_soc_percentage,
        max_soc_percentage=p.max_soc_percentage,
        charge_rates=settings.charge_rates,
        grid_export_rates=settings.grid_export_rates,
        **settings.power_and_efficiency_fields(p, profile),
        levelized_cost_of_storage_kwh=settings.levelized_cost_of_storage_amt_kwh,
        reserve_soc_percentage=reserve,
        reserve_soc_time_windows=windows,
    )


def electric_vehicle_request(
    settings: BatteriesCommonSettings,
    operating_parameters: Optional[BatteryOperatingParameters] = None,
    use_profile_tables: bool = True,
) -> GeneticElectricVehicleRequest:
    """GENETIC parameters of an electric vehicle from its settings.

    Args:
        settings: The electric vehicle's battery settings.
        operating_parameters: Resolved snapshot to convert, e.g. from
            ``resolve_current_operating_parameters``. None resolves at the
            reference operating point.
        use_profile_tables: Whether to add the SoC dependent power limits
            and efficiency curves of the profile. False for a snapshot
            resolved without profile (see
            ``resolve_operating_parameters_or_defaults``); requires
            ``operating_parameters``.

    Returns:
        The electric vehicle request.

    Raises:
        BatteryResolutionError: See ``resolve_operating_parameters``.
    """
    p, profile = settings.snapshot_with_profile(operating_parameters, use_profile_tables)
    return GeneticElectricVehicleRequest(
        device_id=settings.device_id,
        capacity_wh=p.capacity_wh,
        charging_efficiency=p.charging_efficiency,
        discharging_efficiency=p.discharging_efficiency,
        charge_rates=settings.charge_rates,
        min_soc_percentage=p.min_soc_percentage,
        max_soc_percentage=p.max_soc_percentage,
        min_soc_deadline_datetime=settings.min_soc_deadline_datetime,
        min_soc_max_duration_h=settings.min_soc_max_duration_h,
        **settings.power_and_efficiency_fields(p, profile),
    )


def inverter_request(
    settings: InverterCommonSettings,
    operating_parameters: Optional[InverterOperatingParameters] = None,
) -> GeneticInverterRequest:
    """GENETIC parameters of an inverter from its settings.

    Args:
        settings: The inverter settings.
        operating_parameters: Resolved snapshot to convert, e.g. from
            ``resolve_current_operating_parameters``. None resolves at the
            reference operating point.

    Returns:
        The inverter request.

    Raises:
        InverterResolutionError: If the snapshot is resolved here and the
            inverter cannot be resolved.
    """
    p = operating_parameters or settings.resolve_operating_parameters()
    return GeneticInverterRequest(
        device_id=settings.device_id,
        max_power_wh=p.max_power_w,
        battery_id=settings.battery_id,
        ac_to_dc_efficiency=p.ac_to_dc_efficiency,
        dc_to_ac_efficiency=p.dc_to_ac_efficiency,
        dc_to_ac_efficiency_curve=list(p.dc_to_ac_efficiency_curve),
        ac_to_dc_efficiency_curve=list(p.ac_to_dc_efficiency_curve),
        dc_to_ac_efficiency_reference_load_fraction=(
            settings.dc_to_ac_efficiency_reference_load_fraction
        ),
        max_ac_charge_power_w=p.max_ac_charge_power_w,
        ac_charge_limits_total_charge=p.ac_charge_limits_total_charge,
    )


def home_appliance_request(settings: HomeApplianceCommonSettings) -> GeneticHomeApplianceRequest:
    """GENETIC parameters of a home appliance from its settings.

    Args:
        settings: The home appliance settings.

    Returns:
        The home appliance request.
    """
    return GeneticHomeApplianceRequest(
        device_id=settings.device_id,
        consumption_wh=settings.consumption_wh,
        duration_h=settings.duration_h,
        num_cycles=settings.effective_num_cycles,
        min_cycle_gap_h=settings.min_cycle_gap_h,
        time_windows=settings.cycle_time_windows,
        shared_time_windows=settings.time_windows,
        load_profile_power_w=settings.load_profile_power_w,
        load_profile_interval_seconds=settings.load_profile_interval_seconds,
        schedule_mode=settings.schedule_mode,
        earliest_start_datetime=settings.earliest_start_datetime,
        deadline_datetime=settings.deadline_datetime,
        deadline_policy=settings.deadline_policy,
    )
