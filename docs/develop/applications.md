% SPDX-License-Identifier: Apache-2.0
(applications-page)=

# Run the AEOZ applications

AEOZ ships two applications (see ADR 0017):

<!-- pyml disable line-length -->
| Server | Dashboard | Started by | Server settings |
| ------ | --------- | ---------- | --------------- |
| AEOZ application (`aeoz.applications.aeoz.main`) | AEOZdash (`aeoz.applications.aeozdash.main`) | Docker image, Home Assistant add-on, `make run` | `server/aeoz`, `server/aeozdash` |
<!-- pyml enable line-length -->

The AEOZ application serves the EOS REST API and starts AEOZdash. The settings of the AEOZ
application that are not server settings are in `applications/aeoz`. AEOZdash keeps the settings
only it uses itself, in the AEOZdash configuration (`AEOZdash.config.json` in its user data
directory, ADR 0022); its server settings stay in `server/aeozdash`, which the AEOZ application
needs to start it.
The EOS server and EOSdash of the parent project Akkudoktor-EOS are not part of AEOZ.

## AEOZ application and AEOZdash

```bash
uv run python -m aeoz.applications.aeoz.main
```

- API: [http://localhost:8603/docs](http://localhost:8603/docs)
- AEOZdash: [http://localhost:8604](http://localhost:8604)

The command line options `--host`, `--port`, `--startup_aeozdash`, `--run_as_user` and `--reload`
set the settings in `server/aeoz`. AEOZdash takes its address from `server/aeozdash`, e.g. to make
both reachable from other machines:

```bash
AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0 \
  uv run python -m aeoz.applications.aeoz.main --host 0.0.0.0
```

In a container use the environment variables `AEOZ_SERVER__AEOZ__HOST`, `AEOZ_SERVER__AEOZ__PORT`,
`AEOZ_SERVER__AEOZDASH__HOST`, `AEOZ_SERVER__AEOZDASH__PORT` and `AEOZ_SERVER__AEOZDASH_SESSKEY`.
`AEOZ_SERVER__AEOZDASH_SESSKEY` is not a setting: AEOZdash reads it directly as the key that signs
its sessions. Set it to a random secret, e.g. the output of `openssl rand -hex 32`.

AEOZdash alone, for an AEOZ application that is already running:

```bash
uv run python -m aeoz.applications.aeozdash.main \
  --aeoz-host localhost --aeoz-port 8603
```

### Display language

AEOZdash shows its pages in English or German. Each visitor picks the language with the selector
next to the color mode in the header; AEOZdash remembers the choice in a cookie of that browser
for a year. Without a choice it takes the first language of the browser settings that it ships,
otherwise English. The choice is per browser, not a setting of the AEOZ application, so several
visitors may use different languages at the same time.

Only AEOZdash's own texts are translated. Configuration names, the descriptions of the settings,
error messages of the AEOZ application, log output and the documentation stay English. Numbers
and dates keep their format. To improve a translation or add a language, see
{ref}`develop-translation-page`.
