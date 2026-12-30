% SPDX-License-Identifier: Apache-2.0
(develop-device-controller-page)=

# Adding a device controller

A **device controller** connects the Control adapter to one real device: it carries out the
energy management plan on the device, reports the device's readings, or both (see the
{ref}`glossary-page`). This guideline describes how to add a new controller type, e.g.
`sma:energy-meter`, and the rules every controller follows. How the adapter itself works, its
shared data store and its status API, is described in {doc}`adaptcontrol`.

:::{admonition} With an AI coding agent
:class: note
The skill `ai/skills/device-controller/SKILL.md` gives an agent the same steps and rules, in a
compact form. The hard rules carry the same ids `DC<n>` in the skill and on this page, and a test
fails when they differ: change both together.
:::

## Steps for a new controller type

The existing controllers in `src/aeoz/adapter/controllers/` are worked examples: the SMA Energy
Meter (`sma/smaenergymeter.py`) and the BYD Battery-Box (`byd/bydbatterybox.py`) only report
readings, the SMA Sunny Tripower Smart Energy (`sma/smastpe.py`) controls a battery.

1. **Create the files.** File names follow the filename rules in `pyproject.toml`: lowercase
   letters and digits only.
   - `src/aeoz/adapter/controllers/<vendor>/<vendor><device>.py` holds the settings, the thread
     and the controller.
   - `src/aeoz/adapter/controllers/<vendor>/<vendor><device>diagnostics.py` is a command line
     tool that talks to the device without EOS. Users run it to check the connection and the
     register values before they configure the controller, and you will use it while you write
     the controller. It uses the code of the real control thread, so it shows what the controller
     does. Give it an option for every setting that selects a control path, e.g. the mode or a
     detected requirement, let it report what the controller checks on connect (DC3), and when
     it writes, let it call `_on_shutdown()` on exit, so the device is left as the controller
     would leave it.
   - `src/aeoz/adapter/controllers/<vendor>/README.md` keeps the developer notes: the files, the
     protocol sources, and how the protocol was verified. Everything a user needs goes on the
     device page (step 8), and the README links to it.
   - `tests/test_adaptcontrol<vendor><device>.py` holds the tests, the diagnostics tool gets its
     own test module.
   - Protocol code that several controllers of one vendor share, e.g. the Speedwire parser
     `sma/smaspeedwire.py`, sits next to them.
2. **Define the settings.** Derive from `ControllerBaseSettings` and declare
   `controller_type: Literal["<vendor>:<device>"]` without a default. The type is the
   discriminator of the configuration and must always be saved. Give every field a
   `description` and `examples` in `json_schema_extra`: they appear as help in the Config tab
   and in the generated configuration reference. The examples of all fields, `controller_type`
   included, must together make a valid settings instance: the generated settings table builds
   its example from them, and `make gen-docs` warns and leaves the example out otherwise. Write a
   description as one paragraph: it is shown in a Markdown table, where a line break splits the
   row and a bare `<device_id>` reads as HTML, so put such placeholders in backticks. List the
   fields that may change without a restart of the controller in `_LIVE_FIELDS`.
3. **Write the thread.** All device I/O runs in one thread per controller, never in the event
   loop. A controller that only reports derives its thread from `MonitorThreadBase`, one that
   controls from `ControllerThreadBase[<Command>]` with its own `ControlCommand` subclass. For
   Modbus TCP devices, `controllers/controlmodbus.py` provides `ModbusTcpMonitorThreadBase` and
   `ModbusTcpControllerThreadBase`. The hook contract is in the docstrings of the base classes:
   `_connect()` and `_read_status()` raise on failure (the base class then disconnects, backs off
   and reconnects), and `_disconnect()` is idempotent and never raises. `_read_status()` returns
   the status: the readings, which it publishes as shared data keys, and status values that are
   not readings, e.g. a detected device requirement or a limit in force, which it returns without
   publishing them.
4. **Write the controller.** Derive from `ControllerBase` and declare
   `Settings: ClassVar[type[<Settings>]]`, the device in `DEVICE_DESCRIPTION`, the keys it
   publishes in `PROVIDED_DATA_KEYS`, and the diagnostic event fields to graph in
   `DIAGNOSTIC_SERIES` (with `DIAGNOSTIC_GRAPHS` if the automatic graphs do not fit). The
   device description names the vendor, the product, the vendor's product page, the URL of the
   vendor's picture of the device (PNG, JPEG, GIF or WebP), the device page, and in
   `validated_with` the real device, model and firmware, the controller was checked on (None
   while it is not validated). AEOZdash shows the picture and links the device page next to the
   controller; the AEOZ application fetches
   the picture once and serves it from its local cache. `_create_control_thread()` creates the
   thread and passes `self._thread_kwargs()`. A controller that controls overrides
   `_emplan_to_commands()` when the plan needs more than the mapping of the base class.
5. **Register the type.** Add the settings class to the `ControllerSettings` union in
   `src/aeoz/adapter/control.py`.
6. **Test without hardware.** Use a fake device, e.g. a fake Modbus client or recorded packets.
   The tests run without hardware and without network. Store real captures as fixtures in
   `tests/testdata/`. Cover decoding, every command or mode, the safe state, missing and stale
   inputs, reconnect, and each fallback of DC2 and DC3. Derive the control method of every mode,
   fallbacks included, from one function, and test every row of the mode table with and without
   each detected device requirement. When `_connect()` starts reading a new register, let the
   fake device serve it with the value of a normal device: otherwise every other test runs the
   fallback without anyone noticing. Then check the controller on a real device. Without a
   device of your own, write a read-only collector script that a user with the device runs: it
   reads only the registers or packets in question and prints no serial numbers, so its output
   can be shared. A controller that controls counts as validated only when what it writes was
   checked on the device too, e.g. with its diagnostics tool. Set `validated_with` from the
   result. Without such a check it stays None: the
   device page then carries a warning, and AEOZdash marks the type "not validated" next to the
   controller and in "Find devices".
7. **Let discovery find the device.** "Find devices" in the AEOZdash setup wizard fills in the
   values users find hardest, e.g. a serial number or an address. When the protocol can find the
   device, extend the discovery method of the protocol, e.g. `sma:speedwire` in
   `sma/smaspeedwirediscovery.py`, or add one: a `DiscoveryMethod`
   (`controllers/controldiscovery.py`,
   [ADR 0030](../adr/0030-device-discovery-proposes-settings-per-discovery-method.md)) next to
   the protocol code, registered in `DISCOVERY_METHODS` of `src/aeoz/adapter/control.py`. It
   proposes the settings of the new type that the device tells; a method that also proposes a
   battery or inverter device lists these sections in `DEVICE_SECTIONS`. Test it with recorded
   answers, and follow DC9. A device that speaks SunSpec needs no vendor code in a method:
   declare `SUNSPEC_MATCHES` on the controller class (`SunSpecMatch` in `controlabc.py`:
   manufacturer `Mn`, a regular expression on the model `Md`, the offset of `unit_id` from the
   SunSpec unit), and `modbus:tcp` proposes the type. A Modbus device without SunSpec declares
   `MODBUS_PROBES` (`ModbusProbe`: up to two reads of up to 64 registers, function 3 or 4, and
   `identify`), a device known by the web interface of its host `HTTP_PROBES` (`HttpProbe`: one
   GET of a fixed path, no credentials, only the returned `ProbeIdentity` is kept). Test a probe
   with answers recorded read-only from the real device. A device that no method can find is
   added by hand; its device page says so under "Find the device".
8. **Write the device page.** Every controller type has a page in `docs/eos/adapter/control/`,
   named after the controller module, e.g. `smastpe.md`, built from the template below. Its
   configuration section includes the generated settings table of the settings class, and of
   each nested settings class such as `pv_curtailment`, instead of copying it. Add the page to
   the table and the toctree in `docs/eos/adapter/adaptercontrol.md`.
9. **Update the generated documentation and the changelog.** `make gen-docs` regenerates the
   configuration reference and the OpenAPI description. Describe the new controller type in a
   changelog fragment, `changelog.d/<name>.adapter.md` (see `changelog.d/README.md`).

In the pull request, state for every hard rule how the new controller meets it, or why it does
not apply.

When you change an existing controller, apply the hard rules to what you change, and keep its
device page up to date: settings, shared data keys, modes, fallbacks and the sections "Prepare
the device" and "Find the device".

## Reference implementations

Other projects already talk to many devices. Read them for protocol facts before you write a
controller or a discovery method:

- [Akkudoktor-EOS/EOS-Energiezentrale](https://github.com/Akkudoktor-EOS/EOS-Energiezentrale)
  (Apache-2.0) is the parent project's Home Assistant integration for direct device control and
  discovery. Its vendor plugins are in `custom_components/eos_energiezentrale/energy/plugins/`
  (SMA, Fronius, Huawei, Victron and more), its Speedwire discovery in
  `custom_components/eos_energiezentrale/bridge/speedwire.py`.
- [RalfOGit/libspeedwire](https://github.com/RalfOGit/libspeedwire) (MIT) implements Speedwire
  packets, discovery and device queries; the Speedwire identification of AEOZ takes its facts
  from there.

Code from an Apache-2.0 or MIT source may be ported. Keep its attribution: copyright and license
in the module docstring and the vendor `README.md`, and its `NOTICE` lines where it has one. Adapt
it to the AEOZ architecture, the controller thread, the settings and the shared data keys; never
take over the structure of a Home Assistant integration. From a source under the GPL take facts
only, e.g. register numbers and packet layouts, but no code.

## Hard rules

A controller acts on real devices: a battery, an inverter, the grid connection of a house. The
rules below make sure a failure of the AEOZ application, of the network or of another device leaves the
installation in a safe and understandable state.

**DC1 Safe state.** A controller that controls implements `_enter_safe_state()` so the device
runs safely without EOS: it regulates itself, or the battery is held at 0 W. The base class
enters the safe state when no command of the plan is valid and on shutdown; the controller also
enters it when an input the active command needs is missing. Where shutdown should leave the
device otherwise, `_on_shutdown()` does so, and the device page states both.
*Why:* the AEOZ application can stop, lose its plan or lose the network at any time; the device must not keep the
last command forever. *Example:* the SMA STP-SE hands the battery back to the inverter's own
self-consumption control. Without a grid connection point meter in the inverter, its safe state
holds the battery at 0 W, and its shutdown only deactivates the external setpoint.

**DC2 Values of other devices.** A value from another device comes from a shared data key named
in a setting, with a maximum age. A missing or stale value leads to a documented fallback, the
safe state or 0 W. The change into and out of the fallback is logged once, not in every cycle.
*Why:* the other device can be unreachable, and a control loop on an old value does harm.
*Example:* the STP-SE reads the grid power from `grid_power_key` (e.g. `meter1:grid_net_w`);
older than `grid_power_max_age_s`, the battery is held at 0 W.

**DC3 Device requirements.** What the device must have or be set to, e.g. a grid connection point
meter or a parameter mode, is stated on the device page under "Prepare the device" and checked on
connect where the device reports it. When it is missing, the controller uses a documented
fallback and reports it in the log and in its status. The controller leaves the setup parameters
of the device as the installer set them. A requirement the device reports only indirectly is
detected on every connect and logged when the result changes; a refused read counts as missing.
The result is a status value. A setting `auto | present | absent` overrides the detection, and
until the detection is confirmed on a real device, the device page and the docstring call it
unverified.
*Why:* the installer owns the device setup, and a silent misconfiguration looks like a controller
bug. A detection from indirect evidence can be wrong, and the user needs a way out that does not
wait for a fix. *Example:* the STP-SE checks on connect that the active power limitation mode is
"plant control"; without it, PV curtailment is not used. It detects the grid connection point
meter of the inverter from the grid power the inverter reports, with the setting
`inverter_grid_meter` as override.

**DC4 Persistent parameters.** A parameter the device stores persistently is written only when
its value changes, with a rate limit, and released to its neutral value when the controller leaves
the mode that needs it, in the safe state and on shutdown. The device page names the device's own
fallback if the controller vanishes without releasing it.
*Why:* persistent memory wears out under cyclic writes, and a forgotten limit stays after the
AEOZ application has gone. *Example:* the PV limit of the STP-SE (`pv_curtailment`).

**DC5 Report-only controllers.** A controller that only reports readings writes nothing but the
requests its protocol needs to read, through one guarded method.
*Why:* a user who configures a monitor does not expect it to change the device.
*Example:* the BYD Battery-Box monitor writes only its mailbox requests
([ADR 0013](../adr/0013-byd-monitor-writes-only-mailbox-requests.md)).

**DC6 Battery and inverter limits.** Battery and grid set points stay within the limits resolved
like for the optimization (`resolve_battery_parameters` and the inverter device of the battery),
evaluated for every command. When they cannot be resolved, the last usable limits apply; without
any, the battery is held at 0 W and an error is logged.
*Why:* the plan, the controller and the device must agree on what the battery may do, including
temperature and SoC derating.

**DC7 Readings, units and signs.** Readings leave the controller only as shared data keys; the
Control adapter maps them to measurements
([ADR 0012](../adr/0012-measurement-mapping-at-the-control-adapter.md)). A key ends with its
unit (`_w`, `_kwh`, `_percent`, `_c`, `_factor`, ...), and the device page states its sign
convention. Status values that are not readings (DC3) are not published.
*Why:* one controller serves many installations, and the user decides which reading means what.
The unit suffix lets AEOZdash show the unit.

**DC8 User interface.** Views of a controller go into AEOZdash and the AEOZ application API
(`aeoz.applications`, [ADR 0017](../adr/0017-independent-aeoz-applications.md)). The AEOZdash
view gets its data through a method of the AEOZ application client (`AeozClient`,
[ADR 0019](../adr/0019-aeozdash-uses-the-aeoz-application-through-one-client.md)), never through
`requests` calls of its own. Display settings of the view (names, colors, what is shown) go into
the AEOZdash configuration ([ADR 0022](../adr/0022-aeozdash-has-its-own-configuration.md)); the
controller settings stay in the AEOZ configuration.
*Why:* they are the only applications of AEOZ, and one client keeps REST paths and error
handling in one place.

**DC9 Device discovery.** A discovery method (`DiscoveryMethod`,
[ADR 0030](../adr/0030-device-discovery-proposes-settings-per-discovery-method.md)) sends only
the requests its protocol needs to find and identify a device: no logins, no writes to a device,
no change of the configuration, and an address-range scan only within the limits of
[ADR 0031](../adr/0031-device-discovery-runs-as-one-background-discovery-job.md). It never stops
or pauses a running controller and shares the sockets it may use with it (`SO_REUSEADDR`). It
reports one found device per identifying value, the serial number, else the address. It proposes
only values the device tells, never the keys that link entries (`grid_power_key`, `battery_id`;
AEOZdash sets `battery_id` when it adds a found device, the user enters `grid_power_key`). It runs
in a discovery job: it estimates its duration (`estimate_s`), returns within it and soon after
`run.cancelled` turns true (a cancel or the job limit of 1 h), reports a device that takes long to
find at once (`run.found`), and, cancelled, no device it identified only in part: its entry would
replace a complete one in the discovery report. A probe of a controller type (`MODBUS_PROBES`,
`HTTP_PROBES`) reads registers or a page that identify the device, not only measurements, is
tested with answers recorded read-only from the real device, and keeps only the fields it returns
(an allowlist): nothing else of an answer is stored or logged.
*Why:* users search while their installation runs; a search must not disturb a controller or a
device, must not need a password, and can be stopped. *Example:* `sma:speedwire` sends the Speedwire discovery
request twice to the multicast group, asks the answering devices over Speedwire without login,
and reads only the class, type, serial and battery ratings over Modbus TCP.

## Device page template

Copy the template to `docs/eos/adapter/control/<vendor><device>.md` and fill in every
placeholder. Keep the sections and their order, so users find the same information in the same
place on every device page; only a controller that reports leaves out "Control behaviour". The
picture is shown from the vendor's URL and never stored in the repository
([ADR 0018](../adr/0018-vendor-device-pictures-are-linked-and-cached-locally.md)).

```{literalinclude} ../../ai/skills/device-controller/device-page-template.md
:language: markdown
```
