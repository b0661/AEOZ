"""Configuration response redaction and safe write-back through the in-process API."""

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient
from loguru import logger

import aeoz.applications.aeoz.main as eos
from aeoz.applications.aeoz.main import app
from aeoz.config import configsecrets
from aeoz.config.config import ConfigEOS
from aeoz.config.configencrypt import decrypt_config, encrypt_config, is_encrypted
from aeoz.config.configsecrets import (
    MASK,
    is_masked,
    load_addon_options,
    load_secret_files,
    mask_value,
    redact,
    strip_masked,
)

HA_TOKEN = "example-home-assistant-credential"
TIBBER_TOKEN = "example-tibber-credential"
CONFIG = "/v1/config"


class TestSecretMasking:
    @pytest.mark.parametrize(
        ("value", "masked"),
        [
            ("postgresql://eos:fake@db:5432/eos", "postgresql://eos:***@db:5432/eos"),
            ("host=db password='two words' dbname=eos", "host=db password=*** dbname=eos"),
            (
                "postgresql://db/eos?password=fake&sslmode=require",
                "postgresql://db/eos?password=***&sslmode=require",
            ),
            ("postgresql://db:5432/eos", "postgresql://db:5432/eos"),
        ],
    )
    def test_only_dsn_password_is_masked(self, value: str, masked: str) -> None:
        assert mask_value("dsn", value) == masked
        assert is_masked("dsn", masked) == (masked != value)

    def test_nested_values_are_masked_and_round_trip_as_omissions(self) -> None:
        source = {"forecast": {"token": HA_TOKEN, "entity": "x", "sites": [{"api_key": "fake"}]}}
        masked = redact(source)
        assert masked == {"forecast": {"token": MASK, "entity": "x", "sites": [{"api_key": MASK}]}}
        assert strip_masked(masked) == {"forecast": {"entity": "x", "sites": [{}]}}
        assert source["forecast"]["token"] == HA_TOKEN
        assert mask_value("token", None) is None
        assert mask_value("api_key", "") == ""

    def test_shared_export_masks_urls_and_keeps_restore_safe(self) -> None:
        value = {
            "notify_url": "https://notify.example/path?token=private",
            "base_url": "https://u:p@host/path?key=private",
        }
        masked = redact(value, shared=True)
        assert masked["notify_url"] == "https://***"
        assert masked["base_url"] == "https://***@host/path?***"
        assert strip_masked(masked) == {}

    def test_encrypted_backup_round_trips_and_rejects_wrong_password(self) -> None:
        encrypted = encrypt_config('{"general": {"version": "1"}}', "correct horse")
        document = json.loads(encrypted)
        assert is_encrypted(document)
        assert decrypt_config(document, "correct horse") == {"general": {"version": "1"}}
        with pytest.raises(ValueError, match="wrong"):
            decrypt_config(document, "incorrect horse")


class TestConfigSecretResponses:
    @pytest.fixture
    def settings(
        self, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[TestClient, ConfigEOS]:
        monkeypatch.setenv("AEOZ_ELECPRICE__TIBBER__ACCESS_TOKEN", TIBBER_TOKEN)
        config_eos.reset_settings()
        config_eos.merge_settings_from_dict({"pvforecast": {"homeassistant": {"token": HA_TOKEN}}})
        return TestClient(app), config_eos

    def test_reset_and_revert_report_client_errors(
        self, settings: tuple[TestClient, ConfigEOS], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An invalid value of a configuration source is named, and nothing changes."""
        client, config = settings
        response = client.put(f"{CONFIG}/revert", params={"backup_id": "unknown"})
        assert (response.status_code, response.json()["title"]) == (
            404,
            "Configuration backup not found",
        )

        monkeypatch.setenv("AEOZ_PREDICTION__HOURS", "abc")
        response = client.post(f"{CONFIG}/reset")
        assert response.status_code == 400
        assert "prediction.hours" in response.json()["detail"]
        assert config.pvforecast.homeassistant.token == HA_TOKEN

    def test_read_and_save_responses(self, settings: tuple[TestClient, ConfigEOS]) -> None:
        http, config = settings
        for response in (
            http.get(CONFIG),
            http.get(f"{CONFIG}/pvforecast"),
            http.get(f"{CONFIG}/elecprice/tibber"),
            http.put(f"{CONFIG}/ems/interval", json=120),
            http.put(f"{CONFIG}/file"),
        ):
            assert response.status_code == 200
            assert HA_TOKEN not in response.text
            assert TIBBER_TOKEN not in response.text
        assert http.get(f"{CONFIG}/pvforecast/homeassistant/token").json() == MASK
        assert http.get(f"{CONFIG}/elecprice/tibber/access_token").json() == MASK
        assert http.get(f"{CONFIG}/ems/interval").json() == 120
        assert config.pvforecast.homeassistant.token == HA_TOKEN
        assert config.elecprice.tibber.access_token == TIBBER_TOKEN
        assert config.general.config_file_path is not None
        saved = config.general.config_file_path.read_text(encoding="utf-8")
        assert HA_TOKEN in saved
        assert TIBBER_TOKEN not in saved

    def test_export_and_restore_configuration(self, settings: tuple[TestClient, ConfigEOS]) -> None:
        http, config = settings
        config.set_nested_value("general/latitude", 48.2)
        export = http.get(f"{CONFIG}/export")
        assert export.status_code == 200
        assert 'attachment; filename="aeoz_config_' in export.headers["content-disposition"]
        assert TIBBER_TOKEN not in export.text
        document = export.json()
        document["general"]["latitude"] = 47.8
        document["prediction"] = {"hourz": 12}
        restored = http.put(f"{CONFIG}/restore", json=document)
        assert restored.status_code == 200, restored.text
        assert restored.json()["saved"] is True
        assert restored.json()["backup_id"]
        assert "prediction/hourz" in restored.json()["unknown_settings"]
        assert config.general.latitude == 47.8
        assert config.elecprice.tibber.access_token == TIBBER_TOKEN

    def test_restore_with_missing_file_and_failed_save(
        self,
        settings: tuple[TestClient, ConfigEOS],
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        """Keep valid settings active and report both omissions and a failed save."""
        http, config = settings

        def disk_full(self: ConfigEOS) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(ConfigEOS, "to_config_file", disk_full)
        data = {
            "prediction": {"hours": 31},
            "weather": {"weatherimport": {"import_file_path": str(tmp_path / "missing.json")}},
        }
        response = http.put(f"{CONFIG}/restore", json=data)
        assert response.status_code == 200, response.text
        assert response.json()["unusable_settings"] == ["weather/weatherimport/import_file_path"]
        assert response.json()["saved"] is False
        assert config.prediction.hours == 31
        assert response.json()["backup_id"]

    def test_non_finite_update_keeps_previous_value(
        self, settings: tuple[TestClient, ConfigEOS]
    ) -> None:
        """Reject a non-finite value on writes to a field, group or backup."""
        http, config = settings
        power = "pvforecast/planes/0/peakpower"
        config.merge_settings_from_dict({"pvforecast": {"planes": [{"peakpower": 9.9}]}})
        invalid = {"pvforecast": {"planes": [{"peakpower": "inf"}]}}
        for path, data in ((f"/{power}", "inf"), ("", invalid), ("/restore", invalid)):
            response = http.put(f"{CONFIG}{path}", json=data)
            assert response.status_code == 400, response.text
            assert config.get_nested_value(power) == 9.9
            assert http.get(CONFIG).status_code == 200

    def test_restore_rejects_unrelated_json(self, settings: tuple[TestClient, ConfigEOS]) -> None:
        http, config = settings
        document: object
        for document in ({}, {"records": []}, {"general": {"version": "0.4.0"}}):
            assert http.put(f"{CONFIG}/restore", json=document).status_code == 400
            assert config.pvforecast.homeassistant.token == HA_TOKEN

    def test_full_export_requires_environment_switch(
        self, settings: tuple[TestClient, ConfigEOS], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        http, config = settings
        path = f"{CONFIG}/export/secrets"
        monkeypatch.delenv("AEOZ_CONFIG_EXPORT_SECRETS", raising=False)
        assert http.get(path).status_code == 403
        monkeypatch.setenv("AEOZ_CONFIG_EXPORT_SECRETS", "true")
        assert HA_TOKEN in http.get(path).text
        password = "backup password"
        encrypted = http.post(path, json={"password": password})
        assert encrypted.status_code == 200
        assert HA_TOKEN not in encrypted.text
        config.reset_settings()
        response = http.put(f"{CONFIG}/restore", json={**encrypted.json(), "password": password})
        assert response.status_code == 200, response.text
        assert config.pvforecast.homeassistant.token == HA_TOKEN

    @pytest.mark.parametrize("path", ["pvforecast/planes/x", "adapter/mqtt/device_ids/x"])
    def test_invalid_list_index_names_only_the_path(
        self, settings: tuple[TestClient, ConfigEOS], path: str
    ) -> None:
        http, config = settings
        config.merge_settings_from_dict(
            {
                "pvforecast": {"solcast": {"api_key": HA_TOKEN}},
                "adapter": {"mqtt": {"password": HA_TOKEN}},
            }
        )
        response = http.put(f"{CONFIG}/{path}", json="value")
        assert response.status_code == 400
        assert "Invalid list index 'x'" in response.text
        assert HA_TOKEN not in response.text

    def test_reset_and_revert_mask_effective_settings(
        self, settings: tuple[TestClient, ConfigEOS]
    ) -> None:
        http, config = settings
        config_path = config.general.config_file_path
        assert isinstance(config_path, Path)
        config_path.with_suffix(".snapshot.json").write_text(
            '{"pvforecast":{"homeassistant":{"token":"example-restore-credential"}}}',
            encoding="utf-8",
        )
        reset = http.post(f"{CONFIG}/reset")
        assert reset.status_code == 200
        assert reset.json()["elecprice"]["tibber"]["access_token"] == MASK

        revert = http.put(f"{CONFIG}/revert", params={"backup_id": "snapshot.json"})
        assert revert.status_code == 200
        assert revert.json()["pvforecast"]["homeassistant"]["token"] == MASK
        assert config.pvforecast.homeassistant.token == "example-restore-credential"

    def test_masked_updates_preserve_values_and_sources(
        self, settings: tuple[TestClient, ConfigEOS]
    ) -> None:
        http, config = settings
        assert http.put(f"{CONFIG}/pvforecast/homeassistant/token", json=MASK).status_code == 200
        patch = http.get(f"{CONFIG}/elecprice/tibber").json()
        assert http.put(f"{CONFIG}/elecprice/tibber", json=patch).status_code == 200
        exported = http.get(CONFIG).json()
        exported["ems"]["interval"] = 90
        response = http.put(CONFIG, json=exported)
        assert response.status_code == 200
        assert config.pvforecast.homeassistant.token == HA_TOKEN
        assert config.elecprice.tibber.access_token == TIBBER_TOKEN
        assert config.ems.interval == 90
        assert TIBBER_TOKEN not in config.to_config_json()

        # Only the exact placeholder is reserved.
        response = http.put(f"{CONFIG}/elecprice/tibber/access_token", json="new***credential")
        assert response.status_code == 200
        assert response.json()["elecprice"]["tibber"]["access_token"] == MASK
        assert config.elecprice.tibber.access_token == "new***credential"

    def test_validation_error_omits_submitted_credentials(
        self, settings: tuple[TestClient, ConfigEOS]
    ) -> None:
        http, config = settings
        rejected = "example-invalid-credential"
        response = http.put(f"{CONFIG}/elecprice/tibber/access_token", json=[rejected])
        assert response.status_code == 400
        assert rejected not in response.text
        assert config.elecprice.tibber.access_token == TIBBER_TOKEN


TOKEN_ENV = "AEOZ_ELECPRICE__TIBBER__ACCESS_TOKEN"


@pytest.fixture
def log() -> Iterator[list[str]]:
    """Messages logged during the test."""
    messages: list[str] = []
    handler = logger.add(lambda message: messages.append(str(message)), level="DEBUG")
    yield messages
    logger.remove(handler)


@pytest.fixture
def environment(tmp_path: Path) -> Iterator[None]:
    """Restore the environment after the test; secrets and options are in tmp_path."""
    # Patched in this module only: in an add-on, the configuration would be in /data.
    addon = patch.multiple(
        configsecrets,
        ADDON_OPTIONS_FILE=tmp_path / "options.json",
        is_home_assistant_addon=lambda: True,
    )
    with patch.dict(os.environ, {"AEOZ_SECRETS_DIR": str(tmp_path)}), addon:
        os.environ.pop(TOKEN_ENV, None)
        yield


def write_secret_file(directory: Path, value: str) -> None:
    (directory / TOKEN_ENV).write_text(f"{value}\n", encoding="utf-8")


def write_addon_option(directory: Path, value: str) -> None:
    options = {"env": [{"name": TOKEN_ENV, "value": value}]}
    (directory / "options.json").write_text(json.dumps(options), encoding="utf-8")


@pytest.mark.parametrize(
    "write, load",
    [(write_secret_file, load_secret_files), (write_addon_option, load_addon_options)],
)
@pytest.mark.usefixtures("environment")
def test_token_is_used_but_not_saved(
    write: Callable[[Path, str], None],
    load: Callable[[], list[str]],
    tmp_path: Path,
    config_eos: ConfigEOS,
    monkeypatch: pytest.MonkeyPatch,
    log: list[str],
) -> None:
    """The token overrides the environment and the file, which keeps its own value."""
    monkeypatch.setattr(ConfigEOS, "_init_config_eos", {"with_file_settings": True})
    config_eos.merge_settings_from_dict({"elecprice": {"tibber": {"access_token": "of-file"}}})
    config_eos.to_config_file()
    os.environ[TOKEN_ENV.lower()] = "of-image"
    write(tmp_path, "new-token")

    load()
    config_eos.reset_settings()
    config_eos.to_config_file()
    config_eos.log_overridden_file_secrets()

    assert config_eos.elecprice.tibber.access_token == "new-token"
    # No other spelling is left that could compete with it
    assert [name for name in os.environ if name.upper() == TOKEN_ENV] == [TOKEN_ENV]
    path = config_eos.general.config_file_path
    assert path is not None
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["elecprice"]["tibber"]["access_token"] == "of-file"
    text = "".join(log)
    assert "still holds a value for the secret 'elecprice/tibber/access_token'" in text
    assert "new-token" not in text and "of-file" not in text


@pytest.mark.parametrize(
    "path",
    [
        "adapter/mqtt/password",
        "elecprice/tibber/access_token",
        "load/vrm/token",
        "pvforecast/pvnode/api_key",
        "pvforecast/solcast/api_key",
        "pvforecast/vrm/token",
    ],
)
@pytest.mark.usefixtures("environment")
def test_empty_value_removes_the_secret_from_the_file(
    path: str, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch, log: list[str]
) -> None:
    """What the warning tells the user to do works for each secret, also a required one."""
    monkeypatch.setattr(ConfigEOS, "_init_config_eos", {"with_file_settings": True})
    config_eos.set_nested_value(path, "of-file")
    config_eos.to_config_file()
    os.environ["AEOZ_" + path.replace("/", "__").upper()] = "new-token"

    config_eos.set_nested_value(path, "")
    config_eos.to_config_file()
    config_eos.reset_settings()
    config_eos.log_overridden_file_secrets()

    config_file = config_eos.general.config_file_path
    assert config_file is not None and "of-file" not in config_file.read_text(encoding="utf-8")
    assert config_eos.get_nested_value(path) == "new-token"
    assert "still holds" not in "".join(log)


@pytest.mark.usefixtures("environment")
def test_unknown_setting_is_reported(config_eos: ConfigEOS, log: list[str]) -> None:
    names = [TOKEN_ENV, TOKEN_ENV.replace("TIBBER", "TIBBR"), "AEOZ_DEVICES__BATTERIES__B1__NAME"]
    names.append("AEOZ_SERVER__AEOZDASH_SESSKEY")

    config_eos.log_unknown_environment(names)

    warnings = [message for message in log if "is not a current setting" in message]
    assert len(warnings) == 1 and "TIBBR" in warnings[0]


@pytest.mark.usefixtures("environment")
class TestLoadSecretFiles:
    """Tests for `load_secret_files`."""

    def test_unusable_files_are_ignored(self, tmp_path: Path, log: list[str]) -> None:
        (tmp_path / "AEOZ_DATA_DIR").write_text("/elsewhere", encoding="utf-8")
        (tmp_path / "AEOZ_A__EMPTY").write_text("\n", encoding="utf-8")
        (tmp_path / "AEOZ_A__BINARY").write_bytes(b"\xff\x00")
        (tmp_path / "AEOZ_A__NUL").write_bytes(b"a\x00b")
        (tmp_path / "AEOZ_A__FOLDER").mkdir()

        assert load_secret_files() == []

        assert not [name for name in os.environ if name.startswith("AEOZ_A__")]
        assert os.environ.get("AEOZ_DATA_DIR") != "/elsewhere"
        assert sum("AEOZ_A__" in message for message in log) == 4

    @pytest.mark.parametrize("content", [b"\xef\xbb\xbftoken", b"token \r\n \r\n", b"\ntoken"])
    def test_value_without_byte_order_mark_and_spaces(self, content: bytes, tmp_path: Path) -> None:
        (tmp_path / TOKEN_ENV).write_bytes(content)

        load_secret_files()

        assert os.environ[TOKEN_ENV] == "token"

    @pytest.mark.parametrize(
        "name, content",
        [
            (TOKEN_ENV, "geheim\n# Tibber"),
            ("AEOZ_ELECPRICE__TIBBER", json.dumps({"access_token": "geheim\n"})),
            ("AEOZ_A__B", json.dumps([{"c": {"password": "geheim\n# note"}}])),
        ],
    )
    def test_secret_with_several_lines_is_ignored(
        self, name: str, content: str, tmp_path: Path, log: list[str]
    ) -> None:
        """An HTTP header with a line break raises an error that names the value."""
        (tmp_path / name).write_text(content, encoding="utf-8")

        assert load_secret_files() == []

        assert "ERROR" in "".join(log) and "geheim" not in "".join(log)

    def test_setting_with_several_lines_is_used(self, tmp_path: Path) -> None:
        """Only a secret has to be one line, not e.g. the JSON of a group."""
        content = '{\n  "access_token": "token"\n}'
        (tmp_path / "AEOZ_ELECPRICE__TIBBER").write_text(content, encoding="utf-8")

        assert load_secret_files() == ["AEOZ_ELECPRICE__TIBBER"]

        assert os.environ["AEOZ_ELECPRICE__TIBBER"] == content

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="No named pipes")
    def test_named_pipe_is_not_read(self, tmp_path: Path) -> None:
        """Reading it would block the start."""
        os.mkfifo(tmp_path / TOKEN_ENV)

        with patch.object(Path, "read_text", side_effect=AssertionError):
            assert load_secret_files() == []

    def test_unreadable_file_is_reported_at_the_first_start(
        self, tmp_path: Path, log: list[str]
    ) -> None:
        """Another value from the environment is in use then."""
        write_secret_file(tmp_path, "token")
        os.environ[TOKEN_ENV] = "of-image"
        with patch.object(Path, "read_text", side_effect=PermissionError):
            load_secret_files()

        assert "ERROR" in "".join(log)

    @pytest.mark.parametrize("method", ["stat", "read_text"])
    def test_restart_as_another_user_inherits_the_value(
        self, method: str, tmp_path: Path, log: list[str]
    ) -> None:
        """Without the permission for the directory, a file can not even be examined."""
        write_secret_file(tmp_path, "token")
        load_secret_files()
        log.clear()

        with patch.object(Path, method, side_effect=PermissionError):
            assert load_secret_files() == []
            assert load_secret_files() == []  # A second restart

        assert os.environ[TOKEN_ENV] == "token"
        assert "is not read again" in "".join(log) and "ERROR" not in "".join(log)

    def test_missing_directory_is_reported(self, tmp_path: Path, log: list[str]) -> None:
        """Not after a restart: the new process inherits the values."""
        directory = tmp_path / "secrets"
        os.environ["AEOZ_SECRETS_DIR"] = str(directory)

        load_secret_files()
        assert "cannot be read" in "".join(log)

        directory.mkdir()
        load_secret_files()
        directory.rmdir()
        log.clear()
        load_secret_files()
        assert "ERROR" not in "".join(log)


@pytest.mark.usefixtures("environment")
class TestLoadAddonOptions:
    """Tests for `load_addon_options`."""

    @pytest.mark.parametrize(
        "content",
        [
            '{"env": [{"name": "AEOZ_DATA_DIR", "value": "geheim"}]}',
            '{"env": [{"name": "geheim", "value": ""}]}',
            '{"env": ["geheim"]}',
            '{"env": "geheim',
        ],
    )
    def test_invalid_options_are_reported_without_values(
        self, content: str, tmp_path: Path, log: list[str]
    ) -> None:
        (tmp_path / "options.json").write_text(content, encoding="utf-8")
        before = dict(os.environ)

        load_addon_options()

        assert dict(os.environ) == before
        assert "ERROR" in "".join(log) and "geheim" not in "".join(log)

    @pytest.mark.parametrize("value, used", [(" token\n", "token"), ("geheim\n# note", None)])
    def test_value_is_checked_like_a_file(
        self, value: str, used: str | None, tmp_path: Path, log: list[str]
    ) -> None:
        write_addon_option(tmp_path, value)

        load_addon_options()

        assert os.environ.get(TOKEN_ENV) == used
        assert "geheim" not in "".join(log)

    def test_only_in_the_addon(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        write_addon_option(tmp_path, "provided")
        monkeypatch.setattr(configsecrets, "is_home_assistant_addon", lambda: False)

        load_addon_options()

        assert TOKEN_ENV not in os.environ


@pytest.mark.usefixtures("environment")
def test_run_eos_sets_the_environment_before_the_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The add-on option overrides the secret file. The names are checked afterwards."""
    write_secret_file(tmp_path, "of-file")
    write_addon_option(tmp_path, "of-option")
    seen: list[str | None] = []
    config = Mock()
    config.log_unknown_environment.side_effect = InterruptedError

    def get_config(init: bool) -> Mock:
        seen.append(os.environ.get(TOKEN_ENV))
        return config

    monkeypatch.setattr(eos, "logging_until_configured", lambda: None)
    monkeypatch.setattr(eos, "get_config", get_config)
    monkeypatch.setattr(eos, "setup_eos_config", lambda config_eos: None)
    with pytest.raises(InterruptedError):
        eos.run_eos()

    assert seen == ["of-option"]
    config.log_overridden_file_secrets.assert_called_once_with()
    config.log_unknown_environment.assert_called_once_with([TOKEN_ENV, TOKEN_ENV])
