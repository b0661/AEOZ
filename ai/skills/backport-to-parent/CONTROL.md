# Backport: Control adapter

Reference for backporting the Control adapter: the device controllers, the measurement mapping,
the control REST API and the Control tab. The steps are those of [SKILL.md](SKILL.md); this file
holds what is known about this feature. Recheck every path and commit against the pinned AEOZ
commit and the current `eosmain`: both move.

## Source on AEOZ main

The feature grew over several AEOZ pull requests, among them #14 (controllers, adapter, EOS REST
endpoints, EOSdash tab), the independent applications (AEOZ ADR 0017) and #56 (controller types,
device pictures, device pages, the STP-SE meter fallback). List the commits at the pin; widen the
paths to the configuration, UI hints, documentation and ADRs the commits touch:

```bash
git log --reverse --format='%h %s' <pin> -- src/aeoz/adapter/control.py \
  src/aeoz/adapter/controllers src/aeoz/applications/aeoz/api/control.py \
  src/aeoz/applications/aeoz/api/controlpicture.py src/aeoz/applications/aeozdash/control.py \
  src/aeoz/applications/aeozdash/pages/control.py \
  src/aeoz/server/rest/control.py src/aeoz/server/dash/control.py
```

The EOS-side files (`aeoz/server/rest/control.py`, `aeoz/server/dash/control.py`) froze in
November 2026 and were removed with the EOS server and EOSdash in December 2026; read them at the
pin. The AEOZ application and AEOZdash versions add the controller types, the device
pictures and documentation links, and the meter badge.

## Mapping

| AEOZ source | Parent target | Disposition |
|---|---|---|
| `adapter/controllers/controlabc.py`, `controldiagnostics.py`, `controlmodbus.py` | `adapter/controllers/` | port |
| `adapter/controllers/sma/`, `byd/`, their READMEs | `adapter/controllers/sma/`, `byd/` | port |
| diagnostics tools `*diagnostics.py` | same, run as `python -m akkudoktoreos.adapter.controllers...` | port |
| `adapter/control.py` | `adapter/control.py`, registered in `adapter/adapter.py` | adapt |
| `measurement/measurement.py`: `EmrRole`, `EMR_ROLES`, `emr_keys` (AEOZ 290abcd8) | `measurement/measurement.py` | adapt, a required dependency |
| `applications/aeoz/api/control.py` (behaviour), `server/rest/control.py` (structure) | `server/rest/control.py`, router included in `server/eos.py` | adapt |
| `applications/aeoz/api/controlpicture.py`, the `/v1/control/types` endpoints of `api/control.py` | `server/rest/controlpicture.py`, `server/rest/control.py` | decision D2 |
| `applications/aeozdash/pages/control.py` (behaviour), `server/dash/control.py` (structure) | `server/dash/control.py`, an entry in the tabs of `server/eosdash.py` | adapt |
| EOSdash configuration of controllers without JSON (AEOZ 361c8805): `uihints.py`, `mapcard.py`, `itemscard.py`, `components.py`, `carditems.py`, `configuration.py` (since ADR 0024 in `components/configcard/`, `components/configcard/forms.py` and `pages/`; the introspection and change flow of `configuration.py` since #118 step 3 in `components/configcard/details.py`, `change.py` and `card.py`) | same modules in `server/dash/` | adapt, required by the Control settings |
| `adapter/adapter.py`, `adapterabc.py` (AEOZ f73cf5b9) | same | adapt |
| `devices/devicesabc.py`, `core/emplan.py` (AEOZ 0d5a20a1) | same | adapt |
| `config/configmigrate.py`, `config/config.py` (AEOZ f73cf5b9, 290abcd8) | same | adapt; check each migration against the parent's settings history |
| measurement consumers changed with the mapping: `prediction/loadakkudoktor.py`, `pvforecastakkudoktorlocal.py`, `server/dash/wizard.py` (AEOZ 290abcd8) | same | adapt |
| AEOZdash `components.widgets.DeviceType` (`components.DeviceType` before ADR 0024), the `.aeozdash-device*` styles of `components/theme.py` | `server/dash/components.py`, the EOSdash assets | adapt with D2 |
| `UiHint.item_types_path` and its use in `mapcard` (AEOZ 8e0a9fef), on top of the configuration forms below | `server/dash/uihints.py`, `mapcard.py` | adapt with D2 |
| `scripts/generate_config_md.py`: tables of collections keyed by id (AEOZ 49bd25c4) | `scripts/generate_config_md.py` | decision D3 |
| `docs/eos/adapter/adaptercontrol.md`, `docs/develop/adaptcontrol.md` | `docs/akkudoktoreos/adapter/adaptercontrol.md`, `docs/develop/adaptcontrol.md` | adapt |
| device pages `docs/eos/adapter/control/*.md` | `docs/akkudoktoreos/adapter/control/*.md` | decision D3 |
| `docs/develop/devicecontroller.md`, `ai/skills/device-controller/` | same paths | decision D4 |
| ADRs 0012 (measurement mapping), 0013 (BYD Battery-Box), 0018 (device pictures) | the numbers after the parent's highest | adapt with their code |
| `tests/test_adaptcontrol*.py`, `test_aeozapicontrol.py` (`test_serverrestcontrol.py` before the removal), `test_eosdashcontrol.py` (removed, read it at the pin), test data `tests/testdata/bydbatterybox_*` | same names | adapt |
| tests of the supporting changes: `test_adapter.py`, `test_configmigrate.py`, `test_measurement.py`, `test_emplan.py`, `test_eosdashconfig.py` (`test_aeozdashaeozconfig.py` after the removal), others the commits touch | same names | adapt |
| `tests/test_aeozdashcontrol.py`, `test_aeozcontroltypes.py` | `test_eosdashcontrol.py`, `test_serverrestcontrol.py` | adapt; merge with the EOS-side tests |

The parent already has `adapter/adapterabc.py`, `core/pydantic.py`, `core/emplan.py`,
`devices/settings/`, `server/rest/error.py` (`EOSProblem`) and the EOSdash modules
`components`, `context` and `bokeh` that the EOS-side AEOZ files use (AEOZ's `components/plot.py`
is the parent's `bokeh.py`).

## Decisions for the user

Put these to the user with the task plan, each with a recommendation:

- **D1 `pymodbus`.** The SMA STP-SE and BYD controllers need it; the parent does not depend on it.
  Add it (and update `uv.lock`), or backport only the controllers without Modbus first.
- **D2 Device pictures.** The AEOZ application fetches the vendor's picture from the vendor's site
  once and serves it from a local cache (AEOZ ADR 0018). For the parent this adds outbound
  internet access from the EOS server, the `/v1/control/types` endpoints, and the picture and
  links in the Control tab.
- **D3 Device pages and generated settings tables.** The device pages include tables that only the
  AEOZ generator change produces; the parent's generator and its examples must pass the same
  checks (examples that form a valid instance, one-line descriptions).
- **D4 Device-controller skill and guideline.** The parent's `ai/` is its own; carrying the skill
  adds a skill there.
- **D5 Split.** One pull request or a stack, e.g. controllers and adapter with the measurement
  mapping, then the REST API, then the Control tab, then pictures and device pages.
- **D6 BYD Battery-Box monitor.** It only watches the battery, but writes the mailbox requests of
  its BMU (AEOZ ADR 0013): include it, or leave it for later.
- **D7 Diagnostics tools.** The command line tools that check a device before it is configured:
  include them with their controllers, or leave them out.

## Acceptance

1. The Control adapter is optional: without configured controllers nothing changes.
2. Controllers are created, reconciled, started and stopped from the configuration.
3. Controller readings reach the measurements under the configured keys, with their meaning and
   units.
4. The REST endpoints list the controllers and give their status, diagnostics and events; errors
   are the parent's problem responses.
5. The Control tab shows status, readings, diagnostic graphs and events, and shows an unavailable
   or misconfigured controller as such.
6. Device behaviour is the AEOZ behaviour at the pin, including the STP-SE fallback without an
   inverter meter and its "not yet verified" wording.
7. Existing adapters, measurements, tabs and endpoints still work.
8. The leak check passes.
