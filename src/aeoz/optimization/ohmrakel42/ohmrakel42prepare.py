"""Parameter preparation of OHMRAKEL42: the optimization parameters of a run.

Configuration, measurements and forecasts become the optimization parameters.

``PlanningResolver.resolve`` reads the configured devices, the measurements and the forecast
providers and returns a ``PlanningTask``: the ``PlanningProblem`` with the objective and search
settings that belong to it. Runtime values of an ``Ohmrakel42Request`` (state of charge,
forecast series) may replace what would be read; everything else comes from the configuration.
"""

import math
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import Any, Optional

import numpy as np
from loguru import logger

from aeoz.core.coreabc import (
    ConfigMixin,
    MeasurementMixin,
    PredictionMixin,
    get_config,
)
from aeoz.optimization.ohmrakel42.ohmrakel42grid import (
    Forecasts,
    TimeGrid,
    build_time_grid,
    slice_forecasts,
)
from aeoz.optimization.ohmrakel42.ohmrakel42objective import (
    ObjectiveSettings,
    TerminalValueSettings,
    ThermalObjectiveSettings,
)
from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
    Ohmrakel42Parameters,
    PlanningTask,
    ThermalDeviceInfo,
)
from aeoz.optimization.ohmrakel42.ohmrakel42problem import (
    GridConnection,
    PlanningProblem,
)
from aeoz.optimization.ohmrakel42.ohmrakel42report import (
    APPLIANCE_COUNT_INVALID,
    APPLIANCE_NOT_PLANNED,
    PREDICTION_UPDATE_FAILED,
    THERMAL_NOT_PLANNED,
    PlanningWarning,
)
from aeoz.optimization.ohmrakel42.ohmrakel42request import Ohmrakel42Request
from aeoz.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result
from aeoz.optimization.ohmrakel42.ohmrakel42searchactions import export_possible
from aeoz.optimization.ohmrakel42.ohmrakel42searchspace import (
    ApplianceSchedule,
    SearchSettings,
    SearchSpace,
)
from aeoz.optimization.ohmrakel42.ohmrakel42settings import (
    DEFAULT_PENALTIES,
    SearchEffort,
)
from aeoz.optimization.ohmrakel42.ohmrakel42terminalvalue import (
    trailing_window,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42prepareappliances import (
    estimate_daily_load,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparedevices import (
    DeviceResolver,
    ElectricDevices,
    apply_battery_reserves,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42prepareforecast import (
    read_series,
)
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparethermal import (
    ThermalResolver,
)
from aeoz.optimization.preparationlog import (
    ForecastSource,
    fill_fallback,
    forecast_source,
    report_forecast_coverage,
    report_preparation_issue,
)
from aeoz.prediction.presence import PresenceAbsence
from aeoz.utils.datetimeutil import DateTime
from aeoz.utils.jit import set_cache_folder

# Problems the preparation meets go to the preparation log and to the application log.
_report = partial(report_preparation_issue, log_prefix="OHMRAKEL42: ")

# Effort levels of the search: transitions per single device planning and passes over the devices.
EFFORT_DP_TRANSITIONS = {
    SearchEffort.LOW: 10_000,
    SearchEffort.NORMAL: 30_000,
    SearchEffort.HIGH: 100_000,
}
EFFORT_MAX_PASSES = {SearchEffort.LOW: 4, SearchEffort.NORMAL: 8, SearchEffort.HIGH: 12}


# Fallback values of the preparation (energy-domain skill); settings use their defaults.
FALLBACK_HORIZON_HOURS = 24
FALLBACK_PREDICTION_HOURS = 48
# Mean load of a household with 3000 kWh per year [W].
FALLBACK_LOAD_W = 3000.0 * 1000.0 / 8760.0

# Whether the planning has warned about a missing feed-in tariff provider in this process.
_feed_in_default_warned = False


def _without_remuneration(tariffs: np.ndarray, length: int) -> np.ndarray:
    """Return the feed-in tariff series with 0 for every missing value.

    For a system without a feed-in tariff provider (``feedintariff.provider`` is None): there is no
    remuneration, like ``FeedInTariffFixed`` without time windows. Values that the prediction
    holds stay. The zeros are for this run only and are not stored. The first run of the process
    that needs them logs a warning, later ones a debug message.

    Args:
        tariffs: The feed-in tariff series from the local midnight, as read.
        length: Length of the result; a shorter series is extended with 0.

    Returns:
        The series of ``length`` values without a missing one.
    """
    global _feed_in_default_warned
    padded = np.full(length, np.nan)
    padded[: min(len(tariffs), length)] = np.asarray(tariffs, dtype=float)[:length]
    missing = np.isnan(padded)
    if not missing.any():
        return padded
    logger.log(
        "DEBUG" if _feed_in_default_warned else "WARNING",
        "No feed-in tariff provider is configured (feedintariff.provider): planning with a "
        "feed-in tariff of 0. Set a provider to plan with a remuneration.",
    )
    _feed_in_default_warned = True
    return np.where(missing, 0.0, padded)


def _horizons(
    horizon_hours: int, tail_hours: int, prediction_hours: Optional[int]
) -> tuple[int, int]:
    """Return the control horizon and the forecast budget in hours; never fails.

    A control horizon that is not positive gets its default, a missing forecast budget too; a
    budget shorter than the control horizon is extended to it (the forecasts then get
    fallback values). A tail that does not fit is shortened, which is only reported.

    Args:
        horizon_hours: ``optimization.ohmrakel42.horizon_hours``.
        tail_hours: ``optimization.ohmrakel42.tail_horizon_hours``.
        prediction_hours: ``prediction.hours``.

    Returns:
        The control horizon and the forecast budget [h].
    """
    if horizon_hours <= 0:
        _report(
            "ERROR",
            "optimization.ohmrakel42",
            f"optimization.ohmrakel42.horizon_hours {horizon_hours} is not positive.",
            parameter="horizon_hours",
            consequence=f"Using {FALLBACK_HORIZON_HOURS}.",
        )
        horizon_hours = FALLBACK_HORIZON_HOURS
    if prediction_hours is None or prediction_hours <= 0:
        _report(
            "ERROR",
            "prediction",
            f"prediction.hours {prediction_hours} is not set or not positive.",
            parameter="hours",
            consequence=f"Using {FALLBACK_PREDICTION_HOURS}.",
        )
        prediction_hours = FALLBACK_PREDICTION_HOURS
    if prediction_hours < horizon_hours:
        _report(
            "ERROR",
            "prediction",
            f"prediction.hours {prediction_hours} is shorter than the control horizon.",
            parameter="hours",
            consequence=f"Using {horizon_hours}.",
        )
        prediction_hours = horizon_hours
    elif prediction_hours < horizon_hours + tail_hours:
        logger.info(
            "Prediction horizon {} h covers the {} h control horizon but not the requested "
            "{} h tail. The tail is shortened to {} h; raise prediction.hours to use it fully.",
            prediction_hours,
            horizon_hours,
            tail_hours,
            prediction_hours - horizon_hours,
        )
    return horizon_hours, prediction_hours


def _fill(
    grid: TimeGrid,
    name: str,
    values: np.ndarray,
    length: int,
    constant: Optional[float] = None,
    source: Optional[ForecastSource] = None,
) -> tuple[np.ndarray, bool]:
    """Replace missing or invalid values within the control horizon.

    A value is missing if it is NaN or infinite, or the series ends before the control horizon
    does; a negative energy (``constant`` given) is invalid. Outside the control horizon a
    missing value stays missing (an infinite one becomes NaN): the planning shortens a tail
    that has none.

    Args:
        grid: Time grid of the planning.
        name: The input, for the log.
        values: The series from the local midnight.
        length: Length of the result; the series is extended with NaN to it.
        constant: Substitute of an energy series. Without it, a missing value is the last
            known value before it, else the next known one, else 0.
        source: Source of the series; given, its coverage of the control horizon is reported
            to the run log.

    Returns:
        The series, valid within the control horizon, and whether any value was known.
    """
    filled = np.full(length, np.nan)
    filled[: min(len(values), length)] = np.asarray(values, dtype=float)[:length]
    known = bool(np.isfinite(filled).any())
    first, last = grid.first, grid.first + grid.control_slots
    replaced: list[tuple[int, float, float]] = []
    for index in range(first, last):
        value = filled[index]
        if math.isfinite(value) and (constant is None or value >= 0):
            continue
        if constant is not None:
            substitute = 0.0 if math.isfinite(value) else constant
        else:
            before = filled[:index][np.isfinite(filled[:index])]
            after = filled[index + 1 :][np.isfinite(filled[index + 1 :])]
            substitute = (
                float(before[-1]) if before.size else (float(after[0]) if after.size else 0.0)
            )
        filled[index] = substitute
        replaced.append((index, float(value), substitute))
    if replaced:
        index, value, substitute = replaced[0]
        first_from = grid.origin.add(seconds=index * grid.interval_seconds).isoformat()
        _report(
            "ERROR",
            "prediction",
            f"{name} missing or invalid in {len(replaced)} interval(s) of the control horizon, "
            f"the first from {first_from} ({value!r}).",
            parameter=name,
            consequence=f"Using {substitute} there"
            + ("." if constant is None else " and in the others."),
        )
    if source is not None:
        report_forecast_coverage(
            source.input,
            values,
            origin=grid.origin,
            interval_seconds=grid.interval_seconds,
            first=first,
            last=last,
            filled_slots=len(replaced),
            fallback=fill_fallback(constant),
            keys=source.keys,
            provider=source.provider,
            non_negative=constant is not None,
        )
    filled[~np.isfinite(filled)] = np.nan
    return filled, known


class PlanningResolver(ConfigMixin, MeasurementMixin, PredictionMixin):
    """Resolves the planning task of one run from a request and the configuration.

    An explicit SoC takes precedence over a fresh measurement. Without a usable measurement a
    storage starts at 0 % and a warning says so.
    """

    def __init__(
        self,
        request: Ohmrakel42Request,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        *,
        predictions_updated: bool = False,
    ) -> None:
        """Remember the request and the run's clock.

        Args:
            request: The runtime values of the run.
            start_datetime: Start of slot 0.
            observation_datetime: Moment of the run that measurements refer to.
            predictions_updated: The energy management has updated the predictions in this run;
                they are not updated again.
        """
        self.request = request
        self.start_datetime = start_datetime
        self.observation_datetime = observation_datetime
        self.predictions_updated = predictions_updated

    async def resolve(self) -> PlanningTask:
        """Resolve the planning task of the run.

        Never fails: invalid or missing inputs get fallback values with an error log
        (energy-domain skill), see ``_horizons``, ``_fill`` and ``DeviceResolver.resolve``.

        Returns:
            The planning task.
        """
        config = self.config
        settings = config.optimization.ohmrakel42
        horizon_hours, prediction_hours = _horizons(
            settings.horizon_hours, settings.tail_horizon_hours, config.prediction.hours
        )
        grid = build_time_grid(
            interval_seconds=settings.interval_sec,
            horizon_hours=horizon_hours,
            tail_horizon_hours=settings.tail_horizon_hours,
            prediction_hours=prediction_hours,
            start=self.start_datetime,
            observation=self.observation_datetime,
        )
        devices = await DeviceResolver(
            grid,
            dict(self.request.soc),
            self.request.vehicle_available,
            settings.measurement_max_age_seconds,
        ).resolve()
        forecasts, price_known, forecast_warnings = await self._forecasts(grid, devices.no_inverter)
        if not price_known and any(
            inverter.max_ac_charge_power_w != 0.0 for inverter in devices.inverters
        ):
            # With the fallback price of 0 charging from the grid would look free.
            _report(
                "ERROR",
                "elecprice",
                "No electricity price known.",
                consequence="No charging from the grid in this run (AC charge power of the "
                "inverters 0).",
            )
            devices.inverters = [
                replace(inverter, max_ac_charge_power_w=0.0) for inverter in devices.inverters
            ]
        # After the prices: a reserve that was used refills at the cheapest price.
        apply_battery_reserves(devices, grid, forecasts.price_per_wh)
        thermal, warnings = await ThermalResolver(
            grid,
            self.request.heat_source_blocks,
            [PresenceAbsence.model_validate(item.model_dump()) for item in self.request.absences],
        ).resolve_available()
        problem = self._problem(grid, devices, forecasts, thermal)
        search = self._search(devices)
        objective = self._objective(grid, devices, forecasts, thermal, problem, search)
        return PlanningTask(
            problem=problem,
            objective=objective,
            search=search,
            space=SearchSpace(
                tuple(
                    ApplianceSchedule(
                        tuple(np.asarray(run.allowed_starts, dtype=np.int64) for run in item.runs)
                        or (np.zeros(0, dtype=np.int64),),
                        item.separation.slots,
                        item.separation.after_now,
                    )
                    for item in devices.appliance_inputs
                )
            ),
            grid=grid,
            forecasts=forecasts,
            battery_ids=tuple(devices.battery_ids),
            vehicle_ids=tuple(devices.vehicle_ids),
            inverter_ids=tuple(devices.inverter_ids),
            appliance_ids=tuple(devices.appliance_ids),
            appliance_pinned_end_slots=tuple(
                item.model.pinned_end_slot for item in devices.appliance_inputs
            ),
            appliance_run_seconds=tuple(
                float(item.model.run_duration_seconds) for item in devices.appliance_inputs
            ),
            appliance_pinned_end_times=tuple(
                item.model.pinned_end_datetime for item in devices.appliance_inputs
            ),
            thermal=tuple(thermal),
            warnings=tuple(forecast_warnings) + tuple(devices.warnings) + tuple(warnings),
        )

    async def _forecasts(
        self, grid: TimeGrid, no_inverter: bool
    ) -> tuple[Forecasts, bool, list[PlanningWarning]]:
        """Read or take the four forecast series, fill gaps and cut them to the grid.

        The providers are updated once if a series is read, unless the energy management has
        updated them in this run (``predictions_updated``). A failing provider does not stop
        the planning: it plans with the predictions held and notes the failure. Without a feed-in
        tariff provider the feed-in tariff is 0 where the prediction holds no value.

        Args:
            grid: Time grid of the planning.
            no_inverter: Without an inverter no PV reaches the house: PV is 0.

        Returns:
            The forecasts, valid within the control horizon, whether any price is known, and the
            warning of a failed prediction update.
        """
        supplied = self.request.forecasts
        given = (
            supplied.pv_forecast_wh,
            supplied.total_load,
            supplied.electricity_price_per_wh,
            supplied.feed_in_tariff_per_wh,
        )
        warnings: list[PlanningWarning] = []
        if not self.predictions_updated and any(values is None for values in given):
            try:
                await self.prediction.update_data()
            except Exception as exc:
                cause = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
                _report(
                    "ERROR",
                    "prediction",
                    f"Prediction update failed: {cause}",
                    consequence="Using stored data.",
                )
                warnings.append(
                    PlanningWarning(
                        code=PREDICTION_UPDATE_FAILED,
                        message="The predictions could not be updated; planned with the data "
                        f"held. {cause}",
                    )
                )

        async def series(
            values: Optional[list[float]], key: str, energy: bool = False
        ) -> np.ndarray:
            try:
                return await read_series(self.prediction, grid, key, energy=energy, supplied=values)
            except Exception as exc:
                _report(
                    "ERROR",
                    "prediction",
                    f"Prediction {key!r} not readable: {exc}",
                    parameter=key,
                    consequence="Treated as missing.",
                )
                return np.zeros(0)

        pv = await series(supplied.pv_forecast_wh, "pvforecast_ac_power", energy=True)
        load = await series(supplied.total_load, "loadforecast_power_w", energy=True)
        prices = await series(supplied.electricity_price_per_wh, "elecprice_marketprice_wh")
        tariffs = await series(supplied.feed_in_tariff_per_wh, "feed_in_tariff_wh")
        last = grid.first + grid.control_slots
        # The series share the longest length, at least the end of the control horizon; a
        # shorter one ends in NaN, so the tail report can name the series that limit it.
        length = max(len(pv), len(load), len(prices), len(tariffs), last)
        if supplied.feed_in_tariff_per_wh is None and self.config.feedintariff.provider is None:
            tariffs = _without_remuneration(tariffs, length)
        config = self.config
        # Without an inverter PV is no input of the planning, so it has no coverage.
        pv_source = (
            None
            if no_inverter
            else forecast_source(
                "pv_forecast",
                "pvforecast_ac_power",
                config.pvforecast.provider,
                supplied.pv_forecast_wh is not None,
            )
        )
        if no_inverter:
            pv = np.zeros(length)
        pv, _ = _fill(grid, "PV forecast", pv, length, constant=0.0, source=pv_source)
        load, _ = _fill(
            grid,
            "load forecast",
            load,
            length,
            constant=FALLBACK_LOAD_W * grid.interval_seconds / 3600,
            source=forecast_source(
                "load",
                "loadforecast_power_w",
                config.load.provider,
                supplied.total_load is not None,
            ),
        )
        prices, price_known = _fill(
            grid,
            "electricity price",
            prices,
            length,
            source=forecast_source(
                "elec_price",
                "elecprice_marketprice_wh",
                config.elecprice.provider,
                supplied.electricity_price_per_wh is not None,
            ),
        )
        tariffs, _ = _fill(
            grid,
            "feed-in tariff",
            tariffs,
            length,
            source=forecast_source(
                "feed_in_tariff",
                "feed_in_tariff_wh",
                config.feedintariff.provider,
                supplied.feed_in_tariff_per_wh is not None,
            ),
        )
        return slice_forecasts(grid, pv, load, prices, tariffs), price_known, warnings

    def _problem(
        self,
        grid: TimeGrid,
        devices: ElectricDevices,
        forecasts: Forecasts,
        thermal: list[ThermalDeviceInfo],
    ) -> PlanningProblem:
        """Assemble the planning problem; slot 0 of PV and load is reduced to the part ahead."""
        control = forecasts.control_slots
        fraction = grid.first_slot_fraction
        pv = forecasts.pv_wh[:control].copy()
        load = forecasts.load_wh[:control].copy()
        if fraction < 1.0:
            pv[0] *= fraction
            load[0] *= fraction
        # A reserve as a margin on the load forecast (reserve_mode "load_margin"); its slot 0
        # is already the part ahead.
        margin = np.array(devices.load_margin_wh, dtype=float)
        if margin.size:
            load = load + margin
        limits = self.config.devices.grid_connection
        return PlanningProblem(
            slot_duration_h=grid.slot_duration_h,
            pv_wh=pv,
            load_wh=load,
            import_price_per_wh=forecasts.price_per_wh[:control],
            feed_in_tariff_per_wh=forecasts.tariff_per_wh[:control],
            batteries=tuple(devices.batteries),
            vehicles=tuple(devices.vehicles),
            inverters=tuple(devices.inverters),
            appliances=tuple(devices.appliances),
            appliance_cycles=tuple(max(len(item.runs), 1) for item in devices.appliance_inputs),
            thermal=tuple(info.params for info in thermal),
            grid=GridConnection(limits.import_limit_w, limits.export_limit_w),
            first_slot_fraction=fraction,
            direct_marketing=bool(self.config.feedintariff.direct_marketing_enabled),
            tail_pv_wh=forecasts.pv_wh[control:],
            tail_load_wh=forecasts.load_wh[control:],
            tail_import_price_per_wh=forecasts.price_per_wh[control:],
            tail_feed_in_tariff_per_wh=forecasts.tariff_per_wh[control:],
            load_margin_wh=margin,
        )

    def _objective(
        self,
        grid: TimeGrid,
        devices: ElectricDevices,
        forecasts: Forecasts,
        thermal: list[ThermalDeviceInfo],
        problem: PlanningProblem,
        search: SearchSettings,
    ) -> ObjectiveSettings:
        """Build the objective settings: terminal value, targets and penalty prices."""
        settings = self.config.optimization.ohmrakel42
        penalties = settings.penalties
        unknown = sorted(name for name in penalties if name not in DEFAULT_PENALTIES)
        if unknown:
            _report(
                "WARNING",
                "optimization.ohmrakel42",
                f"Unknown penalties {unknown}. Known are: {', '.join(DEFAULT_PENALTIES)}.",
                parameter="penalties",
                consequence="Ignored.",
            )
        auto = str(settings.terminal_value_mode) == "AUTO"
        window_slots = max(int(settings.terminal_value_window_hours) * grid.slots_per_hour, 1)
        window_estimate: Optional[np.ndarray] = None
        tail_estimate: Optional[np.ndarray] = None
        if auto and devices.batteries:
            # Daily appliances keep running after the horizon: their expected load is part of
            # the demand the tail and the continuation curve evaluate.
            control = forecasts.control_slots
            end_slot = control + forecasts.tail_slots
            base = trailing_window(forecasts.load_wh, end_slot, window_slots)
            inputs = devices.appliance_inputs
            window_estimate = estimate_daily_load(
                inputs, grid.start, end_slot - len(base), end_slot
            )
            if grid.requested_tail_slots > 0:
                tail_estimate = estimate_daily_load(
                    inputs, grid.start, control, end_slot, skip_planned_days=True
                )
        # The tail pools stored energy. Only shared levels can be used without assuming that
        # energy stored in a battery may be sold at a level forbidden for that battery.
        export_levels = [
            set(search.export_levels_of(index)) if export_possible(problem, index) else set()
            for index in range(len(problem.batteries))
        ]
        shared_export_levels = set.intersection(*export_levels) if export_levels else set()
        # Local discharge of the pool: each battery at its own highest ceiling.
        discharge_w = sum(unit.max_discharge_power_w for unit in problem.batteries)
        ceiling_w = sum(
            unit.max_discharge_power_w * max(search.discharge_levels_of(index), default=0.0)
            for index, unit in enumerate(problem.batteries)
        )
        terminal = TerminalValueSettings(
            mode="AUTO" if auto else "FIXED",
            fixed_price_per_wh=settings.terminal_value_euro_per_kwh / 1000,
            lookahead=grid.requested_tail_slots > 0,
            window_slots=window_slots,
            tail_charge_rates=devices.charge_rates,
            tail_discharge_limit=ceiling_w / discharge_w if discharge_w > 0.0 else 1.0,
            tail_export_rates=tuple(sorted(shared_export_levels, reverse=True)),
            tail_pv_charge_switchable=all(
                search.pv_switchable_of(index) for index in range(len(problem.batteries))
            ),
            appliance_estimate_window_wh=window_estimate,
            appliance_estimate_tail_wh=tail_estimate,
        )
        limits = self.config.devices.grid_connection
        thermal_prices = ThermalObjectiveSettings()
        if thermal:
            thermal_prices = ThermalObjectiveSettings(
                comfort_eur_per_kh=max(info.comfort_eur_per_kh for info in thermal),
                protection_eur_per_kh=max(info.protection_eur_per_kh for info in thermal),
            )
        return ObjectiveSettings(
            terminal_value=terminal,
            vehicle_targets=tuple(devices.vehicle_targets),
            full_charge_targets=tuple(devices.full_charge_targets),
            reserve_targets=tuple(devices.reserve_targets),
            vehicle_miss_eur_per_pct=float(penalties.get("ev_soc_miss", 10)),
            full_charge_miss_eur_per_pct=float(penalties.get("battery_full_charge_miss", 10)),
            reserve_miss_eur_per_pct_h=float(penalties.get("battery_reserve_miss", 10)),
            ac_break_even_factor=float(penalties.get("ac_charge_break_even", 1.0)),
            import_limit_eur_per_kwh=limits.import_limit_penalty_eur_per_kwh,
            thermal=thermal_prices,
        )

    def _search(self, devices: ElectricDevices) -> SearchSettings:
        """Build the search settings from the device settings and the search block."""
        common = self.config.optimization.ohmrakel42.search
        discharge = tuple(
            (tuple(sorted(device.discharge_rates or ())) or (1.0,))
            if device.adapter_supports_discharge_limit
            else (1.0,)
            for device in devices.battery_settings
        )
        export = tuple(
            tuple(sorted(device.grid_export_rates))
            if device.grid_export_rates is not None
            else (1.0,)
            for device in devices.battery_settings
        )
        return SearchSettings(
            battery_discharge_levels=discharge,
            battery_export_levels=export,
            battery_pv_switchable=tuple(
                bool(device.pv_charge_switchable) for device in devices.battery_settings
            ),
            battery_pv_limitable=tuple(
                bool(device.adapter_supports_pv_charge_limit) for device in devices.battery_settings
            ),
            dp_transitions=EFFORT_DP_TRANSITIONS[common.effort],
            max_passes=EFFORT_MAX_PASSES[common.effort],
            time_budget_s=common.time_budget_seconds,
        )


async def prepare(
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[Ohmrakel42Result],
    overrides: Optional[Mapping[str, Any]] = None,
    *,
    predictions_updated: bool = False,
) -> Ohmrakel42Parameters:
    """Prepare the parameters of a run from the configuration alone.

    Args:
        start_datetime: Start of the optimization run.
        observation_datetime: Moment of the run that measurements refer to.
        warm_start: Result of the previous run, if any.
        overrides: Run-time overrides of settings; OHMRAKEL42 has none, keys are logged.
        predictions_updated: The energy management has updated the predictions in this run;
            they are not updated again.

    Returns:
        The optimization parameters.
    """
    return await prepare_from_request(
        Ohmrakel42Request(),
        start_datetime,
        observation_datetime,
        warm_start,
        overrides,
        predictions_updated=predictions_updated,
    )


async def prepare_from_request(
    request: Ohmrakel42Request,
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[Ohmrakel42Result],
    overrides: Optional[Mapping[str, Any]] = None,
    *,
    predictions_updated: bool = False,
) -> Ohmrakel42Parameters:
    """Complete a request into the parameters of a run.

    Args:
        request: The runtime values of the run.
        start_datetime: Start of the optimization run.
        observation_datetime: Moment of the run that measurements refer to.
        warm_start: Result of the previous run, if any.
        overrides: Run-time overrides of settings; OHMRAKEL42 has none, keys are logged.
        predictions_updated: The energy management has updated the predictions in this run;
            they are not updated again.

    Returns:
        The optimization parameters.
    """
    for key in overrides or {}:
        _report(
            "ERROR",
            "optimization.ohmrakel42",
            f"No run-time override {key!r}.",
            parameter=key,
            consequence="Ignored.",
        )
    # Keep the compiled functions in the cache folder: the user that runs the AEOZ application
    # may not be allowed to write next to the source and may have no home.
    cache_path = get_config().cache.path()
    set_cache_folder(None if cache_path is None else cache_path / "numba")
    task = await PlanningResolver(
        request, start_datetime, observation_datetime, predictions_updated=predictions_updated
    ).resolve()
    known = {
        *task.battery_ids,
        *task.vehicle_ids,
        *task.appliance_ids,
        *(info.source_id for info in task.thermal),
        # Heat sources and appliances left out of the planning: the run drops them itself.
        *(
            name
            for w in task.warnings
            if w.code in (THERMAL_NOT_PLANNED, APPLIANCE_NOT_PLANNED, APPLIANCE_COUNT_INVALID)
            for name in w.devices
        ),
    }
    changed = tuple(name for name in dict.fromkeys(request.changed_devices) if name in known)
    unknown = [name for name in request.changed_devices if name not in known]
    if unknown:
        _report(
            "ERROR",
            "request",
            f"Unknown devices in changed_devices: {sorted(unknown)}.",
            parameter="changed_devices",
            consequence=f"Ignored. Planned devices are {sorted(known)}.",
        )
    ttl_seconds = get_config().thermal.plan_ttl_seconds
    interval = get_config().ems.interval
    if task.thermal and ttl_seconds <= interval:
        # The next run starts at the earliest one interval after the end of this one.
        _report(
            "WARNING",
            "thermal",
            f"The thermal plan is valid for {ttl_seconds} s, but the next run starts after "
            f"{interval:g} s at the earliest.",
            parameter="plan_ttl_seconds",
            consequence=(
                "The heat source may run without a plan. Set thermal.plan_ttl_seconds higher "
                "than ems.interval plus the duration of two runs."
            ),
        )
    return Ohmrakel42Parameters(
        task=task,
        warm_start=None if warm_start is None else warm_start.warm_start,
        changed_devices=changed,
        plan_ttl_seconds=ttl_seconds,
    )
