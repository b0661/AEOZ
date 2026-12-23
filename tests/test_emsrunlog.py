"""Tests of the run log of an energy management run."""

import asyncio
import platform
import time
from collections.abc import Mapping
from typing import Any, Optional
from unittest.mock import AsyncMock, Mock

import pytest
from loguru import logger

from aeoz.config.config import ConfigEOS
from aeoz.core import ems as ems_module
from aeoz.core import emsrunlog
from aeoz.core.ems import EnergyManagement, PredictionUpdateError
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import (
    MAX_TEXT_LENGTH,
    RunEnvironment,
    RunLog,
    collect_run_issues,
    report_run_failure,
    report_run_issue,
)
from aeoz.core.version import __version__
from aeoz.optimization.optimizer import RunClock
from aeoz.optimization.preparationlog import report_preparation_issue
from aeoz.utils.datetimeutil import DateTime, to_datetime

ACQUISITION = EnergyManagementStage.DATA_ACQUISITION
OPTIMIZATION = EnergyManagementStage.OPTIMIZATION


def _log() -> RunLog:
    return RunLog(algorithm="GENETIC", start_datetime=to_datetime("2026-12-09T10:00:00Z"))


def _raise_in_aeoz() -> None:
    """Raise an exception in AEOZ code: a date-time that cannot be parsed."""
    to_datetime("no date-time")


class TestReportRunIssue:
    """report_run_issue() records a structured entry and writes the application log."""

    def test_adds_the_entry_to_the_open_log_and_logs_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue(
                "ERROR", "adapter", "Adapter failed.", parameter="host", consequence="Skipped."
            )
        (issue,) = log.issues
        assert (issue.severity, issue.component, issue.parameter, issue.consequence) == (
            "ERROR",
            "adapter",
            "host",
            "Skipped.",
        )
        assert issue.stage is None
        assert "Adapter failed. Skipped." in caplog.text

    def test_names_the_caller_as_origin_of_the_log_line(self) -> None:
        names: list[str] = []
        sink = logger.add(lambda message: names.append(message.record["function"]))
        try:
            report_run_issue("WARNING", "x", "message")
        finally:
            logger.remove(sink)
        assert names == ["test_names_the_caller_as_origin_of_the_log_line"]

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_run_issue("WARNING", "devices.batteries.battery1", "No SoC.")
        assert "No SoC." in caplog.text

    def test_cuts_long_texts(self) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("WARNING", "x", "a" * (MAX_TEXT_LENGTH + 100))
        assert len(log.issues[0].message) == MAX_TEXT_LENGTH

    @pytest.mark.parametrize(
        "text, secret",
        [
            ("GET https://api.example.com/v1?apikey=abc123&lat=1 failed", "abc123"),
            ("GET https://api.example.com/v1?key=abc123 failed", "abc123"),
            ("Login failed for http://eos:hunter2@host:8086/db", "hunter2"),
            ("Request refused: access_token=tok-1 expired", "tok-1"),
            ("Bad config {'api_key': 'k-9'}", "k-9"),
            ("Header Authorization: Bearer eyJhbGciOi.payload rejected", "eyJhbGciOi.payload"),
            ("Header Authorization: Basic dXNlcjpwYXNz rejected", "dXNlcjpwYXNz"),
            ("Bad config password = 'my secret pw' ignored", "my secret pw"),
            ("Login failed for https://eos:p@ss@host/db", "p@ss"),
            ("Bad config password='abc def", "abc def"),
        ],
    )
    def test_masks_secrets(self, text: str, secret: str) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "prediction", text, consequence=f"Retry {text}")
            logger.warning(text)
        assert len(log.issues) == 2  # reported and captured
        for issue in log.issues:
            assert secret not in issue.message and emsrunlog.MASK in issue.message
        assert secret not in (log.issues[0].consequence or "")

    @pytest.mark.parametrize(
        "text",
        [
            "measurement_key_soc_factor of battery1 not set: token budget 5 of 10.",
            "access_token: not set, using none.",
            "max_tokens=5 of the provider.",
            "Basic settings of battery1 are used.",
            "Authorization: not set.",
            "Missing bearer token.",
        ],
    )
    def test_keeps_texts_without_secrets(self, text: str) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "devices", text, parameter="access_token")
        assert (log.issues[0].message, log.issues[0].parameter) == (text, "access_token")

    def test_masks_long_texts_fast(self) -> None:
        text = "a" * 20_000 + " token=abc"
        start = time.monotonic()
        with collect_run_issues(_log()) as log:
            report_run_issue("WARNING", "prediction", text)
        assert time.monotonic() - start < 1.0
        assert len(log.issues[0].message) == MAX_TEXT_LENGTH

    def test_keeps_at_most_max_issues_and_counts_the_rest(self) -> None:
        with collect_run_issues(_log()) as log:
            for number in range(emsrunlog.MAX_ISSUES + 5):
                report_run_issue("WARNING", "prediction", f"Problem {number}.")
        # A problem that is not listed is counted once, like a listed one.
        with collect_run_issues(log):
            report_run_issue("WARNING", "prediction", f"Problem {emsrunlog.MAX_ISSUES}.")
        assert len(log.issues) == emsrunlog.MAX_ISSUES
        assert log.omitted == 5
        assert log.model_dump()["omitted"] == 5

    def test_a_failing_entry_does_not_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(**kwargs: Any) -> None:
            raise ValueError("broken")

        monkeypatch.setattr(emsrunlog, "RunIssue", fail)
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "x", "message")
        assert log.issues == []


class TestReportRunFailure:
    """report_run_failure() logs the traceback and records the failure, not an issue."""

    def test_records_the_failure_in_the_current_stage(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            log.begin_stage(ACQUISITION)
            try:
                raise ConnectionError("token=abc123 refused")
            except ConnectionError as exc:
                report_run_failure("Adapter update failed.", exc)
        (failure,) = log.failures
        assert (failure.stage, failure.message) == (ACQUISITION, "Adapter update failed.")
        assert failure.exceptions[0].message == f"token={emsrunlog.MASK} refused"
        assert _stages(log) == [(ACQUISITION, "failed")]
        assert log.issues == []
        assert "Adapter update failed." in caplog.text and "Traceback" in caplog.text

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_run_failure("Adapter update failed.", RuntimeError("down"))
        assert "Adapter update failed." in caplog.text


class TestCollectRunIssues:
    """collect_run_issues() captures the other warnings and errors of the run."""

    def test_captures_other_warnings_and_errors_once(self) -> None:
        with collect_run_issues(_log()) as log:
            logger.info("not a problem")
            logger.warning("Forecast {} incomplete", "pv")
            logger.critical("broken")
            report_run_issue("ERROR", "optimization.genetic", "reported")
        assert [(i.severity, i.message, i.parameter) for i in log.issues] == [
            ("WARNING", "Forecast pv incomplete", None),
            ("ERROR", "broken", None),
            ("ERROR", "reported", None),
        ]
        # Captured entries name the module that logged them.
        assert log.issues[0].component == __name__
        assert (log.errors, log.warnings) == (2, 1)

    def test_stops_capturing_when_closed(self) -> None:
        with collect_run_issues(_log()) as log:
            pass
        logger.warning("after the run")
        report_run_issue("ERROR", "x", "after the run")
        assert log.issues == []

    def test_ignores_other_tasks(self) -> None:
        async def other(started: asyncio.Event, go: asyncio.Event) -> None:
            started.set()
            await go.wait()
            logger.warning("from another task")

        async def main() -> RunLog:
            started, go = asyncio.Event(), asyncio.Event()
            task = asyncio.create_task(other(started, go))
            await started.wait()
            with collect_run_issues(_log()) as log:
                go.set()
                await task
                logger.warning("from the run")
            return log

        log = asyncio.run(main())
        assert [issue.message for issue in log.issues] == ["from the run"]

    def test_empty_log(self) -> None:
        with collect_run_issues(_log()) as log:
            pass
        assert (log.issues, log.errors, log.warnings) == ([], 0, 0)
        dumped = log.model_dump(mode="json")
        assert (dumped["errors"], dumped["warnings"], dumped["algorithm"]) == (0, 0, "GENETIC")
        assert (dumped["outcome"], dumped["stages"], dumped["failures"]) == ("running", [], [])

    def test_tags_issues_with_the_stage_they_were_met_in(self) -> None:
        with collect_run_issues(_log()) as log:
            logger.warning("before the stages")
            log.begin_stage(ACQUISITION)
            logger.warning("adapter slow")
            log.begin_stage(OPTIMIZATION)
            report_run_issue("ERROR", "optimization.genetic", "Bad value.")
            log.close("completed")
            logger.warning("after the stages")
        assert [(i.stage, i.message) for i in log.issues] == [
            (None, "before the stages"),
            (ACQUISITION, "adapter slow"),
            (OPTIMIZATION, "Bad value."),
            (None, "after the stages"),
        ]


class TestRunLogStages:
    """The stages of a run and its outcome."""

    def test_a_new_stage_ends_the_previous_one(self) -> None:
        log = _log()
        assert log.current_stage() is None
        log.begin_stage(ACQUISITION)
        assert log.current_stage() == ACQUISITION
        assert (log.stages[0].outcome, log.stages[0].end_datetime) == ("running", None)
        log.begin_stage(OPTIMIZATION)
        assert [(s.stage, s.outcome) for s in log.stages] == [
            (ACQUISITION, "ok"),
            (OPTIMIZATION, "running"),
        ]
        assert log.stages[0].end_datetime is not None
        assert log.current_stage() == OPTIMIZATION

    def test_close_ends_the_stage_and_sets_outcome_and_end(self) -> None:
        log = _log()
        log.begin_stage(ACQUISITION)
        log.close("completed")
        assert (log.outcome, log.current_stage()) == ("completed", None)
        assert log.end_datetime is not None and log.stages[0].outcome == "ok"

    def test_a_stage_with_a_failure_stays_failed(self) -> None:
        log = _log()
        log.begin_stage(ACQUISITION)
        log.record_failure(RuntimeError("adapter down"))
        # The run goes on in the stage after the failure.
        assert log.current_stage() == ACQUISITION
        log.begin_stage(OPTIMIZATION)
        log.record_failure(RuntimeError("solver crashed"))
        log.close("failed")
        assert [(s.stage, s.outcome) for s in log.stages] == [
            (ACQUISITION, "failed"),
            (OPTIMIZATION, "failed"),
        ]
        assert [f.stage for f in log.failures] == [ACQUISITION, OPTIMIZATION]
        assert log.outcome == "failed"

    def test_end_stage_without_stage_does_nothing(self) -> None:
        log = _log()
        log.end_stage("failed")
        assert log.stages == []


class TestRecordFailure:
    """RunLog.record_failure() keeps the exception chain without source or local data."""

    def test_records_type_message_and_frames(self) -> None:
        log = _log()
        try:
            _raise_in_aeoz()
        except Exception as exc:
            log.record_failure(exc)
        (failure,) = log.failures
        assert failure.stage is None
        exception = failure.exceptions[0]
        assert exception.type == "ValueError"
        assert "no date-time" in exception.message
        functions = [frame.function for frame in exception.frames]
        assert functions[:2] == ["test_records_type_message_and_frames", "_raise_in_aeoz"]
        # Frames in AEOZ code are relative to the directory of the package; this test module
        # lies outside the known directories.
        assert exception.frames[0].file is None
        aeoz_files = {frame.file for frame in exception.frames[2:]}
        assert "aeoz/utils/datetimeutil.py" in aeoz_files
        assert all(not (frame.file or "").startswith("/") for frame in exception.frames)
        dumped = log.model_dump(mode="json")
        assert set(dumped["failures"][0]["exceptions"][0]["frames"][0]) == {
            "file",
            "line",
            "function",
        }

    def test_records_causes_and_contexts_but_not_suppressed_ones(self) -> None:
        log = _log()
        try:
            try:
                raise KeyError("inner")
            except KeyError as inner:
                raise RuntimeError("outer") from inner
        except RuntimeError as exc:
            log.record_failure(exc)
        try:
            try:
                raise KeyError("handled")
            except KeyError:
                raise ValueError("while handling")  # noqa: B904 - the context is the point
        except ValueError as exc:
            log.record_failure(exc)
        try:
            try:
                raise KeyError("hidden")
            except KeyError:
                raise ValueError("suppressed") from None
        except ValueError as exc:
            log.record_failure(exc)
        assert [[e.type for e in f.exceptions] for f in log.failures] == [
            ["RuntimeError", "KeyError"],
            ["ValueError", "KeyError"],
            ["ValueError"],
        ]

    def test_qualifies_types_outside_builtins(self) -> None:
        log = _log()
        log.record_failure(asyncio.CancelledError())
        assert log.failures[0].exceptions[0].type == "asyncio.exceptions.CancelledError"

    def test_masks_secrets_in_messages(self) -> None:
        log = _log()
        log.record_failure(ConnectionError("GET https://x.example/v1?apikey=abc123 failed"))
        message = log.failures[0].exceptions[0].message
        assert "abc123" not in message and emsrunlog.MASK in message

    def test_keeps_the_innermost_frames(self) -> None:
        def recurse(depth: int) -> None:
            if depth == 0:
                raise RecursionError("deep")
            recurse(depth - 1)

        log = _log()
        try:
            recurse(emsrunlog.MAX_FRAMES + 10)
        except RecursionError as exc:
            log.record_failure(exc)
        exception = log.failures[0].exceptions[0]
        assert len(exception.frames) == emsrunlog.MAX_FRAMES
        # MAX_FRAMES + 12 frames: this test and MAX_FRAMES + 11 calls of recurse().
        assert exception.omitted_frames == 12
        assert exception.frames[-1].function == "recurse"

    def test_keeps_the_first_failures_only(self) -> None:
        log = _log()
        for number in range(emsrunlog.MAX_FAILURES + 3):
            log.record_failure(RuntimeError(f"failure {number}"))
        assert len(log.failures) == emsrunlog.MAX_FAILURES
        assert log.failures[-1].exceptions[0].message == f"failure {emsrunlog.MAX_FAILURES - 1}"

    def test_an_exception_without_message_does_not_raise(self) -> None:
        class Unprintable(Exception):
            def __str__(self) -> str:
                raise TypeError("no text")

        log = _log()
        log.record_failure(Unprintable())
        assert log.failures[0].exceptions[0].message == ""


class TestRunEnvironment:
    """The versions recorded in a run log."""

    def test_records_the_versions_of_this_process(self) -> None:
        environment = _log().environment
        assert environment.model_dump() == RunEnvironment.current().model_dump()
        assert (environment.aeoz, environment.python, environment.os) == (
            __version__,
            platform.python_version(),
            platform.system(),
        )


class StubOptimizer:
    """An optimizer whose preparation reports one problem and logs one warning."""

    name = "STUB"

    def __init__(self, fail_run: bool = False) -> None:
        self.fail_run = fail_run
        self.log_during_run: Optional[RunLog] = None

    def run_clock(self) -> RunClock:
        return RunClock(slot_seconds=3600)

    async def prepare(
        self,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Any,
        overrides: Optional[Mapping[str, Any]] = None,
    ) -> str:
        report_preparation_issue(
            "ERROR", "optimization.stub", "Bad value.", parameter="value", consequence="Using 1."
        )
        logger.warning("Forecast incomplete")
        return "parameters"

    async def prepare_from_request(
        self,
        request: Any,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Any,
        overrides: Optional[Mapping[str, Any]] = None,
    ) -> str:
        report_preparation_issue("WARNING", "request", "Request value ignored.")
        return "parameters"

    def run(self, parameters: str) -> str:
        # Runs in an executor thread.
        self.log_during_run = EnergyManagement.optimization_run_log()
        logger.warning("Solver did not converge")
        if self.fail_run:
            raise RuntimeError("solver crashed")
        return "result"

    async def convert(self, parameters: str, result: str) -> tuple[Any, Any]:
        return Mock(), Mock()


@pytest.fixture
def stub_ems(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch) -> EnergyManagement:
    """A clean energy management without prediction or adapter input/output."""
    cls = EnergyManagement
    for name in (
        "_start_datetime",
        "_observation_datetime",
        "_last_run_datetime",
        "_plan",
        "_optimization_solution",
        "_run_log",
        "_optimization_run_log",
    ):
        monkeypatch.setattr(cls, name, None)
    monkeypatch.setattr(cls, "_optimizer_runs", {})
    monkeypatch.setattr(cls, "_stage", EnergyManagementStage.IDLE)
    monkeypatch.setattr(
        cls, "prediction", Mock(update_data=AsyncMock(), _container_lock=asyncio.Lock())
    )
    monkeypatch.setattr(cls, "adapter", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(ems_module, "CacheEnergyManagementStore", Mock())
    monkeypatch.setattr(ems_module, "notify_optimization_completed", Mock())
    return cls()


def _use(monkeypatch: pytest.MonkeyPatch, optimizer: Optional[StubOptimizer]) -> None:
    monkeypatch.setattr(ems_module, "get_optimizer", lambda algorithm: optimizer)


START = to_datetime("2026-12-09T10:00:00+01:00", in_timezone="Europe/Berlin")
OPTIMIZE = EnergyManagementMode.OPTIMIZATION
PREDICT = EnergyManagementMode.PREDICTION
FORECAST = EnergyManagementStage.FORECAST_RETRIEVAL
PREPARATION = EnergyManagementStage.OPTIMIZATION_PREPARATION
DISPATCH = EnergyManagementStage.CONTROL_DISPATCH


def _stages(log: RunLog) -> list[tuple[EnergyManagementStage, str]]:
    return [(stage.stage, stage.outcome) for stage in log.stages]


class TestEnergyManagementRunLog:
    """The energy management records each run in a run log."""

    @pytest.mark.asyncio
    async def test_an_optimization_run_records_its_stages_and_issues(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        optimizer = StubOptimizer()
        _use(monkeypatch, optimizer)
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.optimization_run_log()
        assert log is not None and EnergyManagement.run_log() is log
        assert (log.mode, log.interval_seconds, log.outcome) == (OPTIMIZE, 3600, "completed")
        assert log.start_datetime == START and log.end_datetime is not None
        assert _stages(log) == [
            (ACQUISITION, "ok"),
            (FORECAST, "ok"),
            (PREPARATION, "ok"),
            (OPTIMIZATION, "ok"),
            (DISPATCH, "ok"),
        ]
        # The warning of the solver comes from the executor thread.
        assert [(i.stage, i.severity, i.component, i.message) for i in log.issues] == [
            (PREPARATION, "ERROR", "optimization.stub", "Bad value."),
            (PREPARATION, "WARNING", __name__, "Forecast incomplete"),
            (OPTIMIZATION, "WARNING", __name__, "Solver did not converge"),
        ]
        assert log.failures == []
        # Published when the run starts.
        assert optimizer.log_during_run is log
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_new_run_replaces_the_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        first = EnergyManagement.optimization_run_log()
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE, request=object())
        log = EnergyManagement.optimization_run_log()
        assert log is not None and first is not None and log is not first
        assert log.run_id != first.run_id
        assert [issue.message for issue in log.issues] == [
            "Request value ignored.",
            "Solver did not converge",
        ]

    @pytest.mark.asyncio
    async def test_a_failed_optimization_records_the_failure(
        self,
        stub_ems: EnergyManagement,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _use(monkeypatch, StubOptimizer(fail_run=True))
        result = await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        assert result is None and EnergyManagement.plan() is None
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "failed"
        assert _stages(log)[-1] == (OPTIMIZATION, "failed")
        (failure,) = log.failures
        assert failure.stage == OPTIMIZATION
        assert (failure.message or "").endswith(": Energy management optimization failed.")
        assert [(e.type, e.message) for e in failure.exceptions] == [
            ("RuntimeError", "solver crashed")
        ]
        # The application log has the traceback; the run log has it as failure, not as issue.
        assert "solver crashed" in caplog.text and "Traceback" in caplog.text
        assert all("optimization failed" not in issue.message for issue in log.issues)
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_failed_adapter_update_fails_its_stage_only(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        stub_ems.adapter.update_data = AsyncMock(side_effect=[ConnectionError("down"), None])
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "completed"
        assert _stages(log)[0] == (ACQUISITION, "failed")
        assert _stages(log)[-1] == (DISPATCH, "ok")
        (failure,) = log.failures
        assert failure.stage == ACQUISITION
        assert failure.exceptions[0].type == "ConnectionError"

    @pytest.mark.asyncio
    async def test_an_unknown_algorithm_aborts_the_run(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, None)
        assert await stub_ems.run(start_datetime=START, mode=OPTIMIZE) is None
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "aborted"
        assert _stages(log)[-1] == (PREPARATION, "ok")
        assert [i.severity for i in log.issues] == ["ERROR"]
        assert "Unknown optimization algorithm" in log.issues[0].message

    @pytest.mark.asyncio
    async def test_a_prediction_run_keeps_the_latest_optimization_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        optimization_log = EnergyManagement.optimization_run_log()
        await stub_ems.run(start_datetime=START, mode=PREDICT)
        log = EnergyManagement.run_log()
        assert log is not None and log is not optimization_log
        assert (log.mode, log.algorithm, log.interval_seconds, log.outcome) == (
            PREDICT,
            None,
            None,
            "completed",
        )
        assert _stages(log) == [(ACQUISITION, "ok"), (FORECAST, "ok")]
        assert EnergyManagement.optimization_run_log() is optimization_log

    @pytest.mark.asyncio
    async def test_a_failed_prediction_run_fails(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_ems.prediction.update_data = AsyncMock(side_effect=RuntimeError("provider down"))
        with pytest.raises(PredictionUpdateError):
            await stub_ems.run(start_datetime=START, mode=PREDICT)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert _stages(log)[-1] == (FORECAST, "failed")
        assert [f.exceptions[0].type for f in log.failures] == ["RuntimeError"]

    @pytest.mark.asyncio
    async def test_an_unexpected_exception_fails_the_run_and_is_raised(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        monkeypatch.setattr(
            ems_module, "CacheEnergyManagementStore", Mock(side_effect=RuntimeError("cache"))
        )
        with pytest.raises(RuntimeError, match="cache"):
            await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert log.failures[0].message == "Energy management run failed."
        assert _stages(log) == [(ACQUISITION, "failed")]
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_cancelled_run_is_aborted(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        stub_ems.prediction.update_data = AsyncMock(side_effect=asyncio.CancelledError())
        with pytest.raises(asyncio.CancelledError):
            await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "aborted"
        assert log.failures == []

    @pytest.mark.asyncio
    async def test_a_provider_update_is_a_prediction_run(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        provider = Mock(update_data=AsyncMock(side_effect=[None, RuntimeError("down")]))
        stub_ems.prediction.provider_by_id = Mock(return_value=provider)
        await stub_ems.update_prediction_provider("Provider")
        log = EnergyManagement.run_log()
        assert log is not None and (log.mode, log.outcome) == (PREDICT, "completed")
        assert _stages(log) == [(FORECAST, "ok")]
        with pytest.raises(PredictionUpdateError):
            await stub_ems.update_prediction_provider("Provider")
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert log.failures[0].message == "Prediction provider Provider update failed."
        assert EnergyManagement.optimization_run_log() is None
