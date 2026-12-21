"""Linear interpolation like ``numpy.interp`` with the same result on every CPU.

``numpy.interp`` is compiled C code. It computes ``slope * (x - xp[j]) + fp[j]``, which a compiler
may fuse into one multiply-add instruction with a single rounding. The macOS arm64 wheels of
NumPy are built that way, the Linux x86-64 wheels are not, so the last bit of a result can differ
between platforms. The optimizers compare values exactly, so one bit can give a different plan.

``interpolate`` computes the same formula with separate NumPy multiplications and additions,
each rounded on its own, in the same order as ``numpy.interp``. Its results are bit-identical to
``numpy.interp`` on builds that do not fuse, and the same on every CPU.
"""

from typing import Sequence, overload

import numpy as np
import numpy.typing as npt


@overload
def interpolate(x: float, xp: npt.ArrayLike, fp: npt.ArrayLike) -> float: ...


@overload
def interpolate(
    x: np.ndarray | Sequence[float], xp: npt.ArrayLike, fp: npt.ArrayLike
) -> np.ndarray: ...


def interpolate(
    x: float | np.ndarray | Sequence[float], xp: npt.ArrayLike, fp: npt.ArrayLike
) -> float | np.ndarray:
    """Return the piecewise linear interpolant of ``(xp, fp)`` at ``x``, as ``numpy.interp``.

    Outside ``xp`` the first or last value of ``fp`` is returned; at a point of ``xp`` its value
    exactly; ``nan`` for a ``nan`` argument (with one data point its value, as ``numpy.interp``).

    Args:
        x: The point or points to evaluate.
        xp: The increasing x-coordinates of the data points.
        fp: The y-coordinates of the data points, as many as ``xp``.

    Returns:
        A float for a scalar ``x``, otherwise an array shaped like ``x``.

    Raises:
        ValueError: ``xp`` and ``fp`` are empty, not one-dimensional or of different length.
    """
    points = np.asarray(xp, dtype=float)
    values = np.asarray(fp, dtype=float)
    if points.ndim != 1 or values.ndim != 1 or points.shape != values.shape or not points.size:
        raise ValueError(
            f"xp and fp must be non-empty 1-D arrays of the same length, got shapes "
            f"{points.shape} and {values.shape}."
        )
    scalar = np.ndim(x) == 0
    at = np.asarray(x, dtype=float)
    if points.size == 1:
        result = np.full(at.shape, values[0])  # numpy.interp: also for nan
    else:
        # Interval with points[j] <= x < points[j + 1]; the ends are replaced below.
        low = np.clip(np.searchsorted(points, at, side="right") - 1, 0, points.size - 2)
        high = low + 1
        with np.errstate(divide="ignore", invalid="ignore"):
            slope = (values[high] - values[low]) / (points[high] - points[low])
            result = slope * (at - points[low]) + values[low]
            # numpy.interp: if nan in one direction, try the other; equal values stay.
            retry = np.isnan(result)
            if retry.any():
                other = slope * (at - points[high]) + values[high]
                other = np.where(
                    np.isnan(other) & (values[low] == values[high]), values[low], other
                )
                result = np.where(retry, other, result)
        result = np.where(at == points[low], values[low], result)
        result = np.where(at <= points[0], values[0], result)
        result = np.where(at >= points[-1], values[-1], result)
        result = np.where(np.isnan(at), np.nan, result)
    return float(result) if scalar else np.asarray(result, dtype=float)
