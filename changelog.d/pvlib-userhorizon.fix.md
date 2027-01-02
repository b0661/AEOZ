The AEOZ application now applies `pvforecast.planes[].userhorizon` in `PVForecastPVLib`. While the sun is below a
plane's horizon, that plane receives diffuse light only. Forecasts with a configured horizon can change, and daily
yield is usually lower. Remove the horizon to restore the previous forecast.
