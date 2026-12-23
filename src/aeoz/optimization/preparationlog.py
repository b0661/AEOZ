"""Report the problems the parameter preparation of an optimization run meets.

Parameter preparation never fails: an invalid or missing input gets a fallback and the problem
is reported. An optimizer's parameter preparation reports a problem with
``report_preparation_issue()``: it writes the application log and adds an entry with the
component, the parameter and the consequence to the run log of the energy management run
(``aeoz.core.emsrunlog``), so users can see why the optimization input differs from their
configuration.

The preparation also reports how much of the control horizon each forecast input it reads
covered, with ``report_forecast_coverage()``: the run log gets the counts and times, never the
forecast values.

Reporting never raises: reporting a problem must not stop the preparation.
"""

import math
from collections.abc import Sequence
from typing import NamedTuple, Optional, Union

import numpy as np
from loguru import logger

from aeoz.core.emsrunlog import (
    ForecastCoverage,
    RunSeverity,
    record_forecast_coverage,
    report_run_issue,
)
from aeoz.utils.datetimeutil import DateTime, to_datetime


def report_preparation_issue(
    severity: RunSeverity,
    component: str,
    message: str,
    parameter: Optional[str] = None,
    consequence: Optional[str] = None,
    log_prefix: str = "",
) -> None:
    """Log a problem of the parameter preparation and add it to the open run log.

    The application log gets ``log_prefix``, ``message`` and ``consequence`` as one line. Without
    an open run log (e.g. outside an energy management run) the problem is only logged. A
    problem already in the log is not added again. Never raises.

    Args:
        severity: ``"ERROR"`` for an invalid or missing input, ``"WARNING"`` for a fallback that
            may be intended.
        component: Configuration section or part of AEOZ the problem is in, e.g.
            ``"optimization.genetic"`` or ``"devices.batteries.battery1"``.
        message: The problem in plain words; no secrets and no large values. Secrets in the
            forms listed in ``aeoz.core.emsrunlog`` are masked in the entry.
        parameter: Name of the parameter concerned, if any.
        consequence: Fallback applied or what was left out, if any.
        log_prefix: Prefix of the line in the application log only, e.g. ``"GENETIC: "``.
    """
    report_run_issue(
        severity,
        component,
        message,
        parameter=parameter,
        consequence=consequence,
        log_prefix=log_prefix,
        depth=2,
    )


class ForecastSource(NamedTuple):
    """Where a forecast input of the preparation comes from, for its coverage report.

    Attributes:
        input: The forecast input, e.g. ``"pv_forecast"``.
        keys: Prediction keys read; empty if the request supplied the values.
        provider: Configured provider of the input, ``"request"`` if the request supplied the
            values, None if no provider is configured.
    """

    input: str
    keys: tuple[str, ...] = ()
    provider: Optional[str] = None


def forecast_source(
    input: str, key: str, provider: Optional[str], supplied: bool
) -> ForecastSource:
    """The source of a forecast input read from one prediction key or supplied by the request.

    Args:
        input: The forecast input.
        key: Prediction key of the input.
        provider: Configured provider of the input.
        supplied: The request supplied the values.

    Returns:
        The source.
    """
    if supplied:
        return ForecastSource(input, (), "request")
    return ForecastSource(input, (key,), provider)


def fill_fallback(constant: Optional[float]) -> str:
    """The fallback text of a forecast filled with a constant, or with known values without.

    Args:
        constant: The substitute of a missing value, None for the nearest known value.

    Returns:
        A short fixed text, no values.
    """
    if constant is None:
        return "last known value, else next known value, else zero"
    if constant == 0:
        return "zero"
    return "fixed default value"


def report_forecast_coverage(
    input: str,
    values: Union[Sequence[float], np.ndarray],
    *,
    origin: DateTime,
    interval_seconds: int,
    first: int,
    last: int,
    filled_slots: int,
    fallback: Optional[str],
    keys: Sequence[str] = (),
    provider: Optional[str] = None,
    non_negative: bool = False,
) -> None:
    """Add the coverage of a forecast input over the control horizon to the open run log.

    A slot of the control horizon is available if ``values`` holds a finite value for it, and
    with ``non_negative`` one that is not negative; a series that ends early leaves the slots
    after its end unavailable. A later report of the same input replaces the earlier one.
    Without an open run log nothing is recorded. Never raises.

    Args:
        input: The forecast input, e.g. ``"pv_forecast"``, ``"load"``, ``"elec_price"`` or
            ``"feed_in_tariff"``.
        values: The series as read from the source, before any gap was filled, from ``origin``.
        origin: Start of the slot with index 0 of ``values``.
        interval_seconds: Slot length [s].
        first: Index of the first slot of the control horizon.
        last: Index after the last slot of the control horizon.
        filled_slots: Number of slots of the control horizon the preparation filled.
        fallback: How the preparation fills a slot that is not available, a short fixed text,
            e.g. ``"zero"`` or ``"last known value"``; no values.
        keys: Prediction keys read; empty if the request supplied the values.
        provider: Configured provider of the input, ``"request"`` if the request supplied the
            values.
        non_negative: A negative value is not valid, e.g. of an energy.
    """
    try:
        available = [
            index
            for index in range(first, last)
            if index < len(values)
            and math.isfinite(value := float(values[index]))
            and not (non_negative and value < 0)
        ]
        known = set(available)
        missing = next((index for index in range(first, last) if index not in known), None)

        def slot_start(index: int) -> DateTime:
            # The run log holds instants in UTC.
            return to_datetime(origin.add(seconds=index * interval_seconds), in_timezone="UTC")

        record_forecast_coverage(
            ForecastCoverage(
                input=input,
                keys=list(keys),
                provider=provider,
                horizon_start=slot_start(first),
                horizon_end=slot_start(last),
                interval_seconds=interval_seconds,
                slots=max(0, last - first),
                available_slots=len(available),
                filled_slots=filled_slots,
                available_until=slot_start(available[-1] + 1) if available else None,
                first_missing=None if missing is None else slot_start(missing),
                fallback=fallback,
            )
        )
    except Exception as exc:  # reporting never fails the preparation
        logger.debug("Forecast coverage of {} not reported: {}", input, exc)
