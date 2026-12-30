% SPDX-License-Identifier: Apache-2.0
(adapter-control-page)=

# Control Adapter

The Control adapter connects EOS to local devices directly, without a home automation system in
between. It runs one **device controller** per configured device. A device controller carries out
the energy management plan on its device, reports the device's readings, or both. One that only
reports readings watches the device and never changes it.

:::{admonition} Warning
:class: warning
Device controllers write to real devices, e.g. the battery power and the PV curtailment of an
inverter. Check the settings of every controller before you enable the adapter.
:::

## Enable the adapter

Add `Control` to `adapter.provider` and configure the controllers in
`adapter.control.controllers`, keyed by a device id of your choice:

```json
{
  "adapter": {
    "provider": ["Control"],
    "control": {
      "controllers": {
        "meter1": {
          "controller_type": "sma:energy-meter",
          "serial": 1900123456
        },
        "inverter1": {
          "controller_type": "sma:sunny-tripower-smart-energy",
          "host": "192.168.1.20",
          "battery_id": "battery1",
          "grid_power_key": "meter1:grid_net_w"
        }
      }
    }
  }
}
```

`controller_type` selects the kind of device and so the settings the controller takes. The other
settings of a type have defaults, see the configuration reference of `adapter.control`.

At every energy management run the adapter starts the configured controllers that are not running
yet and stops the controllers that were removed or whose settings changed; the changed ones start
again with the new settings. Before the optimization the readings of the controllers are written
to the measurements, after it the controllers get the new plan.

## Find devices

The card "Find devices" in the AEOZdash setup wizard, in the steps Devices and Device control,
searches the network for devices and adds them to the configuration. Choose the discovery
methods, e.g. `sma:speedwire` for SMA devices (all are chosen at first), and search. The search runs
in the background, one at a time, the fast methods first; the card shows each method's progress
and the devices as they are found, and "Cancel search" stops it. A search that takes longer than a
minute tells how long and starts when you confirm it. Each found device shows what it told (product,
serial number, address) and the settings AEOZ can fill in: of a controller, and of the battery and
inverter device of a hybrid inverter. "Add this device" adds them, linked, under ids you can
change; parts that are configured already are shown as such and skipped. The results of all
methods are shown as one tree by IP address: each host (its devices and a "configured" mark in its
line), below it its ports, below a port its Modbus unit ids, and the units behind a Modbus gateway
as its bus; devices without an address are under "No address". Each device names the method that
found it. A device two methods found is listed by each, with a note "Same device as …" (same serial
number); a device seen on further addresses (e.g. a Speedwire device on two interfaces) is named
under those hosts as "Also seen here". The results are kept until "Clear results", which, like the
time of the last search and the notes (e.g. the Modbus hosts without SunSpec), is shown per method
above the tree. A device that is not found is added under "Add a device that was not found". Each
device page says how its device is found, under "Find the device".

A search only asks: it sends the requests of its protocol (e.g. a multicast request, sent twice)
and asks the addresses you name, reads but never writes to a device, never logs in, and changes
nothing in the configuration until you add a device. Running controllers keep running. A
restart of the AEOZ application ends a running search; what it found stays in the results. In a
Docker container with a bridge network, multicast does not reach the devices: use the host
network, or name the device addresses under `hosts` in the search form.

`modbus:tcp` finds devices of many vendors that speak SunSpec over Modbus TCP: inverters,
batteries and meters. It scans the /24 network of the interface, or the `networks` you give (at
most 1024 addresses), for hosts that accept a connection on the Modbus ports (`ports`, 502 and
1502), at most 32 at a time, and asks each such host for the SunSpec marker on the unit ids
`unit_ids` (1, 2, 3 and 126, the SunSpec unit of an SMA inverter). It names each device by its
SunSpec common model (manufacturer, model, version, serial number); a note names the Modbus hosts
without SunSpec. It never asks the host of a configured controller, except a gateway monitor
(e.g. `ebyte:na111-a`, so the bus behind the gateway is still searched), nor the addresses under
`exclude`. It takes a minute or more. It proposes the controller of a device that a controller
type declares (e.g. the Sunny Tripower Smart Energy), and the inverter device by its rated power
and the battery by its rated capacity, as the device tells them in its SunSpec models.

Devices without SunSpec are recognised by the probes of the controller types: a unit that answers
without SunSpec is asked a few registers that identify the device (a Modbus probe), and the web
interface of every host that accepts a Modbus connection gets one GET of a fixed page without login
(a web probe). A recognised device gets its controller proposed; a unit that two controller types
claim is shown with both candidates and no proposal. A device recognised by its web page is listed
at its web port, e.g. `192.0.2.10:80`. A host that a probe recognises as a Modbus gateway is listed
as one and its bus is scanned as below. A device that tells no serial number is one device per
unit id, unless it answers the absent unit id 247 too (it ignores the unit id); this is asked only
within the unit scan budget. Only what identifies the device is kept of a probe's answer.

Devices behind a Modbus gateway (e.g. a meter on the RS485 bus of an inverter) answer on their own
unit ids. A host that answers one of `unit_ids`, or else unit 247, with a gateway exception (Modbus
exception 10 or 11), or that you name under `gateways` (address or address:port, also outside the
networks; together with the networks at most 1024 addresses), is scanned for the unit ids
`rtu_unit_ids` (a range text, "1-247"), waiting up to 1 s per unit, over the same connection, once
per host also when it answers on two ports (on the first port that answers) (a port named as
address:port is scanned in any case). All unit scans of a search share the budget `rtu_budget_s`
(300 s), part of the estimate; a note names the hosts not scanned completely; 0 turns the unit scan
off. A host with devices of different identities, or a host named under `gateways` whose scan found
a device on a unit beyond `unit_ids`, is listed as a Modbus gateway, without proposals; its devices
show it under `via`. Put the own unit of a named host in `unit_ids` (e.g. 71 for an inverter that
answers there): over Modbus a device on another unit cannot be told from the host itself. A host
that answers absent units with an exception at once is scanned within seconds: an SMA Sunny
Tripower Smart Energy, which answers every absent unit with exception 11, is scanned in about 5 s
and is no gateway. A unit that stays silent costs 1 s, so a silent gateway takes up to
`rtu_budget_s`; so does a named port that accepts TCP but never answers. Name the address:port of a
gateway on a host with a silent port. A gateway that answers for its bus later than 1 s is not
scanned reliably: its late answers delay the next requests, and a note says so; if it does not
answer unit 247 within 1 s, it is only scanned when you name it under `gateways`.

The same is available through the REST API: `GET /v1/control/discovery/methods`,
`POST /v1/control/discovery/estimate`, the discovery job with `POST`, `GET` and `DELETE
/v1/control/discovery/job`, and the results with `GET` and `DELETE
/v1/control/discovery/{method_id}/report`; and on the command line, without a
running AEOZ application:

```bash
uv run python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery --help
uv run python -m aeoz.adapter.controllers.modbus.modbusdiscovery --help
```

## Controller types

Each controller type has a device page: how to prepare the device, connect and configure it, the
readings it provides and, for a controller that controls, how it executes the plan.

<!-- pyml disable line-length -->
| Device | Controller type | Role |
|---|---|---|
| [SMA Energy Meter](control/smaenergymeter.md) | `sma:energy-meter` | Reports grid power and grid energy. |
| [SMA Sunny Tripower Smart Energy](control/smastpe.md) | `sma:sunny-tripower-smart-energy` | Controls the battery along the plan, optionally curtails the PV power. |
| [BYD Battery-Box Premium](control/bydbatterybox.md) | `byd:battery-box-premium` | Reports the state of the battery, its towers and cells. |
| [Ebyte NA111-A](control/ebytena111a.md) | `ebyte:na111-a` | Watches the RS485 to Ethernet Modbus gateway. |
<!-- pyml enable line-length -->

```{toctree}
:hidden:

control/smaenergymeter.md
control/smastpe.md
control/bydbatterybox.md
control/ebytena111a.md
```

## Typical setups

- **SMA hybrid inverter with SMA Energy Meter**: `sma:energy-meter` provides the grid power
  `meter1:grid_net_w` and the grid energy counters; `sma:sunny-tripower-smart-energy` reads the
  grid power through its `grid_power_key` and controls the battery. The same meter is also
  registered at the inverter as its grid connection point meter.
- **Add a BYD Battery-Box Premium** behind the inverter: `byd:battery-box-premium` reports the
  battery details; map the SoC from either the BMU or the inverter, not both.

## Shared data

Controllers publish their current values as **shared data keys** `<device_id>:<key>`, e.g.
`meter1:grid_net_w`, for other controllers to use. The STP-SE controller, for example, takes the
grid power from the key named in its `grid_power_key`.

## Readings as measurements

Shared data keys become measurements by their entries in `adapter.control` (see
[ADR 0012](../../adr/0012-measurement-mapping-at-the-control-adapter.md)):

```json
{
  "adapter": {
    "control": {
      "grid_import_emr_data_keys": ["meter1:grid_import_kwh"],
      "grid_export_emr_data_keys": ["meter1:grid_export_kwh"],
      "device_measurement_data_keys": {"battery1-soc-factor": "inverter1:bat_soc_factor"}
    }
  }
}
```

- An energy meter reading goes into the list of its role: `load_emr_data_keys`,
  `grid_import_emr_data_keys`, `grid_export_emr_data_keys` or `pv_production_emr_data_keys`. It
  is stored as measurement `<device_id>_<key>`, e.g. `meter1_grid_import_kwh`, and counts like the
  keys of `measurement.<role>_emr_keys`.
- A reading that a device measures goes into `device_measurement_data_keys`, keyed by the
  measurement key of the device, e.g. the SoC of a battery.

The readings are written at the start of every energy management run. A reading older than the
`measurement_max_age_s` of its controller is skipped, e.g. while the device is not reachable.

## Diagnostic log

Every controller takes `diagnostic_log_capacity` besides the settings of its type: the number of
diagnostic events (e.g. register reads and writes, calculated set points) the controller keeps in
memory. The default `0` switches the diagnostic log off.

## Diagnostics tools

Each device type comes with a command line tool that talks to the device without EOS, e.g. to
check the connection and the register values before the controller is configured. The device
pages describe them.
