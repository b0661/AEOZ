"""OHMRAKEL42 optimizer: the only module code outside the optimizer imports (ADR 0005).

``Ohmrakel42Optimizer`` and ``Ohmrakel42Settings`` are loaded on first access, so importing the
package does not load the optimizer, numba and its simulation.
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from akkudoktoreos.optimization.ohmrakel42.ohmrakel42optimizer import (
        Ohmrakel42Optimizer,
    )
    from akkudoktoreos.optimization.ohmrakel42.ohmrakel42settings import (
        Ohmrakel42Settings,
    )

__all__ = ["Ohmrakel42Optimizer", "Ohmrakel42Settings"]


def __getattr__(name: str) -> Any:
    if name == "Ohmrakel42Optimizer":
        from akkudoktoreos.optimization.ohmrakel42.ohmrakel42optimizer import (
            Ohmrakel42Optimizer,
        )

        return Ohmrakel42Optimizer
    if name == "Ohmrakel42Settings":
        from akkudoktoreos.optimization.ohmrakel42.ohmrakel42settings import (
            Ohmrakel42Settings,
        )

        return Ohmrakel42Settings
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
