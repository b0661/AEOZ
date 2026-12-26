"""Run log of an energy management run.

The run log records what a user or a maintainer needs to understand a run without the
application log or the user's configuration at hand:

- the run: run ID, start and end, algorithm and outcome,
- the environment: AEOZ, Python and operating system version,
- the configuration the run started with, without private settings and with secrets masked,
- the stages the run went through, each with its outcome,
- the issues: problems the parameter preparation reported, and any other warning or error
  logged during the run, each with the stage it happened in,
- the failures: the exceptions that stopped a stage, with type, message and the file, line and
  function of each frame (no source lines, no local variables),
- the forecast coverage: how much of the control horizon each forecast input of an
  optimization run covered (counts and times, no forecast values).

Recording never raises: the run log must not stop a run. The log is served by an
unauthenticated REST API and may be shared by its user: secrets in its texts (passwords of
URLs, tokens and API keys in ``key=value`` form, bearer tokens) are masked, texts are cut to
``MAX_TEXT_LENGTH``, and the number of issues, failures and frames is bounded. The
configuration snapshot leaves out every setting whose field is marked private with
``json_schema_extra={"diagnostics": "omit"}`` (location, paths, hosts, URLs, entity and site
IDs, ...) and masks the values of secret settings.

- Code that reports a problem calls ``report_run_issue()``; optimizers use
  ``aeoz.optimization.preparationlog.report_preparation_issue()``.
- Code that catches an exception that stops a part of the run calls ``report_run_failure()``:
  the application log gets the traceback, the run log the failure.
- The energy management opens the log of a run with ``collect_run_issues()``, enters each
  stage with ``RunLog.begin_stage()``, closes the log with ``RunLog.close()`` and saves it with
  ``save_run_log()``.

Every run log stays in memory until the next run replaces it. The log of a run that failed,
was aborted or had an error is also saved to ``<data output path>/run-logs/<run_id>.json``
(directory readable by its owner only); the newest ``ems.run_log_keep`` saved logs are kept.
"""

import platform
import re
import site
import sysconfig
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile
from traceback import walk_tb
from typing import TYPE_CHECKING, Any, Literal, Optional
from uuid import UUID, uuid4

from loguru import logger

from aeoz.config.configsecrets import redact
from aeoz.core.emsettings import EnergyManagementMode, EnergyManagementStage
from aeoz.core.pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    PydanticBaseModel,
    computed_field,
    field_validator,
)
from aeoz.core.version import __version__
from aeoz.utils.datetimeutil import DateTime, to_datetime

if TYPE_CHECKING:
    from loguru import Record

    from aeoz.config.config import ConfigEOS

RunSeverity = Literal["WARNING", "ERROR"]
RunOutcome = Literal["running", "completed", "failed", "aborted"]
RunStageOutcome = Literal["running", "ok", "failed"]
ForecastCoverageStatus = Literal["complete", "incomplete", "unavailable"]

# Marker of a private setting: ``json_schema_extra={DIAGNOSTICS: OMIT}`` on its field keeps it
# out of the configuration snapshot of a run log.
DIAGNOSTICS = "diagnostics"
OMIT = "omit"

# Longest text kept in an entry; longer texts are cut, so large values do not fill the log.
MAX_TEXT_LENGTH = 500

# Most entries kept in a log; further problems are only counted.
MAX_ISSUES = 100

# Most failures kept in a log, exceptions kept of one failure and frames kept of one exception.
MAX_FAILURES = 10
MAX_EXCEPTIONS = 10
MAX_FRAMES = 50

# Title of the problem the REST API answers with while there is no run log.
NO_RUN_LOG_TITLE = "Run log retrieval failed"

# Directory of the saved run logs, below the data output path.
RUN_LOG_DIRECTORY = "run-logs"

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

# Extra field of the log records written by report_run_issue(); the capture skips them.
_REPORTED = "run_issue"

# Loguru level numbers: records from WARNING on are captured, from ERROR on as errors.
_WARNING_LEVEL_NO = 30
_ERROR_LEVEL_NO = 40


def _traceback_roots() -> tuple[Path, ...]:
    """Directories the files of a traceback are shown relative to.

    The directory that holds the ``aeoz`` package (so a file shows as ``aeoz/core/ems.py``),
    the site-packages and the standard library. Directories that cannot be found are left out.
    """
    roots: list[Path] = [Path(__file__).resolve().parents[2]]
    try:
        roots.extend(Path(path) for path in site.getsitepackages())
        roots.append(Path(site.getusersitepackages()))
    except Exception:  # noqa: S110 - some environments have no site-packages
        pass
    for name in ("purelib", "platlib", "stdlib", "platstdlib"):
        path = sysconfig.get_paths().get(name)
        if path:
            roots.append(Path(path))
    # The most specific root first: site-packages lies below the standard library on some
    # systems.
    return tuple(sorted(set(roots), key=lambda root: len(root.parts), reverse=True))


_TRACEBACK_ROOTS = _traceback_roots()


class RunEnvironment(PydanticBaseModel):
    """Versions of the software that ran an energy management run."""

    aeoz: str = Field(json_schema_extra={"description": "AEOZ version."})
    python: str = Field(json_schema_extra={"description": "Python version."})
    os: str = Field(json_schema_extra={"description": "Operating system, e.g. 'Linux'."})
    os_release: str = Field(
        json_schema_extra={"description": "Release of the operating system."},
    )

    @classmethod
    def current(cls) -> "RunEnvironment":
        """The environment of this process."""
        return cls(
            aeoz=__version__,
            python=platform.python_version(),
            os=platform.system(),
            os_release=platform.release(),
        )


class RunStage(PydanticBaseModel):
    """A stage an energy management run went through."""

    stage: EnergyManagementStage = Field(
        json_schema_extra={"description": "The stage."},
    )
    start_datetime: DateTime = Field(
        json_schema_extra={"description": "When the run entered the stage."},
    )
    end_datetime: Optional[DateTime] = Field(
        default=None,
        json_schema_extra={"description": "When the run left the stage; None while in it."},
    )
    outcome: RunStageOutcome = Field(
        default="running",
        json_schema_extra={
            "description": (
                "running: the run is in the stage, no failure so far. ok: the stage ended "
                "without failure. failed: an exception stopped a part of the stage, see the "
                "failures."
            ),
        },
    )


class RunIssue(PydanticBaseModel):
    """A problem met during an energy management run, and what was done about it."""

    timestamp: DateTime = Field(
        json_schema_extra={"description": "When the problem was met."},
    )
    stage: Optional[EnergyManagementStage] = Field(
        default=None,
        json_schema_extra={
            "description": "Stage of the run the problem was met in; None outside a stage.",
        },
    )
    severity: RunSeverity = Field(
        json_schema_extra={
            "description": (
                "WARNING: a fallback was used that may be intended. ERROR: an input "
                "is invalid or missing, or a part of the run failed."
            ),
        },
    )
    component: str = Field(
        json_schema_extra={
            "description": (
                "Configuration section or part of AEOZ the problem is in, e.g. "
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
            "description": "Fallback applied or what was left out, if known.",
            "examples": ["Default value 48 used."],
        },
    )


class RunFrame(PydanticBaseModel):
    """A frame of a traceback, without source text or frame data."""

    file: Optional[str] = Field(
        json_schema_extra={
            "description": (
                "File relative to the directory of the aeoz package, the site-packages or the "
                "Python standard library; None for a file outside them."
            ),
            "examples": ["aeoz/core/ems.py"],
        },
    )
    line: int = Field(json_schema_extra={"description": "Line number."})
    function: str = Field(json_schema_extra={"description": "Function name."})


class RunException(PydanticBaseModel):
    """An exception of a failure."""

    type: str = Field(
        json_schema_extra={
            "description": "Qualified name of the exception type.",
            "examples": ["ValueError", "requests.exceptions.ConnectionError"],
        },
    )
    message: str = Field(
        json_schema_extra={"description": "The exception message, secrets masked and cut."},
    )
    frames: list[RunFrame] = Field(
        default_factory=list,
        json_schema_extra={
            "description": f"The frames, outermost first; the innermost {MAX_FRAMES} at most.",
        },
    )
    omitted_frames: int = Field(
        default=0,
        json_schema_extra={"description": "Number of outer frames not listed."},
    )


class RunFailure(PydanticBaseModel):
    """An exception that stopped a part of an energy management run."""

    timestamp: DateTime = Field(
        json_schema_extra={"description": "When the failure was recorded."},
    )
    message: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": "What failed, in plain words, if known.",
            "examples": ["Adapter update failed."],
        },
    )
    stage: Optional[EnergyManagementStage] = Field(
        default=None,
        json_schema_extra={"description": "Stage of the run that failed."},
    )
    exceptions: list[RunException] = Field(
        default_factory=list,
        json_schema_extra={
            "description": (
                "The exception that was raised first, followed by its causes or the exceptions "
                f"it occurred while handling; {MAX_EXCEPTIONS} at most."
            ),
        },
    )


class ForecastCoverage(PydanticBaseModel):
    """How much of the control horizon a forecast input of an optimization run covered.

    A slot is available if the source held a valid value for it; the preparation fills the
    others with its fallback. Holds counts and times only, never forecast values.
    """

    input: str = Field(
        json_schema_extra={
            "description": "The forecast input.",
            "examples": ["pv_forecast", "load", "elec_price", "feed_in_tariff"],
        },
    )
    keys: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "description": "Prediction keys read; empty if the request supplied the values.",
            "examples": [["pvforecast_ac_power"]],
        },
    )
    provider: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "Configured provider of the input, 'request' if the request supplied the "
                "values; None if no provider is configured."
            ),
            "examples": ["PVForecastAkkudoktor", "request"],
        },
    )
    horizon_start: DateTime = Field(
        json_schema_extra={"description": "Start of the control horizon."},
    )
    horizon_end: DateTime = Field(
        json_schema_extra={"description": "End of the control horizon."},
    )
    interval_seconds: int = Field(
        json_schema_extra={"description": "Slot length [s].", "examples": [900, 3600]},
    )
    slots: int = Field(
        json_schema_extra={"description": "Number of slots of the control horizon."},
    )
    available_slots: int = Field(
        json_schema_extra={"description": "Number of slots the source held a valid value for."},
    )
    filled_slots: int = Field(
        default=0,
        json_schema_extra={"description": "Number of slots the preparation filled."},
    )
    available_until: Optional[DateTime] = Field(
        default=None,
        json_schema_extra={
            "description": "End of the last available slot; None if no slot is available.",
        },
    )
    first_missing: Optional[DateTime] = Field(
        default=None,
        json_schema_extra={
            "description": "Start of the first slot not available; None if all are.",
        },
    )
    fallback: Optional[str] = Field(
        default=None,
        json_schema_extra={
            "description": "How the preparation fills a slot that is not available.",
            "examples": ["zero", "last known value"],
        },
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def missing_slots(self) -> int:
        """Number of slots the source held no valid value for."""
        return max(0, self.slots - self.available_slots)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def status(self) -> ForecastCoverageStatus:
        """complete: all slots available; unavailable: none; incomplete: some."""
        if self.missing_slots == 0:
            return "complete"
        if self.available_slots == 0:
            return "unavailable"
        return "incomplete"


class RunLog(PydanticBaseModel):
    """What happened in an energy management run."""

    run_id: UUID = Field(
        default_factory=uuid4,
        json_schema_extra={"description": "Identifier of the run."},
    )
    mode: Optional[EnergyManagementMode] = Field(
        default=None,
        json_schema_extra={
            "description": "Energy management mode of the run: PREDICTION or OPTIMIZATION.",
        },
    )
    algorithm: Optional[str] = Field(
        default=None,
        json_schema_extra={"description": "Optimization algorithm of the run, if any."},
    )
    interval_seconds: Optional[int] = Field(
        default=None,
        json_schema_extra={
            "description": "Slot length of the optimization run [s], if any.",
            "examples": [900, 3600],
        },
    )
    start_datetime: DateTime = Field(
        json_schema_extra={"description": "Start of the run."},
    )
    end_datetime: Optional[DateTime] = Field(
        default=None,
        json_schema_extra={"description": "End of the run; None while it runs."},
    )
    outcome: RunOutcome = Field(
        default="running",
        json_schema_extra={
            "description": (
                "running: the run has not ended. completed: the run ended as planned; a stage "
                "may have failed without stopping the run, see the stages. failed: an "
                "exception stopped the run, or a prediction run's update failed, see the "
                "failures. aborted: the run stopped early, e.g. for an unknown algorithm or "
                "a shutdown, see the issues."
            ),
        },
    )
    environment: RunEnvironment = Field(
        default_factory=RunEnvironment.current,
        json_schema_extra={"description": "Versions of the software that ran the run."},
    )
    config: Optional[dict[str, Any]] = Field(
        default=None,
        json_schema_extra={
            "description": (
                "The configuration the run started with: private settings (location, paths, "
                "hosts, URLs, entity and site IDs, ...) left out, secret values masked, "
                "date-times in UTC. None if it could not be taken."
            ),
        },
    )
    stages: list[RunStage] = Field(
        default_factory=list,
        json_schema_extra={"description": "The stages of the run, in the order entered."},
    )
    issues: list[RunIssue] = Field(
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
    failures: list[RunFailure] = Field(
        default_factory=list,
        json_schema_extra={
            "description": (
                f"The exceptions that stopped a part of the run; the first {MAX_FAILURES} at most."
            ),
        },
    )
    forecast_coverage: list[ForecastCoverage] = Field(
        default_factory=list,
        json_schema_extra={
            "description": (
                "How much of the control horizon each forecast input of an optimization run "
                "covered, as the parameter preparation reported it; one entry per input."
            ),
        },
    )
    # Contents (all but the timestamp) of the problems listed or counted, to add each once.
    _known: set[str] = PrivateAttr(default_factory=set)

    @field_validator("start_datetime", "end_datetime")
    @classmethod
    def _in_utc(cls, value: Optional[DateTime]) -> Optional[DateTime]:
        """Hold the start and end in UTC, as every instant of the log.

        A shared log then tells neither the host's nor the installation's UTC offset.
        """
        return None if value is None else to_datetime(value, in_timezone="UTC")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def errors(self) -> int:
        """Number of issues of severity ERROR."""
        return sum(1 for issue in self.issues if issue.severity == "ERROR")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def warnings(self) -> int:
        """Number of issues of severity WARNING."""
        return sum(1 for issue in self.issues if issue.severity == "WARNING")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def failed_stage(self) -> Optional[EnergyManagementStage]:
        """Stage of the first failure, else the first stage that failed; None if none did."""
        for failure in self.failures:
            if failure.stage:
                return failure.stage
        for stage in self.stages:
            if stage.outcome == "failed":
                return stage.stage
        return None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def horizon_hours(self) -> Optional[float]:
        """Control horizon of an optimization run [h], as its preparation planned it.

        Taken from the forecast coverage; None without one, e.g. for a prediction run or
        GENETIC0.
        """
        if not self.forecast_coverage:
            return None
        coverage = self.forecast_coverage[0]
        return (coverage.horizon_end.timestamp() - coverage.horizon_start.timestamp()) / 3600

    def current_stage(self) -> Optional[EnergyManagementStage]:
        """The stage the run is in, or None before the first and after the last stage."""
        if self.stages and self.stages[-1].end_datetime is None:
            return self.stages[-1].stage
        return None

    def begin_stage(self, stage: EnergyManagementStage) -> None:
        """Enter ``stage``; a stage the run is still in ends as ``ok``. Never raises.

        Args:
            stage: The stage the run enters.
        """
        try:
            self.end_stage()
            self.stages.append(RunStage(stage=stage, start_datetime=to_datetime(in_timezone="UTC")))
        except Exception as exc:  # recording never fails the run
            logger.debug("Run log stage not recorded: {}", exc)

    def end_stage(self, outcome: Literal["ok", "failed"] = "ok") -> None:
        """Leave the stage the run is in, if any. Never raises.

        Args:
            outcome: ``"failed"`` if an exception stopped the stage. A stage that failed
                before stays failed.
        """
        try:
            if self.current_stage() is None:
                return
            stage = self.stages[-1]
            stage.end_datetime = to_datetime(in_timezone="UTC")
            if stage.outcome != "failed":
                stage.outcome = outcome
        except Exception as exc:  # recording never fails the run
            logger.debug("Run log stage not ended: {}", exc)

    def record_failure(self, exc: BaseException, message: Optional[str] = None) -> None:
        """Record an exception that stopped a part of the run. Never raises.

        The stage the run is in is marked failed, but not left: the energy management decides
        whether the run goes on in that stage. Only the first ``MAX_FAILURES`` failures are
        kept.

        Args:
            exc: The exception.
            message: What failed, in plain words; secrets are masked.
        """
        try:
            stage = self.current_stage()
            if stage is not None:
                self.stages[-1].outcome = "failed"
            if len(self.failures) >= MAX_FAILURES:
                return
            self.failures.append(
                RunFailure(
                    timestamp=to_datetime(in_timezone="UTC"),
                    message=None if message is None else clean_text(message),
                    stage=stage,
                    exceptions=_exceptions(exc),
                )
            )
        except Exception as error:  # recording never fails the run
            logger.debug("Run log failure not recorded: {}", error)

    def close(self, outcome: Literal["completed", "failed", "aborted"]) -> None:
        """End the run: leave the stage it is in and set the outcome and end. Never raises.

        A stage the run is still in ends as ``ok``, or stays ``failed`` if a failure was
        recorded in it.

        Args:
            outcome: The outcome of the run.
        """
        try:
            self.end_stage()
            self.end_datetime = to_datetime(in_timezone="UTC")
            self.outcome = outcome
        except Exception as exc:  # recording never fails the run
            logger.debug("Run log not closed: {}", exc)


def is_private_setting(field: Any) -> bool:
    """Whether a settings field is marked private: kept out of the configuration snapshot.

    Args:
        field: The ``FieldInfo`` of a field of a settings model.

    Returns:
        True if the field's ``json_schema_extra`` holds ``{"diagnostics": "omit"}``.
    """
    extra = getattr(field, "json_schema_extra", None)
    return isinstance(extra, dict) and extra.get(DIAGNOSTICS) == OMIT


def _without_private(model: Any, dumped: Any) -> Any:
    """Remove the private settings of a model from its JSON dump, in place.

    Walks the model instance alongside its dump, so nested models in lists, tuples and dicts
    and the selected member of a union are followed. Absolute date-times are converted to UTC,
    so the snapshot does not tell the installation's UTC offset.

    Args:
        model: A settings model instance, or a value inside one.
        dumped: The JSON dump of ``model``.

    Returns:
        The cleaned dump.
    """
    if isinstance(model, BaseModel) and isinstance(dumped, dict):
        for name, field in type(model).model_fields.items():
            if name not in dumped:
                continue
            if is_private_setting(field):
                del dumped[name]
                continue
            value = getattr(model, name, None)
            if isinstance(value, DateTime):
                dumped[name] = to_datetime(value, in_timezone="UTC", as_string=True)
            else:
                dumped[name] = _without_private(value, dumped[name])
    elif isinstance(model, (list, tuple)) and isinstance(dumped, list):
        for index, item in enumerate(model[: len(dumped)]):
            dumped[index] = _without_private(item, dumped[index])
    elif isinstance(model, dict) and isinstance(dumped, dict):
        for key, item in model.items():
            if (dumped_key := str(key)) in dumped:
                dumped[dumped_key] = _without_private(item, dumped[dumped_key])
    return dumped


def config_snapshot(config: "ConfigEOS") -> Optional[dict[str, Any]]:
    """The configuration as a run log keeps it. Never raises.

    Settable settings only (no computed fields), without the private settings, with the values
    of secret settings masked and absolute date-times in UTC.

    Args:
        config: The AEOZ configuration.

    Returns:
        The snapshot, or None if it could not be taken (logged as a warning).
    """
    try:
        dumped = config.model_dump(mode="json", exclude_computed_fields=True)
        snapshot = redact(_without_private(config, dumped))
        if not isinstance(snapshot, dict):
            raise TypeError(f"configuration dump is a {type(snapshot).__name__}")
        return snapshot
    except Exception as exc:  # recording never fails the run
        logger.warning("Run log configuration snapshot not taken: {}", exc)
        return None


# Run log of the run that runs in the current context.
_open_log: ContextVar[Optional[RunLog]] = ContextVar("run_log", default=None)


def _cut(text: str) -> str:
    """Return the text, cut to ``MAX_TEXT_LENGTH`` characters."""
    if len(text) <= MAX_TEXT_LENGTH:
        return text
    return text[: MAX_TEXT_LENGTH - 1] + "…"


def clean_text(text: str) -> str:
    """Return the text cut to ``MAX_TEXT_LENGTH`` characters, with its secrets masked.

    The text is cut before masking, so the patterns never run on long texts; a secret cut in
    half is still masked.

    Args:
        text: Any text that goes into a run log.

    Returns:
        The text as it may be stored in a run log.
    """
    text = _cut(text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda match: match.group(1) + MASK, text)
    return _cut(text)


def _relative_file(filename: str) -> Optional[str]:
    """The file relative to the first traceback root it lies below, or None."""
    path = Path(filename)
    if not path.is_absolute() or ".." in path.parts:
        return None
    for root in _TRACEBACK_ROOTS:
        if path.is_relative_to(root):
            return path.relative_to(root).as_posix()
    return None


def _type_name(exc: BaseException) -> str:
    """The exception type, qualified by its module unless it is a builtin."""
    cls = type(exc)
    if cls.__module__ == "builtins":
        return cls.__qualname__
    return f"{cls.__module__}.{cls.__qualname__}"


def _message(exc: BaseException) -> str:
    """The cleaned message of an exception; empty if it has none or cannot give one."""
    try:
        return clean_text(str(exc))
    except Exception:
        return ""


def _exceptions(exc: BaseException) -> list[RunException]:
    """The exception chain of ``exc``: explicit causes, then unsuppressed contexts."""
    chain: list[RunException] = []
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen and len(chain) < MAX_EXCEPTIONS:
        seen.add(id(current))
        frames = [
            RunFrame(
                file=_relative_file(frame.f_code.co_filename),
                line=line,
                function=frame.f_code.co_name,
            )
            for frame, line in walk_tb(current.__traceback__)
        ]
        omitted = max(0, len(frames) - MAX_FRAMES)
        chain.append(
            RunException(
                type=_type_name(current),
                message=_message(current),
                frames=frames[omitted:],
                omitted_frames=omitted,
            )
        )
        if current.__cause__ is not None:
            current = current.__cause__
        else:
            current = None if current.__suppress_context__ else current.__context__
    return chain


def _add(log: RunLog, issue: RunIssue) -> None:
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


def report_run_issue(
    severity: RunSeverity,
    component: str,
    message: str,
    parameter: Optional[str] = None,
    consequence: Optional[str] = None,
    log_prefix: str = "",
    depth: int = 1,
) -> None:
    """Log a problem of the run and add it to the open run log.

    The application log gets ``log_prefix``, ``message`` and ``consequence`` as one line. Without
    an open run log (e.g. outside an energy management run) the problem is only logged. A
    problem already in the log is not added again. Never raises.

    Args:
        severity: ``"ERROR"`` for an invalid or missing input or a failed part of the run,
            ``"WARNING"`` for a fallback that may be intended.
        component: Configuration section or part of AEOZ the problem is in, e.g.
            ``"optimization.genetic"`` or ``"devices.batteries.battery1"``.
        message: The problem in plain words; no secrets and no large values. Secrets in the
            forms listed in the module documentation are masked in the entry.
        parameter: Name of the parameter concerned, if any.
        consequence: Fallback applied or what was left out, if any.
        log_prefix: Prefix of the line in the application log only, e.g. ``"GENETIC: "``.
        depth: Number of calls between the code the application log names as the origin of
            the line and this function; 1 names the caller.
    """
    text = log_prefix + message
    if consequence is not None:
        text += f" {consequence}" if message.endswith((".", "!", "?")) else f". {consequence}"
    try:
        logger.opt(depth=depth).bind(**{_REPORTED: True}).log(severity, text)
    except Exception:  # noqa: S110 - reporting never fails the run
        pass
    log = _open_log.get()
    if log is None:
        return
    try:
        _add(
            log,
            RunIssue(
                timestamp=to_datetime(in_timezone="UTC"),
                stage=log.current_stage(),
                severity=severity,
                component=clean_text(component),
                parameter=None if parameter is None else clean_text(parameter),
                message=clean_text(message),
                consequence=None if consequence is None else clean_text(consequence),
            ),
        )
    except Exception as exc:  # reporting never fails the run
        logger.debug("Run issue not recorded: {}", exc)


def report_run_failure(message: str, exc: BaseException, depth: int = 1) -> None:
    """Log an exception that stopped a part of the run and add it to the open run log.

    The application log gets ``message`` and the traceback of ``exc`` at ERROR. The open run
    log gets a failure with ``message`` and the exception chain, in the stage the run is in;
    the log line is not added as an issue too. Without an open run log the failure is only
    logged. Never raises.

    Args:
        message: What failed, in plain words, e.g. ``"Adapter update failed."``.
        exc: The exception.
        depth: Number of calls between the code the application log names as the origin of
            the line and this function; 1 names the caller.
    """
    try:
        logger.opt(depth=depth, exception=exc).bind(**{_REPORTED: True}).error(message)
    except Exception:  # noqa: S110 - reporting never fails the run
        pass
    log = _open_log.get()
    if log is not None:
        log.record_failure(exc, message)


def record_forecast_coverage(coverage: ForecastCoverage) -> None:
    """Add the coverage of a forecast input to the open run log.

    A later entry of the same input replaces the earlier one. Without an open run log nothing
    is recorded. Never raises.

    Args:
        coverage: The coverage of the input.
    """
    log = _open_log.get()
    if log is None:
        return
    try:
        log.forecast_coverage = [
            entry for entry in log.forecast_coverage if entry.input != coverage.input
        ] + [coverage]
    except Exception as exc:  # reporting never fails the run
        logger.debug("Forecast coverage not recorded: {}", exc)


def _capture(log: RunLog, record: "Record") -> None:
    """Add a warning or error logged during the run to the log; never raises."""
    try:
        severity: RunSeverity = "ERROR" if record["level"].no >= _ERROR_LEVEL_NO else "WARNING"
        _add(
            log,
            RunIssue(
                timestamp=to_datetime(record["time"], in_timezone="UTC"),
                stage=log.current_stage(),
                severity=severity,
                component=clean_text(str(record["name"])),
                message=clean_text(str(record["message"])),
            ),
        )
    except Exception:  # noqa: S110 - a failing capture must not fail the run
        pass


@contextmanager
def collect_run_issues(log: RunLog) -> Iterator[RunLog]:
    """Collect the problems of the run that runs in this context into ``log``.

    Problems reported with ``report_run_issue()`` and any other warning or error logged in this
    context (the current task, not other tasks or threads) are added to ``log``.

    Args:
        log: The run log; problems are appended to its ``issues``.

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
        logger.debug("Run log capture not available: {}", exc)
    try:
        yield log
    finally:
        _open_log.reset(token)
        if sink_id is not None:
            try:
                logger.remove(sink_id)
            except ValueError:
                pass


class RunLogSummary(PydanticBaseModel):
    """What a list of saved run logs tells of each run."""

    run_id: UUID = Field(json_schema_extra={"description": "Identifier of the run."})
    mode: Optional[EnergyManagementMode] = Field(
        default=None,
        json_schema_extra={"description": "Energy management mode of the run."},
    )
    algorithm: Optional[str] = Field(
        default=None,
        json_schema_extra={"description": "Optimization algorithm of the run, if any."},
    )
    start_datetime: DateTime = Field(json_schema_extra={"description": "Start of the run."})
    end_datetime: Optional[DateTime] = Field(
        default=None, json_schema_extra={"description": "End of the run."}
    )
    outcome: RunOutcome = Field(json_schema_extra={"description": "Outcome of the run."})
    errors: int = Field(json_schema_extra={"description": "Number of ERROR issues listed."})
    warnings: int = Field(json_schema_extra={"description": "Number of WARNING issues listed."})
    failed_stage: Optional[EnergyManagementStage] = Field(
        default=None,
        json_schema_extra={"description": "Stage that failed first, if any."},
    )

    @classmethod
    def of(cls, log: RunLog) -> "RunLogSummary":
        """The summary of a run log."""
        return cls(
            run_id=log.run_id,
            mode=log.mode,
            algorithm=log.algorithm,
            start_datetime=log.start_datetime,
            end_datetime=log.end_datetime,
            outcome=log.outcome,
            errors=log.errors,
            warnings=log.warnings,
            failed_stage=log.failed_stage,
        )


def needs_saving(log: RunLog) -> bool:
    """Whether a run log is saved: its run failed, was aborted or had an error.

    Args:
        log: A closed run log.

    Returns:
        True if the run log is to be saved.
    """
    return log.outcome in ("failed", "aborted") or log.errors > 0


def run_log_directory(output: Optional[Path]) -> Path:
    """The directory of the saved run logs; not created.

    Args:
        output: The data output path of the configuration.

    Returns:
        The run log directory below the data output path.

    Raises:
        FileNotFoundError: If no data output path is configured.
        OSError: If the run log directory is a symbolic link.
    """
    if output is None:
        raise FileNotFoundError("No data output path configured")
    directory = Path(output) / RUN_LOG_DIRECTORY
    if directory.is_symlink():
        raise OSError("Run log directory is a symbolic link")
    return directory


def _saved_files(directory: Path) -> list[Path]:
    """The saved run log files of a directory, newest first."""
    files = []
    for entry in directory.glob("*.json"):
        try:
            if str(UUID(entry.stem)) != entry.stem:
                continue
        except ValueError:
            continue
        if S_ISREG(entry.lstat().st_mode):
            files.append(entry)
    files.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    return files


def save_run_log(log: RunLog, output: Optional[Path], keep: int) -> Optional[Path]:
    """Save a closed run log if it needs saving, and keep the newest ``keep``. Never raises.

    The file is written to a temporary file and moved into place, so a reader never sees a
    partial log. A log that cannot be saved stays in memory; the problem is logged as a
    warning.

    Args:
        log: A closed run log.
        output: The data output path of the configuration.
        keep: The number of saved run logs to keep; 0 saves none.

    Returns:
        The path of the saved file, or None if the log was not saved.
    """
    if not needs_saving(log):
        return None
    if keep <= 0:
        # The run ID still reaches the application log; the run log stays in memory.
        logger.info("Run log {} not saved: ems.run_log_keep is 0", log.run_id)
        return None
    try:
        directory = run_log_directory(output)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f"{log.run_id}.json"
        stream = NamedTemporaryFile(
            "w", dir=directory, prefix=".", suffix=".tmp", encoding="utf-8", delete=False
        )
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(log.model_dump_json(indent=2))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    except Exception as exc:  # recording never fails the run
        logger.warning("Run log {} not saved: {}", log.run_id, exc)
        return None
    try:
        for old in _saved_files(directory)[keep:]:
            old.unlink()
    except OSError as exc:
        logger.warning("Old run logs not removed: {}", exc)
    logger.info("Run log {} saved: {}", log.run_id, path)
    return path


def load_run_log(output: Optional[Path], run_id: UUID) -> bytes:
    """Read a saved run log exactly as it was written.

    Args:
        output: The data output path of the configuration.
        run_id: The identifier of the run.

    Returns:
        The JSON text of the run log.

    Raises:
        FileNotFoundError: If no run log of the run is saved.
        OSError: If the run log cannot be read.
    """
    path = run_log_directory(output) / f"{run_id}.json"
    if not S_ISREG(path.lstat().st_mode):
        raise FileNotFoundError(f"No run log of run {run_id}")
    return path.read_bytes()


def list_run_logs(output: Optional[Path]) -> list[RunLogSummary]:
    """The summaries of the saved run logs, newest first. Unreadable files are skipped.

    A file that can not be read is reported with a warning; one removed meanwhile or with content
    that is no run log is skipped silently.

    Args:
        output: The data output path of the configuration.

    Returns:
        The summaries; empty if no run log is saved or no data output path is configured.
    """
    try:
        files = _saved_files(run_log_directory(output))
    except OSError:
        return []
    summaries = []
    for path in files:
        try:
            summaries.append(RunLogSummary.of(RunLog.model_validate_json(path.read_bytes())))
        except FileNotFoundError:
            continue  # Removed by a newer run that keeps only the newest
        except OSError as exc:
            logger.warning("Could not read the saved run log {}: {}", path.name, exc)
        except Exception as exc:
            logger.debug("Run log {} skipped: {}", path.name, exc)
    return summaries
