"""Characterization of the residual-load price model on synthetic, offline data.

The model core (stage A, price curve, anchor, error history, U3 scenarios), the calibration of the
quantiles, the price revision and the provider's use of the model are run on a synthetic world:
eight months of hourly load, wind, PV and price with a weather forecast per lead day. The outputs
are compared with ``tests/testdata/elecpriceresidualload_golden.json``. The test pins the behaviour
of the provider as it came from the OHMRAKEL42 snapshot, so that refactorings (such as the move to
``datetimeutil``) are shown not to change its prices.

A missing or differing golden file is written as ``new_elecpriceresidualload_golden.json``; the
failure message gives the command to accept it.
"""

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from akkudoktoreos.core.coreabc import get_ems
from akkudoktoreos.prediction import elecpricecalibration as calibration
from akkudoktoreos.prediction import elecpriceresidualloadcore as core
from akkudoktoreos.prediction.elecprice import ElecPriceCommonSettings
from akkudoktoreos.prediction.elecpriceresidualload import ElecPriceResidualLoad
from akkudoktoreos.prediction.elecpriceresidualloadengine import (
    BASIS_VERSION,
    ForecastOutcome,
    ResidualLoadEngine,
)
from akkudoktoreos.prediction.elecpricerevision import FEATURES
from akkudoktoreos.utils.datetimeutil import to_datetime, to_duration

DIR_TESTDATA = Path(__file__).absolute().parent / "testdata"
GOLDEN = DIR_TESTDATA / "elecpriceresidualload_golden.json"
NEW_GOLDEN = DIR_TESTDATA / "new_elecpriceresidualload_golden.json"
ZONE = "Europe/Berlin"
# Model day D (issue at 13:00 local); the day before is issued first, so D revises it.
MODEL_DAY = to_datetime("2026-01-10", in_timezone=ZONE).date()
PREVIOUS_DAY = MODEL_DAY - to_duration("1 day")
WORLD_START = "2025-06-01T00:00:00Z"
WORLD_END = "2026-01-20T00:00:00Z"
# Floats are compared with this relative tolerance: the gradient boosting runs on other CPUs too.
REL_TOLERANCE = 1e-9


# ---------------------------------------------------------------------------------------
# The synthetic world


def synthetic_world(seed: int = 0) -> tuple[pd.DataFrame, dict[int, pd.DataFrame]]:
    """Hourly SMARD-like frame (price EUR/MWh, MW) and weather forecasts per lead day."""
    rng = np.random.default_rng(seed)
    index = pd.date_range(WORLD_START, WORLD_END, freq="1h", inclusive="left")
    count = len(index)
    local = index.tz_convert(ZONE)
    hour = local.hour.to_numpy()
    day_of_year = local.day_of_year.to_numpy()
    season = np.cos(2 * np.pi * (day_of_year - 172) / 365.25)  # 1 at midsummer

    def ar1(phi: float, scale: float) -> np.ndarray:
        values = np.zeros(count)
        noise = rng.normal(0.0, scale, count)
        for i in range(1, count):
            values[i] = phi * values[i - 1] + noise[i]
        return values

    wind = np.clip(0.4 + ar1(0.97, 0.05), 0.0, 1.0)
    wind_sea = np.clip(0.5 + 0.8 * (wind - 0.4) + ar1(0.9, 0.03), 0.0, 1.0)
    cloud = np.clip(0.5 + ar1(0.95, 0.06), 0.0, 1.0)
    daylight = np.clip(np.sin(np.pi * (hour - 6 + 2 * season) / (12 + 4 * season)), 0.0, None)
    sun = daylight * (1.0 - 0.7 * cloud) * (0.6 + 0.4 * season)
    temperature = 10.0 + 9.0 * season + 4.0 * daylight + rng.normal(0.0, 1.0, count)
    weekend = (local.day_of_week.to_numpy() >= 5).astype(float)

    load = (
        52000.0
        + 9000.0 * np.clip(np.sin(np.pi * (hour - 5) / 16), 0.0, None)
        - 6000.0 * weekend
        - 150.0 * temperature
        + rng.normal(0.0, 800.0, count)
    )
    wind_on = 45000.0 * wind**2 + rng.normal(0.0, 600.0, count)
    wind_off = 7000.0 * wind_sea**2 + rng.normal(0.0, 200.0, count)
    pv = np.clip(48000.0 * sun + rng.normal(0.0, 300.0, count), 0.0, None)
    residual = load - wind_on - wind_off - pv
    price_ct = 2.0 + 0.00022 * residual + rng.normal(0.0, 0.6, count)

    smard = pd.DataFrame(
        {
            "price_eur_mwh": price_ct * 10.0,
            "load_mw": load,
            "wind_on_mw": wind_on,
            "wind_off_mw": wind_off,
            "pv_mw": pv,
        },
        index=index,
    )

    weather: dict[int, pd.DataFrame] = {}
    latent = {
        "wind_speed_100m": lambda: 2.0 + 14.0 * wind,
        "wind_speed_10m": lambda: 1.0 + 8.0 * wind,
        "shortwave_radiation": lambda: 900.0 * sun,
        "temperature_2m": lambda: temperature,
        "cloud_cover": lambda: 100.0 * cloud,
    }
    for lead in core.WEATHER_LEADS:
        columns: dict[str, np.ndarray] = {}
        for point, _, _ in core.WEATHER_POINTS:
            for variable in core.WEATHER_VARS:
                base = latent[variable]()
                if variable == "wind_speed_100m" and point.startswith("woff"):
                    base = 2.0 + 16.0 * wind_sea
                spread = 0.04 * lead * (np.abs(base).mean() + 1.0)
                columns[f"{point}__{variable}"] = base + rng.normal(0.0, spread, count)
        weather[lead] = pd.DataFrame(columns, index=index)[core.weather_columns()]
    return smard, weather


def known_hourly_price(smard: pd.DataFrame, last_local_day: Any) -> pd.Series:
    """Hourly prices in ct/kWh published up to the end of ``last_local_day``."""
    end = core.local_midnight_utc(last_local_day + to_duration("1 day"))
    price = smard["price_eur_mwh"] / 10.0
    return price[price.index < end].rename("price_ct")


# ---------------------------------------------------------------------------------------
# Running the model


class Clock:
    """The engine's clock, set per issue."""

    def __init__(self) -> None:
        self.now = pd.Timestamp("2000-01-01T00:00Z")

    def __call__(self) -> pd.Timestamp:
        return self.now

    def issue(self, day: Any, minute: int = 30) -> None:
        """Set the clock to 13:<minute> local time of ``day``."""
        self.now = core.issue_time(day) + pd.Timedelta(minutes=minute)


def no_network(url: str, params: Any = None) -> bytes:
    raise AssertionError(f"The characterization must not fetch {url}.")


def revision_weights(monday: Any) -> dict[str, Any]:
    """Deterministic weights of the price revision for every horizon and feature set."""
    models: dict[str, dict[str, Any]] = {}
    for horizon in (2, 3, 4, 5):
        models[str(horizon)] = {}
        for name, columns in FEATURES.items():
            coef = [0.002 * ((i % 7) - 3) / horizon for i in range(len(columns))]
            models[str(horizon)][name] = {"intercept": 0.05 * horizon, "coef": coef}
    return {"week": monday.isoformat(), "models": models}


def prepare_engine(
    folder: Path, smard: pd.DataFrame, weather: dict[int, pd.DataFrame], clock: Clock
) -> tuple[ResidualLoadEngine, list[Any]]:
    """An engine with the world in its cache, trained models, error history and calibration."""
    engine = ResidualLoadEngine(folder, get=no_network, clock=clock)
    engine._smard, engine._weather = smard, weather
    engine._loaded = True
    engine._weather_at = float("inf")  # the cached weather never needs a refresh
    kicks: list[Any] = []
    engine.kick = kicks.append  # type: ignore[method-assign,assignment]
    folder.mkdir(parents=True, exist_ok=True)

    inputs = engine.inputs()
    assert inputs is not None
    engine._ensure_month(inputs, core.month_start(MODEL_DAY))
    engine.extend_records(inputs, MODEL_DAY)

    # Raw quantile archive of 70 earlier issues around the realized price, calibration policy.
    price = inputs.price
    for back in range(6, 76):
        day = MODEL_DAY - to_duration(f"{back} days")
        hours = pd.DatetimeIndex(
            core.local_day_hours(day + to_duration("2 days")).append(
                [core.local_day_hours(day + to_duration(f"{n} days")) for n in (3, 4, 5)]
            )
        )
        center = price.reindex(hours).to_numpy()
        width = 1.0 + 0.1 * (back % 5)
        raw = [list(center + factor * width) for factor in (-2.0, -1.0, 0.0, 1.0, 2.0)]
        calibration.archive_raw(
            engine._calibration_archive,
            raw,
            list(hours),
            day,
            basis_version=BASIS_VERSION,
            model_month=core.month_start(day).strftime("%Y-%m"),
            issued_at=core.issue_time(day).isoformat(),
            origin="replay",
        )
    engine._calibration_archive_dirty = True
    engine._calibration_policy = {
        "basis_version": BASIS_VERSION,
        "mode": "additive",
        "window_days": 60,
        "outward_only": False,
    }

    revision = folder / "revision_v1"
    revision.mkdir(parents=True, exist_ok=True)
    for day in (PREVIOUS_DAY, MODEL_DAY):
        monday = day - to_duration(f"{day.weekday()} days")
        (revision / f"weights-{monday.isoformat()}.json").write_text(
            json.dumps(revision_weights(monday)), encoding="utf-8"
        )
    return engine, kicks


def outcome_dump(outcome: ForecastOutcome) -> dict[str, Any]:
    """The values of a forecast outcome, as JSON."""
    forecast = outcome.forecast
    return {
        "day": forecast.day.isoformat(),
        "hours_utc": [t.isoformat() for t in forecast.point.index],
        "point": forecast.point.tolist(),
        "resid_hat": forecast.resid_hat.tolist(),
        "offset": forecast.offset,
        "anchor_hours": forecast.anchor_hours,
        "model_month": outcome.model_month.isoformat(),
        "quantiles": None if outcome.quantiles is None else np.asarray(outcome.quantiles).tolist(),
        "uncertainty_reason": outcome.uncertainty_reason,
        "calibration": outcome.calibration,
        "revision": outcome.revision,
    }


def jsonable(value: Any) -> Any:
    """Plain JSON values; NaN to None."""
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, (np.generic,)):
        return jsonable(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def assert_close(actual: Any, expected: Any, path: str = "") -> None:
    """Equal structure and strings, floats within ``REL_TOLERANCE``."""
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and set(actual) == set(expected), path
        for key in expected:
            assert_close(actual[key], expected[key], f"{path}/{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for i, (a, e) in enumerate(zip(actual, expected)):
            assert_close(a, e, f"{path}[{i}]")
    elif isinstance(expected, float) and not isinstance(expected, bool):
        assert actual == pytest.approx(expected, rel=REL_TOLERANCE, abs=REL_TOLERANCE), path
    else:
        assert actual == expected, path


@pytest.fixture
def fast_models(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fewer boosting iterations: the same code paths in a fraction of the time."""
    monkeypatch.setitem(core.GBM_PARAMS, "max_iter", 15)
    monkeypatch.setitem(core.CURVE_PARAMS, "max_iter", 15)


@pytest.mark.asyncio
async def test_the_model_gives_the_stored_prices(
    fast_models: None, config_eos: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Engine forecasts of two issue days and the prices the provider stores from them."""
    smard, weather = synthetic_world()
    clock = Clock()
    engine, kicks = prepare_engine(tmp_path / "engine", smard, weather, clock)

    result: dict[str, Any] = {
        "records": {
            "count": len(engine.records),
            "first": min(engine.records),
            "last": max(engine.records),
            "sample": engine.records[max(engine.records)],
        }
    }
    for name, day in (("previous", PREVIOUS_DAY), ("model", MODEL_DAY)):
        clock.issue(day)
        known = known_hourly_price(smard, day + to_duration("1 day"))
        outcome, reason = engine.forecast(day, known, day)
        assert outcome is not None, reason
        result[name] = outcome_dump(outcome)
    result["kicks"] = [str(day) for day in kicks]

    # The provider: known quarter-hour prices in its store, the engine above as its model.
    config_eos.elecprice = ElecPriceCommonSettings(provider="ElecPriceResidualLoad")
    config_eos.general.data_folder_path = tmp_path / "data"
    start = to_datetime(f"{MODEL_DAY.isoformat()}T13:00:00", in_timezone=ZONE)
    get_ems().set_start_datetime(start)
    provider = ElecPriceResidualLoad()
    provider._db_reset_state()
    published = known_hourly_price(smard, MODEL_DAY + to_duration("1 day"))
    published = published[published.index >= published.index.max() - pd.Timedelta(days=13)]
    quarter = published.reindex(
        pd.date_range(
            published.index.min(), published.index.max() + pd.Timedelta(minutes=45), freq="15min"
        ),
        method="ffill",
    )
    await provider.key_from_series("elecprice_marketprice_raw_wh", quarter / 1e5)
    provider.highest_orig_datetime = to_datetime(quarter.index.max().isoformat(), in_timezone=ZONE)
    clock.issue(MODEL_DAY, minute=45)
    monkeypatch.setattr(
        "akkudoktoreos.prediction.elecpriceresidualload.get_engine", lambda folder: engine
    )
    await provider._apply_model()
    stored = await provider.key_to_raw_series(
        key="elecprice_marketprice_raw_wh",
        start_datetime=provider.highest_orig_datetime.add(seconds=1),
        end_datetime=provider.highest_orig_datetime.add(days=5),
    )
    result["provider"] = {
        "stored_utc": [pd.Timestamp(t).tz_convert("UTC").isoformat() for t in stored.index],
        "stored_eur_per_wh": stored.tolist(),
    }
    uncertainty = json.loads(
        (tmp_path / "data" / "elecprice_residualload" / "uncertainty.json").read_text()
    )
    uncertainty.pop("issued_at")  # wall clock
    result["provider"]["uncertainty"] = uncertainty

    result = jsonable(result)
    expected: Any = None
    if GOLDEN.exists():
        expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    try:
        assert expected is not None, "no golden file"
        assert_close(result, expected)
    except AssertionError as error:
        NEW_GOLDEN.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        pytest.fail(f"{error}\nAccept the new output with: mv {NEW_GOLDEN} {GOLDEN}")
    NEW_GOLDEN.unlink(missing_ok=True)
