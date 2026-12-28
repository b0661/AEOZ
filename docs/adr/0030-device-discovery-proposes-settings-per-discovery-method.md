# Device discovery proposes settings per discovery method

A device controller needs values that are hard to find by hand: the serial number of an SMA Energy
Meter, the address of an inverter. Device discovery
([#138](https://github.com/b0661/AEOZ/issues/138)) finds the devices on the network and offers
these values, first for SMA Speedwire.

- **One discovery method per protocol**, e.g. `sma:speedwire`, not per controller type. One run of a
  method finds devices of several controller types (energy meters and inverters answer the same
  Speedwire request), and of none. A method is a `DiscoveryMethod` in
  `adapter/controllers/controldiscovery.py`, registered in `DISCOVERY_METHODS` of
  `adapter/control.py` next to the controller settings union, and lives next to its protocol.
- **A method only proposes.** A found device carries zero or more settings proposals: a controller
  type and the settings of that controller the method could fill in, never the keys that link
  controllers to each other (`grid_power_key`). The user adds a proposal as a new controller through
  the configuration (`add_entry` in AEOZdash, with its ETag check); nothing is configured by
  itself. A proposal that matches a configured controller (same type, same identifying settings)
  names it in `configured_as`.
- **A method does not disturb the installation**: it sends only the requests its protocol needs,
  reads but never writes to a device, never changes the configuration and never stops or pauses a
  running controller.
- **Bounded and synchronous**: a run takes at most `duration_s` (10 s at most), one run per method
  at a time, answered by one REST call (`POST /v1/control/discovery/{method_id}`); no job, no
  polling. Discovery works while the control adapter is disabled.
- **Discovery hints** direct a run, e.g. the address of a device behind a bridge network. Each
  method has its own Pydantic hints model; the REST API publishes its JSON schema and defaults,
  and AEOZdash builds its form from them.

## Considered Options

- **Each controller discovers its own device**: rejected. One protocol request would be sent once
  per controller type, and a device that no controller type knows would not be shown.
- **Configure found devices automatically**: rejected. A wrong guess would control a real device;
  the user decides, and names the device.
- **Background discovery with a job and polling**: rejected for the first methods. A few seconds
  fit into one request; a job adds state, cancellation and cleanup.
- **Subnet scans**: rejected. Only multicast requests and single addresses the user names are
  asked.

## Consequences

- A new protocol is a new discovery method and one entry in `DISCOVERY_METHODS`; controllers and
  their settings stay unchanged.
- Proposals are checked against the settings class of their controller type field by field;
  a proposal that does not fit is dropped and logged, its device is still shown.
- The configuration stays the only place where controllers are created, with its validation and
  conflict check.
