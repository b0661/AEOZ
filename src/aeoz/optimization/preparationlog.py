"""Report the problems the parameter preparation of an optimization run meets.

Parameter preparation never fails: an invalid or missing input gets a fallback and the problem
is reported. An optimizer's parameter preparation reports a problem with
``report_preparation_issue()``: it writes the application log and adds an entry with the
component, the parameter and the consequence to the run log of the energy management run
(``aeoz.core.emsrunlog``), so users can see why the optimization input differs from their
configuration.

Reporting never raises: reporting a problem must not stop the preparation.
"""

from typing import Optional

from aeoz.core.emsrunlog import RunSeverity, report_run_issue

# Title of the problem the REST API answers with while there is no preparation log.
NO_PREPARATION_LOG_TITLE = "Preparation log retrieval failed"


def report_preparation_issue(
    severity: RunSeverity,
    component: str,
    message: str,
    parameter: Optional[str] = None,
    consequence: Optional[str] = None,
    log_prefix: str = "",
) -> None:
    """Log a problem of the parameter preparation and add it to the open run log.

    The application log gets ``log_prefix``, ``message`` and ``consequence`` as one line. Without
    an open run log (e.g. outside an energy management run) the problem is only logged. A
    problem already in the log is not added again. Never raises.

    Args:
        severity: ``"ERROR"`` for an invalid or missing input, ``"WARNING"`` for a fallback that
            may be intended.
        component: Configuration section or part of AEOZ the problem is in, e.g.
            ``"optimization.genetic"`` or ``"devices.batteries.battery1"``.
        message: The problem in plain words; no secrets and no large values. Secrets in the
            forms listed in ``aeoz.core.emsrunlog`` are masked in the entry.
        parameter: Name of the parameter concerned, if any.
        consequence: Fallback applied or what was left out, if any.
        log_prefix: Prefix of the line in the application log only, e.g. ``"GENETIC: "``.
    """
    report_run_issue(
        severity,
        component,
        message,
        parameter=parameter,
        consequence=consequence,
        log_prefix=log_prefix,
        depth=2,
    )
