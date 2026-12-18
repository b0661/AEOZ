---
name: device-controller
description: Use when adding or changing a device controller of the Control adapter: its settings, control thread, shared data keys, diagnostics tool, device page or AEOZdash view.
---

# Device Controller

Terms as in `GLOSSARY.md`: **device controller**, **controller type**, **shared data key**,
**grid connection point meter**. The guideline for human developers,
`docs/develop/devicecontroller.md`, explains the same rules with reasons and examples. Change
the two together: the hard rules carry the same ids `DC<n>` in both, and `tests/test_ai.py`
fails when the sets of ids differ.

## Steps for a new controller type

Each step is done when its result exists and the hard rules it touches hold.

1. **Files**, named by the filename rules (`pyproject.toml`, `filename-conventions` skill):
   - `src/aeoz/adapter/controllers/<vendor>/<vendor><device>.py`: settings, thread, controller.
   - `src/aeoz/adapter/controllers/<vendor>/<vendor><device>diagnostics.py`: command line tool
     that talks to the device without EOS (`python -m ...`), e.g. to check the connection and
     the register values before the controller is configured.
   - `src/aeoz/adapter/controllers/<vendor>/README.md`: developer notes only: files, protocol
     sources, how the protocol was verified. It links to the device page for everything a user
     needs.
   - `tests/test_adaptcontrol<vendor><device>.py`, plus `...diagnostics.py` tests.
   - Shared protocol code of one vendor (e.g. `smaspeedwire.py`) sits next to the controllers.
2. **Settings**: a subclass of `ControllerBaseSettings` with
   `controller_type: Literal["<vendor>:<device>"]` and no default. Every field has a
   `description` and `examples` in `json_schema_extra`: they are the Config tab help and the
   generated configuration reference. Fields that may change without a restart go into
   `_LIVE_FIELDS` of the controller.
3. **Thread**: a reporting controller derives from `MonitorThreadBase`, a controlling one from
   `ControllerThreadBase[<Command>]` with its own `ControlCommand` subclass. Modbus TCP devices
   use `ModbusTcpMonitorThreadBase` or `ModbusTcpControllerThreadBase`
   (`controllers/controlmodbus.py`). Device I/O runs
   only in the thread. Honour the hook contract in the class docstrings: `_connect()` and
   `_read_status()` raise on failure, `_disconnect()` is idempotent and never raises.
   `_read_status()` returns the readings that are published as shared data keys.
4. **Controller**: a subclass of `ControllerBase` declaring
   `Settings: ClassVar[type[<Settings>]]`, `DEVICE_DESCRIPTION`, `PROVIDED_DATA_KEYS`,
   `DIAGNOSTIC_SERIES` and, if the automatic graphs do not fit, `DIAGNOSTIC_GRAPHS`.
   `DEVICE_DESCRIPTION` names the vendor, the product, the vendor's product page and picture
   URL (a PNG, JPEG, GIF or WebP on the vendor's site, ADR 0018) and the device page; AEOZdash
   shows it through the AEOZ application API (`/v1/control/types`). `_create_control_thread()` builds the
   thread with `self._thread_kwargs()`. A controlling controller overrides
   `_emplan_to_commands()` when the plan needs more than the base mapping.
5. **Registration**: add the settings class to the `ControllerSettings` union in
   `src/aeoz/adapter/control.py`.
6. **Tests**: a fake device (fake Modbus client, recorded packets), no hardware and no network.
   Real captures go in as fixtures (`tests/testdata/`). Cover decoding, every command or mode,
   the safe state, missing and stale inputs, reconnect, and each fallback of DC2 and DC3. Follow
   the `testing` skill.
7. **Device page** `docs/eos/adapter/control/<vendor><device>.md`, named after the controller
   module, from [device-page-template.md](device-page-template.md). Add it to the table and the
   toctree in `docs/eos/adapter/adaptercontrol.md`.
8. **Generated docs and changelog**: run `make gen-docs` (configuration reference, OpenAPI) and
   add the controller type to `CHANGELOG.md`.

The work is done when every step has its result and every hard rule below holds for the new
type. List the rules in the PR body with how each is met, or why it does not apply.

## Changing an existing controller

Apply the hard rules to what the change touches. Keep the device page in step: settings,
shared data keys, modes, fallbacks, and the "Prepare the device" section.

## Hard rules

- **DC1 Safe state.** A controlling thread implements `_enter_safe_state()` so the device runs
  safely without EOS: it regulates itself, or the battery is held at 0 W. The base class enters
  it when no command is valid and on shutdown. The controller enters it, too, when an input the
  active command needs is missing.
- **DC2 Values of other devices.** A value from another device comes from a shared data key
  named in a setting (e.g. `grid_power_key`), with a maximum age. A missing or stale value
  leads to a documented fallback (the safe state or 0 W). The change into and out of the
  fallback is logged once, not every cycle.
- **DC3 Device requirements.** What the device must have or be set to (a grid connection point
  meter, a parameter mode) is stated on the device page under "Prepare the device", and checked
  on connect where the device reports it. Missing: a documented fallback, reported in the log
  and the status. The controller leaves the device's setup parameters as the installer set them.
- **DC4 Persistent parameters.** A parameter the device stores persistently is written only
  when its value changes, rate limited, and released to its neutral value when the controller
  leaves the mode that needs it, in the safe state and on shutdown. The device page names the
  device's own fallback for a vanished controller.
- **DC5 Report-only controllers.** A controller that only reports readings writes only the
  requests its protocol needs to read, through one guarded method (ADR 0013).
- **DC6 Battery and inverter limits.** Battery and grid set points stay within the limits
  resolved like for the optimization (`resolve_battery_parameters`, the inverter device of the
  battery), evaluated for every command. Unresolvable: the last usable limits, without any the
  battery is held at 0 W and an error is logged.
- **DC7 Readings, units and signs.** Readings leave the controller only as shared data keys;
  the Control adapter maps them to measurements (ADR 0012). A key ends with its unit (`_w`,
  `_kwh`, `_percent`, `_c`, `_factor`, ...), and its sign convention is stated on the device
  page.
- **DC8 User interface.** Views of a controller go into AEOZdash and the AEOZ application API
  (`aeoz.applications`, ADR 0017); EOSdash and the EOS REST API stay as they are.
