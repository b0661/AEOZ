"""Log of the problems the parameter preparation of an optimization run met.

Parameter preparation never fails: an invalid or missing input gets a fallback and the problem
is logged. This module collects these problems as structured entries for the latest energy
management run, so users can see why the optimization input differs from their configuration.

- An optimizer's parameter preparation reports a problem with ``report_preparation_issue()``.
  It writes the application log as before and adds an entry with the component, the parameter
  and the consequence to the open preparation log.
- Any other warning or error logged during the preparation, e.g. by a prediction or measurement
  it reads, is captured from the fields of the log record as an entry without parameter and
  consequence. Messages are never parsed.
- The energy management opens the log around the preparation with
  ``collect_preparation_issues()`` and publishes it.

The log is served by an unauthenticated REST API: secrets in the texts of an entry (passwords of
URLs, tokens and API keys in ``key=value`` form, bearer tokens) are masked, and the log keeps at
most ``MAX_ISSUES`` entries.

Collecting never raises: reporting a problem must not stop the preparation.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Literal, Optional

from loguru import logger

from aeoz.core.pydantic import Field, PrivateAttr, PydanticBaseModel, computed_field
from aeoz.utils.datetimeutil import DateTime, to_datetime

if TYPE_CHECKING:
    from loguru import Record

PreparationSeverity = Literal["WARNING", "ERROR"]

# Longest text kept in an entry; longer texts are cut, so large values do not fill the log.
MAX_TEXT_LENGTH = 500

# Most entries kept in a log; further problems are only counted.
MAX_ISSUES = 100

# Title of the problem the REST API answers with while there is no preparation log.
NO_PREPARATION_LOG_TITLE = "Preparation log retrieval failed"

# Replacement of a secret in the texts of an entry.
MASK = "***"

# Words that say a value is missing, e.g. "token: not set"; they are not masked.
_NOT_A_VALUE = r"(?!(?:not|none|null|missing|unset|empty)\b)"

# Secrets in texts: the password of a URL, the value of a secret key in ``key=value``,
# ``key: value`` or a query string (quoted values as a whole), and the credentials of an
# Authorization header or a bearer token. Group 1 is kept, group 2 is masked. Words that say a
# value is missing ("token: not set") are kept. The patterns run on texts already cut to
# ``MAX_TEXT_LENGTH`` and have bounded repetitions, so masking stays fast.
_SECRET_PATTERNS = (
    re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]{0,32}://[^\s:/@]{0,256}:)([^\s/]{1,256})(?=@)"),
    re.compile(
        r"((?<![\w-])(?:[\w-]{0,64}?(?:token|api[_-]?key|apikey|password|passwd|pwd|secret"
        r"|sesskey)|(?<=[?&])(?:key|appid|access_key|auth))[\"']?\s{0,8}[:=]\s{0,8})"
        rf"{_NOT_A_VALUE}('[^']*'?|\"[^\"]*\"?|[^\s&\"',;)]+)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\bauthorization[\"']?\s{0,8}[:=]\s{0,8}(?:(?:basic|bearer|token)\s+)?)"
        rf"{_NOT_A_VALUE}([^\s\"',;]+)",
        re.IGNORECASE,
    ),
    re.compile(rf"(\bbearer\s+){_NOT_A_VALUE}(?!token\b)([A-Za-z0-9._~+/=-]+)", re.IGNORECASE),
)

# Extra field of the log records written by report_preparation_issue(); the capture skips them.
_REPORTED = "preparation_issue"

# Loguru level numbers: records from WARNING on are captured, from ERROR on as errors.
_WARNING_LEVEL_NO = 30
_ERROR_LEVEL_NO = 40


class PreparationIssue(PydanticBaseModel):
    """A problem the parameter preparation met, and what it did about it."""

    timestamp: DateTime = Field(
        json_schema_extra={"description": "When the problem was met."},
    )
    severity: PreparationSeverity = Field(
        json_schema_extra={
            "description": (
                "WARNING: the preparation used a fallback that may be intended. ERROR: an input "
                "is invalid or missing."
            ),
        },
    )
    component: str = Field(
        json_schema_extra={
            "description": (
                "Configuration section or part of EOS the problem is in, e.g. "
                "'optimization.genetic' or 'devices.batteries.battery1'."
            ),
            "examples": ["optimization.genetic", "devices.batteries.battery1"],
        },
    )
    parameter: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": "Name of the parameter concerned, if any.",
            "examples": ["horizon_hours"],
        },
    )
    message: str = Field(
        json_schema_extra={"description": "The problem in plain words."},
    )
    consequence: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": "Fallback the preparation applied or what it left out, if known.",
            "examples": ["Default value 48 used."],
        },
    )


class PreparationLog(PydanticBaseModel):
    """The problems the parameter preparation of the latest optimization run met."""

    algorithm: str = Field(
        json_schema_extra={"description": "Optimization algorithm of the run."},
    )
    start_datetime: DateTime = Field(
        json_schema_extra={"description": "Start of the optimization run."},
    )
    issues: list[PreparationIssue] = Field(
        default_factory=list,
        json_schema_extra={
            "description": f"The problems, in the order they were met; at most {MAX_ISSUES}.",
        },
    )
    omitted: int = Field(
        default=0,
        json_schema_extra={
            "description": "Number of further problems not listed because the log is full.",
        },
    )
    # Contents (all but the timestamp) of the problems listed or counted, to add each once.
    _known: set[str] = PrivateAttr(default_factory=set)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def errors(self) -> int:
        """Number of entries of severity ERROR."""
        return sum(1 for issue in self.issues if issue.severity == "ERROR")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def warnings(self) -> int:
        """Number of entries of severity WARNING."""
        return sum(1 for issue in self.issues if issue.severity == "WARNING")


# Preparation log of the run whose preparation runs in the current context.
_open_log: ContextVar[Optional[PreparationLog]] = ContextVar("preparation_log", default=None)


def _cut(text: str) -> str:
    """Return the text, cut to ``MAX_TEXT_LENGTH`` characters."""
    if len(text) <= MAX_TEXT_LENGTH:
        return text
    return text[: MAX_TEXT_LENGTH - 1] + "…"


def _clean(text: str) -> str:
    """Return the text cut to ``MAX_TEXT_LENGTH`` characters, with its secrets masked.

    The text is cut before masking, so the patterns never run on long texts; a secret cut in
    half is still masked.
    """
    text = _cut(text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda match: match.group(1) + MASK, text)
    return _cut(text)


def _add(log: PreparationLog, issue: PreparationIssue) -> None:
    """Append the issue to the log unless it is already there or the log is full.

    An issue is already there if one with the same content (all but the timestamp) is. A full
    log only counts the issue in ``omitted``.
    """
    content = issue.model_dump_json(exclude={"timestamp"})
    if content in log._known:
        return
    log._known.add(content)
    if len(log.issues) >= MAX_ISSUES:
        log.omitted += 1
        return
    log.issues.append(issue)


def report_preparation_issue(
    severity: PreparationSeverity,
    component: str,
    message: str,
    parameter: Optional[str] = None,
    consequence: Optional[str] = None,
    log_prefix: str = "",
) -> None:
    """Log a problem of the parameter preparation and add it to the open preparation log.

    The application log gets ``log_prefix``, ``message`` and ``consequence`` as one line. Without
    an open preparation log (e.g. outside an energy management run) the problem is only logged.
    A problem already in the log is not added again. Never raises.

    Args:
        severity: ``"ERROR"`` for an invalid or missing input, ``"WARNING"`` for a fallback that
            may be intended.
        component: Configuration section or part of EOS the problem is in, e.g.
            ``"optimization.genetic"`` or ``"devices.batteries.battery1"``.
        message: The problem in plain words; no secrets and no large values. Secrets in the
            forms listed in the module documentation are masked in the entry.
        parameter: Name of the parameter concerned, if any.
        consequence: Fallback applied or what was left out, if any.
        log_prefix: Prefix of the line in the application log only, e.g. ``"GENETIC: "``.
    """
    text = log_prefix + message
    if consequence is not None:
        text += f" {consequence}" if message.endswith((".", "!", "?")) else f". {consequence}"
    try:
        logger.opt(depth=1).bind(**{_REPORTED: True}).log(severity, text)
    except Exception:  # noqa: S110 - reporting never fails the preparation
        pass
    log = _open_log.get()
    if log is None:
        return
    try:
        _add(
            log,
            PreparationIssue(
                timestamp=to_datetime(),
                severity=severity,
                component=_clean(component),
                parameter=None if parameter is None else _clean(parameter),
                message=_clean(message),
                consequence=None if consequence is None else _clean(consequence),
            ),
        )
    except Exception as exc:  # reporting never fails the preparation
        logger.debug("Preparation issue not recorded: {}", exc)


def _capture(log: PreparationLog, record: "Record") -> None:
    """Add a warning or error logged during the preparation to the log; never raises."""
    try:
        severity: PreparationSeverity = (
            "ERROR" if record["level"].no >= _ERROR_LEVEL_NO else "WARNING"
        )
        _add(
            log,
            PreparationIssue(
                timestamp=to_datetime(record["time"]),
                severity=severity,
                component=_clean(str(record["name"])),
                message=_clean(str(record["message"])),
            ),
        )
    except Exception:  # noqa: S110 - a failing capture must not fail the preparation
        pass


@contextmanager
def collect_preparation_issues(log: PreparationLog) -> Iterator[PreparationLog]:
    """Collect the problems of the parameter preparation that runs in this context into ``log``.

    Problems reported with ``report_preparation_issue()`` and any other warning or error logged
    in this context (the current task, not other tasks or threads) are added to ``log``.

    Args:
        log: The preparation log of the run; problems are appended to its ``issues``.

    Yields:
        ``log``.
    """

    def accepts(record: "Record") -> bool:
        return (
            record["level"].no >= _WARNING_LEVEL_NO
            and not record["extra"].get(_REPORTED, False)
            and _open_log.get() is log
        )

    token = _open_log.set(log)
    sink_id: Optional[int] = None
    try:
        sink_id = logger.add(
            lambda message: _capture(log, message.record),
            level="WARNING",
            filter=accepts,
            format="{message}",
            catch=True,
        )
    except Exception as exc:  # without the capture only reported issues are kept
        logger.debug("Preparation log capture not available: {}", exc)
    try:
        yield log
    finally:
        _open_log.reset(token)
        if sink_id is not None:
            try:
                logger.remove(sink_id)
            except ValueError:
                pass
