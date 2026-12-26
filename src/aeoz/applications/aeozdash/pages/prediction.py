import pandas as pd
from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import client_error
from aeoz.applications.aeozdash.components.html import FT, FastHTML, Grid, P
from aeoz.applications.aeozdash.components.plot import (
    ChartMeaning,
    ColumnDataSource,
    LinearAxis,
    Plot,
    Range1d,
    chart_colors,
    figure,
)
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import tr

# bar width for 15 minutes bars (time given in millseconds)
BAR_WIDTH_15MIN = 1000 * 60 * 15


def PVForecast(predictions: pd.DataFrame, config: dict, date_time_tz: str) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["pvforecast"]["provider"]

    plot = figure(
        x_axis_type="datetime",
        title=tr("PV Power Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Power [W]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.vbar(
        x="date_time",
        top="pvforecast_ac_power",
        source=source,
        width=BAR_WIDTH_15MIN * 0.8,
        legend_label=tr("AC Power"),
        color=chart_colors().color(ChartMeaning.PV),
    )
    plot.toolbar.autohide = True

    return Plot(plot)


def ElectricityPriceForecast(predictions: pd.DataFrame, config: dict, date_time_tz: str) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["elecprice"]["provider"]

    plot = figure(
        x_axis_type="datetime",
        y_range=Range1d(
            predictions["elecprice_marketprice_kwh"].min() - 0.1,
            predictions["elecprice_marketprice_kwh"].max() + 0.1,
        ),
        title=tr("Electricity Price Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Price [Amt./kWh]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.vbar(
        x="date_time",
        top="elecprice_marketprice_kwh",
        source=source,
        width=BAR_WIDTH_15MIN * 0.8,
        legend_label=tr("Market Price"),
        color=chart_colors().color(ChartMeaning.PRICE),
    )
    plot.toolbar.autohide = True

    return Plot(plot)


def WeatherTempAirHumidityForecast(
    predictions: pd.DataFrame, config: dict, date_time_tz: str
) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["weather"]["provider"]

    plot = figure(
        x_axis_type="datetime",
        title=tr("Air Temperature and Humidity Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Temperature [°C]"),
        sizing_mode="stretch_width",
        height=400,
    )
    # Add secondary y-axis for humidity
    plot.extra_y_ranges["humidity"] = Range1d(start=-5, end=105)
    y2_axis = LinearAxis(y_range_name="humidity", axis_label=tr("Relative Humidity [%]"))
    y2_axis.axis_label_text_color = chart_colors().color(ChartMeaning.OTHER_2)
    plot.add_layout(y2_axis, "left")

    plot.line(
        "date_time",
        "weather_temp_air",
        source=source,
        legend_label=tr("Air Temperature"),
        color=chart_colors().color(ChartMeaning.OTHER_1),
    )
    plot.line(
        "date_time",
        "weather_relative_humidity",
        source=source,
        legend_label=tr("Relative Humidity [%]"),
        color=chart_colors().color(ChartMeaning.OTHER_2),
        y_range_name="humidity",
    )
    plot.toolbar.autohide = True

    return Plot(plot)


def WeatherIrradianceForecast(predictions: pd.DataFrame, config: dict, date_time_tz: str) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["weather"]["provider"]

    plot = figure(
        x_axis_type="datetime",
        title=tr("Irradiance Prediction ({provider})", provider=provider),
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Irradiance [W/m2]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.line(
        "date_time",
        "weather_ghi",
        source=source,
        legend_label=tr("Global Horizontal Irradiance"),
        color=chart_colors().color(ChartMeaning.PV),
    )
    plot.line(
        "date_time",
        "weather_dni",
        source=source,
        legend_label=tr("Direct Normal Irradiance"),
        color=chart_colors().color(ChartMeaning.OTHER_1),
    )
    plot.line(
        "date_time",
        "weather_dhi",
        source=source,
        legend_label=tr("Diffuse Horizontal Irradiance"),
        color=chart_colors().color(ChartMeaning.OTHER_2),
    )
    plot.toolbar.autohide = True

    return Plot(plot)


def LoadForecast(predictions: pd.DataFrame, config: dict, date_time_tz: str) -> FT:
    source = ColumnDataSource(predictions)
    provider = config["load"]["provider"]
    if provider == "LoadAkkudoktorAdjusted":
        year_energy = config["load"]["loadakkudoktor"]["loadakkudoktor_year_energy_kwh"]
        provider = f"{provider}, {year_energy} kWh"

    plot = figure(
        title=tr("Load Prediction ({provider})", provider=provider),
        x_axis_type="datetime",
        x_axis_label=tr("Datetime [localtime {date_time_tz}]", date_time_tz=date_time_tz),
        y_axis_label=tr("Load [W]"),
        sizing_mode="stretch_width",
        height=400,
    )
    plot.line(
        "date_time",
        "loadforecast_power_w",
        source=source,
        legend_label=tr("Load forecast value (adjusted by measurement)"),
        color=chart_colors().neutral,
    )
    if "loadakkudoktor_mean_power_w" in predictions:
        plot.line(
            "date_time",
            "loadakkudoktor_mean_power_w",
            source=source,
            legend_label=tr("Load mean value"),
            color=chart_colors().color(ChartMeaning.OTHER_1),
        )
    if "loadakkudoktor_std_power_w" in predictions:
        # Add secondary y-axis for stddev
        stddev_min = predictions["loadakkudoktor_std_power_w"].min()
        stddev_max = predictions["loadakkudoktor_std_power_w"].max()
        plot.extra_y_ranges["stddev"] = Range1d(start=stddev_min - 5, end=stddev_max + 5)
        y2_axis = LinearAxis(y_range_name="stddev", axis_label=tr("Load Standard Deviation [W]"))
        y2_axis.axis_label_text_color = chart_colors().color(ChartMeaning.OTHER_2)
        plot.add_layout(y2_axis, "left")

        plot.line(
            "date_time",
            "loadakkudoktor_std_power_w",
            source=source,
            legend_label=tr("Load standard deviation"),
            color=chart_colors().color(ChartMeaning.OTHER_2),
            y_range_name="stddev",
        )
    plot.toolbar.autohide = True

    return Plot(plot)


def Prediction(aeoz: AeozClient) -> str:
    # ---------------------------------------------------------------------
    # Get configuration
    # ---------------------------------------------------------------------
    try:
        config = aeoz.config()
    except AeozClientError as err:
        return P(
            tr("Can not retrieve configuration from {url}: {error}", url=aeoz.base_url, error=err),
            cls="text-center",
        )

    # ---------------------------------------------------------------------
    # Describe how every prediction should be retrieved.
    # ---------------------------------------------------------------------
    prediction_requests = [
        ("pvforecast_ac_power", "first", "ffill"),
        ("elecprice_marketprice_kwh", "first", "ffill"),
        ("weather_relative_humidity", "mean", "linear"),
        ("weather_temp_air", "mean", "linear"),
        ("weather_ghi", "mean", "linear"),
        ("weather_dni", "mean", "linear"),
        ("weather_dhi", "mean", "linear"),
        ("loadforecast_power_w", "first", "ffill"),
        ("loadakkudoktor_std_power_w", "first", "ffill"),
        ("loadakkudoktor_mean_power_w", "first", "ffill"),
    ]

    # ---------------------------------------------------------------------
    # Fetch all series
    # ---------------------------------------------------------------------
    series_list = []

    try:
        available_keys = set(aeoz.prediction_keys())

        for key, resample_method, fill_method in prediction_requests:
            if key not in available_keys:
                continue
            # None if the provider changed since the keys were retrieved.
            prediction = aeoz.prediction_series(
                key,
                interval="15 minutes",
                resample_method=resample_method,
                fill_method=fill_method,
            )
            if prediction is None:
                continue
            series = prediction.to_series().rename(key)
            if not series.dropna().empty:
                series_list.append(series)

    except AeozClientError as err:
        return client_error(tr("Can not retrieve predictions from {url}", url=aeoz.base_url), err)

    # ---------------------------------------------------------------------
    # Merge into dataframe
    # ---------------------------------------------------------------------
    if not series_list:
        return P(tr("No prediction data available."), cls="text-center")

    predictions = pd.concat(series_list, axis=1).reset_index()
    predictions = predictions.rename(columns={"index": "date_time"})

    # Remove time offset from UTC to get naive local time and make bokeh plot in local time
    date_time_tz = predictions["date_time"].dt.tz
    predictions["date_time"] = pd.to_datetime(predictions["date_time"]).dt.tz_localize(None)

    plots = []
    for forecast, required_keys in (
        (PVForecast, {"pvforecast_ac_power"}),
        (ElectricityPriceForecast, {"elecprice_marketprice_kwh"}),
        (WeatherTempAirHumidityForecast, {"weather_temp_air", "weather_relative_humidity"}),
        (WeatherIrradianceForecast, {"weather_ghi", "weather_dni", "weather_dhi"}),
        (LoadForecast, {"loadforecast_power_w"}),
    ):
        if required_keys.issubset(predictions.columns):
            plots.append(forecast(predictions, config, date_time_tz))

    if not plots:
        return P(tr("No prediction data available."), cls="text-center")
    return Grid(*plots, cols_max=2)


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the Prediction page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/prediction")
    def get_aeozdash_prediction(request: Request, data: dict) -> str:
        """Serve the AEOZdash Prediction page.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Optional query data; the page uses none of it.

        Returns:
            str: The Prediction page component.
        """
        return Prediction(services.aeoz)
