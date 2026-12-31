"""Operation of ``ElecPriceResidualLoad``: cache, monthly training, error history, forecast.

Heavy or slow work (data retrieval, monthly training, building the error history) runs in a background thread
with low priority; the forecast path (``forecast``) is fast and does not block the optimization run. If something
is not ready, ``forecast`` returns ``None`` with the reason, and the provider falls back to the ETS behaviour.
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pandas as pd
from loguru import logger

from aeoz.prediction import elecpricecalibration as calibration
from aeoz.prediction import elecpriceresidualloadcore as core
from aeoz.prediction import elecpriceresidualloaddata as data
from aeoz.prediction import elecpricerevisionlive as revisionlive
from aeoz.utils.datetimeutil import Date, Duration, to_datetime

BASIS_VERSION = core.BASIS_VERSION

SMARD_REFRESH_S = 3 * 3600
WEATHER_REFRESH_S = 6 * 3600
BACKOFF_S = 1800  # no new request for this long after an error (e.g. HTTP 429)


@dataclass
class ForecastOutcome:
    """Result of the fast forecast path."""

    forecast: core.DayForecast
    model_month: Date
    quantiles: Optional[np.ndarray]  # Q x H (10/25/50/75/90 %) or None
    uncertainty_reason: Optional[str]
    calibration: Optional[dict] = None
    revision: Optional[dict] = None


@contextmanager
def _low_priority() -> Iterator[None]:
    """Lower the priority of the background thread (Linux).

    Deliberately no thread pool control through the library of the boosting dependencies: its `dl_iterate_phdr`
    holds the loader lock and needs the GIL in the callback; a concurrent `dlopen` (e.g. the first sklearn import in
    another thread) then blocks the whole process (observed on 2026-11-13 in the first live attempt).
    """
    try:
        if hasattr(os, "setpriority") and hasattr(os, "PRIO_PROCESS"):
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
    except OSError as exc:
        logger.debug("Priority of the price model thread not lowered: {}", exc)
    yield


class ResidualLoadEngine:
    """Holds cache, models and error history of a data folder (one object per folder)."""

    def __init__(
        self,
        folder: Path,
        get: data.Getter = data.http_get,
        clock: Callable[[], pd.Timestamp] = lambda: pd.Timestamp(to_datetime(in_timezone="UTC")),
    ) -> None:
        self.folder = Path(folder)
        self.cache = data.DataCache(self.folder)
        self.get, self.clock = get, clock
        self.stage_a = core.StageA()
        self.curve = core.PriceCurve()
        self.records: dict[str, dict] = {}
        self._calibration_archive = calibration.new_archive(BASIS_VERSION)
        self._calibration_archive_dirty = False
        self._calibration_policy: Optional[dict] = None
        self._smard: Optional[pd.DataFrame] = None
        self._weather: Optional[dict[int, pd.DataFrame]] = None
        self._smard_at = self._weather_at = 0.0
        self._backoff_until = 0.0
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self.status = "new"
        self.last_error: Optional[str] = None
        self._loaded = False
        self._result_cache: Optional[tuple[tuple, ForecastOutcome]] = (
            None  # last complete result with its input key
        )

    # ------------------------------------------------------------------ state on disk
    def _models_path(self, m0: Date) -> Path:
        # scikit-learn only supports loading a fitted estimator with the same version.
        return self.folder / f"stage_a_{m0:%Y-%m}_sklearn_{version('scikit-learn')}.joblib"

    def _records_path(self) -> Path:
        return self.folder / f"error_records_{BASIS_VERSION}.json"

    def _calibration_path(self) -> Path:
        return self.folder / f"calibration_raw_{BASIS_VERSION}.json"

    def _load_calibration(self) -> None:
        try:
            path = self._calibration_path()
            if path.exists():
                archived = json.loads(path.read_text(encoding="utf-8"))
                if (
                    archived.get("schema_version") != calibration.SCHEMA_VERSION
                    or archived.get("basis_version") != BASIS_VERSION
                    or not isinstance(archived.get("entries"), dict)
                ):
                    raise ValueError("calibration archive basis differs")
                self._calibration_archive = archived
            policy_path = self.folder / f"calibration_policy_{BASIS_VERSION}.json"
            if policy_path.exists():
                policy = json.loads(policy_path.read_text(encoding="utf-8"))
                if (
                    policy.get("basis_version") != BASIS_VERSION
                    or policy.get("mode") not in ("additive", "normalized")
                    or policy.get("window_days") not in (60, 120)
                    or not isinstance(policy.get("outward_only", False), bool)
                ):
                    raise ValueError("calibration policy differs")
                self._calibration_policy = policy
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            self._calibration_policy = None
            logger.warning(
                "ResidualLoad: calibration unavailable ({}); raw U3 retained", type(exc).__name__
            )

    def _calibrate(
        self, raw: np.ndarray, inputs: core.Inputs, fc: core.DayForecast, month: Date
    ) -> tuple[np.ndarray, dict]:
        """Archive raw quantiles once per issue day; calibrate only matured issues."""
        try:
            added = calibration.archive_raw(
                self._calibration_archive,
                raw.tolist(),
                list(fc.point.index),
                fc.day,
                basis_version=BASIS_VERSION,
                model_month=month.strftime("%Y-%m"),
                issued_at=self.clock().isoformat(),
                origin="live",
            )
            if added:
                self._calibration_archive_dirty = True
            if self._calibration_archive_dirty:
                cutoff = (fc.day - Duration(days=150)).isoformat()
                self._calibration_archive["entries"] = {
                    key: value
                    for key, value in self._calibration_archive["entries"].items()
                    if key >= cutoff
                }
                self.folder.mkdir(parents=True, exist_ok=True)
                path = self._calibration_path()
                tmp = path.with_suffix(".tmp")
                tmp.write_text(
                    json.dumps(self._calibration_archive, allow_nan=False), encoding="utf-8"
                )
                tmp.replace(path)
                self._calibration_archive_dirty = False
            if self._calibration_policy is None:
                return raw, {"status": "unconfigured", "basis_version": BASIS_VERSION}
            corrected, diagnostic = calibration.apply(
                raw.tolist(),
                list(fc.point.index),
                fc.day,
                self._calibration_archive,
                inputs.price.dropna().to_dict(),
                basis_version=BASIS_VERSION,
                window_days=self._calibration_policy["window_days"],
                mode=self._calibration_policy["mode"],
                outward_only=self._calibration_policy.get("outward_only", False),
            )
            diagnostic["basis_version"] = BASIS_VERSION
            return np.asarray(corrected, dtype=float), diagnostic
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            logger.warning(
                "ResidualLoad: calibration failed ({}); raw U3 retained", type(exc).__name__
            )
            return raw, {"status": "unavailable", "basis_version": BASIS_VERSION}

    def _load_disk(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        self._smard = self.cache.load_smard()
        self._weather = self.cache.load_weather()
        p = self._records_path()
        if p.exists():
            try:
                history = json.loads(p.read_text(encoding="utf-8"))
                if (
                    not isinstance(history, dict)
                    or history.get("basis_version") != BASIS_VERSION
                    or not isinstance(history.get("records"), dict)
                ):
                    raise ValueError("error history basis differs")
                self.records = history["records"]
            except (OSError, ValueError) as exc:
                logger.warning("ResidualLoad: error history not readable ({}), rebuilding it", exc)
                self.records = {}
        self._load_calibration()
        self._smard_at = self._weather_at = 0.0

    def _load_models(self, m0: Date) -> bool:
        if self.stage_a.has_month(m0):
            return True
        p = self._models_path(m0)
        if not p.exists():
            return False
        try:
            import joblib

            self.stage_a.import_month(joblib.load(p))
            return self.stage_a.has_month(m0)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "ResidualLoad: stored model {} not readable ({}), training it again",
                p.name,
                exc,
            )
            return False

    def _save_models(self, m0: Date) -> None:
        import joblib

        tmp = self._models_path(m0).with_suffix(".tmp")
        joblib.dump(self.stage_a.export_month(m0), tmp)
        tmp.replace(self._models_path(m0))

    # ------------------------------------------------------------------ inputs
    def inputs(self, price_override_ct: Optional[pd.Series] = None) -> Optional[core.Inputs]:
        """Return the model inputs of the cache.

        Args:
            price_override_ct: Known prices in ct/kWh that replace the cached hours.

        Returns:
            The model inputs, None while the cache is not filled.
        """
        if self._smard is None or self._weather is None:
            return None
        return data.to_inputs(self._smard, self._weather, price_override_ct)

    def _ensure_month(self, inputs: core.Inputs, m0: Date) -> None:
        if self._load_models(m0):
            return
        t0 = time.time()
        logger.info("ResidualLoad: training the stage A models of {:%Y-%m}", m0)
        with _low_priority():
            self.stage_a.train_month(inputs, m0)
        self._save_models(m0)
        logger.info("ResidualLoad: training of {:%Y-%m} done in {:.0f} s", m0, time.time() - t0)

    # ------------------------------------------------------------------ background work
    def kick(self, local_day: Date) -> None:
        """Start the background work unless it runs already; return at once.

        Args:
            local_day: The local day of the run.
        """
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if time.time() < self._backoff_until:
                return
            self._thread = threading.Thread(
                target=self._work, args=(local_day,), name="elecprice-residualload", daemon=True
            )
            self._thread.start()

    def wait(self, timeout: Optional[float] = None) -> None:
        """Wait for the background work.

        Args:
            timeout: Longest wait [s]; None waits until it ends.
        """
        t = self._thread
        if t is not None:
            t.join(timeout)

    def _work(self, local_day: Date) -> None:
        try:
            self.run_once(local_day)
            self.status = "ready"
            self.last_error = None
        except data.RateLimited as exc:
            self._backoff_until = time.time() + BACKOFF_S
            self.last_error = f"{exc}; next attempt in {BACKOFF_S // 60} min at the earliest"
            self.status = "waiting (limit)"
            logger.warning("ResidualLoad: {}", self.last_error)
        except Exception as exc:  # noqa: BLE001
            self._backoff_until = time.time() + BACKOFF_S
            self.last_error = f"{type(exc).__name__}: {exc}"
            self.status = "error"
            logger.warning(
                "ResidualLoad: background work failed ({}); falling back to ETS",
                self.last_error,
            )

    def run_once(self, local_day: Date) -> None:
        """Update the data, make sure the monthly model exists and extend the error history.

        Blocking; call it in the background only.

        Args:
            local_day: The local day of the run.

        Raises:
            RuntimeError: The cache holds no model inputs.
        """
        now = time.time()
        with _low_priority():
            self._load_disk()
            if self._smard is None or now - self._smard_at > SMARD_REFRESH_S:
                self.status = "loading SMARD"
                self._smard = self.cache.update_smard(self.get)
                self._smard_at = time.time()
            if self._weather is None or time.time() - self._weather_at > WEATHER_REFRESH_S:
                self.status = "loading weather"
                # The Open-Meteo request names its days in UTC (see data.weather_params).
                self._weather = self.cache.update_weather(
                    self.get, to_datetime(self.clock(), in_timezone="UTC").date()
                )
                self._weather_at = time.time()
        inputs = self.inputs()
        if inputs is None:
            raise RuntimeError("No price model inputs available")
        self.status = "training"
        # Latest model day; the exact day is only known in the forecast path.
        d_model = local_day - Duration(days=1)
        self._ensure_month(inputs, core.month_start(d_model))
        self.status = "error history"
        self.extend_records(inputs, d_model)

    def extend_records(self, inputs: core.Inputs, day: Date) -> int:
        """Extend the error history by every issue day D' of the window that is usable on ``day``.

        Args:
            inputs: The model inputs.
            day: The issue day D.

        Returns:
            The number of added issue days.
        """
        added = 0
        # Forecasts can keep reading the previous complete history during a background rebuild.
        records = self.records.copy()
        last = day - Duration(days=1 + max(core.TARGET_DAYS))
        first = day - Duration(days=core.WINDOW_DAYS)
        d = first
        while d <= last:
            key = d.isoformat()
            if key not in records:
                m0 = core.month_start(d)
                # The days ascend: older monthly models are not needed any more.
                self.stage_a.drop_months_before(m0)
                if not self._load_models(m0):
                    self._ensure_month(inputs, m0)
                k = core.build_knowledge(inputs, d)
                fc = core.forecast_day(inputs, k, self.stage_a, self.curve)
                rec = core.error_record(inputs, self.curve, fc)
                if rec is not None:
                    records[key] = rec
                    added += 1
            d += Duration(days=1)
        # Memory: keep only the model of the month needed now (older ones stay on disk).
        self.stage_a.drop_months_before(core.month_start(day))
        gc.collect()
        if added:
            cutoff = (day - Duration(days=core.WINDOW_DAYS + 30)).isoformat()
            records = {k: v for k, v in records.items() if k >= cutoff}
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self._records_path().with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"basis_version": BASIS_VERSION, "records": records}), encoding="utf-8"
            )
            tmp.replace(self._records_path())
            self.records = records
            self.curve.drop_weeks_before(core.week_start(first) - Duration(days=7))
        return added

    # ------------------------------------------------------------------ fast forecast path
    def forecast(
        self, day: Date, known_price_ct: pd.Series, local_today: Date
    ) -> tuple[Optional[ForecastOutcome], str]:
        """Forecast for the issue day ``day`` (D).

        Args:
            day: The issue day D.
            known_price_ct: Known hourly prices in ct/kWh.
            local_today: The local day of the run, for the background work.

        Returns:
            (outcome, reason); the outcome is None while the model is not ready.
        """
        with self._lock:
            if not self._loaded:
                self._load_disk()
            inputs = self.inputs(known_price_ct)
            if inputs is None:
                self.kick(local_today)
                return None, "data cache is being built"
            if self._weather_at == 0.0 or time.time() - self._weather_at > WEATHER_REFRESH_S:
                # Weather increment in the background; the data at hand mostly suffice.
                self.kick(local_today)
            m0 = core.month_start(day)
            use = m0
            if not self._load_models(m0):
                prev = (m0 - Duration(days=1)).replace(day=1)
                self.kick(local_today)
                if not self._load_models(prev):
                    return None, f"stage A model {m0:%Y-%m} is being trained"
                use = prev
            k = core.build_knowledge(inputs, day)
            for n in core.TARGET_DAYS:
                w = k.weather[n + 1].reindex(k.target_hours(n))
                if int(w.notna().all(axis=1).sum()) < 20:
                    self.kick(local_today)
                    return None, f"weather forecast of day D+{n} missing in the cache"
            # EOS calls update_data several times per planning cycle; without new inputs (known prices, weather
            # state, error history, model month) the result is the same -> no new computation (it would slow the run).
            records = self.records
            key = (
                day,
                use,
                len(known_price_ct),
                str(known_price_ct.index.max()),
                hashlib.sha1(
                    known_price_ct.to_numpy().tobytes(), usedforsecurity=False
                ).hexdigest(),
                self._weather_at,
                len(records),
                max(records) if records else "",
            )
            if self._result_cache is not None and self._result_cache[0] == key:
                return self._result_cache[1], "ok"
            fc = self._day_forecast(inputs, k, use)
            q, reason, diagnostic = None, None, None
            try:
                scen = core.residual_scenarios(inputs, k, self.curve, fc, records)
                if np.isfinite(scen).all():
                    q = core.scenario_quantiles(scen)
                    q, diagnostic = self._calibrate(q, inputs, fc, use)
                else:
                    reason = "scenarios contain missing values"
            except ValueError as exc:
                reason = str(exc)
                self.kick(local_today)  # fill the error history in the background
            try:
                fc, q, revision_info = revisionlive.correct(
                    self, inputs, k, use, known_price_ct, fc, q
                )
            except Exception as exc:
                logger.warning("Price revision unavailable, unrevised prices kept: {}", exc)
                revision_info = {"status": "unavailable"}
            outcome = ForecastOutcome(fc, use, q, reason, diagnostic, revision_info)
            if (
                revision_info.get("status") in revisionlive.OBSERVED_ISSUE_STATUSES
                and reason is None
                and not self._calibration_archive_dirty
                and (diagnostic or {}).get("status") != "unavailable"
            ):
                self._result_cache = (key, outcome)
            return outcome, "ok"

    def _day_forecast(
        self, inputs: core.Inputs, k: core.Knowledge, month: Date
    ) -> core.DayForecast:
        return core.forecast_day(inputs, k, self.stage_a, self.curve, month=month)
