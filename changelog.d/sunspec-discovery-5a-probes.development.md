**Controller types declare probes.** `MODBUS_PROBES` (`ModbusProbe`, `ModbusRead`) on the
controller class lets `modbus:tcp` recognise a device without
SunSpec and propose the type; `identify` returns a `ProbeIdentity`, the only part of an answer that
is kept. DC9 and ADR 0030 describe the rules ([#150](https://github.com/b0661/AEOZ/issues/150)).
