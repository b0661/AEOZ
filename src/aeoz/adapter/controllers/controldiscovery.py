"""Device discovery: find devices on the network and propose settings for their controllers.

A discovery method speaks one protocol, e.g. ``sma:speedwire``. It looks for devices for a bounded
time, guided by discovery hints, and reports every found device with zero or more settings
proposals: a controller type and the settings of that controller it can fill in, e.g.
``{"serial": 1900123456}`` for an ``sma:energy-meter``. A device without a proposal is listed for
information only.

Discovery only proposes. It never writes to a device, never changes the configuration and never
stops a running controller; the user adds a proposal through the configuration (ADR 0030).

``run_discovery`` runs one method: it completes the hints with the method's defaults, allows one
run per method at a time, checks every proposal against the settings class of its controller type
and marks the proposals that match an already configured controller.
"""

import json
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Optional

from loguru import logger

from aeoz.adapter.controllers.controlabc import ControllerBaseSettings
from aeoz.core.pydantic import (
    ConfigDict,
    Field,
    PydanticBaseModel,
    TypeAdapter,
    ValidationError,
)

#: Longest time in seconds a discovery may run: the REST call waits for it.
MAX_DURATION_S = 10.0


class DiscoveryUnavailable(RuntimeError):
    """The discovery method cannot run here, e.g. its socket cannot be opened."""


class DiscoveryBusy(RuntimeError):
    """A device discovery of the same method is already running."""


class UnknownDiscoveryMethod(LookupError):
    """No discovery method with this id is registered."""


class InvalidHints(ValueError):
    """The hints given for a discovery are invalid.

    Attributes:
        errors: The validation errors with ``loc``, ``msg`` and ``type``, without the rejected
            input, which may be anything the user typed.
    """

    def __init__(self, exc: ValidationError) -> None:
        """Keep the errors of the validation of the hints."""
        super().__init__(str(exc))
        self.errors: list[dict[str, Any]] = [
            {key: error[key] for key in ("loc", "msg", "type") if key in error}
            for error in json.loads(exc.json(include_url=False))
        ]


@dataclass(frozen=True)
class SettingsProposal:
    """Settings of one controller type that a discovery method can fill in for a found device.

    Attributes:
        controller_type: Controller type, e.g. ``"sma:energy-meter"``.
        settings: Settings of that controller type, without ``controller_type``. Partial: never
            the keys that link controllers to each other, such as ``grid_power_key``.
        match_keys: Keys of ``settings`` that identify the device, e.g. ``("serial",)``. A
            configured controller of the same type with equal values is the same device.
        configured_as: Device id of the configured controller that matches; set by
            ``run_discovery``, never by the method.
    """

    controller_type: str
    settings: Mapping[str, Any]
    match_keys: tuple[str, ...] = ()
    configured_as: Optional[str] = None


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

    - Report each device once: merge the answers by the identifying value (e.g. the serial,
      else the address); the first answer wins, further addresses go into ``facts``.
    - Propose no settings that link controllers to each other (e.g. ``grid_power_key``,
      ``battery_id``); the settings check only knows the fields of the settings class.
    - Return within ``duration_s`` plus a short margin (e.g. socket timeouts), and catch the
      timeouts of an empty search: ``OSError`` means the method cannot run here.

    Attributes:
        METHOD_ID: Id of the method, ``<vendor>:<protocol>``, e.g. ``"sma:speedwire"``.
        DESCRIPTION: One sentence for the user: what the method looks for and how.
        Hints: Hints model of the method.
        CONTROLLER_TYPES: Controller types the method may propose.
    """

    METHOD_ID: ClassVar[str]
    DESCRIPTION: ClassVar[str]
    Hints: ClassVar[type[DiscoveryHints]] = DiscoveryHints
    CONTROLLER_TYPES: ClassVar[tuple[str, ...]] = ()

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

    @abstractmethod
    def discover(self, hints: DiscoveryHints) -> DiscoveryResult:
        """Look for devices; blocks for at most ``hints.duration_s`` plus a short margin.

        Args:
            hints: Validated hints of type ``Hints``.

        Returns:
            The found devices and notes.

        Raises:
            DiscoveryUnavailable: If the method cannot run, e.g. its socket cannot be opened.
        """


def discovery_registry(
    methods: Iterable[type[DiscoveryMethod]], controller_types: Iterable[str]
) -> dict[str, type[DiscoveryMethod]]:
    """Return the discovery methods by id, sorted by id, after checking them.

    Args:
        methods: The registered discovery methods.
        controller_types: The registered controller types.

    Returns:
        The methods keyed by ``METHOD_ID``.

    Raises:
        ValueError: If two methods share an id, a method names an unknown controller type, its
            ``Hints`` is no ``DiscoveryHints`` or a hint has no default.
    """
    known_types = set(controller_types)
    registry: dict[str, type[DiscoveryMethod]] = {}
    for method in methods:
        if method.METHOD_ID in registry:
            raise ValueError(f"Discovery method id {method.METHOD_ID!r} is registered twice.")
        unknown = sorted(set(method.CONTROLLER_TYPES) - known_types)
        if unknown:
            raise ValueError(
                f"Discovery method {method.METHOD_ID!r} names unknown controller types {unknown}."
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


def _checked_settings(
    proposal: SettingsProposal, settings_class: type[ControllerBaseSettings]
) -> dict[str, Any]:
    """Return the settings of a proposal validated field by field.

    Raises:
        ValueError: If a key is no field of the settings class, a match key is missing or a value
            does not fit its field (type and constraints; model validators are not run, a
            proposal is partial).
    """
    fields = settings_class.model_fields
    checked: dict[str, Any] = {}
    for key, value in proposal.settings.items():
        field_info = fields.get(key)
        if field_info is None or key == "controller_type":
            raise ValueError(f"{key!r} is no setting of {proposal.controller_type!r}")
        annotation: Any = field_info.annotation
        if field_info.metadata:  # constraints such as gt=0
            annotation = Annotated[(annotation, *field_info.metadata)]
        adapter: TypeAdapter[Any] = TypeAdapter(annotation)
        try:
            checked[key] = adapter.validate_python(value)
        except ValidationError as exc:
            raise ValueError(f"{key!r}: {exc.errors()[0]['msg']}") from exc
    missing = [key for key in proposal.match_keys if key not in checked]
    if missing:
        raise ValueError(f"match keys {missing} are not in the settings")
    return checked


def _configured_as(
    proposal: SettingsProposal, configured: Mapping[str, ControllerBaseSettings]
) -> Optional[str]:
    """Device id of the first configured controller that is the proposed device, if any."""
    if not proposal.match_keys:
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


def _checked_device(
    device: FoundDevice,
    method: type[DiscoveryMethod],
    settings_classes: Mapping[str, type[ControllerBaseSettings]],
    configured: Mapping[str, ControllerBaseSettings],
) -> FoundDevice:
    """The device with its valid proposals, each marked with the controller it is configured as."""
    proposals: list[SettingsProposal] = []
    for proposal in device.proposals:
        settings_class = settings_classes.get(proposal.controller_type)
        try:
            if proposal.controller_type not in method.CONTROLLER_TYPES or settings_class is None:
                raise ValueError(f"{method.METHOD_ID!r} may not propose this controller type")
            checked = replace(
                proposal, settings=MappingProxyType(_checked_settings(proposal, settings_class))
            )
        except ValueError as exc:
            logger.warning(
                "Device discovery {}: proposal of {} for {} dropped: {}",
                method.METHOD_ID,
                proposal.controller_type,
                device.address or device.serial or device.vendor,
                exc,
            )
            continue
        proposals.append(replace(checked, configured_as=_configured_as(checked, configured)))
    return replace(device, proposals=tuple(proposals))


_run_locks: dict[str, threading.Lock] = {}
_run_locks_guard = threading.Lock()


def _run_lock(method_id: str) -> threading.Lock:
    with _run_locks_guard:
        return _run_locks.setdefault(method_id, threading.Lock())


def run_discovery(
    method_id: str,
    hints: Mapping[str, Any],
    *,
    methods: Mapping[str, type[DiscoveryMethod]],
    settings_classes: Mapping[str, type[ControllerBaseSettings]],
    configured: Mapping[str, ControllerBaseSettings],
) -> DiscoveryResult:
    """Run one discovery method and check what it proposes; blocks while it runs.

    Args:
        method_id: Id of the discovery method.
        hints: Hints given by the user; missing hints are taken from the method's defaults.
        methods: Registered discovery methods by id.
        settings_classes: Settings class of each registered controller type.
        configured: Configured controller settings by device id.

    Returns:
        The found devices with their valid proposals, each marked with the configured
        controller it matches (``configured_as``), and the notes of the method.

    Raises:
        UnknownDiscoveryMethod: If no method has this id.
        TypeError: If ``default_hints`` returns no instance of the method's ``Hints``.
        ValueError: If the resulting ``duration_s`` is no number in (0, ``MAX_DURATION_S``]; only
            a method that breaks the hints contract gets there (see ``DiscoveryHints``).
        InvalidHints: If the hints are invalid.
        DiscoveryBusy: If a device discovery of this method is already running.
        DiscoveryUnavailable: If the method cannot run.
    """
    method = methods.get(method_id)
    if method is None:
        raise UnknownDiscoveryMethod(method_id)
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
        raise InvalidHints(exc) from exc
    # The hints the user set replace the defaults; the defaults are not validated again, so
    # their values (e.g. secrets) stay as default_hints made them.
    checked_hints = defaults.model_copy(
        update={name: getattr(given, name) for name in given.model_fields_set}
    )
    # Also when default_hints built its hints without validation: the REST call waits.
    duration_s = checked_hints.duration_s
    if not isinstance(duration_s, (int, float)) or not 0 < duration_s <= MAX_DURATION_S:
        raise ValueError(
            f"duration_s {duration_s} of {method_id!r} is not in (0, {MAX_DURATION_S}]."
        )

    lock = _run_lock(method_id)
    if not lock.acquire(blocking=False):
        raise DiscoveryBusy(f"A device discovery of {method_id!r} is already running.")
    try:
        start = time.monotonic()
        try:
            result = method().discover(checked_hints)
        except (OSError, DiscoveryUnavailable) as exc:
            logger.warning("Device discovery {} not possible: {}", method_id, exc)
            if isinstance(exc, DiscoveryUnavailable):
                raise
            raise DiscoveryUnavailable(str(exc)) from exc
        elapsed_s = time.monotonic() - start
    finally:
        lock.release()

    devices = tuple(
        _checked_device(device, method, settings_classes, configured) for device in result.devices
    )
    logger.info(
        "Device discovery {} with {}: {} devices in {:.1f} s",
        method_id,
        checked_hints.model_dump(),
        len(devices),
        elapsed_s,
    )
    for device in devices:
        logger.debug("Device discovery {}: {}", method_id, device)
    return replace(result, devices=devices)
