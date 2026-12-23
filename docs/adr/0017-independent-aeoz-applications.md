# Independent AEOZ applications

The parent project Akkudoktor-EOS provides the EOS server and EOSdash. AEOZ wants to evolve these
applications independently, including changes to their architecture, functionality and appearance.
Maintaining parent-compatible copies alongside independent AEOZ applications would duplicate
application code and require every relevant parent-project change to be ported twice.

AEOZ therefore maintains its own applications in `aeoz.applications`: the **AEOZ application**
(`aeoz.applications.aeoz`) and **AEOZdash** (`aeoz.applications.aeozdash`). These applications are
the implementations used and developed in AEOZ. They are not required to retain the parent's
application structure or remain directly compatible with its implementation.

The domain concepts, settings and REST API keep the name **EOS**; only the applications are named
after AEOZ.

## Considered Options

- **Maintain parent-compatible applications alongside independent AEOZ applications**: rejected.
  This duplicates application code and requires relevant parent-project changes to be adapted in two
  places.
- **Continue developing the parent-compatible applications in place**: rejected. AEOZ-specific
  changes would make later ports harder to review and maintain.
- **Share the code between both applications and override only the differences**: rejected for now.
  The applications are large, and the seams for overriding are not there yet; independent
  implementations let AEOZ evolve without first refactoring the application architecture.

## Consequences

- A parent-project change to an application is assessed and adapted directly in the corresponding
  AEOZ application. Changes to the parent EOS server (`server/eos.py`, `server/rest/`) are
  considered for `aeoz.applications.aeoz`; changes to parent EOSdash (`server/eosdash.py`,
  `server/dash/`) are considered for `aeoz.applications.aeozdash`. These paths refer to the parent
  project, not implementations maintained in AEOZ.
- A parent-project change normally results in one AEOZ commit, even if it affects multiple AEOZ
  applications or shared modules. Splitting or folding commits is possible where necessary for a
  coherent port. The AEOZ implementation is adapted to the AEOZ architecture; the parent's
  application structure is not recreated.
- Shared functionality is maintained in the appropriate shared modules and ported only once. Both
  AEOZ applications use shared implementations where appropriate. Application-specific
  implementation modules must not become dependencies of the other application.
- The naming rule in `AGENTS.md` and the glossary distinguish the AEOZ application and AEOZdash from
  EOS and EOSdash.
- Settings of the AEOZ application live in the configuration section `applications/aeoz`. AEOZdash
  keeps the settings only it uses in its own configuration (ADR 0022, which replaced the former
  section `applications/aeozdash`). The server settings of both remain in `server/aeoz` and
  `server/aeozdash`: the AEOZ application starts AEOZdash.
- Both AEOZ applications need their own tests. Tests in AEOZ cover the AEOZ implementations;
  parent-project tests are used as references when adapting relevant functionality.
