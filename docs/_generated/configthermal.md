## Optional thermal settings; live control remains reserved

Runtime measurements, presence state, manual overrides and actuator targets
are intentionally not persisted in this configuration model.

<!-- pyml disable line-length -->
:::{table} thermal
:widths: 10 20 10 5 5 30
:align: left

| Name | Environment Variable | Type | Read-Only | Default | Description |
| ---- | -------------------- | ---- | --------- | ------- | ----------- |
| absence_delay_seconds | `AEOZ_THERMAL__ABSENCE_DELAY_SECONDS` | `int` | `rw` | `1800` | Required continuous valid absence before an absence policy. |
| electric_power_block_seconds | `AEOZ_THERMAL__ELECTRIC_POWER_BLOCK_SECONDS` | `int | None` | `rw` | `1800` | Not used yet: the setting has no effect. Optional hard constant-electric-power blocks; null lets electricity follow the physical heat-pump map each slot. Not an actuator dwell time. |
| measurement_max_age_seconds | `AEOZ_THERMAL__MEASUREMENT_MAX_AGE_SECONDS` | `int` | `rw` | `600` | Maximum age of the measurements of zones and heat sources [s]. A reading also counts this long in the room history, which has to be covered to 90 %. Set it to more than the time between two readings: an adapter reads once per energy management run (ems.interval). |
| mode | `AEOZ_THERMAL__MODE` | `Literal['off', 'shadow', 'control']` | `rw` | `off` | Off preserves normal planning; shadow permits only the separate thermal API. Live control is not implemented. |
| pattern_polish_seconds | `AEOZ_THERMAL__PATTERN_POLISH_SECONDS` | `float` | `rw` | `0.0` | Not used yet: the setting has no effect. Seconds of the joint stage spent on exact local improvement of the heat-source on/off pattern (short pauses/bursts); 0 disables it (previous behaviour). |
| plan_ttl_seconds | `AEOZ_THERMAL__PLAN_TTL_SECONDS` | `int` | `rw` | `1800` | Validity of the thermal plan from the start of a run in seconds. Must be longer than 'ems.interval' plus the duration of two runs, as the next plan is there at the end of the next run; otherwise there is no valid thermal plan for a part of the time. |
| planning_time_limit_seconds | `AEOZ_THERMAL__PLANNING_TIME_LIMIT_SECONDS` | `float` | `rw` | `60.0` | Not used yet: the setting has no effect. Cooperative total optimization budget, including all thermal planning stages; not a hard process timeout or the native-data resolver duration. |
| presence_max_age_seconds | `AEOZ_THERMAL__PRESENCE_MAX_AGE_SECONDS` | `int` | `rw` | `90` | Maximum age of valid presence data [s]. The planning uses the lower of this value and presence.sample_max_age_seconds. |
| solver_process_grace_seconds | `AEOZ_THERMAL__SOLVER_PROCESS_GRACE_SECONDS` | `float` | `rw` | `5.0` | Not used yet: the setting has no effect. Startup/transport allowance beyond the cooperative planning budget; then kill worker. |
| solver_process_memory_limit_mb | `AEOZ_THERMAL__SOLVER_PROCESS_MEMORY_LIMIT_MB` | `int` | `rw` | `1024` | Not used yet: the setting has no effect. Isolated solver memory limit; Linux address-space cap plus sampled process-tree RSS. |
| tracking | `AEOZ_THERMAL__TRACKING` | `ThermalTrackingSettings` | `rw` | `required` | Not used yet: the setting has no effect. Separate disabled-by-default room-target pilot; never executes the full plan. |
| zones | `AEOZ_THERMAL__ZONES` | `dict[str, aeoz.thermal.thermalsettings.ThermalZoneSettings]` | `rw` | `required` | None |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "thermal": {
           "mode": "off",
           "zones": {},
           "tracking": {
               "enabled": false,
               "operation": "pilot",
               "zone_id": null,
               "minimum_temperature_c": 18,
               "occupied_tolerance_c": 0.3,
               "max_increase_c": 0.5,
               "maximum_preheat_temperature_c": 30.0,
               "max_decrease_c": 0.5,
               "cold_guard_below_manual_c": 0.25,
               "measured_room_ceiling_above_manual_c": 0.5,
               "lease_seconds": 150,
               "operator_max_age_seconds": 90,
               "room_max_age_seconds": 180,
               "presence_max_age_seconds": 90,
               "source_max_age_seconds": 1800,
               "absence_delay_seconds": 1800
           },
           "planning_time_limit_seconds": 60.0,
           "electric_power_block_seconds": 1800,
           "solver_process_memory_limit_mb": 1024,
           "solver_process_grace_seconds": 5.0,
           "pattern_polish_seconds": 0.0,
           "plan_ttl_seconds": 1800,
           "absence_delay_seconds": 1800,
           "measurement_max_age_seconds": 600,
           "presence_max_age_seconds": 90
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.thermal.thermalsettings.ThermalDistributionMeasurementBindings begin -->

### Explicit temperature channels for physical distribution-state meanings

A water-loop state is not automatically a supply or return thermometer.
Bind a sensor only when its meaning matches the calibrated model node.

<!-- pyml disable line-length -->
:::{table} thermal::zones::{key}::distribution_measurements
:widths: 10 10 5 5 30
:align: left

| Name | Type | Read-Only | Default | Description |
| ---- | ---- | --------- | ------- | ----------- |
| air_temperature_measurement_key | `str | None` | `rw` | `None` | None |
| buffer_temperature_measurement_key | `str | None` | `rw` | `None` | None |
| emitter_temperature_measurement_key | `str | None` | `rw` | `None` | None |
| water_temperature_measurement_key | `str | None` | `rw` | `None` | None |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "thermal": {
           "zones": {
               "{key}": {
                   "distribution_measurements": {
                       "air_temperature_measurement_key": null,
                       "water_temperature_measurement_key": null,
                       "emitter_temperature_measurement_key": null,
                       "buffer_temperature_measurement_key": null
                   }
               }
           }
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.thermal.thermalsettings.ThermalDistributionMeasurementBindings end -->

<!-- config-table aeoz.thermal.thermalsettings.ThermalZoneSettings begin -->

### Describe a staged room zone and its measurement bindings

Enabling a zone requires an explicit comfort band, room measurement key and
model reference. It does not enable thermal planning or send a command.

<!-- pyml disable line-length -->
:::{table} thermal::zones::{key}
:widths: 10 10 5 5 30
:align: left

| Name | Type | Read-Only | Default | Description |
| ---- | ---- | --------- | ------- | ----------- |
| absence_minimum_temperature_c | `Optional[Annotated[float, FieldInfo(annotation=NoneType, required=True, metadata=[Strict(strict=True), AllowInfNan(allow_inf_nan=False)])]]` | `rw` | `None` | Optional: lowest room temperature while a REPORTED absence (presence.absences or the plan request) runs; always respected. Null uses unoccupied_comfort when configured, else 14 degrees. Does not change learned reductions. |
| allow_warm_coasting | `bool` | `rw` | `False` | Explicitly permit occupied-range warmth during absence, retaining the absence minimum and target. False keeps the configured absence upper bound hard. |
| comfort | `aeoz.thermal.thermalmodels.ThermalComfortBand | None` | `rw` | `None` | Explicit default room comfort band; no temperature is invented. |
| distribution | `Optional[Annotated[aeoz.thermal.thermaldistribution.DirectDistributionSettings | aeoz.thermal.thermaldistribution.AirDistributionSettings | aeoz.thermal.thermaldistribution.WaterDistributionSettings, FieldInfo(annotation=NoneType, required=True, discriminator='kind')]]` | `rw` | `None` | None |
| distribution_measurements | `ThermalDistributionMeasurementBindings` | `rw` | `required` | None |
| distribution_observer | `aeoz.thermal.thermalsettings.ThermalDistributionObserverSettings | None` | `rw` | `None` | Not used yet: the setting has no effect. |
| enabled | `bool` | `rw` | `False` | Whether this staged zone is complete for use. |
| minimum_state_history_hours | `int` | `rw` | `12` | None |
| model_parameters | `aeoz.thermal.thermalmodels.ThermalBuildingRC2Parameters | aeoz.thermal.thermalmodels.ThermalRC2Parameters | None` | `rw` | `None` | Optional calibrated model; otherwise estimate from native history. |
| model_reference | `str | None` | `rw` | `None` | Opaque thermal model identifier; never imported or loaded here. |
| outdoor_temperature_measurement_key | `str | None` | `rw` | `None` | None |
| presence_area_id | `str | None` | `rw` | `None` | Optional area in the native learned presence provider. |
| presence_measurement_key | `str | None` | `rw` | `None` | Optional presence measurement key; missing data is not absence. |
| recovery_max_heating_rate_kelvin_per_hour | `Optional[Annotated[float, FieldInfo(annotation=NoneType, required=True, metadata=[Strict(strict=True), AllowInfNan(allow_inf_nan=False)])]]` | `rw` | `None` | Not used yet: the setting has no effect. Optional: when the room starts below the comfort minimum, the initial recovery aims at a rise of at most this many kelvin per hour (raised automatically if the minimum could not be reached in time). Null keeps the immediate-target recovery at full available power. |
| room_temperature_measurement_key | `str | None` | `rw` | `None` | Room temperature measurement key, in degrees Celsius. |
| state_history_hours | `int` | `rw` | `48` | None |
| state_room_observation_window_seconds | `int | None` | `rw` | `None` | Optional: use the mean of the measured room values over this window before the newest measurement as the room start value, instead of the single newest raw value (for sensors that report in coarse steps or bursts). Null keeps the raw value. Not available with an air/water distribution state model. |
| target_max_age_seconds | `int` | `rw` | `14400` | Maximum age of the room target measurement [s]. |
| target_measurement_key | `str | None` | `rw` | `None` | Optional measurement channel with the room target [degC] the user set at the controller. While a fresh value (not older than target_max_age_seconds, between the absence minimum and 24 degC) exists, the occupied comfort band moves with it: target = value, minimum shifted by the same difference, maximum at least the target. Without a fresh value the configured comfort band applies unchanged. |
| unoccupied_comfort | `aeoz.thermal.thermalmodels.ThermalComfortBand | None` | `rw` | `None` | Optional absence bounds; timing comes from runtime presence. |
| zone_id | `str` | `rw` | `required` | Stable ID matching the zones map key. |
:::
<!-- pyml enable line-length -->

<!-- config-table aeoz.thermal.thermalsettings.ThermalZoneSettings end -->
