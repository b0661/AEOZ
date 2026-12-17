---
name: parent-project-port
description: Use when porting a pull request from the parent project (Akkudoktor-EOS) onto AEOZ main, syncing a parent branch commit by commit, or following up on changes to an already ported one.
---

# Parent-project port

Terms as defined in `GLOSSARY.md`:

- **Parent project:** Akkudoktor-EOS (`Akkudoktor-EOS/EOS`), Git remote `eos`.
- **Upstream:** AEOZ (`b0661/AEOZ`), Git remote `origin`.
- **Port:** a behaviour-preserving rework of a parent-project change onto AEOZ.
- **AEOZ / aeoz / EOS:** the project, the Python package, the generic application name.

A port keeps the behaviour of the parent-project pull request and reworks its code to fit AEOZ's architecture and rules.

It is a rework, not a merge. Every file of the pull request is read and placed by hand. A cherry-pick or merge of the parent branch only provides a starting diff.

AEOZ renamed the parent project's package, paths, environment variables and defaults; the [AEOZ layout](#aeoz-layout) maps them.

A **branch sync** ports the commits of a parent branch since an earlier port commit by commit. Read [BRANCH-SYNC.md](BRANCH-SYNC.md) before writing its task plan; the steps below apply per commit.

## Application structure and porting strategy

AEOZ maintains the parent-compatible applications alongside independent AEOZ applications.

The parent-compatible applications remain in the same locations and retain the same structural organization as in the parent project. They are maintained to follow changes from Akkudoktor-EOS. They are not independent AEOZ development targets.

The independent AEOZ applications are located inside the Python package:

| Purpose | Location | Role |
|---|---|---|
| Parent EOS | `server/eos.py`, `server/rest/` | Follow parent-project changes; preserve parent layout |
| Parent EOSdash | `server/eosdash.py`, `server/dash/` | Follow parent-project changes; preserve parent layout |
| Independent AEOZ | `applications/aeoz/` | Active AEOZ development |
| Independent AEOZdash | `applications/aeozdash/` | Active AEOZ development |

The AEOZ application directories are under `src/aeoz/applications/`.

### Parent-compatible applications

Keep the parent-compatible applications in their original locations:

- EOS: `server/eos.py` and `server/rest/`.
- EOSdash: `server/eosdash.py` and `server/dash/`.

Do not move these applications into `applications/`, rename their directories to `eos` or `eosdash`, or otherwise reorganize them merely to make the layout more symmetrical.

When porting a parent-project change, preserve the corresponding parent-compatible implementation and its location as closely as possible. Apply only the changes necessary for AEOZ-specific package names, paths, configuration, environment variables and established AEOZ architecture rules.

The purpose of these implementations is to keep AEOZ synchronized with the parent project and provide a reference for evaluating parent changes. Do not introduce independent features or redesign these implementations unless required to accommodate a parent change or an explicit AEOZ requirement.

### Independent AEOZ applications

Only the independent AEOZ applications are active application-development targets:

- `applications/aeoz/`
- `applications/aeozdash/`

They may differ from the parent applications in architecture, implementation, branding, configuration, interfaces and behaviour.

Do not force them to mirror the parent structure. Adapt functionality to their own architecture and design.

A parent-project change must be evaluated for relevance to the corresponding independent application:

- Parent EOS changes are evaluated for `applications/aeoz/`.
- Parent EOSdash changes are evaluated for `applications/aeozdash/`.

Port relevant functionality while respecting the independent application's architecture. The implementation need not be structurally identical to the parent implementation.

Record the assessment and the reason for any exclusion in the task plan. Do not silently omit a relevant change. Ask the user to decide unresolved or consequential exclusions.

### Shared code and application independence

Do not classify code as shared merely because it is located below `server/`.

The parent application paths are:

- `server/eos.py` and `server/rest/` for EOS.
- `server/eosdash.py` and `server/dash/` for EOSdash.

For porting purposes, changes in these paths are initially treated as changes to their respective parent-compatible applications. Preserve the parent layout when porting them.

However, identify genuinely shared responsibilities where appropriate:

- Generic server infrastructure, such as reusable lifecycle, middleware and server utilities, remains in shared server modules.
- Shared domain logic, device implementations, controllers and reusable services remain in their existing shared package locations.
- A genuinely reusable component extracted from an application may be moved to a shared module when its responsibilities and interfaces justify doing so.

Do not duplicate shared domain or service logic inside the independent AEOZ applications.

The independent AEOZ applications must not depend on application-specific implementation modules from the parent-compatible applications. Reuse shared components through shared modules instead.

## Documentation strategy

The `docs/` directory is AEOZ's documentation. It is the canonical documentation for the AEOZ project and its applications.

Unlike the parent-compatible application code, documentation is not maintained as a synchronized copy of the parent project.

- Keep the existing AEOZ documentation structure and evolve it as the project develops.
- Do not retain, reproduce or recreate the parent project's documentation tree merely to preserve compatibility with the parent.
- Do not mechanically port parent documentation files or maintain parallel parent and AEOZ versions.
- When a parent-project change affects functionality, architecture, configuration, interfaces or user workflows, assess whether the corresponding AEOZ documentation needs an update.
- Write or adapt documentation to explain the AEOZ implementation, terminology, configuration and intended behaviour.
- Do not copy parent-specific assumptions, paths, names, configuration examples or instructions into AEOZ documentation.
- Preserve parent-project attribution and references where relevant, but keep the documentation focused on AEOZ.

Documentation changes in a parent pull request are therefore input for an AEOZ documentation assessment, not files to port automatically.

A documentation file from the parent project may be consulted as a technical reference. Its content should be independently assessed and rewritten or adapted only when it adds value to AEOZ documentation.

The AEOZ documentation should describe the project and its own architecture. It should not be constrained by the parent project's documentation organization.

## Steps

1. **Fetch and pin.** `git fetch eos pull/<n>/head:refs/remotes/eos/pr/<n>`. Note the full head SHA (the **pinned commit**), the base (`git merge-base eos/main eos/pr/<n>`) and the linked parent-project issue. Done when all three are in the task plan.

2. **Branch.** Bring `develop` up to `main`, then cut a topic branch from it: `feat/<topic>` (or `fix/`, ...). The pre-push hook (`scripts/cz_check_branch.py`) only accepts `(feat|fix|chore|docs|refactor|test)/...`, so the port is never pushed as `develop`. The task plan lives in `.scratch/<branch>/plan.md`.

3. **Measure the drift.** List what `main` changed since the base in the files the pull request touches: `git diff --name-status -M30 <base> main -- <paths>` and `git log --oneline <base>..main -- <paths>`. Done when every file of the pull request has a current home: an unchanged path, a renamed path, a split (see [GENETIC layout](#genetic-layout) and [Application layout](#application-layout)), or a documentation assessment.

4. **Map and deviate.** Write the file mapping table into the task plan, then go through the [deviation checklist](#deviation-checklist) and list every place where the pull request breaks a rule of this repository, with the change that fixes it.

   Done when each changed hunk of the pull request is covered by a mapping row and each checklist item is marked "applies" (with the change) or "n/a". Parent documentation changes must be recorded as assessed, adapted into AEOZ documentation, or intentionally not retained.

5. **Grill.** Put to the user every clash with an ADR in `docs/adr/`, every behaviour the rules force to change, and anything the mapping leaves open. This includes decisions about whether application-specific behaviour belongs in the independent AEOZ applications, whether it should be adapted, or whether it is intentionally parent-only. Record the decisions in the task plan. The default answer is "same behaviour as the pull request, changed only where a rule forces it".

6. **Port.** Implement following the task plan. Port the pull request's tests too, renamed to the module they test; keep its end-to-end scenarios as acceptance tests. Regenerate generated files (`make gen-docs`: `docs/_generated/`, `openapi.json`) instead of copying them.

   - **Preserve the parent application layout.** Port parent EOS changes to `server/eos.py` and `server/rest/`, and parent EOSdash changes to `server/eosdash.py` and `server/dash/`. Keep these paths and their organization aligned with the parent project. Do not create duplicate parent-compatible applications under `applications/`.
   - **Adapt relevant changes for AEOZ.** After porting the parent-compatible change, assess its relevance to `applications/aeoz/` or `applications/aeozdash/`. Adapt relevant functionality to the independent application's architecture, in a commit of its own after the parent-compatible side, with the same `Ported-from:` line and author; the cases that stay one commit are in [BRANCH-SYNC.md](BRANCH-SYNC.md#two-applications) (ADR 0017). Do not blindly copy parent implementation files or force structural parity.
   - **Handle shared changes once.** Port generic domain, device, controller, service and server-infrastructure changes to their shared locations. Both the parent-compatible and independent applications should use the shared implementation where appropriate; do not duplicate shared logic inside application directories.
   - **Keep applications independent.** Do not make `applications/aeoz/` depend on application-specific modules in `server/eos.py` or `server/rest/`, or `applications/aeozdash/` depend on application-specific modules in `server/eosdash.py` or `server/dash/`. Extract genuinely reusable functionality into shared modules when needed.
   - **Assess documentation separately.** Do not port parent documentation files as part of the code port. Determine whether the change requires an update to AEOZ documentation and write that update in the existing `docs/` structure. Do not introduce a parallel copy of the parent's documentation.
   - **Map each parent test file by the module it tests**, never by its file name: an AEOZ test file of the same name can test another module (`test_terminalvalue.py` tests GENETIC here, OHMRAKEL42 in the parent project). Done when every parent test file of the change has a row: ported to `<file>`, already covered by `<file>`, or excluded with the user's decision.
   - **Test both application paths where relevant.** Test the parent-compatible implementation for the parent change. Where the functionality or contract is relevant to the independent AEOZ application, add or adapt tests for that implementation too. Do not assume that parent-compatible tests cover the independent AEOZ implementation. Run one test against both: parametrize over the module name and load it with `importlib.import_module("aeoz.server.eos" | "aeoz.applications.aeoz.main")` (two conditional imports of the same name fail mypy's `no-redef`), or subclass the test class with another `application` attribute. Settings of the AEOZ applications live in their own sections (`applications/aeozdash/...`, ADR 0017), not in `eosdash/...`.
   - **Keep the diff to the port.** Apply the parent's hunks to the AEOZ version of a file. When `ruff format` or a hook rewrites hunks the port does not touch, rebuild the file from `HEAD` plus only the ported hunks; reformatting stays out of a port commit.
   - **Run the parent's tests against the port**, imports adapted, also those the mapping excludes. They are parent-project code: read each one before running it, as any ported code, and run them in an environment without credentials and without network; without one, ask the user before running them. A failure points at a missed hunk or a real bug; port the hunk, or file the bug as its own issue after asking the user.
   - **An exclusion found while porting goes back to the user** before its commit, like the ones grilled in step 5. Code that GENETIC and GENETIC0 also run (`core/`, adapters, controllers) is no reason to exclude: port the change when they behave as before, and show that they do.

7. **Prove nothing else changed.** Goldens and replay files under `tests/testdata/` keep every value while the new feature is off (ADR 0008). Goldens that echo the request or the settings gain the new keys (a `null` request field, a penalty default): show with a comparison that tolerates only those keys that nothing else changed, then insert exactly those keys with a script. Run the GENETIC goldens with `--finalize`.

   A parent change that changes results on purpose regenerates the affected goldens only after the user decided so (in step 5 or when the change shows up), in the commit of that change, whose message names each changed golden and why: every file `git show --stat <commit> -- tests/testdata` lists, replay files included. A recorded *input* (a recorded provider answer, a request) changed or derived by hand needs its own confirmation by the user. A change of results that no golden reaches is named in the pull request body.

8. **Commit** as in [Credit and trailers](#credit-and-trailers), each commit after `tests/test_aeozlayout.py` and `tests/test_architecture.py` passed (about 15 s together; a full run finds a parent-project name or a forbidden import only at the end), then run the self-review: its spec is the parent-project issue plus the task plan.

9. **Hand over.** Push to `origin` only on the user's go-ahead; the user opens the pull request against AEOZ `main`. Pushing to the AEOZ repository and offering the port back to the parent project are the user's decisions.

## Follow-up ports

When the parent pull request changes after the port, diff the new head against the pinned commit (`git diff <pinned commit> eos/pr/<n>`) and port that diff as a new change with its own task plan and its own `Ported-from:` trailer naming the new head.

Never re-port the whole pull request. Repeat the application assessment for every follow-up change: update the parent-compatible implementation in its original location, then evaluate and adapt the change for the independent implementation. Port shared functionality only once.

For documentation changes in a follow-up, repeat the documentation assessment. Update AEOZ documentation only when the parent change affects AEOZ functionality, architecture, configuration, interfaces or workflows. Never synchronize the parent documentation tree.

## Deviation checklist

- **AEOZ layout:** package, environment variables, default directories and project references follow the [AEOZ layout](#aeoz-layout) table. Every `EOS_` name becomes `AEOZ_`, also Node-RED flow variables, test constants and test environment variables (`EOS_BASE_URL` → `AEOZ_BASE_URL`); a renamed variable a user sets is a **Breaking:** line in the pull request body. The layout test `tests/test_aeozlayout.py` fails on the parent project's names; grep the ported diff for `akkudoktor|EOS_` as well and check each hit the test cannot know, such as prose.

- **Application layout and independence:** preserve the parent-compatible application paths and organization. Keep independent AEOZ application code under `applications/aeoz/` and `applications/aeozdash/`. Check whether relevant functionality needs adapting for those implementations. Do not create duplicate parent-compatible application directories, duplicate shared logic into applications, or introduce cross-application imports.

- **Documentation:** keep `docs/` as AEOZ's canonical documentation. Do not retain or synchronize parent documentation. Assess parent documentation changes for relevant technical information and adapt only what AEOZ documentation needs. Keep the existing AEOZ documentation organization unless there is an explicit reason to evolve it.

- **Optimizer layout:** code lands in `optimization/<name>/` with `<name><role>.py` names (ADR 0010, `optimizer-architecture` skill). A new module of the pull request gets the `<name>` prefix (`reserve.py` → `geneticreserve.py`).

- **Who reads what:** configuration, predictions and measurements are read only in parameter preparation; whatever the algorithm, simulation or conversion needs travels in the optimization parameters (ADR 0003). The parameters module is the contract and imports no `aeoz.devices`: a parent helper that needs device types (operation modes, device output names) goes into `prepare/`, even when the parent put it next to the parameters.

- **No shared code across optimizers, no `to_<optimizer>_*()` in settings:** settings stay optimizer-free; conversion into the optimizer's parameters happens in its preparation (ADR 0004). Shared request types (`TimeWindowSequence`, ...) are translated into the optimizer's own dataclasses.

- **Always valid:** a `raise`, `assert` or `None` return in preparation or the run becomes a fallback value reported with `report_preparation_issue()`, so it shows in the parameter preparation log (`energy-domain` skill). This also holds where the parent project stops planning on purpose (colliding device ids: the device is left out). The API request validator may still reject invalid client input.

- **Error responses:** `cause=exc` only on 5xx answers (`rest-api` skill); the parent project passes it on client errors (400) too. Remove it there in both applications.

- **Parameters are dataclasses:** Pydantic stays in the request (`<Name><Thing>Request`); the parameters are dataclasses (ADR 0009).

- **Date-times:** through `datetimeutil`, zone per the `timezones` skill.

- **Ports:** the parent project's 8503 (EOS), 8504 (EOSdash) and the example host ports 8505/8506 become 8603, 8604, 8605 and 8606, in code, docs, examples and tests (ADR 0016). Grep the ported diff for `850[3-6]` and check each hit; numbers that are not ports stay.

- **Architecture test:** `tests/test_architecture.py` passes without new baseline entries (ADR 0007).

- **Every other project rule:** follow `AGENTS.md` and the skills under `ai/skills/`.

## AEOZ layout

Git follows the renamed paths (`git diff --name-status -M30 <base> main`). Map everything else by meaning, never by a blind search-and-replace. The layout test `tests/test_aeozlayout.py` enforces every row but the issue references: a changed row changes the test in the same commit.

| Parent project | AEOZ |
|---|---|
| package `src/akkudoktoreos/`, imports `akkudoktoreos.<module>` | `src/aeoz/`, `aeoz.<module>` |
| `python -m akkudoktoreos.server.eos` (also Makefile, Dockerfile, docs) | `python -m aeoz.server.eos` |
| environment prefix `EOS_` (`EOS_SERVER__PORT`, `EOS_DIR`, `EOS_DATA_DIR`, `EOS_CONFIG_DIR`, `EOS_BUILD_VERSION`, ...) | `AEOZ_` |
| `ConfigEOS.EOS_DIR` / `EOS_DATA_DIR` / `EOS_CONFIG_DIR` | `ConfigEOS.APP_ENV_DIR` / `APP_ENV_DATA_DIR` / `APP_ENV_CONFIG_DIR` |
| default directories from `APP_NAME` `net.akkudoktor.eos` and `APP_AUTHOR` | `APP_PACKAGE` `AEOZ`, no author |
| distribution `akkudoktor-eos` | `AEOZ` |
| Docker image `akkudoktor/eos`, container `akkudoktoreos` | `b0661/aeoz`, `aeoz` |
| `akkudoktor-eos.readthedocs.io` | `aeoz.readthedocs.io` |
| User-Agent `Akkudoktor-EOS/<client>` | `AEOZ/<client>` |
| `#<n>` (parent issue or pull request) | `Akkudoktor-EOS/EOS#<n>` |

The deviation checklist maps the ports.

Keep as is:

- **EOS** as the generic application name: class names (`ConfigEOS`, `EOSProblem`), settings, API paths, `server/eos.py`, `server/eosdash.py`, `config_eos`, `EOS.config.json`.
- **Akkudoktor-EOS** where the text means the parent project: attribution, licence, `Ported-from:` and `Refs:` trailers.

## Application layout

The parent-compatible applications stay in their original locations. This is intentional: their structure should remain aligned with the parent project so that changes can be followed and ported with minimal structural drift.

| Parent project | AEOZ parent-compatible location | Independent AEOZ location |
|---|---|---|
| `server/eos.py` | `server/eos.py` | `applications/aeoz/` |
| `server/rest/<module>.py` | `server/rest/<module>.py` | assess and adapt under `applications/aeoz/` where appropriate |
| `server/eosdash.py` | `server/eosdash.py` | `applications/aeozdash/` |
| `server/dash/<module>.py` | `server/dash/<module>.py` | assess and adapt under `applications/aeozdash/` where appropriate |

The parent-compatible locations are not targets for independent redesign. Preserve their directory organization and follow the parent project's corresponding changes.

The independent AEOZ applications do not have to mirror the parent-compatible structure. The table identifies where parent changes are first ported and which independent application must be assessed for relevant functionality; it does not require copying the parent's design.

Map by responsibility, not filename alone. A module may need to be split, combined, renamed or redesigned when adapting functionality for an independent AEOZ application.

Generic server infrastructure used by multiple applications remains in shared server modules. Shared domain logic, device implementations, controllers and reusable services remain in their existing shared package locations.

Do not move parent application modules into `applications/` merely to make the directory structure symmetrical. Do not introduce dependencies from independent AEOZ applications into parent-specific implementation modules.

## GENETIC layout

Pull requests based before `b3d5334d` (GENETIC refactor) use the old GENETIC layout. Git shows renames (`git diff --name-status -M30 <base> main`); these splits it cannot show:

| Old | New |
|---|---|
| `genetic.py` `GeneticOptimization`: values read from config, predictions, measurements | `geneticprepare.py` → fields of the request / device dataclasses |
| `genetic.py`: slot indices derived from parameter values and the run start | stay in `geneticalgorithm.py` (they read only the parameters) |
| `genetic.py`: evolution, fitness, penalties | `geneticalgorithm.py` (penalty keys in `geneticsettings.py`) |
| `genetic.py`: building the solution and plan | `geneticconvert.py` |
| `genetic.py`: changes to the best genome after the run (re-simulated) | stays in `geneticalgorithm.py`; the conversion only reads the result |
| `geneticdevices.py` (simulation) | `geneticsimulation.py`, `geneticenergymanagement.py` |
| `geneticparams.py` (Pydantic, e.g. `SolarPanelBatteryParameters`) | `geneticrequest.py` (`Genetic<Thing>Request`) + dataclasses in `geneticparameters.py` / `devices/` |
| `configrequest.py` (`ConfigOptimizationRequest`) | `geneticrequest.py` (`GeneticRequest`) |
| `geneticsolution.py` | `geneticapi.py` (response models), `geneticresult.py` |
| `to_genetic_*()` in `devices/settings/` | `geneticprepare.py` |
| `devices/genetic/<device>.py` | `optimization/genetic/devices/genetic<device>.py` |

For a feature on the stationary battery, the periodic full charge is the worked example: battery settings → `GeneticBatteryRequest` fields → `geneticprepare.py` → pure functions in `geneticfullcharge.py`.

## Credit and trailers

The port commit keeps the original author as its author (`git commit --author=...`) and ends with these lines, in this order:

```text
Refs: Akkudoktor-EOS/EOS#<issue>
Ported-from: Akkudoktor-EOS/EOS#<n> (<full pinned commit SHA>)
Co-authored-by: <user who ports> <email>
Co-Authored-By: <agent co-author line>
Assisted-by: <tool> (<model id>)
```

A branch sync names the parent commit itself: `Ported-from: Akkudoktor-EOS/EOS#<n> (<full SHA of the parent commit>)`, where `#<n>` is the pull request of the parent branch. A local commit that carries several parent commits has one `Ported-from:` line per parent commit, in parent order. `Refs:` names the AEOZ issue of the sync.

Parent-project references are always written cross-repository (`Akkudoktor-EOS/EOS#<n>`); a plain `#<n>` points at AEOZ. The pull request body credits the parent pull request the same way.
