% SPDX-License-Identifier: Apache-2.0
(integration-page)=

# Integration

The EOS operates as a [REST](https://en.wikipedia.org/wiki/REST) [API](https://restfulapi.net/)
server, allowing for seamless integration with a wide range of home automation systems.

(network-discovery)=

## Network Discovery (mDNS)

The AEOZ application can announce itself on the local network via
mDNS/DNS-SD (Zeroconf), the protocol that Home Assistant, `avahi-browse` and `dns-sd` use to find
devices. Clients then find the AEOZ application without a configured address.

The announcement is **off by default**: the AEOZ application opens no mDNS socket and tells nobody on the
network about itself. Switch it on with the settings `server.aeoz.mdns_enabled` and
`server.aeoz.mdns_host`, the environment variable `AEOZ_SERVER__AEOZ__MDNS_ENABLED=true`, or the
command line options `--mdns_enabled true` and `--mdns_host <ip>`.

The service has the type `_aeoz._tcp`, the instance name
`AEOZ (<host name>) <first 4 characters of the instance id>` and the port of the server
(`server.aeoz.port`, default 8603). The id characters tell installations on
hosts with the same name apart, e.g. two containers. Its TXT record holds:

| Key | Value |
|---|---|
| `version` | The AEOZ version. |
| `path` | The base path of the REST API, `/v1`. |
| `aeozdash_port` | The port of AEOZdash, only if the AEOZ application starts it (`server.aeoz.startup_aeozdash`). |
| `id` | A random instance id. It stays the same across restarts and address changes. |

The AEOZ application creates the instance id on the first announcement and keeps it in the file `instance_id`
in `general.data_folder_path`. It is a random UUID without any personal data. Delete the file to
get a new id.

To check the announcement from another computer on the network:

```bash
# Linux
avahi-browse --resolve _aeoz._tcp
# macOS
dns-sd -B _aeoz._tcp
```

### Which address is announced

The announcement opens as little as possible to the network:

- The host is a loopback address (`127.0.0.1`, `::1`, `localhost`; `127.0.0.1` is the default):
  nothing is announced, because no other host can connect.
- The host is a specific address: that address is announced.
- The host is `0.0.0.0` (or `::` for IPv6, which then accepts IPv6 connections only): only the
  address of the network interface of the default route is announced, not those of the other
  interfaces. If the default route leaves through a container, VM, VPN or overlay interface
  (`docker*`, `br-*`, `veth*`, `virbr*`, `bridge*`, `vEthernet*`, `utun*`, `tailscale*`, `wg*`,
  `podman*`, `cni*`, `flannel*`, `zt*`), e.g. a VPN that takes all traffic, nothing is
  announced.
- `mdns_host` is set: this IP address is announced instead, e.g. of a local reverse proxy on the
  same port. The announced port is always the port of the server.

The AEOZ application checks the address every 5 minutes and announces changes, e.g. after a new DHCP lease.
If there is no address yet, or the announcement fails, it tries again every 30 seconds. Changes
of the settings take effect after a restart.

### The mDNS socket

Switched on, the announcement joins the mDNS multicast group (`224.0.0.251`, `ff02::fb`) and sends
its multicast announcements and answers only on the network interface of the announced address,
never on all interfaces: if `mdns_host` is no address of this host, it uses the interface the server
listens on, and with a server on a loopback address it announces nothing and logs a warning.
Everyone on that network can see the AEOZ version and the ports.

The UDP socket on port 5353 that receives the queries is bound to all addresses of the host, though:
zeroconf, the mDNS library, offers no way to bind it to one interface. A query that reaches port
5353 on another interface, e.g. from a VPN, is answered as well. Multicast answers go out only on
the announced interface, but depending on the query (sent from a port other than 5353, or asking for
a unicast reply) the asker also gets a unicast answer with the same records: the service name, the
address, the port and the TXT record with the AEOZ version and the API path. On Linux, the socket
also receives multicast queries from another interface if another program on the host, e.g. Avahi,
has joined the mDNS group there. Allow UDP port 5353 in a host firewall only on the interface of the
announced address.

If the announcement fails, for example because no multicast socket can be opened, the AEOZ application logs a
warning, runs without it and tries again later.

### Where discovery works

mDNS uses multicast, which does not cross routers and network bridges. Discovery works for:

- The AEOZ application installed from source or as a systemd service on a host in the same network as the
  client.
- The AEOZ application in Docker with the host network on Linux, see
  [Docker with the host network](#network-discovery-docker-host).

Discovery does not work for the AEOZ application in a Docker bridge network: the bridge does not
forward multicast to the local network. The shipped Docker setup (`docker-compose.yaml`, the
`docker run` examples) uses a bridge network with port mapping. `mdns_host` does not change that,
it only sets the announced address. Docker Desktop on macOS and Windows runs containers in a
virtual machine, so multicast does not reach the local network there either, even with host
networking. In these cases enter the address of the AEOZ application in the client by hand.

(network-discovery-docker-host)=

### Docker with the host network

On Linux, the override file `docker-compose.host.yaml` runs the AEOZ application in the network of
the host, so the announcement reaches the local network:

```bash
docker compose -f docker-compose.yaml -f docker-compose.host.yaml up -d
```

For `docker run`, replace `-p 8603:8603 -p 8604:8604` with `--network host`.

With the host network:

- The AEOZ application and AEOZdash listen directly on the host ports `AEOZ_SERVER__AEOZ__PORT`
  and `AEOZ_SERVER__AEOZDASH__PORT` (`.env`, default 8603 and 8604). There is no port mapping,
  and the ports must be free on the host.
- The AEOZ application is reachable on all addresses of the host and shares the network of the
  host.
- Other containers can no longer reach the AEOZ application by the service name `eos` in the
  compose network. They reach it on an address of the host instead.
- It works on Linux only. Docker Desktop on macOS and Windows has no host network that reaches
  the local network, use the shipped bridge setup there.

:::{admonition} Security
:class: warning
The container shares the network stack of the host: it is no longer isolated from the host
network and reaches services that the host offers only on its loopback address. Use the override
only with the mDNS announcement switched on (`server.aeoz.mdns_enabled`, off by default); without
it, the shipped bridge setup offers the same with an isolated container.
:::

## AEOZdash

`AEOZdash` is a lightweight support dashboard for the EOS. The AEOZ application starts it. When
enabled, it can be accessed by navigating to [http://localhost:8604](http://localhost:8604) in your
browser.

### Control tab

The Control tab shows the status of one device controller of the control adapter
(`adapter/control/controllers`) at a time; select the controller at the top of the tab:

- its state (running, start failed with the start error, stopped) and connection,
- the command it executes and its readings, updated every 5 seconds,
- its diagnostic graphs, updated every 30 seconds, on one time axis: pan and zoom move all
  graphs; state series are drawn as labelled lanes,
- the last raw events of its diagnostic log (collapsed, loaded when opened),
- its settings (collapsed, read only; "Open in Config tab" shows them in the Config tab).

AEOZdash also shows a picture of the device next to the selected controller, and a link to its
device page in this documentation; so do the controller cards of its Config tab. The picture is
the vendor's, cached by the AEOZ application.

The diagnostic graphs and events are only collected while the diagnostic log of the controller is
switched on: set `diagnostic_log_capacity` of the controller (e.g. `1000`) in the Config tab.

The Config tab also takes its search from the URL, e.g.
`/aeozdash/configuration?search=latitude`; `open=<name>` expands the card of a setting or of a map
entry, e.g. `open=adapter.control.controllers.inverter1`.

### Configure device controllers

The Config tab shows `adapter.control.controllers` with one card per controller and one form per
setting:

- **Add a controller**: enter its device id, select its `controller_type` and fill in the settings
  the type requires (e.g. `serial` of an SMA Energy Meter; `host`, `battery_id` and
  `grid_power_key` of an SMA Sunny Tripower Smart Energy), then click "Add entry". The other
  settings start with their defaults.
- **Change a setting** in the card of the controller. `battery_id` is selected from the configured
  batteries, `grid_power_key` from the shared data keys the configured controllers provide
  (`adapter.control.shared_data_keys`).
- **Write readings to measurements** in `adapter.control`, by picking the shared data keys of the
  controllers (see [ADR 0012](../adr/0012-measurement-mapping-at-the-control-adapter.md)):
  - an energy meter reading into the list of its role, `load_emr_data_keys`,
    `grid_import_emr_data_keys`, `grid_export_emr_data_keys` or `pv_production_emr_data_keys`,
    e.g. `meter1:grid_import_kwh`. It is stored as measurement `meter1_grid_import_kwh` and
    counts like the keys of `measurement.grid_import_emr_keys`;
  - a reading that a device measures into `device_measurement_data_keys`, keyed by the
    measurement key of the device, e.g. `battery1-soc-factor` → `inverter1:bat_soc_factor` for
    the SoC of a battery.

  The readings are written at the start of every energy management run; a reading older than the
  `measurement_max_age_s` of its controller is skipped.
- **Switch an optional group of settings on or off**, e.g. `pv_curtailment` of an SMA Sunny
  Tripower Smart Energy: "Switch on" sets its defaults and shows its settings, "Switch off" (with a
  second click to confirm) removes them. The same switch is used for the other optional groups of
  settings, e.g. `capacity_estimation` of a battery or `time_windows` of a home appliance.
- **Change the type** of a controller: delete it and add it again with the new type, since the
  types have different settings.

While the Control adapter is enabled, a changed setting is applied right away: EOS restarts the
controller with the new settings when a setting is changed in the Config tab or by
`PUT /v1/config/{path}`. When the whole configuration is replaced, imported, reset or reverted,
the new settings are applied at the next energy management run. Until then the Control tab shows
that the configured settings differ from the ones the controller runs with.

The whole map can still be set as JSON in the update field in the collapsed "Advanced (JSON)"
section of `adapter.control.controllers`; it opens by itself when an update of the map failed. The
cards of devices (e.g. `devices.batteries`) and PV planes have the same section, and each entry
shows its JSON value in a collapsed "JSON" section.

## Node-RED

[Node-RED](https://nodered.org/) is a programming tool designed for connecting hardware devices,
APIs, and online services in creative and practical ways.

Andreas Schmitz uses [Node-RED](https://nodered.org/) as part of his home automation setup.

### Node-Red Resources

- [Installation Guide (German)](https://www.youtube.com/playlist?list=PL8_vk9A-s7zLD865Oou6y3EeQLlNtu-Hn)
  \— A detailed guide on integrating EOS with `Node-RED`.

### Validate prices before requesting a plan

A flow that starts a price check and optimization in parallel can read the previous check's
result. After a restart of the AEOZ application this can block a valid new plan, even when the price request
finishes successfully a moment later. Wire the optimization trigger **after** price validation.

The [importable preflight example](../_static/nodered-price-preflight.json) uses only core
Node-RED nodes and EOS's raw price series API. Import the JSON through the editor's
[Import dialog](https://nodered.org/docs/user-guide/editor/workspace/import-export).

1. Move the example nodes into your existing optimizer tab so they share its flow context.
   Use cut and paste: copied nodes get new IDs, and the Catch node **Price/update errors**
   only handles the preflight nodes it lists by ID, so the tab's own error handlers stay
   in charge of all other nodes. Set the flow environment variable `AEOZ_BASE_URL` to the
   URL of the AEOZ application. Run Node-RED in the same timezone as the AEOZ application.
   This example requires 15-minute raw price records.
2. Send messages with `topic: "rc_optimize"` from your optimization timer to
   **Price check requests**, removing any direct timer connection to the optimizer.
3. Connect **Validated: build fresh optimize request** to the function that reads current
   SoCs, forecasts and configuration and builds your `POST /v1/optimize` request. The output
   contains only the trigger topic; it does not forward the price HTTP response as a request body.
4. Connect **Reload all forecast inputs** to your existing forecast readers. Once all inputs
   have been refreshed successfully, send the message to **Forecast inputs reloaded**,
   preserving its `msg.rcRecoveryStarted` value. If your request builder already fetches and
   validates every forecast on demand, connect these two links directly. The next regular
   timer requests the plan after completion.

The example reads `/v1/prediction/series` with `processing=raw`. The default resampled
`/v1/prediction/list` response can interpolate missing numeric values, which would hide gaps.
The check matches exact timestamps for every remaining slot until the next local midnight,
including days with 92 or 100 quarter-hours. Zero and negative prices are valid. Missing past
slots do not block the remaining day. Truncated responses, missing future slots, HTTP failures
and responses crossing midnight do block a new optimization trigger. Background checks with
other topics update coverage without starting optimization.

An empty raw series after a server restart can request `POST /v1/prediction/update`, provided
`flow.rcBusy` is false. Set that flag during your optimization request if your integration
uses it. Partial price gaps do not start this recovery path. If the update or reload
completion is missing, a subsequent check with empty or complete prices retries the update
after five minutes. Plan requests wait for completion. If you imported an earlier version of
this example, add the **Forecast inputs reloaded** connection when replacing it.
The price read times out after 30 seconds, the update after 240 seconds (`msg.requestTimeout`).
`flow.rcPriceCoverage` records the check; `flow.rcPredictionRecovery` records recovery progress.
Handle HTTP/validation failures in your existing plan-age fallback rather than executing an
old plan as a fresh result.

This check validates the stored raw series for the remaining current day. Raw prices exclude
fees, but providers can also store extrapolated prices beyond the published horizon. Verify
publication coverage against your provider when that distinction matters. The check does not
validate tomorrow's prices, other forecasts, SoC freshness or device commands; keep those checks
in your existing integration.

The example does not run on deployment and its forecast links are initially unconnected.
Run its Function-node regression tests with `node --test tests/nodered_price_preflight.cjs`.

## Home Assistant

[Home Assistant](https://www.home-assistant.io/) is an open-source home automation platform that
emphasizes local control and user privacy.

Switched on, the AEOZ application announces itself via mDNS as `_aeoz._tcp`, see
[Network Discovery](#network-discovery).
