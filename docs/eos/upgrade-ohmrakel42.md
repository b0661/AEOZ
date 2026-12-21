% SPDX-License-Identifier: Apache-2.0

# Upgrading from the OHMRAKEL42 test branch

This guide is for installations that run the OHMRAKEL42 test branch, where OHMRAKEL42 replaced
GENETIC and GENETIC0. It describes the unreleased update that brings OHMRAKEL42 to the main line
of the `EOS`: OHMRAKEL42 is one optimizer next to GENETIC and GENETIC0, and **GENETIC is the default**.
Your configuration needs a manual edit; without it, the `EOS` plans with GENETIC after the update. What
OHMRAKEL42 does is described in [OHMRAKEL42 optimization](optimohmrakel42.md).

Keep a copy of your configuration file and your data folder before you update.

## Select OHMRAKEL42 and move its settings

The test branch kept the planning settings directly under `optimization`. This version keeps
them under `optimization.ohmrakel42` and selects the optimizer with `optimization.algorithm`.

| Test branch | This version |
| --- | --- |
| (no selector, always OHMRAKEL42) | `optimization.algorithm: "OHMRAKEL42"` |
| `optimization.interval_sec` | `optimization.ohmrakel42.interval_sec` |
| `optimization.horizon_hours` | `optimization.ohmrakel42.horizon_hours` |
| `optimization.tail_horizon_hours` | `optimization.ohmrakel42.tail_horizon_hours` |
| `optimization.terminal_value_mode` | `optimization.ohmrakel42.terminal_value_mode` |
| `optimization.terminal_value_euro_per_kwh` | `optimization.ohmrakel42.terminal_value_euro_per_kwh` |
| `optimization.terminal_value_window_hours` | `optimization.ohmrakel42.terminal_value_window_hours` |
| `optimization.measurement_max_age_seconds` | `optimization.ohmrakel42.measurement_max_age_seconds` |
| `optimization.penalties` | `optimization.ohmrakel42.penalties` |
| `optimization.search.time_budget_seconds`, `effort` | `optimization.ohmrakel42.search.time_budget_seconds`, `effort` |

Do it before the first start of the new version:

1. Stop the AEOZ application and copy the configuration file (`EOS.config.json`) and the data folder.
2. In the configuration file, add `"algorithm": "OHMRAKEL42"` to `optimization` and move the keys
   of the table into a new object `optimization.ohmrakel42`.
3. Change environment variables and scripts that set the old paths, for example
   `AEOZ_OPTIMIZATION__HORIZON_HOURS` becomes `AEOZ_OPTIMIZATION__OHMRAKEL42__HORIZON_HOURS`, and a
   REST call that writes `optimization/horizon_hours` writes `optimization/ohmrakel42/horizon_hours`.
4. Start the AEOZ application and check `optimization` in AEOZdash.

If you start the new version with the old file unchanged, the automatic energy management plans
with GENETIC, and OHMRAKEL42 has its defaults when you select it later. Some flat keys
(`horizon_hours`, `tail_horizon_hours`, `terminal_value_*`, `measurement_max_age_seconds`) are
read as GENETIC or GENETIC0 settings and end up in `optimization.genetic` or `optimization.genetic0`; the others
(`interval_sec`, `penalties`, `search`) are dropped. Take the values from your copy of the old
file then, and reset `optimization.genetic` and `optimization.genetic0` if you also use GENETIC.

These settings keep their names and meaning; nothing to do:

- `thermal.*`, `presence.*` (including `presence.absences`),
- `devices.heat_sources.*`, `devices.grid_connection.*`,
- the battery settings `discharge_rates`, `pv_charge_switchable` and
  `adapter_supports_discharge_limit`; `grid_export_rates: []` still means that the battery never
  exports,
- the measurement channels of temperature and presence.

## Endpoints and flows

| Test branch | This version |
| --- | --- |
| `GET /v1/energy-management/thermal-plan` | `GET /v1/energy-management/optimization/solution/OHMRAKEL42/thermal-plan` |
| `GET /v1/energy-management/optimization/solution/OHMRAKEL42` | unchanged |
| `GET /v1/energy-management/plan`, `GET /v1/energy-management/optimization/solution` | unchanged |
| `/v1/thermal/absences` (report, back home, change, delete) | unchanged |
| `POST /v1/energy-management/run` with runtime values | `POST /v1/energy-management/optimization/run/OHMRAKEL42` |
| `POST /v1/optimize`, `POST /optimize` | run GENETIC and GENETIC0 again, not OHMRAKEL42 |
| `GET .../optimization/solution/GENETIC/pdf`, `GET /visualization_results.pdf` | reports of GENETIC and GENETIC0 |

A Node-RED flow or a script that reads the thermal plan or starts runs needs the new paths. The
run endpoint takes the same body as before (`soc`, `forecasts`, `vehicle_available`,
`heat_source_blocks`, `absences`, `changed_devices`) and returns the native solution instead of
the plan; read the plan from `GET /v1/energy-management/plan`. An unknown id in
`changed_devices` no longer rejects the run; it is ignored and logged. Flows that read the
instructions (`op_mode`, `op_factor`) or the device columns of the solution need no change. The
`genetic_*` columns of the solution exist only with at most one battery and one vehicle, as on the
test branch; with more devices use the device columns. The native solution keeps its fields;
the names of its schema in the OpenAPI document now start with `Ohmrakel42`.

## Behaviour

- **Runs are not cancelled by inputs any more.** The test branch stopped a run with an error,
  for example without an inverter, for a battery without inverter, or for forecasts that end
  too early. Now the planning replaces what does not fit (a device is left out, a missing
  forecast value gets a fallback value) and logs an error for each replacement. Check the log
  after the update; see [Devices](optimohmrakel42.md#devices) for the rules.
- A heat pump that cannot be planned is left out as before; its log entry is an error now.
- For inputs the test branch accepted, the results are the same as on the test branch.
