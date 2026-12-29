"""SunSpec over Modbus: marker, word order, model chain and common model on recorded registers."""

from typing import Optional

import pytest

from aeoz.adapter.controllers.sunspec.sunspecmodbus import (
    MAX_MODELS,
    ModbusExceptionAnswer,
    Ratings,
    SunSpecError,
    identify,
    read_ratings,
)

# Model ids of an SMA Sunny Tripower 10.0 Smart Energy, read only on unit 126 (40001: exception 2).
# Lengths of the vendor and storage models are standard lengths, not recorded.
STP_SE_MODELS = [
    (11, 13), (12, 98), (103, 50), (120, 26), (121, 30), (122, 44), (123, 24), (64870, 250),
    (160, 48), (701, 153), (702, 50), (703, 17), (704, 65), (705, 65), (706, 55), (707, 141),
    (708, 141), (709, 135), (710, 135), (711, 32), (713, 7), (714, 68),
]  # fmt: skip


def text(value: str, registers: int) -> list[int]:
    """A SunSpec string of ``registers`` registers, NUL padded."""
    raw = value.encode("latin-1").ljust(registers * 2, b"\0")
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw), 2)]


def swap(words: list[int]) -> list[int]:
    return [words[i ^ 1] if (i ^ 1) < len(words) else words[i] for i in range(len(words))]


def common(serial: str = "3015596511", length: int = 66) -> list[int]:
    """Model 1 of the STP SE of the probe."""
    body = (
        text("SMA", 16)
        + text("STP10.0-3SE-40", 16)
        + text("", 8)
        + text("4.08.39.R", 8)
        + text(serial, 16)
        + [126]
    )
    return [1, length, *body, *([0] * (length - len(body)))]


class Registers:
    """Holding registers of one unit; a read of an address it lacks answers exception 2."""

    def __init__(self, words: Optional[dict[int, int]] = None, refuse: tuple[int, ...] = ()):
        self.words = dict(words or {})
        self.refuse = refuse
        self.reads: list[tuple[int, int]] = []

    def put(self, address: int, values: list[int]) -> "Registers":
        self.words.update({address + i: value for i, value in enumerate(values)})
        return self

    def read(self, address: int, count: int) -> list[int]:
        self.reads.append((address, count))
        if address in self.refuse or any(
            a not in self.words for a in range(address, address + count)
        ):
            raise ModbusExceptionAnswer(2)
        return [self.words[a] for a in range(address, address + count)]


class Silent(Registers):
    """A device at ``base`` that does not answer at ``silent`` (e.g. a gateway's exception 11)."""

    def __init__(self, base: int, silent: int) -> None:
        super().__init__(device(base=base).words)
        self.silent = silent

    def read(self, address: int, count: int) -> list[int]:
        if address == self.silent:
            raise TimeoutError("no answer")
        return super().read(address, count)


class Quiet(Registers):
    """A unit that does not answer a read of an address it lacks (instead of exception 2)."""

    def read(self, address: int, count: int) -> list[int]:
        if any(a not in self.words for a in range(address, address + count)):
            raise TimeoutError("no answer")
        return super().read(address, count)


def device(
    base: int = 40000,
    swapped: bool = False,
    models: list[tuple[int, int]] = STP_SE_MODELS,
    end: bool = True,
    bodies: Optional[dict[int, list[int]]] = None,
) -> Registers:
    """A SunSpec device: marker, model 1, the models (``bodies``, else zeros) and the end marker."""
    flip = swap if swapped else list
    words = flip([0x5375, 0x6E53]) + flip(common())
    for model_id, length in models:
        body = (list((bodies or {}).get(model_id, [])) + [0] * length)[:length]
        words += flip([model_id, length]) + flip(body)
    if end:
        words += flip([0xFFFF, 0])
    return Registers(refuse=(base + 1,)).put(base, words)


# Model 120 (nameplate) and 713 (storage capacity) of the STP 10.0 SE, read from the real device:
# WRtg 1000 × 10^1 W, WHRtg 205 × 10^2 Wh, MaxChaRte/MaxDisChaRte 1060 × 10^1 W; WHRtg 20500 Wh.
STP_SE_120 = [82, 1000, 1, 1000, 1, 600, 600, 64936, 64936, 1, 435, 65535, 32768, 32768, 32768,
              32768, 65532, 205, 2, 65535, 0, 1060, 1, 1060, 1, 32768]  # fmt: skip
STP_SE_713 = [20500, 65535, 37, 96, 0, 0, 0]
STP_SE_BODIES = {120: STP_SE_120, 713: STP_SE_713}


def body(length: int, **values: int) -> list[int]:
    """A model body of zeros with ``values`` at their offsets, e.g. ``body(50, _0=5000)``."""
    words = [0] * length
    for at, value in values.items():
        words[int(at[1:])] = value
    return words


class TestIdentify:
    def test_the_stp_se_of_the_probe(self) -> None:
        """SunS at 40000, the common model and the chain; 50000 and 0 are not asked."""
        registers = device().put(50000, [0xFFFF, 0xFFFF]).put(0, [0xFFFF, 0xFFFF])

        found = identify(registers.read)

        assert found is not None
        assert (found.base_address, found.swapped) == (40000, False)
        assert [m.model_id for m in found.models] == [1] + [m for m, _ in STP_SE_MODELS]
        address = {m.model_id: m.address for m in found.models}
        assert (address[120] + 2, address[713] + 2) == (40239, 41684)  # bodies, as on the device
        assert found.common.manufacturer == "SMA"
        assert found.common.model == "STP10.0-3SE-40"
        assert (found.common.version, found.common.serial) == ("4.08.39.R", "3015596511")
        assert registers.reads[1] == (40002, 2)  # headers in pairs, model 1 whole
        assert (40004, 66) in registers.reads
        assert not any(address in (50000, 0) for address, _ in registers.reads)

    @pytest.mark.parametrize(
        ("registers", "expected"),
        [
            (device(base=50000), (50000, False)),
            (device(base=0), (0, False)),
            (device(swapped=True), (40000, True)),  # strings swapped too
            (Registers().put(40000, [0xFFFF, 0xFFFF]).put(50000, [0, 0]), None),  # values, no SunS
            (Registers(), None),  # exceptions everywhere
            (Silent(base=0, silent=50000), (0, False)),  # an exception at 40000, then silent
            (Silent(base=50000, silent=40000), (50000, False)),  # silent at 40000
        ],
    )
    def test_marker_bases_and_word_order(self, registers: Registers, expected) -> None:
        found = identify(registers.read)
        if expected is None:
            assert found is None
        else:
            assert found is not None and (found.base_address, found.swapped) == expected
            assert found.common.model == "STP10.0-3SE-40"

    @pytest.mark.parametrize(
        ("models", "end", "message"),
        [
            ([(11, 0)], True, "invalid length 0"),
            ([(11, 30000), (12, 30000)], True, "invalid length"),  # past the address space
            ([(100 + i, 1) for i in range(MAX_MODELS)], True, "does not end"),
            ([(11, 13)], False, "refused a read"),  # no end: the header and its fallback refused
        ],
    )
    def test_the_walk_is_strict(self, models, end: bool, message: str) -> None:
        with pytest.raises(SunSpecError, match=message):
            identify(device(models=models, end=end).read)

    def test_layouts_of_real_devices(self) -> None:
        """Model 1 first and repeated (meters); the end id alone or blank registers end it."""
        registers = Registers().put(40000, [0x5375, 0x6E53, 11, 1, 0, 0xFFFF, 0])
        with pytest.raises(SunSpecError, match="common model"):
            identify(registers.read)
        # SolarEdge with a meter: 1, 103, the meter's 1 and 203 (Technical Note v3.3, table 3)
        found = identify(device(models=[(103, 50), (1, 65), (203, 105)]).read)
        assert found is not None and [m.model_id for m in found.models] == [1, 103, 1, 203]
        assert found.common.serial == "3015596511"  # of the first model 1
        end = 40000 + 2 + (2 + 66) + (2 + 50)  # after the marker, model 1 and model 103
        for tail, kind in (([0xFFFF], Registers), ([0xFFFF], Quiet), ([0, 0], Registers)):
            # the length register refused, not answered; blank registers
            registers = kind(device(models=[(103, 50)], end=False).put(end, tail).words)
            found = identify(registers.read)
            assert found is not None and [m.model_id for m in found.models] == [1, 103]

    @pytest.mark.parametrize(
        ("registers", "expected"),
        [
            (device(bodies=STP_SE_BODIES), Ratings(10000.0, 20500.0)),  # the STP SE
            (device(swapped=True, bodies=STP_SE_BODIES), Ratings(10000.0, 20500.0)),
            # 713 not implemented: WHRtg of the nameplate, 205 × 10^2
            (device(bodies={120: STP_SE_120, 713: [0xFFFF]}), Ratings(10000.0, 20500.0)),
            # WRtg not implemented: WMaxRtg of 702 (W_SF 0); a battery model 802 (WHRtg_SF 2)
            (
                device(
                    models=[(120, 26), (702, 50), (802, 62)],
                    bodies={
                        120: body(26, _1=0xFFFF),
                        702: body(50, _0=5000),
                        802: body(62, _1=96, _51=2),
                    },
                ),
                Ratings(5000.0, 9600.0),
            ),
            (device(models=[(103, 50)]), Ratings()),  # no rating model: a plain inverter
            (device(models=[(120, 26)], bodies={120: body(26, _1=1000, _2=0x8000)}), Ratings()),
        ],
    )
    def test_ratings(self, registers: Registers, expected: Ratings) -> None:
        """WRtg (120, else 702) and WHRtg (713, else 120, else 802) with scale factors."""
        found = identify(registers.read)
        assert found is not None
        assert read_ratings(registers.read, found) == expected
