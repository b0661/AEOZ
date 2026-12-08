"""Tests of the CPU-independent matrix arithmetic of the thermal models."""

from typing import Any

import numpy as np
import pytest
import scipy.linalg
from test_thermaldistribution import air, buffered, building, water

from aeoz.optimization.ohmrakel42.prepare.ohmrakel42preparethermalinput import (
    steady_reference,
)
from aeoz.thermal.thermaldistribution import (
    _continuous_dynamics,
    build_distribution_dynamics,
    step_distribution,
)
from aeoz.thermal.thermallearning import rc2_transition
from aeoz.thermal.thermalmatrix import (
    matrix_exponential,
    matrix_vector_product,
    solve_linear_system,
)
from aeoz.thermal.thermalmodels import ThermalRC2Parameters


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

    def test_a_zero_matrix_gives_the_identity_exactly(self) -> None:
        assert np.array_equal(matrix_exponential(np.zeros((4, 4))), np.eye(4))

    def test_the_result_does_not_depend_on_numpy_linear_algebra(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        generator = distribution_generator(buffered(), 3600.0, True)
        expected = matrix_exponential(generator)
        monkeypatch.setattr(np, "dot", _forbidden)
        monkeypatch.setattr(np, "matmul", _forbidden)
        monkeypatch.setattr(np.linalg, "solve", _forbidden)
        assert np.array_equal(matrix_exponential(generator), expected)

    @pytest.mark.parametrize(
        ("matrix", "message"),
        [
            (np.zeros((2, 3)), "square matrix"),
            (np.array([[np.nan, 0.0], [0.0, 1.0]]), "finite values"),
            (np.array([[1000.0]]), "overflows"),
        ],
    )
    def test_rejects_invalid_matrices(self, matrix: np.ndarray, message: str) -> None:
        with pytest.raises(ValueError, match=message):
            matrix_exponential(matrix)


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

    def test_rejects_a_singular_matrix(self) -> None:
        with pytest.raises(ValueError, match="singular"):
            solve_linear_system([[1.0, 2.0], [2.0, 4.0]], [1.0, 1.0])

    def test_rejects_shapes_that_do_not_fit(self) -> None:
        with pytest.raises(ValueError, match="do not fit"):
            solve_linear_system(np.eye(2), np.zeros(3))


def _forbidden(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("BLAS/LAPACK called on the thermal parameter path")


class TestThermalPathWithoutBlas:
    """The thermal models compute their matrices without BLAS/LAPACK."""

    @pytest.fixture(autouse=True)
    def forbid_blas(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(scipy.linalg, "expm", _forbidden)
        monkeypatch.setattr(np.linalg, "solve", _forbidden)

    def test_room_transition(self) -> None:
        transition = rc2_transition(room_model(), 900.0)
        assert np.array_equal(transition, matrix_exponential(room_generator(900.0)))

    def test_distribution_dynamics_and_steady_reference(self) -> None:
        a, b, e = build_distribution_dynamics(building(), water(), seconds=900.0)
        temperatures, heat_w = steady_reference(a, b, e, outdoor_c=0.0, room_c=21.0)
        assert temperatures[0] == pytest.approx(21.0)
        assert heat_w > 0

    def test_distribution_step(self) -> None:
        result = step_distribution(
            building(),
            water(),
            [20.0] * 4,
            thermal_power_w=2000.0,
            outdoor_temperature_c=5.0,
            seconds=600.0,
        )
        assert abs(result.total_energy_balance_error_j) < 1e-5
