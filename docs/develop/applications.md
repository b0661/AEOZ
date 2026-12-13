% SPDX-License-Identifier: Apache-2.0
(applications-page)=

# Run the AEOZ applications

AEOZ ships two pairs of applications (see ADR 0017):

<!-- pyml disable line-length -->
| Server | Dashboard | Started by | Server settings |
| ------ | --------- | ---------- | --------------- |
| AEOZ application (`aeoz.applications.aeoz.main`) | AEOZdash (`aeoz.applications.aeozdash.main`) | Docker image, Home Assistant add-on, `make run` | `server/aeoz`, `server/aeozdash` |
| EOS server (`aeoz.server.eos`) | EOSdash (`aeoz.server.eosdash`) | `make run-eosdash` and the commands below | `server` |
<!-- pyml enable line-length -->

Both pairs serve the same EOS REST API and read the same configuration file. The AEOZ
application starts AEOZdash, the EOS server starts EOSdash. The settings of the AEOZ applications
that are not server settings are in `applications/aeoz` and `applications/aeozdash`.

## AEOZ application and AEOZdash

```bash
uv run python -m aeoz.applications.aeoz.main
```

- API: [http://localhost:8603/docs](http://localhost:8603/docs)
- AEOZdash: [http://localhost:8604](http://localhost:8604)

The command line options `--host`, `--port`, `--startup_eosdash`, `--run_as_user` and `--reload`
set the settings in `server/aeoz`. AEOZdash takes its address from `server/aeozdash`, e.g. to make
both reachable from other machines:

```bash
AEOZ_SERVER__AEOZDASH__HOST=0.0.0.0 \
  uv run python -m aeoz.applications.aeoz.main --host 0.0.0.0
```

In a container use the environment variables `AEOZ_SERVER__AEOZ__HOST`, `AEOZ_SERVER__AEOZ__PORT`,
`AEOZ_SERVER__AEOZDASH__HOST`, `AEOZ_SERVER__AEOZDASH__PORT` and `AEOZ_SERVER__AEOZDASH_SESSKEY`.

AEOZdash alone, for an AEOZ application that is already running:

```bash
uv run python -m aeoz.applications.aeozdash.main \
  --eos-host localhost --eos-port 8603
```

## EOS server and EOSdash

```bash
uv run python -m aeoz.server.eos
```

The command line options set the settings in `server` (`server/host`, `server/port`,
`server/eosdash_host`, `server/eosdash_port`, ...). `make run-eosdash` starts EOSdash alone on
port 8504, so it can run next to AEOZdash.
