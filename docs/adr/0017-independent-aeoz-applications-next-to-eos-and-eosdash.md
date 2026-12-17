# Independent AEOZ applications next to EOS and EOSdash

The EOS server (`aeoz.server.eos`) and EOSdash (`aeoz.server.eosdash`, `aeoz.server.dash`) keep the
code structure of the parent project Akkudoktor-EOS, so that ports and branch syncs apply with
little rework. AEOZ also wants to change these applications in ways the parent project does not
follow, such as a new dashboard theme. Doing that inside `aeoz.server` would make every later port
touching those files a conflict.

AEOZ therefore adds two **independent applications** in `aeoz.applications`: the **AEOZ
application** (`aeoz.applications.aeoz`) and **AEOZdash** (`aeoz.applications.aeozdash`). They
started as copies of EOS and EOSdash and evolve on their own. `Dockerfile` and `make run` start
the AEOZ application, which starts AEOZdash. EOSdash remains available (`make run-eosdash`, port
8504) and is not themed or otherwise diverged from the parent project.

The domain concepts, settings and REST API keep the name **EOS**; only the two applications are
named after AEOZ.

## Considered Options

- **Change `aeoz.server` in place**: rejected. Parent-project ports would conflict with every
  AEOZ-only change to those files.
- **Share the code between both applications and override only the differences**: rejected for
  now. The copies are large, and the seams for overriding are not there yet; copies let AEOZ
  diverge without first refactoring code the parent project still owns.

## Consequences

- A parent-project change to `aeoz.server.eos` or `aeoz.server.dash` is ported there first and
  then, where it applies, carried over to the matching AEOZ application by hand. Where AEOZ has
  its own application for a parent application (today the AEOZ application for EOS and AEOZdash
  for EOSdash), a port or branch sync makes that two commits, parent-compatible side first, so
  each side can be reviewed and reverted on its own. A parent change stays one commit when no AEOZ
  application takes it over, when it touches only shared code, or when a shared change forces the
  AEOZ application to change with it.
- The naming rule in `AGENTS.md` and the glossary distinguish the AEOZ application and AEOZdash
  from EOS and EOSdash.
- The settings of the AEOZ applications that are not server settings live in their own
  configuration section, `applications/aeoz` and `applications/aeozdash`; their server settings
  stay in `server/aeoz` and `server/aeozdash`. On configuration migration the plan page settings
  of EOSdash (`eosdash/plan`) are copied once to `applications/aeozdash/plan`; EOSdash keeps
  them.
- Both AEOZ applications need their own tests; the EOS and EOSdash tests keep covering
  `aeoz.server`.
