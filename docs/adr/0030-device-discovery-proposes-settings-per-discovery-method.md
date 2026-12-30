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

## Amendment: device sections and the kept report

Added with steps 4 and 5 of [#138](https://github.com/b0661/AEOZ/issues/138).

- **Proposals also for device sections.** A proposal names its configuration list in
  `config_key`: `adapter.control.controllers` with a controller type, or a device section of
  `DEVICE_SECTIONS` (`devices.batteries`, `devices.inverters`) without one, e.g. the inverter
  profile of an SMA hybrid inverter's type and the rated capacity of its battery. A method lists
  the sections it may propose for in `DEVICE_SECTIONS`; its proposals are checked against the
  settings class of the section field by field, nested settings such as `profile_adjustment` key
  by key. A battery or inverter device has no identifying settings of its own: AEOZdash writes the
  identity of the found device (`<method_id>/serial:<serial>`, else by address) into its
  `discovered_as` list when adding it, and the device is `configured_as` the entry that holds this
  identity. Entries without it (made by hand) are found through the controller: the battery that
  the configured controller of the same found device names in `battery_id`, and the inverter
  device with that `battery_id`.
- **AEOZdash links, methods don't.** A method still proposes no linking keys. AEOZdash adds the
  proposals of one found device together, battery first, then inverter device, then controller,
  each with its own ETag check, and sets `battery_id` of the inverter device and the controller to
  the battery's id. If one change fails, the ones before stay: each entry is valid on its own, and
  a new try skips what is configured now.
- **The results are kept as a discovery report.** A run merges what it found into the report of
  its method (`data_folder_path/devicediscovery/`): a device found again replaces its entry (same
  serial, else same address), others stay with their `last_seen`. The report is read and cleared
  through `GET` and `DELETE /v1/control/discovery/{method_id}/report`; `configured_as` is set from
  the configuration when it is read. This is state, unlike the run itself, but it holds only what
  the user saw already and is cleared by the user; a run stays bounded and synchronous.

## Amendment: discovery job

Added with step 1 of [#150](https://github.com/b0661/AEOZ/issues/150).

- **Background discovery and address-range scans are adopted** by
  [ADR 0031](0031-device-discovery-runs-as-one-background-discovery-job.md). "Bounded and
  synchronous" and the rejected options "Background discovery with a job and polling" and "Subnet
  scans" above no longer hold: methods run in one discovery job at a time, bounded by their
  estimate and the job limit, and `POST /v1/control/discovery/{method_id}` is replaced by the job
  API. Discovery still works while the control adapter is disabled.

## Amendment: controller types declare what a method finds

Added with step 3 of [#150](https://github.com/b0661/AEOZ/issues/150).

- **A vendor-neutral protocol learns its controller types from the controllers.** `sunspec:modbus`
  finds devices of many vendors; which controller type drives a device is known to the controller,
  not to the method. A controller class declares the SunSpec devices it drives in
  `SUNSPEC_MATCHES` (`SunSpecMatch`: manufacturer, model pattern, offset of `unit_id`), and the
  method proposes the types that declare a match. "Controllers and their settings stay unchanged"
  above no longer holds for such a protocol: a controller type it should propose adds its
  declaration. The method still holds no vendor code.
- **A method gets the registered controller classes.** `run_discovery` creates the method with
  the controller classes by type (`DiscoveryMethod.controllers`), and the classmethod
  `proposed_controller_types(controllers)` tells the types it may propose; by default
  `CONTROLLER_TYPES`. The registry check, the proposal check and the REST method list use it, so
  a method that names its types itself is unchanged.
- **Considered:** registering a subclass of the method bound to the controller types, built at
  run time; rejected. Under `python -m` the registered subclass came from a second copy of the
  module, whose hints did not fit those of the command line, which then had to hand over to the
  imported module.

## Amendment: probes of controller types

Added with step 5a of [#150](https://github.com/b0661/AEOZ/issues/150). The method
`sunspec:modbus` is renamed `modbus:tcp` (not released): it identifies devices by SunSpec and by
the probes below.

- **A controller type declares how its device is recognised without SunSpec.** `MODBUS_PROBES`
  (`ModbusProbe`): at most 2 reads of at most 64 registers, function 3 or 4 only, an optional
  retry after a declared pause, and `identify`, which returns the device (`ProbeIdentity`) or
  None. `modbus:tcp` runs every probe on every unit that answered without SunSpec. A probe reads
  registers that identify the device, not only measurements. Two types that claim one unit give
  candidates and no controller proposal.
- **One device per unit, unless it tells who it is.** Units with the same serial number, or on one
  host and port the same unique value (e.g. a MAC), are one device. Without them each unit is a
  device of its own (two meters of one type behind a gateway), unless the host also answers the
  absent unit 247 the same way (asked within the unit scan budget only): then the device ignores
  the unit id and is one device, no gateway. A device recognised by its web page is listed at its
  web port, apart from a gateway entry of its host.
  A probe or web probe stopped in between (cancel, time) claims nothing.
- **A controller type may recognise its device by the web interface of its host.**
  `HTTP_PROBES` (`HttpProbe`): one GET of a declared path on a declared port of a host that
  accepted TCP on a Modbus port, once per host, without credentials (also none from the
  environment), without following redirects, the answer capped and asked once more after a
  dropped connection. There is no scan for web servers: ADR 0031 limits the Modbus scan, and the
  web probe adds one request per found host. Only the `ProbeIdentity` is kept, never the answer:
  device pages may send secrets under opaque names (an allowlist, not a name-based redaction).
- **A probe may identify a Modbus gateway.** Its host is then listed as a gateway, with the
  proposal of its controller, without the two-identity rule, and its bus is scanned like that of
  a gateway named in the hints.
- **Time:** the estimate gets a probe reserve of 60 s; probes stop at the deadline.
- **Considered:** a vendor-specific discovery method per device type; rejected, it would scan the
  network again. Declarative matching (fixed values or patterns only); rejected, an ASCII serial
  or a register that echoes the unit id needs a function. Redacting the answer by key names;
  rejected, the Ebyte NA111-A sends its web password under a field named `pass` and its MQTT
  values under numbered fields.
