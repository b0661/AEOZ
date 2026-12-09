"""Read forecast series for the preparation, without filling gaps or extrapolating the tail."""

from functools import partial
from typing import Any, Optional

import numpy as np
import pandas as pd

from aeoz.optimization.ohmrakel42.ohmrakel42grid import TimeGrid
from aeoz.optimization.preparationlog import report_preparation_issue
from aeoz.utils.datetimeutil import (
    DateTime,
    Duration,
    to_duration,
)

# Problems the preparation meets go to the preparation log and to the application log.
_report = partial(report_preparation_issue, log_prefix="OHMRAKEL42: ")


async def bounded_forecast_array(
    prediction: Any,
    *,
    key: str,
    start_datetime: DateTime,
    end_datetime: DateTime,
    interval: Duration,
) -> np.ndarray:
    """Integrate stored interval averages only across completely covered target slots.

    Source timestamps are interval starts. Infer their smallest positive cadence,
    capped at one hour. A missing source interval, explicit NaN or the end of the
    available forecast remains missing. UTC elapsed time handles DST transitions.
    The returned values retain the input units; callers convert W to slot Wh once.
    """
    seconds = int(interval.total_seconds())
    start = start_datetime.timestamp()
    end = end_datetime.timestamp()
    if seconds <= 0 or end <= start or (end - start) % seconds:
        raise ValueError("Forecast bounds must contain a positive whole number of slots.")
    result = np.full(int((end - start) / seconds), np.nan)
    try:
        series = await prediction.key_to_raw_series(key=key, dropna=False)
    except KeyError:
        return result
    if series.empty:
        return result
    series = pd.to_numeric(series, errors="coerce").sort_index()
    series = series[~series.index.duplicated(keep="last")]
    stamps = pd.to_datetime(series.index, utc=True).as_unit("ns").asi8 / 1e9
    values = series.to_numpy(dtype=float)
    differences = np.diff(stamps)
    cadence = min(3600.0, float(np.min(differences))) if len(differences) else 3600.0
    for slot in range(len(result)):
        left = start + slot * seconds
        right = left + seconds
        position = max(0, int(np.searchsorted(stamps, left, side="right")) - 1)
        covered = 0.0
        weighted = 0.0
        while position < len(stamps) and stamps[position] < right:
            source_end = stamps[position] + cadence
            if position + 1 < len(stamps):
                source_end = min(source_end, stamps[position + 1])
            overlap = max(0.0, min(right, source_end) - max(left, stamps[position]))
            if overlap and np.isfinite(values[position]):
                covered += overlap
                weighted += (overlap / seconds) * values[position]
            position += 1
        if abs(covered - seconds) < 1e-6:
            result[slot] = weighted
    return result


async def read_series(
    prediction: Any,
    grid: TimeGrid,
    key: str,
    *,
    energy: bool = False,
    supplied: Optional[list[float]] = None,
    updated: Optional[list[bool]] = None,
) -> np.ndarray:
    """Read one forecast series on the local-day grid, without filling gaps.

    Args:
        prediction: The prediction container.
        grid: Time grid of the planning.
        key: Prediction key of the series.
        energy: The series is power [W]; convert to energy per slot [Wh].
        supplied: Values the caller provides instead (from local midnight on the grid).
        updated: One element list remembering whether the providers were updated already.

    Returns:
        The series from the local midnight; missing intervals are NaN.
    """
    if supplied is not None:
        return np.asarray(supplied, dtype=float)
    if updated is not None and not updated[0]:
        updated[0] = True
        try:
            await prediction.update_data()
        except Exception as exc:
            _report(
                "ERROR",
                "prediction",
                f"Prediction update failed: {exc}",
                consequence="Using stored data.",
            )
    end = grid.start.add(hours=grid.prediction_hours)
    values = await bounded_forecast_array(
        prediction,
        key=key,
        start_datetime=grid.origin,
        end_datetime=end,
        interval=to_duration(grid.interval_seconds),
    )
    if energy:
        values = values * (grid.interval_seconds / 3600)
    return values
