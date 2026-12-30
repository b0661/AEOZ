# SunSpec over Modbus

Developer notes. What the discovery finds and how to use it is in "Find devices" of the Control
adapter page (`docs/eos/adapter/adaptercontrol.md`).

## Files

- `sunspecmodbus.py`: SunSpec over Modbus, read only: the marker "SunS" at 40000, 50000 or 0
  (word order also swapped), the strict walk of the chain of models and the common model
  (model 1). Pure functions over a `read(address, count)` function of one unit.
- The device discovery `modbus:tcp` that uses it lives in `../modbus/modbusdiscovery.py` (see its
  README).
- Tests: `tests/test_adaptcontrolsunspecmodbus.py`.

## Attribution

The strict walk of the chain of models follows EOS-Energiezentrale
(<https://github.com/Akkudoktor-EOS/EOS-Energiezentrale>, `energy/plugins/fronius_modbus.py`,
Apache-2.0, Copyright 2026 szech77 and the respective contributors). Unlike it, a model id may
repeat: SolarEdge puts the common model of each meter in the chain of its inverter.
