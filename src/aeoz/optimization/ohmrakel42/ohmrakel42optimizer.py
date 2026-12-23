"""OHMRAKEL42 behind the optimizer interface (ADR 0006).

Plans device by device (``run_planning``); the result is the frozen ``Ohmrakel42Result``. The
server and the energy management import this module at start: everything that loads numba and
the simulation is imported on first use.
"""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from aeoz.core.emplan import EnergyManagementPlan
from aeoz.optimization.ohmrakel42.prepare.ohmrakel42prepareclock import (
    run_clock as clock_of_settings,
)
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.optimization.optimizer import OptimizerApi, RunClock
from aeoz.utils.datetimeutil import DateTime

if TYPE_CHECKING:
    from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
        Ohmrakel42Parameters,
    )
    from aeoz.optimization.ohmrakel42.ohmrakel42request import (
        Ohmrakel42Request,
    )
    from aeoz.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result


class Ohmrakel42Optimizer:
    """The OHMRAKEL42 optimizer."""

    name = "OHMRAKEL42"

    def run_clock(self) -> RunClock:
        """See ``Optimizer.run_clock()``."""
        return clock_of_settings()

    async def prepare(
        self,
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Optional["Ohmrakel42Result"],
        overrides: Optional[Mapping[str, Any]] = None,
        *,
        predictions_updated: bool = False,
    ) -> "Ohmrakel42Parameters":
        """See ``Optimizer.prepare()``."""
        from aeoz.optimization.ohmrakel42 import ohmrakel42prepare

        return await ohmrakel42prepare.prepare(
            start_datetime,
            observation_datetime,
            warm_start,
            overrides,
            predictions_updated=predictions_updated,
        )

    async def prepare_from_request(
        self,
        request: "Ohmrakel42Request",
        start_datetime: DateTime,
        observation_datetime: DateTime,
        warm_start: Optional["Ohmrakel42Result"],
        overrides: Optional[Mapping[str, Any]] = None,
        *,
        predictions_updated: bool = False,
    ) -> "Ohmrakel42Parameters":
        """See ``Optimizer.prepare_from_request()``."""
        from aeoz.optimization.ohmrakel42 import ohmrakel42prepare

        return await ohmrakel42prepare.prepare_from_request(
            request,
            start_datetime,
            observation_datetime,
            warm_start,
            overrides,
            predictions_updated=predictions_updated,
        )

    def run(self, parameters: "Ohmrakel42Parameters") -> "Ohmrakel42Result":
        """See ``Optimizer.run()``."""
        from aeoz.optimization.ohmrakel42.ohmrakel42algorithm import (
            run_planning,
            warm_start_of,
        )
        from aeoz.optimization.ohmrakel42.ohmrakel42result import (
            Ohmrakel42Result,
        )

        outcome = run_planning(parameters.task, parameters.warm_start, parameters.changed_devices)
        # The outcome's task may be the one without heat pumps (see ``run_planning``).
        return Ohmrakel42Result(outcome, warm_start_of(outcome.task, outcome.plan))

    def api(self) -> OptimizerApi:
        """See ``Optimizer.api()``."""
        from aeoz.optimization.ohmrakel42 import ohmrakel42api

        return ohmrakel42api.api()

    async def convert(
        self, parameters: "Ohmrakel42Parameters", result: "Ohmrakel42Result"
    ) -> tuple[OptimizationSolution, EnergyManagementPlan]:
        """See ``Optimizer.convert()``."""
        from aeoz.optimization.ohmrakel42 import ohmrakel42convert

        return await ohmrakel42convert.convert(parameters, result)
