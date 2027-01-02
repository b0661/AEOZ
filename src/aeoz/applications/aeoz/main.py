#!/usr/bin/env python3

import asyncio
import functools
import hashlib
import hmac
import importlib
import json
import math
import os
import signal
import subprocess
import sys
import traceback
from contextlib import asynccontextmanager
from enum import Enum
from types import FrameType
from typing import (
    Annotated,
    Any,
    AsyncGenerator,
    Callable,
    Dict,
    List,
    NoReturn,
    Optional,
    Union,
    cast,
)
from urllib.parse import quote, urlsplit
from uuid import UUID

# NumPy can fail before AEOZ logging is configured, including via pandas below.
try:
    importlib.import_module("numpy")
except RuntimeError as exc:
    if "NumPy was built with baseline optimizations" in str(exc):
        try:
            print(
                "AEOZ cannot start: NumPy requires CPU instructions that are not available. "
                "If running in a virtual machine, shut it down and configure a compatible CPU "
                "model (for example x86-64-v2 in Proxmox or CPU passthrough in QNAP "
                "Virtualization Station), if supported by the host. Then restart the VM. "
                "If the physical CPU lacks the required instructions, use a compatible host. "
                "See the error below for the missing instructions and the installation guide: "
                "https://aeoz.readthedocs.io/en/latest/develop/install.html"
                "#numpy-x86-v2-startup-error",
                file=sys.stderr,
            )
        except (OSError, ValueError):
            pass  # Preserve the original NumPy error if stderr is unavailable.
    raise

import pandas as pd
import psutil
import uvicorn
from fastapi import Body, Depends, FastAPI, Header
from fastapi import Path as FastapiPath
from fastapi import Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from loguru import logger

from aeoz.adapter.control import ControlAdapter, device_control_clear
from aeoz.applications.aeoz.api.control import router as control_router
from aeoz.applications.aeoz.api.error import (
    EOSProblem,
    create_error_page,
    eos_problem_handler,
    register_problem_handlers,
    validation_detail,
)
from aeoz.applications.aeoz.api.homeassistant import router as homeassistant_router
from aeoz.applications.aeoz.api.legacyload import legacy_load_forecast
from aeoz.applications.aeoz.api.location import router as location_router
from aeoz.applications.aeoz.api.measurement import router as measurement_router
from aeoz.applications.aeoz.api.presence import router as presence_router
from aeoz.applications.aeoz.api.profile import router as profile_router
from aeoz.applications.aeoz.api.pvakkuadaptrest import router as pvadaptive_router
from aeoz.applications.aeoz.api.pvlib import router as pvlib_router
from aeoz.applications.aeoz.api.pvlib import (
    validate_pv_module_configuration,
)
from aeoz.applications.aeoz.api.startaeozdash import stop_aeozdash, supervise_aeozdash
from aeoz.config.config import (
    ConfigEOS,
    GeneralSettings,
    SettingsEOS,
    configuration_change,
)
from aeoz.config.configabc import is_home_assistant_addon
from aeoz.config.configencrypt import (
    PASSWORD_MIN_LENGTH,
    decrypt_config,
    encrypt_config,
    is_encrypted,
)
from aeoz.config.configsecrets import (
    EXPORT_SECRETS_ENV,
    export_secrets_enabled,
    is_masked,
    is_secret_key,
    load_addon_options,
    load_secret_files,
    mask_value,
    redact,
    strip_masked,
)
from aeoz.config.readiness import ConfigReadiness, config_readiness
from aeoz.core.cache import CacheFileStore, cache_clear, cache_load, cache_save
from aeoz.core.coreabc import (
    config_initialized,
    get_config,
    get_database,
    get_ems,
    get_measurement,
    get_prediction,
    get_resource_registry,
    singletons_init,
)
from aeoz.core.dataabc import DataImportMixin
from aeoz.core.emplan import EnergyManagementPlan, ResourceStatus
from aeoz.core.ems import PredictionUpdateError, ems_manage_energy
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.core.emsrunlog import (
    NO_RUN_LOG_TITLE,
    RunLog,
    RunLogSummary,
    list_run_logs,
    load_run_log,
)
from aeoz.core.logging import (
    effective_console_level,
    logging_track_config,
    logging_until_configured,
    read_file_log,
    uvicorn_log_config,
)
from aeoz.core.pydantic import (
    BaseModel,
    Field,
    PydanticBaseModel,
    PydanticDateTimeData,
    PydanticDateTimeDataFrame,
    PydanticDateTimeSeries,
    PydanticSerializationError,
    SecretStr,
    TypeAdapter,
    ValidationError,
    naive_input_timezone,
)
from aeoz.core.types import (
    BoundaryMode,
    FillMethod,
    ResampleMethod,
)
from aeoz.core.version import __version__
from aeoz.devices.devices import ResourceKey
from aeoz.measurement.energy import hourly_energy_to_meter_readings
from aeoz.optimization.optimization import (
    OptimizationAlgorithm,
    OptimizationSolution,
)
from aeoz.optimization.optimizer import OptimizerRun, RunTrigger
from aeoz.optimization.optimizerregistry import get_optimizer, optimizer_names
from aeoz.prediction.elecfeeabc import ElecFeeProvider
from aeoz.prediction.elecfeefixed import ElecFeeFixed
from aeoz.prediction.elecpriceabc import ElecPriceProvider
from aeoz.prediction.predictionabc import PredictionProvider
from aeoz.server.cli import cli_parse_args
from aeoz.server.containerhealthcheck import publish_port
from aeoz.server.mdns import MdnsAnnouncement
from aeoz.server.pathprefix import PathPrefixMiddleware
from aeoz.server.requestaddress import RequestAddressMiddleware
from aeoz.server.retentionmanager import RetentionManager
from aeoz.server.server import (
    fix_data_directories_permissions,
    get_default_host,
    get_host_ip,
    switch_user,
    wait_for_port_free,
)
from aeoz.server.trustedhosts import FrameAncestorsMiddleware, TrustedHostMiddleware
from aeoz.utils.datetimeutil import (
    DateTime,
    Duration,
    to_datetime,
    to_duration,
)

# ----------------------
# EOS REST Server
# ----------------------


# Longest waits of a stop, one after the other. Together with the stop of AEOZdash
# (AEOZDASH_STOP_TIMEOUT) they stay below the 60 s that docker-compose.yaml and config.yaml grant.
GRACEFUL_SHUTDOWN_SECONDS = 30  # Running requests
JOBS_SHUTDOWN_SECONDS = 10  # Background jobs
SAVE_TIMEOUT_SECONDS = 5  # Save of the measurements, then again of the predictions


def _database_configured() -> bool:
    """Return whether the AEOZ application has a database that a backup could damage."""
    return get_config().database.provider not in (None, "NoDB")


async def save_eos_state() -> None:
    """Attempt to save the AEOZ application state before shutdown or restart.

    Includes configuration changes the periodic autosave has not saved yet. A part that fails or
    takes too long is logged and does not prevent the others. The measurements come before the
    predictions: the AEOZ application cannot get them again.
    """
    if get_database().resume_writes() and _database_configured():
        logger.warning(
            "The AEOZ application stopped during a backup and is saving its data now. The database in the backup can be "
            "damaged: create a new backup."
        )
    try:
        autosave_config()
    except Exception:
        # The remaining state must be saved nevertheless.
        logger.exception("Cannot save the configuration")
    for name, save in (("measurements", save_measurements), ("predictions", save_predictions)):
        task = asyncio.create_task(save())
        # Not wait_for(): it would wait for the end of a cancelled save, and the save of the
        # measurement file ends only when its thread has written.
        done, _ = await asyncio.wait({task}, timeout=SAVE_TIMEOUT_SECONDS)
        if not done:
            task.cancel()
            logger.error(
                f"The save of the {name} did not end within {SAVE_TIMEOUT_SECONDS} s, "
                "the AEOZ application goes on without waiting for it"
            )
            continue
        try:
            await task
        except Exception:
            logger.exception(f"Could not save the {name} before shutdown or restart")
    try:
        cache_save()  # keep last
    except Exception:
        logger.exception("Could not save the cache before shutdown or restart")


async def load_eos_state() -> None:
    """Load the AEOZ application state."""
    cache_load()  # keep first
    await get_measurement().load()
    await get_prediction().load()


def terminate_eos() -> None:
    """Gracefully shut down the AEOZ application process.

    Raises the stop signal in this process, so the handler of Uvicorn starts its normal
    shutdown. On Windows that is ``SIGINT``: a ``CTRL_C_EVENT`` sent with ``os.kill`` to
    the own process id is not delivered, because Windows only sends it to a whole console.
    """
    pid = psutil.Process().pid
    if os.name == "nt":
        signal.raise_signal(signal.SIGINT)
    else:
        global _restart_environment
        environment = _restart_environment
        os.kill(pid, signal.SIGTERM)  # type: ignore[attr-defined,unused-ignore]
        # Only a signal from outside cancels the restart, see cancel_restart_on_stop().
        _restart_environment = environment

    logger.info(f"🚀 AEOZ application terminated, PID {pid}")


async def flush_eos_database() -> None:
    """Write pending changes of the active database to disk."""
    database = get_database()
    if database.is_open:
        await database.flush()


async def save_measurements() -> None:
    """Save the measurements, then flush the active database."""
    await get_measurement().save()
    await flush_eos_database()


async def save_predictions() -> None:
    """Save the predictions, then flush the active database.

    An update locks the predictions until all providers have downloaded their data. That can take
    minutes, and this function waits for it.
    """
    try:
        await get_prediction().save()
    finally:  # If a provider fails, the others are saved.
        await flush_eos_database()


async def compact_eos_database() -> None:
    """Compact the EOS databases."""
    await get_prediction().db_compact()
    await get_measurement().db_compact()
    await get_prediction().db_vacuum()
    await get_measurement().db_vacuum()


def autosave_config() -> None:
    """Save config in automatic mode."""
    config = get_config()
    if config:
        config.autosave()


async def server_shutdown_task() -> None:
    """One-shot task for shutting down the AEOZ application.

    This coroutine performs the following actions:
    1. Attempts to save the AEOZ application state and logs storage failures before continuing.
    2. Waits for 5 seconds to allow the AEOZ application to complete any ongoing tasks.
    3. Stops the AEOZdash subprocess that the AEOZ application started.
    4. Gracefully shuts down the current process by sending the appropriate signal.

    On Windows the process raises SIGINT in itself; on other operating systems it sends
    itself SIGTERM.

    Finally, logs a message indicating that the AEOZ application has been terminated.

    The task then returns: Uvicorn ends the process on the signal. Raising ``SystemExit`` here
    would leave an exception in the task, logged as "Task exception was never retrieved".
    """
    try:
        await save_eos_state()

        # Give the AEOZ application time to finish some work
        await asyncio.sleep(5)

        await stop_aeozdash()
    finally:
        terminate_eos()


# The event loop holds tasks only weakly. The admin endpoints keep their shutdown task here
# until it ends, so it is not garbage collected while it waits.
background_shutdown_tasks: set[asyncio.Task[None]] = set()


# Set to restart the AEOZ application in the same process at the end of the shutdown, see
# restart_in_place().
_restart_environment: Optional[dict[str, str]] = None


def restart_in_place() -> None:
    """Replace this process by a new one if a restart of the main process was requested.

    The AEOZ application is the first process of its container (PID 1). A container ends with this
    process and takes every other process with it, so a new process beside it could not take over.
    """
    if _restart_environment is None:
        return
    logger.info("🚀 The AEOZ application restarts in the same process")
    logger.complete()  # The new program does not write what is still in the queue
    os.execve(sys.executable, [sys.executable] + sys.argv, _restart_environment)  # noqa: S606


def cancel_restart_on_stop() -> None:
    """Let a stop signal after the request of a restart in place stop the AEOZ application.

    The signal still reaches the handler of Uvicorn.
    """
    for stop_signal in (signal.SIGINT, signal.SIGTERM):
        uvicorn_handler = signal.getsignal(stop_signal)
        if not callable(uvicorn_handler):
            continue

        def stop(
            signum: int, frame: Optional[FrameType], handler: Callable[..., Any] = uvicorn_handler
        ) -> None:
            global _restart_environment
            _restart_environment = None
            handler(signum, frame)

        signal.signal(stop_signal, stop)


def end_main_process_on_stop() -> None:
    """End the main process of a container (PID 1) when Uvicorn has shut down after a SIGTERM.

    Uvicorn then restores the former handler and raises the signal again to end the process. Linux
    ignores a signal without a handler for PID 1. The process would wait for its worker threads,
    e.g. for a slow download, until the container is killed. The state is already saved at this
    point.
    """
    if os.getpid() != 1:
        return

    def end(signum: int, frame: Optional[FrameType]) -> None:
        logger.complete()  # Write what is still in the queue
        os._exit(0)

    signal.signal(signal.SIGTERM, end)


def start_server_shutdown() -> None:
    """Start the shutdown of this process in the background and keep the task."""
    task = asyncio.create_task(server_shutdown_task())
    background_shutdown_tasks.add(task)
    task.add_done_callback(background_shutdown_tasks.discard)


def config_eos_ready() -> bool:
    """Check whether the EOS configuration system is ready.

    This function can be used as an activation condition for the
    RetentionManager to delay the start of its tick loop until the
    configuration system is available.

    Returns:
        bool: ``True`` if the configuration system is ready (``get_config``
            is not ``None``), ``False`` otherwise.
    """
    return get_config() is not None


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Lifespan manager for the app."""
    # On startup
    if not config_initialized():
        # The worker process of uvicorn's auto-reload (server.reload) imports the
        # app afresh; run_eos() did not run in this process.
        _startup_config()
    # Create the singletons that do not exist yet; a no-op after run_eos().
    singletons_init()

    # Restart a reconfigured device controller right after the change of its configuration,
    # not only at the next energy management run.
    ControlAdapter().track_config_changes(asyncio.get_running_loop())

    await load_eos_state()

    # Prepare the Manager and all task that are handled by the manager
    manager = RetentionManager(
        config_getter=get_config().get_nested_value,
        shutdown_timeout=JOBS_SHUTDOWN_SECONDS,
    )
    manager.register(
        name="supervise_aeozdash",
        func=supervise_aeozdash,
        interval_attr="server/aeoz/aeozdash_supervise_interval_sec",
        fallback_interval=5.0,
    )
    manager.register(
        name="autosave_config",
        func=autosave_config,
        interval_attr="general/config_save_interval_sec",
    )
    manager.register("cache_clear", cache_clear, interval_attr="cache/cleanup_interval")
    # Two jobs: the manager does not start a job again that still waits for a prediction update.
    manager.register(
        "save_measurements", save_measurements, interval_attr="database/autosave_interval_sec"
    )
    manager.register(
        "save_predictions", save_predictions, interval_attr="database/autosave_interval_sec"
    )
    manager.register(
        "compact_eos_database",
        compact_eos_database,
        interval_attr="database/compaction_interval_sec",
    )
    manager.register(
        "manage_energy",
        ems_manage_energy,
        interval_attr="ems/interval",
        startup_delay_attr="ems/startup_delay",
    )

    # Start the manager an by this all repeated tasks of the EOS
    retention_manager_task = asyncio.create_task(manager.run(activation_condition=config_eos_ready))

    # Announce the AEOZ application on the network in the background, if switched on; a failure
    # only logs a warning.
    server = get_config().server
    mdns_announcement = MdnsAnnouncement(
        name="AEOZ application",
        host=str(server.aeoz.host),
        port=server.aeoz.port,
        enabled=server.aeoz.mdns_enabled,
        mdns_host=server.aeoz.mdns_host,
        dashboard_key="aeozdash_port",
        dashboard_port=server.aeozdash.port if server.aeoz.startup_aeozdash else None,
        data_folder=get_config().general.data_folder_path,
    )
    mdns_announcement.start()

    # Handover to application
    yield

    # waits for any in-flight job to finish cleanly
    retention_manager_task.cancel()
    # Withdraw the announcement meanwhile, so clients no longer find an application that is
    # stopping. It takes at most 2 s and never raises, so it does not delay the state save below.
    await asyncio.gather(mdns_announcement.stop(), retention_manager_task, return_exceptions=True)

    # On shutdown
    try:
        # A discovery job stops at its next request; it is not resumed after a restart.
        await asyncio.to_thread(ControlAdapter.discovery_jobs.shutdown)
        await save_eos_state()
        await device_control_clear()
    finally:
        # Every stop ends here, also the one of the admin endpoints (after server_shutdown_task()).
        await stop_aeozdash()
    restart_in_place()


app = FastAPI(
    title="AEOZ",
    description="""AEOZ provides an Energy Optimization System (EOS). The EOS is a comprehensive solution for simulating and optimizing an energy system based on renewable energy sources. With a focus on photovoltaic (PV) systems, battery storage (batteries), load management (consumer requirements), heat pumps, electric vehicles, and consideration of electricity price data, this system enables forecasting and optimization of energy flow and costs over a specified period.

## Currency Information

All monetary values in this API are expressed in the locally configured currency of the EOS installation. The system is designed to work with any currency (e.g., EUR, SEK, CHF, USD, GBP, etc.). Each installation uses a single, consistent currency throughout all endpoints and responses.

Values are given in whole currency units, not in hundredth subunits: a value of `0.0003` in an installation configured for Euro means 0.0003 EUR/Wh (i.e. 0.30 EUR/kWh), never cents. The same applies to all totals (e.g. `total_costs` of `1.5` = 1.50 EUR).

Field names containing cost, price, revenue, tariff, or similar monetary terms (e.g., `total_costs`, `electricity_price_per_wh`, `revenue_per_hour`) represent amounts in the configured currency, without explicit currency designation in the field name to maintain currency-neutrality.

## Deprecated Field Names

The genetic optimization API fields were renamed from German to English. For backward compatibility the old German field names (e.g. `gesamtlast`, `pv_prognose_wh`, `Gesamtbilanz_Euro`) are still accepted on input and are emitted in responses alongside the English names, marked as deprecated in the schema. They will be removed in a future release — new clients should use the English field names only.
""",
    summary="Comprehensive solution for simulating and optimizing an energy system based on renewable energy sources",
    version=f"v{__version__}",
    license_info={
        "name": "Apache 2.0",
        "url": "https://www.apache.org/licenses/LICENSE-2.0.html",
    },
    lifespan=lifespan,
)
# ----------------------
# Application generic exception handling
# ----------------------

app.include_router(homeassistant_router)
app.include_router(measurement_router)
app.include_router(presence_router)
app.include_router(profile_router)
app.include_router(pvlib_router)
app.include_router(pvadaptive_router)
app.include_router(location_router)


def _optimizer_last_run(name: str) -> Optional[OptimizerRun[Any, Any]]:
    """The latest run of the optimizer ``name``; fills its ``last_run`` placeholder."""
    return get_ems().optimizer_run(name)


def _optimizer_run_trigger(name: str) -> RunTrigger:
    """Starts a run of the optimizer ``name``; fills its ``run`` placeholder."""
    return functools.partial(
        get_ems().run,
        mode=EnergyManagementMode.OPTIMIZATION,
        algorithm=OptimizationAlgorithm(name),
    )


# Optimizers contribute their own endpoints (ADR 0005, 0011). They are included before the
# server's routes, so an optimizer's specific path takes precedence over a generic one.
for _name in optimizer_names():
    _optimizer = get_optimizer(_name)
    _api = None if _optimizer is None else _optimizer.api()
    if _api is not None:
        app.include_router(_api.router)
        app.dependency_overrides[_api.last_run] = functools.partial(_optimizer_last_run, _name)
        app.dependency_overrides[_api.run] = functools.partial(_optimizer_run_trigger, _name)

register_problem_handlers(app)


async def _refuse_other_address(request: Request) -> Response:
    """Return a problem response for a browser write from another address."""
    return await eos_problem_handler(
        request,
        EOSProblem(
            status=403,
            title="Request from another address refused",
            detail=(
                "The browser sent this request from another address than the AEOZ application. "
                "Behind a reverse proxy, pass on the host or set 'server.aeoz.public_url'."
            ),
        ),
    )


async def _refuse_unknown_host(request: Request) -> Response:
    """Return a problem response for a request to an untrusted host name."""
    return await eos_problem_handler(
        request,
        EOSProblem(
            status=403,
            title="Unknown host name refused",
            detail=(
                "The AEOZ application does not know this host name. Add it to "
                "'server.trusted_hosts', or use the IP address."
            ),
        ),
    )


# The last middleware added receives the request first.
app.add_middleware(
    RequestAddressMiddleware,
    public_url=lambda: get_config().server.aeoz.public_url,
    refuse=_refuse_other_address,
)
app.add_middleware(
    TrustedHostMiddleware, settings=lambda: get_config().server, refuse=_refuse_unknown_host
)
app.add_middleware(PathPrefixMiddleware)
app.add_middleware(FrameAncestorsMiddleware, settings=lambda: get_config().server)


# ----------------------
# Application API
# ----------------------


def _location_timezone() -> str:
    """Return the time zone of the location, UTC if it has none, never the one of the host."""
    return get_config().general.timezone or "UTC"


def _location_datetime(value: str) -> DateTime:
    """Return the date time of a request. Without an offset it is a local time of the location."""
    return to_datetime(value, in_timezone=_location_timezone())


async def _naive_times_of_location() -> None:
    """Let the body of a request give local times of the location, not of the host.

    An asynchronous dependency runs before the body is validated, in the context of the request.
    """
    naive_input_timezone.set(_location_timezone())


class SeriesProcessing(str, Enum):
    RAW = "raw"
    RESAMPLED = "resampled"


app.include_router(control_router)


@app.post("/v1/admin/cache/clear", tags=["admin"])
def fastapi_admin_cache_clear_post() -> dict:
    """Clear the cache.

    Deletes all cache files.

    Returns:
        data (dict): The management data after cleanup.
    """
    try:
        cache_clear(clear_all=True)
        data = CacheFileStore().current_store()
    except Exception as e:
        raise EOSProblem(status=500, title="Error on cache clear", detail=str(e), cause=e) from e
    return data


@app.post("/v1/admin/cache/clear-expired", tags=["admin"])
def fastapi_admin_cache_clear_expired_post() -> dict:
    """Clear the cache from expired data.

    Deletes expired cache files.

    Returns:
        data (dict): The management data after cleanup.
    """
    try:
        cache_clear(clear_all=False)
        data = CacheFileStore().current_store()
    except Exception as e:
        raise EOSProblem(
            status=500, title="Error on cache clear expired", detail=str(e), cause=e
        ) from e
    return data


@app.post("/v1/admin/cache/save", tags=["admin"])
def fastapi_admin_cache_save_post() -> dict:
    """Save the current cache management data.

    Returns:
        data (dict): The management data that was saved.
    """
    try:
        data = cache_save()
    except Exception as e:
        raise EOSProblem(status=500, title="Error on cache save", detail=str(e), cause=e) from e
    return data


@app.post("/v1/admin/cache/load", tags=["admin"])
def fastapi_admin_cache_load_post() -> dict:
    """Load cache management data.

    Returns:
        data (dict): The management data that was loaded.
    """
    try:
        data = cache_load()
    except Exception as e:
        raise EOSProblem(status=500, title="Error on cache load", detail=str(e), cause=e) from e
    return data


@app.get("/v1/admin/cache", tags=["admin"])
def fastapi_admin_cache_get() -> dict:
    """Current cache management data.

    Returns:
        data (dict): The management data.
    """
    try:
        data = CacheFileStore().current_store()
    except Exception as e:
        raise EOSProblem(
            status=500, title="Error on cache data retrieval", detail=str(e), cause=e
        ) from e
    return data


@app.get("/v1/admin/database/stats", tags=["admin"])
async def fastapi_admin_database_stats_get() -> dict:
    """Get statistics from database.

    Returns:
        data (dict): The database statistics
    """
    data = {}
    try:
        # Get the stats
        data[get_measurement().db_namespace()] = await get_measurement().db_get_stats()
        data[get_prediction().__class__.__name__] = await get_prediction().db_get_stats()
    except Exception as e:
        raise EOSProblem(
            status=500, title="Error on database statistic retrieval", detail=str(e), cause=e
        ) from e
    return data


@app.post("/v1/admin/database/pause", tags=["admin"])
async def fastapi_admin_database_pause_post() -> dict:
    """Pause the writes to the database, so that its files can be copied for a backup.

    The AEOZ application goes on planning and answering. It keeps changes in memory and saves them after the end of
    the pause: `POST /v1/admin/database/resume`, or by itself after one hour.

    Returns:
        data (dict): `paused` is true. All running writes have ended.
    """
    try:
        await get_database().pause_writes()
    except TimeoutError as e:
        raise EOSProblem(status=503, title="Error on database pause", detail=str(e), cause=e) from e
    return {"paused": True}


@app.post("/v1/admin/database/resume", tags=["admin"])
async def fastapi_admin_database_resume_post() -> dict:
    """End the pause of the writes to the database.

    Returns:
        data (dict): `paused` is false. `resumed` is false if there was no pause, e.g. because it
            ended after one hour. A backup that ran at that time can contain a damaged database.
    """
    resumed = get_database().resume_writes()
    if not resumed and _database_configured():
        # The Supervisor drops the output of the command that calls this: only the log shows it.
        logger.warning(
            "The end of a backup was reported, but the database writes were not paused, e.g. because "
            "The AEOZ application started during the backup. The database in the backup can be damaged: create a new "
            "backup."
        )
    return {"paused": False, "resumed": resumed}


def raise_if_database_paused() -> None:
    """Refuse a request to write to the database during a backup.

    Raises:
        EOSProblem: If writes are paused.
    """
    if get_database().writes_paused:
        raise EOSProblem(
            status=409,
            title="Database writes are paused",
            detail="A backup is running. The AEOZ application saves pending changes after it.",
        )


@app.post("/v1/admin/database/save", tags=["admin"])
async def fastapi_admin_database_save_post() -> dict:
    """Save in memory data to database.

    Returns:
        data (dict): The database stats after saving the records.
    """
    raise_if_database_paused()
    data = {}
    try:
        if not await get_measurement().save():
            raise RuntimeError("The measurements could not be saved, see the log.")
        await get_prediction().save()
        # Get the stats
        data[get_measurement().db_namespace()] = await get_measurement().db_get_stats()
        data[get_prediction().__class__.__name__] = await get_prediction().db_get_stats()
    except Exception as e:
        raise EOSProblem(status=500, title="Error on database save", detail=str(e), cause=e) from e
    return data


@app.post("/v1/admin/database/vacuum", tags=["admin"])
async def fastapi_admin_database_vacuum_post() -> dict:
    """Remove old records from database.

    Returns:
        data (dict): The database stats after removal of old records.
    """
    raise_if_database_paused()
    data = {}
    try:
        await get_measurement().db_vacuum()
        await get_prediction().db_vacuum()
        # Get the stats
        measuremet_stats = await get_measurement().db_get_stats()
        data[get_measurement().db_namespace()] = measuremet_stats
        prediction_stats = await get_prediction().db_get_stats()
        data[get_prediction().__class__.__name__] = prediction_stats
    except Exception as e:
        raise EOSProblem(
            status=500, title="Error on database vacuum", detail=str(e), cause=e
        ) from e
    return data


@app.post("/v1/admin/server/restart", tags=["admin"])
async def fastapi_admin_server_restart_post() -> dict:
    """Restart the server.

    Restart the AEOZ application properly by starting a new instance before exiting the old one. As
    the main process of a container (PID 1) it restarts in the same process instead, so the
    container goes on.

    A container with an init process (`docker run --init`, `init: true` in Compose) ends at a
    restart: there the AEOZ application is not the main process. It needs a restart policy to start
    again.
    """
    global _restart_environment

    # Force a new process group to make the new process easily distinguishable from the current one
    # Set environment before any subprocess run, to keep custom config dir
    env = os.environ.copy()
    env["AEOZ_DIR"] = str(get_config().general.data_folder_path)
    env["AEOZ_CONFIG_DIR"] = str(get_config().general.config_folder_path)

    is_main_process = os.getpid() == 1
    if is_main_process:
        # Before the save, so a stop during the save cancels the restart, too.
        _restart_environment = env
        cancel_restart_on_stop()

    await save_eos_state()

    # Start a new AEOZ application (Uvicorn) process
    logger.info("🔄 Restarting the AEOZ application...")

    if is_main_process:
        start_server_shutdown()
        return {
            "message": "Restarting the AEOZ application...",
            "pid": 1,
        }

    if os.name == "nt":
        # Windows
        DETACHED_PROCESS = 0x00000008
        # getattr avoids mypy warning on Linux
        CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)

        new_process = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
            ]
            + sys.argv,
            env=env,
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
            # stdin, stdout, stderr are inherited by default
        )
    else:
        # Unix/Linux/macOS
        new_process = subprocess.Popen(  # noqa: S603
            [
                sys.executable,
            ]
            + sys.argv,
            env=env,
            start_new_session=True,
            close_fds=True,
            # stdin, stdout, stderr are inherited by default
        )
    logger.info(f"🚀 AEOZ application restarted, PID {new_process.pid}")

    # Gracefully shut down this process.
    start_server_shutdown()

    # Will be executed because shutdown is delegated to async coroutine
    return {
        "message": "Restarting the AEOZ application...",
        "pid": new_process.pid,
    }


@app.post("/v1/admin/server/shutdown", tags=["admin"])
async def fastapi_admin_server_shutdown_post() -> dict:
    """Shutdown the server."""
    global _restart_environment

    logger.info("🔄 Stopping the AEOZ application...")
    _restart_environment = None  # The stop replaces a restart that is not finished

    # Gracefully shut down this process.
    start_server_shutdown()

    # Will be executed because shutdown is delegated to async coroutine
    return {
        "message": "Stopping the AEOZ application...",
        "pid": psutil.Process().pid,
    }


# Start of this server process. A client that pushes data to EOS (forecasts,
# configuration) has to notice a restart and push again. The pid cannot tell:
# in a container the server is always pid 1.
SERVER_STARTED_AT = to_datetime(as_string=True)


@app.get("/v1/health", tags=["health"])
def fastapi_health_get():  # type: ignore
    """Health check endpoint to verify that the AEOZ application is alive."""
    last_run_datetime = get_ems().last_run_datetime
    return JSONResponse(
        {
            "status": "alive",
            "pid": psutil.Process().pid,
            "started_at": SERVER_STARTED_AT,
            "version": __version__,
            "energy-management": {
                "start_datetime": to_datetime(get_ems().start_datetime, as_string=True),
                "last_run_datetime": (
                    to_datetime(last_run_datetime, as_string=True)
                    if last_run_datetime is not None
                    else None
                ),
            },
        }
    )


def _series_response(series: pd.Series) -> Response:
    """Render a time series as the JSON answer of an endpoint.

    The answer is the one FastAPI builds from a `PydanticDateTimeSeries`. FastAPI would validate the
    model again before, which converts every timestamp once more. The endpoints declare the model
    as ``response_model`` for the API schema.

    Args:
        series: The time series with datetime index.

    Returns:
        The JSON answer.

    Raises:
        RuntimeError: If a value cannot be written as JSON.
    """
    model = PydanticDateTimeSeries.from_series(series)
    try:
        content = TypeAdapter(PydanticDateTimeSeries).dump_json(model)
    except PydanticSerializationError as e:
        # A ValueError, which the endpoints would report as an error of the request.
        raise RuntimeError("Cannot write the time series as JSON") from e
    return Response(content=content, media_type="application/json")


def _config_response() -> JSONResponse:
    """Current configuration with all secrets masked."""
    return JSONResponse(redact(jsonable_encoder(get_config())))


def _config_value_response(path: str, value: Any) -> JSONResponse:
    """Value of a configuration path with all secrets masked, and its entity tag."""
    # One encoding for the answer and its tag: a change meanwhile can not mix them up.
    encoded = jsonable_encoder(value)
    key = path.strip("/").rsplit("/", 1)[-1]
    if is_secret_key(key) and not isinstance(encoded, (dict, list)):
        response = JSONResponse(mask_value(key, encoded))
    else:
        response = JSONResponse(redact(encoded))
    response.headers["ETag"] = _config_value_etag(path, encoded)
    return response


# The configuration rejects a value that a client sent with one of these exceptions.
# Any other exception means that EOS failed.
REJECTED_SETTING_ERRORS = (
    KeyError,
    IndexError,
    ValueError,
    TypeError,
    AttributeError,
    OverflowError,  # An infinite number for an integer
)


# Key of the entity tags of configuration values: a tag tells nothing about a secret in the
# value, and it is valid only while this AEOZ application runs.
_ETAG_KEY = os.urandom(32)


def _config_value_etag(path: str, encoded: Any) -> str:
    """Entity tag of an encoded configuration value: it changes whenever the value does.

    The value is the unmasked one, so a changed secret changes the tag, too. The path is part of
    the tag: the same value at two paths has two tags, so comparing the tags of a guess and of a
    masked secret tells nothing.

    Args:
        path (str): The nested path to the configuration value.
        encoded (Any): The value, encoded by ``jsonable_encoder``.

    Returns:
        str: The quoted entity tag.
    """
    text = json.dumps(encoded, sort_keys=True, separators=(",", ":"), default=str)
    tagged = path.strip("/") + "\0" + text
    return '"' + hmac.new(_ETAG_KEY, tagged.encode(), hashlib.sha256).hexdigest() + '"'


def _check_config_precondition(path: str, if_match: str) -> None:
    """Refuse a change of a configuration value that was changed since the client read it.

    Args:
        path (str): The nested path to the configuration value.
        if_match (str): The ``If-Match`` header: entity tags from ``GET /v1/config/{path}``,
            or ``*`` for any current value.

    Raises:
        EOSProblem: 412 if the value is not the one the client read.
    """
    tags = {tag.strip() for tag in if_match.split(",")}
    try:
        current = _config_value_etag(path, jsonable_encoder(get_config().get_nested_value(path)))
    except (KeyError, IndexError, ValueError, AttributeError):
        current = None  # No value there any more: it is not the one read
    if current is None or not ({current, "*"} & tags):
        raise EOSProblem(
            status=412,
            title="Configuration changed meanwhile",
            detail=f"{path} was changed after it was read; read it again and repeat the change.",
        )


def _config_path_detail(path: str, message: str) -> str:
    """Name the configuration path first in the detail of an error about it.

    An empty path gives the message alone.
    """
    return f"{path}: {message}" if path else message


def _config_update_error(exc: Exception, path: str = "") -> EOSProblem:
    """Report a rejected change of the configuration, see ``validation_detail`` for the text."""
    validation = exc if isinstance(exc, ValidationError) else exc.__cause__
    if isinstance(validation, ValidationError):
        detail = validation_detail(validation.errors(include_input=False, include_context=False))
    else:
        detail = str(exc)
    return EOSProblem(
        status=400,
        title="Error on update of configuration",
        detail=_config_path_detail(path, detail),
    )


@app.post("/v1/config/reset", tags=["config"], response_model=ConfigEOS)
def fastapi_config_reset_post() -> JSONResponse:
    """Reset the configuration to the EOS configuration file.

    If the file holds an invalid value, the answer is 400 and the configuration stays as it is.

    Returns:
        configuration (ConfigEOS): The current configuration after update.
    """
    try:
        get_config().reset_settings()
    except REJECTED_SETTING_ERRORS as e:
        raise _config_update_error(e) from e
    return _config_response()


@app.get("/v1/config/backup", tags=["config"])
def fastapi_config_backup_get() -> dict[str, dict[str, Any]]:
    """Get the EOS configuration backup identifiers and backup metadata.

    Returns:
        dict[str, dict[str, Any]]: Mapping of backup identifiers to metadata.
    """
    return get_config().list_backups()


@app.put("/v1/config/revert", tags=["config"], response_model=ConfigEOS)
def fastapi_config_revert_put(
    backup_id: str = Query(..., description="EOS configuration backup ID."),
) -> JSONResponse:
    """Revert the configuration to a EOS configuration backup.

    The answer is 404 for an unknown backup, and 400 if the backup holds an invalid value.

    Returns:
        configuration (ConfigEOS): The current configuration after revert.
    """
    try:
        get_config().revert_settings(backup_id)
    except FileNotFoundError as e:
        raise EOSProblem(status=404, title="Configuration backup not found", detail=str(e)) from e
    except REJECTED_SETTING_ERRORS as e:
        raise _config_update_error(e) from e
    return _config_response()


@app.put("/v1/config/file", tags=["config"], response_model=ConfigEOS)
def fastapi_config_file_put() -> JSONResponse:
    """Save the current configuration to the EOS configuration file.

    Returns:
        configuration (ConfigEOS): The current configuration that was saved.
    """
    get_config().to_config_file()
    return _config_response()


class ConfigEncryptRequest(BaseModel):
    """Password for an encrypted configuration backup."""

    password: SecretStr = Field(min_length=PASSWORD_MIN_LENGTH)


def _config_export_response(with_secrets: bool, password: Optional[str] = None) -> Response:
    """Build a downloadable config backup, masking or encrypting secrets as requested."""
    if with_secrets and not export_secrets_enabled():
        detail = (
            "Full configuration backups are disabled. Set "
            f"{EXPORT_SECRETS_ENV}=true in the AEOZ application environment to enable them."
        )
        raise EOSProblem(status=403, title="Export of secrets switched off", detail=detail)
    config = get_config()
    content = config.to_config_json()
    if not with_secrets:
        content = json.dumps(
            redact(json.loads(content), shared=True), indent=4, sort_keys=True, ensure_ascii=False
        )
    kind = "with-passwords_" if with_secrets else ""
    if password is not None:
        content = encrypt_config(content, password)
        kind = "encrypted_"
    timestamp = to_datetime(in_timezone="UTC", as_string="YYYYMMDDHHmmss")
    filename = f"aeoz_config_{kind}{timestamp}.json"
    return Response(
        content,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/v1/config/export", tags=["config"], response_class=Response)
def fastapi_config_export_get() -> Response:
    """Download a shareable configuration with secrets and sensitive URL parts masked."""
    return _config_export_response(with_secrets=False)


@app.get("/v1/config/export/secrets", tags=["config"], response_class=Response)
def fastapi_config_export_secrets_get() -> Response:
    """Download a full configuration backup when AEOZ_CONFIG_EXPORT_SECRETS is enabled."""
    return _config_export_response(with_secrets=True)


@app.post("/v1/config/export/secrets", tags=["config"], response_class=Response)
def fastapi_config_export_secrets_post(request: ConfigEncryptRequest) -> Response:
    """Download a full configuration backup encrypted with the submitted password."""
    return _config_export_response(with_secrets=True, password=request.password.get_secret_value())


@app.put("/v1/config/restore", tags=["config"])
def fastapi_config_restore_put(data: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Replace the configuration from a backup, keeping a backup of the current settings."""
    try:
        if is_encrypted(data):
            data = decrypt_config(data, str(data.get("password") or ""))
        return get_config().restore_settings(data)._asdict()
    except RecursionError as exc:
        raise _config_update_error(ValueError("The data is nested too deeply.")) from exc
    except REJECTED_SETTING_ERRORS as exc:
        raise _config_update_error(exc) from exc


@app.get("/v1/config", tags=["config"], response_model=ConfigEOS)
def fastapi_config_get() -> JSONResponse:
    """Get the current configuration with credentials masked as ``***``.

    Returns:
        configuration (ConfigEOS): The current configuration.
    """
    return _config_response()


@app.put("/v1/config", tags=["config"], response_model=ConfigEOS)
def fastapi_config_put(settings: SettingsEOS) -> JSONResponse:
    """Update the current config with the provided settings.

    Note that for any setting value that is None or unset, the configuration will fall back to
    values from other sources such as environment variables, the EOS configuration file, or default
    values. Writing back a masked credential preserves its current value and source.

    Args:
        settings (SettingsEOS): The settings to write into the current settings.

    Returns:
        configuration (ConfigEOS): The current configuration after the write.
    """
    try:
        update = settings.model_dump(
            exclude_none=True, exclude_unset=True, exclude_computed_fields=True
        )
        # Keep full and nested config writes serialized with module mutations, and
        # validate plane selections before replacing the configured plane list.
        with configuration_change():
            pvforecast_update = update.get("pvforecast")
            if isinstance(pvforecast_update, dict) and isinstance(
                pvforecast_update.get("planes"), list
            ):
                validate_pv_module_configuration("pvforecast/planes", pvforecast_update["planes"])
            get_config().merge_settings_from_dict(strip_masked(update))
    except REJECTED_SETTING_ERRORS as e:
        raise _config_update_error(e) from e
    return _config_response()


@app.put(
    "/v1/config/{path:path}",
    tags=["config"],
    response_model=ConfigEOS,
    responses={
        412: {
            "description": "The value was changed since it was read: nothing was changed.",
            "content": {"application/problem+json": {}},
        }
    },
)
def fastapi_config_put_key(
    path: str = FastapiPath(
        ..., description="The nested path to the configuration key (e.g., general/latitude)."
    ),
    value: Optional[Any] = Body(
        None, description="The value to assign to the specified configuration path (can be None)."
    ),
    if_match: Optional[str] = Header(
        None,
        description="ETag of GET /v1/config/{path}: 412 if the value changed since.",
    ),
) -> JSONResponse:
    """Update a nested key or index in the config model.

    Args:
        path (str): The nested path to the key (e.g., "general/latitude" or "optimize/nested_list/0").
        value (Any): The new value to assign to the key or index at path.
        if_match (Optional[str]): Entity tag of the value as read, see ``GET /v1/config/{path}``.

    Returns:
        configuration (ConfigEOS): The current configuration after the update.
    """
    # Check and change as one: no other request changes the value in between.
    with configuration_change():
        if if_match is not None:
            _check_config_precondition(path, if_match)
        validate_pv_module_configuration(path, value)
        _config_put_key(path, value)
    return _config_response()


def _config_put_key(path: str, value: Any) -> None:
    """Set a nested configuration value, keeping masked secrets.

    Args:
        path (str): The nested path to the key.
        value (Any): The new value.

    Raises:
        EOSProblem: 400 if the value is not valid.
    """
    try:
        config = get_config()
        keys = path.strip("/").split("/")
        if is_secret_key(keys[-1]) and is_masked(keys[-1], value):
            # The masked value keeps the stored secret; only check that the path exists.
            config.get_nested_value(path)
        elif isinstance(value, dict) and (update := strip_masked(value)) != value:
            # Merge only the submitted changes so the masked values keep their original sources.
            for key in reversed(keys):
                update = {key: update}
            config.merge_settings_from_dict(update)
        else:
            config.set_nested_value(path, value)
    except REJECTED_SETTING_ERRORS as e:
        raise _config_update_error(e, path) from e


@app.get("/v1/config/readiness", tags=["config"], response_model=ConfigReadiness)
def fastapi_config_readiness_get() -> ConfigReadiness:
    """Report what EOS still needs before it can predict and optimize.

    The setup wizard of AEOZdash shows the same result. Each area (location, horizon, pv,
    weather, prices, load, devices, control, measurements, homeassistant) lists what is still to do,
    one sentence each; an empty list means the area is done.

    Returns:
        readiness (ConfigReadiness): What is still to do, by area.
    """
    # The entity ids of Home Assistant are not needed and would be fetched from Home Assistant
    config = get_config().model_dump(
        mode="json", exclude={"adapter": {"homeassistant": {"homeassistant_entity_ids"}}}
    )
    fields = GeneralSettings.model_fields
    return config_readiness(
        config,
        default_location=(fields["latitude"].default, fields["longitude"].default),
        addon=is_home_assistant_addon(),
    )


@app.get(
    "/v1/config/{path:path}",
    tags=["config"],
    responses={
        200: {
            "headers": {
                "ETag": {
                    "description": "Tag of the value, for If-Match of PUT /v1/config/{path}.",
                    "schema": {"type": "string"},
                }
            }
        }
    },
)
def fastapi_config_get_key(
    path: str = FastapiPath(
        ..., description="The nested path to the configuration key (e.g., general/latitude)."
    ),
) -> Response:
    """Get the value of a nested key or index with credentials masked as ``***``.

    Args:
        path (str): The nested path to the key (e.g., "general/latitude" or "optimize/nested_list/0").

    Returns:
        value (Any): The value of the selected nested key. Its ``ETag`` header is the precondition
            for changing it only if nobody else did meanwhile, see ``PUT /v1/config/{path}``.
    """
    try:
        value = get_config().get_nested_value(path)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Error on config value retrieval",
            detail=_config_path_detail(path, str(e)),
        ) from e
    except (AttributeError, IndexError) as e:
        raise EOSProblem(
            status=400,
            title="Error on config value retrieval",
            detail=_config_path_detail(path, str(e)),
        ) from e
    return _config_value_response(path, value)


# Synchronous on purpose: FastAPI runs it in a worker thread, so reading a large log file does
# not block the event loop.
@app.get("/v1/logging/log", tags=["logging"])
def fastapi_logging_get_log(
    limit: int = Query(100, ge=1, description="Maximum number of log entries to return."),
    level: Optional[str] = Query(None, description="Filter by log level (e.g., INFO, ERROR)."),
    contains: Optional[str] = Query(None, description="Filter logs containing this substring."),
    from_time: Optional[str] = Query(
        None,
        description="Start time (ISO 8601). Without UTC offset: location's time zone.",
    ),
    to_time: Optional[str] = Query(
        None,
        description="End time (ISO 8601). Without UTC offset: location's time zone.",
    ),
    tail: bool = Query(
        False, description="If True, returns the most recent matching entries (tail mode)."
    ),
) -> JSONResponse:
    """Get structured log entries from the log file of the AEOZ application.

    Filters and returns log entries based on the specified query parameters. The log
    file is expected to contain newline-delimited JSON entries.

    Args:
        limit (int): Maximum number of entries to return.
        level (Optional[str]): Filter logs by severity level (e.g., DEBUG, INFO).
        contains (Optional[str]): Return only logs that include this string in the message.
        from_time (Optional[str]): ISO 8601 timestamp to filter logs not older than this.
            Without a UTC offset, the time is in the location's time zone (UTC without location).
        to_time (Optional[str]): ISO 8601 timestamp to filter logs not newer than this.
            Without a UTC offset, the time is in the location's time zone (UTC without location).
        tail (bool): If True, fetch the most recent matching entries (like `tail`).

    Returns:
        JSONResponse: A JSON list of log entries.

    Raises:
        EOSProblem: 404 if there is no log file, 400 if a filter is invalid.
    """
    config = get_config()
    log_path = config.logging.file_path
    if log_path is None:
        raise EOSProblem(
            status=404,
            title="Log file not found",
            detail="Log file path is not configured (general.data_output_path)",
        )
    try:
        logs = read_file_log(
            log_path=log_path,
            limit=limit,
            level=level,
            contains=contains,
            from_time=from_time,
            to_time=to_time,
            tail=tail,
            timezone=config.general.timezone,
        )
        return JSONResponse(content=logs)
    except FileNotFoundError as e:
        # File logging is off (`logging.file_level`) or has not written anything yet.
        raise EOSProblem(
            status=404,
            title="Log file not found",
            detail=str(e),
        ) from e
    except ValueError as e:
        raise EOSProblem(
            status=400,
            title="Error on log retrieval",
            detail=str(e),
        ) from e


@app.get("/v1/resource/status", tags=["resource"])
def fastapi_devices_status_get(
    resource_id: Annotated[str, Query(description="Resource ID.")],
    actuator_id: Annotated[Optional[str], Query(description="Actuator ID.")] = None,
) -> ResourceStatus:
    """Get the latest status of a resource/ device.

    Return:
        latest_status: The latest status of a resource/ device.
    """
    key = ResourceKey(resource_id=resource_id, actuator_id=actuator_id)
    if not get_resource_registry().status_exists(key):
        raise EOSProblem(
            status=404, title="Resource status not found", detail=f"Key '{key}' is not available."
        )
    status_latest = get_resource_registry().status_latest(key)
    if status_latest is None:
        raise EOSProblem(
            status=404,
            title="Resource status not found",
            detail=f"Key '{key}' does not have a status.",
        )
    return status_latest


@app.put("/v1/resource/status", tags=["resource"])
def fastapi_devices_status_put(
    resource_id: Annotated[str, Query(description="Resource ID.")],
    status: Annotated[ResourceStatus, Body(description="Resource Status.")],
    actuator_id: Annotated[Optional[str], Query(description="Actuator ID.")] = None,
) -> ResourceStatus:
    """Update the status of a resource/ device.

    Return:
        latest_status: The latest status of a resource/ device.
    """
    key = ResourceKey(resource_id=resource_id, actuator_id=actuator_id)
    get_resource_registry().update_status(key, status)
    status_latest = get_resource_registry().status_latest(key)
    if status_latest is None:
        raise EOSProblem(
            status=404,
            title="Resource status not found",
            detail=f"Key '{key}' does not have a status.",
        )
    return status_latest


@app.get("/v1/measurement/keys", tags=["measurement"])
def fastapi_measurement_keys_get() -> list[str]:
    """Get a list of available measurement keys."""
    return sorted(get_measurement().record_keys)


@app.get("/v1/measurement/series", tags=["measurement"], response_model=PydanticDateTimeSeries)
async def fastapi_measurement_series_get(
    key: Annotated[str, Query(description="Measurement key.")],
    start_datetime: Annotated[
        Optional[str],
        Query(description="Starting datetime (inclusive)."),
    ] = None,
    end_datetime: Annotated[
        Optional[str],
        Query(description="Ending datetime (exclusive)."),
    ] = None,
    interval: Annotated[
        Optional[str],
        Query(description="Time duration for each interval. Defaults to 1 hour."),
    ] = None,
    fill_method: Annotated[
        Optional[FillMethod],
        Query(description="Method to handle missing values during resampling."),
    ] = None,
    resample_method: Annotated[
        ResampleMethod,
        Query(description="Method used to aggregate values within a resampling interval."),
    ] = "mean",
    dropna: Annotated[
        bool,
        Query(description="Drop NAN/ None values before processing."),
    ] = True,
    boundary: Annotated[
        BoundaryMode,
        Query(description="Resampling boundary mode."),
    ] = "context",
    align_to_interval: Annotated[
        bool,
        Query(
            description="Snap resample origin to the nearest UTC epoch-aligned boundary of interval."
        ),
    ] = False,
    processing: Annotated[
        SeriesProcessing,
        Query(
            description="Processing mode. 'raw' returns original measurement data without resampling or filling."
        ),
    ] = SeriesProcessing.RAW,
) -> Response:
    """Get measurements for given key within given date range as series.

    Args:
        key (str): Measurement key
        start_datetime (Optional[str]): Starting datetime (inclusive).
            Defaults to datetime of first measurement.
        end_datetime (Optional[str]: Ending datetime (exclusive).
            Defaults to datetime after latest measurement.
        interval (Optional[str]): Time duration for each interval.
            Defaults to 1 hour.
        fill_method (str): Method to handle missing values during resampling.

            - 'linear': Linearly interpolate missing values (for numeric data only).
            - 'time': Interpolate missing values (for numeric data only).
            - 'ffill': Forward fill missing values.
            - 'bfill': Backward fill missing values.
            - Defaults to 'linear' for numeric values, otherwise 'ffill'.

        resample_method (str):
            Method used to aggregate values within a resampling interval.

            - "first": Use the first value in each interval.
            - "mean": Compute the arithmetic mean of all samples in each interval.
            - "interval_mean": Compute the time-weighted mean assuming each
                value remains valid until the next timestamp (piecewise-constant
                signal).

        dropna: (bool): Whether to drop NAN/ None values before processing.
            Defaults to True.
        boundary (Literal["strict", "context"]): resampling boundary
            "strict"  → only values inside [start, end)
            "context" → include one value before and after for proper resampling
        align_to_interval (bool): When True, snap the resample origin to the nearest
            UTC epoch-aligned boundary of ``interval`` before resampling.  This ensures
            that bucket timestamps always fall on wall-clock-round times regardless of
            when ``start_datetime`` falls:

            - 15-minute interval → buckets on :00, :15, :30, :45
            - 1-hour interval    → buckets on the hour

            When False (default), the origin is ``query_start`` (or ``"start_day"`` when
            no start is given), preserving the existing behaviour where buckets are
            aligned to the query window rather than the clock.

            Set to True when storing compacted records back to the database so that the
            resulting timestamps are predictable and human-readable.  Leave False for
            forecast or reporting queries where alignment to the exact query window is
            more important than clock-round boundaries.
        processing (SeriesProcessing):
            Processing mode for the returned series.

            - ``SeriesProcessing.RESAMPLED``: Return a processed series.
                Measurements are first filtered by ``start_datetime``,
                ``end_datetime``, and ``dropna``, then resampled according to
                ``interval`` and ``resample_method``, and finally missing values
                are filled using ``fill_method``.
            - ``SeriesProcessing.RAW``: Return the original measurement series.
                Measurements are filtered by ``start_datetime``,
                ``end_datetime``, and ``dropna`` only. No resampling or filling is
                performed, and ``interval``, ``fill_method``,
                ``resample_method``, ``boundary``, and
                ``align_to_interval`` are ignored.

            Defaults to ``SeriesProcessing.RAW``.

    Returns:
        Series
    """
    if key not in get_measurement().record_keys:
        raise EOSProblem(
            status=404,
            title="Measurement series retrieval failed",
            detail=f"Key '{key}' not found in measurementss",
        )

    try:
        if processing == SeriesProcessing.RAW:
            pdseries = await get_measurement().key_to_raw_series(
                key=key,
                start_datetime=_location_datetime(start_datetime)
                if start_datetime is not None
                else None,
                end_datetime=_location_datetime(end_datetime) if end_datetime is not None else None,
                dropna=dropna,
            )
        else:
            pdseries = await get_measurement().key_to_series(
                key=key,
                start_datetime=_location_datetime(start_datetime)
                if start_datetime is not None
                else None,
                end_datetime=_location_datetime(end_datetime) if end_datetime is not None else None,
                interval=to_duration(interval) if interval is not None else None,
                fill_method=fill_method,
                resample_method=resample_method,
                dropna=dropna,
                boundary=boundary,
                align_to_interval=align_to_interval,
            )
        return await asyncio.to_thread(_series_response, pdseries)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Measurement series retrieval failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement series retrieval failed",
            detail=str(e),
        ) from e


@app.put("/v1/measurement/value", tags=["measurement"], response_model=PydanticDateTimeSeries)
async def fastapi_measurement_value_put(
    datetime: Annotated[str, Query(description="Datetime.")],
    key: Annotated[str, Query(description="Measurement key.")],
    value: Union[float | str],
) -> Response:
    """Merge the measurement of given key and value into the EOS measurements at given datetime."""
    if isinstance(value, str):
        try:
            value = float(value)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Measurement value merge failed",
                detail=f"Value '{value}' cannot be converted to float",
            ) from e

    if key not in get_measurement().record_keys:
        raise EOSProblem(
            status=404,
            title="Measurement value merge failed",
            detail=f"Key '{key}' not found in measurements",
        )

    try:
        dt = _location_datetime(datetime)
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Measurement value merge failed",
            detail=f"Invalid datetime '{datetime}'",
        ) from e

    try:
        await get_measurement().update_value(dt, key, value)
        pdseries = await get_measurement().key_to_raw_series(key=key)
    except KeyError as e:
        raise EOSProblem(
            status=400,
            title="Measurement value merge failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement value merge failed",
            detail=str(e),
        ) from e

    return await asyncio.to_thread(_series_response, pdseries)


@app.put(
    "/v1/measurement/series",
    tags=["measurement"],
    response_model=PydanticDateTimeSeries,
    dependencies=[Depends(_naive_times_of_location)],
)
async def fastapi_measurement_series_put(
    key: Annotated[str, Query(description="Measurement key.")], series: PydanticDateTimeSeries
) -> Response:
    """Merge measurement given as series into given key."""
    if key not in get_measurement().record_keys:
        raise EOSProblem(
            status=404,
            title="Measurement series merge failed",
            detail=f"Key '{key}' not found in measurements",
        )

    # Measurements are numbers, a dtype such as "bool" would lose them.
    # As "float64", one text would reject the whole series.
    has_text = any(isinstance(value, str) for value in series.data.values())
    series = series.model_copy(update={"dtype": "object" if has_text else "float64"})

    try:
        pdseries = await asyncio.to_thread(series.to_series)
        await get_measurement().key_from_series(key=key, series=pdseries)
        pdseries = await get_measurement().key_to_raw_series(key=key)
        # Render the detached snapshot without blocking the server's event loop.
        return await asyncio.to_thread(_series_response, pdseries)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Measurement series merge failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement series merge failed",
            detail=str(e),
        ) from e


@app.put(
    "/v1/measurement/dataframe",
    tags=["measurement"],
    dependencies=[Depends(_naive_times_of_location)],
)
async def fastapi_measurement_dataframe_put(data: PydanticDateTimeDataFrame) -> None:
    """Merge the measurement data given as dataframe into the EOS measurements."""
    # Measurements are numbers, a dtype such as "bool" would lose them.
    data = data.model_copy(update={"dtypes": {}})
    try:
        dataframe = data.to_dataframe()
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Measurement dataframe merge failed",
            detail=str(e),
        ) from e

    try:
        await get_measurement().import_from_dataframe(dataframe)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Measurement dataframe merge failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement dataframe merge failed",
            detail=str(e),
        ) from e


@app.put(
    "/v1/measurement/data",
    tags=["measurement"],
    dependencies=[Depends(_naive_times_of_location)],
)
async def fastapi_measurement_data_put(data: PydanticDateTimeData) -> None:
    """Merge the measurement data given as datetime data into the EOS measurements."""
    try:
        datetimedata = data.to_dict()
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Measurement data merge failed",
            detail=str(e),
        ) from e

    try:
        await get_measurement().import_from_dict(datetimedata)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Measurement data merge failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError, NotImplementedError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement data merge failed",
            detail=str(e),
        ) from e


@app.delete("/v1/measurement/range", tags=["measurement"], response_model=PydanticDateTimeSeries)
async def fastapi_measurement_range_delete(
    key: Annotated[str, Query(description="Measurement key.")],
    start_datetime: Annotated[Optional[str], Query(description="Start datetime.")] = None,
    end_datetime: Annotated[Optional[str], Query(description="End datetime.")] = None,
) -> Response:
    """Delete measurement values for a key within a datetime range."""
    if key not in get_measurement().record_keys:
        raise EOSProblem(
            status=404,
            title="Measurement value delete range failed",
            detail=f"Key '{key}' not found in measurements",
        )

    try:
        start_dt = _location_datetime(start_datetime) if start_datetime else None
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Measurement value delete range failed",
            detail=f"Invalid start datetime '{start_datetime}'",
        ) from e

    try:
        end_dt = _location_datetime(end_datetime) if end_datetime else None
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Measurement value delete range failed",
            detail=f"Invalid end datetime '{end_datetime}'",
        ) from e

    try:
        await get_measurement().key_delete_by_datetime(
            key=key,
            start_datetime=start_dt,
            end_datetime=end_dt,
        )

        pdseries = await get_measurement().key_to_raw_series(key=key)
        return await asyncio.to_thread(_series_response, pdseries)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Measurement value delete range failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Measurement value delete range failed",
            detail=str(e),
        ) from e


@app.get("/v1/prediction/providers", tags=["prediction"])
def fastapi_prediction_providers_get(enabled: Optional[bool] = None) -> list[str]:
    """Get a list of available prediction providers.

    Args:
        enabled (bool): Return enabled/disabled providers. If unset, return all providers.
    """
    if enabled is not None:
        enabled_status = [enabled]
    else:
        enabled_status = [True, False]
    return sorted(
        [
            provider.provider_id()
            for provider in get_prediction().providers
            if provider.enabled() in enabled_status
        ]
    )


@app.get("/v1/prediction/keys", tags=["prediction"])
def fastapi_prediction_keys_get() -> list[str]:
    """Get a list of available prediction keys."""
    return sorted(get_prediction().record_keys)


@app.get("/v1/prediction/series", tags=["prediction"], response_model=PydanticDateTimeSeries)
async def fastapi_prediction_series_get(
    key: Annotated[str, Query(description="Prediction key.")],
    start_datetime: Annotated[
        Optional[str],
        Query(description="Starting datetime (inclusive)."),
    ] = None,
    end_datetime: Annotated[
        Optional[str],
        Query(description="Ending datetime (exclusive)."),
    ] = None,
    interval: Annotated[
        Optional[str],
        Query(description="Time duration for each interval. Defaults to 1 hour."),
    ] = None,
    fill_method: Annotated[
        Optional[FillMethod],
        Query(description="Method to handle missing values during resampling."),
    ] = None,
    resample_method: Annotated[
        ResampleMethod,
        Query(description="Method used to aggregate values within a resampling interval."),
    ] = "mean",
    dropna: Annotated[
        bool,
        Query(description="Drop NAN/ None values before processing."),
    ] = True,
    boundary: Annotated[
        BoundaryMode,
        Query(description="Resampling boundary mode."),
    ] = "context",
    align_to_interval: Annotated[
        bool,
        Query(
            description="Snap resample origin to the nearest UTC epoch-aligned boundary of interval."
        ),
    ] = False,
    processing: Annotated[
        SeriesProcessing,
        Query(
            description="Processing mode. 'raw' returns original measurement data without resampling or filling."
        ),
    ] = SeriesProcessing.RAW,
) -> Response:
    """Get prediction for given key within given date range as series.

    Args:
        key (str): Prediction key
        start_datetime (Optional[str]): Starting datetime (inclusive).
            Defaults to start datetime of latest prediction.
        end_datetime (Optional[str]: Ending datetime (exclusive).
            Defaults to end datetime of latest prediction.
        interval (Optional[str]): Time duration for each interval.
            Defaults to 1 hour.
        fill_method (str): Method to handle missing values during resampling.

            - 'linear': Linearly interpolate missing values (for numeric data only).
            - 'time': Interpolate missing values (for numeric data only).
            - 'ffill': Forward fill missing values.
            - 'bfill': Backward fill missing values.
            - Defaults to 'linear' for numeric values, otherwise 'ffill'.

        resample_method (str):
            Method used to aggregate values within a resampling interval.

            - "first": Use the first value in each interval.
            - "mean": Compute the arithmetic mean of all samples in each interval.
            - "interval_mean": Compute the time-weighted mean assuming each
                value remains valid until the next timestamp (piecewise-constant
                signal).

        dropna: (bool): Whether to drop NAN/ None values before processing.
            Defaults to True.
        boundary (Literal["strict", "context"]): resampling boundary
            "strict"  → only values inside [start, end)
            "context" → include one value before and after for proper resampling
        align_to_interval (bool): When True, snap the resample origin to the nearest
            UTC epoch-aligned boundary of ``interval`` before resampling.  This ensures
            that bucket timestamps always fall on wall-clock-round times regardless of
            when ``start_datetime`` falls:

            - 15-minute interval → buckets on :00, :15, :30, :45
            - 1-hour interval    → buckets on the hour

            When False (default), the origin is ``query_start`` (or ``"start_day"`` when
            no start is given), preserving the existing behaviour where buckets are
            aligned to the query window rather than the clock.

            Set to True when storing compacted records back to the database so that the
            resulting timestamps are predictable and human-readable.  Leave False for
            forecast or reporting queries where alignment to the exact query window is
            more important than clock-round boundaries.
        processing (SeriesProcessing):
            Processing mode for the returned series.

            - ``SeriesProcessing.RESAMPLED``: Return a processed series.
                Measurements are first filtered by ``start_datetime``,
                ``end_datetime``, and ``dropna``, then resampled according to
                ``interval`` and ``resample_method``, and finally missing values
                are filled using ``fill_method``.
            - ``SeriesProcessing.RAW``: Return the original measurement series.
                Measurements are filtered by ``start_datetime``,
                ``end_datetime``, and ``dropna`` only. No resampling or filling is
                performed, and ``interval``, ``fill_method``,
                ``resample_method``, ``boundary``, and
                ``align_to_interval`` are ignored.

            Defaults to ``SeriesProcessing.RAW``.

    Returns:
        Array
    """
    resolved_end_datetime: DateTime | None
    resolved_interval: Duration
    resolved_start_datetime: DateTime | None
    if key not in get_prediction().record_keys:
        raise EOSProblem(
            status=404,
            title="Prediction datetime range series retrieval failed",
            detail=f"Key '{key}' not found in predictions",
        )

    if start_datetime is None:
        resolved_start_datetime = get_prediction().ems_start_datetime
    else:
        try:
            resolved_start_datetime = _location_datetime(start_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction datetime range series retrieval failed",
                detail=f"Invalid start datetime '{start_datetime}'",
            ) from e

    if end_datetime is None:
        resolved_end_datetime = get_prediction().end_datetime
    else:
        try:
            resolved_end_datetime = _location_datetime(end_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction datetime range series retrieval failed",
                detail=f"Invalid end datetime '{end_datetime}'",
            ) from e

    if interval is None:
        resolved_interval = to_duration("1 hour")
    else:
        try:
            resolved_interval = to_duration(interval)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction datetime range series retrieval failed",
                detail=f"Invalid interval '{interval}'",
            ) from e

    try:
        if processing == SeriesProcessing.RAW:
            pdseries = await get_prediction().key_to_raw_series(
                key=key,
                start_datetime=resolved_start_datetime,
                end_datetime=resolved_end_datetime,
                dropna=dropna,
            )
        else:
            pdseries = await get_prediction().key_to_series(
                key=key,
                start_datetime=resolved_start_datetime,
                end_datetime=resolved_end_datetime,
                interval=resolved_interval,
                fill_method=fill_method,
                resample_method=resample_method,
                dropna=dropna,
                boundary=boundary,
                align_to_interval=align_to_interval,
            )
        return await asyncio.to_thread(_series_response, pdseries)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Prediction datetime range series retrieval failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Prediction datetime range series retrieval failed",
            detail=str(e),
        ) from e


@app.get("/v1/prediction/dataframe", tags=["prediction"])
async def fastapi_prediction_dataframe_get(
    keys: Annotated[list[str], Query(description="Prediction keys.")],
    start_datetime: Annotated[
        Optional[str],
        Query(description="Starting datetime (inclusive)."),
    ] = None,
    end_datetime: Annotated[
        Optional[str],
        Query(description="Ending datetime (exclusive)."),
    ] = None,
    interval: Annotated[
        Optional[str],
        Query(description="Time duration for each interval. Defaults to 1 hour."),
    ] = None,
    fill_method: Annotated[
        Optional[FillMethod],
        Query(description="Method to handle missing values during resampling."),
    ] = None,
    resample_method: Annotated[
        ResampleMethod,
        Query(description="Method used to aggregate values within a resampling interval."),
    ] = "mean",
    dropna: Annotated[
        bool,
        Query(description="Drop NAN/ None values before processing."),
    ] = True,
    boundary: Annotated[
        BoundaryMode,
        Query(description="Resampling boundary mode."),
    ] = "context",
    align_to_interval: Annotated[
        bool,
        Query(
            description="Snap resample origin to the nearest UTC epoch-aligned boundary of interval."
        ),
    ] = False,
) -> PydanticDateTimeDataFrame:
    """Get prediction for given keys within given date range as dataframe.

    Args:
        key (list[str]): Prediction keys
        start_datetime (Optional[str]): Starting datetime (inclusive).
            Defaults to start datetime of latest prediction.
        end_datetime (Optional[str]: Ending datetime (exclusive).
            Defaults to end datetime of latest prediction.
        interval (Optional[str]): Time duration for each interval.
            Defaults to 1 hour.
        fill_method (str): Method to handle missing values during resampling.

            - 'linear': Linearly interpolate missing values (for numeric data only).
            - 'time': Interpolate missing values (for numeric data only).
            - 'ffill': Forward fill missing values.
            - 'bfill': Backward fill missing values.
            - Defaults to 'linear' for numeric values, otherwise 'ffill'.

        resample_method (str):
            Method used to aggregate values within a resampling interval.

            - "first": Use the first value in each interval.
            - "mean": Compute the arithmetic mean of all samples in each interval.
            - "interval_mean": Compute the time-weighted mean assuming each
                value remains valid until the next timestamp (piecewise-constant
                signal).

        dropna: (bool): Whether to drop NAN/ None values before processing.
            Defaults to True.
        boundary (Literal["strict", "context"]): resampling boundary
            "strict"  → only values inside [start, end)
            "context" → include one value before and after for proper resampling
        align_to_interval (bool): When True, snap the resample origin to the nearest
            UTC epoch-aligned boundary of ``interval`` before resampling.  This ensures
            that bucket timestamps always fall on wall-clock-round times regardless of
            when ``start_datetime`` falls:

            - 15-minute interval → buckets on :00, :15, :30, :45
            - 1-hour interval    → buckets on the hour

            When False (default), the origin is ``query_start`` (or ``"start_day"`` when
            no start is given), preserving the existing behaviour where buckets are
            aligned to the query window rather than the clock.

            Set to True when storing compacted records back to the database so that the
            resulting timestamps are predictable and human-readable.  Leave False for
            forecast or reporting queries where alignment to the exact query window is
            more important than clock-round boundaries.
    """
    resolved_end_datetime: DateTime | None
    resolved_start_datetime: DateTime | None
    resolved_interval: Duration | None = None
    for key in keys:
        if key not in get_prediction().record_keys:
            raise EOSProblem(
                status=404,
                title="Prediction dataframe retrieval failed",
                detail=f"Key '{key}' is not available.",
            )
    if start_datetime is None:
        resolved_start_datetime = get_prediction().ems_start_datetime
    else:
        try:
            resolved_start_datetime = _location_datetime(start_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction dataframe retrieval failed",
                detail=f"Invalid start datetime '{start_datetime}'",
            ) from e
    if end_datetime is None:
        resolved_end_datetime = get_prediction().end_datetime
    else:
        try:
            resolved_end_datetime = _location_datetime(end_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction dataframe retrieval failed",
                detail=f"Invalid end datetime '{end_datetime}'",
            ) from e

    if interval is not None:
        try:
            resolved_interval = to_duration(interval)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction dataframe retrieval failed",
                detail=f"Invalid interval '{interval}'",
            ) from e

    try:
        prediction_df = await get_prediction().keys_to_dataframe(
            keys=keys,
            start_datetime=resolved_start_datetime,
            end_datetime=resolved_end_datetime,
            interval=resolved_interval,
            fill_method=fill_method,
            resample_method=resample_method,
            dropna=dropna,
            boundary=boundary,
            align_to_interval=align_to_interval,
        )
    except (KeyError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Prediction dataframe retrieval failed",
            detail=f"Error on prediction dataframe: {e}",
        ) from e

    return await asyncio.to_thread(
        PydanticDateTimeDataFrame.from_dataframe, prediction_df, tz=_location_timezone()
    )


@app.get("/v1/prediction/list", tags=["prediction"])
async def fastapi_prediction_list_get(
    key: Annotated[str, Query(description="Prediction key.")],
    start_datetime: Annotated[
        Optional[str],
        Query(description="Starting datetime (inclusive)."),
    ] = None,
    end_datetime: Annotated[
        Optional[str],
        Query(description="Ending datetime (exclusive)."),
    ] = None,
    interval: Annotated[
        Optional[str],
        Query(description="Time duration for each interval. Defaults to 1 hour."),
    ] = None,
    fill_method: Annotated[
        Optional[FillMethod],
        Query(description="Method to handle missing values during resampling."),
    ] = None,
    resample_method: Annotated[
        ResampleMethod,
        Query(description="Method used to aggregate values within a resampling interval."),
    ] = "mean",
    dropna: Annotated[
        bool,
        Query(description="Drop NAN/ None values before processing."),
    ] = True,
    boundary: Annotated[
        BoundaryMode,
        Query(description="Resampling boundary mode."),
    ] = "context",
    align_to_interval: Annotated[
        bool,
        Query(
            description="Snap resample origin to the nearest UTC epoch-aligned boundary of interval."
        ),
    ] = False,
) -> List[Any]:
    """Get prediction for given key within given date range as value list.

    Args:
        key (str): Prediction key
        start_datetime (Optional[str]): Starting datetime (inclusive).
            Defaults to start datetime of latest prediction.
        end_datetime (Optional[str]: Ending datetime (exclusive).
            Defaults to end datetime of latest prediction.
        interval (Optional[str]): Time duration for each interval.
            Defaults to 1 hour.
        fill_method (str): Method to handle missing values during resampling.

            - 'linear': Linearly interpolate missing values (for numeric data only).
            - 'time': Interpolate missing values (for numeric data only).
            - 'ffill': Forward fill missing values.
            - 'bfill': Backward fill missing values.
            - Defaults to 'linear' for numeric values, otherwise 'ffill'.

        resample_method (str):
            Method used to aggregate values within a resampling interval.

            - "first": Use the first value in each interval.
            - "mean": Compute the arithmetic mean of all samples in each interval.
            - "interval_mean": Compute the time-weighted mean assuming each
                value remains valid until the next timestamp (piecewise-constant
                signal).

        dropna: (bool): Whether to drop NAN/ None values before processing.
            Defaults to True.
        boundary (Literal["strict", "context"]): resampling boundary
            "strict"  → only values inside [start, end)
            "context" → include one value before and after for proper resampling
        align_to_interval (bool): When True, snap the resample origin to the nearest
            UTC epoch-aligned boundary of ``interval`` before resampling.  This ensures
            that bucket timestamps always fall on wall-clock-round times regardless of
            when ``start_datetime`` falls:

            - 15-minute interval → buckets on :00, :15, :30, :45
            - 1-hour interval    → buckets on the hour

            When False (default), the origin is ``query_start`` (or ``"start_day"`` when
            no start is given), preserving the existing behaviour where buckets are
            aligned to the query window rather than the clock.

            Set to True when storing compacted records back to the database so that the
            resulting timestamps are predictable and human-readable.  Leave False for
            forecast or reporting queries where alignment to the exact query window is
            more important than clock-round boundaries.
    """
    resolved_end_datetime: DateTime | None
    resolved_interval: Duration
    resolved_start_datetime: DateTime | None
    if key not in get_prediction().record_keys:
        raise EOSProblem(
            status=404,
            title="Prediction list retrieval failed",
            detail=f"Key '{key}' not found in predictions",
        )

    if start_datetime is None:
        resolved_start_datetime = get_prediction().ems_start_datetime
    else:
        try:
            resolved_start_datetime = _location_datetime(start_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction list retrieval failed",
                detail=f"Invalid start datetime '{start_datetime}'",
            ) from e

    if end_datetime is None:
        resolved_end_datetime = get_prediction().end_datetime
    else:
        try:
            resolved_end_datetime = _location_datetime(end_datetime)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction list retrieval failed",
                detail=f"Invalid end datetime '{end_datetime}'",
            ) from e

    if interval is None:
        resolved_interval = to_duration("1 hour")
    else:
        try:
            resolved_interval = to_duration(interval)
        except Exception as e:
            raise EOSProblem(
                status=400,
                title="Prediction list retrieval failed",
                detail=f"Invalid interval '{interval}'",
            ) from e

    try:
        prediction_array = await get_prediction().key_to_array(
            key=key,
            start_datetime=resolved_start_datetime,
            end_datetime=resolved_end_datetime,
            interval=resolved_interval,
            fill_method=fill_method,
            resample_method=resample_method,
            dropna=dropna,
            boundary=boundary,
            align_to_interval=align_to_interval,
        )
        return prediction_array.tolist()
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Prediction list retrieval failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Prediction list retrieval failed",
            detail=str(e),
        ) from e


@app.put(
    "/v1/prediction/import/{provider_id}",
    tags=["prediction"],
    dependencies=[Depends(_naive_times_of_location)],
)
async def fastapi_prediction_import_provider(
    provider_id: str = FastapiPath(..., description="Provider ID."),
    data: Optional[Union[PydanticDateTimeDataFrame, PydanticDateTimeData, dict]] = None,
    force_enable: Optional[bool] = None,
) -> Response:
    """Import prediction for given provider ID.

    Args:
        provider_id: ID of provider to update.
        data: Prediction data.
        force_enable: Update data even if provider is disabled.
            Defaults to False.
    """
    try:
        provider = get_prediction().provider_by_id(provider_id)
    except ValueError as e:
        raise EOSProblem(
            status=404,
            title="Prediction import failed",
            detail=f"Provider '{provider_id}' not found.",
        ) from e

    if not provider.enabled() and not force_enable:
        raise EOSProblem(
            status=400,
            title="Prediction import failed",
            detail=f"Provider '{provider_id}' not enabled.",
        )

    if isinstance(data, BaseModel):
        json_str = data.model_dump_json()
    else:
        json_str = json.dumps(data)

    if not isinstance(provider, DataImportMixin):
        raise EOSProblem(
            status=400,
            title="Prediction import failed",
            detail=f"Provider '{provider_id}' does not support data imports.",
        )
    try:
        await provider.import_from_json(json_str=json_str)
    except (TypeError, ValueError, NotImplementedError) as e:
        # The message of a parser error repeats the whole data, its cause does not.
        raise EOSProblem(
            status=400,
            title="Prediction import failed",
            detail=str(e.__cause__ or e),
        ) from e
    provider.update_datetime = to_datetime(in_timezone=_location_timezone())

    return Response()


@app.post("/v1/prediction/update", tags=["prediction"])
async def fastapi_prediction_update(
    force_update: Optional[bool] = False, force_enable: Optional[bool] = False
) -> Response:
    """Update predictions for all providers.

    Args:
        force_update: Update data even if it is already cached.
            Defaults to False.
        force_enable: Update data even if provider is disabled.
            Defaults to False.

    All providers are updated. The status is 503 if an enabled one failed.
    """
    # Ensure there is only one optimization/ energy management run at a time
    try:
        await get_ems().run(
            mode=EnergyManagementMode.PREDICTION,
            force_update=force_update,
            force_enable=force_enable,
        )
    except PredictionUpdateError as e:
        raise _prediction_update_problem(e) from e

    return Response()


@app.post("/v1/prediction/update/{provider_id}", tags=["prediction"])
async def fastapi_prediction_update_provider(
    provider_id: str, force_update: Optional[bool] = False, force_enable: Optional[bool] = False
) -> Response:
    """Update predictions for given provider ID.

    Args:
        provider_id: ID of provider to update.
        force_update: Update data even if it is already cached.
            Defaults to False.
        force_enable: Update data even if provider is disabled.
            Defaults to False.

    Other providers and the adapters are not updated. The status is 503 if the provider failed.
    """
    try:
        get_prediction().provider_by_id(provider_id)
    except ValueError as e:
        raise EOSProblem(
            status=404,
            title="Prediction update failed",
            detail=f"Provider '{provider_id}' not found.",
        ) from e

    try:
        await get_ems().update_prediction_provider(
            provider_id, force_enable=force_enable, force_update=force_update
        )
    except PredictionUpdateError as e:
        raise _prediction_update_problem(e) from e

    return Response()


@app.delete("/v1/prediction/range", tags=["prediction"], response_model=PydanticDateTimeSeries)
async def fastapi_prediction_range_delete(
    key: Annotated[str, Query(description="Prediction key.")],
    start_datetime: Annotated[Optional[str], Query(description="Start datetime.")] = None,
    end_datetime: Annotated[Optional[str], Query(description="End datetime.")] = None,
) -> Response:
    """Delete prediction values for a key within a datetime range."""
    if key not in get_prediction().record_keys:
        raise EOSProblem(
            status=404,
            title="Prediction value delete range failed",
            detail=f"Key '{key}' not found in predictions",
        )

    try:
        start_dt = _location_datetime(start_datetime) if start_datetime else None
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Prediction value delete range failed",
            detail=f"Invalid start datetime '{start_datetime}'",
        ) from e

    try:
        end_dt = _location_datetime(end_datetime) if end_datetime else None
    except Exception as e:
        raise EOSProblem(
            status=400,
            title="Prediction value delete range failed",
            detail=f"Invalid end datetime '{end_datetime}'",
        ) from e

    try:
        await get_prediction().key_delete_by_datetime(
            key=key,
            start_datetime=start_dt,
            end_datetime=end_dt,
        )

        pdseries = await get_prediction().key_to_raw_series(key=key)
        return await asyncio.to_thread(_series_response, pdseries)
    except KeyError as e:
        raise EOSProblem(
            status=404,
            title="Prediction value delete range failed",
            detail=str(e),
        ) from e
    except (TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Prediction value delete range failed",
            detail=str(e),
        ) from e


@app.get("/v1/energy-management/optimization/solution", tags=["energy-management"])
def fastapi_energy_management_optimization_solution_get() -> OptimizationSolution:
    """Get the latest solution of the optimization."""
    solution = get_ems().optimization_solution()
    if solution is None:
        raise EOSProblem(
            status=404,
            title="Optimization solution retrieval failed",
            detail=(
                "Can not get the optimization solution.\n"
                "Did you configure automatic optimization?\n"
                "Did you run the optimization/ energy management?"
            ),
        )

    return solution


@app.get(
    "/v1/energy-management/optimization/solution/{algorithm}",
    tags=["energy-management"],
    include_in_schema=False,
    response_model=None,
)
def fastapi_energy_management_optimization_solution_unknown_get(algorithm: str) -> NoReturn:
    """Answer a solution request for an algorithm without its own solution endpoint.

    The registered optimizers serve their solutions from their own routers, which take
    precedence; any other algorithm name is unknown.

    Args:
        algorithm: Name of the requested optimization algorithm.

    Raises:
        EOSProblem: Always, with status 404.
    """
    raise EOSProblem(
        status=404,
        title="Unknown optimization algorithm",
        detail=(
            f"Optimization algorithm '{algorithm}' unknown; "
            f"known algorithms: {', '.join(optimizer_names())}."
        ),
    )


def _prediction_update_problem(error: PredictionUpdateError) -> EOSProblem:
    """The 503 problem of a failed prediction update, with the run ID of its run log."""
    return EOSProblem(
        status=503,
        title="Prediction update failed",
        detail=str(error),
        extensions=None if error.run_id is None else {"run_id": str(error.run_id)},
    )


@app.get("/v1/energy-management/run-log", tags=["energy-management"])
def fastapi_energy_management_run_log_get(
    mode: Annotated[
        Optional[EnergyManagementMode],
        Query(description="Mode of the run; the latest run of any mode if not given."),
    ] = None,
) -> RunLog:
    """Get the run log of the latest energy management run.

    The run log tells what happened in the run: its stages, the problems the parameter
    preparation met with the fallback applied, other warnings and errors, the exceptions that
    stopped a part of the run, and the configuration the run started with (private settings left
    out, secrets masked). A run that is still running answers with its log so far.

    With ``mode=OPTIMIZATION`` the log of the latest optimization run is answered, also after a
    later prediction run.
    """
    ems = get_ems()
    log = ems.optimization_run_log() if mode == EnergyManagementMode.OPTIMIZATION else ems.run_log()
    if log is None or (mode is not None and log.mode != mode):
        raise EOSProblem(
            status=404,
            title=NO_RUN_LOG_TITLE,
            detail=f"No {'' if mode is None else mode.value + ' '}run has started yet.",
        )

    return log


@app.get("/v1/energy-management/run-logs", tags=["energy-management"])
def fastapi_energy_management_run_logs_get(response: Response) -> list[RunLogSummary]:
    """List the saved run logs, newest first.

    The run log of a run that failed, was aborted or had an error is saved in the data output
    path; the newest ``ems.run_log_keep`` are kept. The list changes with each such run, so it is
    not cached.
    """
    response.headers["Cache-Control"] = "no-store"
    return list_run_logs(get_config().general.data_output_path)


@app.get(
    "/v1/energy-management/run-logs/{run_id}",
    tags=["energy-management"],
    response_model=RunLog,
    responses={200: {"content": {"application/json": {}}}},
)
def fastapi_energy_management_run_logs_run_id_get(
    run_id: Annotated[UUID, FastapiPath(description="Identifier of the run.")],
    download: Annotated[
        bool, Query(description="Answer as a file to save, run-log-<run_id>.json.")
    ] = False,
) -> Response:
    """Get a saved run log, exactly as it was saved."""
    try:
        content = load_run_log(get_config().general.data_output_path, run_id)
    except FileNotFoundError as e:
        raise EOSProblem(
            status=404, title=NO_RUN_LOG_TITLE, detail=f"No run log of run {run_id} is saved."
        ) from e
    except OSError as e:
        raise EOSProblem(
            status=500,
            title=NO_RUN_LOG_TITLE,
            detail=f"The run log of run {run_id} can not be read.",
            cause=e,
        ) from e
    headers = (
        {"Content-Disposition": f'attachment; filename="run-log-{run_id}.json"'}
        if download
        else None
    )
    return Response(content=content, media_type="application/json", headers=headers)


@app.get("/v1/energy-management/plan", tags=["energy-management"])
def fastapi_energy_management_plan_get() -> EnergyManagementPlan:
    """Get the latest energy management plan."""
    plan = get_ems().plan()
    if plan is None:
        raise EOSProblem(
            status=404,
            title="Optimization plan retrieval failed",
            detail=(
                "Can not get the optimization plan.\n"
                "Did you configure automatic optimization?\n"
                "Did you run the optimization/ energy management?"
            ),
        )

    return plan


async def _updated_provider(provider_id: str) -> PredictionProvider:
    """Update a provider for a deprecated endpoint, whatever provider is configured.

    The configuration stays as it is, and so do the data of the other providers. If the update
    fails, the provider keeps its former data.

    Args:
        provider_id (str): ID of the provider.

    Returns:
        PredictionProvider: The provider.
    """
    try:
        await get_ems().update_prediction_provider(
            provider_id, force_enable=True, force_update=True
        )
    except PredictionUpdateError as e:
        logger.warning(f"{e} Its former data is used, if there is any.")
    return get_prediction().provider_by_id(provider_id)


def _today_and_tomorrow() -> tuple[DateTime, DateTime]:
    """Return the start and the end of the 48 hours the deprecated endpoints provide.

    They are 48 hours also if the clock is changed, when two days have 47 or 49 hours.
    """
    start_datetime = to_datetime(in_timezone=_location_timezone()).start_of("day")
    return start_datetime, start_datetime.add(hours=48)


async def _prices_with_fixed_fees(
    provider: ElecPriceProvider, start_datetime: DateTime, end_datetime: DateTime
) -> list[float]:
    """Return hourly electricity prices with the fees of the configured schedule.

    The stored fees, and the stored prices that include them, only cover the prediction horizon.
    The schedule also gives the fees before and after it.

    Args:
        provider (ElecPriceProvider): The provider of the prices.
        start_datetime (DateTime): Start of the first hour.
        end_datetime (DateTime): End of the last hour.

    Returns:
        list[float]: The prices [amount/Wh].

    Raises:
        KeyError: If there are no prices.
    """
    interval = to_duration("15 minutes")  # Fees may change within an hour
    prices = pd.Series(
        await provider.key_to_array(
            key="elecprice_marketprice_raw_wh",
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            interval=interval,
            fill_method="ffill",
            resample_method="interval_mean",
        )
    )
    schedule = get_config().elecfee.elecfeefixed
    grid = (start_datetime, end_datetime, interval)
    amounts = schedule.consumption_amt_kwh.to_array(*grid, dropna=False) / 1000
    percentages = schedule.consumption_percent_amt.to_array(*grid, dropna=False)
    fees = pd.DataFrame(
        {
            "elecfee_consumption_amt_wh": amounts,
            "elecfee_consumption_percent_amt": percentages,
        }
    )
    # Like in the predictions, the former fee stays in a window without a value.
    fees = fees.ffill().fillna(0.0)
    gross = provider._compute_gross(prices, fees)
    return gross.groupby(gross.index // 4).mean().tolist()


@app.get("/strompreis", tags=["prediction"], deprecated=True)
async def fastapi_strompreis() -> list[float]:
    """Deprecated: Electricity Market Price Prediction per Wh [amount/Wh].

    Electricity prices start at 00.00.00 today and are provided for 48 hours
    in 1-hour intervals. If no prices are available the missing ones at the
    start of the series are filled with the first available price.

    The status is 503 if the AEOZ application has no electricity price for today and
    tomorrow.

    Note:
        Electricity price charges are added.

    Note:
        Set ElecPriceAkkudoktor as provider, then update data with
        '/v1/prediction/update'
        and then request data with
        '/v1/prediction/list?key=elecprice_marketprice_wh' or
        '/v1/prediction/list?key=elecprice_marketprice_kwh' instead.
    """
    # The provider adds the stored fees to the prices, so the configured ones are needed first.
    for fee_provider in get_prediction().enabled_providers:
        if isinstance(fee_provider, ElecFeeProvider):
            await _updated_provider(fee_provider.provider_id())
    provider = cast(ElecPriceProvider, await _updated_provider("ElecPriceAkkudoktor"))

    start_datetime, end_datetime = _today_and_tomorrow()
    if get_config().elecfee.provider == ElecFeeFixed.provider_id():
        elecprice_list = await _prices_with_fixed_fees(provider, start_datetime, end_datetime)
    else:
        elecprice_array = await provider.key_to_array(
            key="elecprice_marketprice_wh",
            start_datetime=start_datetime,
            end_datetime=end_datetime,
            interval=to_duration("1 hour"),
            fill_method="ffill",
            resample_method="interval_mean",
        )
        elecprice_list = elecprice_array.tolist()
    # The configured fees turn a missing price into NaN. Without them it is None.
    if None in elecprice_list or any(math.isnan(price) for price in elecprice_list):
        raise EOSProblem(
            status=503,
            title="Electricity price prediction failed",
            detail=(
                "The AEOZ application has no electricity price for today and tomorrow. "
                "Check the electricity price configuration and the log."
            ),
        )
    return elecprice_list


# Measurement key of the energy meter readings made from the data of `/gesamtlast`
GESAMTLAST_KEY = "gesamtlast_emr"


class GesamtlastRequest(PydanticBaseModel):
    year_energy: float
    measured_data: List[Dict[str, Any]]
    hours: int


@app.post("/gesamtlast", tags=["prediction"], deprecated=True)
async def fastapi_gesamtlast(request: GesamtlastRequest) -> list[float]:
    """Deprecated: Total Load Prediction with adjustment.

    Endpoint to handle total load prediction adjusted by latest measured data.

    Total load prediction starts at 00.00.00 today and is provided for 48 hours
    in 1-hour intervals. If no prediction values are available the missing ones
    at the start of the series are filled with the first available prediction value.

    The forecast is calculated from the request alone. It does not change the configuration or
    the load forecast EOS plans with. `hours` is accepted, but not used.

    Note:
        Use '/v1/prediction/list?key=loadforecast_power_w' instead.
        Load energy meter readings to be added to EOS measurement by:
        '/v1/measurement/value' or
        '/v1/measurement/series' or
        '/v1/measurement/dataframe' or
        '/v1/measurement/data'
    """
    hourly_energy_kwh: list[tuple[DateTime, float]] = []
    try:
        for data_dict in request.measured_data:
            time = _location_datetime(data_dict["time"])
            energy_kwh = float(data_dict["Last"])
            if not math.isfinite(energy_kwh):
                raise ValueError(f"'Last' at {time} is not a finite number.")
            hourly_energy_kwh.append((time, energy_kwh))
    except (KeyError, TypeError, ValueError) as e:
        raise EOSProblem(
            status=400,
            title="Total load prediction failed",
            detail=str(e),
        ) from e

    # A configuration may use the measurements of this endpoint for its own load forecast.
    if GESAMTLAST_KEY in get_measurement().record_keys:
        # `time` is the start of the hour and `Last` the energy of that hour (time .. time +
        # 1 hour), so each meter reading belongs to the end of its hour.
        energy_mr_dates, energy_mr_values = hourly_energy_to_meter_readings(hourly_energy_kwh)
        await get_measurement().key_delete_by_datetime(key=GESAMTLAST_KEY)
        await get_measurement().key_from_lists(GESAMTLAST_KEY, energy_mr_dates, energy_mr_values)

    start_datetime, end_datetime = _today_and_tomorrow()
    return await asyncio.to_thread(
        legacy_load_forecast,
        request.year_energy,
        start_datetime,
        end_datetime,
        to_datetime(in_timezone=_location_timezone()),
        hourly_energy_kwh,
    )


@app.get("/gesamtlast_simple", tags=["prediction"], deprecated=True)
async def fastapi_gesamtlast_simple(year_energy: float) -> list[float]:
    """Deprecated: Total Load Prediction.

    Endpoint to handle total load prediction.

    Total load prediction starts at 00.00.00 today and is provided for 48 hours
    in 1-hour intervals. If no prediction values are available the missing ones
    at the start of the series are filled with the first available prediction value.

    Args:
        year_energy (float): Yearly energy consumption in Wh.

    Note:
        Set LoadAkkudoktor as provider, then update data with
        '/v1/prediction/update'
        and then request data with
        '/v1/prediction/list?key=loadforecast_power_w' instead.
    """
    start_datetime, end_datetime = _today_and_tomorrow()
    return await asyncio.to_thread(
        legacy_load_forecast,
        year_energy / 1000,  # Convert to kWh
        start_datetime,
        end_datetime,
        to_datetime(in_timezone=_location_timezone()),
    )


class ForecastResponse(PydanticBaseModel):
    temperature: list[Optional[float]]
    pvpower: list[float]


@app.get("/pvforecast", tags=["prediction"])
async def fastapi_pvforecast() -> ForecastResponse:
    """Deprecated: PV Forecast Prediction.

    Endpoint to handle PV forecast prediction.

    PVForecast starts at 00.00.00 today and is provided for 48 hours
    in 1-hour intervals. If no forecast values are available the missing ones
    at the start of the series are filled with the first available forecast value.

    The status is 503 if the AEOZ application has no PV forecast for today and tomorrow.

    Note:
        Set PVForecastAkkudoktor as provider, then update data with
        '/v1/prediction/update'
        and then request data with
        '/v1/prediction/list?key=pvforecast_ac_power' and
        '/v1/prediction/list?key=pvforecastakkudoktor_temp_air' instead.
    """
    provider = await _updated_provider("PVForecastAkkudoktor")

    start_datetime, end_datetime = _today_and_tomorrow()
    ac_power_array = await provider.key_to_array(
        key="pvforecast_ac_power",
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        interval=to_duration("1 hour"),
        fill_method="ffill",
        resample_method="interval_mean",
        dropna=True,
        boundary="context",
    )
    ac_power_list = ac_power_array.tolist()
    if None in ac_power_list:
        raise EOSProblem(
            status=503,
            title="PV forecast prediction failed",
            detail=(
                "The AEOZ application has no PV forecast for today and tomorrow. "
                "Check the PV forecast configuration and the log of the AEOZ application."
            ),
        )
    temp_air_array = await provider.key_to_array(
        key="pvforecastakkudoktor_temp_air",
        start_datetime=start_datetime,
        end_datetime=end_datetime,
        interval=to_duration("1 hour"),
        fill_method="ffill",
        resample_method="interval_mean",
        dropna=True,
        boundary="context",
    )
    temp_air_list = temp_air_array.tolist()

    # Return both forecasts as a JSON response
    return ForecastResponse(temperature=temp_air_list, pvpower=ac_power_list)


@app.get("/site-map", include_in_schema=False)
def site_map(request: Request) -> RedirectResponse:
    """Redirect to the API documentation under the current proxy prefix."""
    return RedirectResponse(url=_docs_url(request))


def _docs_url(request: Request) -> str:
    """Path of the API documentation, including the path prefix of a reverse proxy."""
    return f"{request.scope.get('root_path', '')}/docs"


# Keep the redirect last to handle all requests that are not taken by the Rest API.


@app.delete("/{path:path}", include_in_schema=False)
async def redirect_delete(request: Request, path: str) -> Response:
    return redirect(request, path)


@app.get("/{path:path}", include_in_schema=False)
async def redirect_get(request: Request, path: str) -> Response:
    return redirect(request, path)


@app.post("/{path:path}", include_in_schema=False)
async def redirect_post(request: Request, path: str) -> Response:
    return redirect(request, path)


@app.put("/{path:path}", include_in_schema=False)
async def redirect_put(request: Request, path: str) -> Response:
    return redirect(request, path)


def _sanitize_redirect_path(path: str) -> Optional[str]:
    """Sanitize user-controlled redirect path to ensure it is a safe relative path.

    Returns a normalized path segment without scheme/host information, or None if unsafe.
    """
    if path is None:
        return ""
    # Normalize backslashes and strip leading separators/spaces
    cleaned = path.replace("\\", "/").lstrip(" /")
    # Disallow obvious attempts to inject a new scheme/host
    lowered = cleaned.lower()
    if lowered.startswith(("http://", "https://", "//")) or "://" in lowered:
        return None
    # Prevent directory traversal outside the intended root
    segments = [segment for segment in cleaned.split("/") if segment not in ("", ".")]
    parts: list[str] = []
    for segment in segments:
        if segment == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(segment)
    safe_path = "/".join(parts)
    if safe_path and segments[-1] == "..":
        safe_path += "/"
    # Check the normalized first segment before encoding the path.
    parsed = urlsplit(safe_path)
    if parsed.scheme or parsed.netloc:
        return None
    return safe_path


def _trusted_request_hosts() -> set[str]:
    """Host names that may be taken from a request to address AEOZdash.

    The `Host` header is sent by the client and is not trusted. Reflecting it into an
    absolute redirect would turn the AEOZ application into an open redirect. Only hosts that
    the configuration already knows are accepted. Deployments behind a reverse proxy
    announce their public address by `server.aeozdash.public_url` instead.

    Returns:
        set[str]: Lower case host names, without brackets around IPv6 addresses.
    """
    settings = get_config().server
    hosts = {"localhost", "127.0.0.1", "::1"}
    for host in (settings.aeoz.host, settings.aeozdash.host):
        if host and str(host) not in ("0.0.0.0", "::"):  # noqa: S104
            hosts.add(str(host).lower())
    hosts.add(get_host_ip())
    return hosts


def _aeozdash_base_url(request: Request) -> Optional[str]:
    """Return the configured public AEOZdash URL or a direct-access URL.

    A proxy's public dashboard route cannot be inferred from its EOS API route.
    Configure server.aeozdash.public_url for TLS termination, port mappings or prefixes.

    Args:
        request: The request to take the host from for direct access.

    Returns:
        Optional[str]: Base URL of AEOZdash without trailing slash. `None` if the request
        host is not a trusted host and no public URL is configured.
    """
    settings = get_config().server.aeozdash
    if settings.public_url:
        return settings.public_url.rstrip("/")
    port = settings.port or 8604
    scheme = "https" if request.url.scheme == "https" else "http"
    # Request.url honours the Host header and parses bracketed IPv6 correctly.
    # Forwarding headers are handled by the ASGI server and are not read here.
    host = urlsplit(str(request.url)).hostname or ""
    if not host or host in ("0.0.0.0", "::"):  # noqa: S104
        host = str(get_config().server.aeoz.host)
        if host in ("0.0.0.0", "::"):  # noqa: S104
            host = get_host_ip()
    requested_host = host.lower()
    # Build the authority from the configured host, the detected host IP or a loopback entry.
    trusted_host = next(
        (trusted for trusted in _trusted_request_hosts() if trusted == requested_host), None
    )
    if trusted_host is None:
        return None
    if ":" in trusted_host:
        trusted_host = f"[{trusted_host}]"
    return f"{scheme}://{trusted_host}:{port}"


def _aeozdash_unknown_page(request: Request, status_code: int) -> HTMLResponse:
    """Error page for a request that can not be answered with an AEOZdash address."""
    error_page = create_error_page(
        status_code=str(status_code),
        error_title="AEOZ Dashboard Server Address Unknown",
        error_message=(
            f"URL is unknown: '{request.url}'. AEOZdash can not be addressed for host "
            f"'{request.url.netloc}'. Set 'server.aeozdash.public_url' to the public "
            "address of AEOZdash."
        ),
        error_details="Untrusted request host",
        docs_url=_docs_url(request),
    )
    return HTMLResponse(content=error_page, status_code=status_code)


def redirect(request: Request, path: str) -> Union[HTMLResponse, RedirectResponse]:
    base_url = _aeozdash_base_url(request)

    # Path is not for AEOZdash
    if not (path.startswith("aeozdash") or path == ""):
        if base_url is None:
            return _aeozdash_unknown_page(request, 404)
        error_page = create_error_page(
            status_code="404",
            error_title="Page Not Found",
            error_message=f"URL is unknown: '{request.url}'. Did you want to connect to AEOZdash?",
            error_details="Unknown URL",
            link_url=f"{base_url}/",
            link_label="Open AEOZdash",
            docs_url=_docs_url(request),
        )
        return HTMLResponse(content=error_page, status_code=404)

    if get_config().server.aeozdash.port:
        if base_url is None:
            return _aeozdash_unknown_page(request, 404)
        safe_path = _sanitize_redirect_path(path)
        if safe_path is None:
            return _aeozdash_unknown_page(request, 404)
        # Append an encoded path to the selected base so the request cannot supply URL delimiters.
        url = f"{base_url}/" + quote(safe_path, safe="/")
        return RedirectResponse(url=url, status_code=303)

    # Redirect the root URL to the site map
    return RedirectResponse(url=_docs_url(request), status_code=303)


def setup_eos_config(config_eos: ConfigEOS) -> None:
    """Set up logging and the server address defaults from the configuration.

    Called once per process that serves the app: by ``run_eos()``, and by the
    app's lifespan in the worker process of uvicorn's auto-reload.

    Args:
        config_eos: The EOS configuration of this process.

    Raises:
        RuntimeError: If no server port is set after applying the defaults.
    """
    # Set logging to what is in config
    logger.remove()
    logging_track_config(config_eos, "logging", None, None)

    # Make logger track logging changes in config
    config_eos.track_nested_value("/logging", logging_track_config)

    # Ensure host and port config settings are at least set to default values
    if config_eos.server.aeoz.host is None:
        config_eos.set_nested_value("server/aeoz/host", get_default_host())
    if config_eos.server.aeoz.port is None:
        config_eos.set_nested_value("server/aeoz/port", 8603)

    if config_eos.server.aeoz.port is None:  # make mypy happy
        raise RuntimeError("server.aeoz.port is None despite default setup")

    if config_eos.server.aeozdash.host is None:
        config_eos.set_nested_value("server/aeozdash/host", config_eos.server.aeoz.host)
    if config_eos.server.aeozdash.port is None:
        config_eos.set_nested_value("server/aeozdash/port", config_eos.server.aeoz.port + 1)


def _startup_config() -> ConfigEOS:
    """Load secrets before creating the configuration and dropping privileges."""
    logging_until_configured()
    names = load_secret_files() + load_addon_options()
    config = get_config(init=True)
    setup_eos_config(config)
    config.log_overridden_file_secrets()
    config.log_unknown_environment(names)
    return config


def run_eos() -> None:
    """Run the AEOZ application with the specified configurations.

    Starts the AEOZ application using the Uvicorn ASGI server. Logs an error and exits if
    binding to the host and port fails.

    Returns:
        None
    """
    config_eos = _startup_config()
    _, unknown_arguments = cli_parse_args()
    if unknown_arguments:
        logger.warning(f"Unknown command line arguments ignored: {' '.join(unknown_arguments)}")
    if config_eos.server.aeoz.port is None:  # make mypy happy
        raise RuntimeError("server.aeoz.port is None despite default setup")

    # Switch data directories ownership to user
    fix_data_directories_permissions(run_as_user=config_eos.server.aeoz.run_as_user)

    # Switch privileges to run_as_user
    switch_user(run_as_user=config_eos.server.aeoz.run_as_user)

    # Publish the effective startup port for the lightweight container probe.
    publish_port(config_eos.server.aeoz.port)

    # Init the other singletons (besides config_eos)
    singletons_init()

    # Wait for the port of the AEOZ application to be free - e.g. in case of restart
    wait_for_port_free(
        config_eos.server.aeoz.port, timeout=120, waiting_app_name="AEOZ application"
    )

    # Normalize log_level to uvicorn log level
    VALID_UVICORN_LEVELS = {"critical", "error", "warning", "info", "debug", "trace"}
    uv_log_level = effective_console_level(config_eos).lower()
    if uv_log_level == "none":
        uv_log_level = "critical"  # effectively disables logging
    elif uv_log_level not in VALID_UVICORN_LEVELS:
        uv_log_level = "info"  # fallback

    logger.info(
        f"Starting AEOZ application on {config_eos.server.aeoz.host}:{config_eos.server.aeoz.port}"
    )
    if config_eos.server.aeoz.startup_aeozdash:
        logger.info(
            f"AEOZdash will be available at {config_eos.server.aeozdash.host}:{config_eos.server.aeozdash.port}"
        )

    end_main_process_on_stop()

    try:
        # Let uvicorn run the fastAPI app
        uvicorn.run(
            "aeoz.applications.aeoz.main:app",
            host=str(config_eos.server.aeoz.host),
            port=config_eos.server.aeoz.port,
            log_level=uv_log_level,
            log_config=uvicorn_log_config(uv_log_level),
            access_log=True,  # Fix server access logging to True
            reload=bool(config_eos.server.aeoz.reload),
            proxy_headers=True,
            forwarded_allow_ips="*",
            # Do not wait for a running optimization without end: the state is saved afterwards.
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
        )
    except Exception as e:
        logger.exception("Failed to start uvicorn server.")
        raise e


def main() -> None:
    """Start the AEOZ application with the specified options.

    Command-line Arguments:
    --host (str): Host for the AEOZ application (default: value from config).
    --port (int): Port for the AEOZ application (default: value from config).
    --log_level (str): Log level for the server console. Options: "critical", "error", "warning", "info", "debug", "trace" (default: "info").
    --reload (bool): Enable or disable auto-reload. Useful for development. Options: True or False (default: False).
    """
    try:
        run_eos()
    except Exception as ex:
        error_msg = f"Failed to run the AEOZ application: {ex}"
        logger.error(error_msg)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
