"""Limits of the grid connection point (devices.grid_connection)."""

import pytest

from aeoz.core.pydantic import ValidationError
from aeoz.devices.settings.gridsettings import GridConnectionSettings


class TestGridConnectionSettings:
    """Import and export limits and the price of exceeding the import limit."""

    def test_defaults_mean_no_limits(self) -> None:
        settings = GridConnectionSettings()
        assert settings.import_limit_w is None
        assert settings.export_limit_w is None
        assert settings.import_limit_penalty_eur_per_kwh == 10.0

    def test_limits_are_accepted(self) -> None:
        settings = GridConnectionSettings(import_limit_w=11000, export_limit_w=7000)
        assert (settings.import_limit_w, settings.export_limit_w) == (11000, 7000)

    @pytest.mark.parametrize(
        "field, value",
        [
            ("import_limit_w", 0),
            ("import_limit_w", -1),
            ("export_limit_w", 0),
            ("export_limit_w", float("inf")),
            ("import_limit_penalty_eur_per_kwh", -0.1),
        ],
    )
    def test_invalid_values_are_rejected(self, field: str, value: float) -> None:
        with pytest.raises(ValidationError):
            GridConnectionSettings(**{field: value})

    def test_the_configuration_holds_the_grid_connection(self, config_eos) -> None:
        config_eos.merge_settings_from_dict(
            {"devices": {"grid_connection": {"import_limit_w": 9000}}}
        )
        assert config_eos.devices.grid_connection.import_limit_w == 9000
