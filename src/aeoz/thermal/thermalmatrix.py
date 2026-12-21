"""Small dense matrix arithmetic with the same result on every CPU.

The thermal models need matrix exponentials, products and linear solves of matrices with a
few rows (the room model has 4, a distribution model up to about 7). ``scipy.linalg.expm``,
``np.linalg.solve`` and the ``@`` operator call BLAS/LAPACK, whose kernels are chosen per CPU
at run time (OpenBLAS ``DYNAMIC_ARCH``, Accelerate). They sum in different orders and some use
fused multiply-add, so the last bits of a result depend on the machine. The optimizers compare
values exactly, so one bit can give a different plan for the same input.

Here every operation is an IEEE 754 addition, multiplication, division or scaling by a power
of two (``math.ldexp``, exact while the values stay normal) on Python floats, in a fixed order, and every sum is correctly
rounded (``math.fsum``); no function of the C math library (``exp``, ``log``, ``pow``) is
used. The result is the same on every CPU. NumPy arrays appear only at the boundary. For
matrices of this size the cost is well below a millisecond per call.
"""

import math
from typing import Sequence

import numpy as np
import numpy.typing as npt

Matrix = list[list[float]]

# Padé 13 approximant of exp with scaling and squaring (Higham 2005). The number of squarings
# follows the norms of powers of the matrix, which can be far smaller than its norm: the
# estimate eta_4 = max(||A^8||^(1/8), ||A^10||^(1/10)) of Al-Mohy and Higham, "A new scaling and
# squaring algorithm for the matrix exponential", 2009, with exact norms. Every squaring
# needlessly taken amplifies the rounding errors. scipy.linalg.expm takes the smaller of eta_3
# and eta_4 plus a correction, so it may square fewer times; this choice is conservative.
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
# Its 8th and 10th power, by multiplication only: the squaring count compares the norms of
# A^8 and A^10 with them instead of taking roots and logarithms, which come from the C math
# library and may round differently between platforms.
_PADE13_BOUND_2 = _PADE13_NORM_BOUND * _PADE13_NORM_BOUND
_PADE13_BOUND_8 = (_PADE13_BOUND_2 * _PADE13_BOUND_2) * (_PADE13_BOUND_2 * _PADE13_BOUND_2)
_PADE13_BOUND_10 = _PADE13_BOUND_8 * _PADE13_BOUND_2
# ln 2 split as in fdlibm (Cody and Waite): the high part has 32 significant bits, so k * high
# is exact for every |k| < 2**21, the low part carries the rest. 1/ln 2 rounds k only.
_LN2_HIGH = 6.93147180369123816490e-01
_LN2_LOW = 1.90821492927058770002e-10
_INVERSE_LN2 = 1.44269504088896338700e00
# exp() of a larger exponent overflows, of a smaller one rounds to 0.
_EXPONENT_MAX = 709.782712893384
_EXPONENT_MIN = -745.1332191019412


def _rows(array: np.ndarray) -> Matrix:
    """Return a two-dimensional array as nested lists of Python floats."""
    return [[float(value) for value in row] for row in array]


def _square_matrix(values: npt.ArrayLike, name: str) -> Matrix:
    """Return a square matrix of finite values as nested lists of Python floats.

    Raises:
        ValueError: The values are not a square matrix or not all finite.
    """
    array = np.asarray(values, dtype=float)
    if array.ndim != 2 or array.shape[0] != array.shape[1]:
        raise ValueError(f"{name} must be a square matrix, got shape {array.shape}.")
    if not np.isfinite(array).all():
        raise ValueError(f"{name} must hold finite values.")
    return _rows(array)


def _norm(matrix: Matrix) -> float:
    """Return the 1-norm (largest column sum of magnitudes)."""
    size = len(matrix)
    return max(math.fsum(abs(matrix[row][column]) for row in range(size)) for column in range(size))


def _identity(size: int) -> Matrix:
    return [[1.0 if row == column else 0.0 for column in range(size)] for row in range(size)]


def _scaled(matrix: Matrix, exponent: int) -> Matrix:
    """Return ``matrix * 2**exponent``, exact for every element that stays normal."""
    return [[math.ldexp(value, exponent) for value in row] for row in matrix]


def _product(a: Matrix, b: Matrix) -> Matrix:
    """Return ``a @ b``; each element is the correctly rounded sum of its products."""
    columns = range(len(b[0]))
    inner = range(len(b))
    return [[math.fsum(row[k] * b[k][column] for k in inner) for column in columns] for row in a]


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


def _exponential(matrix: Matrix) -> Matrix:
    """Return ``exp(matrix)`` by scaling and squaring with the Padé 13 approximant."""
    size = len(matrix)
    a2 = _product(matrix, matrix)
    a4 = _product(a2, a2)
    a6 = _product(a2, a4)
    # The fewest squarings s with eta_4 <= bound * 2**s, eta_4 = max(||A^8||^(1/8),
    # ||A^10||^(1/10)): ||A^8|| <= (bound * 2**s)**8 and ||A^10|| <= (bound * 2**s)**10.
    norm8 = _norm(_product(a4, a4))
    norm10 = _norm(_product(a4, a6))
    if not (math.isfinite(norm8) and math.isfinite(norm10)):
        raise OverflowError("The powers of the matrix overflow.")
    squarings = 0
    # Scaling the norms down never overflows (ldexp raises instead of returning inf).
    while (
        math.ldexp(norm8, -8 * squarings) > _PADE13_BOUND_8
        or math.ldexp(norm10, -10 * squarings) > _PADE13_BOUND_10
    ):
        squarings += 1
    if squarings:
        matrix = _scaled(matrix, -squarings)
        a2 = _scaled(a2, -2 * squarings)
        a4 = _scaled(a4, -4 * squarings)
        a6 = _scaled(a6, -6 * squarings)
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
    return result


def matrix_exponential(a: npt.ArrayLike) -> np.ndarray:
    """Return the matrix exponential ``exp(a)``, the same on every CPU.

    Scaling and squaring with the Padé 13 approximant; the number of squarings follows the
    norms of the powers of the matrix. The result agrees with ``scipy.linalg.expm`` to
    rounding for the matrices of the thermal models. A zero matrix gives the identity exactly.

    Args:
        a: A square matrix of finite values.

    Returns:
        The matrix exponential.

    Raises:
        ValueError: The matrix is not square, holds non-finite values or its exponential
            overflows.
    """
    matrix = _square_matrix(a, "The matrix")
    if not matrix:
        return np.zeros((0, 0))
    try:
        array = np.array(_exponential(matrix), dtype=float)
    except OverflowError as error:
        raise ValueError("The matrix exponential overflows.") from error
    if not np.isfinite(array).all():
        raise ValueError("The matrix exponential overflows.")
    return array


def exponential(value: float) -> float:
    """Return ``exp(value)``, the same on every CPU.

    ``math.exp`` comes from the C math library, whose result is not guaranteed to be
    correctly rounded: the last bit may differ between glibc variants, musl and macOS. Here
    ``value = k * ln 2 + r`` with an integer ``k`` and ``|r| <= ln 2 / 2`` (Cody and Waite),
    ``exp(r)`` is the Padé 13 approximant of ``matrix_exponential`` (no squaring at this
    magnitude) and ``exp(value) = exp(r) * 2**k`` (``math.ldexp``, exact while normal). The
    result is within a few units in the last place of the exact value.

    Args:
        value: A finite exponent.

    Returns:
        The exponential; 0 below the smallest subnormal float.

    Raises:
        ValueError: The value is not finite or its exponential overflows.
    """
    if isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"The exponent must be a finite number, got {value!r}.")
    value = float(value)
    if value > _EXPONENT_MAX:
        raise ValueError("The exponential overflows.")
    if value < _EXPONENT_MIN:
        return 0.0
    k = round(value * _INVERSE_LN2)
    reduced = (value - k * _LN2_HIGH) - k * _LN2_LOW
    try:
        return math.ldexp(_exponential([[reduced]])[0][0], k)
    except OverflowError as error:
        raise ValueError("The exponential overflows.") from error


def matrix_vector_product(a: npt.ArrayLike, x: npt.ArrayLike) -> np.ndarray:
    """Return ``a @ x`` for a matrix and a vector, the same on every CPU.

    Args:
        a: A matrix with one column per element of ``x``.
        x: A vector.

    Returns:
        The product, one element per row of ``a``.

    Raises:
        ValueError: The shapes do not fit or the product overflows.
    """
    matrix = np.asarray(a, dtype=float)
    vector = np.asarray(x, dtype=float)
    if matrix.ndim != 2 or vector.ndim != 1 or matrix.shape[1] != vector.shape[0]:
        raise ValueError(f"Shapes {matrix.shape} and {vector.shape} do not fit.")
    if vector.shape[0] == 0:
        return np.zeros(matrix.shape[0])
    try:
        product = _product(_rows(matrix), _rows(vector.reshape(-1, 1)))
    except OverflowError as error:
        raise ValueError("The matrix-vector product overflows.") from error
    result = np.array([row[0] for row in product], dtype=float)
    if not np.isfinite(result).all():
        raise ValueError("The matrix-vector product overflows.")
    return result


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
        ValueError: The shapes do not fit, a value is not finite, the matrix is singular or
            the solution overflows.
    """
    matrix = _square_matrix(a, "The system matrix")
    right = np.asarray(b, dtype=float)
    if right.ndim not in (1, 2) or right.shape[0] != len(matrix):
        raise ValueError(f"Shapes {np.shape(a)} and {right.shape} do not fit.")
    if not np.isfinite(right).all():
        raise ValueError("The right-hand side must hold finite values.")
    if not matrix:
        return np.zeros(right.shape)
    try:
        solution = np.array(_solve(matrix, _rows(right.reshape(len(matrix), -1))), dtype=float)
    except OverflowError as error:
        raise ValueError("The solution overflows.") from error
    if not np.isfinite(solution).all():
        raise ValueError("The solution overflows.")
    return solution.reshape(right.shape)
