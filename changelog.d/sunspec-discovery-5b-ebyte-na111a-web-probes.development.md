**Controller types declare web probes.** `HTTP_PROBES` (`HttpProbe`, `HttpAnswer`) on the controller
class let `modbus:tcp` recognise a device by one GET of its web interface; `identify` returns a
`ProbeIdentity`, the only part of the answer that is kept. DC9 and ADR 0030 describe the rules
([#150](https://github.com/b0661/AEOZ/issues/150)).
