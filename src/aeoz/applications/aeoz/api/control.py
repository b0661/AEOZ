"""REST API of the device controllers.

Read-only status of the device controllers of the control adapter, for clients such as
AEOZdash::

    GET /v1/control                           configured controllers with their state
    GET /v1/control/{device_id}/status        status, active command, readings and settings
    GET /v1/control/{device_id}/diagnostics   diagnostic series and suggested graphs
    GET /v1/control/{device_id}/events        last raw diagnostic events, newest first
    GET /v1/control/types                     registered controller types and their devices
    GET /v1/control/types/{controller_type}/image
                                              picture of the device, cached locally
    GET /v1/control/discovery/methods         device discovery methods and their hints
    POST /v1/control/discovery/estimate       how long a discovery job would take
    POST /v1/control/discovery/job            start a discovery job (one at a time)
    GET /v1/control/discovery/job             the running or the last discovery job
    DELETE /v1/control/discovery/job          cancel the running discovery job
    GET /v1/control/discovery/{method_id}/report     what its runs found so far (persistent)
    DELETE /v1/control/discovery/{method_id}/report  clear that report

Every configured controller is listed, also one that failed to start (state
``start_failed`` with the start error) or is not running (state ``stopped``). The
diagnostic series and events are only collected while the diagnostic log of the controller
is enabled (``diagnostic_log_capacity`` > 0, see ``diagnostics_enabled``).

Device discovery (ADR 0030) also works while the control adapter is disabled: it only reads the
configured controllers, for the default hints and to mark devices that are already configured. It
runs as a discovery job in the background (ADR 0031): the found devices go into the reports while
it runs.
"""

import asyncio
import dataclasses
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Body
from fastapi import Path as FastapiPath
from fastapi import Query, Response

from aeoz.adapter.control import (
    ControlAdapter,
    controller_settings_classes,
    controller_types,
    discovery_methods,
)
from aeoz.adapter.controllers.controlabc import (
    ControlCommand,
    ControlDiagnosticLog,
    ControllerBaseSettings,
    ControlStatus,
)
from aeoz.adapter.controllers.controldiagnostics import DiagnosticView, json_safe
from aeoz.adapter.controllers.controldiscovery import (
    REPORT_FOLDER,
    DiscoveryBusy,
    DiscoveryReport,
    DiscoveryReports,
    FoundDevice,
    InvalidHints,
    UnknownDiscoveryMethod,
    device_identity,
    discovery_identity,
    hints_data,
    mark_configured,
)
from aeoz.adapter.controllers.controldiscoveryjob import (
    DiscoveryContext,
    DiscoveryJob,
    JobStatus,
    MethodStatus,
    PlannedMethod,
    plan_methods,
)
from aeoz.applications.aeoz.api.controlpicture import device_pictures
from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.core.pydantic import Field, PydanticBaseModel
from aeoz.utils.datetimeutil import DateTime

router = APIRouter(prefix="/v1/control", tags=["control"])

DeviceIdPath = Annotated[
    str, FastapiPath(description="Device id of the controller, e.g. 'inverter1'.")
]

DiscoveryMethodPath = Annotated[
    str, FastapiPath(description="Id of the discovery method, e.g. 'sma:speedwire'.")
]

ControllerTypePath = Annotated[
    str, FastapiPath(description="Controller type, e.g. 'sma:energy-meter'.")
]

#: Browsers may keep a device picture for a day.
PICTURE_MAX_AGE_S = 86400

ControllerState = Literal["running", "start_failed", "stopped"]

# Fields of the ControlCommand base class; the other fields of a command are its payload.
_COMMAND_BASE_FIELDS = frozenset(field.name for field in dataclasses.fields(ControlCommand))


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------
class ControllerSummary(PydanticBaseModel):
    """State of one configured device controller."""

    device_id: str = Field(description="Device id of the controller.")
    controller_type: str = Field(description="Controller type, e.g. 'sma:energy-meter'.")
    state: ControllerState = Field(
        description=(
            "'running': started; 'start_failed': the last start failed (see 'error'); "
            "'stopped': not running, e.g. until the next start after a reconfiguration."
        )
    )
    connected: bool = Field(default=False, description="Whether the device is connected.")
    error: Optional[str] = Field(
        default=None, description="Start error, or the last error of the running controller."
    )
    status_time: Optional[DateTime] = Field(
        default=None, description="Time of the last status of the running controller."
    )
    diagnostics_enabled: bool = Field(
        description="Whether diagnostic series and events are collected (log capacity > 0)."
    )
    settings_pending: bool = Field(
        default=False,
        description=(
            "Whether the configured settings differ from the ones the running controller uses. "
            "While the Control adapter is enabled, they are applied when the controller is "
            "restarted: right after a change of a setting by PUT /v1/config/{path} (as the "
            "Config tab does), otherwise (e.g. after the whole configuration was replaced or "
            "reverted) at the next energy management run."
        ),
    )


class ControlCommandView(PydanticBaseModel):
    """Command a controller executes."""

    label: str = Field(description="Label of the command, e.g. the operation mode.")
    date_time: DateTime = Field(description="Start of the command.")
    valid_until: Optional[DateTime] = Field(
        default=None, description="End of the command; None: until the next command."
    )
    payload: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Controller specific fields of the command, e.g. 'mode' and 'operation_factor'."
        ),
    )


class ControllerStatusView(ControllerSummary):
    """Status of one device controller."""

    active_command: Optional[ControlCommandView] = Field(
        default=None, description="Command in effect; None: no command (safe state)."
    )
    data: dict[str, Any] = Field(
        default_factory=dict, description="Readings the controller published last."
    )
    settings: dict[str, Any] = Field(
        default_factory=dict, description="Settings of the controller."
    )


class ControllerTypeView(PydanticBaseModel):
    """A registered controller type and the device it drives."""

    controller_type: str = Field(description="Controller type, e.g. 'sma:energy-meter'.")
    vendor: Optional[str] = Field(default=None, description="Vendor of the device.")
    product: Optional[str] = Field(default=None, description="Product name of the device.")
    product_url: Optional[str] = Field(
        default=None, description="Vendor product page of the device."
    )
    image_url: Optional[str] = Field(
        default=None,
        description=(
            "Vendor picture of the device. Clients show the locally cached copy of "
            "GET /v1/control/types/{controller_type}/image instead."
        ),
    )
    doc_url: Optional[str] = Field(
        default=None, description="Device page in the published documentation."
    )
    validated_with: Optional[str] = Field(
        default=None,
        description=(
            "The real device the controller was checked on (model, firmware); None: not "
            "validated on a real device."
        ),
    )


class DiscoveryMethodView(PydanticBaseModel):
    """A device discovery method and the hints it takes."""

    method_id: str = Field(description="Id of the discovery method, e.g. 'sma:speedwire'.")
    description: str = Field(description="What the method looks for and how.")
    controller_types: list[str] = Field(
        description="Controller types the method may propose settings for."
    )
    device_sections: list[str] = Field(
        default_factory=list,
        description="Device sections the method may propose settings for, e.g. 'devices.batteries'.",
    )
    hints_schema: dict[str, Any] = Field(description="JSON schema of the hints of the method.")
    default_hints: dict[str, Any] = Field(
        description="Hints a discovery starts from, e.g. to pre-fill a form."
    )


class SettingsProposalView(PydanticBaseModel):
    """Settings proposed for a found device, for one configuration list."""

    config_key: str = Field(
        default="adapter.control.controllers",
        description=(
            "Configuration list the proposal is for: 'adapter.control.controllers' or a device "
            "section, e.g. 'devices.batteries'."
        ),
    )
    controller_type: Optional[str] = Field(
        default=None,
        description="Controller type, e.g. 'sma:energy-meter'; null for a device section.",
    )
    settings: dict[str, Any] = Field(
        description="Settings the discovery filled in; partial, also in nested settings."
    )
    configured_as: Optional[str] = Field(
        default=None,
        description="Device id of the configured entry that is this device, if any.",
    )


class FoundDeviceView(PydanticBaseModel):
    """A device the discovery found."""

    method_id: str = Field(description="Id of the discovery method that found it.")
    vendor: str = Field(description="Vendor of the device.")
    product: Optional[str] = Field(default=None, description="Product name, if known.")
    serial: Optional[str] = Field(default=None, description="Serial number, if known.")
    address: Optional[str] = Field(default=None, description="Network address, if any.")
    identity: str = Field(
        default="",
        description=(
            "Identity of the device for its method, e.g. 'sma:speedwire/serial:3015000000', "
            "else by its address; a battery or inverter device added from it keeps it in "
            "'discovered_as'."
        ),
    )
    proposals: list[SettingsProposalView] = Field(
        default_factory=list,
        description="Settings proposals; empty: the device is listed for information only.",
    )
    facts: dict[str, str] = Field(
        default_factory=dict, description="Further information about the device."
    )


class DiscoveryJobRequest(PydanticBaseModel):
    """The discovery methods a discovery job runs, with their hints."""

    methods: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Hints by discovery method id (see GET /v1/control/discovery/methods); missing hints "
            "take their default. Empty: every method with its default hints."
        ),
        examples=[{"sma:speedwire": {"duration_s": 3.0}}],
    )


class MethodEstimateView(PydanticBaseModel):
    """How long one discovery method of a job takes at most."""

    method_id: str = Field(description="Id of the discovery method.")
    estimate_s: float = Field(description="Estimated seconds, from its hints.")


class DiscoveryEstimateView(PydanticBaseModel):
    """How long a discovery job would take, method by method in the order they would run."""

    methods: list[MethodEstimateView] = Field(description="The methods, fastest first.")
    estimate_s: float = Field(description="Estimated seconds of the whole job.")


class DiscoveryMethodStateView(MethodEstimateView):
    """State of one discovery method in a discovery job."""

    status: MethodStatus = Field(
        description=(
            "'waiting', 'running', 'done', 'unavailable' (cannot run here, e.g. no socket), "
            "'failed' (unexpected error) or 'cancelled' (by the user or the time limit of the "
            "job)."
        )
    )
    phase: Optional[str] = Field(default=None, description="What it does now, if it tells.")
    done: int = Field(default=0, description="Steps of the phase done.")
    total: int = Field(default=0, description="Steps of the phase; 0 if it does not tell.")
    found: int = Field(default=0, description="Devices it reported so far.")
    notes: list[str] = Field(default_factory=list, description="Notes of the method.")
    error: Optional[str] = Field(default=None, description="Why it is 'unavailable' or 'failed'.")


class DiscoveryJobView(PydanticBaseModel):
    """A discovery job: the methods it runs one after another, and how far it got.

    The devices it finds go into the reports of their methods while it runs.
    """

    job_id: str = Field(description="Id of the job, new for every job.")
    status: JobStatus = Field(
        description=(
            "'running', 'cancelling' (asked to stop), 'finished' or 'cancelled' (a method was "
            "cancelled, by the user or the time limit of 1 h). A cancel that stopped no method "
            "ends the job 'finished'."
        )
    )
    started: DateTime = Field(description="Time the job started.")
    ended: Optional[DateTime] = Field(default=None, description="Time it ended, if it did.")
    estimate_s: float = Field(description="Estimated seconds of the whole job.")
    remaining_s: float = Field(description="Estimated seconds until it ends; 0 when it ended.")
    found: int = Field(description="Devices all its methods reported so far.")
    methods: list[DiscoveryMethodStateView] = Field(
        description="Its methods in the order they run."
    )


class ReportedDeviceView(FoundDeviceView):
    """A device in a discovery report."""

    last_seen: DateTime = Field(description="Time of the latest run that found the device.")


class DiscoveryReportView(PydanticBaseModel):
    """What the runs of one discovery method found, kept until the report is cleared.

    A run replaces the entries of the devices it found again (same serial, else same address)
    and adds new ones; devices it did not find stay with their ``last_seen``.
    """

    method_id: str = Field(description="Id of the discovery method.")
    time: DateTime = Field(description="Time of the latest run.")
    hints: dict[str, Any] = Field(default_factory=dict, description="Hints of the latest run.")
    notes: list[str] = Field(default_factory=list, description="Notes of the latest run.")
    devices: list[ReportedDeviceView] = Field(
        default_factory=list,
        description="The devices found so far; `configured_as` reflects the configuration now.",
    )


class DiagnosticEvent(PydanticBaseModel):
    """One raw event of the diagnostic log of a controller."""

    seq: int = Field(description="Sequence number in the diagnostic log.")
    date_time: DateTime = Field(description="Time of the event.")
    event: str = Field(description="Event name, e.g. 'register_write'.")
    data: dict[str, Any] = Field(default_factory=dict, description="Event data.")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def command_view(command: ControlCommand) -> ControlCommandView:
    """View of a command: base fields and the controller specific payload."""
    return ControlCommandView(
        label=command.label,
        date_time=command.date_time,
        valid_until=command.valid_until,
        payload={
            field.name: json_safe(getattr(command, field.name))
            for field in dataclasses.fields(command)
            if field.name not in _COMMAND_BASE_FIELDS
        },
    )


def _text(value: Any) -> Optional[str]:
    """A text field of a found device: ``str()`` of what the method gave, e.g. an IP address."""
    return None if value is None else str(value)


def _device_fields(device: FoundDevice) -> dict[str, Any]:
    """Fields of the view of a found device; text fields become strings."""
    return {
        "method_id": str(device.method_id),
        "vendor": str(device.vendor),
        "product": _text(device.product),
        "serial": _text(device.serial),
        "address": _text(device.address),
        "identity": discovery_identity(device),
        "proposals": [
            SettingsProposalView(
                config_key=proposal.config_key,
                controller_type=_text(proposal.controller_type),
                settings={str(key): json_safe(value) for key, value in proposal.settings.items()},
                configured_as=proposal.configured_as,
            )
            for proposal in device.proposals
        ],
        "facts": {str(key): str(value) for key, value in device.facts.items()},
    }


def discovery_job_view(job: DiscoveryJob) -> DiscoveryJobView:
    """View of a discovery job."""
    return DiscoveryJobView(
        job_id=job.job_id,
        status=job.status,
        started=job.started,
        ended=job.ended,
        estimate_s=job.estimate_s,
        remaining_s=job.remaining_s,
        found=job.found,
        methods=[
            DiscoveryMethodStateView(
                method_id=m.method_id,
                estimate_s=m.estimate_s,
                status=m.status,
                phase=m.phase,
                done=m.done,
                total=m.total,
                found=m.found,
                notes=[str(note) for note in m.notes],
                error=m.error,
            )
            for m in job.methods
        ],
    )


def discovery_report_view(
    report: DiscoveryReport,
    configured: dict[str, ControllerBaseSettings],
    configured_devices: Optional[dict[str, dict[str, Any]]] = None,
) -> DiscoveryReportView:
    """View of a discovery report, with ``configured_as`` from the configuration now."""
    return DiscoveryReportView(
        method_id=report.method_id,
        time=report.time,
        hints={str(key): json_safe(value) for key, value in report.hints.items()},
        notes=list(report.notes),
        devices=[
            ReportedDeviceView(
                **_device_fields(device), last_seen=report.last_seen[device_identity(device)]
            )
            for device in mark_configured(report.devices, configured, configured_devices)
        ],
    )


def _known_method(method_id: str) -> None:
    """Raise 404 unless a discovery method with this id is registered."""
    if method_id not in discovery_methods():
        raise EOSProblem(
            status=404,
            title="Unknown discovery method",
            detail=f"No discovery method '{method_id}' is registered.",
        )


def _reports(adapter: ControlAdapter) -> DiscoveryReports:
    """The discovery reports, in the data folder of the AEOZ application."""
    return DiscoveryReports(Path(adapter.config.general.data_folder_path) / REPORT_FOLDER)


def _adapter() -> ControlAdapter:
    return ControlAdapter()


def _configured(adapter: ControlAdapter) -> dict[str, ControllerBaseSettings]:
    return dict(adapter.config.adapter.control.controllers)


def _configured_devices(adapter: ControlAdapter) -> dict[str, dict[str, Any]]:
    """Configured devices of the sections discovery proposes for, by section and device id."""
    devices = adapter.config.devices
    return {
        "devices.batteries": dict(devices.batteries or {}),
        "devices.inverters": dict(devices.inverters or {}),
    }


def _settings_of(adapter: ControlAdapter, device_id: str) -> ControllerBaseSettings:
    """Settings of a configured controller, or raise 404."""
    settings = _configured(adapter).get(device_id)
    if settings is None:
        raise EOSProblem(
            status=404,
            title="Unknown device controller",
            detail=f"No device controller '{device_id}' is configured.",
        )
    return settings


def _controller_type(settings: ControllerBaseSettings) -> str:
    """Controller type of the settings (declared by every concrete settings class)."""
    return str(getattr(settings, "controller_type", type(settings).__name__))


def _log_of(adapter: ControlAdapter, device_id: str) -> Optional[ControlDiagnosticLog]:
    return adapter.diagnostic_logs.get(device_id)


def _state(
    adapter: ControlAdapter, device_id: str, settings: ControllerBaseSettings
) -> tuple[ControllerSummary, Optional[ControlStatus]]:
    """Summary of a configured controller and the status of the running one."""
    log = _log_of(adapter, device_id)
    diagnostics_enabled = log.enabled if log is not None else settings.diagnostic_log_capacity > 0
    controller = adapter.controllers.get(device_id)
    status: Optional[ControlStatus] = None
    if controller is not None:
        try:
            status = controller.status
        except RuntimeError:  # not started (any more)
            status = None
    if status is not None:
        summary = ControllerSummary(
            device_id=device_id,
            controller_type=_controller_type(settings),
            state="running",
            connected=status.connected,
            error=status.error,
            status_time=status.date_time,
            diagnostics_enabled=diagnostics_enabled,
            settings_pending=controller is not None and controller.settings_changed(settings),
        )
    else:
        start_error = adapter.start_errors.get(device_id)
        summary = ControllerSummary(
            device_id=device_id,
            controller_type=_controller_type(settings),
            state="start_failed" if start_error is not None else "stopped",
            error=start_error,
            diagnostics_enabled=diagnostics_enabled,
        )
    return summary, status


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("", response_model=list[ControllerSummary])
async def get_controllers() -> list[ControllerSummary]:
    """Return the configured device controllers with their state, sorted by device id."""
    adapter = _adapter()
    configured = _configured(adapter)
    return [
        _state(adapter, device_id, configured[device_id])[0] for device_id in sorted(configured)
    ]


@router.get("/{device_id}/status", response_model=ControllerStatusView)
async def get_controller_status(device_id: DeviceIdPath) -> ControllerStatusView:
    """Return the status of a device controller: state, active command, readings, settings.

    Raises:
        EOSProblem: 404 if no controller with this device id is configured.
    """
    adapter = _adapter()
    settings = _settings_of(adapter, device_id)
    summary, status = _state(adapter, device_id, settings)
    return ControllerStatusView(
        **summary.model_dump(),
        active_command=None
        if status is None or status.active_command is None
        else command_view(status.active_command),
        data={} if status is None else json_safe(status.data),
        settings=settings.model_dump(mode="json"),
    )


@router.get("/{device_id}/diagnostics", response_model=DiagnosticView)
async def get_controller_diagnostics(
    device_id: DeviceIdPath,
    since_seq: Annotated[
        int | None,
        Query(ge=0, description="Return diagnostic data after this sequence number."),
    ] = None,
    max_points: Annotated[
        int,
        Query(ge=1, le=5000, description="Maximum number of diagnostic points to return."),
    ] = 500,
) -> DiagnosticView:
    """Return the diagnostic series and suggested graphs of a device controller.

    The series are collected while the diagnostic log of the controller is enabled and
    survive controller restarts. Pass the ``last_seq`` of the previous view as ``since_seq``
    to get new points only.

    Raises:
        EOSProblem: 404 if no controller with this device id is configured.
    """
    adapter = _adapter()
    _settings_of(adapter, device_id)
    log = _log_of(adapter, device_id)
    if log is None:  # not reconciled yet
        return DiagnosticView(device_id=device_id, last_seq=0, graphs=[], series={})
    view = log.series_view(since_seq or 0, max_points)
    return view.model_copy(update={"device_id": device_id})


@router.get("/{device_id}/events", response_model=list[DiagnosticEvent])
async def get_controller_events(
    device_id: DeviceIdPath,
    limit: Annotated[
        int, Query(ge=1, le=1000, description="Maximum number of events to return.")
    ] = 100,
) -> list[DiagnosticEvent]:
    """Return the last raw events of the diagnostic log of a device controller, newest first.

    Empty while the diagnostic log is off.

    Raises:
        EOSProblem: 404 if no controller with this device id is configured.
    """
    adapter = _adapter()
    _settings_of(adapter, device_id)
    log = _log_of(adapter, device_id)
    entries = () if log is None else log.snapshot()
    return [
        DiagnosticEvent(
            seq=entry.seq,
            date_time=entry.date_time,
            event=entry.event,
            data=json_safe(entry.data),
        )
        for entry in reversed(entries[-limit:])
    ]


@router.get("/types", response_model=list[ControllerTypeView])
async def get_controller_types() -> list[ControllerTypeView]:
    """Return the registered controller types with their devices, sorted by controller type.

    Lists every type, configured or not, e.g. for the Config tab.
    """
    views = []
    for controller_type, controller_class in controller_types().items():
        device = controller_class.DEVICE_DESCRIPTION
        if device is None:
            views.append(ControllerTypeView(controller_type=controller_type))
            continue
        views.append(
            ControllerTypeView(
                controller_type=controller_type,
                vendor=device.vendor,
                product=device.product,
                product_url=device.product_url,
                image_url=device.image_url,
                doc_url=device.doc_url,
                validated_with=device.validated_with,
            )
        )
    return views


@router.get(
    "/types/{controller_type}/image",
    response_class=Response,
    responses={
        200: {
            "description": "The picture of the device.",
            "content": {
                "image/png": {},
                "image/jpeg": {},
                "image/gif": {},
                "image/webp": {},
            },
        }
    },
)
def get_controller_type_image(controller_type: ControllerTypePath) -> Response:
    """Return the picture of the device a controller type drives.

    The picture is the vendor's. It is fetched from the vendor once and served from the local
    cache afterwards (ADR 0018). While it cannot be fetched, e.g. offline, the answer is 404 and
    a fetch is tried again after a back-off.

    Raises:
        EOSProblem: 404 if the controller type is unknown, has no device picture, or the
            picture is not available.
    """
    controller_class = controller_types().get(controller_type)
    if controller_class is None:
        raise EOSProblem(
            status=404,
            title="Unknown controller type",
            detail=f"No controller type '{controller_type}' is registered.",
        )
    device = controller_class.DEVICE_DESCRIPTION
    picture = None if device is None else device_pictures.get(device.image_url)
    if picture is None:
        raise EOSProblem(
            status=404,
            title="Device picture not available",
            detail=f"The picture of controller type '{controller_type}' is not available.",
        )
    return Response(
        content=picture.content,
        media_type=picture.media_type,
        headers={"Cache-Control": f"max-age={PICTURE_MAX_AGE_S}"},
    )


@router.get("/discovery/methods", response_model=list[DiscoveryMethodView])
async def get_discovery_methods() -> list[DiscoveryMethodView]:
    """Return the device discovery methods with the schema and the defaults of their hints."""
    configured = _configured(_adapter())
    return [
        DiscoveryMethodView(
            method_id=method_id,
            description=method.DESCRIPTION,
            controller_types=list(method.proposed_controller_types(controller_types())),
            device_sections=list(method.DEVICE_SECTIONS),
            hints_schema=method.Hints.model_json_schema(),
            default_hints=hints_data(method.default_hints(configured)),
        )
        for method_id, method in discovery_methods().items()
    ]


def _planned(request: Optional[DiscoveryJobRequest]) -> list[PlannedMethod]:
    """The methods of a job request with their hints, fastest first; 404 or 422 if invalid."""
    requested = {} if request is None else request.methods
    try:
        return plan_methods(
            requested, methods=discovery_methods(), configured=_configured(_adapter())
        )
    except UnknownDiscoveryMethod as exc:
        raise EOSProblem(
            status=404,
            title="Unknown discovery method",
            detail=f"No discovery method '{exc}' is registered.",
        ) from exc
    except InvalidHints as exc:
        raise EOSProblem(
            status=422,
            title="Invalid discovery hints",
            detail=f"The hints of discovery method '{exc.method_id}' are invalid.",
            extensions={"errors": exc.errors},
        ) from exc


_JOB_BODY = Body(description="Hints by discovery method; no body: all methods, default hints.")


@router.post("/discovery/estimate", response_model=DiscoveryEstimateView)
async def post_discovery_estimate(
    request: Annotated[Optional[DiscoveryJobRequest], _JOB_BODY] = None,
) -> DiscoveryEstimateView:
    """Return how long a discovery job with these methods and hints would take; starts nothing.

    Raises:
        EOSProblem: 404 for an unknown method, 422 for invalid hints.
    """
    planned = _planned(request)
    return DiscoveryEstimateView(
        methods=[
            MethodEstimateView(method_id=p.method.METHOD_ID, estimate_s=p.estimate_s)
            for p in planned
        ],
        estimate_s=sum(p.estimate_s for p in planned),
    )


@router.post("/discovery/job", response_model=DiscoveryJobView, status_code=202)
async def post_discovery_job(
    request: Annotated[Optional[DiscoveryJobRequest], _JOB_BODY] = None,
) -> DiscoveryJobView:
    """Start a discovery job: it runs the methods in the background, fastest first.

    Only one discovery job runs at a time. Nothing is written to a device or to the
    configuration; the found devices go into the reports of their methods while the job runs.

    Raises:
        EOSProblem: 404 for an unknown method, 422 for invalid hints, 409 while a discovery job
            runs (with its state in ``job``).
    """
    planned = _planned(request)
    adapter = _adapter()
    runner = adapter.discovery_jobs
    try:
        job = runner.start(
            planned,
            DiscoveryContext(
                methods=discovery_methods(),
                settings_classes=controller_settings_classes(),
                configured=_configured(adapter),
                configured_devices=_configured_devices(adapter),
                reports=_reports(adapter),
            ),
        )
    except DiscoveryBusy as exc:
        running = runner.job()
        raise EOSProblem(
            status=409,
            title="Device discovery already running",
            detail=str(exc),
            extensions={}
            if running is None
            else {"job": discovery_job_view(running).model_dump(mode="json")},
        ) from exc
    return discovery_job_view(job)


@router.get("/discovery/job", response_model=DiscoveryJobView)
async def get_discovery_job() -> DiscoveryJobView:
    """Return the running discovery job, else the last one since the application started.

    Raises:
        EOSProblem: 404 if no discovery job ran since the application started.
    """
    job = _adapter().discovery_jobs.job()
    if job is None:
        raise EOSProblem(
            status=404,
            title="No discovery job",
            detail="No discovery job ran since the AEOZ application started.",
        )
    return discovery_job_view(job)


@router.delete("/discovery/job", response_model=DiscoveryJobView, status_code=202)
async def delete_discovery_job() -> DiscoveryJobView:
    """Cancel the running discovery job; it stops at its next request.

    What it found stays in the reports.

    Raises:
        EOSProblem: 404 if no discovery job is running.
    """
    job = _adapter().discovery_jobs.cancel()
    if job is None:
        raise EOSProblem(
            status=404,
            title="No discovery job running",
            detail="There is no running discovery job to cancel.",
        )
    return discovery_job_view(job)


@router.get("/discovery/{method_id}/report", response_model=DiscoveryReportView)
async def get_discovery_report(method_id: DiscoveryMethodPath) -> DiscoveryReportView:
    """Return what the runs of a discovery method found so far, kept until it is cleared.

    Raises:
        EOSProblem: 404 for an unknown method or if the method has no report.
    """
    _known_method(method_id)
    adapter = _adapter()
    report = await asyncio.to_thread(_reports(adapter).load, method_id)
    if report is None:
        raise EOSProblem(
            status=404,
            title="No device discovery report",
            detail=f"Discovery method '{method_id}' has no report yet.",
        )
    return discovery_report_view(report, _configured(adapter), _configured_devices(adapter))


@router.delete("/discovery/{method_id}/report", status_code=204)
async def delete_discovery_report(method_id: DiscoveryMethodPath) -> Response:
    """Clear the report of a discovery method; nothing happens if it has none.

    Raises:
        EOSProblem: 404 for an unknown method.
    """
    _known_method(method_id)
    await asyncio.to_thread(_reports(_adapter()).clear, method_id)
    return Response(status_code=204)
