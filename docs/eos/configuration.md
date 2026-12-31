% SPDX-License-Identifier: Apache-2.0
(configuration-page)=

# Configuration Guide

The configuration controls all aspects of the `EOS`: optimization, prediction, measurement, and
energy management.

## Storing Configuration

The EOS stores configuration data in a `nested structure`.

Some `configuration keys` are read-only and cannot be altered. These keys are either set up by other
means, such as environment variables, or determined from other information.

Several endpoints of the EOS REST API allow for the management and retrieval of configuration
data.

:::{admonition} Note
:class: note
Configuration changes are kept in the memory of the AEOZ application, meaning all changes will be lost upon
restarting the AEOZ application unless the configuration is saved to the `EOS configuration file`.
This can be done manually or is done automatically by default.
:::

### Save Configuration File

Configure the `EOS` for `AUTOMATIC` (vs. `MANUAL`) configuration file update in case of
configuration changes.

Use endpoint `PUT /v1/config/file` to save the current configuration to the
`EOS configuration file`.

### Load Configuration File

Use endpoint `POST /v1/config/reset` to reset the configuration to the values in the
`EOS configuration file`.

### Back Up and Restore

AEOZdash downloads a shareable configuration from **Admin → Configuration**. Passwords and tokens,
and sensitive parts of URLs such as `ems.notify_url`, are masked. The file still includes locations,
addresses, user names and entity IDs, so review it before sharing.

The REST API also provides:

| Endpoint | Purpose |
|---|---|
| `GET /v1/config/export` | Download a shareable configuration with secrets masked |
| `GET /v1/config/export/secrets` | Download a full backup with readable secrets |
| `POST /v1/config/export/secrets` | Download a full backup encrypted with a password |
| `PUT /v1/config/restore` | Replace the configuration from a backup file |

Full backups are disabled by default. Set `AEOZ_CONFIG_EXPORT_SECRETS=true` in the AEOZ application
environment to enable them. The REST API does not authenticate callers, so anyone who can reach the
AEOZ application can download readable secrets while this setting is enabled. An encrypted export
does not protect the endpoint: the caller chooses its password.

Restore replaces the whole configuration. Values absent from the file return to their defaults and
devices absent from it are removed. Values supplied by environment variables remain in effect. A
masked secret keeps its current value when its destination address is unchanged; otherwise AEOZdash
reports that it must be entered again. An encrypted backup can be restored by entering its password.
The current configuration is kept as a backup where possible. If the save mode is `MANUAL`, save the
restored settings with `PUT /v1/config/file` to keep them after restart. **Merge settings from file**
remains available for adding only the settings present in a file.

## Configuration Sources and Priorities

The configuration sources and their priorities are as follows:

1. `Command Line Arguments`: Provided at startup of the REST server
2. `Settings`: Provided during runtime by the REST interface
3. `Environment Variables`: Defined at startup of the REST server and during runtime
4. `EOS Configuration File`: Read at startup of the REST server and on request
5. `Default Values`

Runtime settings are kept until they are reset by `POST /v1/config/reset`. All other sources are
re-evaluated on every configuration change, which keeps environment variable changes effective for
all configuration keys that were not set during runtime.

Setting a whole group, e.g. `PUT /v1/config/devices/home_appliances`, replaces it. Members that the
new value does not contain, e.g. devices, stay removed until the reset, even if the configuration
file or an environment variable still defines them. Once the configuration is saved, they are no
longer in the file either. EOS refuses to remove a thermal zone, presence zone or measurement
channel that a heat source, thermal zone or presence forecast needs.

As a group is replaced as a whole, a client that sends a group it read earlier also removes what
others added since. `GET /v1/config/{path}` answers an `ETag` header for the value. Send it back as
`If-Match` with `PUT /v1/config/{path}`: if the value was changed since, EOS answers
`412 Precondition Failed` and changes nothing. Read the value again and repeat the change. A tag
changes with every change of the value, also of a masked secret, and is valid only while EOS
runs. For example:

1. A client reads `GET /v1/config/devices/batteries` with `ETag: "1a2b…"`.
2. Another client adds a battery.
3. The first client sends `PUT /v1/config/devices/batteries` with `If-Match: "1a2b…"` and gets 412;
   the battery added by the other client stays.

AEOZdash adds and deletes devices and PV planes this way: it changes only the one entry in the
group as it is at that moment. A PV plane is deleted only if it is still the one shown at that
position. Their list, map and time window forms set the whole value only if it is still the one
shown; otherwise they change nothing and show the value as it is.

The tag of a value depends on its path, too: the same value at two paths has two tags.

### Runtime Config Updates

The `EOS` configuration can be updated at runtime.

Use the following endpoints to change the current runtime configuration:

- `PUT /v1/config`: Update the entire or parts of the configuration.

:::{admonition} Note
:class: note
The AEOZ application uses an update right away. By default (`general.config_save_mode` is
`AUTOMATIC`) it also saves the update to the `EOS configuration file` within
`general.config_save_interval_sec` (60 seconds). With `MANUAL`, the update is lost on a restart
unless you save it. See
[Save Configuration File](#save-configuration-file) above.
:::

### Environment Variables

All `configuration keys` can be set by environment variables prefixed with `AEOZ_` and separated by
`__` for nested structures. Environment variables are case insensitive.

The `EOS` recognizes the following special environment variables (case sensitive):

- `AEOZ_CONFIG_DIR`: The directory to search for an EOS configuration file.
- `AEOZ_DIR`: The directory used by the AEOZ application for data, which will also be searched for an EOS
             configuration file.
- `AEOZ_CONFIG_EXPORT_SECRETS`: `true` enables downloadable full backups with readable secrets.

### Secret files and Home Assistant options

At startup the AEOZ application reads UTF-8 files from `/run/secrets` or the directory
named by `AEOZ_SECRETS_DIR`. Name each file after a setting, for example
`AEOZ_ELECPRICE__TIBBER__ACCESS_TOKEN`. Restart after changing a file. The file
overrides an environment variable of the same name.

In the Home Assistant add-on, the `env` option takes precedence over secret files.

```yaml
env:
  - name: AEOZ_ELECPRICE__TIBBER__ACCESS_TOKEN
    value: "!secret tibber_token"
```

These settings are omitted from saved configurations. A previous value already
in the configuration file stays there until you clear it and save. Check the
startup log for warnings. Protect add-on backups because options can contain
readable credentials.

EOS keeps planning while Home Assistant backs up the add-on, but does not write to its database, so
that the copy of the database is not damaged. EOS keeps the changes in memory and the next automatic
save after the backup stores them. They are lost if the power fails or EOS crashes before that save.
The backup does not contain changes that were not saved before it.
EOS only skips new entries of the weather archive of the adaptive PV forecast, which it does not use
for the forecast.

If EOS restarts during the backup, it writes again and the database in the backup can be damaged. The
log of EOS then tells you to create a new backup.

If you back up the database of another installation while EOS runs, do the same: call
`POST /v1/admin/database/pause` before you copy the files and `POST /v1/admin/database/resume`
afterwards. If the second call answers `"resumed": false`, EOS wrote during the backup: repeat it.
Without the second call EOS writes again after one hour.

### EOS Configuration File

The `EOS` configuration file provides persistent storage for configuration data. It can be modified
directly or through the REST interface.

If you do not have a configuration file, it will be automatically created on the first startup of
the REST server in a system-dependent location.

To determine the location of the configuration file used by EOS, ask the REST server. The endpoint
`GET /v1/config` provides the `general.config_file_path` configuration key.

The `EOS` searches for the configuration file in the following order:

1. The directory specified by the `AEOZ_CONFIG_DIR` environment variable
2. The directory specified by the `AEOZ_DIR` environment variable
3. A platform-specific default directory for the `EOS`

   - Configuration directory:

     - Linux: `~/.config/AEOZ`
     - macOS: `~/Library/Application Support/AEOZ`
     - Windows: `C:\Users\<User>\AppData\Local\AEOZ`

   - Data directory:

     - Linux: `~/.local/share/AEOZ`
     - macOS: `~/Library/Application Support/AEOZ`
     - Windows: `C:\Users\<User>\AppData\Local\AEOZ`

4. The current working directory

The first configuration file available in these directories is loaded. If no configuration file is
found, a default configuration file is created, and the default settings are written to it. The
location of the created configuration file follows the same order in which EOS searches for
configuration files, and it depends on whether the relevant environment variables are set. If
`AEOZ_CONFIG_DIR` is an absolute path to a directory that does not exist, EOS creates it.

A configuration file of an older `EOS` version is migrated to the current version. The old file is
kept as a backup next to it (`EOS.config.<timestamp>`). If the migration fails, the file is left
as it is. A device stored under another key than its `device_id`, or a thermal zone under another
key than its `zone_id`, moves to the key of its id, and the log names it; Home Assistant config
paths with the old key follow. Two entries with the same id stop the migration.

If the configuration file cannot be loaded at the start, e.g. because of a JSON syntax error, an
invalid value or a failed migration, the AEOZ application logs an error that names the invalid
setting, without its value, and runs with the default configuration. It then does not save the
configuration automatically, so the defaults never replace the file. Fix the file and reload it with
`POST /v1/config/reset` or a restart of the AEOZ application. `PUT /v1/config/file` saves the
current configuration anyway; it keeps a copy of the file that could not be loaded as
`EOS.config.unreadable.<timestamp>`.

If the file can no longer be read or migrated while the AEOZ application is running with it, the AEOZ
application keeps the running configuration. `PUT /v1/config` and `POST /v1/config/reset` answer 400
until the file is corrected. Restoring a backup with `PUT /v1/config/revert` still works; the AEOZ
application then runs without the file, as if it could not be loaded at the start.

If you edit the configuration file while the AEOZ application runs, it keeps your edit: it does not
save the configuration automatically until the file is loaded, and logs a warning if a setting is
not saved because of that. `POST /v1/config/reset` or a restart of the AEOZ application loads the
file and drops the settings that are not saved. `PUT /v1/config` loads the file, too, but keeps all
settings changed through the REST interface or AEOZdash since the last start or reset: they replace
your edit of the same setting or group, e.g. of all batteries. To be sure that your edit is used,
call `POST /v1/config/reset` first. `PUT /v1/config/file` replaces the file by the current
configuration, and `PUT /v1/config/revert` uses the settings of the backup instead of your edit.

Use the following endpoints to interact with the configuration file:

- `PUT /v1/config/file`: Save the current configuration to the configuration file.
- `POST /v1/config/reset`: Reload the configuration file, all unsaved runtime configuration is
  reset. If the file holds an invalid value, the answer names it and nothing changes.

### Default Values

Some of the `configuration keys` have default values by definition. For most of the
`configuration keys` the default value is just `None`, which means no default value.

```{include} /_generated/config.md
:heading-offset: 1
:relative-docs: ..
:relative-images:
```

## AEOZdash Configuration

AEOZdash keeps the settings only it uses itself, in its own configuration (ADR 0022). These include the
[public API link](serverapi.md#public-api-link-in-aeozdash) and the
display settings of the Plan page (visibility, names, colors, chart types, line widths and dashes
of the chart columns and commands, device names, units, table open on load). They are not part of
the EOS configuration and not reachable through the REST API or environment variables.

- File: `AEOZdash.config.json` in the AEOZdash user data directory, `aeozdash/` in the data
  directory (`AEOZ_DATA_DIR`), `/data/aeozdash/` in the container and in Home Assistant. It holds
  only the settings that differ from the defaults; without the file the defaults apply.
- The Plan page menus change it; the changes apply at once.
- The Admin page shows it under **AEOZdash configuration › Settings**: download it, upload a file,
  edit it as text, or reset it to the defaults. An upload or edit that is not a valid AEOZdash
  configuration is refused with the reason.
- A file that is not valid is ignored with a warning: AEOZdash shows its defaults. Before a change
  replaces or removes it, it is moved to `AEOZdash.config.json.invalid`.

Where AEOZdash is served (`server/aeozdash`) stays in the EOS configuration: the AEOZ application
starts AEOZdash and redirects to it. The translations of the user are in the same directory, see
the translator guide.
