"""Warnings about environment variables that the configuration no longer reads."""

import pytest

from aeoz.config.config import ConfigEOS, SettingsEOS
from aeoz.config.configenvironment import (
    environment_variable,
    is_settings_path,
    outdated_environment_variables,
)


def test_environment_variable_of_a_setting() -> None:
    assert environment_variable("server/aeoz/port") == "AEOZ_SERVER__AEOZ__PORT"


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("server/aeoz/port", True),
        ("devices/batteries/bat1/capacity_wh", True),  # key of a dictionary setting
        ("server/port", False),
        ("eosdash/plan", False),
    ],
)
def test_settings_path(path: str, expected: bool) -> None:
    assert is_settings_path(SettingsEOS, path) is expected


class TestOutdatedEnvironmentVariables:
    """Variables of moved or removed settings and of renamed prefixes are named."""

    def test_current_variables_are_not_named(self) -> None:
        environ = {"AEOZ_SERVER__AEOZ__PORT": "8613", "AEOZ_DIR": "/data", "PATH": "/bin"}
        assert outdated_environment_variables(environ, SettingsEOS) == []

    def test_moved_setting_names_its_new_variable(self) -> None:
        messages = outdated_environment_variables(
            {"AEOZ_SERVER__PORT": "8613", "AEOZ_SERVER__EOSDASH_PORT": "8614"}, SettingsEOS
        )
        assert messages == [
            "Environment variable 'AEOZ_SERVER__EOSDASH_PORT' is ignored: its setting moved, use "
            "'AEOZ_SERVER__AEOZDASH__PORT' instead.",
            "Environment variable 'AEOZ_SERVER__PORT' is ignored: its setting moved, use "
            "'AEOZ_SERVER__AEOZ__PORT' instead.",
        ]

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("AEOZ_SERVER__AEOZ__STARTUP_EOSDASH", "AEOZ_SERVER__AEOZ__STARTUP_AEOZDASH"),
            (
                "AEOZ_SERVER__AEOZ__EOSDASH_SUPERVISE_INTERVAL_SEC",
                "AEOZ_SERVER__AEOZ__AEOZDASH_SUPERVISE_INTERVAL_SEC",
            ),
        ],
    )
    def test_renamed_setting_of_the_aeoz_application(self, old: str, new: str) -> None:
        messages = outdated_environment_variables({old: "1"}, SettingsEOS)
        assert messages == [
            f"Environment variable '{old}' is ignored: its setting moved, use '{new}' instead."
        ]

    @pytest.mark.parametrize(
        "variable",
        [
            "AEOZ_EOSDASH__PLAN__PLAN_TABLE_OPEN",
            "AEOZ_APPLICATIONS__AEOZDASH__PLAN__PLAN_TABLE_OPEN",
        ],
    )
    def test_variable_of_the_plan_page_settings(self, variable: str) -> None:
        """AEOZdash keeps its plan page settings itself (ADR 0022): no variable sets them."""
        messages = outdated_environment_variables({variable: "true"}, SettingsEOS)
        assert messages == [
            f"Environment variable '{variable}' is ignored: its setting was removed."
        ]

    def test_removed_setting(self) -> None:
        messages = outdated_environment_variables({"AEOZ_ELECPRICE__VAT_RATE": "1.19"}, SettingsEOS)
        assert messages == [
            "Environment variable 'AEOZ_ELECPRICE__VAT_RATE' is ignored: its setting was removed."
        ]

    def test_removed_self_consumption_interpolator(self) -> None:
        messages = outdated_environment_variables(
            {"AEOZ_OPTIMIZATION__SELF_CONSUMPTION_INTERPOLATOR": "numpy"}, SettingsEOS
        )
        assert messages == [
            "Environment variable 'AEOZ_OPTIMIZATION__SELF_CONSUMPTION_INTERPOLATOR' is ignored: "
            "its setting was removed."
        ]

    def test_renamed_prefix(self) -> None:
        messages = outdated_environment_variables({"EOS_DIR": "/data"}, SettingsEOS)
        assert messages == [
            "Environment variable 'EOS_DIR' is ignored: the prefix 'EOS_' was renamed, use "
            "'AEOZ_DIR' instead."
        ]

    def test_names_are_case_insensitive(self) -> None:
        messages = outdated_environment_variables({"aeoz_server__port": "8613"}, SettingsEOS)
        assert len(messages) == 1
        assert "'aeoz_server__port'" in messages[0]


class TestStartupWarning:
    """The configuration warns about such variables at setup, once while they stay the same."""

    def test_warning_at_setup(self, config_eos: ConfigEOS, monkeypatch, caplog) -> None:
        expected = (
            "Environment variable 'AEOZ_SERVER__PORT' is ignored: its setting moved, use "
            "'AEOZ_SERVER__AEOZ__PORT' instead."
        )
        monkeypatch.setenv("AEOZ_SERVER__PORT", "8613")
        caplog.clear()

        config_eos.reset_settings()
        warnings = [r.message for r in caplog.records if "AEOZ_SERVER__PORT" in r.message]
        config_eos.reset_settings()

        assert warnings and set(warnings) == {expected}
        # Not again while the variables stay the same.
        assert [r.message for r in caplog.records if "AEOZ_SERVER__PORT" in r.message] == warnings
        assert config_eos.server.aeoz.port == 8603
