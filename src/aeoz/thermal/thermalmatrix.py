"""Small dense matrix arithmetic with the same result on every CPU.

The thermal models need matrix exponentials, products and linear solves of matrices with a
few rows (the room model has 4, a distribution model up to about 7). ``scipy.linalg.expm``,
``np.linalg.solve`` and the ``@`` operator call BLAS/LAPACK, whose kernels are chosen per CPU
at run time (OpenBLAS ``DYNAMIC_ARCH``, Accelerate). They sum in different orders and some use
fused multiply-add, so the last bits of a result depend on the machine. The optimizers compare
values exactly, so one bit can give a different plan for the same input.

Here every operation is done with Python floats in a fixed order: each product and sum is
rounded on its own, in the same order on every CPU. NumPy arrays appear only at the boundary.
For matrices of this size the cost is well below a millisecond per call.
"""

import math
from typing import Sequence

import numpy as np
import numpy.typing as npt

Matrix = list[list[float]]

# Padé 13 approximant of exp with scaling and squaring. The number of squarings follows the norms
# of powers of the matrix, which can be far smaller than its norm (Al-Mohy and Higham, "A new
# scaling and squaring algorithm for the matrix exponential", 2009, as scipy.linalg.expm does):
# every squaring needlessly taken amplifies the rounding errors.
_PADE13_COEFFICIENTS = (
    64764752532480000.0,
    32382376266240000.0,
    7771770303897600.0,
    1187353796428800.0,
    129060195264000.0,
    10559470521600.0,
    670442572800.0,
    33522128640.0,
    1323241920.0,
    40840800.0,
    960960.0,
    16380.0,
    182.0,
    1.0,
)
_PADE13_NORM_BOUND = 5.371920351148152


def _square(values: npt.ArrayLike, name: str) -> Matrix:
    """Return a square matrix of finite values as nested lists of Python floats."""
    array = np.asarray(values, dtype=float)
    if array.ndim != 2 or array.shape[0] != array.shape[1]:
        raise ValueError(f"{name} must be a square matrix, got shape {array.shape}.")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} must hold finite values.")
    return [[float(value) for value in row] for row in array]


def _norm(matrix: Matrix) -> float:
    """Return the 1-norm (largest column sum of magnitudes)."""
    size = len(matrix)
    return max(math.fsum(abs(matrix[row][column]) for row in range(size)) for column in range(size))


def _identity(size: int) -> Matrix:
    return [[1.0 if row == column else 0.0 for column in range(size)] for row in range(size)]


def _product(a: Matrix, b: Matrix) -> Matrix:
    """Return ``a @ b``; each element is the correctly rounded sum of its products."""
    columns = range(len(b[0]))
    inner = range(len(b))
    result = []
    for row in a:
        result_row = []
        for column in columns:
            result_row.append(math.fsum(row[k] * b[k][column] for k in inner))
        result.append(result_row)
    return result


def _combine(terms: Sequence[tuple[float, Matrix]]) -> Matrix:
    """Return the sum of ``factor * matrix`` over the terms, each element correctly rounded."""
    size = len(terms[0][1])
    return [
        [
            math.fsum(factor * matrix[row][column] for factor, matrix in terms)
            for column in range(size)
        ]
        for row in range(size)
    ]


def _solve(a: Matrix, b: Matrix) -> Matrix:
    """Return ``x`` with ``a @ x = b`` by Gaussian elimination with partial pivoting.

    Raises:
        ValueError: The matrix is singular.
    """
    size = len(a)
    left = [list(row) for row in a]
    right = [list(row) for row in b]
    for pivot in range(size):
        # The first row with the largest magnitude: the same choice on every CPU.
        best = max(range(pivot, size), key=lambda row: abs(left[row][pivot]))
        if left[best][pivot] == 0.0:
            raise ValueError("The matrix is singular.")
        left[pivot], left[best] = left[best], left[pivot]
        right[pivot], right[best] = right[best], right[pivot]
        for row in range(pivot + 1, size):
            factor = left[row][pivot] / left[pivot][pivot]
            if factor == 0.0:
                continue
            for column in range(pivot, size):
                left[row][column] -= factor * left[pivot][column]
            for column in range(len(right[row])):
                right[row][column] -= factor * right[pivot][column]
    solution = [[0.0] * len(right[0]) for _ in range(size)]
    for row in reversed(range(size)):
        for column in range(len(right[row])):
            total = right[row][column]
            for k in range(row + 1, size):
                total -= left[row][k] * solution[k][column]
            solution[row][column] = total / left[row][row]
    return solution


def matrix_exponential(a: npt.ArrayLike) -> np.ndarray:
    """Return the matrix exponential ``exp(a)``, the same on every CPU.

    Scaling and squaring with the Padé 13 approximant; the squarings follow the norms of the
    powers of the matrix, as ``scipy.linalg.expm`` does for matrices of larger norm, and the
    result agrees with scipy to rounding. A zero matrix gives the identity exactly.

    Args:
        a: A square matrix of finite values.

    Returns:
        The matrix exponential.

    Raises:
        ValueError: The matrix is not square, holds non-finite values or its exponential
            overflows.
    """
    matrix = _square(a, "The matrix")
    size = len(matrix)
    if size == 0:
        return np.zeros((0, 0))
    a2 = _product(matrix, matrix)
    a4 = _product(a2, a2)
    a6 = _product(a2, a4)
    # The smallest of the power norm estimates bounds the series well; exact norms here, as
    # the matrices are small (scipy estimates them).
    eta = max(_norm(_product(a4, a4)) ** (1 / 8), _norm(_product(a4, a6)) ** (1 / 10))
    squarings = 0
    if eta > _PADE13_NORM_BOUND:
        squarings = math.ceil(math.log2(eta / _PADE13_NORM_BOUND))
        scale = 2.0**-squarings
        matrix = [[value * scale for value in row] for row in matrix]
        a2 = [[value * scale**2 for value in row] for row in a2]
        a4 = [[value * scale**4 for value in row] for row in a4]
        a6 = [[value * scale**6 for value in row] for row in a6]
    b = _PADE13_COEFFICIENTS
    identity = _identity(size)
    u = _product(
        matrix,
        _combine(
            [
                (1.0, _product(a6, _combine([(b[13], a6), (b[11], a4), (b[9], a2)]))),
                (b[7], a6),
                (b[5], a4),
                (b[3], a2),
                (b[1], identity),
            ]
        ),
    )
    v = _combine(
        [
            (1.0, _product(a6, _combine([(b[12], a6), (b[10], a4), (b[8], a2)]))),
            (b[6], a6),
            (b[4], a4),
            (b[2], a2),
            (b[0], identity),
        ]
    )
    result = _solve(_combine([(1.0, v), (-1.0, u)]), _combine([(1.0, v), (1.0, u)]))
    for _ in range(squarings):
        result = _product(result, result)
    array = np.array(result, dtype=float)
    if not np.isfinite(array).all():
        raise ValueError("The matrix exponential overflows.")
    return array


def matrix_vector_product(a: npt.ArrayLike, x: npt.ArrayLike) -> np.ndarray:
    """Return ``a @ x`` for a matrix and a vector, the same on every CPU.

    Args:
        a: A matrix with one column per element of ``x``.
        x: A vector.

    Returns:
        The product, one element per row of ``a``.

    Raises:
        ValueError: The shapes do not fit.
    """
    matrix = np.asarray(a, dtype=float)
    vector = np.asarray(x, dtype=float)
    if matrix.ndim != 2 or vector.ndim != 1 or matrix.shape[1] != vector.shape[0]:
        raise ValueError(f"Shapes {matrix.shape} and {vector.shape} do not fit.")
    column = [[float(value)] for value in vector]
    rows = [[float(value) for value in row] for row in matrix]
    return np.array([row[0] for row in _product(rows, column)], dtype=float)


def solve_linear_system(a: npt.ArrayLike, b: npt.ArrayLike) -> np.ndarray:
    """Return ``x`` with ``a @ x = b``, the same on every CPU.

    Gaussian elimination with partial pivoting; for the well-conditioned systems of the
    thermal models it agrees with ``np.linalg.solve`` to rounding.

    Args:
        a: A square matrix of finite values.
        b: A vector or a matrix with one row per row of ``a``.

    Returns:
        The solution, shaped like ``b``.

    Raises:
        ValueError: The shapes do not fit, a value is not finite or the matrix is singular.
    """
    matrix = _square(a, "The system matrix")
    right = np.asarray(b, dtype=float)
    if right.ndim not in (1, 2) or right.shape[0] != len(matrix):
        raise ValueError(f"Shapes {np.shape(a)} and {right.shape} do not fit.")
    if not np.isfinite(right).all():
        raise ValueError("The right-hand side must hold finite values.")
    columns = right.reshape(len(matrix), -1)
    solution = _solve(matrix, [[float(value) for value in row] for row in columns])
    return np.array(solution, dtype=float).reshape(right.shape)
