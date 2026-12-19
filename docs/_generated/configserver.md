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
| mdns_enabled | `AEOZ_SERVER__MDNS_ENABLED` | `bool` | `rw` | `False` | Announce the EOS server via mDNS/DNS-SD (Zeroconf) as `_aeoz._tcp`, so clients on the local network find it. Defaults to False: nothing is announced and no mDNS socket (UDP port 5353) is opened. Switched on, the EOS server announces only an address it listens on, never the loopback address (127.0.0.1, the default `host`): with `host` 0.0.0.0 or :: only the address of the network interface of the default route. It joins the mDNS multicast group and multicasts only on the interface of the announced address; its socket on UDP port 5353 is bound to all addresses, so allow that port in a host firewall only on that interface. A failing announcement is logged, retried and does not stop the EOS server. Changes take effect after a restart of the EOS server. |
| mdns_host | `AEOZ_SERVER__MDNS_HOST` | `Optional[str]` | `rw` | `None` | IP address to announce via mDNS instead of the detected one. Defaults to None: the address the EOS server listens on (`host`), or for 0.0.0.0 and :: the address of the default route. Set it if clients reach the EOS server on another address, e.g. a local reverse proxy on the same port. If it is not an address of this host, mDNS uses only the interface of `host` (of the default route for 0.0.0.0 and ::), and announces nothing if `host` is a loopback address. Multicast still has to reach the network: a Docker bridge network does not forward it. Changes take effect after a restart of the EOS server. |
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
               "reload": false,
               "mdns_enabled": false,
               "mdns_host": null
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
           "reload": true,
           "mdns_enabled": false,
           "mdns_host": null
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
| mdns_enabled | `bool` | `rw` | `False` | Announce the AEOZ application via mDNS/DNS-SD (Zeroconf) as `_aeoz._tcp`, so clients on the local network find it. Defaults to False: nothing is announced and no mDNS socket (UDP port 5353) is opened. Switched on, the AEOZ application announces only an address it listens on, never the loopback address (127.0.0.1, the default `host`): with `host` 0.0.0.0 or :: only the address of the network interface of the default route. It joins the mDNS multicast group and multicasts only on the interface of the announced address; its socket on UDP port 5353 is bound to all addresses, so allow that port in a host firewall only on that interface. A failing announcement is logged, retried and does not stop the AEOZ application. Changes take effect after a restart of the AEOZ application. |
| mdns_host | `Optional[str]` | `rw` | `None` | IP address to announce via mDNS instead of the detected one. Defaults to None: the address the AEOZ application listens on (`host`), or for 0.0.0.0 and :: the address of the default route. Set it if clients reach the AEOZ application on another address, e.g. a local reverse proxy on the same port. If it is not an address of this host, mDNS uses only the interface of `host` (of the default route for 0.0.0.0 and ::), and announces nothing if `host` is a loopback address. Multicast still has to reach the network: a Docker bridge network does not forward it. Changes take effect after a restart of the AEOZ application. |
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
               "reload": true,
               "mdns_enabled": false,
               "mdns_host": null
           }
       }
   }
```
<!-- pyml enable line-length -->

<!-- config-table aeoz.applications.aeoz.aeozsettings.AEOZServerSettings end -->
