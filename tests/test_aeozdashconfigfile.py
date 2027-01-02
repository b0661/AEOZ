"""Tests for the AEOZdash configuration: its file, its Admin card and its routes (ADR 0022)."""

import json
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml
from starlette.testclient import TestClient

from aeoz.applications.aeozdash import aeozdashconfig
from aeoz.applications.aeozdash.aeozdashconfig import (
    AEOZDASH_CONFIG,
    CONFIG_FILE_NAME,
    CONFIG_MAX_BYTES,
    INVALID_FILE_SUFFIX,
    AEOZdashConfig,
    AEOZdashConfigError,
    config_file,
    config_text,
    parse_config,
)
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashSettings
from aeoz.applications.aeozdash.pages.adminaeozdashconfig import (
    AEOZDASH_CONFIG_CARD_ID,
    AEOZDASH_CONFIGURATION_CATEGORY,
    AdminAEOZdashConfig,
)
from aeoz.config.config import ConfigEOS
from aeoz.core.version import __version__

ROUTE = "/aeozdash/aeozdash-config"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestFile:
    def test_place(self, aeozdash_user_data_directory: Path) -> None:
        assert config_file() == aeozdash_user_data_directory / CONFIG_FILE_NAME

    def test_defaults_without_a_file(self) -> None:
        assert AEOZDASH_CONFIG.current().model_dump() == AEOZdashSettings().model_dump()
        assert not config_file().exists()

    def test_set_value_writes_only_the_changes(self) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        assert json.loads(config_file().read_text()) == {
            "version": __version__,
            "plan": {"energy_kwh": False},
        }
        assert AEOZDASH_CONFIG.current().plan.energy_kwh is False

    def test_value_back_to_the_default_leaves_no_section(self) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", True)

        assert json.loads(config_file().read_text()) == {"version": __version__}

    @pytest.mark.parametrize(
        "path, value",
        [("plan/colour", {}), ("plan/color", {"load": "red"}), ("style", "bar")],
    )
    def test_set_value_refuses_unknown_settings_and_invalid_values(
        self, path: str, value: Any
    ) -> None:
        with pytest.raises(AEOZdashConfigError):
            AEOZDASH_CONFIG.set_value(path, value)
        assert not config_file().exists()

    def test_file_changed_by_other_means_applies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        AEOZDASH_CONFIG.current()
        _write(config_file(), '{"plan": {"plan_table_open": true}}')
        # The file is checked again after the recheck interval
        monkeypatch.setattr(aeozdashconfig, "CONFIG_RECHECK_S", 0.0)

        assert AEOZDASH_CONFIG.current().plan.plan_table_open is True

    def test_invalid_file_means_defaults(self, caplog: pytest.LogCaptureFixture) -> None:
        _write(config_file(), '{"plan": {"color": {"load": "red"}}}')

        assert AEOZDASH_CONFIG.current().model_dump() == AEOZdashSettings().model_dump()

    def test_change_keeps_an_invalid_file_as_a_copy(self) -> None:
        _write(config_file(), "{ not json")

        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        assert config_file().with_name(CONFIG_FILE_NAME + INVALID_FILE_SUFFIX).read_text() == (
            "{ not json"
        )
        assert AEOZDASH_CONFIG.current().plan.energy_kwh is False

    def test_refused_change_leaves_an_invalid_file_in_place(self) -> None:
        _write(config_file(), "{ not json")

        with pytest.raises(AEOZdashConfigError):
            AEOZDASH_CONFIG.set_value("plan/colour", {})

        assert config_file().read_text() == "{ not json"
        assert not config_file().with_name(CONFIG_FILE_NAME + INVALID_FILE_SUFFIX).exists()

    @pytest.mark.parametrize("change", ["replace", "reset"])
    def test_upload_edit_and_reset_keep_an_invalid_file_as_a_copy(self, change: str) -> None:
        _write(config_file(), "{ not json")

        if change == "replace":
            AEOZDASH_CONFIG.replace('{"plan": {"energy_kwh": false}}')
        else:
            AEOZDASH_CONFIG.reset()

        copy = config_file().with_name(CONFIG_FILE_NAME + INVALID_FILE_SUFFIX)
        assert copy.read_text() == "{ not json"

    def test_change_is_aborted_if_an_invalid_file_can_not_be_moved_aside(self) -> None:
        _write(config_file(), "{ not json")

        with patch.object(Path, "replace", side_effect=OSError("read-only")):
            with pytest.raises(AEOZdashConfigError, match="read-only"):
                AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        assert config_file().read_text() == "{ not json"
        assert not config_file().with_name(CONFIG_FILE_NAME + INVALID_FILE_SUFFIX).exists()

    def test_unreadable_file_is_never_replaced(self) -> None:
        _write(config_file(), '{"plan": {"energy_kwh": false}}')
        with patch.object(aeozdashconfig, "_read", side_effect=PermissionError("denied")):
            for change in (
                lambda: AEOZDASH_CONFIG.set_value("plan/factor_percent", False),
                lambda: AEOZDASH_CONFIG.replace("{}"),
                AEOZDASH_CONFIG.reset,
            ):
                with pytest.raises(AEOZdashConfigError, match="denied"):
                    change()

        assert config_file().read_text() == '{"plan": {"energy_kwh": false}}'

    def test_failed_write_keeps_the_file(self) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)
        with patch.object(aeozdashconfig, "write_atomic", side_effect=OSError("disk full")):
            with pytest.raises(AEOZdashConfigError, match="disk full"):
                AEOZDASH_CONFIG.set_value("plan/factor_percent", False)

        assert AEOZDASH_CONFIG.current().plan.factor_percent is True
        assert AEOZDASH_CONFIG.current().plan.energy_kwh is False

    def test_concurrent_changes_keep_each_other(self) -> None:
        options = ["energy_kwh", "factor_percent", "price_minor_unit", "plan_table_open"]
        config = AEOZdashConfig()
        threads = [
            threading.Thread(
                target=config.set_value, args=(f"plan/{option}", option == "plan_table_open")
            )
            for option in options
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        plan = config.current().plan
        assert (plan.energy_kwh, plan.factor_percent, plan.price_minor_unit) == (
            False,
            False,
            False,
        )
        assert plan.plan_table_open is True

    def test_reset_removes_the_file(self) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        AEOZDASH_CONFIG.reset()

        assert not config_file().exists()
        assert AEOZDASH_CONFIG.current().model_dump() == AEOZdashSettings().model_dump()


class TestParse:
    def test_round_trip(self) -> None:
        settings = AEOZdashSettings.model_validate(
            {"version": "0.4.0", "plan": {"color": {"load": "#ABCDEF"}}}
        )
        assert settings.links.aeoz_public_url is None
        settings.links.aeoz_public_url = "https://api.example.com/prefix"
        assert parse_config(config_text(settings)).model_dump() == settings.model_dump()

    @pytest.mark.parametrize(
        "text, reason",
        [
            ("{ not json", "not valid JSON"),
            ("[]", "JSON object"),
            ('{"plan": {"colour": {}}}', "plan/colour"),
            ('{"display": {}}', "display"),
            ('{"plan": {"width": {"load": 9}}}', "plan/width/load"),
        ],
    )
    def test_refused_with_the_reason(self, text: str, reason: str) -> None:
        with pytest.raises(AEOZdashConfigError, match=reason):
            parse_config(text)

    def test_too_large(self) -> None:
        with pytest.raises(AEOZdashConfigError, match="larger"):
            parse_config(b" " * (CONFIG_MAX_BYTES + 1))

    def test_older_version_is_accepted(self) -> None:
        assert parse_config('{"version": "0.0.1"}').version == "0.0.1"


def _page(component: object) -> BeautifulSoup:
    return BeautifulSoup(to_xml(component), "html.parser")


class TestAdminCard:
    def test_category_with_path_defaults_and_controls(self) -> None:
        category, cards = AdminAEOZdashConfig()
        page = _page(cards[0])

        assert category == AEOZDASH_CONFIGURATION_CATEGORY
        assert str(config_file()) in page.get_text()
        assert json.loads(page.select("pre")[-1].get_text()) == {"version": ""}
        assert page.select_one(f"a[href$='{ROUTE}/{CONFIG_FILE_NAME}']") is not None
        assert page.select_one("input[type=file][name=file]") is not None
        assert page.select_one("button[hx-confirm]") is not None
        assert page.select_one("textarea[name=content]") is not None

    def test_shows_why_a_file_is_ignored(self) -> None:
        _write(config_file(), "{ not json")
        page = _page(AdminAEOZdashConfig()[1][0])

        assert "ignores the file" in page.get_text()
        assert page.select("pre")[-1].get_text() == "{ not json"

    def test_restart_card_targets_the_local_server_action(self) -> None:
        page = _page(AdminAEOZdashConfig()[1][1])

        restart = page.select_one("button[hx-post='/aeozdash/admin/restart']")
        assert restart is not None
        assert restart.get("hx-target") == "#aeozdash-restart-status"


@pytest.fixture
def client(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr("sys.argv", ["aeozdash"])
    from aeoz.applications.aeozdash import main as aeozdash

    return TestClient(aeozdash.app)


class TestRoutes:
    def test_download(self, client: TestClient) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        answer = client.get(f"{ROUTE}/{CONFIG_FILE_NAME}")

        assert answer.status_code == 200, answer.text
        assert CONFIG_FILE_NAME in answer.headers["content-disposition"]
        assert answer.json()["plan"] == {"energy_kwh": False}

    def test_download_without_a_file_gives_the_defaults(self, client: TestClient) -> None:
        assert client.get(f"{ROUTE}/{CONFIG_FILE_NAME}").json() == {"version": ""}

    def test_restart_returns_an_acknowledgment_then_schedules_restart(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aeoz.applications.aeozdash import main as aeozdash

        called: list[bool] = []
        monkeypatch.setattr(aeozdash, "_restart_aeozdash_process", lambda: called.append(True))

        answer = client.post("/aeozdash/admin/restart")

        assert answer.status_code == 200, answer.text
        assert "AEOZdash restart requested" in answer.text
        assert called == [True]

    def test_restart_uses_saved_listener_values(self, client: TestClient, config_eos, monkeypatch):
        from aeoz.applications.aeozdash import main as aeozdash

        config_eos.set_nested_value("server/aeozdash/host", "0.0.0.0")
        config_eos.set_nested_value("server/aeozdash/port", 8610)
        monkeypatch.setattr(aeozdash.sys, "argv", ["aeozdash", "--host", "127.0.0.1"])
        calls: list[tuple[str, list[str], dict[str, str]]] = []
        monkeypatch.setattr(
            aeozdash.os,
            "execve",
            lambda executable, arguments, environment: calls.append(
                (executable, arguments, environment)
            ),
        )

        aeozdash._restart_aeozdash_process()

        assert len(calls) == 1
        arguments = calls[0][1]
        assert arguments[arguments.index("--host") + 1] == "0.0.0.0"
        assert arguments[arguments.index("--port") + 1] == "8610"

    def test_save_edited_text(self, client: TestClient) -> None:
        answer = client.post(
            ROUTE, data={"action": "save", "content": '{"plan": {"plan_table_open": true}}'}
        )

        assert answer.status_code == 200
        assert f'id="{AEOZDASH_CONFIG_CARD_ID}"' in answer.text
        assert "Saved" in answer.text
        assert AEOZDASH_CONFIG.current().plan.plan_table_open is True

    def test_refused_edit_keeps_the_configuration_and_the_text(self, client: TestClient) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        answer = client.post(ROUTE, data={"action": "save", "content": '{"plan": {"colour": {}}}'})

        page = BeautifulSoup(answer.text, "html.parser")
        assert "plan/colour" in page.get_text()
        textarea = page.select_one("textarea[name=content]")
        assert textarea is not None
        assert textarea.get_text() == '{"plan": {"colour": {}}}'
        assert AEOZDASH_CONFIG.current().plan.energy_kwh is False

    def test_upload(self, client: TestClient) -> None:
        answer = client.post(
            ROUTE,
            data={"action": "upload"},
            files={
                "file": ("mine.json", b'{"plan": {"factor_percent": false}}', "application/json")
            },
        )

        assert "Uploaded" in answer.text
        assert AEOZDASH_CONFIG.current().plan.factor_percent is False

    def test_refused_upload(self, client: TestClient) -> None:
        answer = client.post(
            ROUTE,
            data={"action": "upload"},
            files={"file": ("mine.json", b"[1, 2]", "application/json")},
        )

        assert "JSON object" in answer.text
        assert not config_file().exists()

    def test_reset(self, client: TestClient) -> None:
        AEOZDASH_CONFIG.set_value("plan/energy_kwh", False)

        answer = client.post(ROUTE, data={"action": "reset"})

        assert "Reset" in answer.text
        assert not config_file().exists()

    def test_admin_page_shows_one_category_for_settings_and_translations(
        self, client: TestClient
    ) -> None:
        from aeoz.applications.aeozdash.aeozclient import AeozClient
        from aeoz.applications.aeozdash.pages.admin import Admin

        with (
            patch.object(AeozClient, "config", return_value={}),
            patch.object(AeozClient, "config_backups", return_value={}),
        ):
            page = _page(Admin(AeozClient("127.0.0.1", 8603)))

        headings = [heading.get_text(strip=True) for heading in page.select("h3")]
        assert headings.count("AEOZdash configuration") == 1
        assert "Translations" not in headings
        section = page.get_text()
        assert section.index("AEOZdash configuration") < section.index("Translate")
