"""Data retrieval and local cache of ``ElecPriceResidualLoad``.

Sources (both without a key, only a generic User-Agent, no location or personal data except the 12 fixed
weather points):

* SMARD (Bundesnetzagentur, CC BY 4.0) ``chart_data``: day-ahead price DE-LU (4169), grid load (410),
  onshore wind (4067), offshore wind (1225), PV (4068), each an hourly series in weekly chunks.
* Open-Meteo previous-runs API, model ``ecmwf_ifs025``: ``<variable>_previous_day{K}`` for K = 3..6.
  For target times in the past the same interface returns the training data, for target times in the next days
  the weather run started K days before the target time. So the forecast used in operation has the lead time the
  models were trained on.

Cache: compressed CSV files in the data folder; after the first fill only increments are fetched.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Optional

import pandas as pd

from akkudoktoreos.prediction import elecpriceresidualloadcore as core
from akkudoktoreos.utils.datetimeutil import Date, Duration

USER_AGENT = "Akkudoktor-EOS/ElecPriceResidualLoad"
SMARD_BASE = "https://www.smard.de/app/chart_data"
OPENMETEO_PREVIOUS_RUNS = "https://previous-runs-api.open-meteo.com/v1/forecast"
WEATHER_MODEL = "ecmwf_ifs025"
# Start of the measured series (the training window grows from here, as in the replay).
SMARD_START = Date(2024, 1, 1)
WEATHER_START = Date(2024, 3, 1)  # earlier days have no lead-time values for ecmwf_ifs025
SERIES = {  # column: (filter, region)
    "price_eur_mwh": (4169, "DE-LU"),
    "load_mw": (410, "DE"),
    "wind_on_mw": (4067, "DE"),
    "wind_off_mw": (1225, "DE"),
    "pv_mw": (4068, "DE"),
}
# Past days overwritten on every increment (their values become final).
WEATHER_REFETCH_DAYS = 10
WEATHER_FORWARD_DAYS = 6  # future days (target days D+2..D+5 relative to the issue day)
WEATHER_CHUNK_DAYS = 92
WEATHER_WEIGHT_PER_DAY = (
    1.75  # weighted calls per day for 12 points x 20 columns (measured: 92 days = 157.7)
)
WEATHER_WEIGHT_PER_MINUTE = 300.0  # deliberately below the limit of 600/min


class RateLimited(RuntimeError):
    """Open-Meteo or SMARD reports an exceeded limit (HTTP 429); retry later."""


Getter = Callable[[str, Optional[dict]], bytes]


def http_get(url: str, params: Optional[dict] = None) -> bytes:
    """Fetch a URL with a few retries; HTTP 429 raises ``RateLimited`` instead of retrying.

    Args:
        url: The URL to fetch.
        params: Query parameters.

    Returns:
        The response body.

    Raises:
        RateLimited: The source reports an exceeded limit.
    """
    import requests

    last: Optional[Exception] = None
    for attempt in range(1, 4):
        try:
            r = requests.get(
                url, params=params, headers={"User-Agent": USER_AGENT}, timeout=(5, 120)
            )
            if r.status_code == 429:
                raise RateLimited(f"HTTP 429 from {url.split('?')[0]}")
            r.raise_for_status()
            return r.content
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
            last = exc
            time.sleep(2 * attempt)
    raise last if last is not None else RuntimeError("HTTP request failed without an error")


# ------------------------------ SMARD ---------------------------------------------------------
def fetch_smard_series(get: Getter, column: str, since: pd.Timestamp) -> pd.Series:
    """Return the hourly SMARD series of a column from ``since`` (the weekly chunks overlapping ``since``).

    Args:
        get: The HTTP getter.
        column: Column name, a key of ``SERIES``.
        since: First hour needed (UTC).

    Returns:
        The hourly series (float), sorted, without duplicate hours.
    """
    flt, reg = SERIES[column]
    index = json.loads(get(f"{SMARD_BASE}/{flt}/{reg}/index_hour.json", None))["timestamps"]
    chunks = sorted(
        t for t in index if pd.Timestamp(t, unit="ms", tz="UTC") >= since - pd.Timedelta(days=8)
    )
    parts = []
    for t in chunks:
        raw = json.loads(get(f"{SMARD_BASE}/{flt}/{reg}/{flt}_{reg}_hour_{t}.json", None))
        df = pd.DataFrame(raw["series"], columns=["ts", column])
        df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
        parts.append(df[column])
    if not parts:
        return pd.Series(dtype=float, name=column)
    s = pd.concat(parts)
    return s[~s.index.duplicated(keep="last")].sort_index().rename(column).astype(float)


def fetch_smard(get: Getter, since: pd.Timestamp) -> pd.DataFrame:
    """Return all SMARD series of ``SERIES`` from ``since`` as one hourly frame.

    Args:
        get: The HTTP getter.
        since: First hour needed (UTC).

    Returns:
        One column per key of ``SERIES``.
    """
    return pd.DataFrame({c: fetch_smard_series(get, c, since) for c in SERIES})


# ------------------------------ Open-Meteo ----------------------------------------------------
def weather_params(start: Date, end: Date) -> dict:
    """Return the query parameters of the Open-Meteo previous-runs request.

    Args:
        start: First target day.
        end: Last target day (inclusive).

    Returns:
        The query parameters for all weather points, lead days and variables.
    """
    cols = ",".join(f"{v}_previous_day{k}" for k in core.WEATHER_LEADS for v in core.WEATHER_VARS)
    return {
        "latitude": ",".join(str(p[1]) for p in core.WEATHER_POINTS),
        "longitude": ",".join(str(p[2]) for p in core.WEATHER_POINTS),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": cols,
        "models": WEATHER_MODEL,
        "timezone": "UTC",
    }


def parse_weather(payload: bytes) -> dict[int, pd.DataFrame]:
    """Split an Open-Meteo response into one frame per lead day.

    Args:
        payload: The response, a list with one entry per weather point (one object for one point).

    Returns:
        Lead day K -> frame of target hour x ``weather_columns()``.

    Raises:
        ValueError: The response does not hold one entry per weather point.
    """
    data = json.loads(payload)
    if isinstance(data, dict):
        data = [data]
    if len(data) != len(core.WEATHER_POINTS):
        raise ValueError(
            f"Open-Meteo returned {len(data)} instead of {len(core.WEATHER_POINTS)} points"
        )
    frames: dict[int, list[pd.DataFrame]] = {k: [] for k in core.WEATHER_LEADS}
    for (pid, _, _), entry in zip(core.WEATHER_POINTS, data):
        h = pd.DataFrame(entry["hourly"])
        h.index = pd.to_datetime(h.pop("time"), utc=True)
        for k in core.WEATHER_LEADS:
            sub = h[[f"{v}_previous_day{k}" for v in core.WEATHER_VARS]].astype(float)
            sub.columns = [f"{pid}__{v}" for v in core.WEATHER_VARS]
            frames[k].append(sub)
    return {k: pd.concat(v, axis=1)[core.weather_columns()] for k, v in frames.items()}


def fetch_weather(get: Getter, start: Date, end: Date) -> dict[int, pd.DataFrame]:
    """Fetch the weather of the target days ``start`` to ``end`` in blocks of at most about 3 months.

    Args:
        get: The HTTP getter.
        start: First target day.
        end: Last target day (inclusive).

    Returns:
        Lead day K -> frame of target hour x ``weather_columns()``.
    """
    out: dict[int, list[pd.DataFrame]] = {k: [] for k in core.WEATHER_LEADS}
    cur = start
    while cur <= end:
        stop = min(end, cur + Duration(days=WEATHER_CHUNK_DAYS - 1))
        got = parse_weather(get(OPENMETEO_PREVIOUS_RUNS, weather_params(cur, stop)))
        for k, df in got.items():
            out[k].append(df)
        cur = stop + Duration(days=1)
    return {k: pd.concat(v).sort_index() for k, v in out.items()}


# ------------------------------ local cache -----------------------------------------------------
class DataCache:
    """Measured series and weather as compressed CSV files in the data folder; increments are merged."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    # -- files --
    def _smard_path(self) -> Path:
        return self.folder / "smard_hourly.csv.gz"

    def _weather_path(self, k: int) -> Path:
        return self.folder / f"weather_prev_day{k}.csv.gz"

    @staticmethod
    def _read(path: Path) -> Optional[pd.DataFrame]:
        if not path.exists():
            return None
        df = pd.read_csv(path, index_col=0)
        df.index = pd.to_datetime(df.index, utc=True)
        return df

    @staticmethod
    def _write(path: Path, df: pd.DataFrame) -> None:
        tmp = path.with_suffix(".tmp")
        df.to_csv(tmp, compression={"method": "gzip", "mtime": 0})
        tmp.replace(path)

    def load_smard(self) -> Optional[pd.DataFrame]:
        """Return the cached SMARD frame, None if there is none."""
        return self._read(self._smard_path())

    def load_weather(self) -> Optional[dict[int, pd.DataFrame]]:
        """Return the cached weather per lead day, None unless all lead days are cached."""
        frames = {k: self._read(self._weather_path(k)) for k in core.WEATHER_LEADS}
        if any(v is None for v in frames.values()):
            return None
        return frames  # type: ignore[return-value]

    # -- increments --
    def update_smard(self, get: Getter, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
        """Fetch the missing and the not yet final chunks (the last two) and merge them into the cache.

        Args:
            get: The HTTP getter.
            now: Unused; kept for the callers.

        Returns:
            The merged SMARD frame.
        """
        old = self.load_smard()
        since = (
            pd.Timestamp(SMARD_START, tz="UTC")
            if old is None or old.empty
            else old.index.max() - pd.Timedelta(days=14)
        )
        new = fetch_smard(get, since)
        merged = new if old is None else new.combine_first(old)
        merged = merged.sort_index()
        merged = merged[merged.index >= pd.Timestamp(SMARD_START, tz="UTC")]
        merged = merged.dropna(how="all")
        self._write(self._smard_path(), merged)
        return merged

    def update_weather(
        self, get: Getter, today: Date, sleep: Callable[[float], None] = time.sleep
    ) -> dict[int, pd.DataFrame]:
        """Fill the weather cache from 2024-03-01, or add the increment from (last day - 10 days) to today + 6 days.

        Fetched in blocks with a pause between the requests (Open-Meteo: 600 weighted calls/min; a block of 92
        days costs about 158) and stored after every block, so after an abort (e.g. HTTP 429) the next run
        continues there.

        Args:
            get: The HTTP getter.
            today: The UTC day of the run; the request names its days in UTC.
            sleep: Pause function between the blocks.

        Returns:
            Lead day K -> frame of target hour x ``weather_columns()``.

        Raises:
            RuntimeError: No block was requested.
        """
        old = self.load_weather()
        end = today + Duration(days=WEATHER_FORWARD_DAYS)
        if old is None:
            start = WEATHER_START
        else:
            last = max(df.dropna(how="all").index.max() for df in old.values())
            # Everything from (today - 10 days) is fetched again: future rows of earlier requests become final.
            start = min(last.date(), today) - Duration(days=WEATHER_REFETCH_DAYS)
        cur = start
        out = old
        while cur <= end:
            stop = min(end, cur + Duration(days=WEATHER_CHUNK_DAYS - 1))
            got = parse_weather(get(OPENMETEO_PREVIOUS_RUNS, weather_params(cur, stop)))
            merged = {}
            for k in core.WEATHER_LEADS:
                df = got[k]
                if out is not None:
                    df = pd.concat([out[k][out[k].index < df.index.min()], df])
                merged[k] = df.sort_index()
                self._write(self._weather_path(k), merged[k])
            out = merged
            n_days = (stop - cur).days + 1
            cur = stop + Duration(days=1)
            if cur <= end:
                sleep(WEATHER_WEIGHT_PER_DAY * n_days * 60.0 / WEATHER_WEIGHT_PER_MINUTE)
        if out is None:
            raise RuntimeError("No weather data requested")
        return out


def to_inputs(
    smard: pd.DataFrame,
    weather: dict[int, pd.DataFrame],
    price_override_ct: Optional[pd.Series] = None,
) -> core.Inputs:
    """Turn the cache into model inputs.

    Args:
        smard: The SMARD frame (price in EUR/MWh, series in MW).
        weather: Lead day K -> weather frame.
        price_override_ct: Known prices in ct/kWh that replace the cached hours.

    Returns:
        The model inputs; prices in ct/kWh (EUR/MWh / 10).
    """
    price = (smard["price_eur_mwh"] / 10.0).dropna()
    if price_override_ct is not None and len(price_override_ct):
        price = price_override_ct.combine_first(price).sort_index()
    meas = smard[list(core.STAGE_A_TARGETS)]
    return core.Inputs(
        price=price,
        meas=meas,
        weather={k: weather[k][core.weather_columns()] for k in core.WEATHER_LEADS},
    )
