# SMA device controllers

Developer notes. How to prepare, connect and configure the devices, and what the controllers
provide, is on the device pages of the documentation:

- [SMA Energy Meter](../../../../../docs/eos/adapter/control/smaenergymeter.md)
  (`sma:energy-meter`)
- [SMA Sunny Tripower Smart Energy](../../../../../docs/eos/adapter/control/smastpe.md)
  (`sma:sunny-tripower-smart-energy`)

How to add or change a controller: `docs/develop/devicecontroller.md`.

## Files

- `smaspeedwire.py`: the Speedwire envelope shared by all SMA devices (tags, Tag0, SMA Net 2 data
  tags), the device discovery request and answer, and the sockets (multicast and request).
- `smaspeedwireemeter.py`: the energy meter protocol 0x6069 on top of it: OBIS decoder and the
  listener of the `sma:energy-meter` controller.
- `smaspeedwirediscovery.py`: device discovery `sma:speedwire` (ADR 0030): energy meters by their
  telegrams, inverters by the Speedwire discovery request and a read-only Modbus TCP probe.
  `python -m aeoz.adapter.controllers.sma.smaspeedwirediscovery` prints what it finds, without a
  running AEOZ application.
- `smaenergymeter.py`: controller `sma:energy-meter` on top of the listener of
  `smaspeedwireemeter.py`.
- `smastpe.py`: controller `sma:sunny-tripower-smart-energy`: settings, control thread, mode
  mapping and register access. The module docstring describes the control methods.
- `smastpepid.py`: grid power controller (PID) and PV limiter of the STP-SE.
- `smastpediagnostics.py`: diagnostics tool of the STP-SE, not used by EOS.
- Tests: `tests/test_adaptcontrolsmaspeedwire.py`, `test_adaptcontrolsmaspeedwirediscovery.py`,
  `test_adaptcontrolsmaenergymeter.py`,
  `test_adaptcontrolsmastpe.py`, `test_adaptcontrolsmastpepid.py`,
  `test_adaptcontrolsmastpediagnostics.py`.

## Speedwire decoder

Independent implementation of the published SMA Energy Meter protocol:
[EMETER-Protokoll-TI-en-10](https://developer.sma.de/fileadmin/content/www.developer.sma.de/docs/EMETER-Protokoll-TI-en-10.pdf).
It does not include code copied from GPL implementations.

- Structure: outer SMA tag envelope, Tag0, SMA Net 2 tag, protocol ID `0x6069`, meter address,
  wrapping millisecond ticker, and OBIS/value records.
- The ticker is a device-relative millisecond counter, not a Unix timestamp. `received_at` is the
  local UTC receive time.
- Unknown standard measurement indexes are consumed and omitted from the named measurements.
  Unsupported measurement types are rejected rather than guessed.
- Energy counters are converted from watt-seconds to kWh (kvarh, kVAh); power stays in W, current
  and voltage are converted from mA and mV, the power factor is divided by 1000.
- The test telegrams are synthetic: they test the parser mechanics, not a capture of a real
  meter.

## STP-SE registers

Register reference used:
[ha-modbus-akku-adapter](https://github.com/Optic00/ha-modbus-akku-adapter/blob/main/docs/modbus-register-referenz.md)
(community). The diagnostics tool reads every register the controller uses and further status
registers, decoded and with the raw words.
