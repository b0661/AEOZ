# One run log per energy management run

The parameter preparation of an optimization run recorded the problems it met in the
**parameter preparation log** (latest run only, in memory, `GET
.../optimization/preparation-log`). What else happened in a run, an exception that stopped a
stage, the configuration the run started with, the versions that ran it, was only in the
application log, which users rarely can or want to share. The parent project Akkudoktor-EOS added
**diagnostic reports** for failed runs (Akkudoktor-EOS/EOS#1776): a separate report written only
on failure, a fixed event enum appended by the energy management, a central list of settings
left out of its configuration snapshot, and the report ID carried in an attribute of the
exception to the REST error handler. A follow-up (Akkudoktor-EOS/EOS#1809) asks for the coverage
of the forecasts.

- **One run log per energy management run**, of both modes (`aeoz.core.emsrunlog`): run ID,
  start and end, mode, algorithm and outcome, the software versions, the configuration snapshot,
  the stages with their outcome, the issues (the problems the preparation reported and every
  other warning or error logged during the run, each with its stage), the failures (exception
  chain with file, line and function of each frame) and the forecast coverage. The preparation
  log is its `issues`; a failure is one more part of the log, not a report of its own.
- **Recording never stops a run**: every recording function catches its own errors, the number
  of entries is bounded, texts are cut and secrets in them are masked.
- **The privacy decision sits at the field**: a setting that can identify the user or the
  installation carries `json_schema_extra={"diagnostics": "omit"}`; the snapshot walks the
  configuration model and leaves it out, and masks secret values. A test fails for a
  private-looking setting without the marker.
- **The stages are records, not events**: the energy management enters a stage and ends it with
  an outcome; control flow never reads the log.
- **A run names itself**: the run ID is a field of the log; an API error that comes from a run
  carries it as the problem member `run_id`. Nothing travels in exception attributes.
- **Forecast coverage comes from the preparation**, which knows the grid, the control horizon
  and what it filled (`report_forecast_coverage()`); counts and times only, no forecast values.
- **The latest run log stays in memory; the log of a run that needs attention is saved**
  (failed, aborted or with an error) to `<data output path>/run-logs/<run_id>.json`, the newest
  `ems.run_log_keep` kept. The AEOZ application serves them (`/v1/energy-management/run-log`,
  `/run-logs`, `/run-logs/{run_id}`); AEOZdash shows them on the Plan page and the Admin page,
  where a user can share one as a prefilled GitHub issue after reviewing it.

## Considered Options

- **Port the diagnostic reports of the parent project**: rejected. A second place next to the
  preparation log to find out why a run did what it did; the event enum, the central exclusion
  list (kept in step with its test and its documentation) and the report ID in the exception are
  maintained in more places than the information they hold.
- **Write a log only for failed runs**: rejected. A run that completes with fallbacks or a filled
  forecast gap needs the same explanation; such a run is saved as well.
- **Keep the old preparation-log endpoint as an alias**: rejected. One run log, one API; the
  breaking change is listed in the changelog and AEOZdash switched in the same change.
- **Leave out the messages of exceptions and issues** as the parent does: rejected. Without them
  a log rarely explains the run; masking secrets and cutting long texts keeps them shareable.

## Consequences

- A parent change to its diagnostic reports is ported into the run log (a field, a marker, a
  stage record, an issue), never as a second report (`parent-project-port` skill); a backport
  maps the run log onto the parent's report.
- A new private setting needs the marker; the classification test enforces it.
- A new optimizer reports its fallbacks with `report_preparation_issue()` and the coverage of
  its forecast inputs with `report_forecast_coverage()`.
- `GET /v1/energy-management/optimization/preparation-log` is removed.
