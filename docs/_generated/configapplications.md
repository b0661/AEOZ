## AEOZ applications configuration

<!-- pyml disable line-length -->
:::{table} applications
:widths: 10 20 10 5 5 30
:align: left

| Name | Environment Variable | Type | Read-Only | Default | Description |
| ---- | -------------------- | ---- | --------- | ------- | ----------- |
| aeoz | `AEOZ_APPLICATIONS__AEOZ` | `AEOZCommonSettings` | `rw` | `required` | AEOZ application settings. |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "applications": {
           "aeoz": {}
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeoz.aeozsettings.AEOZCommonSettings begin -->

### AEOZ application settings

Settings of the AEOZ application that are not server settings. Server settings are in
``server/aeoz``. There are none yet.

<!-- pyml disable line-length -->
:::{table} applications::aeoz
:widths: 10 10 5 5 30
:align: left

| Name | Type | Read-Only | Default | Description |
| ---- | ---- | --------- | ------- | ----------- |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "applications": {
           "aeoz": {}
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeoz.aeozsettings.AEOZCommonSettings end -->
