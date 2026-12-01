"""Golden inputs of OHMRAKEL42 as it runs on the live installation (snapshot e9f39ad5).

Each case is a self-contained input file ``tests/testdata/ohmrakel42/golden_<case>_input.json``
(configuration, runtime request per run, measured histories, outdoor temperature and presence)
and an expected file ``golden_<case>_expected.json`` (native solution, optimization solution,
energy management plan and thermal plans per run, or the error a run raised). The port of
OHMRAKEL42 to the optimizer architecture of main replays the same input files and has to give the
same expected output (characterization, see ADR 0008 on main).

A missing input file is built from the fixtures of the snapshot's tests. A missing or differing
expected file is written next to it as ``new_golden_<case>_expected.json``; the failure message
gives the command to accept it.
"""

import asyncio
import builtins
import dataclasses
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pandas as pd
import pytest
import test_searchscenarios as sc
from test_planningrequestdevices import MANY_DEVICES
from test_requestfixtures import (  # noqa: F401  (registers the fixture)
    BATTERY,
    DISHWASHER,
    INVERTER,
    VEHICLE,
    fake_measurement_fixture,
    forecast_series,
)

from akkudoktoreos.config.config import ConfigEOS
from akkudoktoreos.core.emplan import EnergyManagementPlan
from akkudoktoreos.core.ems import EnergyManagement
from akkudoktoreos.core.pydantic import BaseModel
from akkudoktoreos.measurement.quality import MeasurementSample
from akkudoktoreos.optimization.ohmrakel42 import ohmrakel42api
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42parameters import (
    Ohmrakel42Parameters,
    parameters_from_dict,
    parameters_to_dict,
)
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42prepare import PlanningResolver
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42request import Ohmrakel42Request
from akkudoktoreos.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42preparedevices import (
    DeviceResolver,
)
from akkudoktoreos.optimization.ohmrakel42.prepare.ohmrakel42preparethermal import (
    ThermalResolver,
)
from akkudoktoreos.optimization.optimization import OptimizationSolution
from akkudoktoreos.optimization.optimizerregistry import get_optimizer
from akkudoktoreos.prediction.presence import PresenceEstimate
from akkudoktoreos.utils.datetimeutil import (
    DateTime,
    Duration,
    to_datetime,
)

DIR_TESTDATA = Path(__file__).parent / "testdata"
DIR_GOLDEN = DIR_TESTDATA / "ohmrakel42"

TIMEZONE = "Europe/Berlin"
START = "2026-09-16T10:00:00+02:00"
# The day the clocks go back in Europe/Berlin (25 hours).
DST_START = "2026-10-25T10:00:00+01:00"
HISTORY_MINUTES = 14 * 60
MASK = "<masked>"
UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The wall-clock time an ID is made at, e.g. ``plan-ohmrakel42@2026-11-27T14:43:57.263909+00:00``.
ID_TIME_PATTERN = re.compile(r"@\d{4}-\d{2}-\d{2}T[0-9:.]+(?:[+-]\d{2}:\d{2}|Z)?")

# Keys of the snapshot's flat ``optimization`` settings that are ``optimization.ohmrakel42.*`` now.
OHMRAKEL42_KEYS = (
    "interval_sec",
    "horizon_hours",
    "measurement_max_age_seconds",
    "tail_horizon_hours",
    "terminal_value_mode",
    "terminal_value_euro_per_kwh",
    "terminal_value_window_hours",
    "penalties",
    "search",
)

# Values that depend on the wall clock or the machine, not on the input.
VOLATILE_KEYS = {"generated_at", "seconds", "issued_at", "valid_until"}


# ---------------------------------------------------------------------------------------
# Building the input files from the fixtures of the snapshot's tests


def _series(
    start: DateTime, value: Callable[[int], float], minutes: int = HISTORY_MINUTES
) -> list[list[Any]]:
    """A value every minute up to ``start``; ``value`` gets the minute index (0 the oldest)."""
    return [
        [(start - Duration(minutes=minutes - index)).isoformat(), value(index)]
        for index in range(minutes + 1)
    ]


def _thermal_measurements(start: DateTime) -> dict[str, list[list[Any]]]:
    """The histories of ``thermal_world`` in ``test_planningrequestthermal`` (running 100 min)."""
    running = 100
    return {
        "living-temp": _series(start, lambda _: 20.8),
        "outdoor-temp": _series(start, lambda _: 4.0),
        "hp-power": _series(start, lambda i: 1200.0 if i > HISTORY_MINUTES - running else 5.0),
        "hp-heat": _series(start, lambda i: 3200.0 if i > HISTORY_MINUTES - running else 0.0),
    }


THERMAL: dict[str, Any] = {
    "thermal": {
        "measurement_max_age_seconds": 300,
        "zones": {
            "living": {
                "enabled": True,
                "room_temperature_measurement_key": "living-temp",
                "outdoor_temperature_measurement_key": "outdoor-temp",
                "model_reference": "calibrated",
                "model_parameters": sc.HEAT_BUILDING.model_dump(mode="json"),
                "comfort": {
                    "min_temperature_c": 20.0,
                    "target_temperature_c": 21.0,
                    "max_temperature_c": 23.0,
                },
                "unoccupied_comfort": {
                    "min_temperature_c": 17.0,
                    "target_temperature_c": 17.5,
                    "max_temperature_c": 23.0,
                },
                "presence_area_id": "living",
            }
        },
    },
    "presence": {"provider": "PresenceHistory", "zones": {"living": {"measurement_key": "away"}}},
    "measurement": {"channels": {"away": {"quantity": "presence", "unit": "1"}}},
}
HEAT_SOURCE: dict[str, Any] = {
    "kind": "heat_pump",
    "thermal_power_measurement_key": "hp-heat",
    "enabled": True,
    "max_electric_power_w": 3000,
    "min_electric_power_w": 400,
    "zone_ids": ["living"],
    "electric_power_measurement_key": "hp-power",
    "heat_pump": {
        "custom_profile": sc.HEAT_PROFILE.model_dump(mode="json"),
        "delivery_temperature_c": 20.0,
        "electrical": sc.HEAT_ELECTRICAL.model_dump(mode="json"),
    },
}
SIMPLE_DEVICES: dict[str, Any] = {
    "batteries": {"bat1": BATTERY},
    "electric_vehicles": {"ev1": VEHICLE},
    "inverters": {"inv1": INVERTER},
    "home_appliances": {"dishwasher": DISHWASHER},
}
SIMPLE_SOC = {"bat1": 55, "ev1": 10}
HEAT_DEVICES: dict[str, Any] = {
    "batteries": {"bat1": BATTERY},
    "inverters": {"inv1": INVERTER},
    "heat_sources": {"hp1": HEAT_SOURCE},
}
MANY_HEAT_DEVICES: dict[str, Any] = {
    **MANY_DEVICES,
    "batteries": {
        key: {**value, "pv_charge_switchable": False}
        for key, value in MANY_DEVICES["batteries"].items()
    },
    "heat_sources": {"hp1": HEAT_SOURCE},
}
MANY_SOC = {"bat1": 40, "bat2": 70, "ev1": 20, "ev2": 30}
# The presence of ``FakePresence`` in ``test_planningrequestthermal``: away 12:00 to 17:00.
PRESENCE = {
    "away_from_hour": 12,
    "away_to_hour": 17,
    "probability_away": 0.02,
    "probability_home": 0.95,
}


def _settings(
    devices: Optional[dict[str, Any]],
    *,
    interval: int,
    horizon: int = 24,
    tail_hours: int = 0,
    terminal_value_mode: str = "FIXED",
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """The configuration of a case, in the snapshot's layout."""
    settings: dict[str, Any] = {
        "general": {"timezone": TIMEZONE},
        "prediction": {"hours": 48},
        "optimization": {
            "horizon_hours": horizon,
            "tail_horizon_hours": tail_hours,
            "terminal_value_mode": terminal_value_mode,
            "interval_sec": interval,
        },
    }
    if devices is not None:
        settings["devices"] = devices
    settings.update(extra or {})
    return settings


def _run(
    start: str,
    interval: int,
    soc: Mapping[str, float],
    *,
    changed_devices: Optional[list[str]] = None,
    **request: Any,
) -> dict[str, Any]:
    """One run of a case: its start and its runtime request."""
    body: dict[str, Any] = {
        "soc": dict(soc),
        "forecasts": forecast_series("optimize_input_1.json", interval),
        **request,
    }
    return {"start": start, "request": body, "changed_devices": changed_devices or []}


def _config_file(name: str) -> dict[str, Any]:
    """A stored configuration file of the test data, without its server settings."""
    with (DIR_TESTDATA / name).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    data.pop("server", None)
    return data


def _thermal_case(
    devices: dict[str, Any], interval: int, soc: Mapping[str, float], **request: Any
) -> dict[str, Any]:
    """A case with a heat pump in the thermal world of the snapshot's tests."""
    return {
        "settings": _settings(devices, interval=interval, extra=THERMAL),
        "runs": [_run(START, interval, soc, **request)],
        "measurements": _thermal_measurements(to_datetime(START, in_timezone=TIMEZONE)),
        "outdoor_temperature_c": 4.0,
        "presence": PRESENCE,
    }


def _electrical_case(settings: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """A case without heat pump: no histories, no outdoor temperature, no presence."""
    return {
        "settings": settings,
        "runs": runs,
        "measurements": {},
        "outdoor_temperature_c": None,
        "presence": None,
    }


def _start_plus(start: str, minutes: int) -> str:
    return to_datetime(start, in_timezone=TIMEZONE).add(minutes=minutes).isoformat()


CASE_BUILDERS: dict[str, Callable[[], dict[str, Any]]] = {
    "simple_3600": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=3600), [_run(START, 3600, SIMPLE_SOC)]
    ),
    "simple_900": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=900), [_run(START, 900, SIMPLE_SOC)]
    ),
    "simple_horizon36_3600": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=3600, horizon=36), [_run(START, 3600, SIMPLE_SOC)]
    ),
    "simple_dst_3600": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=3600), [_run(DST_START, 3600, SIMPLE_SOC)]
    ),
    "simple_tail_auto_3600": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=3600, tail_hours=24, terminal_value_mode="AUTO"),
        [_run(START, 3600, SIMPLE_SOC)],
    ),
    "simple_vehicle_available_3600": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=3600),
        [
            _run(
                START,
                3600,
                SIMPLE_SOC,
                vehicle_available={"ev1": [False] * 8 + [True] * 16},
            )
        ],
    ),
    "simple_warm_start_900": lambda: _electrical_case(
        _settings(SIMPLE_DEVICES, interval=900),
        [
            _run(START, 900, SIMPLE_SOC),
            _run(_start_plus(START, 15), 900, SIMPLE_SOC),
            _run(_start_plus(START, 30), 900, {"bat1": 50, "ev1": 20}, changed_devices=["ev1"]),
        ],
    ),
    "many_devices_3600": lambda: _electrical_case(
        _settings(MANY_DEVICES, interval=3600), [_run(START, 3600, MANY_SOC)]
    ),
    "heat_pump_3600": lambda: _thermal_case(HEAT_DEVICES, 3600, {"bat1": 50}),
    "heat_pump_900": lambda: _thermal_case(HEAT_DEVICES, 900, {"bat1": 50}),
    "heat_pump_blocks_absence_3600": lambda: _thermal_case(
        HEAT_DEVICES,
        3600,
        {"bat1": 50},
        heat_source_blocks={
            "hp1": [
                {
                    "start": _start_plus(START, 3 * 60),
                    "end": _start_plus(START, 5 * 60),
                }
            ]
        },
        absences=[{"start": _start_plus(START, 60), "end": _start_plus(START, 9 * 60)}],
    ),
    "many_devices_heat_pump_3600": lambda: _thermal_case(MANY_HEAT_DEVICES, 3600, MANY_SOC),
    # Stored configuration files (Q14 a). The snapshot rejects them (no inverter for the
    # battery, no devices); the port follows "optimization parameters are always valid" and
    # declares the difference.
    "config_minimal_now": lambda: _electrical_case(
        {**_config_file("eos_config_minimal_now.json"), "general": {"timezone": TIMEZONE}},
        [_run(START, 3600, {})],
    ),
    "config_andreas_now": lambda: _electrical_case(
        {**_config_file("eos_config_andreas_now.json"), "general": {"timezone": TIMEZONE}},
        [_run(START, 3600, {"pv_akku": 50, "ev0": 30})],
    ),
}


# ---------------------------------------------------------------------------------------
# Running a case


class GoldenMeasurement:
    """The measured histories of a case; an unknown key is an error, as in the snapshot."""

    def __init__(self, series: dict[str, list[list[Any]]]) -> None:
        self.series = {
            key: [(to_datetime(stamp), float(value)) for stamp, value in rows]
            for key, rows in series.items()
        }

    async def get_samples(
        self, key: str, start: Any, end: Any, **_: Any
    ) -> list[MeasurementSample]:
        """Return the stored samples of a thermal channel within the range."""
        if key not in self.series:
            raise ValueError(f"No measurement channel definition for {key!r}.")
        return [
            MeasurementSample(date_time=stamp, key=key, value=value)
            for stamp, value in self.series[key]
            if start <= stamp < end
        ]

    async def key_to_lists(self, key: str, *_: Any, **__: Any) -> tuple[list[Any], list[Any]]:
        """The electrical devices have no measurements: every key is unknown."""
        raise KeyError(key)


class GoldenPresence:
    """Presence by hour of day, as ``FakePresence`` of the snapshot's thermal tests."""

    def __init__(self, rule: dict[str, Any], timezone: Any) -> None:
        self.rule = rule
        self.timezone = timezone

    async def forecast_zone(
        self, zone: str, *, now: Any, starts: list[Any], **_: Any
    ) -> list[PresenceEstimate]:
        """Return one estimate per start."""
        if any(start < now for start in starts):  # like the real provider
            raise ValueError("Presence forecast requires prospective intervals")
        estimates = []
        for start in starts:
            hour = start.astimezone(self.timezone).hour
            away = self.rule["away_from_hour"] <= hour < self.rule["away_to_hour"]
            estimates.append(
                PresenceEstimate(
                    date_time=start,
                    probability=self.rule["probability_away" if away else "probability_home"],
                    require_comfort=not away,
                    source="history",
                )
            )
        return estimates


class GoldenPrediction:
    """A constant outdoor temperature for three days from local midnight of the first run."""

    def __init__(
        self, outdoor_c: Optional[float], presence: Optional[GoldenPresence], origin: DateTime
    ) -> None:
        self.outdoor_c = outdoor_c
        self.presence = presence
        self.origin = origin

    async def update_data(self) -> None:
        """Nothing to update."""

    async def key_to_raw_series(self, key: str, dropna: bool = False) -> pd.Series:
        """Return the hourly outdoor temperature; every other key is unknown."""
        if key != "weather_temp_air" or self.outdoor_c is None:
            raise KeyError(key)
        index = [self.origin + Duration(hours=h) for h in range(72)]
        return pd.Series([self.outdoor_c] * 72, index=pd.DatetimeIndex(index))

    def provider_by_id(self, provider_id: str) -> Any:
        """Return the presence provider."""
        if self.presence is None:
            raise KeyError(provider_id)
        return self.presence


def jsonable(value: Any) -> Any:
    """Convert an argument or an answer into plain JSON values, NaN to None."""
    if isinstance(value, BaseModel):
        return jsonable(value.model_dump(mode="json"))
    if isinstance(value, pd.Series):
        return {
            "index": [pd.Timestamp(stamp).isoformat() for stamp in value.index],
            "values": jsonable(value.tolist()),
        }
    if isinstance(value, np.ndarray):
        return jsonable(value.tolist())
    if isinstance(value, np.generic):
        return jsonable(value.item())
    if hasattr(value, "isoformat"):  # a date or a date-time
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return repr(value)


def call_key(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    """Return the replay key of a call: its name and its arguments as canonical JSON."""
    return json.dumps(
        {"call": name, "args": jsonable(list(args)), "kwargs": jsonable(kwargs)},
        sort_keys=True,
    )


class Recorder:
    """Forward calls to a real object and record each call with its answer or exception."""

    def __init__(self, target: Any, prefix: str, calls: dict[str, Any]) -> None:
        self._target = target
        self._prefix = prefix
        self._calls = calls

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._target, name)
        if not callable(attribute):
            raise AttributeError(
                f"{self._prefix}.{name} is not a method; the capture cannot record it."
            )
        qualified = f"{self._prefix}.{name}"

        if name == "provider_by_id":

            def provider(provider_id: str) -> "Recorder":
                return Recorder(attribute(provider_id), f"{qualified}:{provider_id}", self._calls)

            return provider

        if asyncio.iscoroutinefunction(attribute):

            async def record_async(*args: Any, **kwargs: Any) -> Any:
                key = call_key(qualified, args, kwargs)
                try:
                    answer = await attribute(*args, **kwargs)
                except Exception as exc:
                    self._calls[key] = {
                        "raises": type(exc).__name__,
                        "message": str(exc),
                        "async": True,
                    }
                    raise
                self._calls[key] = {
                    "returns": jsonable(answer),
                    "type": type(answer).__name__,
                    "async": True,
                }
                return answer

            return record_async

        def record(*args: Any, **kwargs: Any) -> Any:
            key = call_key(qualified, args, kwargs)
            try:
                answer = attribute(*args, **kwargs)
            except Exception as exc:
                self._calls[key] = {
                    "raises": type(exc).__name__,
                    "message": str(exc),
                    "async": False,
                }
                raise
            self._calls[key] = {
                "returns": jsonable(answer),
                "type": type(answer).__name__,
                "async": False,
            }
            return answer

        return record


def main_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Move the snapshot's flat ``optimization`` keys to ``optimization.ohmrakel42``.

    The manual edit of the configuration documented for the upgrade; the input files keep the
    snapshot's layout.
    """
    settings = json.loads(json.dumps(settings))
    flat = settings.get("optimization", {})
    nested = {key: flat.pop(key) for key in OHMRAKEL42_KEYS if key in flat}
    settings["optimization"] = {**flat, "algorithm": "OHMRAKEL42", "ohmrakel42": nested}
    return settings


def mask(value: Any) -> Any:
    """Replace wall-clock and machine dependent values; keep everything the input decides."""
    if isinstance(value, dict):
        return {key: (MASK if key in VOLATILE_KEYS else mask(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [mask(item) for item in value]
    if isinstance(value, str):
        return ID_TIME_PATTERN.sub("@<now>", UUID_PATTERN.sub("<uuid>", value))
    return value


class ReplayProxy:
    """Answer the calls recorded by ``scripts/capture_ohmrakel42_golden.py`` of the snapshot.

    A call that was not recorded fails the test: the run asked for something else than the
    captured run did.
    """

    def __init__(self, prefix: str, calls: dict[str, Any]) -> None:
        self._prefix = prefix
        self._calls = calls

    def __getattr__(self, name: str) -> Any:
        qualified = f"{self._prefix}.{name}"
        if name == "provider_by_id":
            return lambda provider_id: ReplayProxy(f"{qualified}:{provider_id}", self._calls)
        kinds = {
            entry["async"]
            for key, entry in self._calls.items()
            if json.loads(key)["call"] == qualified
        }
        if not kinds:
            raise AttributeError(f"No call of {qualified} was recorded.")

        def answer(*args: Any, **kwargs: Any) -> Any:
            key = call_key(qualified, args, kwargs)
            if key not in self._calls:
                pytest.fail(f"Call not recorded in the capture: {key}")
            return self._answer(name, self._calls[key])

        if kinds == {True}:

            async def answer_async(*args: Any, **kwargs: Any) -> Any:
                return answer(*args, **kwargs)

            return answer_async
        return answer

    @staticmethod
    def _answer(name: str, entry: dict[str, Any]) -> Any:
        """Rebuild the recorded answer (or exception) of a call."""
        if "raises" in entry:
            error = getattr(builtins, entry["raises"], None)
            if not (isinstance(error, type) and issubclass(error, Exception)):
                error = RuntimeError
            raise error(entry["message"])
        value = entry["returns"]
        if entry["type"] == "Series":
            index = pd.to_datetime(value["index"], utc=True)
            values = [math.nan if item is None else item for item in value["values"]]
            return pd.Series(values, index=pd.DatetimeIndex(index), dtype=float)
        if name == "key_to_lists":
            dates, values = value
            return [to_datetime(stamp) for stamp in dates], values
        if name == "get_samples":
            return [MeasurementSample.model_validate(item) for item in value]
        if name == "forecast_zone":
            return [PresenceEstimate.model_validate(item) for item in value]
        return value


def case_names() -> list[str]:
    """The built cases and the captured ones (input files without a builder)."""
    stored = {
        path.name[len("golden_") : -len("_input.json")]
        for path in DIR_GOLDEN.glob("golden_*_input.json")
    }
    return sorted(set(CASE_BUILDERS) | stored)


def load_case(name: str) -> dict[str, Any]:
    """Return the input of a case, building and writing it first if it does not exist."""
    path = DIR_GOLDEN / f"golden_{name}_input.json"
    if not path.exists():
        DIR_GOLDEN.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(CASE_BUILDERS[name](), handle, indent=1)
            handle.write("\n")
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


async def run_case(
    case: dict[str, Any],
    ems: EnergyManagement,
    config_eos: ConfigEOS,
    monkeypatch: pytest.MonkeyPatch,
    parameters_of_runs: Optional[list[Optional[Ohmrakel42Parameters]]] = None,
) -> list[dict[str, Any]]:
    """Run every run of a case through the energy management; return the outputs per run."""
    config_eos.merge_settings_from_dict(main_settings(case["settings"]))
    # User profiles of a captured installation, where its device settings look them up.
    profile_folder = Path(config_eos.general.data_folder_path) / "profile"
    for relative, text in case.get("profiles", {}).items():
        path = profile_folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    measurement: Any
    prediction: Any
    if "recorded_calls" in case:
        measurement = ReplayProxy("measurement", case["recorded_calls"])
        prediction = ReplayProxy("prediction", case["recorded_calls"])
    else:
        first_start = to_datetime(case["runs"][0]["start"], in_timezone=TIMEZONE)
        measurement = GoldenMeasurement(case["measurements"])
        presence = (
            GoldenPresence(case["presence"], first_start.timezone) if case["presence"] else None
        )
        prediction = GoldenPrediction(
            case["outdoor_temperature_c"], presence, first_start.start_of("day")
        )
    monkeypatch.setattr(ThermalResolver, "measurement", measurement)
    monkeypatch.setattr(ThermalResolver, "prediction", prediction)
    monkeypatch.setattr(DeviceResolver, "measurement", measurement)
    monkeypatch.setattr(PlanningResolver, "prediction", prediction)
    return await run_case_with_patched_world(case, ems, parameters_of_runs)


def output_of(
    parameters: Ohmrakel42Parameters,
    result: Ohmrakel42Result,
    optimization_solution: OptimizationSolution,
    plan: EnergyManagementPlan,
) -> dict[str, Any]:
    """Return the output of a run: what its consumers read, as JSON values."""
    return {
        "error": None,
        "solution": ohmrakel42api.solution_of(result).model_dump(mode="json"),
        "optimization_solution": optimization_solution.model_dump(mode="json"),
        "plan": plan.model_dump(mode="json"),
        "thermal_plans": [
            p.model_dump(mode="json") for p in ohmrakel42api.thermal_plans(parameters, result)
        ],
    }


async def run_case_with_patched_world(
    case: dict[str, Any],
    ems: EnergyManagement,
    parameters_of_runs: Optional[list[Optional[Ohmrakel42Parameters]]] = None,
) -> list[dict[str, Any]]:
    """Run every run of a case against the measurement and prediction patched in already.

    Drives the optimizer of the registry as the energy management does: the run start is
    rounded down to the optimizer's slot, the previous result is the warm start.

    Args:
        case: The golden case.
        ems: The energy management.
        parameters_of_runs: Gets the optimization parameters of each run (None for a run whose
            preparation failed), for the replay files.

    Returns:
        The masked outputs per run.
    """
    optimizer = get_optimizer("OHMRAKEL42")
    assert optimizer is not None
    outputs: list[dict[str, Any]] = []
    previous: Optional[Ohmrakel42Result] = None
    for run in case["runs"]:
        request = Ohmrakel42Request.model_validate(
            {**run["request"], "changed_devices": run["changed_devices"]}
        )
        clock = optimizer.run_clock()
        ems.set_start_datetime(
            to_datetime(run["start"], in_timezone=TIMEZONE), interval_seconds=clock.slot_seconds
        )
        try:
            parameters = await optimizer.prepare_from_request(
                request, ems.start_datetime, ems.observation_datetime, previous
            )
            result = optimizer.run(parameters)
            optimization_solution, plan = await optimizer.convert(parameters, result)
        except Exception as exc:  # the snapshot raises on invalid input; record the cause
            outputs.append({"error": f"{type(exc).__name__}: {exc}"})
            if parameters_of_runs is not None:
                parameters_of_runs.append(None)
            continue
        if parameters_of_runs is not None:
            parameters_of_runs.append(parameters)
        previous = result
        outputs.append(output_of(parameters, result, optimization_solution, plan))
    return mask(json.loads(json.dumps(outputs)))


def replay_path(name: str, run: int, prefix: str = "") -> Path:
    """Path of the replay file of a run of a golden case."""
    return DIR_GOLDEN / f"{prefix}replay_{name}_{run}.json"


# Replays that always run; the others take long and run with ``pytest --finalize``.
QUICK_REPLAYS = {
    ("simple_3600", 0),
    ("simple_dst_3600", 0),
    ("heat_pump_3600", 0),
    ("heat_pump_blocks_absence_3600", 0),
    ("simple_warm_start_900", 1),  # from a stored warm start
}


def load_replay(name: str, run: int) -> dict[str, Any]:
    """Return the stored replay file of a run of a golden case."""
    return json.loads(replay_path(name, run).read_text(encoding="utf-8"))


def replay_names() -> list[tuple[str, int]]:
    """The stored replay files as (case, run)."""
    names = []
    for path in sorted(DIR_GOLDEN.glob("replay_*.json")):
        case, run = path.stem[len("replay_") :].rsplit("_", 1)
        names.append((case, int(run)))
    return names


def assert_same(decoded: Any, original: Any, path: str) -> None:
    """Assert that a decoded value equals the original: types, dtypes, shapes, zones, values."""
    assert type(decoded) is type(original), (path, type(decoded), type(original))
    if dataclasses.is_dataclass(original):
        for field in dataclasses.fields(original):
            if field.init:
                assert_same(
                    getattr(decoded, field.name), getattr(original, field.name), f"{path}.{field.name}"
                )
    elif isinstance(original, np.ndarray):
        assert (decoded.dtype, decoded.shape) == (original.dtype, original.shape), path
        assert np.array_equal(decoded, original, equal_nan=original.dtype.kind == "f"), path
    elif isinstance(original, (tuple, list)):
        assert len(decoded) == len(original), path
        for index, (item, expected) in enumerate(zip(decoded, original)):
            assert_same(item, expected, f"{path}[{index}]")
    elif isinstance(original, DateTime):
        assert decoded.timestamp() == original.timestamp(), path
        assert decoded.timezone_name == original.timezone_name, path
        assert decoded.utcoffset() == original.utcoffset(), path
    elif isinstance(original, float) and math.isnan(original):
        assert math.isnan(decoded), path
    elif hasattr(original, "model_dump"):
        assert decoded.model_dump() == original.model_dump(), path
    else:
        assert decoded == original, (path, decoded, original)


# Golden numbers may differ by this much (relative, and absolute near zero). The thermal parameter
# preparation runs on BLAS/LAPACK (scipy expm, numpy solve), whose kernels depend on the CPU; on
# other CI runners its floats differ in the last bits (up to ~5e-12 in the outputs), while the
# plan stays the same. Until the preparation is CPU-independent, the golden files allow that much.
GOLDEN_TOLERANCE = 1e-9
# The search statistics of a solution (``solution/statistics``: moves, simulations, the winning
# start) follow the search path, which those last bits can change on the way to the same plan. The
# golden comparison skips their values, except the ones that describe how the search ended; it
# still requires every statistics key. The files keep the values; the plan, its controls and its
# objective stay compared.
GOLDEN_STATISTICS_PATH = "/solution/statistics"
GOLDEN_COMPARED_STATISTICS = {"stop", "clipped_slots"}


def golden_differences(stored: Any, new: Any, limit: int = 20) -> list[str]:
    """Describe where two decoded golden JSON values differ, at most ``limit`` lines.

    Numbers count as equal within ``GOLDEN_TOLERANCE``; of the search statistics under
    ``GOLDEN_STATISTICS_PATH`` only the keys and ``GOLDEN_COMPARED_STATISTICS`` are compared;
    everything else must be equal. Each
    line names the JSON path and both values; numbers also give their difference, so a miss in
    the last bits of a float can be told from a change of content.

    Args:
        stored: The decoded stored replay or expected output (or a part of it).
        new: The decoded value of the run (or the same part of it).
        limit: The maximum number of lines.

    Returns:
        The differences, one line each; the last line says how many more there are.
    """
    lines: list[str] = []

    def walk(stored: Any, new: Any, path: str) -> None:
        if isinstance(stored, dict) and isinstance(new, dict):
            statistics = path.endswith(GOLDEN_STATISTICS_PATH)
            for key in sorted(set(stored) | set(new), key=str):
                if key not in stored or key not in new:
                    side = "stored" if key in stored else "new"
                    lines.append(f"{path}/{key}: only in the {side} value")
                elif not statistics or key in GOLDEN_COMPARED_STATISTICS:
                    walk(stored[key], new[key], f"{path}/{key}")
        elif isinstance(stored, list) and isinstance(new, list):
            if len(stored) != len(new):
                lines.append(f"{path}: length {len(stored)} -> {len(new)}")
            for index, (stored_item, new_item) in enumerate(zip(stored, new)):
                walk(stored_item, new_item, f"{path}[{index}]")
        elif (
            isinstance(stored, (int, float))
            and isinstance(new, (int, float))
            and not isinstance(stored, bool)
            and not isinstance(new, bool)
        ):
            if not math.isclose(stored, new, rel_tol=GOLDEN_TOLERANCE, abs_tol=GOLDEN_TOLERANCE):
                lines.append(f"{path}: {stored!r} -> {new!r} (difference {new - stored:.3g})")
        elif stored != new:
            lines.append(f"{path}: {stored!r} -> {new!r}")

    walk(stored, new, "")
    if len(lines) > limit:
        return lines[:limit] + [f"... and {len(lines) - limit} more differences"]
    return lines


def check_replays(name: str, parameters_of_runs: list[Optional[Ohmrakel42Parameters]]) -> None:
    """Compare the runs' parameters with their replay files; write ``new_replay_*`` on a miss.

    A replay file holds the complete optimization parameters of one run of a golden case; its
    expected output is the run's entry in the case's expected file.
    """
    missed = []
    for run, parameters in enumerate(parameters_of_runs):
        if parameters is None:
            if replay_path(name, run).exists():
                missed.append(f"rm {replay_path(name, run)}  # the run has no parameters now")
            continue
        replay = {"case": name, "run": run, **parameters_to_dict(parameters)}
        # Lossless: what the file gives back is the parameters themselves.
        assert_same(parameters_from_dict(json.loads(json.dumps(replay))), parameters, "parameters")
        path = replay_path(name, run)
        new_path = replay_path(name, run, prefix="new_")
        stored = load_replay(name, run) if path.exists() else None
        decoded = json.loads(json.dumps(replay))
        if stored is not None and not golden_differences(stored, decoded):
            new_path.unlink(missing_ok=True)
            continue
        with new_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(replay, handle, indent=1)
            handle.write("\n")
        missed.append(f"mv {new_path} {path}")
        if stored is not None:
            missed.extend(f"  {line}" for line in golden_differences(stored, decoded))
    if missed:
        pytest.fail("Replay files differ. Accept them with:\n" + "\n".join(missed))


@pytest.fixture
def ems_world(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch, fake_measurement: Any) -> Any:
    """A clean energy management: no run start and no previous run."""
    cls = EnergyManagement
    for name in ("_start_datetime", "_observation_datetime", "_last_run_datetime"):
        monkeypatch.setattr(cls, name, None)
    monkeypatch.setattr(cls, "_optimizer_runs", {})
    return cls()


class TestOhmrakel42Optimizer:
    """Tests of ``Ohmrakel42Optimizer``."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("name", case_names())
    async def test_golden(
        self,
        name: str,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
        set_other_timezone: Callable[[str], str],
    ) -> None:
        """The snapshot gives the stored output for every golden input."""
        case = load_case(name)
        # Some keys render in the host's zone: pin it to the installation's zone, so the stored
        # output does not depend on the host (a capture renders in its live host's zone).
        set_other_timezone(case["settings"].get("general", {}).get("timezone", TIMEZONE))
        parameters_of_runs: list[Optional[Ohmrakel42Parameters]] = []
        outputs = await run_case(case, ems_world, config_eos, monkeypatch, parameters_of_runs)
        check_replays(name, parameters_of_runs)
        if "captured_outputs" in case:
            # The replay of a capture gives what the live run gave.
            assert not golden_differences(mask(case["captured_outputs"]), outputs)

        expected_path = DIR_GOLDEN / f"golden_{name}_expected.json"
        new_path = DIR_GOLDEN / f"new_golden_{name}_expected.json"
        expected: Any = None
        if expected_path.exists():
            with expected_path.open("r", encoding="utf-8") as handle:
                expected = json.load(handle)
        differences = golden_differences(expected, outputs) if expected is not None else []
        if expected is not None and not differences:
            new_path.unlink(missing_ok=True)
            return
        with new_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(outputs, handle, indent=1, sort_keys=True)
            handle.write("\n")
        problem = "differs from" if expected is not None else "has no"
        pytest.fail(
            f"Output of golden case {name!r} {problem} {expected_path.name}.\n"
            f"Accept it with: mv {new_path} {expected_path}"
            + "".join(f"\n  {line}" for line in differences)
        )

    @pytest.mark.asyncio
    async def test_a_capture_replays_to_the_outputs_of_the_captured_run(
        self,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The proxies of the capture script record a heat pump run that the replay repeats."""
        case = CASE_BUILDERS["heat_pump_3600"]()
        calls: dict[str, Any] = {}
        config_eos.merge_settings_from_dict(main_settings(case["settings"]))
        first_start = to_datetime(case["runs"][0]["start"], in_timezone=TIMEZONE)
        presence = GoldenPresence(case["presence"], first_start.timezone)
        measurement = Recorder(GoldenMeasurement(case["measurements"]), "measurement", calls)
        prediction = Recorder(
            GoldenPrediction(case["outdoor_temperature_c"], presence, first_start.start_of("day")),
            "prediction",
            calls,
        )
        with monkeypatch.context() as patch:
            patch.setattr(ThermalResolver, "measurement", measurement)
            patch.setattr(ThermalResolver, "prediction", prediction)
            patch.setattr(DeviceResolver, "measurement", measurement)
            patch.setattr(PlanningResolver, "prediction", prediction)
            captured = await run_case_with_patched_world(case, ems_world)
        assert any("forecast_zone" in key for key in calls)
        assert any("get_samples" in key for key in calls)

        replayed_case = {**case, "recorded_calls": json.loads(json.dumps(calls))}
        replayed = await run_case(replayed_case, ems_world, config_eos, monkeypatch)
        assert replayed == captured
        assert replayed[0]["error"] is None and replayed[0]["thermal_plans"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("name", "run"), replay_names())
    async def test_a_run_reproduces_its_golden_output(
        self,
        name: str,
        run: int,
        ems_world: EnergyManagement,
        config_eos: ConfigEOS,
        set_other_timezone: Callable[[str], str],
        is_finalize: bool,
    ) -> None:
        """The configuration and the run start are set to other values on purpose.

        The run must not read them: everything it needs is in the parameters.
        """
        if (name, run) not in QUICK_REPLAYS and not is_finalize:
            pytest.skip("Activate with pytest --finalize")
        # Another host zone, too: the run renders no value in the host's zone.
        set_other_timezone("Asia/Tokyo")
        parameters = parameters_from_dict(load_replay(name, run))
        stored_mode = parameters.task.objective.terminal_value.mode
        config_eos.merge_settings_from_dict(
            {
                "general": {"timezone": "America/New_York"},
                "prediction": {"hours": 30},
                "optimization": {
                    "algorithm": "OHMRAKEL42",
                    "ohmrakel42": {
                        "interval_sec": 900 if parameters.task.grid.interval_seconds == 3600 else 3600,
                        "horizon_hours": 6,
                        "tail_horizon_hours": 0,
                        "terminal_value_mode": "FIXED" if stored_mode == "AUTO" else "AUTO",
                        "penalties": {"ev_soc_miss": 99, "ac_charge_break_even": 3},
                        "search": {"effort": "LOW", "time_budget_seconds": 0.001},
                    },
                },
                "devices": {"max_electric_vehicles": 0, "max_home_appliances": 0},
            }
        )
        ems_world.set_start_datetime(to_datetime("2027-01-05T03:00:00+00:00", in_timezone="UTC"))
        optimizer = get_optimizer("OHMRAKEL42")
        assert optimizer is not None

        result = optimizer.run(parameters)
        optimization_solution, plan = await optimizer.convert(parameters, result)

        output = output_of(parameters, result, optimization_solution, plan)
        expected = json.loads(
            (DIR_GOLDEN / f"golden_{name}_expected.json").read_text(encoding="utf-8")
        )
        assert not golden_differences(expected[run], mask(json.loads(json.dumps(output))))


class TestParametersFromDict:
    """Replay files: the parameters of a run, stored and read back without loss."""

    @pytest.mark.parametrize(("name", "run"), replay_names())
    def test_the_round_trip_is_lossless(self, name: str, run: int) -> None:
        stored = load_replay(name, run)
        parameters = parameters_from_dict(stored)
        again = {"case": name, "run": run, **parameters_to_dict(parameters)}
        assert json.loads(json.dumps(again)) == stored

    def test_a_forecast_gap_survives_the_round_trip(self) -> None:
        """NaN (a gap the preparation keeps) and infinities are strings in the file."""
        parameters = parameters_from_dict(load_replay("simple_3600", 0))
        forecasts = parameters.task.forecasts
        assert forecasts.midnight_series is not None
        pv, load, prices, tariffs = (np.array(series) for series in forecasts.midnight_series)
        pv[3], load[4], prices[5] = math.nan, math.inf, -math.inf
        gappy = dataclasses.replace(
            parameters,
            task=dataclasses.replace(
                parameters.task,
                forecasts=dataclasses.replace(
                    forecasts, midnight_series=(pv, load, prices, tariffs)
                ),
            ),
        )
        data = json.loads(json.dumps(parameters_to_dict(gappy)))
        series = data["parameters"]["task"]["forecasts"]["midnight_series"]
        assert (series[0]["data"][3], series[1]["data"][4], series[2]["data"][5]) == (
            "nan",
            "inf",
            "-inf",
        )
        back = parameters_from_dict(data).task.forecasts.midnight_series
        assert back is not None
        assert math.isnan(back[0][3]) and back[1][4] == math.inf and back[2][5] == -math.inf
        assert parameters_to_dict(parameters_from_dict(data)) == data

    def test_another_format_is_rejected(self) -> None:
        stored = load_replay("simple_3600", 0)
        with pytest.raises(ValueError, match="Replay format 0 is not supported"):
            parameters_from_dict({**stored, "format": 0})


class TestGoldenDifferences:
    """Tests of ``golden_differences``."""

    def test_names_path_values_and_difference_of_a_number(self) -> None:
        stored = {"task": {"temperature_c": {"data": [19.25, 19.5]}}}
        new = {"task": {"temperature_c": {"data": [19.25, 19.51]}}}
        assert golden_differences(stored, new) == [
            "/task/temperature_c/data[1]: 19.5 -> 19.51 (difference 0.01)"
        ]

    @pytest.mark.parametrize(
        ("stored", "new"),
        [
            # Last-bit noise seen on other CI runners (relative).
            (19.06440168089079, 19.064401680890793),
            (1278.819444444447, 1278.8194444444496),
            # Near zero (absolute).
            (2.7702445098414325e-07, 2.770244509841432e-07),
            (0.0, 1e-12),
        ],
    )
    def test_numbers_within_the_tolerance_are_equal(self, stored: float, new: float) -> None:
        assert golden_differences({"value": stored}, {"value": new}) == []

    def test_numbers_beyond_the_tolerance_differ(self) -> None:
        stored = 1000.0
        new = stored * (1 + 10 * GOLDEN_TOLERANCE)
        assert len(golden_differences({"value": stored}, {"value": new})) == 1
        assert len(golden_differences({"value": 0.0}, {"value": 10 * GOLDEN_TOLERANCE})) == 1

    def test_names_changed_keys_lengths_and_values(self) -> None:
        stored = {"a": 1, "b": [1, 2], "c": "x"}
        new = {"b": [1], "c": "y", "d": True}
        assert golden_differences(stored, new) == [
            "/a: only in the stored value",
            "/b: length 2 -> 1",
            "/c: 'x' -> 'y'",
            "/d: only in the new value",
        ]

    def test_equal_replays_have_no_differences(self) -> None:
        stored = load_replay("simple_3600", 0)
        assert golden_differences(stored, json.loads(json.dumps(stored))) == []

    def test_the_search_path_statistics_are_not_compared(self) -> None:
        stored = [{"solution": {"statistics": {"accepted": {"battery": 21}, "passes": 34}}}]
        new = [{"solution": {"statistics": {"accepted": {"battery": 19}, "passes": 30}}}]
        assert golden_differences(stored, new) == []

    def test_the_end_of_the_search_and_the_statistics_keys_are_compared(self) -> None:
        stored = {"solution": {"statistics": {"stop": "converged", "clipped_slots": 0, "passes": 3}}}
        new = {"solution": {"statistics": {"stop": "time", "clipped_slots": 2}}}
        assert golden_differences(stored, new) == [
            "/solution/statistics/clipped_slots: 0 -> 2 (difference 2)",
            "/solution/statistics/passes: only in the stored value",
            "/solution/statistics/stop: 'converged' -> 'time'",
        ]

    def test_statistics_elsewhere_are_compared(self) -> None:
        stored = {"parameters": {"statistics": {"passes": 3}}}
        new = {"parameters": {"statistics": {"passes": 4}}}
        assert golden_differences(stored, new) == [
            "/parameters/statistics/passes: 3 -> 4 (difference 1)"
        ]

    def test_lines_are_limited(self) -> None:
        lines = golden_differences(list(range(5)), list(range(10, 15)), limit=2)
        assert lines[:2] == ["[0]: 0 -> 10 (difference 10)", "[1]: 1 -> 11 (difference 10)"]
        assert lines[2] == "... and 3 more differences"
