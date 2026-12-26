"""Tests of the card Run logs of the Admin page of AEOZdash."""

import json
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml
from starlette.testclient import TestClient

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.runlog import RUN_LOG_ROUTE
from aeoz.applications.aeozdash.pages import adminrunlogs
from aeoz.applications.aeozdash.pages.adminrunlogs import (
    ADMIN_RUN_LOG_ID,
    ADMIN_RUN_LOGS_CARD_ID,
    ADMIN_RUN_LOGS_ROUTE,
    AdminRunLogsCard,
    RunLogUploadError,
    parse_run_log,
    run_logs_action,
    share_issue_url,
)
from aeoz.config.config import ConfigEOS
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import RunLog, save_run_log
from aeoz.utils.datetimeutil import to_datetime

FORM = Path(__file__).parent.parent / ".github" / "ISSUE_TEMPLATE" / "run-log.yml"


def _failed_log() -> RunLog:
    """A run that failed in the optimization."""
    log = RunLog(
        mode=EnergyManagementMode.OPTIMIZATION,
        algorithm="GENETIC",
        start_datetime=to_datetime("2026-12-09T10:00:00Z"),
    )
    log.begin_stage(EnergyManagementStage.OPTIMIZATION)
    try:
        raise RuntimeError("Optimization failed")
    except RuntimeError as exc:
        log.record_failure(exc, "The optimization failed.")
    log.end_stage("failed")
    log.close("failed")
    return log


def _file(log: RunLog) -> bytes:
    return log.model_dump_json(indent=2).encode()


def _query(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def _page(card: Any) -> BeautifulSoup:
    return BeautifulSoup(to_xml(card), "html.parser")


class TestParseRunLog:
    def test_a_run_log_file(self) -> None:
        log = _failed_log()
        assert parse_run_log(_file(log)).run_id == log.run_id

    @pytest.mark.parametrize(
        "content, message",
        [
            (b"", "No file selected"),
            (b"{ not json", "no run log"),
            (b'{"outcome": "failed"}', "no run log"),
        ],
    )
    def test_refused(self, content: bytes, message: str) -> None:
        with pytest.raises(RunLogUploadError, match=message):
            parse_run_log(content)

    def test_too_large(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(adminrunlogs, "RUN_LOG_MAX_BYTES", 10)
        with pytest.raises(RunLogUploadError, match="larger than"):
            parse_run_log(_file(_failed_log()))


class TestShareIssueUrl:
    def test_fills_the_issue_form(self) -> None:
        log = _failed_log()
        url, includes = share_issue_url(log, _file(log))
        query = _query(url)
        assert includes
        assert url.startswith("https://github.com/b0661/AEOZ/issues/new?")
        assert query["template"] == "run-log.yml"
        assert query["title"] == "[RUN LOG]: failed (OPTIMIZATION GENETIC) in OPTIMIZATION"
        assert query["run_id"] == str(log.run_id)
        assert query["aeoz_version"] == log.environment.aeoz
        assert query["failed_stage"] == "OPTIMIZATION"
        assert query["exceptions"] == "RuntimeError: Optimization failed"
        assert json.loads(query["run_log"])["run_id"] == str(log.run_id)

    def test_url_fields_match_the_issue_form(self) -> None:
        import yaml

        form = yaml.safe_load(FORM.read_text(encoding="utf-8"))
        field_ids = {item.get("id") for item in form["body"]}
        log = _failed_log()
        query = _query(share_issue_url(log, _file(log))[0])
        assert set(query) - {"template", "title"} <= field_ids

    def test_a_large_run_log_is_left_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(adminrunlogs, "SHARE_URL_MAX_LENGTH", 600)
        log = _failed_log()
        url, includes = share_issue_url(log, _file(log))
        assert not includes
        assert "run_log" not in _query(url)
        assert len(url) <= 600


@pytest.fixture
def aeoz(
    config_eos: ConfigEOS,
    aeoz_client_for: Callable[[Any], tuple[AeozClient, list[tuple[str, str]]]],
) -> AeozClient:
    """Client of an AEOZ application in this process."""
    from aeoz.applications.aeoz.main import app

    client, _ = aeoz_client_for(app)
    return client


@pytest.fixture
def saved(config_eos: ConfigEOS) -> RunLog:
    """A failed run whose run log is saved."""
    log = _failed_log()
    assert save_run_log(log, config_eos.general.data_output_path, keep=10) is not None
    return log


class TestAdminRunLogsCard:
    def test_without_saved_run_logs(self, aeoz: AeozClient) -> None:
        page = _page(AdminRunLogsCard(aeoz))
        assert page.select_one(f"#{ADMIN_RUN_LOGS_CARD_ID}") is not None
        assert "No run log is saved." in page.get_text()

    def test_lists_the_saved_run_logs_with_their_controls(
        self, aeoz: AeozClient, saved: RunLog
    ) -> None:
        page = _page(AdminRunLogsCard(aeoz))
        text = page.get_text()
        assert "OPTIMIZATION GENETIC" in text and "failed" in text
        # The stage that failed has its own column.
        assert "Failed stage" in text
        cells = [td.get_text() for td in page.select("tbody td")]
        assert "OPTIMIZATION" in cells
        values = [json.loads(str(b["hx-vals"])) for b in page.select("button[hx-vals]")]
        assert {"action": "view", "run_id": str(saved.run_id)} in values
        assert {"action": "share", "run_id": str(saved.run_id)} in values
        download = page.select_one(f'a[href$="{RUN_LOG_ROUTE}/{saved.run_id}.json"]')
        assert download is not None
        # Upload of a file to view.
        assert page.select_one('form input[type="file"][name="file"]') is not None

    def test_aeoz_application_not_reachable(self, aeoz_offline: AeozClient) -> None:
        assert "Can not retrieve the run logs" in _page(AdminRunLogsCard(aeoz_offline)).get_text()


class TestRunLogsAction:
    def test_view(self, aeoz: AeozClient, saved: RunLog) -> None:
        page = _page(run_logs_action(aeoz, "view", str(saved.run_id), None))
        shown = page.select_one(f"#{ADMIN_RUN_LOG_ID}")
        assert shown is not None
        assert "RuntimeError: Optimization failed" in shown.get_text()
        assert shown.select_one("a[download]") is not None

    def test_share_shows_the_run_log_for_review_first(
        self, aeoz: AeozClient, saved: RunLog
    ) -> None:
        page = _page(run_logs_action(aeoz, "share", str(saved.run_id), None))
        text = page.get_text()
        assert "Read the run log before you share it" in text
        assert f'"run_id": "{saved.run_id}"' in page.select("pre")[-1].get_text()
        link = page.find("a", string="Open GitHub issue")
        assert link is not None and link["target"] == "_blank"
        assert _query(str(link["href"]))["run_id"] == str(saved.run_id)

    def test_upload_is_shown_and_not_kept(self, aeoz: AeozClient, config_eos: ConfigEOS) -> None:
        log = _failed_log()
        page = _page(run_logs_action(aeoz, "upload", "", _file(log)))
        assert "shown here only and not kept" in page.get_text()
        shown = page.select_one(f"#{ADMIN_RUN_LOG_ID}")
        assert shown is not None and "Optimization failed" in shown.get_text()
        # An uploaded run log is not offered for download: it is not on this instance.
        assert shown.select_one(f'a[href$="{log.run_id}.json"]') is None
        assert aeoz.run_logs() == []

    def test_a_refused_upload_says_why(self, aeoz: AeozClient) -> None:
        assert "no run log" in _page(run_logs_action(aeoz, "upload", "", b"[]")).get_text()

    @pytest.mark.parametrize("run_id", ["not-a-uuid", "6f1c2b3a-0d4e-4f5a-8b6c-7d8e9fa0b1c2"])
    def test_unknown_run(self, aeoz: AeozClient, run_id: str) -> None:
        assert "is saved" in _page(run_logs_action(aeoz, "view", run_id, None)).get_text()


class TestRoute:
    @pytest.fixture
    def client(self, aeoz: AeozClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        monkeypatch.setattr("sys.argv", ["aeozdash"])
        from aeoz.applications.aeozdash import main as aeozdash

        monkeypatch.setattr(aeozdash.page_services, "aeoz", aeoz)
        return TestClient(aeozdash.app)

    def test_upload(self, client: TestClient) -> None:
        log = _failed_log()
        answer = client.post(
            ADMIN_RUN_LOGS_ROUTE,
            data={"action": "upload"},
            files={"file": ("run-log.json", _file(log), "application/json")},
        )
        assert answer.status_code == 200
        assert f'id="{ADMIN_RUN_LOGS_CARD_ID}"' in answer.text
        assert "Optimization failed" in answer.text

    def test_view(self, client: TestClient, saved: RunLog) -> None:
        answer = client.post(
            ADMIN_RUN_LOGS_ROUTE, data={"action": "view", "run_id": str(saved.run_id)}
        )
        assert f'id="{ADMIN_RUN_LOG_ID}"' in answer.text

    def test_admin_page_has_the_card(self, client: TestClient) -> None:
        answer = client.get("/aeozdash/admin")
        assert answer.status_code == 200
        assert f'id="{ADMIN_RUN_LOGS_CARD_ID}"' in answer.text
