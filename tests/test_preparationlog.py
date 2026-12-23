"""Tests of the log of the problems met by the parameter preparation."""

import asyncio
from collections.abc import Mapping
from typing import Any, Optional
from unittest.mock import AsyncMock, Mock

import pytest
from loguru import logger

from aeoz.config.config import ConfigEOS
from aeoz.core import ems as ems_module
from aeoz.core.ems import EnergyManagement
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.optimization import preparationlog
from aeoz.optimization.optimizer import RunClock
from aeoz.optimization.preparationlog import (
    MAX_TEXT_LENGTH,
    PreparationLog,
    collect_preparation_issues,
    report_preparation_issue,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime


def _log() -> PreparationLog:
    return PreparationLog(algorithm="GENETIC", start_datetime=to_datetime("2026-12-09T10:00:00Z"))


class TestReportPreparationIssue:
    """report_preparation_issue() records a structured entry and writes the application log."""

    def test_adds_the_entry_to_the_open_log_and_logs_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue(
                "ERROR",
                "optimization.genetic",
                "optimization.genetic.horizon_hours -1 is not positive.",
                parameter="horizon_hours",
                consequence="Using 24.",
            )
        (issue,) = log.issues
        assert (issue.severity, issue.component, issue.parameter) == (
            "ERROR",
            "optimization.genetic",
            "horizon_hours",
        )
        assert issue.message == "optimization.genetic.horizon_hours -1 is not positive."
        assert issue.consequence == "Using 24."
        assert (log.errors, log.warnings) == (1, 0)
        assert "horizon_hours -1 is not positive. Using 24." in caplog.text

    def test_prefixes_the_application_log_and_adds_a_problem_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_preparation_issues(_log()) as log:
            for _ in range(2):
                report_preparation_issue(
                    "ERROR", "prediction", "prediction.hours not set.", consequence="Using 48.",
                    log_prefix="GENETIC: ",
                )
        assert [issue.message for issue in log.issues] == ["prediction.hours not set."]
        assert "GENETIC: prediction.hours not set. Using 48." in caplog.text

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_preparation_issue("WARNING", "devices.batteries.battery1", "No SoC.")
        assert "No SoC." in caplog.text

    def test_cuts_long_texts(self) -> None:
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue("WARNING", "x", "a" * (MAX_TEXT_LENGTH + 100))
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
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue("ERROR", "prediction", text, consequence=f"Retry {text}")
            logger.warning(text)
        assert len(log.issues) == 2  # reported and captured
        for issue in log.issues:
            assert secret not in issue.message and preparationlog.MASK in issue.message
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
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue("ERROR", "devices", text, parameter="access_token")
        assert (log.issues[0].message, log.issues[0].parameter) == (text, "access_token")

    def test_masks_long_texts_fast(self) -> None:
        import time

        text = "a" * 20_000 + " token=abc"
        start = time.monotonic()
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue("WARNING", "prediction", text)
        assert time.monotonic() - start < 1.0
        assert len(log.issues[0].message) == MAX_TEXT_LENGTH

    def test_keeps_at_most_max_issues_and_counts_the_rest(self) -> None:
        with collect_preparation_issues(_log()) as log:
            for number in range(preparationlog.MAX_ISSUES + 5):
                report_preparation_issue("WARNING", "prediction", f"Problem {number}.")
        # A problem that is not listed is counted once, like a listed one.
        with collect_preparation_issues(log):
            report_preparation_issue("WARNING", "prediction", f"Problem {preparationlog.MAX_ISSUES}.")
        assert len(log.issues) == preparationlog.MAX_ISSUES
        assert log.omitted == 5
        assert log.model_dump()["omitted"] == 5

    def test_a_failing_entry_does_not_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(**kwargs: Any) -> None:
            raise ValueError("broken")

        monkeypatch.setattr(preparationlog, "PreparationIssue", fail)
        with collect_preparation_issues(_log()) as log:
            report_preparation_issue("ERROR", "x", "message")
        assert log.issues == []


class TestCollectPreparationIssues:
    """collect_preparation_issues() captures the other warnings and errors of the preparation."""

    def test_captures_other_warnings_and_errors_once(self) -> None:
        with collect_preparation_issues(_log()) as log:
            logger.info("not a problem")
            logger.warning("Forecast {} incomplete", "pv")
            logger.critical("broken")
            report_preparation_issue("ERROR", "optimization.genetic", "reported")
        assert [(i.severity, i.message, i.parameter) for i in log.issues] == [
            ("WARNING", "Forecast pv incomplete", None),
            ("ERROR", "broken", None),
            ("ERROR", "reported", None),
        ]
        # Captured entries name the module that logged them.
        assert log.issues[0].component == __name__
        assert (log.errors, log.warnings) == (2, 1)

    def test_stops_capturing_when_closed(self) -> None:
        with collect_preparation_issues(_log()) as log:
            pass
        logger.warning("after the preparation")
        report_preparation_issue("ERROR", "x", "after the preparation")
        assert log.issues == []

    def test_ignores_other_tasks(self) -> None:
        async def other(started: asyncio.Event, go: asyncio.Event) -> None:
            started.set()
            await go.wait()
            logger.warning("from another task")

        async def main() -> PreparationLog:
            started, go = asyncio.Event(), asyncio.Event()
            task = asyncio.create_task(other(started, go))
            await started.wait()
            with collect_preparation_issues(_log()) as log:
                go.set()
                await task
                logger.warning("from the preparation")
            return log

        log = asyncio.run(main())
        assert [issue.message for issue in log.issues] == ["from the preparation"]

    def test_empty_log(self) -> None:
        with collect_preparation_issues(_log()) as log:
            pass
        assert (log.issues, log.errors, log.warnings) == ([], 0, 0)
        dumped = log.model_dump(mode="json")
        assert (dumped["errors"], dumped["warnings"], dumped["algorithm"]) == (0, 0, "GENETIC")


class StubOptimizer:
    """An optimizer whose preparation reports one problem and logs one warning."""

    name = "STUB"

    def __init__(self, fail_run: bool = False) -> None:
        self.fail_run = fail_run
        self.log_during_run: Optional[PreparationLog] = None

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
        self.log_during_run = EnergyManagement.preparation_log()
        if self.fail_run:
            raise RuntimeError("solver crashed")
        logger.error("not part of the preparation")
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
        "_preparation_log",
    ):
        monkeypatch.setattr(cls, name, None)
    monkeypatch.setattr(cls, "_optimizer_runs", {})
    monkeypatch.setattr(cls, "_stage", EnergyManagementStage.IDLE)
    monkeypatch.setattr(cls, "prediction", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(cls, "adapter", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(ems_module, "CacheEnergyManagementStore", Mock())
    monkeypatch.setattr(ems_module, "notify_optimization_completed", Mock())
    return cls()


def _use(monkeypatch: pytest.MonkeyPatch, optimizer: StubOptimizer) -> None:
    monkeypatch.setattr(ems_module, "get_optimizer", lambda algorithm: optimizer)


START = to_datetime("2026-12-09T10:00:00+01:00", in_timezone="Europe/Berlin")


class TestEnergyManagementPreparationLog:
    """The energy management keeps the preparation log of its latest optimization run."""

    @pytest.mark.asyncio
    async def test_the_run_publishes_the_problems_of_its_preparation(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        optimizer = StubOptimizer()
        _use(monkeypatch, optimizer)
        assert EnergyManagement.preparation_log() is None
        await stub_ems.run(start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION)
        log = EnergyManagement.preparation_log()
        assert log is not None and log.start_datetime == START
        # The error logged by the run is not part of the preparation.
        assert [(i.severity, i.component, i.parameter, i.consequence) for i in log.issues] == [
            ("ERROR", "optimization.stub", "value", "Using 1."),
            ("WARNING", __name__, None, None),
        ]
        # Published before the run starts.
        assert optimizer.log_during_run is log

    @pytest.mark.asyncio
    async def test_a_new_run_replaces_the_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION)
        first = EnergyManagement.preparation_log()
        await stub_ems.run(
            start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION, request=object()
        )
        log = EnergyManagement.preparation_log()
        assert log is not None and log is not first
        assert [issue.message for issue in log.issues] == ["Request value ignored."]

    @pytest.mark.asyncio
    async def test_a_run_that_stops_before_the_optimization_clears_the_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION)
        assert EnergyManagement.preparation_log() is not None
        monkeypatch.setattr(ems_module, "get_optimizer", lambda algorithm: None)
        assert await stub_ems.run(
            start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION
        ) is None
        assert EnergyManagement.preparation_log() is None

    @pytest.mark.asyncio
    async def test_a_failed_run_keeps_the_log_of_its_preparation(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer(fail_run=True))
        result = await stub_ems.run(start_datetime=START, mode=EnergyManagementMode.OPTIMIZATION)
        assert result is None and EnergyManagement.plan() is None
        log = EnergyManagement.preparation_log()
        assert log is not None and log.errors == 1


@pytest.fixture
def client() -> Any:
    """Client of the AEOZ application."""
    from fastapi.testclient import TestClient

    from aeoz.applications.aeoz.main import app

    return TestClient(app)


class TestPreparationLogEndpoint:
    """GET /v1/energy-management/optimization/preparation-log."""

    PATH = "/v1/energy-management/optimization/preparation-log"

    def test_without_run_is_a_problem_404(self, stub_ems: EnergyManagement, client: Any) -> None:
        response = client.get(self.PATH)
        assert response.status_code == 404
        assert response.json()["title"] == "Preparation log retrieval failed"

    def test_returns_the_log_of_the_latest_run(
        self, stub_ems: EnergyManagement, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _log()
        with collect_preparation_issues(log):
            report_preparation_issue(
                "ERROR", "optimization.genetic", "Bad.", parameter="seed", consequence="Ignored."
            )
        monkeypatch.setattr(EnergyManagement, "_preparation_log", log)
        response = client.get(self.PATH)
        assert response.status_code == 200
        body = response.json()
        assert (body["algorithm"], body["errors"], body["warnings"]) == ("GENETIC", 1, 0)
        assert body["issues"][0] | {"timestamp": None} == {
            "timestamp": None,
            "severity": "ERROR",
            "component": "optimization.genetic",
            "parameter": "seed",
            "message": "Bad.",
            "consequence": "Ignored.",
        }
