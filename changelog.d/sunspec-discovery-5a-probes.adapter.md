**Find devices recognises devices without SunSpec.** The discovery method `modbus:tcp` (named
`sunspec:modbus` before) asks units that answer without SunSpec by the Modbus probes of the
controller types and proposes the controller of a recognised device. Its estimate grows by a probe
reserve of 60 s ([#150](https://github.com/b0661/AEOZ/issues/150)).
