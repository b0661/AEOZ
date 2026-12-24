"""Heat pump performance maps, presets and electricity accounting (shared device configuration)."""

import pytest

from aeoz.devices.heatpump import (
    HeatPumpElectricalSettings,
    WaterHeatingCurve,
    calculate_dew_point,
    evaluate_heat_pump,
    evaluate_heat_pump_electricity,
    evaluate_water_heating_curve,
    get_heat_pump_preset,
    infer_thermal_power_from_electric,
    list_heat_pump_presets,
)
from aeoz.prediction.weatherabc import WeatherDataRecord
from aeoz.utils.datetimeutil import to_datetime

PRESET = "aira_8"
DELIVERY_C = 35.0


def weather(outdoor_c: float | None, humidity: float | None = 80.0) -> WeatherDataRecord:
    return WeatherDataRecord(
        date_time=to_datetime("2026-01-10T12:00:00Z", in_timezone="UTC"),
        weather_temp_air=outdoor_c,
        weather_relative_humidity=humidity,
    )


NO_EXTRAS = HeatPumpElectricalSettings(
    standby_power_w=0.0, running_auxiliary_power_w=0.0, startup_energy_wh=0.0
)


class TestHeatPumpPresets:
    """The packaged preset catalogue."""

    def test_presets_are_listed_and_loaded(self) -> None:
        presets = list_heat_pump_presets()
        assert PRESET in presets
        assert get_heat_pump_preset(PRESET).heat_pump_type == "air_to_water"

    def test_an_unknown_preset_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="Unknown heat-pump preset"):
            get_heat_pump_preset("no-such-heat-pump")


class TestCalculateDewPoint:
    """Magnus approximation of the dew point."""

    def test_known_values(self) -> None:
        assert calculate_dew_point(20.0, 50.0) == pytest.approx(9.26, abs=0.01)
        assert calculate_dew_point(10.0, 100.0) == pytest.approx(10.0, abs=1e-9)

    @pytest.mark.parametrize("humidity", [0.0, -5.0, 100.1])
    def test_humidity_outside_the_range_is_rejected(self, humidity: float) -> None:
        with pytest.raises(ValueError, match="Magnus"):
            calculate_dew_point(20.0, humidity)


class TestEvaluateHeatPump:
    """Rating of a preset at an outdoor and delivery temperature."""

    def test_a_preset_is_rated_with_a_plausible_cop(self) -> None:
        performance = evaluate_heat_pump(
            get_heat_pump_preset(PRESET), weather(2.0), DELIVERY_C, thermal_load_w=4000.0
        )
        assert performance.supported
        assert 1.0 < performance.cop < 8.0
        assert performance.max_thermal_power_w > 0

    def test_colder_air_gives_no_better_cop(self) -> None:
        profile = get_heat_pump_preset(PRESET)
        cold = evaluate_heat_pump(profile, weather(-7.0), DELIVERY_C, thermal_load_w=4000.0)
        mild = evaluate_heat_pump(profile, weather(7.0), DELIVERY_C, thermal_load_w=4000.0)
        assert cold.cop <= mild.cop

    def test_the_outdoor_temperature_is_required(self) -> None:
        with pytest.raises(ValueError):
            evaluate_heat_pump(get_heat_pump_preset(PRESET), weather(None), DELIVERY_C)


class TestEvaluateHeatPumpElectricity:
    """Electricity of an interval from the delivered heat and the declared extras."""

    def performance(self):
        return evaluate_heat_pump(
            get_heat_pump_preset(PRESET), weather(2.0), DELIVERY_C, thermal_load_w=4000.0
        )

    def test_base_energy_is_heat_over_cop(self) -> None:
        performance = self.performance()
        breakdown = evaluate_heat_pump_electricity(
            performance, 3600.0, 3600.0, True, True, NO_EXTRAS
        )
        assert breakdown.base_energy_wh == pytest.approx(3600.0 / performance.cop)
        assert breakdown.total_energy_wh == pytest.approx(breakdown.base_energy_wh)
        assert not breakdown.started

    def test_a_start_adds_the_startup_energy(self) -> None:
        settings = HeatPumpElectricalSettings(
            standby_power_w=0.0,
            running_auxiliary_power_w=0.0,
            startup_energy_wh=50.0,
            extras_are_outside_cop=True,
        )
        breakdown = evaluate_heat_pump_electricity(
            self.performance(), 3600.0, 3600.0, True, False, settings
        )
        assert breakdown.started and breakdown.startup_energy_wh == pytest.approx(50.0)

    def test_heat_while_off_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="OFF heat pump"):
            evaluate_heat_pump_electricity(
                self.performance(), 100.0, 900.0, False, False, NO_EXTRAS
            )


class TestInferThermalPowerFromElectric:
    """Heat inferred from an electrical snapshot."""

    def test_heat_follows_the_cop_without_extras(self) -> None:
        profile = get_heat_pump_preset(PRESET)
        performance = evaluate_heat_pump(profile, weather(2.0), DELIVERY_C, thermal_load_w=4000.0)
        estimate = infer_thermal_power_from_electric(
            profile, weather(2.0), DELIVERY_C, 1000.0, NO_EXTRAS
        )
        assert estimate.estimated
        assert estimate.thermal_power_w == pytest.approx(1000.0 * performance.cop, rel=1e-6)

    def test_negative_electric_power_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="nonnegative"):
            infer_thermal_power_from_electric(
                get_heat_pump_preset(PRESET), weather(2.0), DELIVERY_C, -1.0, NO_EXTRAS
            )


class TestEvaluateWaterHeatingCurve:
    """Linear water flow curve between design and heating limit."""

    CURVE = WaterHeatingCurve(
        design_outdoor_temperature_c=-12.0,
        heating_limit_outdoor_temperature_c=16.0,
        min_flow_temperature_c=25.0,
        max_flow_temperature_c=45.0,
        reference_room_temperature_c=20.0,
        room_target_correction_gain=1.0,
    )

    def test_the_curve_ends_meet_the_flow_limits(self) -> None:
        assert evaluate_water_heating_curve(
            self.CURVE, weather(-12.0), 20.0
        ).flow_temperature_c == (pytest.approx(45.0))
        result = evaluate_water_heating_curve(self.CURVE, weather(16.0), 20.0)
        assert result.flow_temperature_c == pytest.approx(25.0)
        assert not result.heating_requested

    def test_a_flow_outside_the_limits_is_clamped_and_flagged(self) -> None:
        result = evaluate_water_heating_curve(self.CURVE, weather(-20.0), 22.0)
        assert result.flow_temperature_c == 45.0
        assert result.unbounded_flow_temperature_c > 45.0
        assert "flow_temperature_clamped_to_configured_bounds" in result.quality_flags
