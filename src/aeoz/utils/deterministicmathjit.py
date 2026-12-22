"""numba-compiled twins of ``aeoz.utils.deterministicmath`` for numba kernels.

A numba-compiled function can only call other numba-compiled functions. ``interpolate_at``
computes what its twin ``interpolate`` in ``aeoz.utils.deterministicmath`` computes, bit for bit,
one value at a time; ``ordered_matrix_vector_product`` sums the rows of a product in a fixed
order, as the kernels do. They are kept apart because importing numba costs about 57 MB of resident memory: the
modules that only need NumPy (GENETIC, the predictions, the thermal models) import
``aeoz.utils.deterministicmath`` and never load numba.

numba compiles without fast-math, so LLVM does not contract a separate multiplication and
addition into a fused multiply-add: every operation is rounded on its own, on every CPU.
"""

import numpy as np

from aeoz.utils.jit import njit


@njit
def interpolate_at(x: float, xp: np.ndarray, fp: np.ndarray) -> float:
    """Return the piecewise linear interpolant of ``(xp, fp)`` at ``x``, as ``numpy.interp``.

    The scalar twin of ``deterministicmath.interpolate``: outside ``xp`` the first or last value
    of ``fp``, at a point of ``xp`` its value exactly, ``nan`` for a ``nan`` argument (with one
    data point its value, as ``numpy.interp``).

    Args:
        x: The point to evaluate.
        xp: The increasing x-coordinates of the data points, at least one.
        fp: The y-coordinates of the data points, as many as ``xp``.

    Returns:
        The interpolated value.
    """
    count = xp.shape[0]
    if count == 1:
        return fp[0]  # numpy.interp: also for nan
    if np.isnan(x):
        return np.nan
    if x >= xp[count - 1]:
        return fp[count - 1]
    if x <= xp[0]:
        return fp[0]
    # The last point with xp[low] <= x (numpy.searchsorted, side="right"); xp[low + 1] > x, so
    # the interval is never empty.
    low = 0
    high = count
    while low < high:
        middle = (low + high) // 2
        if xp[middle] <= x:
            low = middle + 1
        else:
            high = middle
    low -= 1
    if x == xp[low]:
        return fp[low]
    slope = (fp[low + 1] - fp[low]) / (xp[low + 1] - xp[low])
    result = slope * (x - xp[low]) + fp[low]
    # numpy.interp: if nan in one direction, try the other; equal values stay.
    if np.isnan(result):
        result = slope * (x - xp[low + 1]) + fp[low + 1]
        if np.isnan(result) and fp[low] == fp[low + 1]:
            result = fp[low]
    return result


@njit
def ordered_matrix_vector_product(matrix: np.ndarray, vector: np.ndarray, out: np.ndarray) -> None:
    """Write ``matrix @ vector`` to ``out``, each row summed from the first column to the last.

    The ``@`` operator calls BLAS, whose kernels sum in other orders on other CPUs. Unlike
    ``deterministicmath.matrix_vector_product`` (correctly rounded sums) each row is a plain
    sum in a fixed order, which is what numba kernels need.

    Args:
        matrix: ``(rows, columns)`` matrix.
        vector: ``(columns,)`` vector.
        out: ``(rows,)`` result; may not alias ``vector``.
    """
    for row in range(matrix.shape[0]):
        value = 0.0
        for column in range(matrix.shape[1]):
            value += matrix[row, column] * vector[column]
        out[row] = value
