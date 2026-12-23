# AEOZdash has its own configuration

AEOZdash kept the display settings of its Plan page in the configuration of the AEOZ
application (`applications/aeozdash/plan`, before that `eosdash/plan`): visibility, display
names, colors, chart types, line widths and dashes of the chart columns and commands, device
names, units and whether the plan table is open on load. Every change went through the REST API
of the AEOZ application, which stored, validated, migrated and documented settings that the
energy management never reads. AEOZdash runs as an application of its own (ADR 0017) and reaches
the AEOZ application only through its client (ADR 0019); with the translations of the user
(ADR 0021) it already keeps user data in a directory of its own.

- **AEOZdash keeps the settings only it uses in its own configuration**: `AEOZdash.config.json`
  in the AEOZdash user data directory (`aeozdash/` in the data directory, `/data/aeozdash/` in
  the container and in Home Assistant, where `/data` persists). The model is `AEOZdashSettings`
  (`aeozdash/aeozdashsettings.py`) with a section per concern, the first one `plan`, and the AEOZ
  version that wrote the file. The file holds only values that differ from the defaults; without
  it the defaults apply. Unknown settings are refused, not ignored.
- **The AEOZ application holds only what the energy management needs and what it needs to start
  AEOZdash**: `server/aeozdash` (address, port, public URL) stays in its configuration, because
  the AEOZ application starts, supervises and redirects to AEOZdash. `applications/aeozdash` is
  removed.
- **AEOZdash reads and writes the file itself** (`aeozdash/aeozdashconfig.py`): changes are
  validated, written under a lock and atomically, and apply at once; a file changed by hand
  applies after at most a second. A file that is not valid is ignored with a warning, never an
  error page; before a change of AEOZdash replaces or removes it, it is moved aside.
- **The Admin page manages it** in the category "AEOZdash configuration", together with the
  translations of the user: path and content, download, upload, editing as text and a reset to
  the defaults. An upload or edit that is not a valid AEOZdash configuration is refused with the
  reason.
- **No environment variable overrides**: the file is the only source. The settings are changed
  in the browser, where an override would make a change not stick.

## Considered Options

- **Keep the settings in the configuration of the AEOZ application**: rejected. The AEOZ
  application would keep validating, migrating and documenting settings of another application,
  and every AEOZdash setting would widen its REST API.
- **Only a file for the Plan page settings** (`plan.json`): rejected. Every further setting of
  AEOZdash would need its own file and its own handling; one configuration with sections keeps
  them in one place, with one way to back up, move and edit them.
- **Copy the existing settings once through the client, remove them from the AEOZ
  configuration a release later**: rejected. It needs two releases and a transition state for
  display settings that are quickly set up again.
- **The AEOZ application writes the file during its configuration migration**: rejected. The
  AEOZ application would write the data of AEOZdash, and it would only work where both share the
  data directory.
- **Environment variable overrides** (`AEOZDASH_...`): rejected for now. Can be added when a
  setting needs one.
- **A section of the Config page**: rejected for now. The Config page is built around the
  configuration of the AEOZ application and its REST API; the Admin page edits the file as text.

## Consequences

- The settings `eosdash/plan` and `applications/aeozdash/plan` are dropped when the
  configuration file of the AEOZ application is migrated; a customized Plan page is set up
  again. Their environment variables are ignored with a warning.
- The Plan page takes its settings from the AEOZdash configuration, not from the snapshot of the
  AEOZ application (ADR 0020); a change of a setting needs no call of the AEOZ application.
- A new setting that only AEOZdash uses goes into a section of `AEOZdashSettings`, never into
  the configuration of the AEOZ application. A change of its persisted format needs a migration
  of the AEOZdash configuration; the version in the file allows one.
- The AEOZdash configuration is not part of the export and import of the configuration of the
  AEOZ application; the Admin page downloads and uploads it separately.
- Porting a parent EOSdash change that adds or uses `eosdash/...` settings puts them into the
  AEOZdash configuration; backporting maps them back to the parent's `eosdash/...` settings.
