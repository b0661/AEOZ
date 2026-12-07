import pytest

from aeoz.core.coreabc import get_prediction
from aeoz.core.pydantic import ValidationError
from aeoz.prediction.elecfeefixed import ElecFeeFixed
from aeoz.prediction.elecfeeimport import ElecFeeImport
from aeoz.prediction.elecpriceakkudoktor import ElecPriceAkkudoktor
from aeoz.prediction.elecpriceenergycharts import ElecPriceEnergyCharts
from aeoz.prediction.elecpricefixed import ElecPriceFixed
from aeoz.prediction.elecpriceimport import ElecPriceImport
from aeoz.prediction.elecpriceresidualload import ElecPriceResidualLoad
from aeoz.prediction.elecpricesmard import ElecPriceSMARD
from aeoz.prediction.elecpricetibber import ElecPriceTibber
from aeoz.prediction.feedintariffakkudoktor import FeedInTariffAkkudoktor
from aeoz.prediction.feedintariffdvhubonline import FeedInTariffDvhubOnline
from aeoz.prediction.feedintariffenergycharts import FeedInTariffEnergyCharts
from aeoz.prediction.feedintarifffixed import FeedInTariffFixed
from aeoz.prediction.feedintariffimport import FeedInTariffImport
from aeoz.prediction.feedintariffsmard import FeedInTariffSMARD
from aeoz.prediction.feedintarifftibber import FeedInTariffTibber
from aeoz.prediction.loadakkudoktor import (
    LoadAkkudoktor,
    LoadAkkudoktorAdjusted,
)
from aeoz.prediction.loadimport import LoadImport
from aeoz.prediction.loadvrm import LoadVrm
from aeoz.prediction.prediction import (
    Prediction,
    PredictionCommonSettings,
)
from aeoz.prediction.presence import PresenceHistory
from aeoz.prediction.pvakkuadapt import (
    PVForecastAdaptiveAkkudoktor,
)
from aeoz.prediction.pvforecastakkudoktor import PVForecastAkkudoktor
from aeoz.prediction.pvforecastforecastsolar import PVForecastForecastSolar
from aeoz.prediction.pvforecasthomeassistant import PVForecastHomeAssistant
from aeoz.prediction.pvforecastimport import PVForecastImport
from aeoz.prediction.pvforecastpvlib import PVForecastPVLib
from aeoz.prediction.pvforecastpvnode import PVForecastPVNode
from aeoz.prediction.pvforecastsolcast import PVForecastSolcast
from aeoz.prediction.pvforecastvrm import PVForecastVrm
from aeoz.prediction.weatherbrightsky import WeatherBrightSky
from aeoz.prediction.weatherclearoutside import WeatherClearOutside
from aeoz.prediction.weatherimport import WeatherImport
from aeoz.prediction.weatheropenmeteo import WeatherOpenMeteo


@pytest.fixture
def prediction():
    """All EOS predictions."""
    return get_prediction()


@pytest.fixture
def forecast_providers():
    """Fixture for singleton forecast provider instances."""
    return [
        WeatherBrightSky(),
        WeatherClearOutside(),
        WeatherImport(),
        WeatherOpenMeteo(),
        ElecFeeFixed(),
        ElecFeeImport(),
        ElecPriceAkkudoktor(),
        ElecPriceEnergyCharts(),
        ElecPriceFixed(),
        ElecPriceImport(),
        ElecPriceResidualLoad(),
        ElecPriceSMARD(),
        ElecPriceTibber(),
        FeedInTariffAkkudoktor(),
        FeedInTariffDvhubOnline(),
        FeedInTariffEnergyCharts(),
        FeedInTariffFixed(),
        FeedInTariffImport(),
        FeedInTariffSMARD(),
        FeedInTariffTibber(),
        LoadAkkudoktor(),
        LoadAkkudoktorAdjusted(),
        LoadImport(),
        LoadVrm(),
        PVForecastAkkudoktor(),
        PVForecastAdaptiveAkkudoktor(),
        PVForecastForecastSolar(),
        PVForecastHomeAssistant(),
        PVForecastImport(),
        PVForecastPVLib(),
        PVForecastPVNode(),
        PVForecastSolcast(),
        PVForecastVrm(),
        PresenceHistory(),
    ]


@pytest.mark.parametrize(
    "field_name, invalid_value, expected_error",
    [
        ("hours", -1, "Input should be greater than or equal to 0"),
        ("historic_hours", -5, "Input should be greater than or equal to 0"),
    ],
)
def test_prediction_common_settings_invalid(field_name, invalid_value, expected_error, config_eos):
    """Test invalid settings for PredictionCommonSettings."""
    valid_data = {
        "hours": 48,
        "historic_hours": 24,
    }
    assert PredictionCommonSettings(**valid_data) is not None
    valid_data[field_name] = invalid_value

    with pytest.raises(ValidationError, match=expected_error):
        PredictionCommonSettings(**valid_data)


def test_initialization(prediction, forecast_providers):
    """Test that Prediction is initialized with the correct providers in sequence."""
    assert isinstance(prediction, Prediction)
    for idx, provider in enumerate(prediction.providers):
        assert provider.provider_id() == forecast_providers[idx].provider_id()


def test_provider_sequence(prediction):
    """Test the provider sequence is maintained in the Prediction instance."""
    assert isinstance(prediction.providers[0], WeatherBrightSky)
    assert isinstance(prediction.providers[1], WeatherClearOutside)
    assert isinstance(prediction.providers[2], WeatherImport)
    assert isinstance(prediction.providers[3], WeatherOpenMeteo)
    assert isinstance(prediction.providers[4], ElecFeeFixed)
    assert isinstance(prediction.providers[5], ElecFeeImport)
    assert isinstance(prediction.providers[6], ElecPriceAkkudoktor)
    assert isinstance(prediction.providers[7], ElecPriceEnergyCharts)
    assert isinstance(prediction.providers[8], ElecPriceFixed)
    assert isinstance(prediction.providers[9], ElecPriceImport)
    assert isinstance(prediction.providers[10], ElecPriceResidualLoad)
    assert isinstance(prediction.providers[11], ElecPriceSMARD)
    assert isinstance(prediction.providers[12], ElecPriceTibber)
    assert isinstance(prediction.providers[13], FeedInTariffAkkudoktor)
    assert isinstance(prediction.providers[14], FeedInTariffDvhubOnline)
    assert isinstance(prediction.providers[15], FeedInTariffEnergyCharts)
    assert isinstance(prediction.providers[16], FeedInTariffFixed)
    assert isinstance(prediction.providers[17], FeedInTariffImport)
    assert isinstance(prediction.providers[18], FeedInTariffSMARD)
    assert isinstance(prediction.providers[19], FeedInTariffTibber)
    assert isinstance(prediction.providers[20], LoadAkkudoktor)
    assert isinstance(prediction.providers[21], LoadAkkudoktorAdjusted)
    assert isinstance(prediction.providers[22], LoadImport)
    assert isinstance(prediction.providers[23], LoadVrm)
    assert isinstance(prediction.providers[24], PVForecastAkkudoktor)
    assert isinstance(prediction.providers[25], PVForecastAdaptiveAkkudoktor)
    assert isinstance(prediction.providers[26], PVForecastForecastSolar)
    assert isinstance(prediction.providers[27], PVForecastHomeAssistant)
    assert isinstance(prediction.providers[28], PVForecastImport)
    assert isinstance(prediction.providers[29], PVForecastPVLib)
    assert isinstance(prediction.providers[30], PVForecastPVNode)
    assert isinstance(prediction.providers[31], PVForecastSolcast)
    assert isinstance(prediction.providers[32], PVForecastVrm)
    assert isinstance(prediction.providers[33], PresenceHistory)


def test_provider_by_id(prediction, forecast_providers):
    """Test that provider_by_id method returns the correct provider."""
    for provider in forecast_providers:
        assert (
            prediction.provider_by_id(provider.provider_id()).provider_id()
            == provider.provider_id()
        )


def test_prediction_repr(prediction):
    """Test that the Prediction instance's representation is correct."""
    result = repr(prediction)
    assert "Prediction([" in result
    assert "ElecFeeFixed" in result
    assert "ElecFeeImport" in result
    assert "ElecPriceAkkudoktor" in result
    assert "ElecPriceEnergyCharts" in result
    assert "ElecPriceFixed" in result
    assert "ElecPriceImport" in result
    assert "ElecPriceSMARD" in result
    assert "ElecPriceTibber" in result
    assert "FeedInTariffAkkudoktor" in result
    assert "FeedInTariffDvhubOnline" in result
    assert "FeedInTariffEnergyCharts" in result
    assert "FeedInTariffFixed" in result
    assert "FeedInTariffImport" in result
    assert "FeedInTariffSMARD" in result
    assert "FeedInTariffTibber" in result
    assert "LoadAkkudoktor" in result
    assert "LoadAkkudoktorAdjusted" in result
    assert "LoadImport" in result
    assert "LoadVrm" in result
    assert "PVForecastAkkudoktor" in result
    assert "PVForecastForecastSolar" in result
    assert "PVForecastHomeAssistant" in result
    assert "PVForecastImport" in result
    assert "PVForecastPVLib" in result
    assert "PVForecastPVNode" in result
    assert "PVForecastSolcast" in result
    assert "PVForecastVrm" in result
    assert "WeatherBrightSky" in result
    assert "WeatherClearOutside" in result
    assert "WeatherImport" in result
    assert "WeatherOpenMeteo" in result


@pytest.mark.asyncio
async def test_empty_providers(prediction, forecast_providers):
    """Test behavior when Prediction does not have providers."""
    # Clear all prediction providers from prediction
    providers_bkup = prediction.providers.copy()
    prediction.providers.clear()
    assert prediction.providers == []
    await prediction.update_data()  # Should not raise an error even with no providers

    # Cleanup after Test
    prediction.providers = providers_bkup


@pytest.mark.parametrize(
    "provider_type",
    [
        "WeatherProvider",
        "PVForecastProvider",
        "LoadProvider",
        "ElecPriceProvider",
        "FeedInTariffProvider",
        "ElecFeeProvider",
    ],
)
def test_provider_ids_without_prediction_instance(prediction, provider_type):
    """The ids from the provider classes match the providers of the prediction."""
    import importlib

    from aeoz.prediction.prediction import prediction_provider_ids

    module_name = {
        "WeatherProvider": "weatherabc",
        "PVForecastProvider": "pvforecastabc",
        "LoadProvider": "loadabc",
        "ElecPriceProvider": "elecpriceabc",
        "FeedInTariffProvider": "feedintariffabc",
        "ElecFeeProvider": "elecfeeabc",
    }[provider_type]
    base = getattr(importlib.import_module(f"aeoz.prediction.{module_name}"), provider_type)
    expected = {p.provider_id() for p in prediction.providers if isinstance(p, base)}
    assert expected
    assert set(prediction_provider_ids(base)) == expected
