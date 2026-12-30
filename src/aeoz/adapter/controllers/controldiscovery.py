"""Device discovery: find devices on the network and propose settings for their configuration.

A discovery method speaks one protocol, e.g. ``sma:speedwire``. It looks for devices for a bounded
time, guided by discovery hints, and reports every found device with zero or more settings
proposals: a controller type and the settings of that controller it can fill in, e.g.
``{"serial": 1900123456}`` for an ``sma:energy-meter``, or the settings of the device in a device
section, e.g. the rated capacity of a battery for ``devices.batteries``. A device without a
proposal is listed for information only.

Discovery only proposes. It never writes to a device, never changes the configuration and never
stops a running controller; the user adds a proposal through the configuration (ADR 0030).

``run_discovery`` runs one method: it completes the hints with the method's defaults, checks every
proposal against the settings class of its controller type or device section, marks the proposals
that match the configuration (a controller by its match keys, a battery and an inverter device
through the controller of the same found device) and hands each checked device to the
``DiscoveryRun``. Methods run in a discovery job, one job at a time (``controldiscoveryjob``,
ADR 0031); the command line tools of the methods run them directly.
"""

import json
import os
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Optional

from loguru import logger

from aeoz.adapter.controllers.controlabc import ControllerBase, ControllerBaseSettings
from aeoz.adapter.controllers.controldiagnostics import json_safe
from aeoz.core.pydantic import (
    ConfigDict,
    Field,
    PydanticBaseModel,
    TypeAdapter,
    ValidationError,
)
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.devices.settings.invertersettings import InverterCommonSettings
from aeoz.utils.datetimeutil import DateTime, to_datetime

#: Longest listening time in seconds (``duration_s``); a run may take up to its ``estimate_s``.
MAX_DURATION_S = 10.0

#: Configuration key of the controllers, the target of a proposal with a controller type.
CONTROLLERS_KEY = "adapter.control.controllers"
#: Device sections a discovery method may propose settings for, with their settings classes.
DEVICE_SECTIONS: Mapping[str, type[PydanticBaseModel]] = MappingProxyType(
    {
        "devices.batteries": BatteriesCommonSettings,
        "devices.inverters": InverterCommonSettings,
    }
)


class DiscoveryUnavailable(RuntimeError):
    """The discovery method cannot run here, e.g. its socket cannot be opened."""


class DiscoveryBusy(RuntimeError):
    """A discovery job is already running."""


class UnknownDiscoveryMethod(LookupError):
    """No discovery method with this id is registered."""


class InvalidHints(ValueError):
    """The hints given for a discovery are invalid.

    Attributes:
        errors: The validation errors with ``loc``, ``msg`` and ``type``, without the rejected
            input, which may be anything the user typed.
        method_id: Id of the discovery method whose hints are invalid.
    """

    def __init__(self, exc: ValidationError, method_id: str) -> None:
        """Keep the errors of the validation of the hints."""
        super().__init__(str(exc))
        self.method_id = method_id
        self.errors: list[dict[str, Any]] = [
            {key: error[key] for key in ("loc", "msg", "type") if key in error}
            for error in json.loads(exc.json(include_url=False))
        ]


@dataclass(frozen=True)
class SettingsProposal:
    """Settings that a discovery method can fill in for a found device, for one configuration list.

    Attributes:
        controller_type: Controller type, e.g. ``"sma:energy-meter"``, for a proposal of a
            controller; None for a device section.
        settings: Settings of that controller type or device, without ``controller_type`` and
            ``device_id``. Partial: never the keys that link entries to each other, such as
            ``grid_power_key`` or ``battery_id``. Nested settings, e.g. ``profile_adjustment``,
            are partial too.
        match_keys: Keys of ``settings`` that identify the device, e.g. ``("serial",)``. A
            configured controller of the same type with equal values is the same device. Device
            sections have none: they match through the controller (``mark_configured``).
        configured_as: Device id of the configured entry that matches; set by ``run_discovery``,
            never by the method.
        config_key: Configuration list the proposal is for: ``CONTROLLERS_KEY`` or a key of
            ``DEVICE_SECTIONS``.
    """

    controller_type: Optional[str]
    settings: Mapping[str, Any]
    match_keys: tuple[str, ...] = ()
    configured_as: Optional[str] = None
    config_key: str = CONTROLLERS_KEY


@dataclass(frozen=True)
class FoundDevice:
    """A device a discovery method found.

    Attributes:
        method_id: Id of the discovery method that found it, e.g. ``"sma:speedwire"``.
        vendor: Vendor name, e.g. ``"SMA"``.
        product: Product name, if known.
        serial: Serial number as the vendor writes it, if known.
        address: Network address the device was seen on, if any.
        proposals: Settings proposals; empty: the device is listed for information only.
        facts: Further information for the user, e.g. ``{"susy_id": "349"}``.
    """

    method_id: str
    vendor: str
    product: Optional[str] = None
    serial: Optional[str] = None
    address: Optional[str] = None
    proposals: tuple[SettingsProposal, ...] = ()
    facts: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True)
class DiscoveryResult:
    """What a discovery found.

    Attributes:
        devices: The found devices.
        notes: Hints for the user, e.g. why nothing may have been found.
    """

    devices: tuple[FoundDevice, ...] = ()
    notes: tuple[str, ...] = ()


class DiscoveryRun:
    """The running discovery of one method: where it reports to, and whether it is to stop.

    The base collects the found devices in ``devices``, e.g. for a command line tool; a discovery
    job reports them as they come. A method calls the methods of its run from the thread that
    runs ``discover``.

    Attributes:
        devices: The devices passed to ``found``, in order.
    """

    def __init__(self, cancel: Optional[threading.Event] = None) -> None:
        """Start a run that stops when ``cancel`` is set.

        Args:
            cancel: Event that asks the run to stop; None: a run that is never cancelled.
        """
        self._cancel = cancel if cancel is not None else threading.Event()
        self.devices: list[FoundDevice] = []

    @property
    def cancel_event(self) -> threading.Event:
        """The event a cancel sets, e.g. to cut a pause short with ``wait``."""
        return self._cancel

    @property
    def cancelled(self) -> bool:
        """Whether the method is to stop: it returns what it found so far, without error."""
        return self._cancel.is_set()

    def found(self, device: FoundDevice) -> None:
        """Report one found device as soon as it is identified."""
        self.devices.append(device)

    def progress(self, phase: str, done: int = 0, total: int = 0) -> None:
        """Tell what the method does, e.g. ``("address scan", 17, 254)``; the base ignores it."""


class DiscoveryHints(PydanticBaseModel):
    """Hints that guide a discovery; each method extends them with its own.

    Shared hints have the same name in every method, e.g. ``interface_ip`` and ``hosts``.
    Unknown hints are rejected, so that a misspelt hint is not silently ignored. Every hint has a
    default (``discovery_registry`` checks it): a run validates only the hints the user gave and
    puts them over ``default_hints``, so a model validator sees the user's hints alone, and state
    derived in ``model_post_init`` or kept in private attributes comes from the defaults: derive
    it from the fields in ``discover``.
    A ``duration_s`` the user gives is always validated against this base field first, so its
    limit holds for every method; a method sets another default in ``default_hints`` and must not
    declare ``duration_s`` again, neither under an alias nor with other constraints.
    """

    model_config = ConfigDict(extra="forbid")

    duration_s: float = Field(
        default=3.0,
        gt=0,
        le=MAX_DURATION_S,
        description="Seconds to look for devices.",
        examples=[3.0],
    )


class DiscoveryMethod(ABC):
    """Base class of a discovery method: finds devices of one protocol.

    A concrete method sets the class attributes and implements ``discover``. It is registered in
    ``DISCOVERY_METHODS`` of ``aeoz.adapter.control``.

    Duties of ``discover``, which ``run_discovery`` cannot check:

    - Report each device once, either to ``run.found`` as soon as it is identified or in the
      result at the end, not both: merge the answers by the identifying value (e.g. the serial,
      else the address); the first answer wins, further addresses go into ``facts``.
    - Propose no settings that link entries to each other (e.g. ``grid_power_key``,
      ``battery_id``); the settings check only knows the fields of the settings class. AEOZdash
      links the proposals of one found device when the user adds them together.
    - Return within ``estimate_s`` (e.g. ``duration_s`` plus socket timeouts), and soon after
      ``run.cancelled`` turns true, with what was found so far. Catch the timeouts of an empty
      search: ``OSError`` means the method cannot run here.

    Attributes:
        METHOD_ID: Id of the method, ``<vendor>:<protocol>``, e.g. ``"sma:speedwire"``.
        DESCRIPTION: One sentence for the user: what the method looks for and how.
        Hints: Hints model of the method.
        CONTROLLER_TYPES: Controller types the method may propose, if it names them itself (see
            ``proposed_controller_types``).
        DEVICE_SECTIONS: Device sections (keys of ``DEVICE_SECTIONS``) the method may propose.
        controllers: The registered controller classes by controller type, for a method that
            takes the types it proposes from the controllers (e.g. ``SUNSPEC_MATCHES``).
    """

    METHOD_ID: ClassVar[str]
    DESCRIPTION: ClassVar[str]
    Hints: ClassVar[type[DiscoveryHints]] = DiscoveryHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = ()
    DEVICE_SECTIONS: ClassVar[tuple[str, ...]] = ()

    def __init__(
        self, controllers: Mapping[str, type[ControllerBase]] = MappingProxyType({})
    ) -> None:
        """Create the method for one discovery.

        Args:
            controllers: The registered controller classes by controller type.
        """
        self.controllers = controllers

    @classmethod
    def proposed_controller_types(
        cls, controllers: Mapping[str, type[ControllerBase]]
    ) -> tuple[str, ...]:
        """Return the controller types the method may propose.

        Args:
            controllers: The registered controller classes by controller type.

        Returns:
            The types; the base implementation returns ``CONTROLLER_TYPES``.
        """
        return cls.CONTROLLER_TYPES

    @classmethod
    def default_hints(cls, configured: Mapping[str, ControllerBaseSettings]) -> DiscoveryHints:
        """Return the hints a discovery starts from.

        Args:
            configured: Configured controller settings by device id, e.g. to take the network
                interface of a configured device.

        Returns:
            The default hints; the base implementation returns the model defaults.
        """
        return cls.Hints()

    @classmethod
    def estimate_s(cls, hints: DiscoveryHints) -> float:
        """Return how long a discovery with these hints takes at most, in seconds.

        A discovery job runs its methods in the order of their estimates and shows the user how
        long it takes.

        Args:
            hints: Complete hints of type ``Hints``.

        Returns:
            The estimate; the base implementation returns ``duration_s`` plus 1 s.
        """
        return float(hints.duration_s) + 1.0

    @abstractmethod
    def discover(self, hints: DiscoveryHints, run: DiscoveryRun) -> DiscoveryResult:
        """Look for devices; blocks for at most ``estimate_s(hints)``.

        Args:
            hints: Validated hints of type ``Hints``.
            run: Where to report found devices and progress; tells when to stop.

        Returns:
            The notes, and the found devices not yet passed to ``run.found``.

        Raises:
            DiscoveryUnavailable: If the method cannot run, e.g. its socket cannot be opened.
        """


def discovery_registry(
    methods: Iterable[type[DiscoveryMethod]], controllers: Mapping[str, type[ControllerBase]]
) -> dict[str, type[DiscoveryMethod]]:
    """Return the discovery methods by id, sorted by id, after checking them.

    Args:
        methods: The registered discovery methods.
        controllers: The registered controller classes by controller type.

    Returns:
        The methods keyed by ``METHOD_ID``.

    Raises:
        ValueError: If two methods share an id, a method names an unknown controller type or
            device section, its ``Hints`` is no ``DiscoveryHints`` or a hint has no default.
    """
    known_types = set(controllers)
    registry: dict[str, type[DiscoveryMethod]] = {}
    for method in methods:
        if method.METHOD_ID in registry:
            raise ValueError(f"Discovery method id {method.METHOD_ID!r} is registered twice.")
        unknown = sorted(set(method.proposed_controller_types(controllers)) - known_types)
        if unknown:
            raise ValueError(
                f"Discovery method {method.METHOD_ID!r} names unknown controller types {unknown}."
            )
        unknown = sorted(set(method.DEVICE_SECTIONS) - set(DEVICE_SECTIONS))
        if unknown:
            raise ValueError(
                f"Discovery method {method.METHOD_ID!r} names unknown device sections {unknown}."
            )
        if not (isinstance(method.Hints, type) and issubclass(method.Hints, DiscoveryHints)):
            raise ValueError(
                f"Hints of discovery method {method.METHOD_ID!r} are no DiscoveryHints."
            )
        required = sorted(
            name for name, info in method.Hints.model_fields.items() if info.is_required()
        )
        if required:
            raise ValueError(
                f"Discovery method {method.METHOD_ID!r} has hints without a default: {required}."
            )
        registry[method.METHOD_ID] = method
    return dict(sorted(registry.items()))


def hints_data(hints: DiscoveryHints) -> dict[str, Any]:
    """Return hints for display, e.g. to pre-fill a form: by alias, without computed fields.

    Secrets are masked; the result is no input for ``run_discovery``'s defaults.
    """
    return hints.model_dump(mode="json", by_alias=True, include_computed_fields=False)


#: Keys a proposal never sets: the entry's identity, given by the configuration list and the user.
_IDENTITY_KEYS = frozenset({"controller_type", "device_id"})


def _nested_model(annotation: Any) -> Optional[type[PydanticBaseModel]]:
    """The model of a field that holds nested settings (also when optional), else None."""
    candidates = getattr(annotation, "__args__", None) or (annotation,)
    models = [c for c in candidates if isinstance(c, type) and issubclass(c, PydanticBaseModel)]
    others = [c for c in candidates if c is not type(None) and c not in models]
    return models[0] if len(models) == 1 and not others else None


def _checked_fields(
    settings: Mapping[str, Any], model: type[PydanticBaseModel], path: str = ""
) -> dict[str, Any]:
    """Settings validated field by field, nested settings key by key; partial at every level.

    Raises:
        ValueError: If a key is no field of the model or a value does not fit its field (type and
            constraints; model validators are not run, a proposal is partial).
    """
    checked: dict[str, Any] = {}
    for key, value in settings.items():
        name = f"{path}{key}"
        field_info = model.model_fields.get(key)
        if field_info is None or (not path and key in _IDENTITY_KEYS):
            raise ValueError(f"{name!r} is no setting")
        nested = _nested_model(field_info.annotation)
        if nested is not None and isinstance(value, Mapping):
            checked[key] = _checked_fields(value, nested, f"{name}.")
            continue
        annotation: Any = field_info.annotation
        if field_info.metadata:  # constraints such as gt=0
            annotation = Annotated[(annotation, *field_info.metadata)]
        adapter: TypeAdapter[Any] = TypeAdapter(annotation)
        try:
            checked[key] = adapter.validate_python(value)
        except ValidationError as exc:
            raise ValueError(f"{name!r}: {exc.errors()[0]['msg']}") from exc
    return checked


def _checked_settings(
    proposal: SettingsProposal, settings_class: type[PydanticBaseModel]
) -> dict[str, Any]:
    """Return the settings of a proposal validated field by field.

    Raises:
        ValueError: If a key is no field of the settings class, a match key is missing or a value
            does not fit its field.
    """
    checked = _checked_fields(proposal.settings, settings_class)
    missing = [key for key in proposal.match_keys if key not in checked]
    if missing:
        raise ValueError(f"match keys {missing} are not in the settings")
    return checked


def _configured_as(
    proposal: SettingsProposal, configured: Mapping[str, ControllerBaseSettings]
) -> Optional[str]:
    """Device id of the first configured controller that is the proposed device, if any."""
    if proposal.config_key != CONTROLLERS_KEY or not proposal.match_keys:
        return None
    for device_id in sorted(configured):
        settings = configured[device_id]
        if getattr(settings, "controller_type", None) != proposal.controller_type:
            continue
        if all(
            getattr(settings, key, None) == proposal.settings[key] for key in proposal.match_keys
        ):
            return device_id
    return None


def _marked(
    device: FoundDevice,
    configured: Mapping[str, ControllerBaseSettings],
    configured_devices: Mapping[str, Mapping[str, Any]],
) -> FoundDevice:
    """The device with ``configured_as`` of each proposal set from the configuration.

    A controller matches by its match keys. A battery or inverter device matches the configured
    device of its section whose ``discovered_as`` holds the identity of the found device
    (``discovery_identity``); else, through the controller: the battery is the configured battery
    that the configured controller of the found device names in ``battery_id``, the inverter the
    configured inverter device with that ``battery_id``.
    """
    identity = discovery_identity(device)
    proposals = [
        replace(proposal, configured_as=_configured_as(proposal, configured))
        for proposal in device.proposals
    ]
    batteries = configured_devices.get("devices.batteries", {})
    inverters = configured_devices.get("devices.inverters", {})

    def discovered(section: Mapping[str, Any]) -> Optional[str]:
        return next(
            (
                i
                for i in sorted(section)
                if identity in (getattr(section[i], "discovered_as", None) or ())
            ),
            None,
        )

    battery_id = discovered(batteries)
    if battery_id is None:
        for proposal in proposals:
            linked = getattr(configured.get(proposal.configured_as or ""), "battery_id", None)
            if isinstance(linked, str) and linked in batteries:
                battery_id = linked
                break
    inverter_id = discovered(inverters)
    if inverter_id is None and battery_id is not None:
        inverter_id = next(
            (
                i
                for i in sorted(inverters)
                if getattr(inverters[i], "battery_id", None) == battery_id
            ),
            None,
        )
    linked_ids = {"devices.batteries": battery_id, "devices.inverters": inverter_id}
    return replace(
        device,
        proposals=tuple(
            replace(p, configured_as=linked_ids[p.config_key]) if p.config_key in linked_ids else p
            for p in proposals
        ),
    )


def _proposal_class(
    proposal: SettingsProposal,
    method: type[DiscoveryMethod],
    settings_classes: Mapping[str, type[ControllerBaseSettings]],
    controller_types: tuple[str, ...],
) -> type[PydanticBaseModel]:
    """The settings class a proposal is checked against; ValueError if the method may not make it."""
    if proposal.config_key == CONTROLLERS_KEY:
        settings_class = settings_classes.get(proposal.controller_type or "")
        if proposal.controller_type not in controller_types or settings_class is None:
            raise ValueError(f"{method.METHOD_ID!r} may not propose this controller type")
        return settings_class
    if proposal.config_key not in method.DEVICE_SECTIONS or proposal.controller_type is not None:
        raise ValueError(f"{method.METHOD_ID!r} may not propose for {proposal.config_key!r}")
    return DEVICE_SECTIONS[proposal.config_key]


def _checked_device(
    device: FoundDevice,
    method: type[DiscoveryMethod],
    settings_classes: Mapping[str, type[ControllerBaseSettings]],
    configured: Mapping[str, ControllerBaseSettings],
    configured_devices: Mapping[str, Mapping[str, Any]],
    controller_types: tuple[str, ...],
) -> FoundDevice:
    """The device with its valid proposals, each marked with the entry it is configured as."""
    proposals: list[SettingsProposal] = []
    for proposal in device.proposals:
        try:
            settings_class = _proposal_class(proposal, method, settings_classes, controller_types)
            checked = replace(
                proposal, settings=MappingProxyType(_checked_settings(proposal, settings_class))
            )
        except ValueError as exc:
            logger.warning(
                "Device discovery {}: proposal for {} {} of {} dropped: {}",
                method.METHOD_ID,
                proposal.config_key,
                proposal.controller_type or "",
                device.address or device.serial or device.vendor,
                exc,
            )
            continue
        proposals.append(checked)
    return _marked(replace(device, proposals=tuple(proposals)), configured, configured_devices)


class _CheckingRun(DiscoveryRun):
    """Run of ``run_discovery``: checks each device before it passes it on to the given run."""

    def __init__(self, outer: DiscoveryRun, check: Callable[[FoundDevice], FoundDevice]) -> None:
        super().__init__(outer.cancel_event)  # a pause on cancel_event ends at the outer cancel
        self._outer = outer
        self._check = check

    @property
    def cancelled(self) -> bool:
        return self._outer.cancelled

    def found(self, device: FoundDevice) -> None:
        checked = self._check(device)
        self.devices.append(checked)
        self._outer.found(checked)

    def progress(self, phase: str, done: int = 0, total: int = 0) -> None:
        self._outer.progress(phase, done, total)


def complete_hints(
    method: type[DiscoveryMethod],
    hints: Mapping[str, Any],
    configured: Mapping[str, ControllerBaseSettings],
) -> DiscoveryHints:
    """Return the hints the user gave over the defaults of the method, validated.

    Args:
        method: The discovery method.
        hints: Hints given by the user; missing hints are taken from the method's defaults.
        configured: Configured controller settings by device id, for the defaults.

    Returns:
        The complete hints, of type ``method.Hints``.

    Raises:
        TypeError: If ``default_hints`` returns no instance of the method's ``Hints``.
        ValueError: If the resulting ``duration_s`` is no number in (0, ``MAX_DURATION_S``]; only
            a method that breaks the hints contract gets there (see ``DiscoveryHints``).
        InvalidHints: If the hints are invalid.
    """
    method_id = method.METHOD_ID
    defaults = method.default_hints(configured)
    if not isinstance(defaults, method.Hints):
        raise TypeError(
            f"default_hints of {method_id!r} returned {type(defaults).__name__}, "
            f"not {method.Hints.__name__}."
        )
    try:
        if "duration_s" in hints:  # the limit of the base, whatever the method's Hints do
            DiscoveryHints.model_validate({"duration_s": hints["duration_s"]})
        given = method.Hints.model_validate(dict(hints))
    except ValidationError as exc:
        raise InvalidHints(exc, method_id) from exc
    # The hints the user set replace the defaults; the defaults are not validated again, so
    # their values (e.g. secrets) stay as default_hints made them.
    checked_hints = defaults.model_copy(
        update={name: getattr(given, name) for name in given.model_fields_set}
    )
    # Also when default_hints built its hints without validation.
    duration_s = checked_hints.duration_s
    if not isinstance(duration_s, (int, float)) or not 0 < duration_s <= MAX_DURATION_S:
        raise ValueError(
            f"duration_s {duration_s} of {method_id!r} is not in (0, {MAX_DURATION_S}]."
        )
    return checked_hints


def run_discovery(
    method_id: str,
    hints: Mapping[str, Any],
    *,
    methods: Mapping[str, type[DiscoveryMethod]],
    settings_classes: Mapping[str, type[ControllerBaseSettings]],
    configured: Mapping[str, ControllerBaseSettings],
    configured_devices: Optional[Mapping[str, Mapping[str, Any]]] = None,
    run: Optional[DiscoveryRun] = None,
) -> DiscoveryResult:
    """Run one discovery method and check what it proposes; blocks while it runs.

    Args:
        method_id: Id of the discovery method.
        hints: Hints given by the user; missing hints are taken from the method's defaults.
        methods: Registered discovery methods by id.
        settings_classes: Settings class of each registered controller type.
        configured: Configured controller settings by device id.
        configured_devices: Configured devices by device section and device id, e.g.
            ``{"devices.batteries": {"battery1": ...}}``; None: no devices are configured.
        run: Run that gets every checked device as soon as the method reports it, and that may
            cancel the method; None: a run that is never cancelled.

    Returns:
        All found devices with their valid proposals, each marked with the configured
        entry it matches (``configured_as``), and the notes of the method.

    Raises:
        UnknownDiscoveryMethod: If no method has this id.
        TypeError: If ``default_hints`` returns no instance of the method's ``Hints``.
        ValueError: If the resulting ``duration_s`` is out of range (see ``complete_hints``).
        InvalidHints: If the hints are invalid.
        DiscoveryUnavailable: If the method cannot run.
    """
    method = methods.get(method_id)
    if method is None:
        raise UnknownDiscoveryMethod(method_id)
    checked_hints = complete_hints(method, hints, configured)
    controllers = {
        controller_type: settings_class.controller_class()
        for controller_type, settings_class in settings_classes.items()
    }
    controller_types = method.proposed_controller_types(controllers)

    def check(device: FoundDevice) -> FoundDevice:
        return _checked_device(
            device, method, settings_classes, configured, configured_devices or {}, controller_types
        )

    checking = _CheckingRun(run if run is not None else DiscoveryRun(), check)
    start = time.monotonic()
    try:
        result = method(controllers).discover(checked_hints, checking)
    except (OSError, DiscoveryUnavailable) as exc:
        logger.warning("Device discovery {} not possible: {}", method_id, exc)
        if isinstance(exc, DiscoveryUnavailable):
            raise
        raise DiscoveryUnavailable(str(exc)) from exc
    for device in result.devices:  # reported at the end
        checking.found(device)
    elapsed_s = time.monotonic() - start
    logger.info(
        "Device discovery {} with {}: {} devices in {:.1f} s",
        method_id,
        checked_hints.model_dump(),
        len(checking.devices),
        elapsed_s,
    )
    for device in checking.devices:
        logger.debug("Device discovery {}: {}", method_id, device)
    return replace(result, devices=tuple(checking.devices))


#: Folder below ``general.data_folder_path`` that holds the discovery reports.
REPORT_FOLDER = "devicediscovery"


def _addresses(device: FoundDevice) -> set[str]:
    """Every address a found device was seen on: its address and its ``other_addresses`` fact."""
    addresses = {str(device.address)} if device.address else set()
    other = device.facts.get("other_addresses", "")
    addresses.update(a.strip() for a in str(other).split(",") if a.strip())
    return addresses


def device_identity(device: FoundDevice) -> str:
    """Key of a found device in a report: its serial number, else its address."""
    if device.serial:
        return f"serial:{device.serial}"
    return f"address:{device.address or device.vendor}"  # str() of an address object


def discovery_identity(device: FoundDevice) -> str:
    """Identity of a found device across methods: ``<method_id>/<device_identity>``.

    A battery or inverter device added from a found device keeps it in ``discovered_as``.
    """
    return f"{device.method_id}/{device_identity(device)}"


def mark_configured(
    devices: tuple[FoundDevice, ...],
    configured: Mapping[str, ControllerBaseSettings],
    configured_devices: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> tuple[FoundDevice, ...]:
    """The devices with ``configured_as`` of each proposal set from the configuration as it is now.

    Args:
        devices: Found devices, e.g. of a report.
        configured: Configured controller settings by device id.
        configured_devices: Configured devices by device section and device id; None: none.
    """
    return tuple(_marked(device, configured, configured_devices or {}) for device in devices)


@dataclass(frozen=True)
class DiscoveryReport:
    """What the discovery runs of one method found, kept until it is cleared.

    A run updates the report: the devices it found replace their entries (same serial, else same
    address) or are added; devices it did not find stay with the time they were seen last.

    Attributes:
        method_id: Id of the discovery method.
        time: Time of the latest run.
        hints: Hints of the latest run.
        notes: Notes of the latest run.
        devices: Found devices in the order they were first found.
        last_seen: Time of the run that found each device last, by ``device_identity``.
    """

    method_id: str
    time: DateTime
    hints: Mapping[str, Any]
    notes: tuple[str, ...]
    devices: tuple[FoundDevice, ...]
    last_seen: Mapping[str, DateTime]


class DiscoveryReports:
    """The discovery reports of all methods, one JSON file per method in a folder.

    The files are written atomically. An unreadable file counts as no report.
    """

    _lock = threading.Lock()

    def __init__(self, folder: Path) -> None:
        """Keep the reports in ``folder``; it is created when the first report is written."""
        self.folder = folder

    def path(self, method_id: str) -> Path:
        """File of the report of a method.

        Characters other than ASCII letters, digits and ``-`` are encoded, so that two method ids
        never share a file: ``sma:speedwire`` gives ``sma_3a_speedwire.json``.

        Raises:
            ValueError: The file would lie outside the folder; the encoding rules that out.
        """
        name = "".join(
            c if c.isascii() and (c.isalnum() or c == "-") else f"_{ord(c):x}_" for c in method_id
        )
        folder = os.path.realpath(self.folder)
        path = os.path.normpath(os.path.join(folder, f"{name}.json"))
        if not path.startswith(folder + os.sep):
            raise ValueError(f"Report file of '{method_id}' outside {folder}")
        return Path(path)

    def load(self, method_id: str) -> Optional[DiscoveryReport]:
        """Return the report of a method, or None if there is none or it cannot be read."""
        path = self.path(method_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return _report_from_json(data)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("Device discovery report {} unreadable, ignored: {}", path, exc)
            return None

    def merge(
        self,
        method_id: str,
        hints: Mapping[str, Any],
        result: DiscoveryResult,
        now: DateTime,
        *,
        devices_only: bool = False,
    ) -> DiscoveryReport:
        """Merge a run into the report of its method, save and return the report.

        Args:
            method_id: Id of the discovery method.
            hints: Hints of the run.
            result: What the run found.
            now: Time of the run.
            devices_only: Merge only the devices, e.g. one found while the run goes on: the
                time, hints and notes of an existing report stay until the run ends.

        Raises:
            OSError: If the report cannot be written.
        """
        with self._lock:
            old = self.load(method_id)
            devices: dict[str, FoundDevice] = {}
            last_seen: dict[str, DateTime] = {}
            if old is not None:
                for device in old.devices:
                    key = device_identity(device)
                    devices[key] = device
                    last_seen[key] = old.last_seen.get(key, old.time)
            fresh = [
                replace(
                    device,
                    proposals=tuple(replace(p, configured_as=None) for p in device.proposals),
                )
                for device in result.devices
            ]
            known_before = set(devices)
            run_order = {device_identity(d): index for index, d in enumerate(fresh)}
            # Devices with a serial first: they are unambiguous and bring their addresses up to
            # date (e.g. after the router gave out new ones), then the devices without serial.
            for device in [d for d in fresh if d.serial]:
                key = device_identity(device)
                # Entries without serial on one of its addresses are this device, heard before
                # without its serial (e.g. LAN and WLAN, a lost answer, a new address): they go
                # into its entry; the first takes its place in the order if the device is new.
                absorbed = [
                    other_key
                    for other_key, other in devices.items()
                    if not other.serial and _addresses(other) & _addresses(device)
                ]
                if absorbed and key not in devices:
                    devices = {
                        (key if k == absorbed[0] else k): (device if k == absorbed[0] else v)
                        for k, v in devices.items()
                    }
                    known_before.add(key)  # the known entry, now under its serial
                for other_key in absorbed:
                    if other_key != key:
                        devices.pop(other_key, None)
                        last_seen.pop(other_key, None)
                devices[key] = device
                last_seen[key] = now
            for device in [d for d in fresh if not d.serial]:
                # Known with its serial at this address (also its other address, e.g. LAN and
                # WLAN), heard now without (e.g. a lost Speedwire answer): the entry stays as it
                # is, it was only seen again.
                known = next(
                    (
                        other_key
                        for other_key, other in devices.items()
                        if other.serial and str(device.address) in _addresses(other)
                    ),
                    None,
                )
                if known is not None and device.address:
                    last_seen[known] = now
                    continue
                key = device_identity(device)
                devices[key] = device
                last_seen[key] = now
            # New devices in the order the run reported them, after the known ones.
            added = sorted(
                (key for key in devices if key not in known_before),
                key=lambda key: run_order.get(key, len(run_order)),
            )
            devices = {
                **{k: v for k, v in devices.items() if k in known_before},
                **{k: devices[k] for k in added},
            }
            kept = old if devices_only else None  # the header of the run so far
            report = DiscoveryReport(
                method_id=method_id,
                time=kept.time if kept else now,
                hints=kept.hints if kept else MappingProxyType(dict(hints)),
                notes=kept.notes if kept else result.notes,
                devices=tuple(devices.values()),
                last_seen=MappingProxyType(last_seen),
            )
            self._write(self.path(method_id), _report_to_json(report))
            return report

    def clear(self, method_id: str) -> None:
        """Delete the report of a method; no error if there is none."""
        with self._lock:
            self.path(method_id).unlink(missing_ok=True)

    def _write(self, path: Path, data: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=1)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise


def _report_to_json(report: DiscoveryReport) -> dict[str, Any]:
    return {
        "method_id": report.method_id,
        "time": report.time.isoformat(),
        "hints": json_safe(dict(report.hints)),
        "notes": list(report.notes),
        "devices": [
            {
                # str(): a method may give e.g. an IP address object, as the REST view allows
                "method_id": str(device.method_id),
                "vendor": str(device.vendor),
                "product": None if device.product is None else str(device.product),
                "serial": None if device.serial is None else str(device.serial),
                "address": None if device.address is None else str(device.address),
                "facts": {str(key): str(value) for key, value in device.facts.items()},
                "last_seen": report.last_seen[device_identity(device)].isoformat(),
                "proposals": [
                    {
                        "config_key": proposal.config_key,
                        "controller_type": proposal.controller_type,
                        "settings": json_safe(dict(proposal.settings)),
                        "match_keys": list(proposal.match_keys),
                    }
                    for proposal in device.proposals
                ],
            }
            for device in report.devices
        ],
    }


def _strings(value: Any) -> tuple[str, ...]:
    """A list of strings of a report file, or TypeError."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TypeError(f"not a list of strings: {value!r}")
    return tuple(value)


def _text(value: Any) -> Optional[str]:
    """A text or null of a report file, or TypeError."""
    if value is not None and not isinstance(value, str):
        raise TypeError(f"not a text: {value!r}")
    return value


def _required_text(value: Any) -> str:
    """A text of a report file that must be there, or TypeError."""
    if not isinstance(value, str):
        raise TypeError(f"not a text: {value!r}")
    return value


def _time(value: Any) -> DateTime:
    """A time of a report file, written as ISO text, or TypeError/ValueError."""
    if not isinstance(value, str):
        raise TypeError(f"not a time: {value!r}")
    return to_datetime(value)


def _mapping(value: Any) -> dict[str, Any]:
    """An object of a report file, or TypeError."""
    if not isinstance(value, dict):
        raise TypeError(f"not an object: {value!r}")
    return value


def _proposal_from_json(data: dict[str, Any]) -> SettingsProposal:
    """A proposal of a report file; one without ``config_key`` (written before) is a controller's."""
    config_key = _required_text(data.get("config_key", CONTROLLERS_KEY))
    controller_type = _text(data.get("controller_type"))
    if (config_key == CONTROLLERS_KEY) != (controller_type is not None):
        raise ValueError(f"controller type {controller_type!r} does not fit {config_key!r}")
    return SettingsProposal(
        controller_type=controller_type,
        settings=MappingProxyType(_mapping(data["settings"])),
        match_keys=_strings(data.get("match_keys", [])),
        config_key=config_key,
    )


def _report_from_json(data: Any) -> DiscoveryReport:
    """The report a file holds; TypeError, KeyError or ValueError if it is not one."""
    data = _mapping(data)
    devices: list[FoundDevice] = []
    last_seen: dict[str, DateTime] = {}
    if not isinstance(data["devices"], list):
        raise TypeError("devices is not a list")
    for item in map(_mapping, data["devices"]):
        if not isinstance(item.get("proposals", []), list):
            raise TypeError("proposals is not a list")
        device = FoundDevice(
            method_id=_required_text(item["method_id"]),
            vendor=_required_text(item["vendor"]),
            product=_text(item.get("product")),
            serial=_text(item.get("serial")),
            address=_text(item.get("address")),
            proposals=tuple(
                _proposal_from_json(p) for p in map(_mapping, item.get("proposals", []))
            ),
            facts=MappingProxyType(
                {str(k): str(v) for k, v in _mapping(item.get("facts", {})).items()}
            ),
        )
        devices.append(device)
        last_seen[device_identity(device)] = _time(item["last_seen"])
    return DiscoveryReport(
        method_id=_required_text(data["method_id"]),
        time=_time(data["time"]),
        hints=MappingProxyType(_mapping(data.get("hints", {}))),
        notes=_strings(data.get("notes", [])),
        devices=tuple(devices),
        last_seen=MappingProxyType(last_seen),
    )


def result_json(result: DiscoveryResult) -> dict[str, Any]:
    """JSON compatible view of a discovery result, for the command line tools of the methods."""
    return {
        "devices": [
            {
                "vendor": device.vendor,
                "product": device.product,
                "serial": device.serial,
                "address": device.address,
                "proposals": [
                    {
                        "config_key": p.config_key,
                        "controller_type": p.controller_type,
                        "settings": dict(p.settings),
                    }
                    for p in device.proposals
                ],
                "facts": dict(device.facts),
            }
            for device in result.devices
        ],
        "notes": list(result.notes),
    }
