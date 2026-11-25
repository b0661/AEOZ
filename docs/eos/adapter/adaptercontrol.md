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
again with the new settings. After the optimization the controllers get the new plan.

## Controller types

- `sma:energy-meter`: SMA Energy Meter or Sunny Home Manager, read over Speedwire (UDP
  multicast). Reports grid power and grid energy.
- `sma:sunny-tripower-smart-energy`: SMA Sunny Tripower Smart Energy (STP-SE) with battery, over
  Modbus TCP. Sets the battery power along the plan, optionally curtails the PV power.
- `byd:battery-box-premium`: BYD Battery-Box Premium HVS, HVM or HVL, its battery management unit
  read over Modbus RTU frames on TCP. Reports the state of the battery, its towers and cells; it
  writes only the mailbox requests that read the BMU (ADR 0013), the inverter controls the
  battery.

## Shared data

Controllers publish their current values as **shared data keys** `<device_id>:<key>`, e.g.
`meter1:grid_net_w`, for other controllers to use. The STP-SE controller, for example, takes the
grid power from the key named in its `grid_power_key`.

## Diagnostic log

Every controller takes `diagnostic_log_capacity` besides the settings of its type: the number of
diagnostic events (e.g. register reads and writes, calculated set points) the controller keeps in
memory. The default `0` switches the diagnostic log off.

## Diagnostics tools

Each device type comes with a command line tool that talks to the device without EOS, e.g. to
check the connection and the register values before the controller is configured:

```bash
uv run python -m aeoz.adapter.controllers.sma.smastpediagnostics --host 192.168.1.20
```

The tools and the protocol details are described in the `README.md` next to the controller
modules in `src/aeoz/adapter/controllers/`.
