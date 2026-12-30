% SPDX-License-Identifier: Apache-2.0
(control-ebytena111a-page)=

# Ebyte NA111-A

## Device

```{figure} https://www.cdebyte.com/Uploadfiles/Picture/2023-9-14/20239141139579434.jpg
:height: 200px
:alt: Ebyte NA111-A
:target: https://www.cdebyte.com/products/NA111-A
:align: right

Picture: Ebyte
```

- **Controller type:** `ebyte:na111-a`
- **Models:** Ebyte NA111-A, an RS485 to Ethernet serial server used as a Modbus gateway;
  firmware 9013-2-12
- **Validated with:** Ebyte NA111-A, firmware 9013-2-12
- **Role:** watches the gateway only: no readings, no control
- **Protocol:** TCP connect to the Modbus TCP port, HTTP GET of the web interface

The NA111-A connects Modbus RTU devices on its RS485 bus, e.g. a meter, to the network. The
controller watches the gateway itself: once a minute it checks that the Modbus TCP port accepts a
connection and reads the model, the firmware and the MAC address from the web interface. A
gateway that does not answer shows as disconnected with the error in AEOZdash. The controller
sends no Modbus request: the devices behind the gateway need controllers of their own.

## Prepare the device

- **Modbus gateway mode:** set the NA111-A in its web interface to convert Modbus TCP to Modbus
  RTU (see its user manual), with the serial settings of the bus (baud rate, parity) and its
  Modbus TCP port, e.g. 8887.
  Without it the devices on the bus do not answer over the network; the controller still shows
  the gateway as reachable, since it only checks that the port accepts a connection.
- **Address:** give the gateway a fixed IPv4 address, in its web interface or in the router.

The controller changes no setting of the gateway and never logs in to its web interface.

## Find the device

**Find devices** in the AEOZdash setup wizard finds the gateway with the discovery method
`modbus:tcp`: the gateway accepts a connection on its Modbus TCP port (add the port, e.g. 8887,
to the ports of the search), and its web interface answers `/3.json` with the model `NA111`. The
search lists it as a Modbus gateway with the controller `ebyte:na111-a` proposed, and scans its
RS485 bus for devices within the unit scan budget.

Of `/3.json` the search and the controller keep only the fields `__02` (model), `__04`
(firmware) and `__05` (MAC address): the page also holds the password of the web interface.

## Connection

- **Address:** `host`, the IPv4 address or host name of the gateway.
- **Ports:** `port`, the Modbus TCP port (8887), and `web_port`, the web interface (80).
- **Clients:** the controller holds no connection: every check connects anew and closes at once.

## Configuration

Minimal:

```json
{
  "adapter": {
    "provider": ["Control"],
    "control": {
      "controllers": {
        "gateway1": {
          "controller_type": "ebyte:na111-a",
          "host": "192.168.1.5"
        }
      }
    }
  }
}
```

Every setting, with its default:

<!-- pyml disable line-length -->
```{include} ../../../_generated/configadapter.md
:start-after: <!-- config-table aeoz.adapter.controllers.ebyte.ebytena111a.EbyteNa111aSettings begin -->
:end-before: <!-- config-table aeoz.adapter.controllers.ebyte.ebytena111a.EbyteNa111aSettings end -->
```
<!-- pyml enable line-length -->

## Shared data keys

None: the controller publishes no readings. Its status shows `modbus_port` and `web_interface`
(`reachable`), `model`, `firmware` and `mac`; the time of the last check is the time of the status.

Read from other controllers: none.

## Readings as measurements

None.

## Diagnostics tool

```bash
uv run python -m aeoz.adapter.controllers.ebyte.ebytena111adiagnostics --help
```

It runs the check of the controller once, or `--count` times at least 60 s apart, and prints
whether the Modbus port answers, and the model and firmware; `--show-mac` adds the MAC address.

```bash
uv run python -m aeoz.adapter.controllers.ebyte.ebytena111adiagnostics --host 192.168.1.5
```

## Troubleshooting

- **Disconnected, "refused" or "timed out":** the gateway is off, has another address, or its
  Modbus TCP port differs from `port`. Check it in the web interface of the gateway.
- **Disconnected, "No answer of the web interface":** the web interface is on another port than
  `web_port`, or the gateway is busy. The gateway drops some connections; the controller asks
  once more after 2 s and checks again after `poll_interval`.
- **"Field __02 missing" or "not NA111":** the device at `host` is no NA111-A, or its firmware
  sends another page.

## Sources

- [Ebyte NA111-A](https://www.cdebyte.com/products/NA111-A)
- Ebyte, NA111-A User Manual, version 1.2: web interface, Modbus TCP to RTU mode.
- The fields of `/3.json` were checked read-only on an NA111-A with firmware 9013-2-12.
