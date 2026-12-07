"""Prediction module for weather and photovoltaic forecasts.

This module provides a `Prediction` class to manage and update a sequence of
prediction providers. The `Prediction` class is a subclass of `PredictionContainer`
and is initialized with a set of forecast providers, such as `WeatherBrightSky`,
`WeatherClearOutside`, and `PVForecastAkkudoktor`.

Usage:
    Instantiate the `Prediction` class with the required providers, maintaining
    the necessary order. Then call the `update` method to refresh forecasts from
    all providers in sequence.

Example:
    # Create singleton prediction instance with prediction providers
    from aeoz.prediction.prediction import prediction

    await prediction.update_data()
    print("Prediction:", prediction)

Classes:
    Prediction: Manages a list of forecast providers to fetch and update predictions.

Attributes:
    pvforecast_akkudoktor (PVForecastAkkudoktor): Forecast provider for photovoltaic data.
    weather_brightsky (WeatherBrightSky): Weather forecast provider using BrightSky.
    weather_clearoutside (WeatherClearOutside): Weather forecast provider using ClearOutside.
"""

from typing import Optional, Union, get_args

from aeoz.config.configabc import SettingsBaseModel
from aeoz.core.pydantic import Field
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
from aeoz.prediction.predictionabc import PredictionContainer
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


class PredictionCommonSettings(SettingsBaseModel):
    """General Prediction Configuration."""

    hours: Optional[int] = Field(
        default=48,
        ge=0,
        json_schema_extra={"description": "Number of hours into the future for predictions"},
    )

    historic_hours: Optional[int] = Field(
        default=48,
        ge=0,
        json_schema_extra={
            "description": "Number of hours into the past for historical predictions data"
        },
    )


# Initialize forecast providers, all are singletons.
elecfee_fixed = ElecFeeFixed()
elecfee_import = ElecFeeImport()
elecprice_akkudoktor = ElecPriceAkkudoktor()
elecprice_energy_charts = ElecPriceEnergyCharts()
elecprice_fixed = ElecPriceFixed()
elecprice_import = ElecPriceImport()
elecprice_residual_load = ElecPriceResidualLoad()
elecprice_smard = ElecPriceSMARD()
elecprice_tibber = ElecPriceTibber()
feedintariff_akkudoktor = FeedInTariffAkkudoktor()
feedintariff_dvhubonline = FeedInTariffDvhubOnline()
feedintariff_energy_charts = FeedInTariffEnergyCharts()
feedintariff_fixed = FeedInTariffFixed()
feedintariff_import = FeedInTariffImport()
feedintariff_smard = FeedInTariffSMARD()
feedintariff_tibber = FeedInTariffTibber()
loadforecast_akkudoktor = LoadAkkudoktor()
loadforecast_akkudoktor_adjusted = LoadAkkudoktorAdjusted()
loadforecast_vrm = LoadVrm()
loadforecast_import = LoadImport()
pvforecast_akkudoktor = PVForecastAkkudoktor()
pvforecast_adaptive_akkudoktor = PVForecastAdaptiveAkkudoktor()
pvforecast_vrm = PVForecastVrm()
pvforecast_homeassistant = PVForecastHomeAssistant()
pvforecast_pvlib = PVForecastPVLib()
pvforecast_pvnode = PVForecastPVNode()
pvforecast_forecastsolar = PVForecastForecastSolar()
pvforecast_solcast = PVForecastSolcast()
pvforecast_import = PVForecastImport()
weather_brightsky = WeatherBrightSky()
weather_clearoutside = WeatherClearOutside()
weather_openmeteo = WeatherOpenMeteo()
weather_import = WeatherImport()
presence_history = PresenceHistory()


PredictionProviderType = Union[
    PresenceHistory,
    ElecFeeFixed,
    ElecFeeImport,
    ElecPriceAkkudoktor,
    ElecPriceEnergyCharts,
    ElecPriceFixed,
    ElecPriceImport,
    ElecPriceResidualLoad,
    ElecPriceSMARD,
    ElecPriceTibber,
    FeedInTariffAkkudoktor,
    FeedInTariffDvhubOnline,
    FeedInTariffEnergyCharts,
    FeedInTariffFixed,
    FeedInTariffImport,
    FeedInTariffSMARD,
    FeedInTariffTibber,
    LoadAkkudoktor,
    LoadAkkudoktorAdjusted,
    LoadImport,
    LoadVrm,
    PVForecastAkkudoktor,
    PVForecastAdaptiveAkkudoktor,
    PVForecastForecastSolar,
    PVForecastHomeAssistant,
    PVForecastImport,
    PVForecastPVLib,
    PVForecastPVNode,
    PVForecastSolcast,
    PVForecastVrm,
    WeatherBrightSky,
    WeatherClearOutside,
    WeatherImport,
    WeatherOpenMeteo,
]


def prediction_provider_ids(provider_type: type) -> list[str]:
    """Return the ids of all prediction providers of a kind.

    Derived from the provider classes, so it does not need the prediction
    instance. The configuration validates its provider ids with it while it is
    created, before the prediction instance exists.

    Args:
        provider_type: Provider base class of the kind, e.g. ``WeatherProvider``.

    Returns:
        The provider ids of all provider classes derived from ``provider_type``.
    """
    return [
        provider_class.provider_id()
        for provider_class in get_args(PredictionProviderType)
        if issubclass(provider_class, provider_type)
    ]


def prediction_providers() -> list[PredictionProviderType]:
    """Return list of prediction providers.

    Factory for prediction container.
    """
    global \
        elecfee_fixed, \
        elecfee_import, \
        elecprice_akkudoktor, \
        elecprice_energy_charts, \
        elecprice_fixed, \
        elecprice_import, \
        elecprice_residual_load, \
        elecprice_smard, \
        elecprice_tibber, \
        feedintariff_akkudoktor, \
        feedintariff_dvhubonline, \
        feedintariff_energy_charts, \
        feedintariff_fixed, \
        feedintariff_import, \
        feedintariff_smard, \
        feedintariff_tibber, \
        loadforecast_akkudoktor, \
        loadforecast_akkudoktor_adjusted, \
        loadforecast_vrm, \
        loadforecast_import, \
        pvforecast_akkudoktor, \
        pvforecast_adaptive_akkudoktor, \
        pvforecast_vrm, \
        pvforecast_homeassistant, \
        pvforecast_pvlib, \
        pvforecast_pvnode, \
        pvforecast_forecastsolar, \
        pvforecast_solcast, \
        pvforecast_import, \
        weather_brightsky, \
        weather_clearoutside, \
        weather_openmeteo, \
        weather_import

    # Care for provider sequence as providers may rely on others to be updated before.
    #
    # Inter provider dependencies:
    # - pvforecast_pvlib depends on weather
    return [
        weather_brightsky,  # weather maybe needed by the pvforcast, keep before
        weather_clearoutside,
        weather_import,
        weather_openmeteo,
        elecfee_fixed,  # elecfee maybe needed by elecprice and feedintariff, keep before
        elecfee_import,
        elecprice_akkudoktor,
        elecprice_energy_charts,
        elecprice_fixed,
        elecprice_import,
        elecprice_residual_load,
        elecprice_smard,
        elecprice_tibber,
        feedintariff_akkudoktor,
        feedintariff_dvhubonline,
        feedintariff_energy_charts,
        feedintariff_fixed,
        feedintariff_import,
        feedintariff_smard,
        feedintariff_tibber,
        loadforecast_akkudoktor,
        loadforecast_akkudoktor_adjusted,
        loadforecast_import,
        loadforecast_vrm,
        pvforecast_akkudoktor,
        pvforecast_adaptive_akkudoktor,
        pvforecast_forecastsolar,
        pvforecast_homeassistant,
        pvforecast_import,
        pvforecast_pvlib,
        pvforecast_pvnode,
        pvforecast_solcast,
        pvforecast_vrm,
        presence_history,
    ]


class Prediction(PredictionContainer[PredictionProviderType]):
    """Prediction container to manage multiple prediction providers."""

    providers: list[PredictionProviderType] = Field(
        default_factory=prediction_providers,
        json_schema_extra={"description": "List of prediction providers"},
    )
