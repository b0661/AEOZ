# Own default ports 8603 and 8604

AEOZ and its parent project Akkudoktor-EOS both used 8503 for the EOS server (REST API)
and 8504 for EOSdash. Two instances on one host, for example to compare their optimizations or to
migrate step by step, could not both start with their defaults, and a client or an integration
configured for one silently talked to the other. AEOZ therefore uses its own defaults:
**8603** for the EOS server (`server/port`, `AEOZ_SERVER__PORT`) and **8604** for EOSdash
(`server/eosdash_port`, `AEOZ_SERVER__EOSDASH_PORT`). Derived ports move with them: the alternative
host ports in the examples are 8605 and 8606 instead of 8505 and 8506.

The new numbers appear everywhere the old ones did: the configuration defaults and their
descriptions, the server and EOSdash fallbacks, `Dockerfile`, `docker-compose.yaml`, `Makefile`,
`.env`, `.devcontainer/devcontainer.json`, `ai/compose.yaml`, the Home Assistant add-on
(`config.yaml`, `ingress_port`), the documentation, the generated files (`docs/_generated/`,
`openapi.json`) and the tests and test data.

## Considered Options

- **Keep 8503 and 8504**: rejected. Parallel operation needs a manual port change on one side,
  and nothing tells an EOS client which of the two it reached.
- **Keep the defaults and document a port change for parallel operation**: rejected. It shifts
  the work to every user who runs both, and the examples would still collide.
- **Other numbers (e.g. 8513/8514)**: rejected. 8603/8604 keep the last two digits, so the
  relation to the parent project's ports stays obvious.

## Consequences

- **Porting from the parent project**: code, documentation, examples and tests of a
  parent-project pull request that name 8503, 8504, 8505 or 8506 are rewritten to 8603, 8604,
  8605 or 8606. Parent-project numbers that are not ports (energy values, ids) stay.
- An existing installation whose configuration file sets `server/port` or `server/eosdash_port`
  explicitly keeps its ports; there is no configuration migration. Only installations that rely
  on the defaults move, and their clients (Home Assistant, Node-RED, scripts, reverse proxies)
  must follow. The change is listed as breaking in its pull request.
- The Home Assistant add-on publishes 8603 and serves its ingress on 8604, so the add-ons of both
  projects can run on one Home Assistant host.

Note: since the EOS server and EOSdash were removed (ADR 0017), 8603 is the port of the AEOZ
application (`server/aeoz/port`) and 8604 that of AEOZdash (`server/aeozdash/port`).
