"""Tests of the run log card and download of AEOZdash."""

from pathlib import Path
from typing import Any, Callable, Optional
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml
from starlette.testclient import TestClient

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components import runlog
from aeoz.config.config import ConfigEOS
from aeoz.core.ems import EnergyManagement
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import (
    NO_RUN_LOG_TITLE,
    ForecastCoverage,
    RunIssue,
    RunLog,
    save_run_log,
)
from aeoz.utils.datetimeutil import to_datetime


def _log(
    *issues: RunIssue, mode: EnergyManagementMode = EnergyManagementMode.OPTIMIZATION
) -> RunLog:
    return RunLog(
        mode=mode,
        algorithm="GENETIC" if mode == EnergyManagementMode.OPTIMIZATION else None,
        start_datetime=to_datetime("2026-12-09T10:00:00Z"),
        issues=list(issues),
    )


def _issue(severity: str, component: str, **kwargs: str) -> RunIssue:
    return RunIssue.model_validate(
        {
            "timestamp": to_datetime("2026-12-09T10:00:01Z"),
            "severity": severity,
            "component": component,
            "message": kwargs.pop("message", "A problem."),
            **kwargs,
        }
    )


def _failed_log() -> RunLog:
    """A run that failed in the optimization, with a stage and a configuration."""
    log = _log()
    log.config = {"ems": {"interval": 900}}
    log.begin_stage(EnergyManagementStage.OPTIMIZATION)
    try:
        try:
            raise KeyError("pv_forecast")
        except KeyError as cause:
            raise RuntimeError("Optimization failed") from cause
    except RuntimeError as exc:
        log.record_failure(exc, "The optimization failed.")
    log.end_stage("failed")
    log.close("failed")
    return log


def _section(page: BeautifulSoup, title: str) -> Any:
    """The collapsible section of a title."""
    for details in page.find_all("details"):
        summary = details.find("summary")
        if summary is not None and summary.get_text(strip=True) == title:
            return details
    raise AssertionError(f"No section {title}")


def _html(log: Optional[RunLog], error: Optional[str] = None, **kwargs: Any) -> str:
    return to_xml(
        runlog.RunLogCard(log, error, open=kwargs.pop("open", False), timezone="UTC", **kwargs)
    )


class TestRunLogCard:
    """The card shows what happened in a run."""

    def test_lists_errors_and_warnings_with_their_consequence(self) -> None:
        log = _log(
            _issue(
                "ERROR",
                "optimization.genetic",
                parameter="horizon_hours",
                message="optimization.genetic.horizon_hours 0 is not positive.",
                consequence="Using 24.",
                stage="OPTIMIZATION_PREPARATION",
            ),
            _issue("WARNING", "devices.batteries.battery1", consequence="Counting from SoC."),
        )
        html = _html(log, open=True)
        assert "Run Log: running (1 error, 1 warning)" in html
        assert html.index("ERROR") < html.index("WARNING")
        for text in (
            "OPTIMIZATION_PREPARATION",
            "optimization.genetic",
            "horizon_hours",
            "is not positive.",
            "Using 24.",
            "devices.batteries.battery1",
            "Counting from SoC.",
        ):
            assert text in html
        # Errors and warnings differ in icon, not only in color.
        assert "circle-x" in html and "triangle-alert" in html
        # Errors take the color of the AEOZdash theme.
        assert "text-destructive" in html
        assert f'id="{runlog.RUN_LOG_ID}"' in html and "open" in html

    def test_empty_log_says_there_were_no_problems(self) -> None:
        html = _html(_log())
        assert "(0 errors, 0 warnings)" in html
        assert "met no problems" in html
        assert "<table" not in html

    def test_failed_run_shows_the_exception_chain_stages_and_configuration(self) -> None:
        log = _failed_log()
        html = _html(log)
        assert "Run Log: failed" in html
        assert "The optimization failed." in html
        assert "RuntimeError: Optimization failed" in html
        assert "KeyError: " in html
        # Frames name the function.
        assert "_failed_log" in html
        for text in ("Stages", "Environment", "Configuration", '"interval": 900'):
            assert text in html
        assert log.environment.python in html

    def test_forecast_coverage_opens_when_an_input_is_not_complete(self) -> None:
        def coverage(input: str, available: int) -> ForecastCoverage:
            return ForecastCoverage(
                input=input,
                keys=["key"],
                provider="Provider" + input,
                horizon_start=to_datetime("2026-12-09T10:00:00Z"),
                horizon_end=to_datetime("2026-12-09T14:00:00Z"),
                interval_seconds=3600,
                slots=4,
                available_slots=available,
                filled_slots=4 - available,
                available_until=to_datetime("2026-12-09T12:00:00Z"),
                first_missing=to_datetime("2026-12-09T12:00:00Z"),
                fallback="zero",
            )

        log = _log()
        log.forecast_coverage = [coverage("load", 4)]
        complete = BeautifulSoup(_html(log), "html.parser")
        assert "Forecast Coverage" in complete.get_text()
        assert not _section(complete, "Forecast Coverage").has_attr("open")
        log.forecast_coverage = [
            coverage("load", 4),
            coverage("pv_forecast", 2),
            coverage("elec_price", 0),
        ]
        page = BeautifulSoup(_html(log), "html.parser")
        assert _section(page, "Forecast Coverage").has_attr("open")
        text = page.get_text()
        for expected in ("pv_forecast", "incomplete", "2/4", "unavailable", "0/4", "Providerload"):
            assert expected in text

    def test_no_forecast_coverage_section_without_entries(self) -> None:
        assert "Forecast Coverage" not in _html(_log())

    def test_times_in_the_location_zone(self) -> None:
        html = to_xml(runlog.RunLogCard(_log(), None, open=False, timezone="Europe/Berlin"))
        assert "11:00:00" in html  # 10:00 UTC

    def test_download_link_of_the_run(self) -> None:
        log = _log()
        html = _html(log)
        assert f"{runlog.RUN_LOG_ROUTE}/{log.run_id}.json" in html
        assert f'download="run-log-{log.run_id}.json"' in html
        assert "Read the file before you share it." in html

    def test_before_the_first_run_and_on_errors(self) -> None:
        assert "no run has started yet" in _html(None)
        assert "server down" in _html(None, "server down")

    def test_a_full_log_says_how_many_problems_are_not_listed(self) -> None:
        log = _log(_issue("ERROR", "prediction"))
        log.omitted = 3
        assert "3 further problems were not listed" in _html(log)

    def test_other_card_id(self) -> None:
        assert 'id="other-run-log"' in _html(_log(), card_id="other-run-log")


class TestFetchRunLog:
    @pytest.mark.parametrize(
        "status, body, expected_log, expected_error",
        [
            (404, {"title": NO_RUN_LOG_TITLE}, False, False),
            # A server without the endpoint, e.g. the parent project's EOS server, is an error.
            (404, {"detail": "Not Found"}, False, True),
            (500, {"title": "Internal"}, False, True),
            (200, None, True, False),
        ],
    )
    def test_fetch_run_log(
        self,
        status: int,
        body: Optional[dict[str, Any]],
        expected_log: bool,
        expected_error: bool,
    ) -> None:
        response = MagicMock(status_code=status)
        response.json.return_value = _log().model_dump(mode="json") if body is None else body
        transport = MagicMock()
        transport.request.return_value = response
        log, error = runlog.fetch_run_log(
            AeozClient("localhost", 8603, transport), EnergyManagementMode.OPTIMIZATION
        )
        assert transport.request.call_args.args[1].endswith("/v1/energy-management/run-log")
        assert transport.request.call_args.kwargs["params"] == {"mode": "OPTIMIZATION"}
        assert (log is not None, error is not None) == (expected_log, expected_error)


@pytest.fixture
def aeoz(
    config_eos: ConfigEOS,
    aeoz_client_for: Callable[[Any], tuple[AeozClient, list[tuple[str, str]]]],
    monkeypatch: pytest.MonkeyPatch,
) -> AeozClient:
    """Client of an AEOZ application in this process, without a run so far."""
    from aeoz.applications.aeoz.main import app

    monkeypatch.setattr(EnergyManagement, "_run_log", None)
    monkeypatch.setattr(EnergyManagement, "_optimization_run_log", None)
    client, _ = aeoz_client_for(app)
    return client


@pytest.fixture
def output(config_eos: ConfigEOS) -> Path:
    """The data output path of the configuration."""
    path = config_eos.general.data_output_path
    assert path is not None
    return path


class TestRunLogDownload:
    """The JSON file of a run log, from the AEOZ application."""

    def test_a_saved_log_as_saved(self, aeoz: AeozClient, output: Path) -> None:
        log = _failed_log()
        path = save_run_log(log, output, keep=10)
        assert path is not None
        assert runlog.run_log_download(aeoz, log.run_id) == path.read_bytes()

    def test_the_latest_log_that_is_not_saved(
        self, aeoz: AeozClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        optimization, prediction = _log(), _log(mode=EnergyManagementMode.PREDICTION)
        monkeypatch.setattr(EnergyManagement, "_run_log", prediction)
        monkeypatch.setattr(EnergyManagement, "_optimization_run_log", optimization)
        for log in (optimization, prediction):
            content = runlog.run_log_download(aeoz, log.run_id)
            assert content is not None
            assert RunLog.model_validate_json(content).run_id == log.run_id

    def test_an_unknown_run(self, aeoz: AeozClient) -> None:
        assert runlog.run_log_download(aeoz, uuid4()) is None


class TestRunLogRoute:
    """GET /aeozdash/run-log/<run_id>.json of AEOZdash."""

    @pytest.fixture
    def client(self, aeoz: AeozClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        monkeypatch.setattr("sys.argv", ["aeozdash"])
        from aeoz.applications.aeozdash import main as aeozdash

        monkeypatch.setattr(aeozdash.page_services, "aeoz", aeoz)
        return TestClient(aeozdash.app)

    def test_download(self, client: TestClient, output: Path) -> None:
        log = _failed_log()
        path = save_run_log(log, output, keep=10)
        assert path is not None
        answer = client.get(f"{runlog.RUN_LOG_ROUTE}/{log.run_id}.json")
        assert answer.status_code == 200
        assert answer.headers["content-disposition"] == (
            f'attachment; filename="run-log-{log.run_id}.json"'
        )
        assert answer.content == path.read_bytes()

    def test_unknown_run_and_no_run_id(self, client: TestClient) -> None:
        assert client.get(f"{runlog.RUN_LOG_ROUTE}/{uuid4()}.json").status_code == 404
        assert client.get(f"{runlog.RUN_LOG_ROUTE}/config.json").status_code == 404

    def test_aeoz_application_not_reachable(
        self, client: TestClient, aeoz_offline: AeozClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aeoz.applications.aeozdash import main as aeozdash

        monkeypatch.setattr(aeozdash.page_services, "aeoz", aeoz_offline)
        assert client.get(f"{runlog.RUN_LOG_ROUTE}/{uuid4()}.json").status_code == 502
