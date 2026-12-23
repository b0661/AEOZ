"""Tests of the log of the problems met by the parameter preparation."""

from collections.abc import Mapping
from typing import Any, Optional
from unittest.mock import AsyncMock, Mock

import pytest
from loguru import logger

from aeoz.config.config import ConfigEOS
from aeoz.core import ems as ems_module
from aeoz.core.ems import EnergyManagement
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import RunLog, collect_run_issues
from aeoz.optimization.optimizer import RunClock
from aeoz.optimization.preparationlog import report_preparation_issue
from aeoz.utils.datetimeutil import DateTime, to_datetime


def _log() -> RunLog:
    return RunLog(algorithm="GENETIC", start_datetime=to_datetime("2026-12-09T10:00:00Z"))


class TestReportPreparationIssue:
    """report_preparation_issue() records a structured entry in the run log and logs it.

    Masking, cutting and the limits of the entries are tested with ``report_run_issue()`` in
    ``test_emsrunlog.py``.
    """

    def test_adds_the_entry_to_the_open_log_and_logs_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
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
        with collect_run_issues(_log()) as log:
            for _ in range(2):
                report_preparation_issue(
                    "ERROR", "prediction", "prediction.hours not set.", consequence="Using 48.",
                    log_prefix="GENETIC: ",
                )
        assert [issue.message for issue in log.issues] == ["prediction.hours not set."]
        assert "GENETIC: prediction.hours not set. Using 48." in caplog.text

    def test_names_the_preparation_as_origin_of_the_log_line(self) -> None:
        names: list[str] = []
        sink = logger.add(lambda message: names.append(message.record["function"]))
        try:
            report_preparation_issue("WARNING", "x", "message")
        finally:
            logger.remove(sink)
        assert names == ["test_names_the_preparation_as_origin_of_the_log_line"]

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_preparation_issue("WARNING", "devices.batteries.battery1", "No SoC.")
        assert "No SoC." in caplog.text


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
        with collect_run_issues(log):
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
            "stage": None,
            "severity": "ERROR",
            "component": "optimization.genetic",
            "parameter": "seed",
            "message": "Bad.",
            "consequence": "Ignored.",
        }
