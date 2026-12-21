% SPDX-License-Identifier: Apache-2.0
(applications-page)=

# Run the AEOZ applications

AEOZ ships two applications (see ADR 0017):

<!-- pyml disable line-length -->
| Server | Dashboard | Started by | Server settings |
| ------ | --------- | ---------- | --------------- |
| AEOZ application (`aeoz.applications.aeoz.main`) | AEOZdash (`aeoz.applications.aeozdash.main`) | Docker image, Home Assistant add-on, `make run` | `server/aeoz`, `server/aeozdash` |
<!-- pyml enable line-length -->

The AEOZ application serves the EOS REST API and starts AEOZdash. The settings of the
applications that are not server settings are in `applications/aeoz` and `applications/aeozdash`.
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
