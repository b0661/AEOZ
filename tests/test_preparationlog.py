"""Tests of the log of the problems met by the parameter preparation."""

from typing import Any

import pytest
from loguru import logger

from aeoz.core.emsrunlog import ForecastCoverage, RunLog, collect_run_issues
from aeoz.optimization.preparationlog import (
    ForecastSource,
    fill_fallback,
    forecast_source,
    report_forecast_coverage,
    report_preparation_issue,
)
from aeoz.utils.datetimeutil import to_datetime


def _log() -> RunLog:
    return RunLog(algorithm="GENETIC", start_datetime=to_datetime("2026-12-09T10:00:00Z"))


class TestReportPreparationIssue:
    """report_preparation_issue() records a structured entry in the run log and logs it.

    Masking, cutting and the limits of the entries are tested with ``report_run_issue()`` in
    ``test_emsrunlog.py``.
    """

    def test_adds_the_entry_to_the_open_log_and_logs_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            report_preparation_issue(
                "ERROR",
                "optimization.genetic",
                "optimization.genetic.horizon_hours -1 is not positive.",
                parameter="horizon_hours",
                consequence="Using 24.",
            )
        (issue,) = log.issues
        assert (issue.severity, issue.component, issue.parameter) == (
            "ERROR",
            "optimization.genetic",
            "horizon_hours",
        )
        assert issue.message == "optimization.genetic.horizon_hours -1 is not positive."
        assert issue.consequence == "Using 24."
        assert (log.errors, log.warnings) == (1, 0)
        assert "horizon_hours -1 is not positive. Using 24." in caplog.text

    def test_prefixes_the_application_log_and_adds_a_problem_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        with collect_run_issues(_log()) as log:
            for _ in range(2):
                report_preparation_issue(
                    "ERROR",
                    "prediction",
                    "prediction.hours not set.",
                    consequence="Using 48.",
                    log_prefix="GENETIC: ",
                )
        assert [issue.message for issue in log.issues] == ["prediction.hours not set."]
        assert "GENETIC: prediction.hours not set. Using 48." in caplog.text

    def test_names_the_preparation_as_origin_of_the_log_line(self) -> None:
        names: list[str] = []
        sink = logger.add(lambda message: names.append(message.record["function"]))
        try:
            report_preparation_issue("WARNING", "x", "message")
        finally:
            logger.remove(sink)
        assert names == ["test_names_the_preparation_as_origin_of_the_log_line"]

    def test_without_open_log_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        report_preparation_issue("WARNING", "devices.batteries.battery1", "No SoC.")
        assert "No SoC." in caplog.text


ORIGIN = to_datetime("2026-12-09T00:00:00Z")
NAN = float("nan")


def _coverage(values: list[float], **kwargs: Any) -> list[ForecastCoverage]:
    """Report the coverage of slots 2..6 of hourly values in an open run log."""
    arguments: dict[str, Any] = {
        "origin": ORIGIN,
        "interval_seconds": 3600,
        "first": 2,
        "last": 6,
        "filled_slots": 0,
        "fallback": "zero",
        "keys": ("pvforecast_ac_power",),
        "provider": "PVForecastAkkudoktor",
    }
    arguments.update(kwargs)
    with collect_run_issues(_log()) as log:
        report_forecast_coverage("pv_forecast", values, **arguments)
    return log.forecast_coverage


class TestReportForecastCoverage:
    """report_forecast_coverage() records counts and times of the control horizon only."""

    def test_complete(self) -> None:
        (coverage,) = _coverage([NAN, NAN, 1.0, 2.0, 3.0, 4.0, NAN])
        assert coverage.status == "complete"
        assert (coverage.slots, coverage.available_slots, coverage.missing_slots) == (4, 4, 0)
        assert coverage.horizon_start == to_datetime("2026-12-09T02:00:00Z")
        assert coverage.horizon_end == to_datetime("2026-12-09T06:00:00Z")
        assert coverage.available_until == coverage.horizon_end
        assert coverage.first_missing is None
        assert (coverage.keys, coverage.provider) == (
            ["pvforecast_ac_power"],
            "PVForecastAkkudoktor",
        )

    def test_gap_at_the_end(self) -> None:
        # The series ends one slot before the control horizon does.
        (coverage,) = _coverage([1.0, 1.0, 1.0, 2.0, 3.0], filled_slots=1)
        assert (coverage.status, coverage.available_slots, coverage.missing_slots) == (
            "incomplete",
            3,
            1,
        )
        assert coverage.filled_slots == 1
        assert coverage.available_until == to_datetime("2026-12-09T05:00:00Z")
        assert coverage.first_missing == to_datetime("2026-12-09T05:00:00Z")

    def test_gap_in_the_middle(self) -> None:
        (coverage,) = _coverage([0.0, 0.0, 1.0, NAN, float("inf"), 4.0])
        assert (coverage.status, coverage.missing_slots) == ("incomplete", 2)
        assert coverage.first_missing == to_datetime("2026-12-09T03:00:00Z")
        assert coverage.available_until == to_datetime("2026-12-09T06:00:00Z")

    def test_unavailable(self) -> None:
        (coverage,) = _coverage([], provider=None)
        assert (coverage.status, coverage.available_slots) == ("unavailable", 0)
        assert coverage.available_until is None
        assert coverage.first_missing == coverage.horizon_start
        assert coverage.provider is None

    def test_negative_energy_is_not_available(self) -> None:
        values = [0.0, 0.0, 1.0, -1.0, 3.0, 4.0]
        assert _coverage(values)[0].missing_slots == 0
        assert _coverage(values, non_negative=True)[0].missing_slots == 1

    def test_holds_no_forecast_value(self) -> None:
        (coverage,) = _coverage([0.0, 0.0, 1234.5, 2345.5, 3456.5, 4567.5])
        text = coverage.model_dump_json()
        for value in ("1234", "2345", "3456", "4567"):
            assert value not in text

    def test_a_later_report_of_the_input_replaces_the_earlier(self) -> None:
        with collect_run_issues(_log()) as log:
            for values in ([], [1.0] * 6):
                report_forecast_coverage(
                    "load",
                    values,
                    origin=ORIGIN,
                    interval_seconds=3600,
                    first=2,
                    last=6,
                    filled_slots=0,
                    fallback=None,
                )
            report_forecast_coverage(
                "elec_price",
                [],
                origin=ORIGIN,
                interval_seconds=3600,
                first=2,
                last=6,
                filled_slots=4,
                fallback=fill_fallback(None),
            )
        assert [(c.input, c.status) for c in log.forecast_coverage] == [
            ("load", "complete"),
            ("elec_price", "unavailable"),
        ]

    def test_never_raises(self) -> None:
        coverage = _coverage(["not a number"], first=0, last=1)  # type: ignore[list-item]
        assert coverage == []

    def test_without_open_log_records_nothing(self) -> None:
        report_forecast_coverage(
            "load",
            [],
            origin=ORIGIN,
            interval_seconds=3600,
            first=0,
            last=1,
            filled_slots=0,
            fallback=None,
        )


class TestForecastSource:
    def test_from_a_prediction_key_or_the_request(self) -> None:
        assert forecast_source("load", "loadforecast_power_w", "LoadAkkudoktor", False) == (
            ForecastSource("load", ("loadforecast_power_w",), "LoadAkkudoktor")
        )
        assert forecast_source("load", "loadforecast_power_w", "LoadAkkudoktor", True) == (
            ForecastSource("load", (), "request")
        )

    def test_fallback_texts(self) -> None:
        assert fill_fallback(0.0) == "zero"
        assert fill_fallback(125.0) == "fixed default value"
        assert fill_fallback(None).startswith("last known value")
