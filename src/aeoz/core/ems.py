import json
import threading
import urllib.request
from asyncio import CancelledError, Lock, get_running_loop
from collections.abc import Mapping
from contextvars import copy_context
from typing import Any, ClassVar, Optional
from uuid import UUID

from loguru import logger

from aeoz.core.cache import CacheEnergyManagementStore
from aeoz.core.coreabc import (
    AdapterMixin,
    ConfigMixin,
    PredictionMixin,
    SingletonMixin,
)
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import (
    RunLog,
    collect_run_issues,
    config_snapshot,
    report_run_failure,
    save_run_log,
)
from aeoz.core.pydantic import PydanticBaseModel, computed_field
from aeoz.optimization.optimization import (
    OptimizationAlgorithm,
    OptimizationSolution,
)
from aeoz.optimization.optimizer import OptimizerRun, RunClock
from aeoz.optimization.optimizerregistry import get_optimizer
from aeoz.utils.datetimeutil import DateTime, to_datetime


async def ems_manage_energy() -> None:
    """Repeating task for managing energy.

    This task should be executed by the server regularly
    to ensure proper energy management.
    """
    await EnergyManagement().run()


class PredictionUpdateError(RuntimeError):
    """An explicitly requested prediction update failed.

    The message names no cause, which may hold credentials, e.g. in the URL of a provider. The
    cause is in the log and in the run log of the run.

    Attributes:
        run_id: Identifier of the run whose run log records the failure.
    """

    def __init__(self, message: str, run_id: Optional[UUID] = None) -> None:
        """Create the error.

        Args:
            message: The message, without the cause.
            run_id: Identifier of the run whose run log records the failure.
        """
        super().__init__(message)
        self.run_id = run_id


NOTIFY_TIMEOUT_SECONDS = 5.0
_notify_failing = False


def _post_notification(url: str, event: dict) -> None:
    """POST one event; log a failure once per failure streak, not every run."""
    global _notify_failing
    # The scheme is restricted to http(s) by the notify_url setting.
    request = urllib.request.Request(  # noqa: S310
        url,
        data=json.dumps(event).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=NOTIFY_TIMEOUT_SECONDS) as response:  # noqa: S310
            response.read()
    except Exception as exc:
        if not _notify_failing:
            logger.warning("Optimization notification to {} failed: {}", url, exc)
        _notify_failing = True
        return
    if _notify_failing:
        logger.info("Optimization notification to {} works again.", url)
    _notify_failing = False


def notify_optimization_completed(url: Optional[str], event: dict) -> Optional[threading.Thread]:
    """Tell ``ems.notify_url`` that a new solution is available.

    Runs in a background thread so a slow or unreachable receiver never delays
    the energy management run.
    """
    if not url:
        return None
    thread = threading.Thread(
        target=_post_notification, args=(url, event), name="eos-notify", daemon=True
    )
    thread.start()
    return thread


class EnergyManagement(
    SingletonMixin, ConfigMixin, PredictionMixin, AdapterMixin, PydanticBaseModel
):
    """Energy management."""

    # Start datetime.
    _start_datetime: ClassVar[Optional[DateTime]] = None
    _observation_datetime: ClassVar[Optional[DateTime]] = None

    # last run datetime. Used by energy management task
    _last_run_datetime: ClassVar[Optional[DateTime]] = None

    # Current energy management stage
    _stage: ClassVar[EnergyManagementStage] = EnergyManagementStage.IDLE

    # energy management plan of latest energy management run with optimization
    _plan: ClassVar[Optional[EnergyManagementPlan]] = None

    # opimization solution of the latest energy management run
    _optimization_solution: ClassVar[Optional[OptimizationSolution]] = None

    # Run log of the latest energy management run of any mode, and of the latest optimization
    # run; published when the run starts and filled while it runs.
    _run_log: ClassVar[Optional[RunLog]] = None
    _optimization_run_log: ClassVar[Optional[RunLog]] = None

    # Parameters and result of the latest run per optimizer of the registry, by optimizer name.
    # The result is the warm start of the optimizer's next run.
    _optimizer_runs: ClassVar[dict[str, OptimizerRun[Any, Any]]] = {}

    # energy management lock (for energy management run)
    _run_lock: ClassVar[Lock] = Lock()

    @computed_field  # type: ignore[prop-decorator]
    @property
    def start_datetime(self) -> DateTime:
        """The starting datetime of the current or latest energy management."""
        if EnergyManagement._start_datetime is None:
            return EnergyManagement.set_start_datetime()
        return EnergyManagement._start_datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def last_run_datetime(self) -> Optional[DateTime]:
        """The datetime the last energy management was run."""
        return EnergyManagement._last_run_datetime

    @property
    def observation_datetime(self) -> DateTime:
        """Unrounded run time used to assess the freshness of runtime measurements."""
        return EnergyManagement._observation_datetime or self.start_datetime

    @classmethod
    def set_start_datetime(
        cls, start_datetime: Optional[DateTime] = None, interval_seconds: Optional[int] = None
    ) -> DateTime:
        """Set the start datetime for the next energy management run.

        If no datetime is provided, the current datetime is used.

        The start is rounded down to the selected algorithm slot using elapsed
        time, retaining the correct offset during repeated DST hours.

        Args:
            start_datetime (Optional[DateTime]): The datetime to set as the start.
                If None, the current datetime is used.
            interval_seconds: Explicit slot duration; otherwise the slot of the configured
                optimizer's run clock.

        Returns:
            DateTime: The adjusted start datetime.
        """
        if start_datetime is None:
            start_datetime = to_datetime()
        cls._observation_datetime = start_datetime
        if interval_seconds is None:
            interval_seconds = cls._run_clock(cls.config.optimization.algorithm).slot_seconds
        if interval_seconds not in (900, 3600):
            raise ValueError("Optimization slots must be 900 or 3600 seconds.")
        midnight = start_datetime.start_of("day").int_timestamp
        elapsed = start_datetime.int_timestamp - midnight
        cls._start_datetime = to_datetime(
            midnight + (elapsed // interval_seconds) * interval_seconds,
            in_timezone=start_datetime.timezone_name,
        )
        return cls._start_datetime

    @staticmethod
    def _run_clock(algorithm: str) -> RunClock:
        """The run clock of the optimizer ``algorithm``; hourly local slots if unknown."""
        optimizer = get_optimizer(algorithm)
        return RunClock(slot_seconds=3600) if optimizer is None else optimizer.run_clock()

    @classmethod
    def stage(cls) -> EnergyManagementStage:
        """Get the the stage of the energy management.

        Returns:
            EnergyManagementStage: The current stage of energy management.
        """
        return cls._stage

    @classmethod
    def plan(cls) -> Optional[EnergyManagementPlan]:
        """Get the latest energy management plan.

        Returns:
            Optional[EnergyManagementPlan]: The latest energy management plan or None.
        """
        return cls._plan

    @classmethod
    def optimization_solution(cls) -> Optional[OptimizationSolution]:
        """Get the latest optimization solution.

        Returns:
            Optional[OptimizationSolution]: The latest optimization solution.
        """
        return cls._optimization_solution

    @classmethod
    def run_log(cls) -> Optional[RunLog]:
        """Get the run log of the latest energy management run of any mode.

        Returns:
            The run log of the latest or the running run, or None before the first run.
        """
        return cls._run_log

    @classmethod
    def optimization_run_log(cls) -> Optional[RunLog]:
        """Get the run log of the latest energy management run in mode OPTIMIZATION.

        Returns:
            The run log of the latest or the running optimization run, or None before the first.
        """
        return cls._optimization_run_log

    @classmethod
    def optimizer_run(cls, name: str) -> Optional[OptimizerRun[Any, Any]]:
        """Get the parameters and result of the latest successful run of an optimizer.

        Args:
            name: The optimizer's name, e.g. ``"GENETIC0"``.

        Returns:
            The optimizer's latest run, or None if it has not run yet.
        """
        return cls._optimizer_runs.get(name)

    @classmethod
    def optimizer_result(cls, name: str) -> Optional[Any]:
        """Get the result of the latest successful run of an optimizer of the registry.

        Args:
            name: The optimizer's name, e.g. ``"GENETIC0"``.

        Returns:
            The optimizer's native optimization result, or None if it has not run yet.
        """
        run = cls._optimizer_runs.get(name)
        return None if run is None else run.result

    async def update_prediction_provider(
        self,
        provider_id: str,
        force_enable: Optional[bool] = False,
        force_update: Optional[bool] = False,
    ) -> None:
        """Update the data of one prediction provider, no other provider and no adapter.

        Args:
            provider_id (str): ID of the provider to update.
            force_enable (bool, optional): If True, updates the provider even if it is disabled.
                Otherwise nothing is done for a disabled provider.
            force_update (bool, optional): If True, forces data to be refreshed even if a cached
                version is still valid.

        Raises:
            ValueError: If the provider is unknown.
            PredictionUpdateError: If the provider fails.
        """
        provider = self.prediction.provider_by_id(provider_id)
        # Ensure there is only one optimization/ energy management run at a time
        async with EnergyManagement._run_lock:
            start = self.set_start_datetime(to_datetime(in_timezone=self.config.general.timezone))
            run_log = RunLog(mode=EnergyManagementMode.PREDICTION, start_datetime=start)
            EnergyManagement._publish_run_log(run_log)
            try:
                with collect_run_issues(run_log):
                    run_log.config = config_snapshot(self.config)
                    EnergyManagement._enter_stage(run_log, EnergyManagementStage.FORECAST_RETRIEVAL)
                    try:
                        # The results of the last run may depend on the former data.
                        CacheEnergyManagementStore().clear()
                        async with self.prediction._container_lock:
                            await provider.update_data(
                                force_enable=force_enable, force_update=force_update
                            )
                    except CancelledError:
                        run_log.close("aborted")
                        raise
                    except Exception as e:
                        report_run_failure(f"Prediction provider {provider_id} update failed.", e)
                        run_log.close("failed")
                        raise PredictionUpdateError(
                            f"Prediction provider '{provider_id}' failed, "
                            "see the log of the AEOZ application.",
                            run_id=run_log.run_id,
                        ) from None
                    finally:
                        EnergyManagement._stage = EnergyManagementStage.IDLE
                    run_log.close("completed")
            finally:
                EnergyManagement._save_run_log(self.config, run_log)

    async def run(
        self,
        start_datetime: Optional[DateTime] = None,
        mode: Optional[EnergyManagementMode] = None,
        algorithm: Optional[OptimizationAlgorithm] = None,
        request: Optional[Any] = None,
        overrides: Optional[Mapping[str, Any]] = None,
        force_enable: Optional[bool] = False,
        force_update: Optional[bool] = False,
    ) -> Optional[Any]:
        """Run the energy management.

        This method initializes the energy management run by setting its
        start datetime, updating predictions, and optionally starting
        optimization depending on the selected mode or configuration.

        Args:
            start_datetime (DateTime): The starting timestamp of the energy management run.
            mode (EnergyManagementMode): The management mode to use. Must be one of:
                - "OPTIMIZATION": Runs the optimization process.
                - "PREDICTION": Updates the forecast without optimization.
                - "DISABLED": Does not run.

                Defaults to the mode defined in the current configuration.
            algorithm (OptimizationAlgorithm, optional):
                The algorithm to use. Must be one of:
                - "GENETIC": Optimization uses the `GENETIC` optimization algorithm.
                - "GENETIC0": Optimization uses the `GENETIC0` optimization algorithm.

                Defaults to the algorithm defined in the current configuration.
            request (optional): An optimization request for the optimizer (e.g. a
                `GeneticRequest` for `GENETIC`), completed by its
                `prepare_from_request()`. If not provided, the optimizer prepares its
                parameters from configuration and predictions.
            overrides (Mapping, optional): Run-time overrides of the optimizer's settings,
                e.g. ``{"generations": 10, "seed": 42}``.
            force_enable (bool, optional): If True, updates also the prediction providers that
                are disabled. Adapters that are not selected never run: they change settings
                and control devices.
            force_update (bool, optional): If True, forces data to be refreshed
                even if a cached version is still valid.

        Returns:
            The native optimization solution produced by this run, or None when
            no optimization completed. Previous successful results remain available
            through the solution getters after an aborted run.

        Raises:
            PredictionUpdateError: If `mode` is given as "PREDICTION" and an enabled provider
                fails. The other providers are updated nevertheless.
        """
        prediction_requested = mode == EnergyManagementMode.PREDICTION
        async with EnergyManagement._run_lock:
            if mode is None:
                mode = self.config.ems.mode

            if mode not in EnergyManagementMode._value2member_map_:
                raise ValueError(f"Unknown energy management mode {mode}.")
            if mode == EnergyManagementMode.DISABLED:
                logger.info("Energy management run disabled.")
                return None

            logger.info("Starting energy management run.")

            # Remember/ set the start datetime of this energy management run.
            # None leads to current time as start datetime
            if algorithm is None:
                algorithm = self.config.optimization.algorithm
            run_clock = EnergyManagement._run_clock(algorithm)
            if start_datetime is None and run_clock.timezone is not None:
                # E.g. consumer windows and midnight-based forecasts use the site clock,
                # which can differ from the server's local timezone.
                start_datetime = to_datetime(in_timezone=run_clock.timezone)
            start = self.set_start_datetime(start_datetime, interval_seconds=run_clock.slot_seconds)

            optimizing = mode == EnergyManagementMode.OPTIMIZATION
            run_log = RunLog(
                mode=EnergyManagementMode(mode),
                algorithm=str(algorithm) if optimizing else None,
                interval_seconds=run_clock.slot_seconds if optimizing else None,
                start_datetime=start,
            )
            EnergyManagement._publish_run_log(run_log)
            try:
                with collect_run_issues(run_log):
                    run_log.config = config_snapshot(self.config)
                    try:
                        # Through the class: tests run ``run()`` on a stand-in energy management.
                        result = await EnergyManagement._run_stages(
                            self,
                            run_log,
                            mode=mode,
                            algorithm=algorithm,
                            request=request,
                            overrides=overrides,
                            force_enable=force_enable,
                            force_update=force_update,
                            prediction_requested=prediction_requested,
                        )
                    except CancelledError:
                        run_log.close("aborted")
                        raise
                    except Exception as exc:
                        if run_log.outcome == "running":
                            run_log.record_failure(exc, "Energy management run failed.")
                            run_log.close("failed")
                        raise
                    finally:
                        EnergyManagement._stage = EnergyManagementStage.IDLE
                    if run_log.outcome == "running":
                        run_log.close("completed")
            finally:
                EnergyManagement._save_run_log(self.config, run_log)
            return result

    @staticmethod
    def _save_run_log(config: Any, run_log: RunLog) -> None:
        """Save a closed run log as configured, if it needs saving. Never raises."""
        try:
            output = config.general.data_output_path
            keep = config.ems.run_log_keep
        except Exception as exc:  # recording never fails the run
            logger.warning("Run log {} not saved: {}", run_log.run_id, exc)
            return
        save_run_log(run_log, output, keep)

    @staticmethod
    def _publish_run_log(run_log: RunLog) -> None:
        """Make ``run_log`` the latest run log, and of an optimization run the latest of those."""
        EnergyManagement._run_log = run_log
        if run_log.mode == EnergyManagementMode.OPTIMIZATION:
            EnergyManagement._optimization_run_log = run_log

    @staticmethod
    def _enter_stage(run_log: RunLog, stage: EnergyManagementStage) -> None:
        """Enter ``stage`` in the energy management and in the run log."""
        EnergyManagement._stage = stage
        run_log.begin_stage(stage)

    async def _run_stages(
        self,
        run_log: RunLog,
        *,
        mode: EnergyManagementMode,
        algorithm: OptimizationAlgorithm,
        request: Optional[Any],
        overrides: Optional[Mapping[str, Any]],
        force_enable: Optional[bool],
        force_update: Optional[bool],
        prediction_requested: bool,
    ) -> Optional[Any]:
        """Run the stages of an energy management run; see ``run()``.

        Closes ``run_log`` when the run ends otherwise than completed; ``run()`` closes it as
        completed.
        """
        # --- Data Aquisition ---
        EnergyManagement._enter_stage(run_log, EnergyManagementStage.DATA_ACQUISITION)

        # Throw away any memory cached results of the last energy management run.
        CacheEnergyManagementStore().clear()

        # --- Adapter update     ---
        try:
            await self.adapter.update_data()
        except Exception as e:
            report_run_failure(f"Adapter update failed - phase {EnergyManagement._stage}.", e)

        # --- Prediction ---
        EnergyManagement._enter_stage(run_log, EnergyManagementStage.FORECAST_RETRIEVAL)

        # Update the predictions
        logger.info("Starting energy management prediction update.")
        prediction_failed = False
        try:
            await self.prediction.update_data(force_enable=force_enable, force_update=force_update)
        except Exception as e:
            report_run_failure(f"Prediction update failed - phase {EnergyManagement._stage}.", e)
            prediction_failed = True

        if mode == EnergyManagementMode.PREDICTION:
            if prediction_failed:
                run_log.close("failed")
                if prediction_requested:
                    raise PredictionUpdateError(
                        "At least one enabled prediction provider failed, "
                        "see the log of the AEOZ application. The other providers were updated.",
                        run_id=run_log.run_id,
                    )
            logger.info("Energy management run done (predictions updated)")
            return None

        # --- Optimization ---
        EnergyManagement._enter_stage(run_log, EnergyManagementStage.OPTIMIZATION_PREPARATION)
        optimization_start = to_datetime()
        logger.info("Starting energy management optimization.")

        run_solution: Any
        optimizer = get_optimizer(algorithm)

        # --- Optimizers of the registry ---
        if optimizer is None:
            logger.error(f"Unknown optimization algorithm: '{algorithm}'. Skipping.")
            run_log.close("aborted")
            return None

        # Prepare optimization parameters
        logger.info(f"{algorithm}: Starting optimzation parameter preparation.")
        if EnergyManagement._start_datetime is None:  # Make mypy happy - already set by us
            raise RuntimeError(f"{algorithm}: Start datetime not set.")
        start = EnergyManagement._start_datetime
        observation = EnergyManagement._observation_datetime or start
        previous = EnergyManagement._optimizer_runs.get(optimizer.name)
        warm_start = None if previous is None else previous.result
        try:
            # The preparation never fails: invalid inputs get fallbacks (ADR 0006). An
            # exception here is a bug, handled like one in the run or the conversion.
            # The predictions were updated above; after a failed update the preparation tries
            # once more.
            if request is None:
                parameters = await optimizer.prepare(
                    start,
                    observation,
                    warm_start,
                    overrides,
                    predictions_updated=not prediction_failed,
                )
            else:
                parameters = await optimizer.prepare_from_request(
                    request,
                    start,
                    observation,
                    warm_start,
                    overrides,
                    predictions_updated=not prediction_failed,
                )

            # --- Optimization (CPU-bound → MUST offload) ---
            EnergyManagement._enter_stage(run_log, EnergyManagementStage.OPTIMIZATION)
            loop = get_running_loop()
            # The run's context goes along, so the run log also collects the optimizer's
            # warnings and errors.
            result = await loop.run_in_executor(None, copy_context().run, optimizer.run, parameters)

            # Build all representations before publishing any of them.
            optimization_solution, plan = await optimizer.convert(parameters, result)

        except Exception as e:
            report_run_failure(f"{algorithm}: Energy management optimization failed.", e)
            run_log.close("failed")
            return None

        # Publish a consistent set without yielding to another coroutine.
        EnergyManagement._optimizer_runs[optimizer.name] = OptimizerRun(
            parameters=parameters, result=result
        )
        EnergyManagement._optimization_solution = optimization_solution
        EnergyManagement._plan = plan
        run_solution = result

        logger.debug("{}: Energy management optimizer result:\n{}", algorithm, result)

        optimization_duration = to_datetime() - optimization_start
        logger.info(
            "{}: Energy management optimization completed in {:.1f} seconds.",
            algorithm,
            optimization_duration.total_seconds(),
        )

        logger.debug(
            "{}: Energy management optimization solution:\n{}",
            algorithm,
            EnergyManagement._optimization_solution,
        )
        logger.debug("{}: Energy management plan:\n{}", algorithm, EnergyManagement._plan)

        logger.info("{}: Energy management run done (optimization updated)", algorithm)
        notify_optimization_completed(
            getattr(self.config.ems, "notify_url", None),
            {
                "event": "optimization_completed",
                "algorithm": str(algorithm),
                "completed_at": to_datetime().to_iso8601_string(),
                "duration_s": round(optimization_duration.total_seconds(), 1),
            },
        )

        # --- Dispatch control by adapters ---
        EnergyManagement._enter_stage(run_log, EnergyManagementStage.CONTROL_DISPATCH)

        # Dispatch (sync → optionally offload)
        try:
            await self.adapter.update_data()
        except Exception as e:
            report_run_failure(f"Adapter update failed - phase {EnergyManagement._stage}.", e)

        # --- Idle ---
        # Remember energy run datetime.
        EnergyManagement._last_run_datetime = to_datetime()
        return run_solution
