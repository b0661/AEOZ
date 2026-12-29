Batteries (`devices.batteries`, also `devices.electric_vehicles`) and inverters
(`devices.inverters`) have the optional setting `discovered_as`: the identities of the device as
device discovery found it, e.g. `sma:speedwire/serial:3015000000`. AEOZdash sets it when it adds a
found device, so that the discovery shows the device as configured. It is not used for planning;
existing configurations need no change.
