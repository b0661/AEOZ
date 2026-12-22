"""Load the 2-D grid tables without SciPy and evaluate them with SciPy or NumPy.

The self-consumption probability tables shipped in ``aeoz/data`` are
pickled ``scipy.interpolate.RegularGridInterpolator`` objects. Importing SciPy
only to evaluate them costs about 40 MB of resident memory, which matters on
small devices. ``load_grid_interpolator()`` reads those pickles without
importing SciPy and returns a ``LinearGridInterpolator`` (see
``aeoz.utils.deterministicmath``) that evaluates the same piecewise bilinear
function, bit-identical to SciPy builds that do not fuse multiply-add
operations (e.g. the Linux wheels). Builds that do fuse them (e.g. the macOS
arm64 wheel) differ only by rounding (about 1e-16).

``SwitchableGridInterpolator`` chooses the evaluation per call: SciPy (the
default, unchanged behaviour) or the NumPy implementation. SciPy is imported
only when it is actually used.
"""

import pickle
import threading
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO, Callable, Optional, Union

import numpy as np

from aeoz.utils.deterministicmath import LinearGridInterpolator


class _PickledRegularGridInterpolator:
    """Stand-in for ``scipy.interpolate.RegularGridInterpolator`` while unpickling."""

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.state = state


class _GridInterpolatorUnpickler(pickle.Unpickler):
    """Unpickler that only accepts a pickled SciPy RegularGridInterpolator.

    SciPy classes are replaced by stand-ins, so SciPy is never imported; any
    other global is rejected.
    """

    _NUMPY_GLOBALS = {
        ("numpy._core.multiarray", "_reconstruct"),
        ("numpy.core.multiarray", "_reconstruct"),
        ("numpy", "ndarray"),
        ("numpy", "dtype"),
    }

    def find_class(self, module: str, name: str) -> Any:
        if module.startswith("scipy.interpolate") and name == "RegularGridInterpolator":
            return _PickledRegularGridInterpolator
        if module.startswith("scipy.") and name == "asarray":
            # Array conversion helper stored on the interpolator; not needed here.
            return np.asarray
        if (module, name) in self._NUMPY_GLOBALS:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"Unexpected object {module}.{name} in grid interpolator.")


def load_grid_interpolator(source: Union[str, Path, BinaryIO]) -> LinearGridInterpolator:
    """Load a pickled 2-D linear ``RegularGridInterpolator`` without SciPy.

    Args:
        source: Path to the pickle file or an open binary file.

    Returns:
        The interpolator as ``LinearGridInterpolator``.

    Raises:
        pickle.UnpicklingError: If the file holds anything else than a 2-D linear
            ``RegularGridInterpolator``.
    """
    if isinstance(source, (str, Path)):
        with open(source, "rb") as file:
            pickled = _GridInterpolatorUnpickler(file).load()
    else:
        pickled = _GridInterpolatorUnpickler(source).load()
    if not isinstance(pickled, _PickledRegularGridInterpolator):
        raise pickle.UnpicklingError("File does not hold a RegularGridInterpolator.")
    state = pickled.state
    if state.get("method") != "linear":
        raise pickle.UnpicklingError(f"Unsupported interpolation method {state.get('method')}.")
    if state.get("bounds_error"):
        raise pickle.UnpicklingError("Interpolators with bounds_error=True are not supported.")
    return LinearGridInterpolator(
        grid=state["_grid"], values=state["_values"], fill_value=state.get("fill_value")
    )


class GridInterpolatorBackend(StrEnum):
    """How the self-consumption tables are evaluated."""

    SCIPY = "scipy"
    NUMPY = "numpy"


class SwitchableGridInterpolator:
    """Evaluate a grid table with SciPy or with ``LinearGridInterpolator``.

    ``backend`` is called on every evaluation and returns the backend to use, so
    a configuration change applies to the next evaluation. The SciPy
    ``RegularGridInterpolator`` is built from the same grid, values and fill
    value the pickle holds (``method="linear"``, ``bounds_error=False``) on its
    first use; with the NumPy backend SciPy is never imported.

    Args:
        linear: The table, as loaded by ``load_grid_interpolator()``.
        backend: Returns the backend for the next evaluation.
    """

    def __init__(
        self,
        linear: LinearGridInterpolator,
        backend: Callable[[], Union[str, GridInterpolatorBackend]],
    ) -> None:
        self._linear = linear
        self._backend = backend
        self._scipy: Optional[Any] = None
        self._lock = threading.Lock()

    @property
    def grid(self) -> tuple[np.ndarray, ...]:
        """Grid coordinates per axis."""
        return self._linear.grid

    @property
    def values(self) -> np.ndarray:
        """Values on the grid."""
        return self._linear.values

    @property
    def fill_value(self) -> Union[float, None]:
        """Value for points outside the grid."""
        return self._linear.fill_value

    def _scipy_interpolator(self) -> Any:
        if self._scipy is None:
            with self._lock:
                if self._scipy is None:
                    from scipy.interpolate import RegularGridInterpolator

                    self._scipy = RegularGridInterpolator(
                        self._linear.grid,
                        self._linear.values,
                        method="linear",
                        bounds_error=False,
                        fill_value=self._linear.fill_value,
                    )
        return self._scipy

    def __call__(self, xi: Any) -> np.ndarray:
        """Interpolate at points ``xi`` of shape ``(..., 2)``."""
        if self._backend() == GridInterpolatorBackend.NUMPY:
            return self._linear(xi)
        return self._scipy_interpolator()(xi)


def configured_grid_interpolator_backend() -> GridInterpolatorBackend:
    """Backend from ``optimization.self_consumption_interpolator``; SciPy if unavailable."""
    try:
        from aeoz.core.coreabc import get_config

        return GridInterpolatorBackend(get_config().optimization.self_consumption_interpolator)
    except Exception:
        return GridInterpolatorBackend.SCIPY
