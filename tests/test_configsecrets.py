"""Configuration response redaction and safe write-back through the in-process API."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeoz.applications.aeoz.main import app
from aeoz.config.config import ConfigEOS
from aeoz.config.configencrypt import decrypt_config, encrypt_config, is_encrypted
from aeoz.config.configsecrets import (
    MASK,
    is_masked,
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
