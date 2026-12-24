"""Load the 2-D grid tables without SciPy.

The self-consumption probability tables shipped in ``aeoz/data`` are
pickled ``scipy.interpolate.RegularGridInterpolator`` objects. Importing SciPy
only to evaluate them costs about 40 MB of resident memory, which matters on
small devices. ``load_grid_interpolator()`` reads those pickles without
importing SciPy and returns a ``LinearGridInterpolator`` (see
``aeoz.utils.deterministicmath``) that evaluates the same piecewise bilinear
function with the same result on every CPU: bit-identical to SciPy builds that
do not fuse multiply-add operations (e.g. the Linux wheels), while SciPy builds
that do fuse them (e.g. the macOS arm64 wheel) differ by rounding.
"""

import pickle
from pathlib import Path
from typing import Any, BinaryIO, Union

import numpy as np

from aeoz.utils.deterministicmath import LinearGridInterpolator


class _PickledRegularGridInterpolator:
    """Stand-in for ``scipy.interpolate.RegularGridInterpolator`` while unpickling."""

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.state = state


class _GridInterpolatorUnpickler(pickle.Unpickler):  # noqa: S301 - accepts only a pickled RegularGridInterpolator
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
