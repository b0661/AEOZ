"""Settings of OHMRAKEL42 and the shared settings it uses: defaults, validation, scope labels."""

from typing import Any

import pytest
from loguru import logger

from aeoz.config.config import ConfigEOS
from aeoz.config.configabc import ConfigScope
from aeoz.core.pydantic import ValidationError
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.devices.settings.gridsettings import GridConnectionSettings
from aeoz.devices.settings.heatsourcesettings import HeatSourceSettings
from aeoz.devices.settings.homeappliancesettings import (
    HomeApplianceCommonSettings,
)
from aeoz.devices.settings.invertersettings import InverterCommonSettings
from aeoz.optimization.ohmrakel42.ohmrakel42searchspace import SearchSettings
from aeoz.optimization.ohmrakel42.ohmrakel42settings import (
    Ohmrakel42SearchSettings,
    Ohmrakel42Settings,
    SearchEffort,
    TerminalValueMode,
)
from aeoz.optimization.optimization import OptimizationCommonSettings


def scope(model: Any, field: str) -> list[str]:
    """Return the ``x-scope`` labels of a settings field."""
    extra = model.model_fields[field].json_schema_extra
    assert isinstance(extra, dict)
    return list(extra["x-scope"])


class TestHeatSourceSettings:
    """Penalties of a heat source and its retired fields."""

    def test_the_penalties_have_defaults_and_must_not_be_negative(self) -> None:
        source = HeatSourceSettings(device_id="hp", max_electric_power_w=3000)
        assert source.comfort_penalty_eur_per_kh == 100.0
        assert source.protection_penalty_eur_per_kh == 1000.0
        custom = HeatSourceSettings(
            device_id="hp",
            max_electric_power_w=3000,
            comfort_penalty_eur_per_kh=50.0,
        )
        assert custom.comfort_penalty_eur_per_kh == 50.0
        with pytest.raises(ValidationError):
            HeatSourceSettings(
                device_id="hp", max_electric_power_w=3000, comfort_penalty_eur_per_kh=-1
            )

    def test_the_retired_fields_are_dropped_on_load(self) -> None:
        """A configuration with the retired staged-model fields loads without them."""
        old = {
            "device_id": "hp",
            "max_electric_power_w": 3000,
            "stages": 7,
            "min_run_seconds": 600,
            "min_pause_seconds": 300,
            "comfort_penalty_eur_per_kh": 50.0,
        }
        loaded = HeatSourceSettings.model_validate(old)
        expected = HeatSourceSettings(
            device_id="hp", max_electric_power_w=3000, comfort_penalty_eur_per_kh=50.0
        )
        assert loaded.model_dump() == expected.model_dump()
        for name in ("stages", "min_run_seconds", "min_pause_seconds"):
            assert name not in HeatSourceSettings.model_fields
            assert name not in loaded.model_dump()
        with pytest.raises(ValidationError):  # other unknown fields stay an error
            HeatSourceSettings.model_validate({**old, "unknown_field": 1})


class TestOhmrakel42SearchSettings:
    """Effort limits of the device by device search."""

    def test_defaults_and_validation(self) -> None:
        default = Ohmrakel42SearchSettings()
        assert default.time_budget_seconds is None and default.effort == SearchEffort.NORMAL
        assert Ohmrakel42Settings().search.model_dump() == default.model_dump()
        high = Ohmrakel42SearchSettings(time_budget_seconds=30, effort=SearchEffort.HIGH)
        assert high.effort == SearchEffort.HIGH
        for invalid in ({"time_budget_seconds": 0}, {"effort": "EXTREME"}):
            with pytest.raises(ValidationError):
                Ohmrakel42SearchSettings(**invalid)


class TestOhmrakel42Settings:
    """``optimization.ohmrakel42``: defaults of the snapshot, loading from a configuration."""

    def test_the_defaults_are_those_of_the_snapshot(self) -> None:
        settings = Ohmrakel42Settings()
        assert (settings.interval_sec, settings.horizon_hours) == (3600, 24)
        assert (settings.tail_horizon_hours, settings.measurement_max_age_seconds) == (48, 300)
        assert settings.terminal_value_mode == TerminalValueMode.AUTO
        assert settings.terminal_value_euro_per_kwh == 0.0
        assert settings.terminal_value_window_hours == 24
        assert settings.penalties == {
            "ev_soc_miss": 10,
            "ac_charge_break_even": 1.0,
            "battery_full_charge_miss": 10,
            "battery_reserve_miss": 10,
        }
        assert Ohmrakel42Settings(interval_sec=900, horizon_hours=24).horizon == 96
        assert OptimizationCommonSettings().ohmrakel42.model_dump() == settings.model_dump()
        # GENETIC stays the default algorithm.
        assert OptimizationCommonSettings().algorithm == "GENETIC"

    def test_the_settings_load_from_a_configuration(self, config_eos: ConfigEOS) -> None:
        config_eos.merge_settings_from_dict(
            {
                "optimization": {
                    "algorithm": "OHMRAKEL42",
                    "ohmrakel42": {
                        "interval_sec": 900,
                        "search": {"time_budget_seconds": 12.5, "effort": "LOW"},
                    },
                },
                "devices": {
                    "batteries": {
                        "bat1": {
                            "profile_adjustment": {"nominal_capacity_wh": 8000},
                            "discharge_rates": [0.5, 1.0],
                            "pv_charge_switchable": True,
                        }
                    },
                },
            }
        )
        settings = config_eos.optimization.ohmrakel42
        assert config_eos.optimization.algorithm == "OHMRAKEL42"
        assert settings.interval_sec == 900
        assert settings.search.time_budget_seconds == 12.5
        assert settings.search.effort == SearchEffort.LOW
        assert config_eos.devices.batteries is not None
        assert config_eos.devices.batteries["bat1"].discharge_rates == [0.5, 1.0]
        # The search settings of the algorithm can hold the levels of the battery.
        levels = SearchSettings(
            battery_discharge_levels=((0.5, 1.0),), battery_pv_switchable=(True,)
        )
        assert levels.discharge_levels_of(0) == (0.5, 1.0)
        assert levels.discharge_levels_of(1) == SearchSettings().discharge_levels
        assert levels.pv_switchable_of(0)
        assert levels.pv_switchable_of(1) == SearchSettings().pv_charge_switchable
        with pytest.raises(ValueError, match="battery_discharge_levels"):
            SearchSettings(battery_discharge_levels=((0.0, 1.0),))


class TestPenalties:
    """The prices of the objective are checked before a run uses them."""

    @pytest.mark.parametrize(
        "price", [-10, float("nan"), float("inf"), "-1", "abc", pytest.param(10**400, id="huge")]
    )
    def test_an_invalid_price_is_rejected(self, price: Any) -> None:
        with pytest.raises(ValidationError, match="penalties.ev_soc_miss"):
            Ohmrakel42Settings(penalties={"ev_soc_miss": price})

    def test_a_number_as_text_is_converted(self) -> None:
        settings = Ohmrakel42Settings(penalties={"ev_soc_miss": "7.5", "ac_charge_break_even": 0})
        assert settings.penalties == {"ev_soc_miss": 7.5, "ac_charge_break_even": 0}

    def test_an_unknown_name_is_kept_without_a_log(self) -> None:
        """The preparation of a run reports it, see test_ohmrakel42ems.py."""
        messages: list[str] = []
        handler = logger.add(messages.append, level="WARNING", format="{message}")
        penalties: dict[str, float | int | str] = {"ev_soc_mis": 5}
        assert Ohmrakel42Settings(penalties=penalties).penalties == penalties
        logger.remove(handler)
        assert messages == []


class TestConfigScope:
    """The settings OHMRAKEL42 reads carry its scope label (D9: added, nothing removed)."""

    @pytest.mark.parametrize(
        ("model", "field"),
        [
            (BatteriesCommonSettings, "discharge_rates"),
            (BatteriesCommonSettings, "pv_charge_switchable"),
            (BatteriesCommonSettings, "adapter_supports_discharge_limit"),
            (GridConnectionSettings, "import_limit_w"),
            (GridConnectionSettings, "export_limit_w"),
            (GridConnectionSettings, "import_limit_penalty_eur_per_kwh"),
            (HeatSourceSettings, "comfort_penalty_eur_per_kh"),
            (HeatSourceSettings, "protection_penalty_eur_per_kh"),
            (Ohmrakel42SearchSettings, "time_budget_seconds"),
            (Ohmrakel42SearchSettings, "effort"),
            (Ohmrakel42Settings, "interval_sec"),
            (Ohmrakel42Settings, "search"),
            # Fields the other optimizers use are used by this one, too.
            (HomeApplianceCommonSettings, "consumption_wh"),
            (HomeApplianceCommonSettings, "cycle_time_windows"),
            (HomeApplianceCommonSettings, "deadline_datetime"),
            (BatteriesCommonSettings, "min_soc_deadline_datetime"),
            (BatteriesCommonSettings, "full_charge_soc_percentage"),
            (InverterCommonSettings, "inverter_profile"),
            (InverterCommonSettings, "dc_to_ac_efficiency_reference_load_fraction"),
        ],
    )
    def test_the_field_names_ohmrakel42(self, model: Any, field: str) -> None:
        assert str(ConfigScope.OHMRAKEL42) in scope(model, field), (model.__name__, field)

    @pytest.mark.parametrize(
        ("model", "field", "label"),
        [
            (HomeApplianceCommonSettings, "consumption_wh", ConfigScope.GENETIC0),
            (BatteriesCommonSettings, "min_soc_deadline_datetime", ConfigScope.GENETIC),
            (InverterCommonSettings, "inverter_profile", ConfigScope.GENETIC),
        ],
    )
    def test_the_labels_of_the_other_optimizers_stay(
        self, model: Any, field: str, label: ConfigScope
    ) -> None:
        assert str(label) in scope(model, field), (model.__name__, field)
