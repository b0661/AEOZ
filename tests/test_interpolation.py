"""Tests of the CPU-independent linear interpolation."""

import bisect
import platform
import sys

import numpy as np
import pytest

from aeoz.utils.interpolation import interpolate


class TestInterpolate:
    """``interpolate`` gives what ``numpy.interp`` gives on a build that does not fuse."""

    @staticmethod
    def _cases() -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """Random points, values and arguments, with repeated points, infinities and nan."""
        rng = np.random.default_rng(30)
        cases = []
        for _ in range(2000):
            count = int(rng.integers(1, 12))
            xp = np.sort(rng.uniform(-5.0, 5.0, count))
            if count > 2 and rng.random() < 0.2:
                xp[1] = xp[2]  # a repeated point
            fp = rng.uniform(-100.0, 100.0, count)
            if rng.random() < 0.05:
                fp[rng.integers(count)] = np.inf
            x = np.concatenate([rng.uniform(-7.0, 7.0, 20), xp, [np.nan, np.inf, -np.inf]])
            cases.append((x, xp, fp))
        return cases

    @staticmethod
    def _reference(at: float, xp: np.ndarray, fp: np.ndarray) -> float:
        """The algorithm of ``numpy.interp``, one separately rounded scalar operation at a time."""
        if np.isnan(at):
            return float(fp[0]) if len(xp) == 1 else np.nan
        if len(xp) == 1 or at <= xp[0]:
            return float(fp[0])
        if at >= xp[-1]:
            return float(fp[-1])
        j = bisect.bisect_right(xp.tolist(), at) - 1
        if at == xp[j]:
            return float(fp[j])
        x0, x1, f0, f1 = (np.float64(v) for v in (xp[j], xp[j + 1], fp[j], fp[j + 1]))
        at64 = np.float64(at)
        slope = (f1 - f0) / (x1 - x0)
        result = slope * (at64 - x0) + f0
        if np.isnan(result):
            result = slope * (at64 - x1) + f1
            if np.isnan(result) and f0 == f1:
                result = f0
        return float(result)

    def test_agrees_with_separately_rounded_operations(self) -> None:
        """Each NumPy scalar operation rounds on its own: the reference is the same on every CPU."""
        with np.errstate(all="ignore"):
            for x, xp, fp in self._cases():
                expected = np.array([self._reference(float(a), xp, fp) for a in x])
                assert np.array_equal(interpolate(x, xp, fp), expected, equal_nan=True)

    @pytest.mark.skipif(
        sys.platform == "darwin" and platform.machine() == "arm64",
        reason="numpy.interp fuses multiply-add in the macOS arm64 NumPy wheels",
    )
    def test_agrees_with_numpy_bit_for_bit(self) -> None:
        """The NumPy wheels that do not fuse multiply-add give identical results."""
        with np.errstate(all="ignore"):
            for x, xp, fp in self._cases():
                expected = np.interp(x, xp, fp)
                assert np.array_equal(interpolate(x, xp, fp), expected, equal_nan=True)

    def test_a_scalar_gives_a_float(self) -> None:
        value = interpolate(0.25, [0.0, 1.0], [10.0, 20.0])
        assert type(value) is float
        assert value == 12.5

    def test_an_array_keeps_its_shape(self) -> None:
        x = np.array([[0.0, 0.5], [1.0, 2.0]])
        assert interpolate(x, [0.0, 1.0], [0.0, 2.0]).tolist() == [[0.0, 1.0], [2.0, 2.0]]

    def test_a_list_gives_an_array(self) -> None:
        assert interpolate([0.5, 1.5], [0.0, 1.0, 2.0], [0.0, 1.0, 4.0]).tolist() == [0.5, 2.5]

    def test_outside_the_points_the_end_values(self) -> None:
        assert interpolate(np.array([-1.0, 3.0]), [0.0, 2.0], [5.0, 7.0]).tolist() == [5.0, 7.0]

    def test_at_a_point_its_value_exactly(self) -> None:
        xp = [0.0, 0.1, 0.7, 1.0]
        fp = [0.9, 0.93, 0.97, 0.95]
        assert interpolate(np.array(xp), xp, fp).tolist() == fp

    def test_one_point_gives_its_value(self) -> None:
        assert interpolate(np.array([-1.0, np.nan]), [2.0], [3.0]).tolist() == [3.0, 3.0]

    @pytest.mark.parametrize(
        ("xp", "fp"),
        [([], []), ([0.0, 1.0], [1.0]), ([[0.0, 1.0]], [[1.0, 2.0]])],
    )
    def test_rejects_invalid_points(self, xp: list, fp: list) -> None:
        with pytest.raises(ValueError, match="non-empty 1-D arrays"):
            interpolate(0.5, xp, fp)
