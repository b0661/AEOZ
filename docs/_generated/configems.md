## Energy Management Configuration

<!-- pyml disable line-length -->
:::{table} ems
:widths: 10 20 10 5 5 30
:align: left

| Name | Environment Variable | Type | Read-Only | Default | Description |
| ---- | -------------------- | ---- | --------- | ------- | ----------- |
| interval | `AEOZ_EMS__INTERVAL` | `float` | `rw` | `300.0` | Interval between energy management runs [seconds]. With a heat pump 'thermal.plan_ttl_seconds' must be longer. |
| mode | `AEOZ_EMS__MODE` | `<enum 'EnergyManagementMode'>` | `rw` | `required` | Energy management mode [DISABLED | PREDICTION | OPTIMIZATION]. Defaults to DISABLED. |
| modes | | `list[str]` | `ro` | `N/A` | Available energy management modes. |
| notify_url | `AEOZ_EMS__NOTIFY_URL` | `Optional[str]` | `rw` | `None` | URL that receives an HTTP POST with a small JSON event after every completed optimization, so a client can fetch the new solution right away instead of polling for it. None = off. |
| run_log_keep | `AEOZ_EMS__RUN_LOG_KEEP` | `int` | `rw` | `10` | Number of run logs kept in the run-logs directory of the data output path. The run log of a run that failed, was aborted or had an error is saved; 0 = none, the latest run log stays available in memory only. |
| startup_delay | `AEOZ_EMS__STARTUP_DELAY` | `float` | `rw` | `5` | Startup delay in seconds for energy management runs. |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "ems": {
           "startup_delay": 5.0,
           "interval": 300.0,
           "mode": "OPTIMIZATION",
           "run_log_keep": 10,
           "notify_url": null
       }
   }
```
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "ems": {
           "startup_delay": 5.0,
           "interval": 300.0,
           "mode": "OPTIMIZATION",
           "run_log_keep": 10,
           "notify_url": null,
           "modes": [
               "DISABLED",
               "PREDICTION",
               "OPTIMIZATION"
           ]
       }
   }
```
<!-- pyml enable line-length -->
