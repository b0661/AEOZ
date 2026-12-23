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


@pytest.fixture
def client() -> Any:
    """Client of the AEOZ application."""
    from fastapi.testclient import TestClient

    from aeoz.applications.aeoz.main import app

    return TestClient(app)


class TestPreparationLogEndpoint:
    """GET /v1/energy-management/optimization/preparation-log."""

    PATH = "/v1/energy-management/optimization/preparation-log"

    def test_without_run_is_a_problem_404(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(EnergyManagement, "_optimization_run_log", None)
        response = client.get(self.PATH)
        assert response.status_code == 404
        assert response.json()["title"] == "Preparation log retrieval failed"

    def test_returns_the_log_of_the_latest_run(
        self, client: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _log()
        with collect_run_issues(log):
            report_preparation_issue(
                "ERROR", "optimization.genetic", "Bad.", parameter="seed", consequence="Ignored."
            )
        monkeypatch.setattr(EnergyManagement, "_optimization_run_log", log)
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
