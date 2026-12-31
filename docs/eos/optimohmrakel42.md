% SPDX-License-Identifier: Apache-2.0

# OHMRAKEL42 optimization

## Introduction

OHMRAKEL42 is an optimizer of the `EOS` next to GENETIC and GENETIC0. It plans batteries, electric
vehicles, household appliances and heat pumps on one time grid of 15 minutes or one hour. Select
it with `optimization.algorithm: OHMRAKEL42`; its settings are under `optimization.ohmrakel42`.
GENETIC stays the default algorithm.

```json
{
  "optimization": {
    "algorithm": "OHMRAKEL42",
    "ohmrakel42": {
      "interval_sec": 900,
      "horizon_hours": 24,
      "tail_horizon_hours": 48,
      "terminal_value_mode": "AUTO"
    }
  }
}
```

Coming from the OHMRAKEL42 test branch? Read the [upgrade guide](upgrade-ohmrakel42.md) first.

## How it works in short

The plan decides, per device and time slot, a few control values. The search improves the plan
device by device:

1. It starts from an empty plan, or from the plan of the last run moved by the slots that have
   passed (**warm start**).
2. For one device at a time it computes the best control values over the whole control horizon with
   dynamic programming over the state of the device (a heat pump: the exact solution of a
   linear program over its heat power), against the current plans of all other devices. Two
   orders of the devices are tried from scratch, and the better result counts. With a warm
   start, the plan of the last run competes with the searches from scratch: it is kept, which
   keeps the plan calm, unless a search from scratch is cheaper by more than 0.01 EUR. A plan
   that fails the check of the allowed values (including the electric power limit of a heat
   pump) never wins while another one passes it. The statistics of the solution name the winner
   (`winner`: `warm` or `cold`).
3. A new plan is accepted only if the exact objective of the whole house falls. The result is
   never worse than the start plan.

The objective is the cost balance (import cost, storage cost, minus feed-in revenue) minus the
value of the energy left in the batteries, minus the value of the energy stored in a vehicle above
its target (`soc_value_steps`), plus penalties: missed vehicle charge target, missed periodic full
charge, a battery below its reserve for unplanned consumption, import above the grid connection
limit, and leaving the comfort band of a heat pump zone. The value of a vehicle counts at its
deadline (or at the end of the horizon), like its target; the plan then charges beyond the target
where the energy costs less than it is worth. A vehicle whose value steps are too large for its
capacity (not a finite number) is planned without them, with an error in the log. The forecast
tail that values the stored energy uses the same import limit and price, and the levels the
batteries may have. It ends before the first slot with a missing value or with negative PV or load
energy. The search is deterministic: the same input gives the same plan.

```mermaid
flowchart TD
  A["Configuration, measurements, forecasts<br/>become the planning task"]
  B["Objective<br/>costs, penalties, value of stored energy"]
  C["Start plan<br/>empty or last plan (warm start)"]
  subgraph S["Device by device search"]
    D1["Battery, vehicle<br/>dynamic programming over the state of charge"]
    D2["Household appliance<br/>every allowed start slot"]
    D3["Heat pump<br/>linear program over the heat power"]
    G{"Exact simulation of the whole house:<br/>is the cost lower?"}
    N["Next device, until no move saves"]
    D1 --> G
    D2 --> G
    D3 --> G
    G -- "yes: take the move, no: drop it" --> N
  end
  O["Output: solution, instructions, thermal plan"]
  A --> B --> C --> S --> O
  classDef linear fill:#FAEEDA,stroke:#854F0B,color:#633806
  class D3 linear
```

With direct marketing enabled, each battery can sell stored energy at the power levels in
its `grid_export_rates`. An empty list disables sales from that battery. PV surplus can still
feed into the grid within the connection limit. Beyond the control horizon, EOS pools the
stored energy of all house batteries to estimate its future value. This preview uses only
export levels shared by all of them and limits each level to the combined output of the
individual battery and inverter pairs. If they share no level, the preview assigns no sale
value to stored energy. When PV and batteries feed in together, the pooled estimate can
differ from a per-inverter simulation. Within the control horizon, EOS simulates each pair
and uses each battery's own export levels.

The control horizon (`horizon_hours`) is the part of the plan that issues commands. After it, the
tail horizon (`tail_horizon_hours`) values the energy left in the batteries (`terminal_value_mode:
AUTO`); the tail issues no commands. `FIXED` credits every stored kWh with
`terminal_value_euro_per_kwh` instead. If the forecast duration (`prediction.hours`) or a forecast
series ends earlier, the tail is shortened; the terminal value report of the native solution names
the cause.

## Linear and nonlinear parts

Almost nothing in a house is linear. One more kWh of load costs only the lost feed-in while
PV surplus lasts, and the full import price after that. The inverter efficiency depends on
the load. The battery efficiency and power limits depend on the power and the state of
charge. Direct PV consumption is the expected `min(load, pv)` over the load of each minute.
Grid and inverter limits cut the power off.

The simulation of a plan (`ohmrakel42kernel.py` and `ohmrakel42simulate.py`, compiled with
numba) computes all of this slot by slot, and the objective turns the result into EUR. Every
plan is judged there. The methods that build a plan differ by device:

<!-- pyml disable line-length -->
| Part | Method | Approximation |
| --- | --- | --- |
| Battery, vehicle | Dynamic programming over a grid of states of charge: backwards for the best value of each state, then forwards from the measured state. Every transition is one exactly simulated slot. | The grid of states. The later states of the other devices stay as planned. |
| Two storages together | Pair move: the same search over both grids, within a corridor around the current plan. | The corridor. |
| Household appliance | Every allowed start slot is simulated in full, the best counts. | None. |
| Heat pump | Linear program over the heat power of every slot, solved with HiGHS. | See below. |
| Value of stored energy | With `terminal_value_mode` `AUTO` (default), dynamic programming backwards over the forecast tail, once per run. | The grid of stored energy. |
| Guard | Exact simulation and objective of the whole house. A move is taken only if the cost falls. | None. |
<!-- pyml enable line-length -->

The heat pump is the only linear part. A zone has two or three temperature states, so a grid
over them would grow too fast, and the building model is linear in the heat anyway. The
electricity cost is not: for every slot EOS simulates about a dozen heat levels against the
current plan of the other devices, including the later battery states, and gives the program
the lower convex hull of that cost curve. Starts enter as a convex bound, the shortfall below
the comfort minimum as tiers with rising prices, and the electric power limit as linear rows.
HiGHS solves this model exactly. Where the hull lies below the true cost curve, the result can
look cheaper than it is. It is therefore only a candidate: the guard simulates it exactly and
drops it if the whole house gets more expensive.

## Control values

Per device and time slot the plan decides:

- **Battery**: a discharge ceiling on levels (`discharge_rates`), a grid charge level
  (`charge_rates`), PV charging on or off, a PV charge limit (with
  `adapter_supports_pv_charge_limit` and an export limit), and an export level (direct marketing
  only).
- **Electric vehicle**: a charge level (`charge_rates`). A vehicle charges only while it is
  plugged in (`vehicle_available` of a run request) and not before `charge_start_datetime`; a
  slot that begins before that moment is not used.
- **Household appliance**: the start slot of every cycle, out of the slots its windows, deadline,
  cycles per day and gap allow.
- **Heat pump**: the heat power, continuous from 0 to the maximum of the slot (below the first
  operating point the heat pump time-shares).

A discharge level is an **upper limit**: the battery covers at most this share of its rated
discharge power, never more than the load that is left. The levels apply only with
`adapter_supports_discharge_limit: true`, see [Discharge control](#discharge-control); otherwise,
and with `discharge_rates: []` or `[1.0]`, the battery discharges on or off. Charging from PV
surplus is always on unless `pv_charge_switchable` or `adapter_supports_pv_charge_limit` is set
for the battery. `grid_export_rates: []` means that the battery never exports to the grid.

### PV charging under an export limit

Without a PV charge limit a battery that charges takes the whole PV surplus. Under
`devices.grid_connection.export_limit_w` the feed-in then drops below the limit while the battery
charges, and the battery is full before the PV peak is over. With
`devices.batteries.<id>.adapter_supports_pv_charge_limit` the plan also sets the **power** the
battery takes from PV surplus per time slot. The search can then feed PV in up to the export
limit first and store only what would be curtailed.

For 10 kWp on a clear day, an export limit of 6 kW, a 10 kWh battery with 5 kW at 10 % and
500 W of load, quarter-hour slots and a fixed feed-in tariff:

| Plan | Curtailed |
| --- | --- |
| PV charging always on (default) | 14.6 kWh |
| `pv_charge_switchable` | 8.5 kWh |
| `adapter_supports_pv_charge_limit` | 5.7 kWh |
| Least possible with this battery | 5.7 kWh |

The limit is sent in watts as `pv_charge_limit_w`, in every instruction of the battery and in the
solution column `<id>_pv_charge_limit_w`. The rated charge power stands for "no limit", so a
controller can apply the value of each instruction as it is:

- The battery charges from PV surplus with at most this power and the rest is fed in. The
  inverter must be able to limit PV charging while discharging for the load stays possible
  (`SELF_CONSUMPTION` with a limit of 0 W covers the load and feeds all surplus in).
- The value comes from the PV and load forecast. If more PV arrives, it is curtailed at the export
  limit until the next planning run raises the value.
- Remove the limit when no current plan is available, e.g. after a lost connection to EOS.

If less PV arrives than forecast, the battery still charges with up to this power, also while the
feed-in is below the export limit. It may still end the day with less energy than a battery that
charges from sunrise on. The next planning run corrects the plan with the new forecast, and a
battery reserve (`reserve_soc_percentage`) keeps energy from planned discharge. Limits that do not
bind are lifted: a battery that is planned full, but had to discharge unexpectedly, charges again.

If the battery cannot store the whole excess of the following day, energy sold before the peak
makes room for it. This needs no further setting: with direct marketing enabled the search sells
stored energy whenever the cost balance improves, also at a fixed tariff.

With a grid import limit (`devices.grid_connection.import_limit_w`) two battery settings help to use
it. `charge_power_step_w` lets batteries and vehicles fill the limit in steps of that power between
their smallest and largest charge rate, not only at their charge rates. With
`adapter_supports_peak_shaving`, a held battery still covers the import above the limit, and its grid
charging is cut to what is left of the limit after the vehicles and the other batteries; its
instructions carry the limit as `peak_shaving_threshold_w`, and the plan relies on a controller that
applies it. Both are off by default. The import limit stays a penalty, so a plan can still exceed it.

For the heat pump the `EOS` sets temperature targets and limits, not a power set point. The planned
electric power is a forecast of consumption. The end-of-slot target uses the following slot's
temperature band. With a presence forecast, the current slot's protection minimum sets the lower
control limit, and the optimizer uses the occupied comfort minimum to price a colder room. For
example, with 14 °C protection and a 20 °C occupied minimum, a planned room temperature of 19 °C
can be sent as the target with a lower limit of 14 °C. When heating is available the target
respects the protection minima of the current and following slots. A blocked slot disables
heating and can report a target and lower limit below protection.

## Settings

| Setting | Meaning |
| --- | --- |
| `optimization.ohmrakel42.interval_sec` | Slot length, 900 or 3600 s (default 3600) |
| `optimization.ohmrakel42.horizon_hours` | Control horizon, default 24 h |
| `optimization.ohmrakel42.tail_horizon_hours` | Tail horizon after the control horizon, default 48 h, 0 disables it |
| `optimization.ohmrakel42.terminal_value_mode` | `AUTO` (default) or `FIXED`, see above |
| `optimization.ohmrakel42.measurement_max_age_seconds` | Maximum age of a measured state of charge, default 900 s |
| `optimization.ohmrakel42.penalties` | `ev_soc_miss`, `battery_full_charge_miss`, `ac_charge_break_even` |
| `optimization.ohmrakel42.search.effort` | `LOW`, `NORMAL` (default) or `HIGH` |
| `optimization.ohmrakel42.search.time_budget_seconds` | Stop new search moves after this time, default none |
| `devices.batteries.<id>.discharge_rates` | Discharge levels with a capable adapter, default 0.1 … 1.0 |
| `devices.batteries.<id>.pv_charge_switchable` | PV charging may be switched off per slot, default off |
| `devices.batteries.<id>.adapter_supports_pv_charge_limit` | PV charge power limited per slot, default off |
| `devices.batteries.<id>.reserve_soc_percentage` | Reserve for unplanned consumption, default off |
| `devices.batteries.<id>.reserve_soc_time_windows` | Active windows, see [Automatic Optimization](optimauto.md) |
| `devices.batteries.<id>.reserve_mode` | `window` (default): a state of charge to keep; `load_margin`: more load ahead |
| `optimization.ohmrakel42.penalties.battery_reserve_miss` | Per percent point below the reserve and hour, default 10 |
| `devices.grid_connection.import_limit_w`, `export_limit_w` | Limits at the grid connection point |
| `devices.grid_connection.import_limit_penalty_eur_per_kwh` | Price of exceeding the import limit, default 10 |
| `devices.heat_sources.<id>.comfort_penalty_eur_per_kh`, `protection_penalty_eur_per_kh` | Default 100 and 1000 |

After the time budget expires, the planner finishes a move in progress and may try a bounded
heat fallback for heat sources with no heat scheduled.

All settings are listed in the [configuration reference](../_generated/config.md); the fields
OHMRAKEL42 reads carry the scope label `OHMRAKEL42`.

### Devices

All configured batteries, vehicles, inverters and household appliances take part. An inverter
belongs to its battery by `battery_id`; an inverter without `battery_id` serves PV only. The state
of charge comes from a fresh measurement (`measurement_max_age_seconds`, 900 s by default, so that
a single energy management run without a reading still uses the last one); without one, a storage
starts at **0 %** and the solution carries a warning (`battery_soc_missing`,
`vehicle_soc_missing`).

The planning never stops because of the configuration, a forecast or a measurement. An input
that does not fit is replaced, and the log carries an error naming the input and what replaced
it:

- A device that cannot be resolved, a battery without inverter, or a household appliance that
  cannot be planned (for example one with `deadline_policy: STRICT` whose deadline cannot be met)
  is left out. Devices beyond the maximum of their group (`devices.max_batteries`,
  `max_electric_vehicles`, `max_inverters`, `max_home_appliances`), and a device whose id an
  earlier device already uses, are left out too.
- The results are published in columns that start with the device id. A device whose columns
  would overwrite those of an earlier device or of the house is left out, for example the vehicle
  `bat_grid` next to the battery `bat` (`bat_grid_charge`), or a vehicle named `grid_consumption`.
  Devices count in the order batteries, vehicles, household appliances, heat sources.
- An inverter whose battery is missing runs without battery. If a battery has several
  inverters, the first keeps it. See [Several inverters at one battery](#several-inverters-at-one-battery).
- Without any inverter the run plans grid energy only: no PV, no batteries.
- Missing forecast values in the control horizon: PV 0, the load of a household with
  3000 kWh per year, the last known price and feed-in tariff. Without any known price, no
  battery charges from the grid in that run.
- A control horizon that is not positive is 24 h; a missing `prediction.hours` is 48 h, and one
  shorter than the control horizon is extended to it.

### Several inverters at one battery

OHMRAKEL42 can assign a battery to one inverter. If several refer to the same battery, the first
keeps it. The others run without that battery and the run log records the conflict.

For an inverter serving PV alone, send `null` to `PUT /v1/config/devices/inverters/<id>/battery_id`.

Otherwise, keep one of the inverters, remove the others, and give it the values of all of them. The plan then treats
them as one device and does not say how to split the power. If one of them has a temperature sensor, keep that one. Its
temperature then applies to all of them.

Make the changes in this order to prevent an adapter from restoring the old settings.

1. If values come from Home Assistant, remove the entries of the removed inverters from `config_entity_ids` and
   `device_measurement_entity_ids`. Also remove the entries in `config_entity_ids` for every setting that you change in
   the next steps, including `inverter_profile` and `battery_profile`, because they replace your value at every fetch.
   `PUT /v1/config/adapter/homeassistant/config_entity_ids` and `.../device_measurement_entity_ids` replace all entries.
2. Calculate the values, see the three cases below. They belong in the `profile_adjustment` of the inverter and in its
   [profile](#inverter-profiles). Save a custom profile under a new name and select it in the next step.
3. Set the inverters with `PUT /v1/config/devices/inverters`. This replaces all of them, so include the inverters of
   other batteries and those that only serve PV.
4. Check `effective_max_charge_power_w` and `effective_max_discharge_power_w` of the battery with
   `GET /v1/config/devices/batteries`. If they are lower than what the battery and the combined inverter can do, raise
   `max_charge_power_w` and `max_discharge_power_w` in its `profile_adjustment`. If its profile holds the limit, save
   an own profile with a higher one under a new name and select it. Without any limit, generic profiles like
   `generic-lfp` use 5000 W. A single `charge_efficiency` or `discharge_efficiency` can depend on this power, see
   [Using one known efficiency](#using-one-known-efficiency).

`PUT /v1/config` is not suitable for steps 1 and 3, it keeps the removed entries. Afterwards, Home Assistant can deliver
a combined value again, in the unit of the setting, e.g. W: EOS does not convert it.

#### Equal inverters

If all of them have the same profile and the same settings, multiply these values by their number, where they are set:

- `nominal_power_w`, `max_power_w` and `max_ac_charge_power_w` in the `profile_adjustment`,
- `nominal_power_w`, `max_ac_charge_power_w` and `standby_power_w` in the profile (`generic-hybrid` has 13 W of standby
  power).

Leave everything else as it is. Power and limits are then exact at every temperature, the efficiencies if the inverters
share the power equally.

#### Different inverters without a temperature sensor

EOS assumes 45 °C. Save a custom profile with these values:

| Field | Value |
| --- | --- |
| `nominal_power_w` | Sum of the nominal powers (from the `profile_adjustment`, otherwise from the profile) |
| `standby_power_w` | Sum of the standby powers |
| `dc_to_ac_efficiency`, `ac_to_dc_efficiency` | See [Efficiencies](#efficiencies-of-different-inverters) |
| `ac_charge_limits_total_charge` | See [Charging from PV](#charging-from-pv-with-different-inverters) |
| `max_ac_charge_power_w`, `power_derating` | Leave them out |

Replace the `profile_adjustment` by `max_power_w`, the sum of `effective_max_power_w`, and `max_ac_charge_power_w`,
the sum of `effective_max_ac_charge_power_w`. `GET /v1/config/devices/inverters` returns the `effective_*` values, read
them before the change and count `null` as 0. The power and the limits are then exact.

#### Different inverters with a temperature sensor

Save the same profile, but with the limits at each temperature. Use 45 °C, which EOS assumes without a recent
measurement, the highest temperature that the sensor reaches, and every lower `temperature_degC` of the profiles.
`power_derating` needs at least two temperatures. Calculate for each inverter at each of them:

- Power: nominal power × `power_fraction` (1 without `power_derating`), but at most the `max_power_w` of its
  `profile_adjustment`.
- AC charge power: the smallest of this power, the `max_ac_charge_power_w` of its profile × `power_fraction`, and the
  `max_ac_charge_power_w` of its `profile_adjustment`. It is 0 if its `ac_to_dc_efficiency` is set to 0.

| Field | Value |
| --- | --- |
| `power_derating` | At each temperature the sum of the powers ÷ the new `nominal_power_w` |
| `max_ac_charge_power_w` | Sum of the AC charge powers ÷ the new `power_fraction`, the smallest over all temperatures |

Remove the `profile_adjustment`. If no inverter may charge from the grid, leave `max_ac_charge_power_w` out of the
profile and set it to 0 in the `profile_adjustment`. Otherwise leave out the temperatures at which the sum of the AC
charge powers is 0 for this limit.

The limit in the profile falls with the power in the heat. If the inverters have fixed limits in their
`profile_adjustment`, a fixed limit can fit better: leave `max_ac_charge_power_w` out of the profile and set it in the
`profile_adjustment` to the smallest of the sums that are not 0.

The power is then exact at the temperatures used. In between, the plan uses at most what the inverters can do together.
Charging from the grid is approximate, with both limits:

- The plan can charge with less than possible, at all temperatures.
- If the sum of the AC charge powers is 0 at a temperature, the plan can charge with more than possible there and up to
  the next temperature used. With the limit in the profile, this needs another inverter that still has power there.

(efficiencies-of-different-inverters)=

#### Efficiencies of different inverters

Use the average at each load fraction, weighted by the nominal power. For `ac_to_dc_efficiency`, use only the inverters
that may charge from the grid, and multiply the load fractions of the result by the sum of their nominal powers ÷ the
new `nominal_power_w`. If there are none, use the curve of any profile.

Start with the curve of the profile. If the `profile_adjustment` of an inverter sets own efficiencies, use for it:

- `dc_to_ac_efficiency_curve`: this curve.
- A single value, if its profile does not set `scale_efficiency_curves`: this value at each load fraction.
- A single value, if its profile sets `scale_efficiency_curves`: the curve of the profile with scaled losses, see
  [Using one known efficiency](#using-one-known-efficiency). The value applies at the nominal power, capped by
  `max_power_w`, and for charging also by both `max_ac_charge_power_w`, each without derating.

The average is an approximation, because the losses depend on how the inverters split the power.
`dc_to_ac_efficiency_reference_load_fraction` stays that of the inverter that you keep.

(charging-from-pv-with-different-inverters)=

#### Charging from PV with different inverters

`ac_charge_limits_total_charge` comes from the `profile_adjustment`, otherwise from the profile. If it differs, there is
no exact value: with `true`, PV and grid together charge with at most the planned grid charge power while the battery
charges from the grid, for all inverters. With `false`, PV can add to it.

### Heat pump

A heat source becomes a thermal device if it is `enabled`, of kind `heat_pump` with a performance
map, and bound to exactly one enabled zone in `thermal.zones`. The zone needs building parameters
(`model_parameters`), a comfort band (`comfort`) and the measurement keys of the room and outdoor
temperature; the heat source needs `electric_power_measurement_key`. The start state is
estimated from the measured histories, see [thermal measurements](measurement.md).

With a presence area (`thermal.zones.<id>.presence_area_id`), the planner weights the cost of
falling below the occupied comfort minimum by the chance of someone being home. The same
probability interpolates the upper temperature limit and the final temperature used to value
stored heat. A reported absence uses its configured temperature band. Its minimum comes from
`thermal.zones.<id>.absence_minimum_temperature_c`, then from `unoccupied_comfort`, and otherwise
defaults to 14 °C. Protection is priced independently of occupancy. A detection counts as presence
for `presence.occupancy_hold_seconds` (default 600 s); `ignore_windows` are local clock times.
For a partially elapsed quarter hour the forecast starts at the observation time. An hourly slot
uses the highest effective comfort weight of its quarters. The prediction frame includes
`<source_id>_presence_probability` (may be empty) and `<source_id>_presence_comfort_weight` for
sources with a presence forecast. Unknown presence, a reported return and manual comfort use full
weight; manual away and a reported absence use zero weight. Provisional history uses full weight
unless `presence.allow_provisional_setback` is enabled. The presence
forecast learns from the presence channel of the zone, see [presence](prediction.md); absences are
reported in `presence.absences` or through `/v1/thermal/absences`. The shortfall below the
occupied comfort minimum is priced by expected cost: three tiers (0 to 0.5 K, 0.5 to 1.5 K,
beyond) with rising prices, the first two
`devices.heat_sources.<id>.shortfall_price_first_eur_per_kh` (0.5) and
`shortfall_price_second_eur_per_kh` (2.0) of the heat source and the third the comfort price, each
weighted with the presence probability of the slot. With several heat sources the highest comfort
price counts for all of them, the prices of the first two tiers stay those of each source. The plan
keeps to `max_electric_power_w`,
including standby, circulation, auxiliaries and the energy of a start.

A heat source that cannot be set up (stale or missing measurement, no outdoor forecast,
incomplete configuration) is left out: the batteries, vehicles and appliances are planned
anyway, the log carries an error, and the solution carries a warning `thermal_not_planned` with
the heat source ids and the cause. Water and buffer distributions are not supported yet.

The performance data must cover the outdoor (or source) temperature and the delivery temperature of
every slot of the control horizon. OHMRAKEL42 does not extend them beyond their edges. If a slot
is outside, the heat pump is left out of the plan with the warning `thermal_not_planned`, which
names the slot and the covered temperatures. The packaged presets cover little:

| Preset | Delivery temperature | Outdoor temperature |
|---|---|---|
| `viessmann_250A` | 35 °C | 2 to 7 °C |
| `hoval_ultrasource_b_comfort_c_17_measured` | 30 to 55 °C | -5 to 15 °C, less at some delivery temperatures |
| `panasonic_vz12ske` | 20 °C (room air) | only exactly -35, -25, -15, -10, -7, 2, 7 and 12 °C |
| All others | 35 °C | -7 to 7 °C |

A heating curve rarely gives exactly 35 °C. For a whole heating season use a `custom_profile` with
the data sheet values of the heat pump at the temperatures of your site.

#### Defrost: `frost_physics`

An air-source heat pump frosts up in cold, humid air and has to defrost. With
`heat_pump.defrost.mode` = `frost_physics` the planner counts the expected electricity of these
defrosts. Physics decides where frost can form at all: below a few degrees and in humid air. Inside
that zone the defrost control of the unit sets a roughly constant pace. The rule gives the expected
defrosts per run hour:

- `lambda = lambda0 * zone(T) * gate(RH)`
- `zone(T)`: 1 below `frost_zone_full_below_c`, falling linearly to 0 at `frost_zone_end_c`
  (outdoor temperature `T`)
- `gate(RH)`: 0 below `frost_humidity_gate_start_percent`, rising linearly to 1 at
  `frost_humidity_gate_full_percent` (relative humidity forecast `weather_relative_humidity`)

The rate does not depend on the load. Measured power rises shortly before a defrost because the
ice already throttles the unit. The higher load is a consequence of the ice, not its cause.

Each defrost costs the energy `E`; the heat output stays as rated (the unit keeps heating the room
on average). With paired `operating_points` every point of the slot gets `lambda * E` added to its
electric power. The planner then sees the extra electricity of cold, humid slots, and the program
stays linear. The fixed-COP path divides the COP by `(P + lambda * E) / P` at the assumed load.

<!-- pyml disable line-length -->
| Field of `heat_pump.defrost` | Rule | Default |
| --- | --- | --- |
| `frost_rate_per_run_hour` | lambda0 | 0.58 defrosts per run hour |
| `frost_zone_full_below_c` | zone complete below | 1 °C |
| `frost_zone_end_c` | no frost from | 5 °C |
| `frost_humidity_gate_start_percent` | no frost below | 80 % |
| `frost_humidity_gate_full_percent` | full rate from | 100 % |
| `frost_energy_per_defrost_kwh` | E | none: 0.08 kWh per kW of the largest heat of the profile |
<!-- pyml enable line-length -->

The defaults come from one split air conditioner (452 defrosts over 3.5 winters). It used 0.29 kWh
per defrost. For another unit, at least `frost_rate_per_run_hour` and
`frost_energy_per_defrost_kwh` should be adapted. The rule predicts how many defrosts happen, not
when. The humidity gate rests on few hours below 97 % (the sensor rarely reads less in the cold).

Nothing is added, and `defrost_flags` of the thermal plan says why, when:

- `cop_includes_defrost` is `true` (`defrost_correction_skipped_already_in_cop`). Rating points
  measured to EN 14511 at A2/W35 or A2 (indoor air) with 84 % RH already contain the defrosts;
  such a profile must not be corrected again. Operating points from steady runs without defrost
  are `false`.
- `cop_includes_defrost` is unset and `allow_unknown_cop_basis` is `false`
  (`defrost_correction_skipped_unknown_cop_basis`).
- the humidity forecast is missing for a slot of the horizon
  (`defrost_correction_skipped_missing_humidity`); no humidity is assumed.

`GET /v1/energy-management/thermal-plan` gives per interval (null without the mode):

<!-- pyml disable line-length -->
| Field | Meaning |
| --- | --- |
| `defrost_rate_per_run_hour` | Expected defrosts per run hour at the planned operating point |
| `defrost_extra_electric_w` | Slot mean of the electricity the defrosts add at the planned run share [W] |
| `defrost_probability` | Probability of at least one defrost in the interval, `1 - exp(-lambda * run share * hours)` |
<!-- pyml enable line-length -->

## Output

The automatic energy management runs OHMRAKEL42 when it is the selected algorithm, see
[automatic optimization](optimauto.md). `POST /v1/energy-management/optimization/run/OHMRAKEL42`
runs it at once, with optional runtime values in the body:

- `soc`: state of charge per device [%], instead of the measurement,
- `forecasts`: from local midnight, one value per slot of the configured interval:
  `pv_forecast_wh` and `total_load` in Wh per slot, `electricity_price_per_wh` and
  `feed_in_tariff_per_wh` in EUR per Wh,
- `vehicle_available`: per vehicle, plugged in or not, one value per slot of the control horizon,
- `heat_source_blocks`: per heat source, periods (`start`, `end`) in which it must not run,
- `absences`: reported absences of this run, like `presence.absences`,
- `changed_devices`: ids of devices an event concerns; they are planned first, starting from the
  last plan.

The endpoint runs OHMRAKEL42 whatever `optimization.algorithm` selects. Its plan, solution and
thermal plans are published like those of an automatic run and stay until the next run; the
response is the native solution. Runtime values that do not fit are ignored with an error log,
like other invalid inputs. Query parameters and a body that does not validate are rejected
(422); a run that produces no solution, for example while the energy management is disabled,
answers 503.

- Series per slot, forecasts and planned heat:
  `GET /v1/energy-management/optimization/solution`. With a single battery it also has the
  `genetic_*` columns of the former optimizers; `genetic_battery_grid_export_allowed_factor`
  holds the planned export level (0 for no export).
- Instructions (operation mode and factor): `GET /v1/energy-management/plan`
- Native solution (plan, objective, warnings, search effort):
  `GET /v1/energy-management/optimization/solution/OHMRAKEL42`
- Thermal plan per heat source, target and limits per slot:
  `GET /v1/energy-management/optimization/solution/OHMRAKEL42/thermal-plan`

The `warnings` of the native solution (code, message, device ids) name what the planning left
out or adjusted:

- `thermal_not_planned`: the listed heat sources are not planned, the electrical devices are; the
  message names the cause.
- `thermal_heat_plan_failed`: the solver could not compute the planned heat of the listed heat
  sources during the search (see the log); the planned heat of the other results was kept.
- `thermal_protection_violated`: the planned room temperature of the zone of the listed heat
  source falls below its protection minimum, for example during a long heating block at frost.
- `vehicle_target_unreachable`: the plan charges the vehicle as much as it can but does not
  reach its target by the deadline (or the end of the horizon).
- `vehicle_deadline_adjusted`: the deadline of the vehicle has passed or is shorter than one
  slot; the target is charged as early as possible. Or the deadline is not after
  `charge_start_datetime`; the target then applies at the end of the horizon.
- `battery_soc_missing`, `vehicle_soc_missing`: no fresh state of charge was measured; the
  device is planned as 0 %.
- `inverter_no_power`: the profile of the listed inverter allows no power at its ambient
  temperature; it is planned with 0 W, its battery without discharging, grid charging and export.
- `appliance_not_planned`: no run of the listed home appliance fits its windows, deadline,
  minimum gap and the horizon; the appliance is left out, or kept without a run if it is daily.
  This warning also applies if no cycle window has an index.
- `appliance_cycles_reduced`: only some cycles of the listed home appliance fit; the message says
  how many are planned. If all cycle indices are missing, only a run in progress continues.
- `appliance_count_invalid`: the reported count of completed cycles is invalid; the last valid
  count of the day is used, else only a run in progress is planned.
- `appliance_rule_strict`: the listed home appliance has more than 8 cycles per day or there are
  more than 10 appliances; every cycle an earlier run may have served is left out.
- `prediction_update_failed`: a prediction provider failed on update; the plan uses the
  predictions held from earlier updates. Missing values in the control horizon get the fallbacks
  above. The message names the cause.

### Operation modes

The existing operation modes carry the control values, with the factor as given:

| Mode | Controls | Factor |
| --- | --- | --- |
| `IDLE` | no PV charging, no discharging | 1.0 |
| `NON_EXPORT` | PV charging only | 1.0 |
| `SELF_CONSUMPTION` | discharge ceiling, PV charging on | ceiling |
| `FORCED_CHARGE` | battery: grid charge level | level |
| `GRID_SUPPORT_IMPORT` | vehicle: charge level (level 0 is `IDLE`) | level |
| `GRID_SUPPORT_EXPORT` | export level, PV charging off, full discharge | level |

A battery with `adapter_supports_pv_charge_limit` gets the PV charge limit next to the mode, as
`pv_charge_limit_w`. `SELF_CONSUMPTION` then carries any limit from 0 W on and `NON_EXPORT` any
limit above 0 W; 0 W without discharging is `IDLE`.

An appliance is `RUN` or `OFF`. Otherwise discharging without export and grid charging always come
with PV charging on; export comes with PV charging off and the full discharge ceiling. The columns
`<device id>_<operation mode>_op_mode` (1.0 while the mode is active) and
`<device id>_<operation mode>_op_factor` of the solution and the instructions carry the
active mode's factor, so the Home Assistant and Node-RED adapters need no change. With
`GRID_SUPPORT_EXPORT` the PV surplus and the battery feed in side by side.

The electrical instruction plan expires at `valid_until`, the end of its control horizon. An
adapter that schedules instructions locally must also expire them at this time. The built-in
adapters stop publishing commands from an expired plan, and the SMA controller ends its last
battery command at this time. A controller that holds its last setpoint needs a local fallback if
communication fails.

### Discharge control

By default a battery plans either no discharge or full discharge permission. An adapter that
applies a power ceiling can set `devices.batteries.<id>.adapter_supports_discharge_limit: true`.
The selected ceiling then reaches Node-RED as the battery's `op_factor` and Home Assistant as the
instruction's `operation_mode_factor` in `SELF_CONSUMPTION`. A factor of 0.4 caps discharge at
40 % of the rated power; the actual discharge also depends on demand, the battery and inverter
limits, and the state of charge. Configure the flow or automation to apply the ceiling before
enabling the setting.

## Limits

- Heat pumps with a performance map and direct or air distribution only; the building model is
  not learned, it comes from the configuration.
- The heat pump is planned in the slots of the grid; the comfort band is checked at the start of
  a slot.
- After the control horizon a planned heat pump counts with a constant power when OHMRAKEL42 values
  the energy left in the battery: the power that holds the target room temperature at the mean
  outdoor temperature of the last 24 hours of the horizon. With a presence area, the target is the
  mean of the same 24 hours; in each slot the presence probability interpolates it between the
  target during an absence and the occupied one. The outdoor temperature after the horizon is not
  used.
- Households with several heat sources plan each source with its own zone.
- The first slot may be shortened to the part still ahead. When planning begins inside it, a new
  appliance cycle can start at once if its windows, earliest start, deadline (subject to the
  deadline policy) and the horizon allow the full run from the observation time on. Its `RUN`
  begins at the observation time, its `OFF` follows one full run later, and the next cycle keeps
  its minimum gap from that end. The built-in adapters dispatch a plan once, at the end of its run,
  so this start is how they start a cycle that the previous plan placed in the slot that has just
  begun. A start within the first two minutes of the slot counts as a start at the slot start: the
  windows, the earliest start and the deadline are then checked from the slot start. Its energy
  is placed from the start of the first slot on, ahead by the elapsed part of that slot, until
  the start is reported in `run_started_at`. Otherwise a new cycle starts on a later slot
  boundary. A cycle already running keeps its measured start and remaining load.
- Windows and deadlines use the duration of the load profile. A cycle of 20 minutes on a
  15-minute grid puts its last five minutes of energy into the second slot, and its `OFF`
  instruction is due exactly 20 minutes after the start. If one cycle ends exactly when the next
  starts, the mode stays `RUN`. Controllers that need each start can read `<device-id>_starts` in
  the native controls.
- For two cycles with overlapping windows the planner tries both orders; for more cycles it tries
  the earliest openings and the earliest closings. Some feasible orders may be missed.
- A run with `search.time_budget_seconds` depends on the speed of the host.
- The PV charge limit is planned within the control horizon. The forecast tail, which values the
  energy left at its end, does not know it: PV charging is always on there, or on and off with
  `pv_charge_switchable` on every battery.
