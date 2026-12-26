"""Tests of the run log endpoints of the AEOZ application."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from aeoz.config.config import ConfigEOS
from aeoz.core.ems import EnergyManagement
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.core.emsrunlog import (
    NO_RUN_LOG_TITLE,
    RunLog,
    collect_run_issues,
    save_run_log,
)
from aeoz.optimization.preparationlog import report_preparation_issue
from aeoz.utils.datetimeutil import to_datetime


def _log(mode: EnergyManagementMode = EnergyManagementMode.OPTIMIZATION) -> RunLog:
    return RunLog(
        mode=mode,
        algorithm="GENETIC" if mode == EnergyManagementMode.OPTIMIZATION else None,
        start_datetime=to_datetime("2026-12-09T10:00:00Z"),
    )


@pytest.fixture
def client(config_eos: ConfigEOS) -> Any:
    """Client of the AEOZ application."""
    from aeoz.applications.aeoz.main import app

    return TestClient(app)


@pytest.fixture
def latest(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Set the latest run log and the latest optimization run log of the energy management."""

    def set_logs(run_log: Any, optimization_run_log: Any) -> None:
        monkeypatch.setattr(EnergyManagement, "_run_log", run_log)
        monkeypatch.setattr(EnergyManagement, "_optimization_run_log", optimization_run_log)

    return set_logs


@pytest.fixture
def output(config_eos: ConfigEOS) -> Path:
    """The data output path of the configuration."""
    path = config_eos.general.data_output_path
    assert path is not None
    return path


class TestRunLogEndpoint:
    """GET /v1/energy-management/run-log."""

    PATH = "/v1/energy-management/run-log"

    def test_without_run_is_a_problem_404(self, client: TestClient, latest: Any) -> None:
        latest(None, None)
        response = client.get(self.PATH)
        assert response.status_code == 404
        assert response.json()["title"] == NO_RUN_LOG_TITLE

    def test_returns_the_log_of_the_latest_run(self, client: TestClient, latest: Any) -> None:
        log = _log()
        with collect_run_issues(log):
            report_preparation_issue(
                "ERROR", "optimization.genetic", "Bad.", parameter="seed", consequence="Ignored."
            )
        latest(log, log)
        response = client.get(self.PATH)
        assert response.status_code == 200
        body = response.json()
        assert body["run_id"] == str(log.run_id)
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

    def test_a_mode_selects_the_latest_run_of_that_mode(
        self, client: TestClient, latest: Any
    ) -> None:
        optimization, prediction = _log(), _log(EnergyManagementMode.PREDICTION)
        latest(prediction, optimization)
        assert client.get(self.PATH).json()["run_id"] == str(prediction.run_id)
        answer = client.get(self.PATH, params={"mode": "OPTIMIZATION"})
        assert answer.json()["run_id"] == str(optimization.run_id)
        answer = client.get(self.PATH, params={"mode": "PREDICTION"})
        assert answer.json()["run_id"] == str(prediction.run_id)

    def test_no_run_of_the_mode_is_a_problem_404(self, client: TestClient, latest: Any) -> None:
        latest(_log(), _log())
        response = client.get(self.PATH, params={"mode": "PREDICTION"})
        assert response.status_code == 404
        assert response.json()["title"] == NO_RUN_LOG_TITLE

    def test_the_former_preparation_log_endpoint_is_gone(self, client: TestClient) -> None:
        assert client.get("/v1/energy-management/optimization/preparation-log").status_code == 404


class TestSavedRunLogEndpoints:
    """GET /v1/energy-management/run-logs and /v1/energy-management/run-logs/{run_id}."""

    PATH = "/v1/energy-management/run-logs"

    def test_lists_the_saved_logs(self, client: TestClient, output: Path) -> None:
        response = client.get(self.PATH)
        assert response.json() == []
        assert response.headers["cache-control"] == "no-store"
        log = _log()
        log.close("failed")
        save_run_log(log, output, keep=10)
        (summary,) = client.get(self.PATH).json()
        assert (summary["run_id"], summary["outcome"], summary["algorithm"]) == (
            str(log.run_id),
            "failed",
            "GENETIC",
        )

    def test_returns_a_saved_log_as_saved(self, client: TestClient, output: Path) -> None:
        log = _log()
        log.close("aborted")
        path = save_run_log(log, output, keep=10)
        assert path is not None
        response = client.get(f"{self.PATH}/{log.run_id}")
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/json"
        assert "content-disposition" not in response.headers
        assert response.content == path.read_bytes()

    def test_download_is_an_attachment(self, client: TestClient, output: Path) -> None:
        log = _log()
        log.close("failed")
        save_run_log(log, output, keep=10)
        response = client.get(f"{self.PATH}/{log.run_id}", params={"download": True})
        assert response.headers["content-disposition"] == (
            f'attachment; filename="run-log-{log.run_id}.json"'
        )

    def test_an_unknown_run_is_a_problem_404(self, client: TestClient) -> None:
        response = client.get(f"{self.PATH}/{uuid4()}")
        assert response.status_code == 404
        assert response.json()["title"] == NO_RUN_LOG_TITLE

    def test_an_invalid_run_id_is_rejected(self, client: TestClient) -> None:
        assert client.get(f"{self.PATH}/..%2Fsecret").status_code in (404, 422)
        assert client.get(f"{self.PATH}/not-a-uuid").status_code == 422
