# Ebyte NA111-A monitor

Developer notes of the device controller `ebyte:na111-a`. How to prepare, find and configure the
gateway is on the device page of the documentation:
[Ebyte NA111-A](../../../../../docs/eos/adapter/control/ebytena111a.md). How to add or change a
controller: `docs/develop/devicecontroller.md`.

## Files

- `ebytena111a.py`: decoding of `/3.json`, the web probe, the monitor thread, settings and
  controller.
- `ebytena111adiagnostics.py`: diagnostics tool for a real gateway, not used by EOS.
- Tests: `tests/test_adaptcontrolebytena111a.py` and
  `tests/test_adaptcontrolebytena111adiagnostics.py`, with a recorded `/3.json` reduced to the
  three fields the controller keeps.

## What is read

| Data | How | When |
|---|---|---|
| Modbus port reachable | TCP connect to `port`, closed at once | Every `poll_interval` (≥ 60 s) |
| Model, firmware, MAC address | GET `/3.json` on `web_port`: fields `__02`, `__04`, `__05` | Every `poll_interval` |

`/3.json` is JavaScript, not JSON: it sets `downLoadList['3json']` and a string `dat0` with the
first part of the settings in JSON notation; the web page joins it with `/4.json` to `/7.json`.
The controller takes only the three fields by name with a regular expression: the same string
holds the password of the web interface, and `/5.json` holds the MQTT settings in clear. The
controller reads no other page and never logs in.

The web server of firmware 9013-2-12 drops every second connection: `http_get` asks once more
after 2 s. Checks stay at least 60 s apart, also after a failure (`reconnect_backoff`).

On the Modbus port an absent unit is silent (no exception code 0x0B): device discovery waits for
the timeout per unit.

## Sources

- [Ebyte NA111-A](https://www.cdebyte.com/products/NA111-A): product page.
- Ebyte, NA111-A User Manual, version 1.2 (from the vendor; not in the repository).
- The page format and the fields were checked read-only on an NA111-A with firmware 9013-2-12.
