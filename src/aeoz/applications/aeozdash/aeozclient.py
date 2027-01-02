"""AEOZ application client of AEOZdash.

AEOZdash is a client of the AEOZ application: everything it shows or changes, it gets from or
sends to the EOS REST API of the AEOZ application. This module is the one place that knows how:
the address, the REST paths, the timeouts, the JSON shapes and the error modes. Pages call
methods named after what they need and get Pydantic models or plain JSON values back, or an
``AeozClientError`` they can show.

The requests go through a transport, an object with the ``request`` method of
``requests.Session``. AEOZdash sends them with ``requests``; tests use a ``TestClient`` on the
REST routes of the AEOZ application, so they cover the client and the API together.
"""

import math
import threading
from dataclasses import dataclass, replace
from typing import Any, Callable, Optional, Protocol, TypeVar, Union
from urllib.parse import quote
from uuid import UUID

import httpx
import requests
from loguru import logger

from aeoz.adapter.controllers.controldiagnostics import DiagnosticView
from aeoz.config.config import SettingsEOS
from aeoz.config.readiness import ConfigReadiness
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.core.emsrunlog import NO_RUN_LOG_TITLE, RunLog, RunLogSummary
from aeoz.core.pydantic import PydanticDateTimeSeries, ValidationError
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.utils.datetimeutil import DateTime, to_datetime

T = TypeVar("T")

#: Seconds to wait for an answer of the AEOZ application.
DEFAULT_TIMEOUT_S = 10.0
#: Seconds to wait for the removal of old database records.
VACUUM_TIMEOUT_S = 30.0
#: Problems of a device discovery that are shown with their title: unknown method, invalid
#: hints, a discovery job already running.
DISCOVERY_PROBLEMS = (404, 409, 422)

#: Kinds of the pvlib CEC databases of the AEOZ application.
CEC_KINDS = ("modules", "inverters")


class AeozTransport(Protocol):
    """Sends a request to the AEOZ application, like ``requests.Session.request``."""

    def request(self, method: str, url: str, *, timeout: float, **kwargs: Any) -> Any:
        """Send the request and return the response.

        Args:
            method: HTTP method.
            url: Full URL of the request.
            timeout: Seconds to wait for the answer.
            **kwargs: Further arguments of ``requests.request``, e.g. ``json`` or ``headers``.

        The response has ``status_code``, ``headers``, ``content``, ``text`` and ``json()``.
        """
        ...


class RequestsTransport:
    """Transport that sends every request on its own with ``requests``.

    No session is shared, so the pages may use the client from several threads at once.
    """

    def request(self, method: str, url: str, *, timeout: float, **kwargs: Any) -> Any:
        """Send the request and return the response of ``requests``."""
        return requests.request(method, url, timeout=timeout, **kwargs)


class AeozClientError(Exception):
    """The AEOZ application could not be used.

    The message tells what went wrong and may be shown as it is.

    Attributes:
        status_code: The HTTP status of the answer; None if the AEOZ application did not answer
            in time, could not be reached, or answered something that is not valid.
        detail: The reason given by the AEOZ application, or the cause of the failure.
    """

    def __init__(self, message: str, status_code: Optional[int] = None, detail: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class AeozConfigChanged(AeozClientError):
    """A configuration value was changed elsewhere since it was read; nothing was changed."""


def response_detail(response: Any) -> str:
    """Reason of an error answer of the AEOZ application, for people.

    Args:
        response: The answer.

    Returns:
        The ``detail`` of the JSON body, the messages of a request validation error, or the
        text of a body that is not JSON.
    """
    try:
        body = response.json()
    except ValueError:
        return str(getattr(response, "text", ""))
    if not isinstance(body, dict):
        return str(body)
    detail = body.get("detail", body.get("title", ""))
    if isinstance(detail, list):  # FastAPI request validation errors
        detail = "; ".join(
            str(item.get("msg", item)) if isinstance(item, dict) else str(item) for item in detail
        )
    return str(detail)


def _problem_title(response: Any) -> Optional[str]:
    """Title of the problem details of an answer, None if it has none."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("title") if isinstance(body, dict) else None


def _discovery_problem_detail(response: Any) -> str:
    """Title, detail and invalid hints of a refused device discovery, for people.

    Args:
        response: The error answer; a 422 problem has the validation ``errors`` of the hints.

    Returns:
        ``<title>: <detail>``, for a 422 followed by ``(<loc>: <msg>; ...)``, e.g.
        ``(duration_s: Input should be less than or equal to 10)``.
    """
    detail = response_detail(response)
    title = _problem_title(response)
    if title and title != detail:
        detail = f"{title}: {detail}"
    try:
        errors = response.json().get("errors")
    except (ValueError, AttributeError):
        errors = None
    if isinstance(errors, list):
        fields = [
            f"{'.'.join(str(part) for part in error['loc'])}: {error.get('msg', '')}"
            for error in errors
            if isinstance(error, dict) and isinstance(error.get("loc"), (list, tuple))
        ]
        if fields:
            detail = f"{detail} ({'; '.join(fields)})"
    return detail


@dataclass(frozen=True)
class AeozSnapshot:
    """What AEOZdash knows about the AEOZ application at one moment.

    Attributes:
        health: Health of the AEOZ application, e.g. ``status`` and ``energy-management``.
        config: The whole configuration.
        solution: Solution of the latest optimization run.
        plan: The energy management plan of the latest run.
        refreshed_at: When configuration, solution and plan were read, in UTC.
    """

    health: dict[str, Any]
    config: SettingsEOS
    solution: OptimizationSolution
    plan: EnergyManagementPlan
    refreshed_at: DateTime

    @property
    def last_run_datetime(self) -> Optional[str]:
        """Time of the latest energy management run, as given by the health; None before one."""
        return last_run_datetime(self.health)


def last_run_datetime(health: dict[str, Any]) -> Optional[str]:
    """Time of the latest energy management run in a health answer, None if there was none."""
    energy_management = health.get("energy-management")
    if not isinstance(energy_management, dict):
        return None
    value = energy_management.get("last_run_datetime")
    return None if value is None else str(value)


def _part(what: str, read: Callable[[], T]) -> T:
    """Read one part of a snapshot; an error names the part.

    Args:
        what: Name of the part, for people.
        read: Reads the part.
    """
    try:
        return read()
    except AeozClientError as exc:
        raise AeozClientError(
            f"Can not retrieve the {what}: {exc}", status_code=exc.status_code, detail=exc.detail
        ) from exc


def config_path(key: str) -> str:
    """REST path of a configuration value below ``/v1/config``, from its name.

    Args:
        key: The name of the value, with ``.`` or ``/`` between the parts, e.g.
            ``general.timezone``.
    """
    return key.replace(".", "/").strip("/")


class AeozClient:
    """Client of the AEOZ application, used by all AEOZdash pages.

    Every method raises ``AeozClientError`` if the AEOZ application cannot be reached,
    does not answer in time, answers with an error or answers something that is not valid,
    unless its documentation tells otherwise.

    Args:
        host: Host name or IP address of the AEOZ application.
        port: Port of the AEOZ application.
        transport: Sends the requests; a ``RequestsTransport`` if not given.
    """

    def __init__(
        self, host: str, port: Union[int, str], transport: Optional[AeozTransport] = None
    ) -> None:
        self.host = str(host)
        self.port = int(port)
        self._transport: AeozTransport = transport if transport is not None else RequestsTransport()
        self._cec_names: dict[str, tuple[str, ...]] = {}
        self._cec_lock = threading.Lock()
        self._snapshot: Optional[AeozSnapshot] = None
        self._snapshot_lock = threading.Lock()

    @property
    def base_url(self) -> str:
        """URL of the AEOZ application."""
        return f"http://{self.host}:{self.port}"

    def __repr__(self) -> str:
        """Name the client by the URL of the AEOZ application."""
        return f"AeozClient({self.base_url})"

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------

    def _send(
        self,
        method: str,
        path: str,
        *,
        timeout: float = DEFAULT_TIMEOUT_S,
        ok: tuple[int, ...] = (),
        **kwargs: Any,
    ) -> Any:
        """Send a request and return the answer.

        Args:
            method: HTTP method.
            path: Path of the REST endpoint, from ``/v1``.
            timeout: Seconds to wait for the answer.
            ok: Error statuses the caller handles itself.
            **kwargs: ``params``, ``json`` or ``headers`` of the request.

        Raises:
            AeozClientError: Not reachable, no answer in time, or an error status not in ``ok``.
        """
        url = f"{self.base_url}{path}"
        try:
            response = self._transport.request(method, url, timeout=timeout, **kwargs)
        except (requests.exceptions.RequestException, httpx.TransportError, OSError) as exc:
            raise AeozClientError(
                f"AEOZ application not reachable: {exc}", detail=str(exc)
            ) from exc
        if response.status_code >= 400 and response.status_code not in ok:
            detail = response_detail(response)
            raise AeozClientError(
                f"{response.status_code}: {detail}", status_code=response.status_code, detail=detail
            )
        return response

    @staticmethod
    def _json(response: Any) -> Any:
        """Decoded JSON body of an answer."""
        try:
            return response.json()
        except ValueError as exc:
            raise AeozClientError(
                f"AEOZ application answered no JSON: {exc}", detail=str(exc)
            ) from exc

    @staticmethod
    def _model(model: Any, value: Any) -> Any:
        """Validate a JSON value as a model."""
        try:
            return model.model_validate(value)
        except ValidationError as exc:
            raise AeozClientError(
                f"AEOZ application answered an invalid {model.__name__}: {exc}", detail=str(exc)
            ) from exc

    def _settings(self, response: Any) -> SettingsEOS:
        """The configuration in the answer to a change, as settings.

        The snapshot takes it over, so the next snapshot shows the change without reading the
        configuration again.
        """
        settings = self._model(SettingsEOS, self._json(response))
        with self._snapshot_lock:
            if self._snapshot is not None:
                self._snapshot = replace(self._snapshot, config=settings)
        return settings

    def _get(self, path: str, **kwargs: Any) -> Any:
        """Decoded JSON answer of a GET request."""
        return self._json(self._send("GET", path, **kwargs))

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    def health(self) -> dict[str, Any]:
        """Health of the AEOZ application, e.g. ``status`` and ``energy-management``."""
        return self._get("/v1/health")

    # ------------------------------------------------------------------
    # Home Assistant
    # ------------------------------------------------------------------

    def homeassistant_location(self) -> dict[str, Any]:
        """Home coordinates Home Assistant knows, ``latitude`` and ``longitude``.

        The AEOZ application only reads them; the configuration stays unchanged.

        Raises:
            AeozClientError: Not reachable, or an error status, e.g. 503 without Home Assistant
                access or 502 without valid coordinates from Home Assistant.
        """
        return self._get("/v1/homeassistant/location")

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def config(self) -> dict[str, Any]:
        """The whole configuration, as JSON."""
        return self._get("/v1/config")

    def settings(self) -> SettingsEOS:
        """The whole configuration, as settings."""
        return self._model(SettingsEOS, self.config())

    def config_value(self, key: str) -> Any:
        """One configuration value, as JSON.

        Args:
            key: Name of the value, e.g. ``general.timezone``.
        """
        return self._get(f"/v1/config/{config_path(key)}")

    def set_config(self, key: str, value: Any) -> SettingsEOS:
        """Set one configuration value, whatever it is now.

        Args:
            key: Name of the value.
            value: The new value, as JSON.

        Returns:
            The whole configuration after the change.
        """
        return self._settings(self._send("PUT", f"/v1/config/{config_path(key)}", json=value))

    def change_config(self, key: str, change: Callable[[Any], Any]) -> SettingsEOS:
        """Change one configuration value from its current value, if nothing changed it meanwhile.

        Reads the value with its ``ETag``, lets ``change`` make the new value from it and sets the
        new value only if the value still has that ``ETag``.

        Args:
            key: Name of the value.
            change: Makes the new value from the current one. It may raise
                ``AeozConfigChanged`` if the current value is not the one it expects.

        Returns:
            The whole configuration after the change.

        Raises:
            AeozConfigChanged: The value was changed elsewhere; nothing was changed.
            AeozClientError: Also if the AEOZ application can not change values safely, as it
                gives no ``ETag``.
        """
        path = f"/v1/config/{config_path(key)}"
        response = self._send("GET", path)
        tag = response.headers.get("ETag")
        if not tag:
            raise AeozClientError(
                "The AEOZ application can not change it safely, update the AEOZ application."
            )
        value = change(self._json(response))
        response = self._send("PUT", path, json=value, headers={"If-Match": tag}, ok=(412,))
        if response.status_code == 412:
            raise AeozConfigChanged(
                "It was changed meanwhile, nothing was changed. Check it and try again.",
                status_code=412,
                detail=response_detail(response),
            )
        return self._settings(response)

    def update_config(self, settings: dict[str, Any]) -> SettingsEOS:
        """Write several configuration values in one change; all others keep their values.

        Args:
            settings: The values to write, nested by section, e.g.
                ``{"general": {"latitude": 48.1, "longitude": 11.6}}``.

        Returns:
            The whole configuration after the change.
        """
        return self._settings(self._send("PUT", "/v1/config", json=settings))

    def replace_config(self, config: dict[str, Any]) -> SettingsEOS:
        """Replace the whole configuration, e.g. by an imported one.

        Returns:
            The configuration after the change.
        """
        return self._settings(self._send("PUT", "/v1/config", json=config))

    def restore_config(self, config: dict[str, Any]) -> dict[str, Any]:
        """Replace the configuration from an uploaded backup and return restore details."""
        return self._json(self._send("PUT", "/v1/config/restore", json=config))

    def config_export(self, *, secrets: bool = False, password: Optional[str] = None) -> Any:
        """Download a shareable or full configuration backup from the AEOZ application."""
        path = "/v1/config/export/secrets" if secrets else "/v1/config/export"
        if password is None:
            return self._send("GET", path)
        return self._send("POST", path, json={"password": password})

    def save_config_file(self) -> str:
        """Save the configuration to the configuration file of the AEOZ application.

        Returns:
            Path of the configuration file on the host of the AEOZ application. The settings
            of AEOZdash can not give it: it is computed where the configuration lives.

        Raises:
            AeozClientError: Also if the answer names no configuration file.
        """
        config = self._json(self._send("PUT", "/v1/config/file"))
        general = config.get("general") if isinstance(config, dict) else None
        path = general.get("config_file_path") if isinstance(general, dict) else None
        if not path:
            raise AeozClientError(
                "The AEOZ application named no configuration file.", detail=str(config)
            )
        return str(path)

    def config_backups(self) -> dict[str, Any]:
        """Metadata of the configuration backups, by backup id."""
        return self._get("/v1/config/backup")

    def revert_config(self, backup_id: str) -> SettingsEOS:
        """Revert the configuration to a backup.

        Returns:
            The configuration after the change.
        """
        return self._settings(
            self._send("PUT", "/v1/config/revert", params={"backup_id": backup_id})
        )

    def config_readiness(self) -> ConfigReadiness:
        """What is still to do in the configuration, by area."""
        return self._model(ConfigReadiness, self._get("/v1/config/readiness"))

    # ------------------------------------------------------------------
    # Administration
    # ------------------------------------------------------------------

    def clear_cache(self) -> None:
        """Remove all cache files."""
        self._send("POST", "/v1/admin/cache/clear")

    def clear_expired_cache(self) -> None:
        """Remove the expired cache files."""
        self._send("POST", "/v1/admin/cache/clear-expired")

    def vacuum_database(self) -> None:
        """Remove old records from the database."""
        self._send("POST", "/v1/admin/database/vacuum", timeout=VACUUM_TIMEOUT_S)

    # ------------------------------------------------------------------
    # Energy management
    # ------------------------------------------------------------------

    def solution(self) -> OptimizationSolution:
        """Solution of the latest optimization run."""
        return self._model(
            OptimizationSolution, self._get("/v1/energy-management/optimization/solution")
        )

    def plan(self) -> EnergyManagementPlan:
        """The current energy management plan."""
        return self._model(EnergyManagementPlan, self._get("/v1/energy-management/plan"))

    def snapshot(self) -> AeozSnapshot:
        """What the AEOZ application knows now: health, configuration, solution and plan.

        The health is read on every call. Configuration, solution and plan are read again only
        when the latest energy management run changed since they were read, or while there was
        no run yet; a configuration change through this client is taken over from its answer.
        Concurrent calls read them once.

        Raises:
            AeozClientError: The AEOZ application does not answer, or one of the parts can not
                be read; the message names the part.
        """
        health = self.health()
        last_run = last_run_datetime(health)
        with self._snapshot_lock:
            cached = self._snapshot
            if cached is not None and last_run is not None and cached.last_run_datetime == last_run:
                cached = replace(cached, health=health)
                self._snapshot = cached
                return cached
            self._snapshot = AeozSnapshot(
                health=health,
                config=_part("configuration", self.settings),
                solution=_part("optimization solution", self.solution),
                plan=_part("plan", self.plan),
                refreshed_at=to_datetime(in_timezone="UTC"),
            )
            return self._snapshot

    def run_log(self, mode: Optional[EnergyManagementMode] = None) -> Optional[RunLog]:
        """Run log of the latest run of the mode, or of any mode; None while there is none."""
        params = None if mode is None else {"mode": mode.value}
        response = self._send("GET", "/v1/energy-management/run-log", ok=(404,), params=params)
        if response.status_code == 404:
            if _problem_title(response) == NO_RUN_LOG_TITLE:
                return None
            detail = response_detail(response)
            raise AeozClientError(f"404: {detail}", status_code=404, detail=detail)
        return self._model(RunLog, self._json(response))

    def run_logs(self) -> list[RunLogSummary]:
        """Summaries of the saved run logs, newest first."""
        values = self._get("/v1/energy-management/run-logs")
        if not isinstance(values, list):
            raise AeozClientError(
                "AEOZ application answered an invalid list of run logs",
                detail=str(values)[:200],
            )
        return [self._model(RunLogSummary, value) for value in values]

    def saved_run_log(self, run_id: UUID) -> Optional[bytes]:
        """Saved run log of a run, exactly as the AEOZ application saved it; None if not saved."""
        response = self._send("GET", f"/v1/energy-management/run-logs/{run_id}", ok=(404,))
        if response.status_code == 404:
            if _problem_title(response) == NO_RUN_LOG_TITLE:
                return None
            detail = response_detail(response)
            raise AeozClientError(f"404: {detail}", status_code=404, detail=detail)
        return bytes(response.content)

    # ------------------------------------------------------------------
    # Predictions
    # ------------------------------------------------------------------

    def prediction_keys(self) -> list[str]:
        """Keys of the available prediction series."""
        return list(self._get("/v1/prediction/keys"))

    def prediction_series(
        self, key: str, interval: str, resample_method: str, fill_method: str
    ) -> Optional[PydanticDateTimeSeries]:
        """A prediction series resampled to an interval.

        Args:
            key: Key of the series.
            interval: Interval of the resampled series, e.g. ``15 minutes``.
            resample_method: How to combine values within an interval, e.g. ``mean``.
            fill_method: How to fill missing values, e.g. ``linear``.

        Returns:
            The series, or None if there is no series of the key (any more).
        """
        params = {
            "key": key,
            "interval": interval,
            "processing": "resampled",
            "resample_method": resample_method,
            "fill_method": fill_method,
        }
        response = self._send("GET", "/v1/prediction/series", params=params, ok=(404,))
        if response.status_code == 404:
            return None
        return self._model(PydanticDateTimeSeries, self._json(response))

    def pvlib_cec_names(self, kind: str) -> tuple[str, ...]:
        """Names of the pvlib CEC database of PV modules or inverters.

        Names are cached for the process. A change through this client invalidates the module
        names cache; inverter names remain fixed for the process.

        Args:
            kind: ``modules`` or ``inverters``.
        """
        if kind not in CEC_KINDS:
            raise ValueError(f"Unknown CEC database: {kind}")
        with self._cec_lock:
            if kind not in self._cec_names:
                data = self._get(f"/v1/prediction/pvforecast/pvlib/{kind}")
                self._cec_names[kind] = tuple(data)
                logger.info(f"Fetched CEC {kind}")
            return self._cec_names[kind]

    def pvlib_module_search(
        self,
        query: str = "",
        limit: int = 20,
        *,
        technology: str | None = None,
        min_power_w: float | None = None,
        max_power_w: float | None = None,
        min_width_m: float | None = None,
        max_width_m: float | None = None,
        min_length_m: float | None = None,
        max_length_m: float | None = None,
        min_n_s: int | None = None,
        max_n_s: int | None = None,
    ) -> list[dict[str, Any]]:
        """Search packaged and local CEC module entries by name and module values.

        Args:
            query: Optional manufacturer or model text to search.
            limit: Maximum number of matches.
            technology: Optional CEC technology name.
            min_power_w: Inclusive rated-power lower bound in watts.
            max_power_w: Inclusive rated-power upper bound in watts.
            min_width_m: Inclusive module-width lower bound in meters.
            max_width_m: Inclusive module-width upper bound in meters.
            min_length_m: Inclusive module-length lower bound in meters.
            max_length_m: Inclusive module-length upper bound in meters.
            min_n_s: Inclusive lower bound for cells in series.
            max_n_s: Inclusive upper bound for cells in series.
        """
        params: dict[str, Any] = {"query": query, "limit": limit}
        filters = {
            "technology": technology,
            "min_power_w": min_power_w,
            "max_power_w": max_power_w,
            "min_width_m": min_width_m,
            "max_width_m": max_width_m,
            "min_length_m": min_length_m,
            "max_length_m": max_length_m,
            "min_n_s": min_n_s,
            "max_n_s": max_n_s,
        }
        params.update({name: value for name, value in filters.items() if value is not None})
        return self._get(
            "/v1/prediction/pvforecast/pvlib/modules/search",
            params=params,
        )

    def pvlib_module_search_options(self) -> dict[str, list[float] | list[int]]:
        """Return available module dimension and series-cell values for search filters."""
        return self._get("/v1/prediction/pvforecast/pvlib/modules/search/options")

    def pvlib_module(self, identifier: str) -> dict[str, Any]:
        """Rated power and pvlib eligibility of one packaged or local CEC module."""
        return self._get(f"/v1/prediction/pvforecast/pvlib/modules/{quote(identifier, safe='')}")

    def _invalidate_cec_module_names(self) -> None:
        """Drop the cached module list after or before a local module mutation."""
        with self._cec_lock:
            self._cec_names.pop("modules", None)

    def local_pv_modules(self) -> list[dict[str, Any]]:
        """Return module entries saved in this AEOZ application's local extension."""
        return self._get("/v1/prediction/pvforecast/pvlib/modules/local")

    def save_local_pv_module(self, document: dict[str, Any]) -> dict[str, Any]:
        """Add a module entry to this AEOZ application's local extension."""
        self._invalidate_cec_module_names()
        try:
            return self._json(
                self._send("POST", "/v1/prediction/pvforecast/pvlib/modules/local", json=document)
            )
        finally:
            self._invalidate_cec_module_names()

    def update_local_pv_module(self, identifier: str, document: dict[str, Any]) -> dict[str, Any]:
        """Update a module entry in this AEOZ application's local extension."""
        self._invalidate_cec_module_names()
        try:
            return self._json(
                self._send(
                    "PUT",
                    f"/v1/prediction/pvforecast/pvlib/modules/local/{quote(identifier, safe='')}",
                    json=document,
                )
            )
        finally:
            self._invalidate_cec_module_names()

    def delete_local_pv_module(self, identifier: str) -> dict[str, Any]:
        """Delete a module entry from this AEOZ application's local extension."""
        self._invalidate_cec_module_names()
        try:
            return self._json(
                self._send(
                    "DELETE",
                    f"/v1/prediction/pvforecast/pvlib/modules/local/{quote(identifier, safe='')}",
                )
            )
        finally:
            self._invalidate_cec_module_names()

    # ------------------------------------------------------------------
    # Device control
    # ------------------------------------------------------------------

    def controllers(self) -> list[dict[str, Any]]:
        """The configured device controllers, as JSON."""
        return self._get("/v1/control")

    def discovery_methods(self) -> list[dict[str, Any]]:
        """Device discovery methods with the JSON schema and the defaults of their hints."""
        return self._get("/v1/control/discovery/methods")

    def _discovery_send(self, method: str, path: str, **kwargs: Any) -> Any:
        """Send a discovery request; its problems become an ``AeozClientError`` with their title."""
        response = self._send(method, path, ok=DISCOVERY_PROBLEMS, **kwargs)
        if response.status_code in DISCOVERY_PROBLEMS:
            detail = _discovery_problem_detail(response)
            raise AeozClientError(
                f"{response.status_code}: {detail}",
                status_code=response.status_code,
                detail=detail,
            )
        return self._json(response)

    def discovery_estimate(self, methods: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """How long a discovery job with these methods and hints would take; starts nothing.

        Args:
            methods: Hints by discovery method id; empty: every method with its default hints.

        Returns:
            ``methods`` (``method_id``, ``estimate_s``, fastest first) and ``estimate_s``.
        """
        return self._discovery_send(
            "POST", "/v1/control/discovery/estimate", json={"methods": methods}
        )

    def start_discovery_job(self, methods: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Start a discovery job in the AEOZ application; nothing is written to a device.

        Args:
            methods: Hints by discovery method id; empty: every method with its default hints.

        Returns:
            The state of the job, as ``GET /v1/control/discovery/job`` answers.

        Raises:
            AeozClientError: Also with status 409 while a discovery job runs.
        """
        return self._discovery_send("POST", "/v1/control/discovery/job", json={"methods": methods})

    def discovery_job(self) -> Optional[dict[str, Any]]:
        """The running discovery job, else the last one; None if none ran yet."""
        response = self._send("GET", "/v1/control/discovery/job", ok=(404,))
        return None if response.status_code == 404 else self._json(response)

    def cancel_discovery_job(self) -> Optional[dict[str, Any]]:
        """Cancel the running discovery job; None if none is running."""
        response = self._send("DELETE", "/v1/control/discovery/job", ok=(404,))
        return None if response.status_code == 404 else self._json(response)

    def discovery_report(self, method_id: str) -> Optional[dict[str, Any]]:
        """What the searches of a discovery method found so far, or None if it has no report."""
        response = self._send(
            "GET", f"/v1/control/discovery/{quote(method_id, safe=':')}/report", ok=(404,)
        )
        return None if response.status_code == 404 else self._json(response)

    def clear_discovery_report(self, method_id: str) -> None:
        """Clear the report of a discovery method."""
        self._send("DELETE", f"/v1/control/discovery/{quote(method_id, safe=':')}/report")

    def controller_types(self) -> list[dict[str, Any]]:
        """Descriptions of the known controller types, as JSON."""
        return self._get("/v1/control/types")

    def controller_type_picture(self, controller_type: str) -> Optional[tuple[bytes, str]]:
        """Device picture of a controller type, as cached by the AEOZ application.

        Args:
            controller_type: The controller type, e.g. ``sma:energy-meter``.

        Returns:
            The picture and its media type in lower case, or None if there is none. Never
            raises: a missing picture is not an error.
        """
        try:
            response = self._send(
                "GET", f"/v1/control/types/{quote(controller_type, safe='')}/image"
            )
        except AeozClientError as exc:
            logger.debug(f"Device picture of '{controller_type}' not available: {exc}")
            return None
        if response.status_code != 200:
            return None
        media_type = str(response.headers.get("content-type", "")).split(";")[0].strip().lower()
        return response.content, media_type

    def map_tile(self, zoom: int, x: int, y: int, source: str = "street") -> tuple[bytes, str]:
        """Return a map tile cached by the AEOZ application.

        Args:
            zoom: Tile zoom level.
            x: Horizontal tile coordinate.
            y: Vertical tile coordinate.
            source: Tile source name (``street`` or ``aerial``).

        Returns:
            Tile bytes and media type.

        Raises:
            AeozClientError: The AEOZ application or its configured tile source could not provide
                the requested tile.
        """
        path = f"/v1/location/map/tiles/{zoom}/{x}/{y}"
        if source == "aerial":
            path = f"/v1/location/map/tiles/aerial/{zoom}/{x}/{y}"
        elif source != "street":
            raise AeozClientError("Unsupported map tile source")
        response = self._send("GET", path, timeout=20.0)
        media_type = str(response.headers.get("content-type", "")).split(";", 1)[0].strip().lower()
        if media_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise AeozClientError("AEOZ application answered an unsupported map tile")
        return response.content, media_type

    def roof_data(
        self,
        latitude: float,
        longitude: float,
        source: str,
        *,
        force_update: bool = False,
    ) -> list[dict[str, Any]]:
        """Return roof candidates through the AEOZ location API.

        Args:
            latitude: WGS84 latitude in decimal degrees.
            longitude: WGS84 longitude in decimal degrees.
            source: ``"bavaria"`` or ``"osm"``.
            force_update: Whether to bypass the AEOZ application's cache.

        Returns:
            Roof candidate records with orientation and optional 3D geometry.

        Raises:
            AeozClientError: The API or public roof data source could not provide candidates.
        """
        if source not in {"bavaria", "osm"}:
            raise AeozClientError("Unsupported roof data source")
        result = self._get(
            "/v1/location/roof-data",
            params={
                "latitude": latitude,
                "longitude": longitude,
                "source": source,
                "force_update": force_update,
            },
            timeout=90.0,
        )
        if not isinstance(result, list) or not all(isinstance(item, dict) for item in result):
            raise AeozClientError("AEOZ application answered invalid roof data")
        return result

    def magnetic_declination(self, latitude: float, longitude: float) -> float:
        """Return NOAA magnetic declination through the AEOZ location API.

        Args:
            latitude: WGS84 latitude in decimal degrees.
            longitude: WGS84 longitude in decimal degrees.

        Returns:
            Magnetic declination in degrees, east-positive.

        Raises:
            AeozClientError: The AEOZ application or NOAA could not provide a valid value.
        """
        result = self._get(
            "/v1/location/magnetic-declination",
            params={"latitude": latitude, "longitude": longitude},
            timeout=15.0,
        )
        try:
            declination = float(result["declination"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise AeozClientError("AEOZ application answered invalid magnetic declination") from exc
        if not math.isfinite(declination) or not -180 <= declination <= 180:
            raise AeozClientError("AEOZ application answered invalid magnetic declination")
        return declination

    def controller_status(self, device_id: str) -> dict[str, Any]:
        """Status of a device controller, as JSON."""
        return self._get(f"/v1/control/{quote(device_id, safe='')}/status")

    def controller_diagnostics(self, device_id: str, max_points: int) -> DiagnosticView:
        """Diagnostic series of a device controller.

        Args:
            device_id: Id of the device.
            max_points: Maximum number of points per series.
        """
        return self._model(
            DiagnosticView,
            self._get(
                f"/v1/control/{quote(device_id, safe='')}/diagnostics",
                params={"max_points": max_points},
            ),
        )

    def controller_events(self, device_id: str, limit: int) -> list[dict[str, Any]]:
        """Latest diagnostic events of a device controller, as JSON.

        Args:
            device_id: Id of the device.
            limit: Maximum number of events.
        """
        return self._get(f"/v1/control/{quote(device_id, safe='')}/events", params={"limit": limit})

    # ------------------------------------------------------------------
    # Device profiles
    # ------------------------------------------------------------------

    @staticmethod
    def _profile_path(kind: str, name: Optional[str] = None) -> str:
        path = f"/v1/profile/{kind}"
        return path if name is None else f"{path}/{quote(name, safe='')}"

    def profiles(self, kind: str) -> list[dict[str, Any]]:
        """Entries of the device profiles of a kind, as JSON.

        Args:
            kind: Kind of the profiles, e.g. ``battery``.
        """
        return self._get(self._profile_path(kind))

    def profile(self, kind: str, name: str) -> dict[str, Any]:
        """Document of a device profile, as JSON."""
        return self._get(self._profile_path(kind, name))

    def save_profile(self, kind: str, name: str, document: Any) -> Any:
        """Store the document of a device profile.

        Returns:
            The entry of the stored profile, as JSON.
        """
        return self._json(self._send("PUT", self._profile_path(kind, name), json=document))

    def delete_profile(self, kind: str, name: str) -> Optional[dict[str, Any]]:
        """Delete a device profile of the user.

        Returns:
            The entry of the packaged profile that takes its place, or None if there is none.
        """
        return self._json(self._send("DELETE", self._profile_path(kind, name)))
