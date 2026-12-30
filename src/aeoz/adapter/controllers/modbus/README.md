# Modbus device discovery

Developer notes. What the discovery finds and how to use it is in "Find devices" of the Control
adapter page (`docs/eos/adapter/adaptercontrol.md`).

## Files

- `modbusdiscovery.py`: device discovery `modbus:tcp` (ADR 0030, ADR 0031): address-range scan
  for Modbus TCP hosts, the devices on their unit ids, merged by serial number, and the unit scan of
  Modbus gateways. Devices are identified by SunSpec (`../sunspec/sunspecmodbus.py`).
  `python -m aeoz.adapter.controllers.modbus.modbusdiscovery` prints what it finds, without a
  running AEOZ application.
- Proposals: a controller type declares the devices it drives with `SUNSPEC_MATCHES`
  (`SunSpecMatch`, `controlabc.py`); the method gets the registered controller classes
  (`DiscoveryMethod.controllers`) and proposes the types that declare matches
  (`proposed_controller_types`), so it knows no vendor.
  The ratings come from the SunSpec models 120, 702, 713 and 802 (definitions:
  <https://github.com/sunspec/models>).
- Probes: units without SunSpec are asked by the `MODBUS_PROBES` of the controller types, and the
  web interface of each host by their `HTTP_PROBES` (`controlabc.py`, ADR 0030 amendment "probes
  of controller types"); only the returned `ProbeIdentity` is kept.
- Tests: `tests/test_adaptcontrolmodbusdiscovery.py`.
