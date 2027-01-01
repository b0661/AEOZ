"""The Weather step of the setup wizard."""

from aeoz.applications.aeozdash.pages.wizard.step import WizardChoice, WizardStep
from aeoz.applications.aeozdash.translation import N_

STEP = WizardStep(
    id="weather",
    title=N_("Weather"),
    summary=N_("Choose how EOS gets weather forecasts for your location."),
    intro=N_("""
The weather forecast gives the EOS the outside temperature, the irradiance and the cloud cover
at your location. You see it on the **Prediction** page, and `PVForecastPVLib` calculates
the PV forecast from it.

Select the service with `weather.provider`: `BrightSky`, `ClearOutside` or `OpenMeteo`
retrieve the forecast for your location, `WeatherImport` takes a forecast you provide.
"""),
    example=N_("""
To use Open-Meteo, select `OpenMeteo` from the list and press **Set**. It uses the
location from the **Location** step.
"""),
    config_names=("weather.provider",),
    choices=(
        WizardChoice(
            "weather.provider",
            {
                "WeatherImport": (
                    "weather.weatherimport.import_file_path",
                    "weather.weatherimport.import_json",
                ),
            },
        ),
    ),
    checked=True,
)
