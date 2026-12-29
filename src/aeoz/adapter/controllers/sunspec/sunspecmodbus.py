"""SunSpec over Modbus: the marker, the common model (model 1) and the chain of models.

A SunSpec device has the marker "SunS" (``0x5375 0x6E53``) at a base address, 40000, 50000 or 0,
read with function 03 (holding registers). Only the marker counts: an address without SunSpec may
answer with values (e.g. ``0xFFFF``). Some devices swap the two words of each register pair; the
marker then reads ``0x6E53 0x5375``, and the same swap applies to the model headers and strings.

The chain of models follows the marker: each model starts with its id and its length in
registers; the id ``0xFFFF`` or blank registers (0, 0) end the chain. A device without the length
register after the end id may refuse or not answer a read of it: the id alone then ends the chain,
as the SunSpec reference client pysunspec2 reads it (not with swapped words). The walk is strict:
a length out of range, a chain that runs past the address space or more than ``MAX_MODELS``
models stop it. A model id may repeat
(SunSpec allows several instances, e.g. SolarEdge puts the common model of each meter in the chain
of its inverter); the addresses only grow, so the walk cannot loop. The first model 1, the common
model, names the device: manufacturer ``Mn``, model ``Md``, options ``Opt``,
version ``Vr`` and serial number ``SN``.

The strict walk follows EOS-Energiezentrale
(https://github.com/Akkudoktor-EOS/EOS-Energiezentrale, ``energy/plugins/fronius_modbus.py``,
Apache-2.0, Copyright 2026 szech77 and the respective contributors). The functions only read;
they take a ``read(address, count)`` function of one Modbus unit, so that they work on any
transport and in tests on recorded registers.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Optional

#: "SunS" as two registers.
MARKER = (0x5375, 0x6E53)
#: Base addresses to look for the marker at, in this order.
BASE_ADDRESSES = (40000, 50000, 0)
#: Model id that ends the chain.
END_MODEL_ID = 0xFFFF
#: Most models a chain may have.
MAX_MODELS = 128
#: Longest model, in registers.
MAX_MODEL_LENGTH = 4096
#: Highest register address.
MAX_ADDRESS = 0xFFFF
#: Id and shortest length of the common model.
COMMON_MODEL_ID = 1
COMMON_MODEL_LENGTH = 65
#: Most registers of one read (Modbus function 03).
MAX_READ_COUNT = 125

#: "Not implemented" of a uint16 point and of a scale factor (sunssf).
NOT_IMPLEMENTED_UINT16 = 0xFFFF
NOT_IMPLEMENTED_SF = 0x8000
#: Where a rating sits, by preference: (model id, offset of the value, offset of its scale factor),
#: offsets in the model body after id and length (SunSpec model definitions, sunspec/models).
POWER_RATINGS = ((120, 1, 2), (702, 0, 43))  # nameplate WRtg, DER capacity WMaxRtg
CAPACITY_RATINGS = (
    (713, 0, 5),
    (120, 17, 18),
    (802, 1, 51),
)  # WHRtg of storage, nameplate, battery

#: Reads ``count`` holding registers from ``address`` of one unit.
Read = Callable[[int, int], list[int]]


class ModbusExceptionAnswer(Exception):
    """The unit answered a request with a Modbus exception, e.g. 2 (illegal data address).

    Attributes:
        code: The exception code.
    """

    def __init__(self, code: int) -> None:
        """Keep the exception code."""
        super().__init__(f"Modbus exception {code}")
        self.code = code


class SunSpecError(ValueError):
    """The registers do not form a valid SunSpec chain."""


@dataclass(frozen=True)
class ModelHeader:
    """One model of the chain.

    Attributes:
        model_id: Id of the model, e.g. 1 for the common model.
        address: Address of its id register.
        length: Its length in registers, without id and length.
    """

    model_id: int
    address: int
    length: int


@dataclass(frozen=True)
class CommonModel:
    """The identity of a SunSpec device, from model 1; empty strings where it tells nothing."""

    manufacturer: str
    model: str
    options: str
    version: str
    serial: str


@dataclass(frozen=True)
class SunSpecDevice:
    """A SunSpec device on one unit.

    Attributes:
        base_address: Address of the marker.
        swapped: The words of each register pair are swapped.
        models: The models of the chain, in order.
        common: The common model.
    """

    base_address: int
    swapped: bool
    models: tuple[ModelHeader, ...]
    common: CommonModel


@dataclass(frozen=True)
class Ratings:
    """Ratings of a SunSpec device; None where the device does not have them.

    Attributes:
        power_w: Rated power in W (``WRtg`` of model 120, else ``WMaxRtg`` of model 702).
        capacity_wh: Rated storage capacity in Wh (``WHRtg`` of model 713, else 120, else 802).
    """

    power_w: Optional[float] = None
    capacity_wh: Optional[float] = None


def _swap_pairs(words: Sequence[int]) -> list[int]:
    """Swap the two words of each register pair."""
    swapped = list(words)
    for index in range(0, len(swapped) - 1, 2):
        swapped[index], swapped[index + 1] = swapped[index + 1], swapped[index]
    return swapped


def _string(words: Sequence[int], swapped: bool) -> str:
    """A SunSpec string: two characters per register, padded with NUL or spaces."""
    ordered = _swap_pairs(words) if swapped else list(words)
    raw = b"".join((word & 0xFFFF).to_bytes(2, "big") for word in ordered)
    return raw.split(b"\0", 1)[0].decode("latin-1").strip()


def find_marker(read: Read) -> Optional[tuple[int, bool]]:
    """Look for the marker at the base addresses.

    Args:
        read: Reads holding registers of the unit.

    Returns:
        The base address and whether the words are swapped; None if no base has the marker.

    Raises:
        OSError: If the unit answers at no base (e.g. a timeout); an exception answer is no error.
            Every base is asked: some devices and gateways stay silent on addresses they do not
            have, also at 40000 when their marker is at 50000 or 0.
    """
    silence: Optional[OSError] = None
    answered = False
    for base in BASE_ADDRESSES:
        try:
            words = tuple(read(base, 2))
        except ModbusExceptionAnswer:
            answered = True
            continue
        except OSError as exc:
            silence = exc
            continue
        answered = True
        if words == MARKER:
            return base, False
        if words == MARKER[::-1]:
            return base, True
    if not answered and silence is not None:
        raise silence
    return None


def walk_models(read: Read, base: int, swapped: bool) -> tuple[ModelHeader, ...]:
    """Read the chain of models after the marker, strictly.

    Args:
        read: Reads holding registers of the unit.
        base: Address of the marker.
        swapped: The words of each register pair are swapped.

    Returns:
        The models in order, without the end marker.

    Raises:
        SunSpecError: If the chain is invalid or does not end within ``MAX_MODELS``.
        ModbusExceptionAnswer: If the unit refuses a header.
        OSError: If the unit does not answer.
    """
    models: list[ModelHeader] = []
    address = base + 2
    for _ in range(MAX_MODELS + 1):
        if address + 1 > MAX_ADDRESS:
            raise SunSpecError(f"The chain of models runs past the address space at {address}.")
        try:
            header = read(address, 2)
        except (ModbusExceptionAnswer, OSError):
            # Some devices have no length register after the end id and refuse it or stay
            # silent (pysunspec2 reads the id alone): the id alone may still end the chain.
            # Not with swapped words: the id is then the second register of the pair.
            if swapped or read(address, 1)[:1] != [END_MODEL_ID]:
                raise
            return tuple(models)
        if len(header) != 2:
            raise SunSpecError(f"Model header at {address}: {len(header)} registers.")
        model_id, length = _swap_pairs(header) if swapped else header
        if model_id == END_MODEL_ID or (model_id == 0 and length == 0):  # 0, 0: blank registers
            return tuple(models)
        if len(models) == MAX_MODELS:
            break
        if not 1 <= length <= MAX_MODEL_LENGTH or address + 2 + length > MAX_ADDRESS:
            raise SunSpecError(f"Model {model_id} at {address} has the invalid length {length}.")
        models.append(ModelHeader(model_id, address, length))
        address += 2 + length
    raise SunSpecError(f"The chain of models does not end within {MAX_MODELS} models.")


def read_common(read: Read, header: ModelHeader, swapped: bool) -> CommonModel:
    """Read the common model.

    Args:
        read: Reads holding registers of the unit.
        header: The model 1 of the chain.
        swapped: The words of each register pair are swapped.

    Raises:
        SunSpecError: If the model is no common model or too short.
        ModbusExceptionAnswer: If the unit refuses it.
        OSError: If the unit does not answer.
    """
    if header.model_id != COMMON_MODEL_ID or header.length < COMMON_MODEL_LENGTH:
        raise SunSpecError(f"No common model at {header.address}.")
    # The whole model (65 or 66 registers; at most MAX_READ_COUNT) in one read: some devices
    # refuse a read that ends inside a register pair.
    count = min(header.length, MAX_READ_COUNT)
    words = read(header.address + 2, count)
    if len(words) < COMMON_MODEL_LENGTH:
        raise SunSpecError(f"Common model at {header.address}: {len(words)} registers.")
    return CommonModel(
        manufacturer=_string(words[0:16], swapped),
        model=_string(words[16:32], swapped),
        options=_string(words[32:40], swapped),
        version=_string(words[40:48], swapped),
        serial=_string(words[48:64], swapped),
    )


def _scaled(words: Sequence[int], value_at: int, sf_at: int) -> Optional[float]:
    """A positive uint16 point with its scale factor; None if missing or not implemented."""
    if max(value_at, sf_at) >= len(words):
        return None
    value, sf = words[value_at], words[sf_at]
    if value == NOT_IMPLEMENTED_UINT16 or sf == NOT_IMPLEMENTED_SF:
        return None
    exponent = sf - 0x10000 if sf & 0x8000 else sf
    if not -10 <= exponent <= 10:  # SunSpec scale factors are -10 to 10
        return None
    scaled = value * 10.0**exponent
    return scaled if scaled > 0 else None


def read_ratings(read: Read, device: SunSpecDevice) -> Ratings:
    """Read the rated power and storage capacity of an identified device.

    Only the first instance of each model that holds a rating is read, one read per model. A
    model the unit refuses counts as missing.

    Args:
        read: Reads holding registers of the unit.
        device: The device, as ``identify`` returned it.

    Returns:
        The rated power (WRtg of model 120, else WMaxRtg of 702) and storage capacity (WHRtg of
        713, else 120, else 802); None where no model tells a valid value.

    Raises:
        OSError: If the unit does not answer.
    """
    bodies: dict[int, list[int]] = {}

    def body(model_id: int) -> list[int]:
        if model_id not in bodies:
            header = next((m for m in device.models if m.model_id == model_id), None)
            words: list[int] = []
            if header is not None:
                try:
                    words = read(header.address + 2, min(header.length, MAX_READ_COUNT))
                except ModbusExceptionAnswer:
                    words = []
            bodies[model_id] = _swap_pairs(words) if device.swapped else list(words)
        return bodies[model_id]

    def first(places: Sequence[tuple[int, int, int]]) -> Optional[float]:
        for model_id, value_at, sf_at in places:
            if any(m.model_id == model_id for m in device.models):
                value = _scaled(body(model_id), value_at, sf_at)
                if value is not None:
                    return value
        return None

    return Ratings(power_w=first(POWER_RATINGS), capacity_wh=first(CAPACITY_RATINGS))


def identify(read: Read) -> Optional[SunSpecDevice]:
    """Identify the SunSpec device of one unit.

    Args:
        read: Reads holding registers of the unit.

    Returns:
        The device; None if the unit has no marker.

    Raises:
        SunSpecError: If the marker is there but the chain or its common model is invalid, or
            the unit refuses or stops answering a read of them.
        OSError: If the unit does not answer the marker.
    """
    marker = find_marker(read)
    if marker is None:
        return None
    base, swapped = marker
    try:
        models = walk_models(read, base, swapped)
        if not models or models[0].model_id != COMMON_MODEL_ID:
            raise SunSpecError("The chain of models does not start with the common model.")
        return SunSpecDevice(base, swapped, models, read_common(read, models[0], swapped))
    except ModbusExceptionAnswer as exc:
        raise SunSpecError(
            f"SunSpec marker at {base}, but the unit refused a read of its models "
            f"(Modbus exception {exc.code})."
        ) from exc
    except OSError as exc:
        raise SunSpecError(
            f"SunSpec marker at {base}, but the unit stopped answering: {exc}"
        ) from exc
