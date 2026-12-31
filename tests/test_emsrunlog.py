"""Tests of the run log of an energy management run."""

import asyncio
import json
import os
import platform
import re
import time
import typing
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from loguru import logger

from aeoz.config.config import ConfigEOS, SettingsEOS
from aeoz.config.configsecrets import MASK as SECRET_MASK
from aeoz.core import ems as ems_module
from aeoz.core import emsrunlog
from aeoz.core.ems import EnergyManagement, PredictionUpdateError
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.emsrunlog import (
    MAX_TEXT_LENGTH,
    RUN_LOG_DIRECTORY,
    RunEnvironment,
    RunLog,
    RunLogSummary,
    collect_run_issues,
    config_snapshot,
    is_private_setting,
    list_run_logs,
    load_run_log,
    report_run_failure,
    report_run_issue,
    save_run_log,
)
from aeoz.core.pydantic import BaseModel
from aeoz.core.version import __version__
from aeoz.optimization.optimizer import RunClock
from aeoz.optimization.preparationlog import (
    report_forecast_coverage,
    report_preparation_issue,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime, to_duration

ACQUISITION = EnergyManagementStage.DATA_ACQUISITION
OPTIMIZATION = EnergyManagementStage.OPTIMIZATION


def _log() -> RunLog:
    return RunLog(algorithm="GENETIC", start_datetime=to_datetime("2026-12-09T10:00:00Z"))


def _raise_in_aeoz() -> None:
    """Raise an exception in AEOZ code: a date-time that cannot be parsed."""
    to_datetime("no date-time")


class TestReportRunIssue:
    """report_run_issue() records a structured entry and writes the application log."""

    def test_adds_the_entry_to_the_open_log_and_logs_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue(
                "ERROR", "adapter", "Adapter failed.", parameter="host", consequence="Skipped."
            )
        (issue,) = log.issues
        assert (issue.severity, issue.component, issue.parameter, issue.consequence) == (
            "ERROR",
            "adapter",
            "host",
            "Skipped.",
        )
        assert issue.stage is None
        assert "Adapter failed. Skipped." in caplog.text

    def test_names_the_caller_as_origin_of_the_log_line(self) -> None:
        names: list[str] = []
        sink = logger.add(lambda message: names.append(message.record["function"]))
        try:
            report_run_issue("WARNING", "x", "message")
        finally:
            logger.remove(sink)
        assert names == ["test_names_the_caller_as_origin_of_the_log_line"]

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_run_issue("WARNING", "devices.batteries.battery1", "No SoC.")
        assert "No SoC." in caplog.text

    def test_cuts_long_texts(self) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("WARNING", "x", "a" * (MAX_TEXT_LENGTH + 100))
        assert len(log.issues[0].message) == MAX_TEXT_LENGTH

    @pytest.mark.parametrize(
        "text, secret",
        [
            ("GET https://api.example.com/v1?apikey=abc123&lat=1 failed", "abc123"),
            ("GET https://api.example.com/v1?key=abc123 failed", "abc123"),
            ("Login failed for http://eos:hunter2@host:8086/db", "hunter2"),
            ("Request refused: access_token=tok-1 expired", "tok-1"),
            ("Bad config {'api_key': 'k-9'}", "k-9"),
            ("Header Authorization: Bearer eyJhbGciOi.payload rejected", "eyJhbGciOi.payload"),
            ("Header Authorization: Basic dXNlcjpwYXNz rejected", "dXNlcjpwYXNz"),
            ("Bad config password = 'my secret pw' ignored", "my secret pw"),
            ("Login failed for https://eos:p@ss@host/db", "p@ss"),
            ("Bad config password='abc def", "abc def"),
        ],
    )
    def test_masks_secrets(self, text: str, secret: str) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "prediction", text, consequence=f"Retry {text}")
            logger.warning(text)
        assert len(log.issues) == 2  # reported and captured
        for issue in log.issues:
            assert secret not in issue.message and emsrunlog.MASK in issue.message
        assert secret not in (log.issues[0].consequence or "")

    @pytest.mark.parametrize(
        "text",
        [
            "measurement_key_soc_factor of battery1 not set: token budget 5 of 10.",
            "access_token: not set, using none.",
            "max_tokens=5 of the provider.",
            "Basic settings of battery1 are used.",
            "Authorization: not set.",
            "Missing bearer token.",
        ],
    )
    def test_keeps_texts_without_secrets(self, text: str) -> None:
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "devices", text, parameter="access_token")
        assert (log.issues[0].message, log.issues[0].parameter) == (text, "access_token")

    def test_masks_long_texts_fast(self) -> None:
        text = "a" * 20_000 + " token=abc"
        start = time.monotonic()
        with collect_run_issues(_log()) as log:
            report_run_issue("WARNING", "prediction", text)
        assert time.monotonic() - start < 1.0
        assert len(log.issues[0].message) == MAX_TEXT_LENGTH

    def test_keeps_at_most_max_issues_and_counts_the_rest(self) -> None:
        with collect_run_issues(_log()) as log:
            for number in range(emsrunlog.MAX_ISSUES + 5):
                report_run_issue("WARNING", "prediction", f"Problem {number}.")
        # A problem that is not listed is counted once, like a listed one.
        with collect_run_issues(log):
            report_run_issue("WARNING", "prediction", f"Problem {emsrunlog.MAX_ISSUES}.")
        assert len(log.issues) == emsrunlog.MAX_ISSUES
        assert log.omitted == 5
        assert log.model_dump()["omitted"] == 5

    def test_a_failing_entry_does_not_raise(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(**kwargs: Any) -> None:
            raise ValueError("broken")

        monkeypatch.setattr(emsrunlog, "RunIssue", fail)
        with collect_run_issues(_log()) as log:
            report_run_issue("ERROR", "x", "message")
        assert log.issues == []


class TestReportRunFailure:
    """report_run_failure() logs the traceback and records the failure, not an issue."""

    def test_records_the_failure_in_the_current_stage(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            log.begin_stage(ACQUISITION)
            try:
                raise ConnectionError("token=abc123 refused")
            except ConnectionError as exc:
                report_run_failure("Adapter update failed.", exc)
        (failure,) = log.failures
        assert (failure.stage, failure.message) == (ACQUISITION, "Adapter update failed.")
        assert failure.exceptions[0].message == f"token={emsrunlog.MASK} refused"
        assert _stages(log) == [(ACQUISITION, "failed")]
        assert log.issues == []
        assert "Adapter update failed." in caplog.text and "Traceback" in caplog.text

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_run_failure("Adapter update failed.", RuntimeError("down"))
        assert "Adapter update failed." in caplog.text


class TestCollectRunIssues:
    """collect_run_issues() captures the other warnings and errors of the run."""

    def test_captures_other_warnings_and_errors_once(self) -> None:
        with collect_run_issues(_log()) as log:
            logger.info("not a problem")
            logger.warning("Forecast {} incomplete", "pv")
            logger.critical("broken")
            report_run_issue("ERROR", "optimization.genetic", "reported")
        assert [(i.severity, i.message, i.parameter) for i in log.issues] == [
            ("WARNING", "Forecast pv incomplete", None),
            ("ERROR", "broken", None),
            ("ERROR", "reported", None),
        ]
        # Captured entries name the module that logged them.
        assert log.issues[0].component == __name__
        assert (log.errors, log.warnings) == (2, 1)

    def test_stops_capturing_when_closed(self) -> None:
        with collect_run_issues(_log()) as log:
            pass
        logger.warning("after the run")
        report_run_issue("ERROR", "x", "after the run")
        assert log.issues == []

    def test_ignores_other_tasks(self) -> None:
        async def other(started: asyncio.Event, go: asyncio.Event) -> None:
            started.set()
            await go.wait()
            logger.warning("from another task")

        async def main() -> RunLog:
            started, go = asyncio.Event(), asyncio.Event()
            task = asyncio.create_task(other(started, go))
            await started.wait()
            with collect_run_issues(_log()) as log:
                go.set()
                await task
                logger.warning("from the run")
            return log

        log = asyncio.run(main())
        assert [issue.message for issue in log.issues] == ["from the run"]

    def test_empty_log(self) -> None:
        with collect_run_issues(_log()) as log:
            pass
        assert (log.issues, log.errors, log.warnings) == ([], 0, 0)
        dumped = log.model_dump(mode="json")
        assert (dumped["errors"], dumped["warnings"], dumped["algorithm"]) == (0, 0, "GENETIC")
        assert (dumped["outcome"], dumped["stages"], dumped["failures"]) == ("running", [], [])

    def test_tags_issues_with_the_stage_they_were_met_in(self) -> None:
        with collect_run_issues(_log()) as log:
            logger.warning("before the stages")
            log.begin_stage(ACQUISITION)
            logger.warning("adapter slow")
            log.begin_stage(OPTIMIZATION)
            report_run_issue("ERROR", "optimization.genetic", "Bad value.")
            log.close("completed")
            logger.warning("after the stages")
        assert [(i.stage, i.message) for i in log.issues] == [
            (None, "before the stages"),
            (ACQUISITION, "adapter slow"),
            (OPTIMIZATION, "Bad value."),
            (None, "after the stages"),
        ]


class TestRunLogStages:
    """The stages of a run and its outcome."""

    def test_a_new_stage_ends_the_previous_one(self) -> None:
        log = _log()
        assert log.current_stage() is None
        log.begin_stage(ACQUISITION)
        assert log.current_stage() == ACQUISITION
        assert (log.stages[0].outcome, log.stages[0].end_datetime) == ("running", None)
        log.begin_stage(OPTIMIZATION)
        assert [(s.stage, s.outcome) for s in log.stages] == [
            (ACQUISITION, "ok"),
            (OPTIMIZATION, "running"),
        ]
        assert log.stages[0].end_datetime is not None
        assert log.current_stage() == OPTIMIZATION

    def test_close_ends_the_stage_and_sets_outcome_and_end(self) -> None:
        log = _log()
        log.begin_stage(ACQUISITION)
        log.close("completed")
        assert (log.outcome, log.current_stage()) == ("completed", None)
        assert log.end_datetime is not None and log.stages[0].outcome == "ok"

    def test_a_stage_with_a_failure_stays_failed(self) -> None:
        log = _log()
        log.begin_stage(ACQUISITION)
        log.record_failure(RuntimeError("adapter down"))
        # The run goes on in the stage after the failure.
        assert log.current_stage() == ACQUISITION
        log.begin_stage(OPTIMIZATION)
        log.record_failure(RuntimeError("solver crashed"))
        log.close("failed")
        assert [(s.stage, s.outcome) for s in log.stages] == [
            (ACQUISITION, "failed"),
            (OPTIMIZATION, "failed"),
        ]
        assert [f.stage for f in log.failures] == [ACQUISITION, OPTIMIZATION]
        assert log.outcome == "failed"

    def test_end_stage_without_stage_does_nothing(self) -> None:
        log = _log()
        log.end_stage("failed")
        assert log.stages == []


class TestRecordFailure:
    """RunLog.record_failure() keeps the exception chain without source or local data."""

    def test_records_type_message_and_frames(self) -> None:
        log = _log()
        try:
            _raise_in_aeoz()
        except Exception as exc:
            log.record_failure(exc)
        (failure,) = log.failures
        assert failure.stage is None
        exception = failure.exceptions[0]
        assert exception.type == "ValueError"
        assert "no date-time" in exception.message
        functions = [frame.function for frame in exception.frames]
        assert functions[:2] == ["test_records_type_message_and_frames", "_raise_in_aeoz"]
        # Frames in AEOZ code are relative to the directory of the package; this test module
        # lies outside the known directories.
        assert exception.frames[0].file is None
        aeoz_files = {frame.file for frame in exception.frames[2:]}
        assert "aeoz/utils/datetimeutil.py" in aeoz_files
        assert all(not (frame.file or "").startswith("/") for frame in exception.frames)
        dumped = log.model_dump(mode="json")
        assert set(dumped["failures"][0]["exceptions"][0]["frames"][0]) == {
            "file",
            "line",
            "function",
        }

    def test_records_causes_and_contexts_but_not_suppressed_ones(self) -> None:
        log = _log()
        try:
            try:
                raise KeyError("inner")
            except KeyError as inner:
                raise RuntimeError("outer") from inner
        except RuntimeError as exc:
            log.record_failure(exc)
        try:
            try:
                raise KeyError("handled")
            except KeyError:
                raise ValueError("while handling")  # noqa: B904 - the context is the point
        except ValueError as exc:
            log.record_failure(exc)
        try:
            try:
                raise KeyError("hidden")
            except KeyError:
                raise ValueError("suppressed") from None
        except ValueError as exc:
            log.record_failure(exc)
        assert [[e.type for e in f.exceptions] for f in log.failures] == [
            ["RuntimeError", "KeyError"],
            ["ValueError", "KeyError"],
            ["ValueError"],
        ]

    def test_qualifies_types_outside_builtins(self) -> None:
        log = _log()
        log.record_failure(asyncio.CancelledError())
        assert log.failures[0].exceptions[0].type == "asyncio.exceptions.CancelledError"

    def test_masks_secrets_in_messages(self) -> None:
        log = _log()
        log.record_failure(ConnectionError("GET https://x.example/v1?apikey=abc123 failed"))
        message = log.failures[0].exceptions[0].message
        assert "abc123" not in message and emsrunlog.MASK in message

    def test_keeps_the_innermost_frames(self) -> None:
        def recurse(depth: int) -> None:
            if depth == 0:
                raise RecursionError("deep")
            recurse(depth - 1)

        log = _log()
        try:
            recurse(emsrunlog.MAX_FRAMES + 10)
        except RecursionError as exc:
            log.record_failure(exc)
        exception = log.failures[0].exceptions[0]
        assert len(exception.frames) == emsrunlog.MAX_FRAMES
        # MAX_FRAMES + 12 frames: this test and MAX_FRAMES + 11 calls of recurse().
        assert exception.omitted_frames == 12
        assert exception.frames[-1].function == "recurse"

    def test_keeps_the_first_failures_only(self) -> None:
        log = _log()
        for number in range(emsrunlog.MAX_FAILURES + 3):
            log.record_failure(RuntimeError(f"failure {number}"))
        assert len(log.failures) == emsrunlog.MAX_FAILURES
        assert log.failures[-1].exceptions[0].message == f"failure {emsrunlog.MAX_FAILURES - 1}"

    def test_an_exception_without_message_does_not_raise(self) -> None:
        class Unprintable(Exception):
            def __str__(self) -> str:
                raise TypeError("no text")

        log = _log()
        log.record_failure(Unprintable())
        assert log.failures[0].exceptions[0].message == ""


class TestRunEnvironment:
    """The versions recorded in a run log."""

    def test_records_the_versions_of_this_process(self) -> None:
        environment = _log().environment
        assert environment.model_dump() == RunEnvironment.current().model_dump()
        assert (environment.aeoz, environment.python, environment.os) == (
            __version__,
            platform.python_version(),
            platform.system(),
        )


# Names of settings that may tell where or who the user is, or how to reach the installation.
_PRIVATE_LOOKING = re.compile(
    r"(^|_)(host|port|url|path|subpath|file|ip|serial|user|latitude|longitude|locale|timezone"
    r"|region|zone|site|entity|ids?|name|label|alias|source|userhorizon|absences|json|sha256"
    r"|assumptions|address|mac|discovered)($|_|s$)"
)
# A description that says the value identifies a device or a host, whatever the field's name.
_PRIVATE_DESCRIBED = re.compile(
    r"serial number|\bserials?\b|IP(v4)? address|\baddress(es)? of\b|host ?name|MAC address"
    r"|identit(y|ies) of the device",
    re.IGNORECASE,
)

# Settings with a private-looking name that the snapshot keeps, and why.
_PUBLIC_SETTINGS = {
    # Identifiers of configured items, chosen in the configuration itself; the snapshot needs
    # them to tie devices, zones and controllers together.
    "BatteriesCommonSettings.device_id",
    "InverterCommonSettings.device_id",
    "InverterCommonSettings.battery_id",
    "HomeApplianceCommonSettings.device_id",
    "HeatSourceSettings.device_id",
    "HeatSourceSettings.zone_ids",
    "HeatPumpProfile.profile_id",
    "HeatPumpOperatingPoint.point_id",
    "ThermalZoneSettings.zone_id",
    "ThermalZoneSettings.presence_area_id",
    "ThermalTrackingSettings.zone_id",
    "AirFanLevel.level_id",
    "AirDistributionSettings.default_fan_level_id",
    "SmaStpeSettings.battery_id",
    "MQTTAdapterCommonSettings.device_ids",
    # Modbus unit IDs and a SMARD data filter: protocol values, not addresses.
    "SmaStpeSettings.unit_id",
    "BydBatteryBoxSettings.unit_id",
    "ElecPriceSMARDCommonSettings.filter_id",
    # Physical quantities and keys whose names only contain a private-looking word.
    "LoggingCommonSettings.file_level",
    "HeatPumpConfiguration.source_temperature_c",
    "HeatPumpConfiguration.source_temperature_measurement_key",
    "HeatPumpDefrostSettings.frost_zone_full_below_c",
    "HeatPumpDefrostSettings.frost_zone_end_c",
    "WaterDistributionSettings.source_mass_flow_kg_per_s",
    "ThermalTrackingSettings.source_max_age_seconds",
    # A switch whose description names the address it announces.
    "AEOZServerSettings.mdns_enabled",
}


def _models_in(annotation: Any) -> typing.Iterator[type[BaseModel]]:
    """The models an annotation refers to, also inside Optional, list, dict and unions."""
    if typing.get_origin(annotation) is None:
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            yield annotation
        return
    for argument in typing.get_args(annotation):
        yield from _models_in(argument)


def _unmarked_private_looking_settings() -> list[str]:
    """The private-looking settings that are neither marked nor known public.

    A setting looks private by its name, or by its description (a serial number, an address).
    """
    found: list[str] = []
    seen: set[type[BaseModel]] = set()
    pending: list[type[BaseModel]] = [SettingsEOS]
    while pending:
        model = pending.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, field in model.model_fields.items():
            if is_private_setting(field):
                continue
            nested = list(_models_in(field.annotation))
            pending.extend(nested)
            qualified = f"{model.__name__}.{name}"
            extra = field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}
            description = str(field.description or extra.get("description") or "")
            looks_private = _PRIVATE_LOOKING.search(name) or _PRIVATE_DESCRIBED.search(description)
            if not nested and looks_private and qualified not in _PUBLIC_SETTINGS:
                found.append(qualified)
    return sorted(set(found))


# Distinctive values of private and secret settings: none may appear in a snapshot.
_PRIVATE_VALUES = {
    "general/latitude": 47.123456,
    "general/longitude": 9.654321,
    "general/timezone_override": "Pacific/Chatham",
    "ems/notify_url": "http://notify-private.example/hook",
    "server/aeoz/host": "192.0.2.77",
    "server/aeoz/public_url": "https://api-private.example/api",
    "server/aeozdash/public_url": "https://dash-private.example",
    "server/trusted_hosts": ["host-private.example"],
    "server/frame_ancestors": ["https://frame-private.example"],
    "adapter/nodered/host": "192.0.2.79",
    "adapter/homeassistant/config_entity_ids": {"x": "sensor.private_config"},
    "adapter/homeassistant/load_emr_entity_ids": ["sensor.private_load"],
    "adapter/control/controllers": {
        "meter1": {"controller_type": "sma:energy-meter", "serial": 1357924680},
        "inverter1": {
            "controller_type": "sma:sunny-tripower-smart-energy",
            "host": "192.0.2.78",
            "battery_id": "battery1",
            "grid_power_key": "meter1:grid_net_w",
        },
    },
    "devices/batteries": {
        "battery1": {"device_id": "battery1", "discovered_as": ["sma:speedwire/serial:3015000000"]}
    },
    "devices/inverters": {
        "inv1": {"device_id": "inv1", "discovered_as": ["sma:speedwire/address:192.0.2.80"]}
    },
    "elecprice/tibber/home_id": "home-private-4711",
    "elecprice/tibber/access_token": "token-private-0815",
    "pvforecast/solcast/site_id": "site-private-2468",
    "pvforecast/solcast/api_key": "apikey-private-1357",
    "pvforecast/homeassistant/base_url": "http://ha-private.example:8123",
    "pvforecast/homeassistant/entity_id": "sensor.private_pv",
    "pvforecast/planes": [
        {"name": "garage-roof-private", "userhorizon": [11.1111, 22.2222]},
    ],
    "presence/absences": [
        {"start": "2026-12-24T08:00:00+01:00", "label": "holiday-private"},
    ],
}


# The texts of ``_PRIVATE_VALUES`` that tell something private.
_PRIVATE_TEXTS = (
    "47.123456",
    "9.654321",
    "Pacific/Chatham",
    "notify-private",
    "192.0.2.77",
    "api-private",
    "dash-private",
    "host-private",
    "frame-private",
    "192.0.2.79",
    "sensor.private_config",
    "sensor.private_load",
    "1357924680",
    "192.0.2.78",
    "home-private-4711",
    "token-private-0815",
    "site-private-2468",
    "apikey-private-1357",
    "ha-private",
    "sensor.private_pv",
    "garage-roof-private",
    "11.1111",
    "holiday-private",
)


class TestConfigSnapshot:
    """The configuration a run log keeps: no private settings, no secrets."""

    def test_every_private_looking_setting_is_classified(self) -> None:
        # A new setting with a private-looking name or description gets the marker
        # json_schema_extra={"diagnostics": "omit"}, or goes into _PUBLIC_SETTINGS with a reason.
        assert _unmarked_private_looking_settings() == []

    def test_private_and_secret_values_never_appear(
        self, config_eos: ConfigEOS, tmp_path: Path
    ) -> None:
        from aeoz.applications.aeozdash.aeozdashconfig import AEOZDASH_CONFIG

        AEOZDASH_CONFIG.set_value("links/aeoz_public_url", "https://private-api.example.com")
        for path, value in _PRIVATE_VALUES.items():
            config_eos.set_nested_value(path, value)
        import_file = tmp_path / "prices-private.json"
        import_file.write_text("{}", encoding="utf-8")
        config_eos.set_nested_value("elecprice/elecpriceimport/import_file_path", import_file)
        snapshot = config_snapshot(config_eos)
        assert snapshot is not None
        text = json.dumps(snapshot)
        assert "private-api.example.com" not in text
        assert [leak for leak in (*_PRIVATE_TEXTS, "prices-private") if leak in text] == []

    def test_marked_settings_are_left_out(self, config_eos: ConfigEOS) -> None:
        for path, value in _PRIVATE_VALUES.items():
            config_eos.set_nested_value(path, value)
        snapshot = config_snapshot(config_eos)
        assert snapshot is not None
        assert "latitude" not in snapshot["general"]
        assert "host" not in snapshot["server"]["aeoz"]
        assert "trusted_hosts" not in snapshot["server"]
        assert "frame_ancestors" not in snapshot["server"]
        assert "absences" not in snapshot["presence"]
        assert "home_id" not in snapshot["elecprice"]["tibber"]
        # Inside dicts and lists of models: the rest of the item stays.
        controllers = snapshot["adapter"]["control"]["controllers"]
        assert "serial" not in controllers["meter1"]
        assert "host" not in controllers["inverter1"]
        assert controllers["inverter1"]["battery_id"] == "battery1"
        battery = snapshot["devices"]["batteries"]["battery1"]
        assert "discovered_as" not in battery and battery["device_id"] == "battery1"
        assert "discovered_as" not in snapshot["devices"]["inverters"]["inv1"]
        plane = snapshot["pvforecast"]["planes"][0]
        assert "name" not in plane and "userhorizon" not in plane
        assert "peakpower" in plane
        # Kept: what explains the run.
        assert snapshot["optimization"]["algorithm"] == config_eos.optimization.algorithm

    def test_secrets_are_masked(self, config_eos: ConfigEOS) -> None:
        config_eos.set_nested_value("elecprice/tibber/access_token", "token-private-0815")
        snapshot = config_snapshot(config_eos)
        assert snapshot is not None
        assert snapshot["elecprice"]["tibber"]["access_token"] == SECRET_MASK

    def test_device_date_times_are_in_utc(self, config_eos: ConfigEOS) -> None:
        config_eos.set_nested_value("general/timezone_override", "Europe/Berlin")
        config_eos.set_nested_value(
            "devices/home_appliances",
            {"washer": {"deadline_datetime": "2026-09-16T07:30:00+02:00"}},
        )
        snapshot = config_snapshot(config_eos)
        assert snapshot is not None
        deadline = snapshot["devices"]["home_appliances"]["washer"]["deadline_datetime"]
        assert to_datetime(deadline).offset == 0
        assert to_datetime(deadline, in_timezone="UTC").format("HH:mm") == "05:30"

    def test_no_computed_settings(self, config_eos: ConfigEOS) -> None:
        snapshot = config_snapshot(config_eos)
        assert snapshot is not None
        assert "timezone" not in snapshot["general"]
        assert "config_file_path" not in snapshot["general"]

    def test_a_failing_snapshot_is_none_and_warned(
        self, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("dump failed")

        monkeypatch.setattr(type(config_eos), "model_dump", fail)
        log = _log()
        with collect_run_issues(log):
            assert config_snapshot(config_eos) is None
        assert [(i.severity, i.message) for i in log.issues] == [
            ("WARNING", "Run log configuration snapshot not taken: dump failed")
        ]


def _closed(outcome: str = "completed", error: bool = False) -> RunLog:
    """A closed run log with the given outcome, with one ERROR issue if ``error``."""
    log = _log()
    if error:
        with collect_run_issues(log):
            report_run_issue("ERROR", "test", "Broken.")
    log.close(outcome)  # type: ignore[arg-type]
    return log


class TestSaveRunLog:
    """Run logs of failed, aborted or erroneous runs are saved; the newest few are kept."""

    @pytest.mark.parametrize(
        ("outcome", "error", "saved"),
        [
            ("completed", False, False),
            ("completed", True, True),
            ("failed", False, True),
            ("aborted", False, True),
        ],
    )
    def test_saves_only_runs_that_need_attention(
        self, tmp_path: Path, outcome: str, error: bool, saved: bool
    ) -> None:
        log = _closed(outcome, error)
        path = save_run_log(log, tmp_path, keep=10)
        assert (path is not None) == saved
        if path is not None:
            assert path == tmp_path / RUN_LOG_DIRECTORY / f"{log.run_id}.json"
            loaded = RunLog.model_validate_json(path.read_bytes())
            assert loaded.model_dump() == log.model_dump()

    @pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX file modes")
    def test_the_directory_and_files_are_private(self, tmp_path: Path) -> None:
        path = save_run_log(_closed("failed"), tmp_path, keep=10)
        assert path is not None
        assert (path.parent.stat().st_mode & 0o777) == 0o700
        assert (path.stat().st_mode & 0o777) == 0o600

    def test_no_temporary_file_is_left_behind(self, tmp_path: Path) -> None:
        path = save_run_log(_closed("failed"), tmp_path, keep=10)
        assert path is not None
        assert [entry.name for entry in path.parent.iterdir()] == [path.name]

    def test_keeps_the_newest(self, tmp_path: Path) -> None:
        older = [_closed("failed") for _ in range(3)]
        for seconds, log in enumerate(older, start=1):
            path = save_run_log(log, tmp_path, keep=10)
            assert path is not None
            os.utime(path, ns=(seconds * 10**9, seconds * 10**9))
        newest = _closed("failed")
        save_run_log(newest, tmp_path, keep=2)
        assert [s.run_id for s in list_run_logs(tmp_path)] == [newest.run_id, older[2].run_id]

    def test_keep_zero_saves_none(self, tmp_path: Path) -> None:
        assert save_run_log(_closed("failed"), tmp_path, keep=0) is None
        assert not (tmp_path / RUN_LOG_DIRECTORY).exists()

    def test_without_output_path_the_log_is_not_saved(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        log = _closed("failed")
        with caplog.at_level("WARNING"):
            assert save_run_log(log, None, keep=10) is None
        assert f"Run log {log.run_id} not saved" in caplog.text

    def test_a_symbolic_link_directory_is_refused(self, tmp_path: Path) -> None:
        target = tmp_path / "elsewhere"
        target.mkdir()
        (tmp_path / RUN_LOG_DIRECTORY).symlink_to(target)
        assert save_run_log(_closed("failed"), tmp_path, keep=10) is None
        assert list(target.iterdir()) == []

    def test_load_returns_the_saved_text(self, tmp_path: Path) -> None:
        log = _closed("failed")
        path = save_run_log(log, tmp_path, keep=10)
        assert path is not None
        assert load_run_log(tmp_path, log.run_id) == path.read_bytes()

    def test_load_of_an_unknown_run_fails(self, tmp_path: Path) -> None:
        save_run_log(_closed("failed"), tmp_path, keep=10)
        with pytest.raises(FileNotFoundError):
            load_run_log(tmp_path, uuid4())
        with pytest.raises(FileNotFoundError):
            load_run_log(None, uuid4())

    def test_load_refuses_a_symbolic_link(self, tmp_path: Path) -> None:
        log = _closed("failed")
        path = save_run_log(log, tmp_path, keep=10)
        assert path is not None
        other = uuid4()
        (path.parent / f"{other}.json").symlink_to(path)
        with pytest.raises(FileNotFoundError):
            load_run_log(tmp_path, other)

    def test_list_summarises_and_skips_other_files(self, tmp_path: Path) -> None:
        log = _closed("completed", error=True)
        save_run_log(log, tmp_path, keep=10)
        directory = tmp_path / RUN_LOG_DIRECTORY
        (directory / "notes.json").write_text("{}", encoding="utf-8")
        (directory / f"{uuid4()}.json").write_text("broken", encoding="utf-8")
        (summary,) = list_run_logs(tmp_path)
        assert (summary.run_id, summary.outcome, summary.errors, summary.algorithm) == (
            log.run_id,
            "completed",
            1,
            "GENETIC",
        )
        assert list_run_logs(None) == []

    def test_list_warns_of_an_unreadable_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        readable, unreadable = _closed("failed"), _closed("failed")
        save_run_log(readable, tmp_path, keep=10)
        broken = save_run_log(unreadable, tmp_path, keep=10)
        read_bytes = Path.read_bytes

        def refuse(path: Path) -> bytes:
            if path == broken:
                raise PermissionError("denied")
            return read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", refuse)
        with caplog.at_level("WARNING"):
            assert [s.run_id for s in list_run_logs(tmp_path)] == [readable.run_id]
        assert f"Could not read the saved run log {unreadable.run_id}.json" in caplog.text


class StubOptimizer:
    """An optimizer whose preparation reports one problem and logs one warning."""

    name = "STUB"

    def __init__(self, fail_run: bool = False) -> None:
        self.fail_run = fail_run
        self.log_during_run: Optional[RunLog] = None

    def run_clock(self) -> RunClock:
        return RunClock(slot_seconds=3600)

    async def prepare(
        self,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Any,
        overrides: Optional[Mapping[str, Any]] = None,
        *,
        predictions_updated: bool = False,
    ) -> str:
        report_preparation_issue(
            "ERROR", "optimization.stub", "Bad value.", parameter="value", consequence="Using 1."
        )
        logger.warning("Forecast incomplete")
        return "parameters"

    async def prepare_from_request(
        self,
        request: Any,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Any,
        overrides: Optional[Mapping[str, Any]] = None,
        *,
        predictions_updated: bool = False,
    ) -> str:
        report_preparation_issue("WARNING", "request", "Request value ignored.")
        return "parameters"

    def run(self, parameters: str) -> str:
        # Runs in an executor thread.
        self.log_during_run = EnergyManagement.optimization_run_log()
        logger.warning("Solver did not converge")
        if self.fail_run:
            raise RuntimeError("solver crashed")
        return "result"

    async def convert(self, parameters: str, result: str) -> tuple[Any, Any]:
        return Mock(), Mock()


@pytest.fixture
def stub_ems(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch) -> EnergyManagement:
    """A clean energy management without prediction or adapter input/output."""
    cls = EnergyManagement
    for name in (
        "_start_datetime",
        "_observation_datetime",
        "_last_run_datetime",
        "_plan",
        "_optimization_solution",
        "_run_log",
        "_optimization_run_log",
    ):
        monkeypatch.setattr(cls, name, None)
    monkeypatch.setattr(cls, "_optimizer_runs", {})
    monkeypatch.setattr(cls, "_stage", EnergyManagementStage.IDLE)
    monkeypatch.setattr(
        cls, "prediction", Mock(update_data=AsyncMock(), _container_lock=asyncio.Lock())
    )
    monkeypatch.setattr(cls, "adapter", Mock(update_data=AsyncMock()))
    monkeypatch.setattr(ems_module, "CacheEnergyManagementStore", Mock())
    monkeypatch.setattr(ems_module, "notify_optimization_completed", Mock())
    return cls()


def _use(monkeypatch: pytest.MonkeyPatch, optimizer: Optional[StubOptimizer]) -> None:
    monkeypatch.setattr(ems_module, "get_optimizer", lambda algorithm: optimizer)


START = to_datetime("2026-12-09T10:00:00+01:00", in_timezone="Europe/Berlin")
OPTIMIZE = EnergyManagementMode.OPTIMIZATION
PREDICT = EnergyManagementMode.PREDICTION
FORECAST = EnergyManagementStage.FORECAST_RETRIEVAL
PREPARATION = EnergyManagementStage.OPTIMIZATION_PREPARATION
DISPATCH = EnergyManagementStage.CONTROL_DISPATCH


def _stages(log: RunLog) -> list[tuple[EnergyManagementStage, str]]:
    return [(stage.stage, stage.outcome) for stage in log.stages]


class TestEnergyManagementRunLog:
    """The energy management records each run in a run log."""

    @pytest.mark.asyncio
    async def test_an_optimization_run_records_its_stages_and_issues(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        optimizer = StubOptimizer()
        _use(monkeypatch, optimizer)
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.optimization_run_log()
        assert log is not None and EnergyManagement.run_log() is log
        assert (log.mode, log.interval_seconds, log.outcome) == (OPTIMIZE, 3600, "completed")
        assert log.start_datetime == START and log.end_datetime is not None
        assert _stages(log) == [
            (ACQUISITION, "ok"),
            (FORECAST, "ok"),
            (PREPARATION, "ok"),
            (OPTIMIZATION, "ok"),
            (DISPATCH, "ok"),
        ]
        # The warning of the solver comes from the executor thread.
        assert [(i.stage, i.severity, i.component, i.message) for i in log.issues] == [
            (PREPARATION, "ERROR", "optimization.stub", "Bad value."),
            (PREPARATION, "WARNING", __name__, "Forecast incomplete"),
            (OPTIMIZATION, "WARNING", __name__, "Solver did not converge"),
        ]
        assert log.failures == []
        # The configuration the run started with, without private settings.
        assert log.config is not None and "latitude" not in log.config["general"]
        assert log.config["optimization"]["algorithm"] == "GENETIC"
        # Published when the run starts.
        assert optimizer.log_during_run is log
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_new_run_replaces_the_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        first = EnergyManagement.optimization_run_log()
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE, request=object())
        log = EnergyManagement.optimization_run_log()
        assert log is not None and first is not None and log is not first
        assert log.run_id != first.run_id
        assert [issue.message for issue in log.issues] == [
            "Request value ignored.",
            "Solver did not converge",
        ]

    @pytest.mark.asyncio
    async def test_a_failed_optimization_records_the_failure(
        self,
        stub_ems: EnergyManagement,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _use(monkeypatch, StubOptimizer(fail_run=True))
        result = await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        assert result is None and EnergyManagement.plan() is None
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "failed"
        assert _stages(log)[-1] == (OPTIMIZATION, "failed")
        (failure,) = log.failures
        assert failure.stage == OPTIMIZATION
        assert (failure.message or "").endswith(": Energy management optimization failed.")
        assert [(e.type, e.message) for e in failure.exceptions] == [
            ("RuntimeError", "solver crashed")
        ]
        # The application log has the traceback; the run log has it as failure, not as issue.
        assert "solver crashed" in caplog.text and "Traceback" in caplog.text
        assert all("optimization failed" not in issue.message for issue in log.issues)
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_failed_adapter_update_fails_its_stage_only(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        stub_ems.adapter.update_data = AsyncMock(side_effect=[ConnectionError("down"), None])
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "completed"
        assert _stages(log)[0] == (ACQUISITION, "failed")
        assert _stages(log)[-1] == (DISPATCH, "ok")
        (failure,) = log.failures
        assert failure.stage == ACQUISITION
        assert failure.exceptions[0].type == "ConnectionError"

    @pytest.mark.asyncio
    async def test_an_unknown_algorithm_aborts_the_run(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, None)
        assert await stub_ems.run(start_datetime=START, mode=OPTIMIZE) is None
        log = EnergyManagement.optimization_run_log()
        assert log is not None and log.outcome == "aborted"
        assert _stages(log)[-1] == (PREPARATION, "ok")
        assert [i.severity for i in log.issues] == ["ERROR"]
        assert "Unknown optimization algorithm" in log.issues[0].message

    @pytest.mark.asyncio
    async def test_a_prediction_run_keeps_the_latest_optimization_log(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        optimization_log = EnergyManagement.optimization_run_log()
        await stub_ems.run(start_datetime=START, mode=PREDICT)
        log = EnergyManagement.run_log()
        assert log is not None and log is not optimization_log
        assert (log.mode, log.algorithm, log.interval_seconds, log.outcome) == (
            PREDICT,
            None,
            None,
            "completed",
        )
        assert _stages(log) == [(ACQUISITION, "ok"), (FORECAST, "ok")]
        assert EnergyManagement.optimization_run_log() is optimization_log

    @pytest.mark.asyncio
    async def test_a_failed_prediction_run_fails(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stub_ems.prediction.update_data = AsyncMock(side_effect=RuntimeError("provider down"))
        with pytest.raises(PredictionUpdateError):
            await stub_ems.run(start_datetime=START, mode=PREDICT)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert _stages(log)[-1] == (FORECAST, "failed")
        assert [f.exceptions[0].type for f in log.failures] == ["RuntimeError"]

    @pytest.mark.asyncio
    async def test_an_unexpected_exception_fails_the_run_and_is_raised(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        monkeypatch.setattr(
            ems_module, "CacheEnergyManagementStore", Mock(side_effect=RuntimeError("cache"))
        )
        with pytest.raises(RuntimeError, match="cache"):
            await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert log.failures[0].message == "Energy management run failed."
        assert _stages(log) == [(ACQUISITION, "failed")]
        assert EnergyManagement.stage() == EnergyManagementStage.IDLE

    @pytest.mark.asyncio
    async def test_a_cancelled_run_is_aborted(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        stub_ems.prediction.update_data = AsyncMock(side_effect=asyncio.CancelledError())
        with pytest.raises(asyncio.CancelledError):
            await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "aborted"
        assert log.failures == []

    @pytest.mark.asyncio
    async def test_a_provider_update_is_a_prediction_run(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        provider = Mock(update_data=AsyncMock(side_effect=[None, RuntimeError("down")]))
        stub_ems.prediction.provider_by_id = Mock(return_value=provider)
        await stub_ems.update_prediction_provider("Provider")
        log = EnergyManagement.run_log()
        assert log is not None and (log.mode, log.outcome) == (PREDICT, "completed")
        assert _stages(log) == [(FORECAST, "ok")]
        assert log.config is not None and "general" in log.config
        with pytest.raises(PredictionUpdateError):
            await stub_ems.update_prediction_provider("Provider")
        log = EnergyManagement.run_log()
        assert log is not None and log.outcome == "failed"
        assert log.failures[0].message == "Prediction provider Provider update failed."
        assert EnergyManagement.optimization_run_log() is None

    @pytest.mark.asyncio
    async def test_the_log_of_a_failed_run_is_saved(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch, config_eos: ConfigEOS
    ) -> None:
        _use(monkeypatch, StubOptimizer(fail_run=True))
        await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        log = EnergyManagement.optimization_run_log()
        assert log is not None
        saved = load_run_log(config_eos.general.data_output_path, log.run_id)
        assert RunLog.model_validate_json(saved).outcome == "failed"

    @pytest.mark.asyncio
    async def test_the_log_of_a_clean_run_is_not_saved(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch, config_eos: ConfigEOS
    ) -> None:
        provider = Mock(update_data=AsyncMock(side_effect=[None, RuntimeError("down")]))
        stub_ems.prediction.provider_by_id = Mock(return_value=provider)
        output = config_eos.general.data_output_path
        await stub_ems.update_prediction_provider("Provider")
        assert list_run_logs(output) == []
        with pytest.raises(PredictionUpdateError):
            await stub_ems.update_prediction_provider("Provider")
        log = EnergyManagement.run_log()
        assert log is not None
        assert [s.run_id for s in list_run_logs(output)] == [log.run_id]

    @pytest.mark.asyncio
    async def test_a_cancelled_run_is_saved(
        self, stub_ems: EnergyManagement, monkeypatch: pytest.MonkeyPatch, config_eos: ConfigEOS
    ) -> None:
        _use(monkeypatch, StubOptimizer())
        stub_ems.prediction.update_data = AsyncMock(side_effect=asyncio.CancelledError())
        with pytest.raises(asyncio.CancelledError):
            await stub_ems.run(start_datetime=START, mode=OPTIMIZE)
        (summary,) = list_run_logs(config_eos.general.data_output_path)
        assert summary.outcome == "aborted"


class TestRunLogInstants:
    """Every instant of a run log is in UTC: a shared log tells no UTC offset (timezones skill)."""

    @pytest.mark.parametrize("host_timezone", ["Asia/Kathmandu", "America/St_Johns"])
    def test_in_utc_on_any_host(self, set_other_timezone: Any, host_timezone: str) -> None:
        set_other_timezone(host_timezone)
        log = RunLog(start_datetime=to_datetime("2026-12-09T11:00:00+01:00"))
        with collect_run_issues(log):
            log.begin_stage(EnergyManagementStage.OPTIMIZATION)
            report_preparation_issue("ERROR", "prediction", "Reported.")
            logger.warning("Captured.")
            try:
                raise RuntimeError("Failed")
            except RuntimeError as exc:
                log.record_failure(exc)
            log.close("failed")
        instants = [
            log.start_datetime,
            log.end_datetime,
            log.stages[0].start_datetime,
            log.stages[0].end_datetime,
            log.failures[0].timestamp,
            *(issue.timestamp for issue in log.issues),
        ]
        assert len(log.issues) == 2
        assert all(
            instant is not None and instant.utcoffset() == to_duration(0) for instant in instants
        )
        assert log.start_datetime == to_datetime("2026-12-09T10:00:00Z")
        assert "+05:45" not in log.model_dump_json() and "-03:30" not in log.model_dump_json()


class TestRunLogSummaryFields:
    def test_failed_stage(self) -> None:
        log = _log()
        assert log.failed_stage is None
        log.begin_stage(EnergyManagementStage.DATA_ACQUISITION)
        log.end_stage("failed")
        log.begin_stage(EnergyManagementStage.OPTIMIZATION)
        assert log.failed_stage == EnergyManagementStage.DATA_ACQUISITION
        try:
            raise RuntimeError("Failed")
        except RuntimeError as exc:
            log.record_failure(exc)
        # The stage of the first failure counts first.
        assert log.failed_stage == EnergyManagementStage.OPTIMIZATION
        log.close("failed")
        assert RunLogSummary.of(log).failed_stage == EnergyManagementStage.OPTIMIZATION

    def test_horizon_from_the_forecast_coverage(self) -> None:
        log = _log()
        assert log.horizon_hours is None
        with collect_run_issues(log):
            report_forecast_coverage(
                "load",
                [1.0] * 30,
                origin=to_datetime("2026-12-09T00:00:00Z"),
                interval_seconds=900,
                first=4,
                last=4 + 96,
                filled_slots=0,
                fallback=None,
            )
        assert log.horizon_hours == 24.0
        assert log.model_dump(mode="json")["horizon_hours"] == 24.0

    def test_a_saved_run_log_is_logged_with_its_run_id(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        log = _closed("failed")
        path = save_run_log(log, tmp_path, keep=10)
        assert f"Run log {log.run_id} saved: {path}" in caplog.text

    def test_without_saving_the_run_id_is_logged_too(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        log = _closed("failed")
        assert save_run_log(log, tmp_path, keep=0) is None
        assert f"Run log {log.run_id} not saved: ems.run_log_keep is 0" in caplog.text
        completed = _closed("completed")
        save_run_log(completed, tmp_path, keep=0)
        assert str(completed.run_id) not in caplog.text
