"""The card Run logs of the Admin page: saved run logs of the AEOZ application.

The AEOZ application saves the run log of a run that failed, was aborted or had an error. The
card lists them and lets the user

- view one, rendered like the run log on the Plan page,
- download it as a JSON file (through AEOZdash, see ``RUN_LOG_ROUTE``),
- share it: a review step shows the complete JSON that would be shared, then a link opens a new
  GitHub issue with the run log form, filled in through URL parameters. Nothing is sent without
  the user's action in GitHub.
- upload a run log file, e.g. one attached to an issue by another user, to view it. An uploaded
  run log is validated and shown in the answer only: it is not kept, neither by AEOZdash nor by
  the AEOZ application, so it never mixes with the run logs of this instance.

AEOZdash reads the run logs through ``AeozClient`` (ADR 0019).
"""

import asyncio
import json
from typing import Any, Optional
from urllib.parse import urlencode
from uuid import UUID

from loguru import logger
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    Response,
)
from starlette.routing import Route

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import action_vals, client_error
from aeoz.applications.aeozdash.components.html import (
    Button,
    ButtonLink,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    FastHTML,
    Form,
    HiddenInput,
    Input,
    P,
    Pre,
    Summary,
    Table,
    Tbody,
    Td,
    Th,
    Thead,
    Tr,
    UkIcon,
    to_xml,
)
from aeoz.applications.aeozdash.components.runlog import (
    RUN_LOG_ROUTE,
    RunLogCard,
    run_log_download,
    run_log_file_name,
)
from aeoz.applications.aeozdash.components.widgets import Error, Success
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pages.profile import (
    SHARE_ISSUE_URL,
    SHARE_URL_MAX_LENGTH,
)
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import tr
from aeoz.core.emsrunlog import RunLog, RunLogSummary
from aeoz.core.pydantic import ValidationError
from aeoz.utils.datetimeutil import to_datetime

#: Category of the Admin page with the run logs.
RUN_LOGS_CATEGORY = "run_logs"

#: Id of the card that its controls render again.
ADMIN_RUN_LOGS_CARD_ID = "admin-run-logs"

#: Id of the run log shown in the card.
ADMIN_RUN_LOG_ID = "admin-run-log"

#: Route of the controls of the card.
ADMIN_RUN_LOGS_ROUTE = "/aeozdash/run-logs"

#: Largest run log file accepted for upload [bytes].
RUN_LOG_MAX_BYTES = 4 * 1024 * 1024

#: Issue form of a shared run log: .github/ISSUE_TEMPLATE/run-log.yml.
SHARE_RUN_LOG_TEMPLATE = "run-log.yml"

#: Longest text of the exceptions put into the issue form.
SHARE_EXCEPTIONS_MAX_LENGTH = 1000


class RunLogUploadError(ValueError):
    """An uploaded file that is not a run log; the message is shown to the user."""


def parse_run_log(content: bytes) -> RunLog:
    """Validate an uploaded run log file.

    Args:
        content: The file content.

    Returns:
        The run log.

    Raises:
        RunLogUploadError: If the file is too large or no valid run log.
    """
    if not content:
        raise RunLogUploadError(tr("No file selected."))
    if len(content) > RUN_LOG_MAX_BYTES:
        raise RunLogUploadError(
            tr("The file is larger than {size} MiB.", size=RUN_LOG_MAX_BYTES // (1024 * 1024))
        )
    try:
        return RunLog.model_validate_json(content)
    except ValidationError as exc:
        raise RunLogUploadError(
            tr("The file is no run log: {count} errors.", count=exc.error_count())
        ) from exc


def _run_text(mode: Any, algorithm: Optional[str]) -> str:
    """Mode and algorithm of a run, e.g. ``OPTIMIZATION GENETIC``."""
    return " ".join(text for text in (str(mode) if mode else "", algorithm or "") if text)


def share_issue_url(log: RunLog, content: bytes) -> tuple[str, bool]:
    """Return the URL of a new GitHub issue that shares a run log.

    The issue uses the run log form (``SHARE_RUN_LOG_TEMPLATE``); the URL fills in its fields.
    The run log is indented for the reviewers, compact if that is too long, and left out if the
    URL would still get longer than ``SHARE_URL_MAX_LENGTH``.

    Args:
        log: The run log.
        content: The JSON file of the run log, as shown in the review.

    Returns:
        ``(url, includes_run_log)``.
    """
    run = _run_text(log.mode, log.algorithm)
    outcome = f"{log.outcome} ({run})" if run else str(log.outcome)
    stage = str(log.failed_stage) if log.failed_stage else ""
    exceptions = "\n".join(
        f"{exception.type}: {exception.message}"
        for failure in log.failures
        for exception in failure.exceptions
    )[:SHARE_EXCEPTIONS_MAX_LENGTH]
    params = {
        "template": SHARE_RUN_LOG_TEMPLATE,
        "title": f"[RUN LOG]: {outcome}" + (f" in {stage}" if stage else ""),
        "run_id": str(log.run_id),
        "aeoz_version": log.environment.aeoz,
        "outcome": outcome,
        "failed_stage": stage,
        "exceptions": exceptions,
    }
    document = json.loads(content)
    for text in (
        json.dumps(document, indent=1, ensure_ascii=False),
        json.dumps(document, separators=(",", ":"), ensure_ascii=False),
    ):
        url = f"{SHARE_ISSUE_URL}?{urlencode({**params, 'run_log': text})}"
        if len(url) <= SHARE_URL_MAX_LENGTH:
            return url, True
    return f"{SHARE_ISSUE_URL}?{urlencode(params)}", False


def _timezone(aeoz: AeozClient) -> str:
    """Zone of the times shown: the one of the location, UTC without one or without answer."""
    try:
        config = aeoz.snapshot().config
    except AeozClientError:
        return "UTC"
    return (config.general.timezone if config.general else None) or "UTC"


def _hx() -> dict[str, str]:
    return {
        "hx_post": request_url_for(ADMIN_RUN_LOGS_ROUTE),
        "hx_target": f"#{ADMIN_RUN_LOGS_CARD_ID}",
        "hx_swap": "outerHTML",
    }


def _action_button(label: str, action: str, run_id: UUID) -> Button:
    return Button(
        label,
        type="button",
        hx_vals=action_vals(action, run_id=str(run_id)),
        cls=(ButtonT.default, ButtonT.sm),
        **_hx(),
    )


def _row(summary: RunLogSummary, timezone: str) -> Tr:
    """One saved run log with its controls."""
    return Tr(
        Td(str(to_datetime(summary.start_datetime, in_timezone=timezone, as_string=True))),
        Td(_run_text(summary.mode, summary.algorithm)),
        Td(str(summary.outcome)),
        Td(str(summary.failed_stage) if summary.failed_stage else ""),
        Td(f"{summary.errors}/{summary.warnings}"),
        Td(
            Div(
                _action_button(tr("View"), "view", summary.run_id),
                ButtonLink(
                    tr("Download"),
                    href=request_url_for(f"{RUN_LOG_ROUTE}/{summary.run_id}.json"),
                    download=run_log_file_name(summary.run_id),
                    cls=(ButtonT.default, ButtonT.sm),
                ),
                _action_button(tr("Share"), "share", summary.run_id),
                cls="flex flex-wrap gap-2",
            )
        ),
    )


def _list(summaries: list[RunLogSummary], timezone: str) -> Any:
    if not summaries:
        return P(tr("No run log is saved."), cls="text-sm")
    return Div(
        Table(
            Thead(
                Tr(
                    Th(tr("Start")),
                    Th(tr("Run")),
                    Th(tr("Outcome")),
                    Th(tr("Failed stage")),
                    Th(tr("Errors/Warnings")),
                    Th(""),
                )
            ),
            Tbody(*(_row(summary, timezone) for summary in summaries)),
            cls="text-xs",
        ),
        cls="overflow-x-auto",
    )


def _upload_form() -> Form:
    return Form(
        HiddenInput(name="action", value="upload"),
        Input(
            type="file",
            name="file",
            accept=".json,application/json",
            aria_label=tr("Run log file"),
            cls="w-auto",
        ),
        Button(tr("Upload and view"), type="submit", cls=ButtonT.default),
        hx_encoding="multipart/form-data",
        cls="flex flex-wrap items-center gap-3",
        **_hx(),
    )


def ShareReview(log: RunLog, content: bytes) -> Div:
    """The review step of sharing: the complete run log, then the link to the GitHub issue."""
    url, includes_run_log = share_issue_url(log, content)
    hint = (
        tr("The link opens a GitHub issue that contains this run log.")
        if includes_run_log
        else tr(
            "The run log is too large to include automatically. Download it and attach the "
            "file to the GitHub issue."
        )
    )
    text = json.dumps(json.loads(content), indent=2, ensure_ascii=False)
    return Div(
        P(
            tr(
                "Read the run log before you share it: the issue is public. Private settings "
                "are left out and secrets are masked, but messages may still name something "
                "you do not want to share."
            ),
            cls="text-sm font-bold",
        ),
        Pre(text, cls="text-xs overflow-x-auto max-h-96"),
        Div(
            ButtonLink(
                tr("Open GitHub issue"),
                href=url,
                target="_blank",
                rel="noopener noreferrer",
                cls=ButtonT.primary,
            ),
            P(hint, cls="text-xs opacity-70"),
            cls="flex flex-wrap items-center gap-2",
        ),
        cls="space-y-2",
    )


def AdminRunLogsCard(
    aeoz: AeozClient,
    *,
    shown: Optional[RunLog] = None,
    uploaded: bool = False,
    review: Optional[tuple[RunLog, bytes]] = None,
    error: Optional[str] = None,
) -> Card:
    """The card of the saved run logs: list, a shown run log or share review, and upload.

    Args:
        aeoz: Client of the AEOZ application.
        shown: Run log to show below the list.
        uploaded: ``shown`` was uploaded; it is not offered for download or sharing.
        review: Run log and its file to review before sharing.
        error: What went wrong with the last action, in the display language.

    Returns:
        The card; its controls render it again.
    """
    timezone = _timezone(aeoz)
    content: list[Any] = [
        P(
            tr(
                "The AEOZ application saves the run log of a run that failed, was aborted or "
                "had an error. Upload a run log file, e.g. from an issue, to view it; it is not "
                "kept."
            ),
            cls="text-sm",
        )
    ]
    if error:
        content.append(Error(error))
    try:
        content.append(_list(aeoz.run_logs(), timezone))
    except AeozClientError as exc:
        logger.warning(f"Can not retrieve the run logs from {aeoz.base_url}: {exc}")
        content.append(
            client_error(
                tr(
                    "Can not retrieve the run logs from {url}",
                    url=aeoz.base_url,
                ),
                exc,
            )
        )
    content.append(_upload_form())
    if review is not None:
        content.append(ShareReview(*review))
    if shown is not None:
        if uploaded:
            content.append(Success(tr("Uploaded run log, shown here only and not kept.")))
        content.append(
            RunLogCard(
                shown,
                None,
                open=True,
                timezone=timezone,
                card_id=ADMIN_RUN_LOG_ID,
                download=not uploaded,
            )
        )
    return Card(
        Details(
            Summary(
                DivHStacked(UkIcon(icon="scroll-text"), P(tr("Run logs"))),
                cls="list-none",
            ),
            Div(*content, cls="space-y-3"),
            open=bool(error or shown is not None or review is not None),
        ),
        id=ADMIN_RUN_LOGS_CARD_ID,
    )


def AdminRunLogs(aeoz: AeozClient) -> tuple[str, Card]:
    """The category of the run logs on the Admin page."""
    return RUN_LOGS_CATEGORY, AdminRunLogsCard(aeoz)


def run_logs_action(aeoz: AeozClient, action: str, run_id: str, upload: Optional[bytes]) -> Card:
    """Answer a control of the card.

    Args:
        aeoz: Client of the AEOZ application.
        action: ``view`` or ``share`` a saved run log, ``upload`` a file to view it; anything
            else shows the card.
        run_id: The run of ``view`` and ``share``.
        upload: The uploaded file of ``upload``.

    Returns:
        The card with the result of the action.
    """
    if action == "upload":
        try:
            return AdminRunLogsCard(aeoz, shown=parse_run_log(upload or b""), uploaded=True)
        except RunLogUploadError as exc:
            return AdminRunLogsCard(aeoz, error=str(exc))
    if action not in ("view", "share"):
        return AdminRunLogsCard(aeoz)
    try:
        identifier = UUID(run_id)
        content = aeoz.saved_run_log(identifier)
        if content is None:
            return AdminRunLogsCard(
                aeoz, error=tr("No run log of run {run_id} is saved.", run_id=run_id)
            )
        log = RunLog.model_validate_json(content)
    except ValidationError:
        return AdminRunLogsCard(
            aeoz, error=tr("The saved run log of run {run_id} is not valid.", run_id=run_id)
        )
    except ValueError:
        return AdminRunLogsCard(
            aeoz, error=tr("No run log of run {run_id} is saved.", run_id=run_id)
        )
    except AeozClientError as exc:
        return AdminRunLogsCard(
            aeoz,
            error=tr("Can not retrieve the run log {run_id}: {error}", run_id=run_id, error=exc),
        )
    if action == "share":
        return AdminRunLogsCard(aeoz, review=(log, content))
    return AdminRunLogsCard(aeoz, shown=log)


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the card Run logs of the Admin page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get(f"{RUN_LOG_ROUTE}/{{filename}}")
    def get_aeozdash_run_log_file(request: Request, filename: str) -> Response:
        """Download the run log of a run of the AEOZ application.

        AEOZdash fetches the file, so the browser does not need to reach the AEOZ application.

        Args:
            request (Request): The incoming FastHTML request.
            filename (str): ``<run_id>.json``.

        Returns:
            Response: The run log as an attachment; 404 if the AEOZ application has no run log of
            the run, 502 if it cannot be read.
        """
        try:
            run_id = UUID(filename.removesuffix(".json"))
        except ValueError:
            return JSONResponse({"error": "File not found"}, status_code=404)
        try:
            content = run_log_download(services.aeoz, run_id)
        except AeozClientError as e:
            logger.warning(f"Can not retrieve the run log {run_id}: {e}")
            return JSONResponse({"error": "AEOZ application not readable"}, status_code=502)
        if content is None:
            return JSONResponse({"error": "File not found"}, status_code=404)
        return Response(
            content,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{run_log_file_name(run_id)}"'},
        )

    async def post_aeozdash_run_logs(request: Request) -> HTMLResponse:
        """Answer the controls of the card Run logs of the Admin page.

        The form field ``action`` selects ``view`` or ``share`` of the saved run log ``run_id``, or
        ``upload`` of the run log file ``file`` to view it; the uploaded file is not kept.

        A plain Starlette route, like ``post_aeozdash_config()``: it reads an uploaded file.

        Args:
            request (Request): The incoming request.

        Returns:
            HTMLResponse: The card Run logs.
        """
        form = await request.form()
        upload = form.get("file")
        content = (
            await upload.read(RUN_LOG_MAX_BYTES + 1) if isinstance(upload, UploadFile) else None
        )
        card = await asyncio.to_thread(
            run_logs_action,
            services.aeoz,
            str(form.get("action", "")),
            str(form.get("run_id", "")),
            content,
        )
        return HTMLResponse(to_xml(card))

    app.add_route(Route(ADMIN_RUN_LOGS_ROUTE, post_aeozdash_run_logs, methods=["POST"]))
