# SunSpec device discovery

Developer notes. What the discovery finds and how to use it is in "Find devices" of the Control
adapter page (`docs/eos/adapter/adaptercontrol.md`).

## Files

- `sunspecmodbus.py`: SunSpec over Modbus, read only: the marker "SunS" at 40000, 50000 or 0
  (word order also swapped), the strict walk of the chain of models and the common model
  (model 1). Pure functions over a `read(address, count)` function of one unit.
- `sunspecdiscovery.py`: device discovery `sunspec:modbus` (ADR 0031): address-range scan for
  Modbus TCP hosts, the SunSpec devices on their unit ids, merged by serial number.
  `python -m aeoz.adapter.controllers.sunspec.sunspecdiscovery` prints what it finds, without a
  running AEOZ application.
- Proposals: a controller type declares the devices it drives with `SUNSPEC_MATCHES`
  (`SunSpecMatch`, `controlabc.py`); the method gets the registered controller classes
  (`DiscoveryMethod.controllers`) and proposes the types that declare matches
  (`proposed_controller_types`), so it knows no vendor.
  The ratings come from the SunSpec models 120, 702, 713 and 802 (definitions:
  <https://github.com/sunspec/models>).
- Tests: `tests/test_adaptcontrolsunspecmodbus.py`, `tests/test_adaptcontrolsunspecdiscovery.py`.

## Attribution

The strict walk of the chain of models follows EOS-Energiezentrale
(<https://github.com/Akkudoktor-EOS/EOS-Energiezentrale>, `energy/plugins/fronius_modbus.py`,
Apache-2.0, Copyright 2026 szech77 and the respective contributors). Unlike it, a model id may
repeat: SolarEdge puts the common model of each meter in the chain of its inverter.
