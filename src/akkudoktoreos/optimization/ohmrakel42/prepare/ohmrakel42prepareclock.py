"""The clock of OHMRAKEL42 runs, read from its settings.

Kept apart from the rest of the preparation, so that the energy management can ask for the
clock without loading numba and the simulation.
"""

from akkudoktoreos.core.coreabc import get_config
from akkudoktoreos.optimization.optimizer import RunClock


def run_clock() -> RunClock:
    """The configured slot length; runs follow the site's local day.

    Returns:
        The clock of the next OHMRAKEL42 run.
    """
    config = get_config()
    return RunClock(
        slot_seconds=config.optimization.ohmrakel42.interval_sec,
        timezone=config.general.timezone,
    )
