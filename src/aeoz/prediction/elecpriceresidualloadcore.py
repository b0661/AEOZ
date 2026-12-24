"""Numerical core of the electricity price provider ``ElecPriceResidualLoad``.

The core is pure numerics (numpy, pandas, scikit-learn) and knows neither the EOS configuration nor the network.
It is a lossless copy of the design fixed in the replay (``scripts/elecprice_replay``) and checked in the blind
period: ``a_12punkte`` + ``kurve_anker`` + uncertainty U2 (``residual``).

Above the top quantile of the learned residual load the curve does not continue flat but
grows as its own line fitted to prices of earlier weeks above the knee (``TailCurve``:
the merit order turns steep towards scarcity).
The load error of the last known 24 hours (measurement minus model) persists for days;
``StageA.predict`` carries it forward onto the load forecast with a weight per target
day (``LOAD_ERROR_WEIGHT``) before the residual load is formed.
Idea: the day-ahead price depends strongly on the residual load (load - wind - PV). From the weather of the ECMWF
forecast (12 weather points, lead time K = N+1 days) gradient boosting predicts load, onshore wind, offshore wind
and PV (trained again every month). A monotonic price curve (fitted again every week on the last 8 weeks) turns
the residual load into a price that is anchored at the known day-ahead price of the next day.

Time model (leak rule, the same as in the replay): all timestamps are UTC. Issue day D (local), issue time 13:00
Europe/Berlin. Known are prices up to the end of D+1, measurements up to the end of D-1 (+12 h delay), weather
``previous_dayK`` of target hour t from t - 24*K h + 12 h. Target days are D+2..D+5.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Optional

import numpy as np
import pandas as pd

from aeoz.utils.datetimeutil import Date, Duration, to_datetime

TZ_LOCAL = "Europe/Berlin"
ISSUE_HOUR_LOCAL = 13
TARGET_DAYS = (2, 3, 4, 5)
WEATHER_LEADS = (3, 4, 5, 6)  # K = N + 1
WEATHER_VARS = (
    "wind_speed_100m",
    "wind_speed_10m",
    "shortwave_radiation",
    "temperature_2m",
    "cloud_cover",
)
WEATHER_PUBLISH_DELAY_H = 12
MEASUREMENT_DELAY_H = 12
STAGE_A_TARGETS = ("load_mw", "wind_on_mw", "wind_off_mw", "pv_mw")

# Weather points: (id, latitude, longitude). The order is the column order of the model inputs (the same as in
# the replay archive) and must not change.
WEATHER_POINTS: tuple[tuple[str, float, float], ...] = (
    ("won_husum", 54.50, 9.05),
    ("won_hannover", 52.40, 9.70),
    ("won_uckermark", 53.10, 13.80),
    ("won_boerde", 52.10, 11.60),
    ("woff_borkum", 54.00, 6.50),
    ("woff_baltic", 54.60, 12.65),
    ("pv_muenchen", 48.10, 11.60),
    ("pv_wuerzburg", 49.80, 9.95),
    ("pv_stuttgart", 48.80, 9.20),
    ("pv_cottbus", 51.75, 14.30),
    ("last_berlin", 52.50, 13.40),
    ("last_ruhr", 51.45, 7.00),
)


def weather_columns() -> list[str]:
    """Return the columns ``<point>__<variable>`` in the fixed order of the model inputs."""
    return [f"{p[0]}__{v}" for p in WEATHER_POINTS for v in WEATHER_VARS]


BASIS_VERSION = "pv_nonnegative_u3_tail_load_error_normal_anchor_v3"


# ------------------------------ fixed settings ------------------------------------------
GBM_PARAMS = dict(
    max_iter=250,
    learning_rate=0.06,
    max_leaf_nodes=31,
    min_samples_leaf=50,
    l2_regularization=1.0,
    early_stopping=False,
    random_state=0,
)
CURVE_PARAMS = dict(
    max_iter=100,
    learning_rate=0.1,
    max_leaf_nodes=8,
    min_samples_leaf=20,
    l2_regularization=1.0,
    early_stopping=False,
    random_state=0,
)
LEVEL_QUANTILE = 0.95
LEVEL_WINDOW_H = 365 * 24
LEVEL_MIN_H = 60 * 24
LEVEL_LAG_H = 48
MIN_TRAIN_ROWS = 1500
CURVE_WEEKS = 8
MIN_CURVE_ROWS = 500
DAMPING = {2: 0.8, 3: 0.6, 4: 0.5, 5: 0.4}
WINDOW_DAYS = 120  # uncertainty: error history
MIN_DAYS = 40
QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
LEVEL_DAYS = 28  # U3: price level = mean of the daily means of the last 28 days
LEVEL_MIN_DAYS = 20
LEVEL_FLOOR = 2.0  # ct/kWh
SCALE_CLIP = (0.5, 2.5)
# Upper branch of the price curve (scarcity): above the knee ``CURVE_TAIL_KNEE_QUANTILE`` (quantile of the residual load in the
# learning window; ``None`` disables the branch and keeps the plain tree) its own line
# ``base price * exp(intercept + growth * (r - knee))`` continues the curve (``TailCurve``). The top leaf of the tree needs
# 20 hours, which is 1.5 % of 8 weeks; from that quantile on the tree is flat. Intercept and growth (1/GW) come from earlier
# weeks of the known history: hours above the knee of their learning window, price relative to the median of the hours
# between the ``CURVE_TAIL_BASE_QUANTILE`` and the knee. ``CURVE_TAIL_GROWTH_MAX`` is the safety bound against a wild estimate.
CURVE_TAIL_KNEE_QUANTILE: Optional[float] = 0.985
CURVE_TAIL_BASE_QUANTILE = 0.95
CURVE_TAIL_GROWTH_MAX = 0.15  # 1/GW
# Fewer hours above the knee in the history give no reliable rate and no branch.
TAIL_MIN_ROWS = 50
# Fewer hours between the base and knee quantile give no reliable base price, the week does not count.
TAIL_MIN_BASE_ROWS = 10
# Anchor from normal hours: the level offset between the known D+1 price and the curve is measured only over hours whose
# forecast residual load is below the ``ANCHOR_NORMAL_QUANTILE`` quantile of the residual load in the curve's learning window.
# Scarcity hours of D+1 would otherwise carry their offset over to normal target hours. Target hours below that threshold get
# the offset of the normal hours, target hours from it on the offset of all hours. ``None`` disables the rule (one offset of
# all hours for every target hour, as before).
ANCHOR_NORMAL_QUANTILE: Optional[float] = 0.95
# Fewer normal D+1 hours give no reliable offset: the offset of the normal hours is 0.0.
ANCHOR_NORMAL_MIN_HOURS = 6


# Load correction: the error of the load forecast (measurement minus model) persists for days. The reference is the mean error
# of the last 24 hours with a known load measurement (model with the lead of D+1). The weight per target day n is the measured
# autocorrelation of the daily error at a distance of n+1 days; also for n = 1, otherwise the price anchor counts the load error
# twice. ``LOAD_ERROR_MIN_HOURS``: fewer hours with measurement and model -> no correction; ``LOAD_ERROR_MAX_AGE_H``: if the
# latest measured hour is older than the issue time minus these hours -> no correction; ``LOAD_ERROR_LIMIT_MW``: bound of the
# reference error.
LOAD_ERROR_WEIGHT: dict[int, float] = {1: 0.6, 2: 0.55, 3: 0.45, 4: 0.35, 5: 0.3}
LOAD_ERROR_MIN_HOURS = 20
LOAD_ERROR_MAX_AGE_H = 48
LOAD_ERROR_LIMIT_MW = 6000.0


# ------------------------------ time rules --------------------------------------------
def local_time_utc(day: Date, hour: int = 0) -> pd.Timestamp:
    """Return ``hour``:00 local time of ``day`` as a UTC timestamp."""
    local = to_datetime(f"{day.isoformat()}T{hour:02d}:00:00", in_timezone=TZ_LOCAL)
    return pd.Timestamp(local).tz_convert("UTC")


def parse_day(text: str) -> Date:
    """Return the date of an ISO date string (``YYYY-MM-DD``)."""
    return to_datetime(text, in_timezone=TZ_LOCAL).date()


def local_midnight_utc(day: Date) -> pd.Timestamp:
    """Return the local midnight starting ``day`` as a UTC timestamp."""
    return local_time_utc(day)


def local_day_hours(day: Date) -> pd.DatetimeIndex:
    """Return the UTC hours of the local ``day`` (23, 24 or 25 hours)."""
    start, end = local_midnight_utc(day), local_midnight_utc(day + Duration(days=1))
    return pd.date_range(start, end, freq="1h", inclusive="left")


def issue_time(day: Date) -> pd.Timestamp:
    """Return the issue time of ``day`` (13:00 local time) as a UTC timestamp."""
    return local_time_utc(day, ISSUE_HOUR_LOCAL)


def _naive_local_midnight(idx: pd.Index) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(idx).tz_convert(TZ_LOCAL).tz_localize(None).normalize()


def price_available_at(hours_utc: pd.Index) -> pd.DatetimeIndex:
    """Return when the day-ahead price of an hour is known: 13:00 local time the day before its local day."""
    nm = (
        _naive_local_midnight(hours_utc)
        - pd.Timedelta(days=1)
        + pd.Timedelta(hours=ISSUE_HOUR_LOCAL)
    )
    return nm.tz_localize(TZ_LOCAL).tz_convert("UTC")


def measurement_available_at(hours_utc: pd.Index) -> pd.DatetimeIndex:
    """Return when the measurement of an hour is known: end of its local day + 12 h."""
    nxt = (
        (_naive_local_midnight(hours_utc) + pd.Timedelta(days=1))
        .tz_localize(TZ_LOCAL)
        .tz_convert("UTC")
    )
    return nxt + pd.Timedelta(hours=MEASUREMENT_DELAY_H)


def weather_lead(n: int) -> int:
    """Return the weather lead K in days for target day D+n: 3 for D+1, otherwise n + 1."""
    return 3 if n == 1 else n + 1


def weather_available_at(target_hours_utc: pd.Index, lead_k: int) -> pd.DatetimeIndex:
    """Return when the weather forecast of lead day ``lead_k`` for the target hours is published."""
    return (
        pd.DatetimeIndex(target_hours_utc)
        - pd.Timedelta(hours=24 * lead_k)
        + pd.Timedelta(hours=WEATHER_PUBLISH_DELAY_H)
    )


# ------------------------------ inputs and knowledge ------------------------------------
@dataclass
class Inputs:
    """All raw data (UTC hourly index).

    price: ct/kWh (hourly mean of the day-ahead price); meas: MW (columns STAGE_A_TARGETS); weather: K -> target
    hour x ``weather_columns()``.
    """

    price: pd.Series
    meas: pd.DataFrame
    weather: dict[int, pd.DataFrame]


@dataclass
class Knowledge:
    """The inputs as known at the issue time of day D."""

    day: Date
    issue_utc: pd.Timestamp
    price: pd.Series
    meas: pd.DataFrame
    weather: dict[int, pd.DataFrame]
    price_avail: pd.DatetimeIndex
    meas_avail: pd.DatetimeIndex

    def target_hours(self, n: int) -> pd.DatetimeIndex:
        """Return the UTC hours of the target day D+n."""
        return local_day_hours(self.day + Duration(days=n))

    def all_target_hours(self) -> pd.DatetimeIndex:
        """Return the UTC hours of all target days D+2..D+5."""
        parts = [self.target_hours(n) for n in TARGET_DAYS]
        return pd.DatetimeIndex(parts[0].append(parts[1:]))


class LeakError(AssertionError):
    """An input that becomes available after the issue time was found."""


def build_knowledge(inputs: Inputs, day: Date) -> Knowledge:
    """Return the knowledge of day D at 13:00 Europe/Berlin; checks itself for leaks.

    Args:
        inputs: All raw data.
        day: The issue day D.

    Returns:
        The inputs known at the issue time.

    Raises:
        LeakError: An input became available after the issue time.
    """
    issue = issue_time(day)
    pa = price_available_at(inputs.price.index)
    ma = measurement_available_at(inputs.meas.index)
    pm, mm = np.asarray(pa <= issue), np.asarray(ma <= issue)
    weather = {}
    for k, w in inputs.weather.items():
        weather[k] = w[np.asarray(weather_available_at(w.index, k) <= issue)]
    kn = Knowledge(
        day=day,
        issue_utc=issue,
        price=inputs.price[pm],
        meas=inputs.meas[mm],
        weather=weather,
        price_avail=pa[pm],
        meas_avail=ma[mm],
    )
    if len(kn.price) and price_available_at(kn.price.index).max() > issue:
        raise LeakError("price")
    if len(kn.meas) and measurement_available_at(kn.meas.index).max() > issue:
        raise LeakError("meas")
    for k, w in weather.items():
        if len(w) and weather_available_at(w.index, k).max() > issue:
            raise LeakError(f"weather K={k}")
    return kn


# ------------------------------ features --------------------------------------------------
def _easter(year: int) -> Date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + el * 22) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return Date(year, month, day + 1)


@lru_cache(maxsize=None)
def german_holidays(year: int) -> frozenset[Date]:
    """Return the nationwide German public holidays of a year (as ``holidays.Germany()`` without a state)."""
    e = _easter(year)
    return frozenset(
        {
            Date(year, 1, 1),
            e - Duration(days=2),
            e + Duration(days=1),
            Date(year, 5, 1),
            e + Duration(days=39),
            e + Duration(days=50),
            Date(year, 10, 3),
            Date(year, 12, 25),
            Date(year, 12, 26),
        }
    )


def calendar_features(idx: pd.Index) -> pd.DataFrame:
    """Return hour, day of week, holiday flag and season (sine, cosine) per UTC hour."""
    loc = pd.DatetimeIndex(idx).tz_convert(TZ_LOCAL)
    doy = loc.day_of_year.to_numpy()
    dates = loc.date
    hol = {y: german_holidays(y) for y in set(d.year for d in dates)}
    return pd.DataFrame(
        {
            "hour": loc.hour.to_numpy(),
            "dow": loc.day_of_week.to_numpy(),
            "holiday": np.array([d in hol[d.year] for d in dates], dtype=float),
            "doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "doy_cos": np.cos(2 * np.pi * doy / 365.25),
        },
        index=idx,
    )


def rolling_level(s: pd.Series) -> pd.Series:
    """Return the rolling 95 % quantile of the last 365 days, delayed by 48 h (installed capacity, no look-ahead)."""
    full = s.reindex(pd.date_range(s.index.min(), s.index.max(), freq="1h"))
    lv = full.rolling(LEVEL_WINDOW_H, min_periods=LEVEL_MIN_H).quantile(LEVEL_QUANTILE)
    return lv.shift(LEVEL_LAG_H)


def current_level(meas_col: pd.Series) -> float:
    """Return the 95 % quantile of the last 365 days, NaN with fewer than 60 days."""
    tail = meas_col.dropna().iloc[-LEVEL_WINDOW_H:]
    return float(tail.quantile(LEVEL_QUANTILE)) if len(tail) >= LEVEL_MIN_H else float("nan")


def month_start(day: Date) -> Date:
    """Return the first day of the month of ``day``."""
    return day.replace(day=1)


def week_start(day: Date) -> Date:
    """Return the Monday of the week of ``day``."""
    return day - Duration(days=day.weekday())


def preload() -> None:
    """Import scikit-learn in the calling (event loop) thread before background threads load it lazily."""
    from sklearn.ensemble import HistGradientBoostingRegressor  # noqa: F401


def _gbm() -> Any:
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(**GBM_PARAMS)


# ------------------------------ stage A: weather -> load/wind/PV ---------------------------
class StageA:
    """One gradient boosting model per lead day K and target, trained again every month (growing window).

    ``models[(m0, K, target)]``; ``m0`` = first day of the month. Trained with the rows known at 13:00 local time
    on the first day of the month by the leak rule (measurement and weather run).
    """

    def __init__(self, load_error_weight: Optional[dict[int, float]] = LOAD_ERROR_WEIGHT) -> None:
        """Create empty stage A models; ``load_error_weight`` weighs the load error per target day n.

        ``None`` disables the load correction.
        """
        self.models: dict[tuple[Date, int, str], object] = {}
        self.audit: list[dict] = []
        self.load_error_weight = load_error_weight

    # -- Training --
    def has_month(self, m0: Date) -> bool:
        """Return whether the models of the month ``m0`` exist."""
        return (m0, WEATHER_LEADS[0], STAGE_A_TARGETS[0]) in self.models

    def train_month(self, inputs: Inputs, m0: Date) -> None:
        """Train the models of the month ``m0`` on the rows known at its issue time."""
        cutoff = issue_time(m0)
        ma = measurement_available_at(inputs.meas.index)
        meas = inputs.meas[np.asarray(ma <= cutoff)]
        levels = pd.DataFrame({c: rolling_level(meas[c]) for c in STAGE_A_TARGETS})
        cal_all = calendar_features(meas.index)
        # Published at once: a forecast may run meanwhile, see `has_month`.
        models: dict[tuple[Date, int, str], object] = {}
        for K in WEATHER_LEADS:
            w = inputs.weather[K]
            w = w[np.asarray(weather_available_at(w.index, K) <= cutoff)]
            idx = meas.index.intersection(w.index)
            for tgt in STAGE_A_TARGETS:
                key = (m0, K, tgt)
                y = meas.loc[idx, tgt]
                ok = y.notna().to_numpy()
                if ok.sum() < MIN_TRAIN_ROWS:
                    models[key] = None
                    continue
                ids = idx[ok]
                X = pd.concat([w.loc[ids], cal_all.loc[ids]], axis=1)
                X["level"] = levels[tgt].reindex(ids).to_numpy()
                models[key] = _gbm().fit(X, y[ok])
                self.audit.append(
                    dict(
                        month=m0,
                        K=K,
                        target=tgt,
                        cutoff=cutoff,
                        rows=len(ids),
                        max_meas_avail=measurement_available_at(ids).max(),
                        max_weather_avail=weather_available_at(ids, K).max(),
                    )
                )
        self.models.update(models)

    def export_month(self, m0: Date) -> dict:
        """Return the models of the month ``m0`` for storing."""
        return {k: v for k, v in self.models.items() if k[0] == m0}

    def import_month(self, state: dict) -> None:
        """Add stored models."""
        self.models.update(state)

    def drop_months_before(self, m0: Date) -> None:
        """Drop the models of the months before ``m0``."""
        self.models = {k: v for k, v in self.models.items() if k[0] >= m0}

    # -- forecast --
    def _predict(self, k: Knowledge, m0: Date, hours: pd.DatetimeIndex, K: int) -> pd.DataFrame:
        w = k.weather[K].reindex(hours)
        cal = calendar_features(hours)
        out = {}
        for tgt in STAGE_A_TARGETS:
            mdl = self.models.get((m0, K, tgt))
            if mdl is None:
                out[tgt] = np.full(len(hours), np.nan)
                continue
            X = pd.concat([w, cal], axis=1)
            X["level"] = current_level(k.meas[tgt])
            out[tgt] = mdl.predict(X)  # type: ignore[attr-defined]
        df = pd.DataFrame(out, index=hours)
        # Solar generation cannot be negative. Apply the same physical bound to
        # the D+1 anchor and every forecast/error-history reconstruction.
        # NaN remains NaN; the saved monthly GBMs and their training are unchanged.
        df["pv_mw"] = df["pv_mw"].clip(lower=0.0)
        df.loc[w.isna().all(axis=1).to_numpy(), :] = np.nan  # no weather -> no forecast
        return df

    def load_error(self, k: Knowledge, m0: Date) -> float:
        """Return the mean load error (measurement minus model, MW) of the last 24 known measured hours.

        The monthly model ``m0`` computes the reference hours with the lead ``weather_lead(1)`` and the same features as
        ``_predict``. The result is 0.0 for a missing model, measurements that are too old (latest hour older than the
        issue time minus ``LOAD_ERROR_MAX_AGE_H``), fewer than ``LOAD_ERROR_MIN_HOURS`` hours with measurement and model,
        or a non-finite result; otherwise it is bounded to ``±LOAD_ERROR_LIMIT_MW``. Never raises.
        """
        try:
            mdl = self.models.get((m0, weather_lead(1), "load_mw"))
            load = k.meas["load_mw"].dropna().iloc[-24:]
            if mdl is None or load.empty:
                return 0.0
            if load.index.max() < k.issue_utc - pd.Timedelta(hours=LOAD_ERROR_MAX_AGE_H):
                return 0.0
            hours = pd.DatetimeIndex(load.index)
            w = k.weather[weather_lead(1)].reindex(hours)
            X = pd.concat([w, calendar_features(hours)], axis=1)
            X["level"] = current_level(k.meas["load_mw"])
            model = pd.Series(mdl.predict(X), index=hours)  # type: ignore[attr-defined]
            ok = (load.notna() & model.notna() & ~w.isna().all(axis=1)).to_numpy()
            if int(ok.sum()) < LOAD_ERROR_MIN_HOURS:
                return 0.0
            err = float((load[ok] - model[ok]).mean())
            if not np.isfinite(err):
                return 0.0
            return float(np.clip(err, -LOAD_ERROR_LIMIT_MW, LOAD_ERROR_LIMIT_MW))
        except Exception:  # noqa: BLE001 - the correction must never abort a forecast
            return 0.0

    def predict(
        self,
        k: Knowledge,
        inputs: Optional[Inputs] = None,
        auto_train: bool = False,
        month: Optional[Date] = None,
    ) -> pd.DataFrame:
        """Predict load, wind and PV for D+1 (K=3, n=1) and D+2..D+5 (K=N+1).

        The load forecast carries the load correction ``load_error_weight[n] * load_error``
        (see ``load_error``); its value is in ``attrs["load_error_mw"]`` (0.0 without correction).

        Args:
            k: The knowledge of day D.
            inputs: The raw data, needed to train a missing month.
            auto_train: Train a missing monthly model.
            month: The monthly model (default: the month of D; in operation also the month before, to bridge).

        Returns:
            Index the hours; columns the targets, ``resid_mw``, ``n`` and ``K``.

        Raises:
            MissingModel: The monthly model is not trained.
        """
        m0 = month or month_start(k.day)
        if not self.has_month(m0):
            if not auto_train or inputs is None:
                raise MissingModel(f"no stage A model for {m0}")
            self.train_month(inputs, m0)
        parts = []
        h1 = local_day_hours(k.day + Duration(days=1))
        for n, hours in [(1, h1)] + [(n, k.target_hours(n)) for n in TARGET_DAYS]:
            K = weather_lead(n)
            df = self._predict(k, m0, hours, K)
            df["n"], df["K"] = n, K
            parts.append(df)
        out = pd.concat(parts)
        weights = self.load_error_weight
        load_error = 0.0 if weights is None else self.load_error(k, m0)
        if weights is not None and load_error != 0.0:
            factor = np.array([weights.get(int(n), 0.0) for n in out["n"]], dtype=float)
            out["load_mw"] = out["load_mw"] + factor * load_error
        out.attrs["load_error_mw"] = load_error
        out["resid_mw"] = out["load_mw"] - out["wind_on_mw"] - out["wind_off_mw"] - out["pv_mw"]
        return out


class MissingModel(RuntimeError):
    """The monthly model needed is not trained (yet)."""


# ------------------------------ stage B: price curve and anchor ----------------------------
def _curve_X(resid_mw: np.ndarray, idx: pd.Index) -> pd.DataFrame:
    cal = calendar_features(idx)
    return pd.DataFrame(
        {
            "resid_gw": np.asarray(resid_mw, dtype=float) / 1000.0,
            "hour": cal["hour"].to_numpy(),
            "weekend": ((cal["dow"] >= 5) | (cal["holiday"] > 0)).astype(float).to_numpy(),
        },
        index=idx,
    )


def _knee_base(
    resid_mw: np.ndarray, price: np.ndarray, knee_quantile: float, base_quantile: float
) -> Optional[tuple[float, float]]:
    """Return knee (MW) and base price (ct/kWh) of a learning window, None if it is too small.

    The knee is the ``knee_quantile`` of the residual load; the base price is the median price of
    the hours with a residual load between ``base_quantile`` and the knee (at least
    ``TAIL_MIN_BASE_ROWS`` hours, base price > 0).
    """
    knee = float(np.quantile(resid_mw, knee_quantile))
    band = (resid_mw >= float(np.quantile(resid_mw, base_quantile))) & (resid_mw <= knee)
    if band.sum() < TAIL_MIN_BASE_ROWS:
        return None
    base = float(np.median(price[band]))
    return (knee, base) if base > 0.0 else None


def tail_line(
    resid_mw: pd.Series,
    price: pd.Series,
    w0: Date,
    knee_quantile: float,
    base_quantile: float,
) -> tuple[float, float]:
    """Return intercept and growth (1/GW) of ``ln(price / base price)`` above the knee before ``w0``.

    For each earlier Monday ``w`` with a full learning window (8 weeks before it), ``_knee_base``
    gives knee and base price. The hours of the week from ``w`` with a residual load above the
    knee and a price above 1 ct/kWh give the points ``x`` = distance to the knee in GW and
    ``y = ln(price / base price)``. Over all weeks together ``growth = cov(x, y) / var(x)``
    limited to ``[0, CURVE_TAIL_GROWTH_MAX]`` and ``intercept = mean(y) - growth * mean(x)``.
    Returns ``(0.0, 0.0)`` when the history is too short.
    """
    df = (
        pd.concat([resid_mw.rename("r"), price.rename("p")], axis=1, join="inner")
        .dropna()
        .sort_index()
    )
    df = df[df.index < local_midnight_utc(w0)]
    if df.empty:
        return 0.0, 0.0
    idx = pd.DatetimeIndex(df.index)
    r = df["r"].to_numpy(dtype=float)
    p = df["p"].to_numpy(dtype=float)
    span = Duration(days=7 * CURVE_WEEKS)
    first = week_start(to_datetime(idx[0], in_timezone=TZ_LOCAL).date()) + span
    # Step through the market weeks; a difference of dates would miss a week across a change.
    mondays: list[Date] = []
    monday = first
    while monday < w0:
        mondays.append(monday)
        monday += Duration(days=7)
    if not mondays:
        return 0.0, 0.0
    days = [mondays[0] - span + Duration(days=7 * i) for i in range(CURVE_WEEKS + len(mondays) + 1)]
    cut = dict(zip(days, idx.searchsorted(pd.DatetimeIndex([local_midnight_utc(d) for d in days]))))
    xs: list[np.ndarray] = []
    ys: list[np.ndarray] = []
    for w in mondays:
        lo, mid, hi = cut[w - span], cut[w], cut[w + Duration(days=7)]
        if mid - lo < MIN_CURVE_ROWS:
            continue
        kb = _knee_base(r[lo:mid], p[lo:mid], knee_quantile, base_quantile)
        if kb is None:
            continue
        over = (r[mid:hi] > kb[0]) & (p[mid:hi] > 1.0)
        xs.append((r[mid:hi][over] - kb[0]) / 1000.0)
        ys.append(np.log(p[mid:hi][over] / kb[1]))
    if not xs:
        return 0.0, 0.0
    x = np.concatenate(xs)
    y = np.concatenate(ys)
    if len(x) < TAIL_MIN_ROWS or float(np.var(x)) <= 0.0:
        return 0.0, 0.0
    growth = min(max(float(np.cov(x, y, ddof=0)[0, 1] / np.var(x)), 0.0), CURVE_TAIL_GROWTH_MAX)
    return float(np.mean(y) - growth * np.mean(x)), growth


class TailCurve:
    """Price curve with an upper branch: the tree up to the knee, above it never below its own line.

    For a residual load ``r > knee_gw`` the curve is
    ``max(tree(r), base * exp(intercept + growth * (r - knee_gw)))``; the line does not depend on
    hour or weekday. Below the knee the tree is unchanged (``predict_tree`` returns it everywhere).
    The curve is monotone in the residual load and nowhere below the tree.
    """

    def __init__(
        self, tree: Any, knee_gw: float, base: float, intercept: float, growth: float
    ) -> None:
        """Wrap a fitted tree with the line of the upper branch."""
        self.tree = tree
        self.knee_gw = float(knee_gw)
        self.base = float(base)
        self.intercept = float(intercept)
        self.growth = float(growth)

    def predict_tree(self, X: pd.DataFrame) -> np.ndarray:
        """Return the plain tree prices in ct/kWh for the rows of ``X`` (see ``_curve_X``)."""
        return np.asarray(self.tree.predict(X), dtype=float)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        """Return the prices in ct/kWh for the rows of ``X`` (see ``_curve_X``)."""
        out = self.predict_tree(X)
        r = X["resid_gw"].to_numpy(dtype=float)
        over = (r > self.knee_gw) & (self.growth > 0.0)
        if over.any():
            line = self.base * np.exp(self.intercept + self.growth * (r[over] - self.knee_gw))
            out[over] = np.maximum(out[over], line)
        return out


class PriceCurve:
    """Price = f(residual load, hour, weekend/holiday), fitted every Monday on the last 8 weeks.

    The price is monotonic in the residual load. Above the knee ``tail_knee_quantile`` of the
    residual load in the learning window a curved upper branch continues the curve
    (``TailCurve``, its own line from base price, intercept and growth according to ``tail_line``
    with ``tail_base_quantile``); ``tail_knee_quantile=None`` gives the plain tree as before.
    ``anchor_normal_quantile`` sets the threshold of ``anchor_threshold`` (None: no threshold).
    """

    def __init__(
        self,
        tail_knee_quantile: Optional[float] = CURVE_TAIL_KNEE_QUANTILE,
        tail_base_quantile: float = CURVE_TAIL_BASE_QUANTILE,
        anchor_normal_quantile: Optional[float] = ANCHOR_NORMAL_QUANTILE,
    ) -> None:
        """Create the weekly curves; ``tail_knee_quantile=None`` disables the upper branch."""
        self.curves: dict[Date, object] = {}
        self.thresholds: dict[Date, float] = {}
        self.anchor_normal_quantile = anchor_normal_quantile
        self.tail_knee_quantile = tail_knee_quantile
        self.tail_base_quantile = tail_base_quantile

    def curve(self, inputs: Inputs, day: Date) -> Any:
        """Return the price curve of the week of ``day``, None with too few rows."""
        from sklearn.ensemble import HistGradientBoostingRegressor

        w0 = week_start(day)
        if w0 in self.curves:
            return self.curves[w0]
        cutoff = issue_time(w0)
        ma = measurement_available_at(inputs.meas.index)
        known = inputs.meas[np.asarray(ma <= cutoff)]
        meas = known[known.index >= local_midnight_utc(w0 - Duration(days=7 * CURVE_WEEKS))]
        resid = meas["load_mw"] - meas["wind_on_mw"] - meas["wind_off_mw"] - meas["pv_mw"]
        pa = price_available_at(inputs.price.index)
        known_price = inputs.price[np.asarray(pa <= cutoff)]
        price = known_price.reindex(meas.index)
        ok = (resid.notna() & price.notna()).to_numpy()
        if ok.sum() < MIN_CURVE_ROWS:
            self.curves[w0] = None
            return None
        ids = meas.index[ok]
        mdl: Any = HistGradientBoostingRegressor(**CURVE_PARAMS, monotonic_cst=[1, 0, 0])
        mdl.fit(_curve_X(resid[ok].to_numpy(), ids), price[ok])
        if self.anchor_normal_quantile is not None:
            self.thresholds[w0] = float(
                np.quantile(resid[ok].to_numpy(), self.anchor_normal_quantile)
            )
        if self.tail_knee_quantile is not None:
            kb = _knee_base(
                resid[ok].to_numpy(),
                price[ok].to_numpy(),
                self.tail_knee_quantile,
                self.tail_base_quantile,
            )
            intercept, growth = tail_line(
                known["load_mw"] - known["wind_on_mw"] - known["wind_off_mw"] - known["pv_mw"],
                known_price,
                w0,
                self.tail_knee_quantile,
                self.tail_base_quantile,
            )
            if kb is not None and growth > 0.0:
                mdl = TailCurve(mdl, kb[0] / 1000.0, kb[1], intercept, growth)
        self.curves[w0] = mdl
        return mdl

    def price_from_resid(
        self, inputs: Inputs, day: Date, resid: pd.Series, tail: bool = True
    ) -> pd.Series:
        """Return the price (ct/kWh) of a residual load series (MW); NaN without a curve.

        ``tail=False`` gives the plain tree without the upper branch.
        """
        mdl = self.curve(inputs, day)
        if mdl is None:
            return pd.Series(np.nan, index=resid.index)
        ok = resid.notna().to_numpy()
        out = np.full(len(resid), np.nan)
        if ok.any():
            predict = mdl.predict_tree if (not tail and isinstance(mdl, TailCurve)) else mdl.predict
            out[ok] = predict(_curve_X(resid.to_numpy()[ok], resid.index[ok]))
        return pd.Series(out, index=resid.index)

    def anchor_threshold(self, inputs: Inputs, day: Date) -> Optional[float]:
        """Return the residual load threshold (MW) between normal and scarcity hours of the anchor.

        It is the ``anchor_normal_quantile`` quantile of the residual load in the learning window
        of the curve (the rows the curve learns from). None if the quantile is None or the curve
        of that week is missing.
        """
        if self.curve(inputs, day) is None:
            return None
        return self.thresholds.get(week_start(day))

    def drop_weeks_before(self, w0: Date) -> None:
        """Drop the curves of the weeks before ``w0``."""
        self.curves = {k: v for k, v in self.curves.items() if k >= w0}
        self.thresholds = {k: v for k, v in self.thresholds.items() if k >= w0}


@dataclass
class DayForecast:
    """Result of an issue day: prices (ct/kWh) and residual load forecast per target hour D+2..D+5.

    ``offset`` is the undamped anchor over all known D+1 hours. The fields after ``anchor_hours``
    describe the anchor from normal hours; ``anchor_forecast`` always sets them, they are only
    None on a hand-built instance. The adjustment of each target hour is ``DAMPING[n] * offset``
    for scarcity hours and ``DAMPING[n] * offset_normal`` for normal hours.
    """

    day: Date
    point: pd.Series  # ct/kWh, index = all target hours
    resid_hat: pd.Series  # MW, index = all target hours
    offset: float  # anchor over all known D+1 hours (undamped), ct/kWh
    anchor_hours: int  # number of hours of D+1 the anchor was built from
    # Undamped anchor over normal D+1 hours, ct/kWh (equals ``offset`` without threshold).
    offset_normal: Optional[float] = None
    # Number of normal D+1 hours (all of them without threshold).
    anchor_hours_normal: Optional[int] = None
    # Residual load between normal and scarcity hours, MW; None: rule off.
    threshold_mw: Optional[float] = None
    # ct/kWh actually added to the curve price, indexed by target hour.
    adjustment: Optional[pd.Series] = None


def anchor_forecast(
    k: Knowledge,
    sa: pd.DataFrame,
    base_all: pd.Series,
    d1: pd.Series,
    threshold_mw: Optional[float] = None,
) -> DayForecast:
    """Anchor the curve prices at the known price level of D+1, damped per lead day.

    ``d1`` is the curve forecast for D+1 (the plain tree, without the upper branch). Without
    ``threshold_mw`` every target hour gets ``DAMPING[n] * offset`` with the offset over all
    known D+1 hours. With ``threshold_mw`` (residual load in MW) a second offset is measured only
    over the D+1 hours whose forecast residual load is below the threshold; it is 0.0 with fewer
    than ``ANCHOR_NORMAL_MIN_HOURS`` such hours or when the anchor over all hours is off (fewer
    than 20 hours). Target hours below the threshold get the damped normal offset, the others the
    damped offset over all hours.

    Args:
        k: The knowledge of day D.
        sa: The stage A prediction.
        base_all: The curve prices of the target hours.
        d1: The curve prices of D+1.
        threshold_mw: Residual load between normal and scarcity hours; None for one offset.

    Returns:
        The day forecast.
    """
    base = base_all
    actual = k.price.reindex(d1.index)
    diff = (actual - d1).dropna()
    anchored = len(diff) >= 20
    offset = float(diff.mean()) if anchored else 0.0
    targets = k.all_target_hours()
    vals = base.reindex(targets).to_numpy().copy()
    ns = np.concatenate([np.full(len(k.target_hours(n)), n) for n in TARGET_DAYS])
    damping = np.array([DAMPING[int(n)] for n in ns])
    resid = sa.loc[sa["n"] >= 2, "resid_mw"].reindex(targets)
    offset_normal, hours_normal = offset, len(diff)
    if threshold_mw is None:
        adjustment = damping * offset
    else:
        r1 = sa.loc[sa["n"] == 1, "resid_mw"].reindex(diff.index)
        normal = (r1 < threshold_mw).to_numpy()
        hours_normal = int(normal.sum())
        offset_normal = (
            float(diff[normal].mean())
            if anchored and hours_normal >= ANCHOR_NORMAL_MIN_HOURS
            else 0.0
        )
        adjustment = damping * np.where((resid < threshold_mw).to_numpy(), offset_normal, offset)
    vals = vals + adjustment
    return DayForecast(
        day=k.day,
        point=pd.Series(vals, index=targets),
        resid_hat=resid,
        offset=offset,
        anchor_hours=int(len(diff)),
        offset_normal=offset_normal,
        anchor_hours_normal=hours_normal,
        threshold_mw=threshold_mw,
        adjustment=pd.Series(adjustment, index=targets),
    )


def forecast_day(
    inputs: Inputs,
    k: Knowledge,
    stage_a: StageA,
    curve: PriceCurve,
    auto_train: bool = False,
    month: Optional[Date] = None,
) -> DayForecast:
    """Forecast ``kurve_anker`` of issue day D: curve(residual load) + damped level offset of the known price of D+1.

    Args:
        inputs: All raw data.
        k: The knowledge of day D.
        stage_a: The stage A models.
        curve: The price curves.
        auto_train: Train a missing monthly model.
        month: The monthly model (default: the month of D).

    Returns:
        The day forecast.
    """
    sa = stage_a.predict(k, inputs, auto_train=auto_train, month=month)
    p = curve.price_from_resid(inputs, k.day, sa["resid_mw"])
    # The offset is a pure level shift: it is formed against the tree without the upper branch
    # for D+1, while the target hours get the full curve (with the branch).
    d1 = curve.price_from_resid(inputs, k.day, sa.loc[sa["n"] == 1, "resid_mw"], tail=False)
    # The threshold between normal and scarcity hours, see ``anchor_forecast``.
    return anchor_forecast(
        k, sa, p[sa["n"] >= 2], d1, threshold_mw=curve.anchor_threshold(inputs, k.day)
    )


# ------------------------------ uncertainty U2 ----------------------------------------------
def hour_keys(t: pd.DatetimeIndex) -> pd.DataFrame:
    """Return (local hour, k-th occurrence of that local hour on the local day) per UTC hour (25-hour days)."""
    loc = t.tz_convert(TZ_LOCAL)
    df = pd.DataFrame({"date": loc.date, "hour": loc.hour}, index=range(len(t)))
    df["occ"] = df.groupby(["date", "hour"]).cumcount()
    return df[["hour", "occ"]]


def target_keys(k: Knowledge) -> list[tuple[int, int, int]]:
    """Return (n, local hour, occurrence) of every target hour of D+2..D+5."""
    keys: list[tuple[int, int, int]] = []
    for n in TARGET_DAYS:
        hk = hour_keys(k.target_hours(n))
        keys += [(n, int(h), int(o)) for h, o in zip(hk["hour"], hk["occ"])]
    return keys


def error_record(inputs: Inputs, curve: PriceCurve, fc: DayForecast) -> Optional[dict]:
    """Return the errors of an earlier issue day D', only if all its target days are completely known.

    e_r = actual residual load - forecast; e_p = actual price - curve(actual residual load) - anchor remainder
    (price remainder).

    Args:
        inputs: All raw data.
        curve: The price curves.
        fc: The forecast of issue day D'.

    Returns:
        The error record, None if a target day is incomplete.
    """
    idx = fc.point.index
    meas = inputs.meas.reindex(idx)
    act_resid = meas["load_mw"] - meas["wind_on_mw"] - meas["wind_off_mw"] - meas["pv_mw"]
    act_price = inputs.price.reindex(idx)
    f_act = curve.price_from_resid(inputs, fc.day, act_resid)
    f_hat = curve.price_from_resid(inputs, fc.day, fc.resid_hat)
    delta = fc.point - f_hat
    e_r = act_resid - fc.resid_hat
    e_p = act_price - f_act - delta
    rec: dict = {"day": fc.day.isoformat(), "n": {}}
    for n in TARGET_DAYS:
        hrs = local_day_hours(fc.day + Duration(days=n))
        er, ep = e_r.reindex(hrs), e_p.reindex(hrs)
        ok = er.notna() & ep.notna()
        if len(hrs) < 23 or not bool(ok.all()):
            return None
        hk = hour_keys(hrs)
        rec["n"][str(n)] = {
            "hour": [int(x) for x in hk["hour"]],
            "occ": [int(x) for x in hk["occ"]],
            "e_r": [float(x) for x in er],
            "e_p": [float(x) for x in ep],
        }
    return rec


def _align(rec: dict, keys: list[tuple[int, int, int]], field: str) -> np.ndarray:
    table = {}
    for n, d in rec["n"].items():
        for h, o, v in zip(d["hour"], d["occ"], d[field]):
            table[(int(n), h, o)] = v
    out = np.zeros(len(keys))
    for i, (n, h, o) in enumerate(keys):
        v = table.get((n, h, o))
        if v is None:
            v = table.get((n, h, 0), 0.0)  # 25-hour day: second occurrence -> first; else 0
        out[i] = v
    return out


def usable_records(records: dict[str, dict], day: Date) -> list[dict]:
    """Return the earlier issue days D' usable as a whole on D.

    All target days are measured (D'+5 <= D-1) and D' >= D-120.
    """
    out = []
    for d_s, rec in records.items():
        d = parse_day(d_s)
        if d >= day - Duration(days=WINDOW_DAYS) and d + Duration(
            days=max(TARGET_DAYS)
        ) <= day - Duration(days=1):
            out.append(rec)
    return sorted(out, key=lambda r: r["day"])


def daily_means(price: pd.Series) -> pd.Series:
    """Return the daily mean per local day (only days with >= 23 hours), indexed by date."""
    loc = price.copy()
    local_index = pd.DatetimeIndex(loc.index).tz_convert(TZ_LOCAL)
    loc.index = local_index
    g = loc.groupby(local_index.date)
    m = g.mean()[g.count() >= 23]
    m.index = pd.Index(m.index)
    return m


def level_asof(dm: pd.Series, last_day: Date) -> float:
    """Return the mean of the daily means of the 28 local days up to ``last_day`` (known days only).

    NaN with fewer than 20 days.
    """
    days = [last_day - Duration(days=i) for i in range(LEVEL_DAYS)]
    v = dm.reindex(days).dropna()
    return float(max(v.mean(), LEVEL_FLOOR)) if len(v) >= LEVEL_MIN_DAYS else float("nan")


def residual_scenarios(
    inputs: Inputs,
    k: Knowledge,
    curve: PriceCurve,
    fc: DayForecast,
    records: dict[str, dict],
    level_scale: bool = True,
) -> np.ndarray:
    """Return the price scenarios S x H (ct/kWh) of U3 (``level_scale=True``) or U2.

    The residual load errors of earlier days pass through the current curve, plus the price remainder; with U3
    the price remainder of an earlier day D' is scaled by clip(L_D / L_D', 0.5, 2.5) (L = mean of the daily
    means of the 28 days up to D+1 or D'+1, both known on D).

    Args:
        inputs: All raw data.
        k: The knowledge of day D.
        curve: The price curves.
        fc: The forecast of day D.
        records: The error history.
        level_scale: Scale the price remainders by the price level (U3).

    Returns:
        The scenarios.

    Raises:
        ValueError: Too few usable error days.
    """
    recs = usable_records(records, k.day)
    if len(recs) < MIN_DAYS:
        raise ValueError(f"only {len(recs)} usable error days ({MIN_DAYS} needed)")
    keys = target_keys(k)
    idx = fc.point.index
    r_hat = fc.resid_hat
    f_now = curve.price_from_resid(inputs, k.day, r_hat)
    delta = (fc.point - f_now).to_numpy()
    e_r = np.vstack([_align(r, keys, "e_r") for r in recs])
    e_p = np.vstack([_align(r, keys, "e_p") for r in recs])
    if level_scale:
        dm = daily_means(k.price)
        l_now = level_asof(dm, k.day + Duration(days=1))
        g = np.array([level_asof(dm, parse_day(r["day"]) + Duration(days=1)) for r in recs])
        g = np.where(np.isfinite(g) & np.isfinite(l_now), l_now / g, 1.0)
        e_p = e_p * np.clip(g, *SCALE_CLIP)[:, None]
    S, H = e_r.shape
    idx_rep = idx.append([idx] * (S - 1)) if S > 1 else idx
    resid_s = pd.Series((r_hat.to_numpy()[None, :] + e_r).ravel(), index=idx_rep)
    price_s = curve.price_from_resid(inputs, k.day, resid_s).to_numpy().reshape(S, H)
    return price_s + delta[None, :] + e_p


def scenario_quantiles(scen: np.ndarray) -> np.ndarray:
    """Return the Q x H quantiles (10/25/50/75/90 %) of the scenarios."""
    return np.quantile(scen, QUANTILES, axis=0)
