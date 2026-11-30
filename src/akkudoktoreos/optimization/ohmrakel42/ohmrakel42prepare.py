"""Parameter preparation of OHMRAKEL42: the optimization parameters of a run.

Configuration, measurements and forecasts become the optimization parameters.

``PlanningResolver.resolve`` reads the configured devices, the measurements and the forecast
providers and returns a ``PlanningTask``: the ``PlanningProblem`` with the objective and search
settings that belong to it. Runtime values of an ``Ohmrakel42Request`` (state of charge,
forecast series) may replace what would be read; everything else comes from the configuration.
"""

from collections.abc import Mapping
from typing import Any, Optional

import numpy as np
from loguru import logger

from akkudoktoreos.core.coreabc import (
    ConfigMixin,
    MeasurementMixin,
    PredictionMixin,
    get_config,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42grid import (
    Forecasts,
    TimeGrid,
    build_time_grid,
    slice_forecasts,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42objective import (
    ObjectiveSettings,
    TerminalValueSettings,
    ThermalObjectiveSettings,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42parameters import (
    Ohmrakel42Parameters,
    PlanningTask,
    ThermalDeviceInfo,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42problem import (
    GridConnection,
    PlanningProblem,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42request import Ohmrakel42Request
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42searchspace import (
    ApplianceSchedule,
    SearchSettings,
    SearchSpace,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42settings import SearchEffort
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42terminalvalue import (
    trailing_window,
)
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42prepareappliances import (
    estimate_daily_load,
)
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42preparedevices import (
    DeviceResolver,
    ElectricDevices,
)
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42prepareforecast import (
    read_series,
)
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42preparethermal import (
    ThermalResolver,
)
from akkudoktoreos.prediction.presence import PresenceAbsence
from akkudoktoreos.utils.datetimeutil import DateTime

# Effort levels of the search: transitions per single device planning and passes over the devices.
EFFORT_DP_TRANSITIONS = {
    SearchEffort.LOW: 10_000,
    SearchEffort.NORMAL: 30_000,
    SearchEffort.HIGH: 100_000,
}
EFFORT_MAX_PASSES = {SearchEffort.LOW: 4, SearchEffort.NORMAL: 8, SearchEffort.HIGH: 12}


def _report_horizons(control: int, tail: int, prediction: Optional[int]) -> None:
    """Report a forecast budget that cannot serve the optimization horizons.

    Never rejects: a tail that does not fit is shortened, and a control horizon that does not
    fit is caught by the planning, which knows which forecast series ran out.
    """
    if prediction is None or prediction < control:
        logger.warning(
            "Prediction horizon {} h is shorter than the {} h control horizon. Optimization "
            "runs will fail until prediction.hours covers the control horizon.",
            prediction,
            control,
        )
    elif prediction < control + tail:
        logger.info(
            "Prediction horizon {} h covers the {} h control horizon but not the requested "
            "{} h tail. The tail is shortened to {} h; raise prediction.hours to use it fully.",
            prediction,
            control,
            tail,
            prediction - control,
        )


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
    ) -> None:
        """Remember the request and the run's clock.

        Args:
            request: The runtime values of the run.
            start_datetime: Start of slot 0.
            observation_datetime: Moment of the run that measurements refer to.
        """
        self.request = request
        self.start_datetime = start_datetime
        self.observation_datetime = observation_datetime

    async def resolve(self) -> PlanningTask:
        """Resolve the planning task of the run.

        Raises:
            ValueError: For incomplete or inconsistent configuration, devices, forecasts or
                measurements; the message names the cause.
        """
        config = self.config
        settings = config.optimization.ohmrakel42
        _report_horizons(
            settings.horizon_hours, settings.tail_horizon_hours, config.prediction.hours
        )
        grid = build_time_grid(
            interval_seconds=settings.interval_sec,
            horizon_hours=settings.horizon_hours,
            tail_horizon_hours=settings.tail_horizon_hours,
            prediction_hours=config.prediction.hours,
            start=self.start_datetime,
            observation=self.observation_datetime,
        )
        devices = await DeviceResolver(
            grid,
            dict(self.request.soc),
            self.request.vehicle_available,
            settings.measurement_max_age_seconds,
        ).resolve()
        forecasts = await self._forecasts(grid)
        thermal, warnings = await ThermalResolver(
            grid,
            self.request.heat_source_blocks,
            [PresenceAbsence.model_validate(item.model_dump()) for item in self.request.absences],
        ).resolve_available()
        problem = self._problem(grid, devices, forecasts, thermal)
        objective = self._objective(grid, devices, forecasts, thermal, problem)
        return PlanningTask(
            problem=problem,
            objective=objective,
            search=self._search(devices),
            space=SearchSpace(
                tuple(
                    ApplianceSchedule(
                        tuple(np.asarray(run.allowed_starts, dtype=np.int64) for run in item.runs)
                        or (np.zeros(0, dtype=np.int64),),
                        item.min_gap_slots,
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
            thermal=tuple(thermal),
            warnings=tuple(devices.warnings) + tuple(warnings),
        )

    async def _forecasts(self, grid: TimeGrid) -> Forecasts:
        """Read or take the four forecast series and cut them to the grid."""
        supplied = self.request.forecasts
        updated = [False]

        async def series(
            given: Optional[list[float]], key: str, energy: bool = False
        ) -> np.ndarray:
            return await read_series(
                self.prediction, grid, key, energy=energy, supplied=given, updated=updated
            )

        pv = await series(supplied.pv_forecast_wh, "pvforecast_ac_power", energy=True)
        load = await series(supplied.total_load, "loadforecast_power_w", energy=True)
        prices = await series(supplied.electricity_price_per_wh, "elecprice_marketprice_wh")
        tariffs = await series(supplied.feed_in_tariff_per_wh, "feed_in_tariff_wh")
        return slice_forecasts(grid, pv, load, prices, tariffs)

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
        )

    def _objective(
        self,
        grid: TimeGrid,
        devices: ElectricDevices,
        forecasts: Forecasts,
        thermal: list[ThermalDeviceInfo],
        problem: PlanningProblem,
    ) -> ObjectiveSettings:
        """Build the objective settings: terminal value, targets and penalty prices."""
        settings = self.config.optimization.ohmrakel42
        penalties = settings.penalties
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
        terminal = TerminalValueSettings(
            mode="AUTO" if auto else "FIXED",
            fixed_price_per_wh=settings.terminal_value_euro_per_kwh / 1000,
            lookahead=grid.requested_tail_slots > 0,
            window_slots=window_slots,
            tail_charge_rates=devices.charge_rates,
            tail_export_rates=devices.export_rates,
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
            vehicle_miss_eur_per_pct=float(penalties.get("ev_soc_miss", 10)),
            full_charge_miss_eur_per_pct=float(penalties.get("battery_full_charge_miss", 10)),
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
            dp_transitions=EFFORT_DP_TRANSITIONS[common.effort],
            max_passes=EFFORT_MAX_PASSES[common.effort],
            time_budget_s=common.time_budget_seconds,
        )


async def prepare(
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[Ohmrakel42Result],
    overrides: Optional[Mapping[str, Any]] = None,
) -> Ohmrakel42Parameters:
    """Prepare the parameters of a run from the configuration alone.

    Args:
        start_datetime: Start of the optimization run.
        observation_datetime: Moment of the run that measurements refer to.
        warm_start: Result of the previous run, if any.
        overrides: Run-time overrides of settings; OHMRAKEL42 has none, keys are logged.

    Returns:
        The optimization parameters.
    """
    return await prepare_from_request(
        Ohmrakel42Request(), start_datetime, observation_datetime, warm_start, overrides
    )


async def prepare_from_request(
    request: Ohmrakel42Request,
    start_datetime: DateTime,
    observation_datetime: DateTime,
    warm_start: Optional[Ohmrakel42Result],
    overrides: Optional[Mapping[str, Any]] = None,
) -> Ohmrakel42Parameters:
    """Complete a request into the parameters of a run.

    Args:
        request: The runtime values of the run.
        start_datetime: Start of the optimization run.
        observation_datetime: Moment of the run that measurements refer to.
        warm_start: Result of the previous run, if any.
        overrides: Run-time overrides of settings; OHMRAKEL42 has none, keys are logged.

    Returns:
        The optimization parameters.
    """
    for key in overrides or {}:
        logger.error("OHMRAKEL42 has no run-time override {!r}; ignored.", key)
    task = await PlanningResolver(request, start_datetime, observation_datetime).resolve()
    return Ohmrakel42Parameters(
        task=task,
        warm_start=None if warm_start is None else warm_start.warm_start,
        changed_devices=tuple(request.changed_devices),
        plan_ttl_seconds=get_config().thermal.plan_ttl_seconds,
    )
