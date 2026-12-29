% SPDX-License-Identifier: Apache-2.0
(control-<vendor><device>-page)=

# <Product name>

<!--
Only while the controller is not validated on a real device (`validated_with` is None): keep the
warning below, and drop the "Validated with" line.

:::{admonition} Not validated on a real device
:class: warning
This controller was written from <the protocol sources> and not yet checked on a real device.
Check its readings, and before you let it control the device, what it writes (diagnostics tool).
:::
-->

<!--
Device page of the controller type `<vendor>:<device>`. Copy this template to
docs/eos/adapter/control/<vendor><device>.md (the name of the controller module), replace every
<placeholder>, and drop the hints in comments. Keep the sections and their order; leave out only
"Control behaviour" for a controller that reports only.
-->

## Device

```{figure} <vendor image URL>
:height: 200px
:alt: <Product name>
:target: <vendor product page URL>
:align: right

Picture: <vendor>
```

<!--
The picture is the vendor's, shown from the vendor's URL (ADR 0018): never copy it into the
repository. Use the same URLs as the device description of the controller. The fixed height
makes pictures of any shape look alike.
-->

- **Controller type:** `<vendor>:<device>`
- **Models:** <supported models and firmware versions>
- **Validated with:** <the real device the controller was checked on, model and firmware, as
  `validated_with` of the device description>
- **Role:** <controls the device along the energy management plan | reports readings only>
- **Protocol:** <e.g. Modbus TCP, Speedwire UDP multicast>

<One paragraph: what the controller does with the device and what it leaves to the device.>

## Prepare the device

<Settings made on the device itself, in the order an installer makes them, e.g. enable Modbus TCP,
register the grid connection point meter, set a parameter mode. For each: what happens when it is
missing, and how the controller reports it.>

## Find the device

<How "Find devices" in the AEOZdash setup wizard finds the device: the discovery method, what the
device must allow for it, what it proposes (controller settings, battery and inverter device), and
when it is not found, e.g. in a container with a bridge network.>

<!--
A device no discovery method finds: say so, and name the values to look up for "Add a device that
was not found" (address, serial) and where to find them.
-->

## Connection

<Address, port, unit id, network routes, how many clients the device accepts at once.>

## Configuration

Minimal:

```json
{
  "adapter": {
    "provider": ["Control"],
    "control": {
      "controllers": {
        "<device_id>": {
          "controller_type": "<vendor>:<device>"
        }
      }
    }
  }
}
```

<A full example, when the type has optional settings worth showing.>

Every setting, with its default:

```{include} ../../../_generated/configadapter.md
:start-after: <!-- config-table aeoz.adapter.controllers.<vendor>.<vendor><device>.<Settings> begin -->
:end-before: <!-- config-table aeoz.adapter.controllers.<vendor>.<vendor><device>.<Settings> end -->
```

<!--
The table is generated from the settings class (`make gen-docs`); include it, never copy it. A
nested settings class (e.g. `pv_curtailment`) has a table of its own: include it as well.
-->

## Shared data keys

Published as `<device_id>:<key>`:

| Key | Unit | Meaning, sign |
|---|---|---|
| `<key>_w` | W | <meaning; positive when ...> |

Read from other controllers: <the settings that name a shared data key, e.g. `grid_power_key`,
the maximum age, and the fallback when the value is missing or stale. "None" if it reads none.>

## Readings as measurements

```json
{
  "adapter": {
    "control": {
      "device_measurement_data_keys": {"<measurement key>": "<device_id>:<key>"}
    }
  }
}
```

<Which keys fit which role list or device measurement key.>

## Control behaviour

<Only for a controller that controls. A table of the battery operation modes and how they are
executed, the control methods, the safe state, and every fallback (missing input, missing device
requirement) with what the device does then.>

## Diagnostics tool

```bash
uv run python -m aeoz.adapter.controllers.<vendor>.<vendor><device>diagnostics --help
```

<What the tool shows and the common invocations.>

## Troubleshooting

<Symptom, cause, remedy; one entry each.>

## Sources

- [<Product name>](<vendor product page URL>)
- <Protocol references: vendor documents, community sources. State how far the values are
  verified, e.g. "checked against a real device" or "unchecked".>
