## Server Configuration

<!-- pyml disable line-length -->
:::{table} server
:widths: 10 20 10 5 5 30
:align: left

| Name | Environment Variable | Type | Read-Only | Default | Description |
| ---- | -------------------- | ---- | --------- | ------- | ----------- |
| aeoz | `AEOZ_SERVER__AEOZ` | `AEOZServerSettings` | `rw` | `required` | AEOZ energy optimization system (EOS) server settings. |
| aeozdash | `AEOZ_SERVER__AEOZDASH` | `AEOZdashServerSettings` | `rw` | `required` | AEOZdash settings. |
| eosdash_host | `AEOZ_SERVER__EOSDASH_HOST` | `str` | `rw` | `127.0.0.1` | EOSdash server IP address. Defaults to EOS server IP address. |
| eosdash_port | `AEOZ_SERVER__EOSDASH_PORT` | `int` | `rw` | `8604` | EOSdash server IP port number. Defaults to 8604. |
| eosdash_public_url | `AEOZ_SERVER__EOSDASH_PUBLIC_URL` | `Optional[str]` | `rw` | `None` | Public EOSdash base URL for redirects and error-page links, including an optional proxy path prefix. Set this for reverse proxies or mapped ports; it does not change the bind address. Without it, direct access uses the request host and EOSdash port. Raw forwarded headers are not used. |
| eosdash_supervise_interval_sec | `AEOZ_SERVER__EOSDASH_SUPERVISE_INTERVAL_SEC` | `int` | `rw` | `10` | Supervision interval for EOS server to supervise EOSdash [seconds]. |
| host | `AEOZ_SERVER__HOST` | `str` | `rw` | `127.0.0.1` | EOS server IP address. Defaults to 127.0.0.1. |
| port | `AEOZ_SERVER__PORT` | `int` | `rw` | `8603` | EOS server IP port number. Defaults to 8603. |
| reload | `AEOZ_SERVER__RELOAD` | `Optional[bool]` | `rw` | `False` | Enable server auto-reload for debugging or development. Default is False. Monitors the package directory for changes and reloads the server. |
| run_as_user | `AEOZ_SERVER__RUN_AS_USER` | `Optional[str]` | `rw` | `None` | The name of the target user to switch to. If ``None`` (default), the current effective user is used and no privilege change is attempted. |
| startup_eosdash | `AEOZ_SERVER__STARTUP_EOSDASH` | `Optional[bool]` | `rw` | `True` | EOS server to start EOSdash server. Defaults to True. |
| verbose | `AEOZ_SERVER__VERBOSE` | `Optional[bool]` | `rw` | `False` | Enable debug output |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "server": {
           "aeoz": {
               "host": "127.0.0.1",
               "port": 8603,
               "verbose": false,
               "startup_eosdash": true,
               "eosdash_supervise_interval_sec": 10,
               "run_as_user": null,
               "reload": false
           },
           "aeozdash": {
               "host": "127.0.0.1",
               "port": 8604,
               "public_url": null
           },
           "host": "127.0.0.1",
           "port": 8603,
           "verbose": false,
           "startup_eosdash": true,
           "eosdash_host": "127.0.0.1",
           "eosdash_port": 8604,
           "eosdash_public_url": "https://energy.example.com/dashboard",
           "eosdash_supervise_interval_sec": 10,
           "run_as_user": null,
           "reload": true
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeozdash.aeozdashsettings.AEOZdashServerSettings begin -->

### AEOZ Dasboard Server Settings

<!-- pyml disable line-length -->
:::{table} server::aeozdash
:widths: 10 10 5 5 30
:align: left

| Name | Type | Read-Only | Default | Description |
| ---- | ---- | --------- | ------- | ----------- |
| host | `str` | `rw` | `127.0.0.1` | AEOZdash IP address. Defaults to EOS server IP address. |
| port | `int` | `rw` | `8604` | AEOZdash IP port number. Defaults to 8604. |
| public_url | `Optional[str]` | `rw` | `None` | Public AEOZdash base URL for redirects and error-page links, including an optional proxy path prefix. Set this for reverse proxies or mapped ports; it does not change the bind address. Without it, direct access uses the request host and AEOZdash port. Raw forwarded headers are not used. |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "server": {
           "aeozdash": {
               "host": "127.0.0.1",
               "port": 8604,
               "public_url": "https://energy.example.com/dashboard"
           }
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeozdash.aeozdashsettings.AEOZdashServerSettings end -->

<!-- config-table aeoz.applications.aeoz.aeozsettings.AEOZServerSettings begin -->

### Server settings of the AEOZ application (``server/aeoz``)

<!-- pyml disable line-length -->
:::{table} server::aeoz
:widths: 10 10 5 5 30
:align: left

| Name | Type | Read-Only | Default | Description |
| ---- | ---- | --------- | ------- | ----------- |
| eosdash_supervise_interval_sec | `int` | `rw` | `10` | Supervision interval of the AEOZ application to supervise AEOZdash [seconds]. |
| host | `str` | `rw` | `127.0.0.1` | AEOZ application IP address. Defaults to 127.0.0.1. |
| port | `int` | `rw` | `8603` | AEOZ application IP port number. Defaults to 8603. |
| reload | `Optional[bool]` | `rw` | `False` | Enable server auto-reload for debugging or development. Default is False. Monitors the package directory for changes and reloads the server. |
| run_as_user | `Optional[str]` | `rw` | `None` | The name of the target user to switch to. If ``None`` (default), the current effective user is used and no privilege change is attempted. |
| startup_eosdash | `Optional[bool]` | `rw` | `True` | AEOZ application starts AEOZdash. Defaults to True. |
| verbose | `Optional[bool]` | `rw` | `False` | Enable debug output |
:::
<!-- pyml enable line-length -->

<!-- pyml disable no-emphasis-as-heading -->
**Example Input/Output**
<!-- pyml enable no-emphasis-as-heading -->

<!-- pyml disable line-length -->
```json
   {
       "server": {
           "aeoz": {
               "host": "127.0.0.1",
               "port": 8603,
               "verbose": false,
               "startup_eosdash": true,
               "eosdash_supervise_interval_sec": 10,
               "run_as_user": null,
               "reload": true
           }
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeoz.aeozsettings.AEOZServerSettings end -->
