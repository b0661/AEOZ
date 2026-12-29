**Controller types declare the SunSpec devices they drive.** `SUNSPEC_MATCHES` on a controller
class (`SunSpecMatch`: manufacturer, model pattern, offset of `unit_id`) lets `sunspec:modbus`
propose the type without vendor code; the device-controller skill and guide describe it. A
discovery method now gets the registered controller classes (`DiscoveryMethod.controllers`) and
may name the controller types it proposes from them (`proposed_controller_types`); ADR 0030 is
amended ([#150](https://github.com/b0661/AEOZ/issues/150)).
