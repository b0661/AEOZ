"""Tests of the run log of an energy management run."""

import asyncio
import platform
import time
from typing import Any

import pytest
from loguru import logger

from aeoz.core import emsrunlog
from aeoz.core.emsettings import EnergyManagementStage
from aeoz.core.emsrunlog import (
    MAX_TEXT_LENGTH,
    RunEnvironment,
    RunLog,
    collect_run_issues,
    report_run_issue,
)
from aeoz.core.version import __version__
from aeoz.utils.datetimeutil import to_datetime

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
