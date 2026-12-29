"""Discovery job: device discovery in the background, one job at a time (ADR 0031).

A discovery job runs the discovery methods the user chose, one after another in the order of
their estimates, so that the fast ones (e.g. SMA Speedwire) report first. It runs in a thread of
its own, because the methods block on sockets. Every device a method reports goes into the
discovery report of the method at once; the job tells which method runs, its phase and its
progress. Only one job runs at a time, whatever its methods: a second start is refused while one
runs, so that discovery never loads the network and the devices twice.

The user can cancel the job; it stops when the running method next looks at ``cancelled``. A job
also ends after ``MAX_JOB_S``. A restart of the AEOZ application ends it; the reports keep what it
found. The state of the running job and of the last one lives in memory only.
"""

import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal, Optional

from loguru import logger

from aeoz.adapter.controllers.controlabc import ControllerBaseSettings
from aeoz.adapter.controllers.controldiscovery import (
    DiscoveryBusy,
    DiscoveryHints,
    DiscoveryMethod,
    DiscoveryReports,
    DiscoveryResult,
    DiscoveryRun,
    DiscoveryUnavailable,
    FoundDevice,
    UnknownDiscoveryMethod,
    complete_hints,
    run_discovery,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime

#: Longest time in seconds a discovery job may run.
MAX_JOB_S = 3600.0
#: Longest time in seconds the shutdown of the application waits for a running job.
SHUTDOWN_WAIT_S = 5.0

JobStatus = Literal["running", "cancelling", "finished", "cancelled"]
MethodStatus = Literal["waiting", "running", "done", "unavailable", "failed", "cancelled"]


@dataclass(frozen=True)
class PlannedMethod:
    """One discovery method of a job, with its hints, before the job starts.

    Attributes:
        method: The discovery method.
        given_hints: The hints the user gave, kept in the report.
        hints: The complete hints the method runs with.
        estimate_s: How long the method takes at most, in seconds.
    """

    method: type[DiscoveryMethod]
    given_hints: Mapping[str, Any]
    hints: DiscoveryHints
    estimate_s: float


@dataclass(frozen=True)
class DiscoveryContext:
    """What the methods of a job need from the AEOZ application, taken when the job starts.

    Attributes:
        methods: Registered discovery methods by id.
        settings_classes: Settings class of each registered controller type.
        configured: Configured controller settings by device id.
        configured_devices: Configured devices by device section and device id.
        reports: The discovery reports the found devices go into.
    """

    methods: Mapping[str, type[DiscoveryMethod]]
    settings_classes: Mapping[str, type[ControllerBaseSettings]]
    configured: Mapping[str, ControllerBaseSettings]
    configured_devices: Mapping[str, Mapping[str, Any]]
    reports: DiscoveryReports


@dataclass(frozen=True)
class MethodState:
    """State of one discovery method in a job.

    Attributes:
        method_id: Id of the discovery method.
        estimate_s: How long it takes at most, in seconds.
        status: ``waiting``, ``running``, ``done``, ``unavailable`` (cannot run here, e.g. no
            socket), ``failed`` (unexpected error) or ``cancelled`` (by the user or the time
            limit of the job, ``MAX_JOB_S``).
        phase: What it does now, as the method tells, e.g. ``"address scan"``.
        done: Steps of the phase done.
        total: Steps of the phase; 0 if the method does not tell.
        found: Devices reported so far.
        notes: Notes of the method for the user.
        error: Why it is ``unavailable`` or ``failed``.
        started: Monotonic time it started, for the remaining time; None while waiting.
    """

    method_id: str
    estimate_s: float
    status: MethodStatus = "waiting"
    phase: Optional[str] = None
    done: int = 0
    total: int = 0
    found: int = 0
    notes: tuple[str, ...] = ()
    error: Optional[str] = None
    started: Optional[float] = None


@dataclass(frozen=True)
class DiscoveryJob:
    """Snapshot of a discovery job.

    Attributes:
        job_id: Id of the job, new for every job.
        status: ``running``, ``cancelling`` (asked to stop), ``finished`` or ``cancelled``: a
            method was cancelled, by the user or the time limit of the job (``MAX_JOB_S``). A
            cancel that stops no method, e.g. one after the last method or of a method that then
            fails, ends the job ``finished``.
        started: Time the job started.
        ended: Time it ended; None while it runs.
        methods: State of its methods in the order they run.
        remaining_s: Estimated seconds until it ends; 0 when it ended.
    """

    job_id: str
    status: JobStatus
    started: DateTime
    ended: Optional[DateTime]
    methods: tuple[MethodState, ...]
    remaining_s: float

    @property
    def estimate_s(self) -> float:
        """Estimated duration of the whole job, in seconds."""
        return sum(method.estimate_s for method in self.methods)

    @property
    def found(self) -> int:
        """Devices reported so far by all methods."""
        return sum(method.found for method in self.methods)


def plan_methods(
    requested: Mapping[str, Mapping[str, Any]],
    *,
    methods: Mapping[str, type[DiscoveryMethod]],
    configured: Mapping[str, ControllerBaseSettings],
) -> list[PlannedMethod]:
    """Check the hints of the requested methods and order the methods by their estimates.

    Args:
        requested: Hints the user gave by method id; empty: every method with its defaults.
        methods: Registered discovery methods by id.
        configured: Configured controller settings by device id, for the default hints.

    Returns:
        The methods with their hints and estimates, fastest first; equal estimates by id.

    Raises:
        UnknownDiscoveryMethod: If a requested method is not registered.
        InvalidHints: If the hints of a method are invalid.
        TypeError, ValueError: If a method breaks the hints contract (see ``complete_hints``).
    """
    chosen = dict(requested) if requested else {method_id: {} for method_id in methods}
    planned: list[PlannedMethod] = []
    for method_id, given in chosen.items():
        method = methods.get(method_id)
        if method is None:
            raise UnknownDiscoveryMethod(method_id)
        hints = complete_hints(method, given, configured)
        planned.append(PlannedMethod(method, dict(given), hints, method.estimate_s(hints)))
    return sorted(planned, key=lambda p: (p.estimate_s, p.method.METHOD_ID))


class _JobRun(DiscoveryRun):
    """Run of one method in a job: hands what the method tells to the job."""

    def __init__(
        self,
        cancel: threading.Event,
        past_deadline: Callable[[], bool],
        on_found: Callable[[FoundDevice], None],
        on_progress: Callable[[str, int, int], None],
    ) -> None:
        super().__init__(cancel)
        self._past_deadline = past_deadline
        self._on_found = on_found
        self._on_progress = on_progress

    @property
    def cancelled(self) -> bool:
        return super().cancelled or self._past_deadline()

    def found(self, device: FoundDevice) -> None:
        super().found(device)
        self._on_found(device)

    def progress(self, phase: str, done: int = 0, total: int = 0) -> None:
        self._on_progress(phase, max(done, 0), max(total, 0))


def _merge(
    reports: DiscoveryReports,
    planned: PlannedMethod,
    result: DiscoveryResult,
    now: DateTime,
    *,
    devices_only: bool = False,
) -> None:
    """Merge into the report of the method; a report that cannot be written is logged only."""
    method_id = planned.method.METHOD_ID
    try:
        reports.merge(method_id, planned.given_hints, result, now, devices_only=devices_only)
    except OSError as exc:  # the search itself goes on
        logger.warning("Device discovery report of {} not saved: {}", method_id, exc)


class DiscoveryJobRunner:
    """Runs one discovery job at a time in a thread of its own and keeps the last one.

    Thread-safe: ``start``, ``job``, ``cancel`` and ``shutdown`` may be called from any thread.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], DateTime] = lambda: to_datetime(in_timezone="UTC"),
        max_job_s: float = MAX_JOB_S,
    ) -> None:
        """Create a runner without a job.

        Args:
            clock: Monotonic clock in seconds, for the deadline and the remaining time.
            now: Wall clock, for the times of the job and of the reports.
            max_job_s: Longest time a job may run, in seconds.
        """
        self._clock = clock
        self._now = now
        self._max_job_s = max_job_s
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._job: Optional[DiscoveryJob] = None
        self._thread: Optional[threading.Thread] = None

    def start(self, planned: list[PlannedMethod], context: DiscoveryContext) -> DiscoveryJob:
        """Start a job that runs the planned methods in their order.

        Args:
            planned: The methods with their hints, from ``plan_methods``.
            context: What the methods need from the AEOZ application.

        Returns:
            The state of the job just started.

        Raises:
            DiscoveryBusy: If a job is running (see ``job()`` for its state).
        """
        with self._lock:
            if self._job is not None and self._job.ended is None:
                raise DiscoveryBusy("A discovery job is already running.")
            self._cancel = threading.Event()
            job = DiscoveryJob(
                job_id=str(uuid.uuid4()),
                status="running",
                started=self._now(),
                ended=None,
                methods=tuple(MethodState(p.method.METHOD_ID, p.estimate_s) for p in planned),
                remaining_s=sum(p.estimate_s for p in planned),
            )
            self._job = job
            self._thread = threading.Thread(
                target=self._run,
                args=(planned, context),
                name="device-discovery",
                daemon=True,
            )
            self._thread.start()
        logger.info(
            "Device discovery job {} started: {}",
            job.job_id,
            ", ".join(p.method.METHOD_ID for p in planned) or "no methods",
        )
        return job

    def job(self) -> Optional[DiscoveryJob]:
        """Return the running job, else the last one; None if no job ran yet."""
        with self._lock:
            return None if self._job is None else self._snapshot(self._job)

    def cancel(self) -> Optional[DiscoveryJob]:
        """Ask the running job to stop.

        Returns:
            The state of the job (``cancelling``), or None if no job is running.
        """
        with self._lock:
            if self._job is None or self._job.ended is not None:
                return None
            self._cancel.set()
            self._job = replace(self._job, status="cancelling")
            return self._snapshot(self._job)

    def join(self, timeout_s: Optional[float] = None) -> bool:
        """Wait for the thread of the job; True if no job runs any more."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout_s)
            return not thread.is_alive()
        return True

    def shutdown(self, timeout_s: float = SHUTDOWN_WAIT_S) -> None:
        """Cancel a running job and wait for it, at most ``timeout_s``; the thread is a daemon."""
        if self.cancel() is not None and not self.join(timeout_s):
            logger.warning("Device discovery job still running at shutdown, left behind")

    # ---------------- the thread of the job ----------------
    def _run(self, planned: list[PlannedMethod], context: DiscoveryContext) -> None:
        deadline = self._clock() + self._max_job_s
        reports = context.reports
        try:
            for index, plan in enumerate(planned):
                method_id = plan.method.METHOD_ID
                if self._cancel.is_set() or self._clock() >= deadline:
                    self._update(index, lambda m: replace(m, status="cancelled"))
                    continue
                self._update(index, lambda m: replace(m, status="running", started=self._clock()))
                run = self._method_run(index, plan, reports, deadline)
                status: MethodStatus = "done"
                error: Optional[str] = None
                notes: tuple[str, ...] = ()
                try:
                    result = run_discovery(
                        method_id,
                        plan.given_hints,
                        methods=context.methods,
                        settings_classes=context.settings_classes,
                        configured=context.configured,
                        configured_devices=context.configured_devices,
                        run=run,
                    )
                    notes = result.notes
                except DiscoveryUnavailable as exc:
                    status, error = "unavailable", str(exc)
                except Exception as exc:  # noqa: BLE001 - the next method still runs
                    logger.exception("Device discovery {} failed", method_id)
                    status, error = "failed", f"{type(exc).__name__}: {exc}"
                if status == "done" and run.cancelled:
                    status = "cancelled"
                if self._clock() >= deadline and not self._cancel.is_set():
                    notes = (*notes, "Time limit of the discovery job reached.")
                if status in ("unavailable", "failed") and run.devices:
                    # It reported devices before it stopped: the report says so.
                    notes = (*notes, f"The search stopped: {error}")
                if status in ("done", "cancelled") or run.devices:
                    # A method that could not run and reported nothing leaves the report as is.
                    _merge(reports, plan, DiscoveryResult(notes=notes), self._now())
                self._update(
                    index,
                    lambda m: replace(m, status=status, error=error, notes=notes, phase=None),
                )
        finally:
            with self._lock:
                job = self._job
                if job is not None:
                    # By its methods: a cancel after the last one ended stopped nothing.
                    cancelled = any(m.status == "cancelled" for m in job.methods)
                    job = replace(
                        job, status="cancelled" if cancelled else "finished", ended=self._now()
                    )
                    self._job = job
            if job is not None:
                logger.info(
                    "Device discovery job {} {}: {} devices", job.job_id, job.status, job.found
                )

    def _method_run(
        self, index: int, plan: PlannedMethod, reports: DiscoveryReports, deadline: float
    ) -> _JobRun:
        """The run of the method at ``index``: its devices go into its report and the job."""

        def found(device: FoundDevice) -> None:
            # Into the report first: a poll that sees the count then reads the device too.
            _merge(
                reports, plan, DiscoveryResult(devices=(device,)), self._now(), devices_only=True
            )
            self._update(index, lambda m: replace(m, found=m.found + 1))

        def progress(phase: str, done: int, total: int) -> None:
            self._update(index, lambda m: replace(m, phase=phase, done=done, total=total))

        return _JobRun(self._cancel, lambda: self._clock() >= deadline, found, progress)

    def _update(self, index: int, change: Callable[[MethodState], MethodState]) -> None:
        with self._lock:
            if self._job is None:
                return
            states = list(self._job.methods)
            states[index] = change(states[index])
            self._job = replace(self._job, methods=tuple(states))

    def _snapshot(self, job: DiscoveryJob) -> DiscoveryJob:
        """The job with the remaining time as of now; called with the lock held."""
        if job.ended is not None:
            return replace(job, remaining_s=0.0)
        now = self._clock()
        remaining = 0.0
        for method in job.methods:
            if method.status == "waiting":
                remaining += method.estimate_s
            elif method.status == "running" and method.started is not None:
                remaining += max(method.estimate_s - (now - method.started), 0.0)
        return replace(job, remaining_s=remaining)
