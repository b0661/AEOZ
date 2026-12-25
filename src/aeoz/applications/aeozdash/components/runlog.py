"""Run log of an energy management run in AEOZdash.

The run log tells what happened in a run of the AEOZ application: its stages, the problems the
parameter preparation met with the fallback applied, other warnings and errors, the exceptions
that stopped a part of the run, the software versions and the configuration the run started with.
AEOZdash reads it through ``AeozClient`` (ADR 0019) and shows it as a collapsible card, on the
Plan page for the latest optimization run.
"""

import json
from typing import Any, Optional
from uuid import UUID

from loguru import logger

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.html import (
    ButtonLink,
    ButtonT,
    Code,
    Div,
    DivLAligned,
    P,
    Pre,
    Table,
    Tbody,
    Td,
    Th,
    Thead,
    Tr,
    UkIcon,
)
from aeoz.applications.aeozdash.components.widgets import ConfigSection, Error
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.translation import tr, trn
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.core.emsrunlog import ForecastCoverage, RunFailure, RunIssue, RunLog, RunStage
from aeoz.utils.datetimeutil import DateTime, to_datetime

# Collapsible run log on the Plan page; its open state is kept across reloads.
RUN_LOG_ID = "ems-run-log"

# Route of the run log downloads, ``<route>/<run_id>.json``.
RUN_LOG_ROUTE = "/aeozdash/run-log"

# The theme has a color for errors only; warnings take amber-600.
_WARNING_STYLE = {"style": "color: #d97706;"}
_ERROR_STYLE = {"cls": "text-destructive"}


def fetch_run_log(
    aeoz: AeozClient, mode: Optional[EnergyManagementMode] = None
) -> tuple[Optional[RunLog], Optional[str]]:
    """Get the run log of the latest run from the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.
        mode: Mode of the run; the latest run of any mode if None.

    Returns:
        The log and None; None and None while there is no log; None and the error otherwise.
    """
    try:
        return aeoz.run_log(mode), None
    except AeozClientError as e:
        logger.warning(f"Can not retrieve the run log from {aeoz.base_url}: {e}")
        return None, tr(
            "Can not retrieve the run log from {url}: {error}", url=aeoz.base_url, error=e
        )


def run_log_download(aeoz: AeozClient, run_id: UUID) -> Optional[bytes]:
    """The JSON file of a run log, as offered for download.

    A saved run log is answered exactly as the AEOZ application saved it. The latest run log,
    which is only saved if the run needs attention, is answered in the same format.

    Args:
        aeoz: Client of the AEOZ application.
        run_id: Identifier of the run.

    Returns:
        The JSON text, or None if the AEOZ application has no run log of the run.

    Raises:
        AeozClientError: If the AEOZ application cannot be read.
    """
    saved = aeoz.saved_run_log(run_id)
    if saved is not None:
        return saved
    for mode in (None, EnergyManagementMode.OPTIMIZATION):
        log = aeoz.run_log(mode)
        if log is not None and log.run_id == run_id:
            return log.model_dump_json(indent=2).encode()
    return None


def run_log_file_name(run_id: UUID) -> str:
    """File name of a downloaded run log, the same as the AEOZ application's download."""
    return f"run-log-{run_id}.json"


def _outcome_text(outcome: str) -> str:
    """The outcome of a run or stage as shown."""
    texts = {
        "running": tr("running"),
        "completed": tr("completed"),
        "failed": tr("failed"),
        "aborted": tr("aborted"),
        "ok": tr("ok"),
    }
    return texts.get(outcome, outcome)


def _outcome_attrs(outcome: str) -> dict[str, Any]:
    """Color of an outcome: failures as errors, an abort as a warning."""
    if outcome == "failed":
        return _ERROR_STYLE
    if outcome == "aborted":
        return _WARNING_STYLE
    return {}


def _time(value: Optional[DateTime], timezone: str) -> str:
    """A date-time of the run in the location's zone, or empty."""
    if value is None:
        return ""
    return str(to_datetime(value, in_timezone=timezone, as_string=True))


def _table(head: tuple[str, ...], rows: list[Tr]) -> Div:
    return Div(
        Table(Thead(Tr(*(Th(h) for h in head))), Tbody(*rows), cls="text-xs"),
        cls="overflow-x-auto",
    )


def RunIssueRow(issue: RunIssue) -> Tr:
    """One problem of the run as a table row.

    Args:
        issue: The problem.

    Returns:
        The row; errors and warnings differ in icon and color.
    """
    if issue.severity == "ERROR":
        icon, severity_attrs = "circle-x", _ERROR_STYLE
    else:
        icon, severity_attrs = "triangle-alert", _WARNING_STYLE
    return Tr(
        Td(
            DivLAligned(
                UkIcon(icon, height=16, width=16),
                P(issue.severity, cls="text-xs font-bold"),
                cls="gap-1",
            ),
            **severity_attrs,
        ),
        Td(Code(str(issue.stage)) if issue.stage else ""),
        Td(Code(issue.component), cls="break-all"),
        Td(Code(issue.parameter) if issue.parameter else ""),
        Td(issue.message),
        Td(issue.consequence or ""),
    )


def RunStageRow(stage: RunStage, timezone: str) -> Tr:
    """One stage of the run as a table row."""
    return Tr(
        Td(Code(str(stage.stage))),
        Td(_time(stage.start_datetime, timezone)),
        Td(_time(stage.end_datetime, timezone)),
        Td(_outcome_text(stage.outcome), **_outcome_attrs(stage.outcome)),
    )


def RunFailureItem(failure: RunFailure, timezone: str) -> Div:
    """An exception that stopped a part of the run, with its chain and frames.

    Args:
        failure: The failure.
        timezone: Zone to show its time in.

    Returns:
        The failure: its stage and message, then each exception of the chain with its frames.
    """
    head = " · ".join(
        text
        for text in (
            _time(failure.timestamp, timezone),
            str(failure.stage) if failure.stage else "",
            failure.message or "",
        )
        if text
    )
    parts: list[Any] = [P(head, cls="text-sm font-bold text-destructive")]
    for exception in failure.exceptions:
        frames = [
            f"{frame.file or '?'}:{frame.line} in {frame.function}" for frame in exception.frames
        ]
        if exception.omitted_frames:
            frames.append(
                trn(
                    "... {n} further frame",
                    "... {n} further frames",
                    exception.omitted_frames,
                )
            )
        parts.append(
            Pre(
                "\n".join([f"{exception.type}: {exception.message}", *frames]),
                cls="text-xs overflow-x-auto",
            )
        )
    return Div(*parts, cls="space-y-1")


def _coverage_status_text(status: str) -> str:
    """The status of a forecast coverage as shown."""
    texts = {
        "complete": tr("complete"),
        "incomplete": tr("incomplete"),
        "unavailable": tr("unavailable"),
    }
    return texts.get(status, status)


def ForecastCoverageRow(coverage: ForecastCoverage, timezone: str) -> Tr:
    """The coverage of one forecast input as a table row."""
    status = coverage.status
    attrs = (
        _ERROR_STYLE
        if status == "unavailable"
        else _WARNING_STYLE
        if status == "incomplete"
        else {}
    )
    return Tr(
        Td(Code(coverage.input)),
        Td(_coverage_status_text(status), **attrs),
        Td(f"{coverage.available_slots}/{coverage.slots}"),
        Td(_time(coverage.available_until, timezone)),
        Td(_time(coverage.first_missing, timezone)),
        Td(coverage.fallback or ""),
        Td(coverage.provider or ""),
    )


def _coverage(log: RunLog, timezone: str) -> list[Any]:
    """The forecast coverage of the run, open if an input is not complete."""
    if not log.forecast_coverage:
        return []
    complete = all(entry.status == "complete" for entry in log.forecast_coverage)
    return [
        ConfigSection(
            tr("Forecast Coverage"),
            P(
                tr(
                    "How much of the control horizon each forecast input covered; the "
                    "preparation filled the other slots with the fallback."
                ),
                cls="text-xs opacity-70",
            ),
            _table(
                (
                    tr("Input"),
                    tr("Status"),
                    tr("Available slots"),
                    tr("Available until"),
                    tr("First missing"),
                    tr("Fallback"),
                    tr("Provider"),
                ),
                [ForecastCoverageRow(entry, timezone) for entry in log.forecast_coverage],
            ),
            open=not complete,
            compact=True,
        )
    ]


def _summary(log: RunLog, timezone: str) -> P:
    """Mode, algorithm, start and end of the run."""
    run = " ".join(
        text for text in (str(log.mode) if log.mode else "", log.algorithm or "") if text
    )
    start = _time(log.start_datetime, timezone)
    if log.end_datetime is None:
        text = tr("{run} run starting {start}.", run=run, start=start)
    else:
        text = tr(
            "{run} run from {start} to {end}.",
            run=run,
            start=start,
            end=_time(log.end_datetime, timezone),
        )
    return P(text, cls="text-xs opacity-70")


def _issues(log: RunLog) -> list[Any]:
    """The problems of the run, or that there were none."""
    content: list[Any] = []
    if not log.issues:
        content.append(
            P(
                tr(
                    "The run met no problems: the optimization uses the configuration, "
                    "measurements and forecasts as they are."
                )
                if log.mode == EnergyManagementMode.OPTIMIZATION
                else tr("The run met no problems."),
                cls="text-sm",
            )
        )
    else:
        content.append(
            _table(
                (
                    tr("Severity"),
                    tr("Stage"),
                    tr("Component"),
                    tr("Parameter"),
                    tr("Description"),
                    tr("Consequence"),
                ),
                [RunIssueRow(issue) for issue in log.issues],
            )
        )
    if log.omitted:
        content.append(
            P(
                trn(
                    "{n} further problem was not listed: the log is full.",
                    "{n} further problems were not listed: the log is full.",
                    log.omitted,
                ),
                cls="text-sm",
            )
        )
    return content


def _details(log: RunLog, timezone: str) -> list[Any]:
    """Stages, environment and configuration of the run, collapsed."""
    environment = log.environment
    details: list[Any] = []
    if log.stages:
        details.append(
            ConfigSection(
                tr("Stages"),
                _table(
                    (tr("Stage"), tr("Start"), tr("End"), tr("Outcome")),
                    [RunStageRow(stage, timezone) for stage in log.stages],
                ),
                compact=True,
            )
        )
    details.append(
        ConfigSection(
            tr("Environment"),
            P(
                tr(
                    "AEOZ {aeoz}, Python {python}, {os} {os_release}.",
                    aeoz=environment.aeoz,
                    python=environment.python,
                    os=environment.os,
                    os_release=environment.os_release,
                ),
                cls="text-sm",
            ),
            compact=True,
        )
    )
    if log.config is not None:
        details.append(
            ConfigSection(
                tr("Configuration"),
                P(
                    tr(
                        "The configuration the run started with: private settings left out, "
                        "secret values masked, date-times in UTC."
                    ),
                    cls="text-xs opacity-70",
                ),
                Pre(json.dumps(log.config, indent=2), cls="text-xs overflow-x-auto"),
                compact=True,
            )
        )
    return details


def RunLogCard(
    log: Optional[RunLog],
    error: Optional[str],
    open: bool,
    timezone: str,
    card_id: str = RUN_LOG_ID,
    download: bool = True,
) -> Any:
    """The collapsible run log of an energy management run.

    Args:
        log: The run log, None before the first run or if it cannot be retrieved.
        error: Why the log cannot be retrieved, if so.
        open: Whether the log is rendered open.
        timezone: Zone to show the times of the run in, the location's zone.
        card_id: Element ID of the card; its open state is kept across reloads.
        download: Offer the run log of the AEOZ application as a file to download.

    Returns:
        The collapsible log: outcome, failures, problems, the forecast coverage (open if an
        input is not complete), then stages, environment and configuration collapsed, and a
        download of the JSON file.
    """
    if error is not None:
        return ConfigSection(tr("Run Log"), Error(error), open=open)(
            id=card_id, data_keep_open="true"
        )
    if log is None:
        content: list[Any] = [
            P(
                tr("No run log: no run has started yet."),
                cls="text-sm",
            )
        ]
        return ConfigSection(tr("Run Log"), *content, open=open)(id=card_id, data_keep_open="true")

    title = tr(
        "Run Log: {outcome} ({errors}, {warnings})",
        outcome=_outcome_text(log.outcome),
        errors=trn("{n} error", "{n} errors", log.errors),
        warnings=trn("{n} warning", "{n} warnings", log.warnings),
    )
    content = [_summary(log, timezone)]
    content.extend(RunFailureItem(failure, timezone) for failure in log.failures)
    content.extend(_issues(log))
    content.extend(_coverage(log, timezone))
    content.extend(_details(log, timezone))
    if not download:
        return ConfigSection(title, *content, open=open)(id=card_id, data_keep_open="true")
    content.append(
        Div(
            ButtonLink(
                tr("Download"),
                href=request_url_for(f"{RUN_LOG_ROUTE}/{log.run_id}.json"),
                download=run_log_file_name(log.run_id),
                cls=ButtonT.default,
            ),
            P(
                tr(
                    "Run {run_id}. Read the file before you share it. The run logs of earlier "
                    "runs that need attention are in Admin, Run logs.",
                    run_id=str(log.run_id),
                ),
                cls="text-xs opacity-70",
            ),
            cls="flex flex-wrap items-center gap-2",
        )
    )
    return ConfigSection(title, *content, open=open)(id=card_id, data_keep_open="true")
