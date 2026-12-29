**Find devices also finds SunSpec devices over Modbus TCP.** The discovery method
`sunspec:modbus` scans the local network for hosts that speak Modbus TCP and names the SunSpec
devices on them (inverters, batteries and meters of many vendors) by manufacturer, model, version
and serial number; a note names the Modbus hosts without SunSpec. It never asks the host of a
configured controller and proposes no settings yet. On the command line:
`python -m aeoz.adapter.controllers.sunspec.sunspecdiscovery`
([#150](https://github.com/b0661/AEOZ/issues/150)).
