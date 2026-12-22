"""Tests of the arithmetic with the same result on every CPU."""

import bisect
import math
import platform
import sys
from typing import Any

import numba
import numpy as np
import pytest
import scipy.linalg
from test_thermaldistribution import air, buffered, building, water

from aeoz.thermal.thermaldistribution import _continuous_dynamics
from aeoz.thermal.thermalmodels import ThermalRC2Parameters
from aeoz.utils import deterministicmath
from aeoz.utils.deterministicmath import (
    exponential,
    interpolate,
    matrix_exponential,
    matrix_vector_product,
    solve_linear_system,
)
from aeoz.utils.deterministicmathjit import (
    interpolate_at,
    ordered_matrix_vector_product,
)


def room_model() -> ThermalRC2Parameters:
    return ThermalRC2Parameters(
        room_loss_per_hour=0.05,
        room_mass_exchange_per_hour=0.8,
        mass_capacity_ratio=8.0,
        electric_gain_kelvin_per_kwh=1.2,
    )


def room_generator(seconds: float) -> np.ndarray:
    """The generator of ``rc2_transition`` for an interval."""
    model = room_model()
    a = np.zeros((4, 4))
    loss, exchange, ratio = (
        model.room_loss_per_hour,
        model.room_mass_exchange_per_hour,
        model.mass_capacity_ratio,
    )
    a[:2, :2] = [[-loss - exchange, exchange], [exchange / ratio, -exchange / ratio]]
    a[0, 2], a[0, 3] = model.electric_gain_kelvin_per_kwh / 1000, loss
    return a * seconds / 3600


def distribution_generator(settings: Any, seconds: float, integrals: bool = False) -> np.ndarray:
    """The generator of ``build_distribution_dynamics`` (or of ``step_distribution``)."""
    a, b, e, _, _ = _continuous_dynamics(building(), settings, None)
    n = len(b)
    size = 2 * n + 2 if integrals else n + 2
    augmented = np.zeros((size, size))
    augmented[:n, :n], augmented[:n, n], augmented[:n, n + 1] = a, b, e
    if integrals:
        augmented[n + 2 :, :n] = np.eye(n)
    return augmented * seconds


def relative_error(value: np.ndarray, reference: np.ndarray) -> float:
    return float(np.max(np.abs(value - reference)) / np.max(np.abs(reference)))


class TestMatrixExponential:
    """Tests of ``matrix_exponential``."""

    @pytest.mark.parametrize("seconds", [1.0, 60.0, 900.0, 3600.0, 86400.0, 864000.0])
    def test_agrees_with_scipy_for_the_room_model(self, seconds: float) -> None:
        generator = room_generator(seconds)
        assert relative_error(matrix_exponential(generator), scipy.linalg.expm(generator)) < 1e-12

    @pytest.mark.parametrize(
        ("settings", "seconds", "integrals"),
        [
            (water, 60.0, False),
            (water, 3600.0, False),
            (air, 900.0, False),
            (buffered, 3600.0, False),
            (water, 600.0, True),
            (buffered, 86400.0, True),
        ],
    )
    def test_agrees_with_scipy_for_the_distribution_models(
        self, settings: Any, seconds: float, integrals: bool
    ) -> None:
        generator = distribution_generator(settings(), seconds, integrals)
        assert relative_error(matrix_exponential(generator), scipy.linalg.expm(generator)) < 1e-12

    def test_agrees_with_scipy_for_stable_matrices(self) -> None:
        # Scales up to those of the thermal models (a room over ten days, a distribution over
        # a day); far beyond, the exponential underflows towards 1e-250 and loses meaning.
        rng = np.random.default_rng(28)
        for size in (2, 5, 7):
            for scale in (1e-6, 1.0, 100.0):
                matrix = rng.normal(size=(size, size))
                matrix -= np.diag(np.abs(matrix).sum(axis=1) + 0.1)
                generator = matrix * scale / size
                expected = scipy.linalg.expm(generator)
                assert relative_error(matrix_exponential(generator), expected) < 1e-12

    def test_a_large_matrix_with_vanishing_powers(self) -> None:
        """Many squarings: the norm is huge, but the matrix squares to zero."""
        generator = np.array([[0.0, 1e40], [0.0, 0.0]])
        np.testing.assert_allclose(
            matrix_exponential(generator), [[1.0, 1e40], [0.0, 1.0]], rtol=1e-15, atol=0
        )

    def test_a_zero_matrix_gives_the_identity_exactly(self) -> None:
        assert np.array_equal(matrix_exponential(np.zeros((4, 4))), np.eye(4))

    def test_the_core_uses_python_floats_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Exponential, product and solve run without NumPy: no ``@``, no BLAS/LAPACK."""
        matrix = deterministicmath._rows(distribution_generator(buffered(), 3600.0, True))
        # The exponential is always invertible; the generator itself has zero rows.
        transition = deterministicmath._exponential(matrix)
        expected = (
            transition,
            deterministicmath._product(matrix, matrix),
            deterministicmath._solve(transition, matrix),
        )

        class NoNumpy:
            def __getattr__(self, name: str) -> Any:
                raise AssertionError(f"numpy.{name} used by the CPU-independent core")

        monkeypatch.setattr(deterministicmath, "np", NoNumpy())
        assert (
            deterministicmath._exponential(matrix),
            deterministicmath._product(matrix, matrix),
            deterministicmath._solve(transition, matrix),
        ) == expected
        assert all(type(value) is float for row in expected[0] for value in row)

    @pytest.mark.parametrize(
        ("matrix", "message"),
        [
            (np.zeros((2, 3)), "square matrix"),
            (np.array([[np.nan, 0.0], [0.0, 1.0]]), "finite values"),
            (np.array([[1000.0]]), "overflows"),
            (np.full((2, 2), 1.2e154), "overflows"),
        ],
    )
    def test_rejects_invalid_matrices(self, matrix: np.ndarray, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            matrix_exponential(matrix)


class TestExponential:
    """The exponential of one value, without the C math library."""

    def test_agrees_with_math_exp_to_two_units_in_the_last_place(self) -> None:
        for value in np.linspace(-745.0, 709.0, 2909).tolist() + [1e-300, -1e-300]:
            expected = math.exp(value)
            assert abs(exponential(value) - expected) <= 2 * math.ulp(expected), value

    def test_the_decay_factors_of_the_thermal_models(self) -> None:
        """The decay of a room mass step and of an emitter interval, to the last bits."""
        for value in (-0.8 / 8.0 / 60, -0.8 / 8.0 / 12, -150.0 * 900 / 400_000):
            assert abs(exponential(value) - math.exp(value)) <= math.ulp(math.exp(value))

    def test_zero_gives_one_exactly(self) -> None:
        assert exponential(0.0) == 1.0

    def test_below_the_smallest_subnormal_gives_zero(self) -> None:
        assert exponential(-746.0) == 0.0
        assert exponential(-1e300) == 0.0

    def test_uses_python_floats_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        expected = exponential(-3.7)

        class NoNumpy:
            def __getattr__(self, name: str) -> Any:
                raise AssertionError(f"numpy.{name} used by the CPU-independent core")

        class NoExp:
            def __getattr__(self, name: str) -> Any:
                if name in ("exp", "expm1", "log", "pow"):
                    raise AssertionError(f"math.{name} used by the CPU-independent core")
                return getattr(math, name)

        monkeypatch.setattr(deterministicmath, "np", NoNumpy())
        monkeypatch.setattr(deterministicmath, "math", NoExp())
        assert exponential(-3.7) == expected
        assert type(expected) is float

    @pytest.mark.parametrize(
        ("value", "message"),
        [
            (710.0, "overflows"),
            (math.inf, "finite"),
            (-math.inf, "finite"),
            (math.nan, "finite"),
            (True, "finite"),
        ],
    )
    def test_rejects_invalid_exponents(self, value: float, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            exponential(value)


class TestMatrixVectorProduct:
    """Tests of ``matrix_vector_product``."""

    def test_agrees_with_numpy(self) -> None:
        rng = np.random.default_rng(28)
        matrix, vector = rng.normal(size=(3, 5)), rng.normal(size=5)
        np.testing.assert_allclose(
            matrix_vector_product(matrix, vector), matrix @ vector, rtol=0, atol=1e-15
        )

    def test_rejects_shapes_that_do_not_fit(self) -> None:
        with pytest.raises(ValueError, match="do not fit"):
            matrix_vector_product(np.zeros((2, 3)), np.zeros(2))

    def test_an_empty_vector_gives_zeros(self) -> None:
        assert matrix_vector_product(np.zeros((2, 0)), np.zeros(0)).tolist() == [0.0, 0.0]

    @pytest.mark.parametrize(
        ("matrix", "vector"),
        [
            ([[1e308, 1e308]], [1.5, 1.5]),  # the sum overflows
            ([[1e200]], [1e200]),  # a single product overflows
        ],
    )
    def test_rejects_an_overflowing_product(
        self, matrix: list[list[float]], vector: list[float]
    ) -> None:
        with pytest.raises(ValueError, match="overflows"):
            matrix_vector_product(matrix, vector)


class TestSolveLinearSystem:
    """Tests of ``solve_linear_system``."""

    @pytest.mark.parametrize("columns", [None, 3])
    def test_agrees_with_numpy(self, columns: int | None) -> None:
        rng = np.random.default_rng(28)
        matrix = rng.normal(size=(5, 5)) + 5 * np.eye(5)
        right = rng.normal(size=5 if columns is None else (5, columns))
        solution = solve_linear_system(matrix, right)
        assert solution.shape == right.shape
        np.testing.assert_allclose(solution, np.linalg.solve(matrix, right), rtol=0, atol=1e-14)

    def test_pivots_on_a_zero_diagonal(self) -> None:
        solution = solve_linear_system([[0.0, 1.0], [1.0, 0.0]], [2.0, 3.0])
        assert solution.tolist() == [3.0, 2.0]

    def test_an_empty_system_has_an_empty_solution(self) -> None:
        assert solve_linear_system(np.zeros((0, 0)), np.zeros(0)).shape == (0,)

    def test_rejects_a_singular_matrix(self) -> None:
        with pytest.raises(ValueError, match="singular"):
            solve_linear_system([[1.0, 2.0], [2.0, 4.0]], [1.0, 1.0])

    def test_rejects_shapes_that_do_not_fit(self) -> None:
        with pytest.raises(ValueError, match="do not fit"):
            solve_linear_system(np.eye(2), np.zeros(3))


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


class TestInterpolateAt:
    """The numba twin ``interpolate_at`` gives what ``interpolate`` gives, bit for bit."""

    def test_agrees_with_interpolate_bit_for_bit(self) -> None:
        with np.errstate(all="ignore"):
            for x, xp, fp in TestInterpolate._cases():
                expected = interpolate(x, xp, fp)
                actual = np.array([interpolate_at(float(at), xp, fp) for at in x])
                assert np.array_equal(actual, expected, equal_nan=True)

    def test_is_compiled(self) -> None:
        """Numba kernels can only call compiled functions."""
        assert isinstance(interpolate_at, numba.core.registry.CPUDispatcher)


class TestOrderedMatrixVectorProduct:
    """``ordered_matrix_vector_product`` sums each row from the first column to the last."""

    def test_sums_each_row_in_order(self) -> None:
        rng = np.random.default_rng(67)
        for rows, columns in [(1, 1), (4, 4), (3, 7)]:
            matrix = rng.uniform(-1.0e3, 1.0e3, (rows, columns))
            vector = rng.uniform(-1.0e-3, 1.0e3, columns)
            out = np.full(rows, np.nan)
            ordered_matrix_vector_product(matrix, vector, out)
            expected = []
            for row in matrix:
                value = 0.0
                for factor, element in zip(row, vector):
                    value += float(factor) * float(element)
                expected.append(value)
            assert out.tolist() == expected

    def test_takes_a_column_of_a_matrix(self) -> None:
        """The warm start multiplies columns of a gain matrix, which are not contiguous."""
        matrix = np.array([[1.0, 2.0], [3.0, 4.0]])
        gains = np.array([[1.0, 5.0], [2.0, 6.0]])
        out = np.zeros(2)
        ordered_matrix_vector_product(matrix, gains[:, 1], out)
        assert out.tolist() == [17.0, 39.0]
