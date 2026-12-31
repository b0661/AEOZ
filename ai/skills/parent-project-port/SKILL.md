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

Policy summary (canonical; referenced by Steps 4-6):
- **Applications:** Port directly into `src/aeoz/applications/aeoz/` or `src/aeoz/applications/aeozdash/` without cross-application imports or duplicating shared logic.
- **Docs:** Do not mirror parent docs; assess relevance and update `docs/` in AEOZ's structure.

For single-PR ports, do not load `BRANCH-SYNC.md`.

**branch sync** ports a parent branch commit by commit. Only when the task is a branch sync, read [BRANCH-SYNC.md](BRANCH-SYNC.md) before writing its task plan (steps apply per commit; step 5 questions go into its [upfront round](BRANCH-SYNC.md#upfront-round)).

For command details or triaging a finding, consult the relevant section of [SCRIPTS.md](SCRIPTS.md).

## Application structure and porting strategy

AEOZ maintains its own application implementations. Parent-project applications are not retained in the AEOZ repository.

The AEOZ applications are located inside the Python package:

| Purpose | Location | Role |
|---|---|---|
| AEOZ | `applications/aeoz/` | Active AEOZ development and target for parent EOS changes |
| AEOZdash | `applications/aeozdash/` | Active AEOZ development and target for parent EOSdash changes |

The AEOZ application directories are under `src/aeoz/applications/`.

### AEOZ applications

The AEOZ applications are the only application-development and porting targets:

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

Do not classify code as shared merely because it is located below `server/` or because it was shared in the parent project's application structure.

When assessing parent changes, identify genuinely shared responsibilities where appropriate:

- Generic server infrastructure, such as reusable lifecycle, middleware and server utilities, remains in shared server modules.
- Shared domain logic, device implementations, controllers and reusable services remain in their existing shared package locations.
- A genuinely reusable component extracted from an application may be moved to a shared module when its responsibilities and interfaces justify doing so.

Do not duplicate shared domain or service logic inside the AEOZ applications.

The AEOZ applications must not depend on application-specific implementation modules from each other. Reuse shared components through shared modules instead.

## Documentation strategy

The `docs/` directory is AEOZ's documentation. It is the canonical documentation for the AEOZ project and its applications.

Documentation is not maintained as a synchronized copy of the parent project.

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


### Task plan

Keep `.scratch/<branch>/plan.md` concise and usable as the port's decision record. Include the pinned commit, parent base and issue, affected behavior, file mapping, deviations and their fixes, exclusions and reasons, user decisions, and verification progress. For a branch sync, also keep the parent commit table and per-commit progress log in the plan because they are the source of truth for classification and resuming work.

Link bulky supporting material from the plan instead of copying it into the plan. Examples include full command output, generated mapped patches, and detailed test logs. Keep each decision and its consequence in the plan so a reviewer or a later session can understand the port without reconstructing the discussion. Avoid duplicating rules already stated in this skill. A compact plan still covers every required mapping and decision.

3. **Measure the drift.** List what `main` changed since the base in the files the pull request touches: `git diff --name-status -M30 <base> main -- <paths>` and `git log --oneline <base>..main -- <paths>`. Done when every file of the pull request has a current home: an unchanged path, a renamed path, a split (see [GENETIC layout](#genetic-layout) and [Application layout](#application-layout)), or a documentation assessment. For split dash/config symbols (`components.py`, `configuration.py`), run `uv run --frozen python scripts/audit_port_diff.py symbols <Name>...` before mapping.

4. **Map and deviate.** Write the file mapping table into the task plan, then go through the [deviation checklist](#deviation-checklist) and list every place where the pull request breaks a rule of this repository, with the change that fixes it.

   Done when each changed hunk of the pull request is covered by a mapping row and each checklist item is marked "applies" (with the change) or "n/a". Parent documentation changes must be recorded as assessed, adapted into AEOZ documentation, or intentionally not retained.
   If the port changes a layout invariant, adds a new ADR/checklist rule, or adds a script under `scripts/`, record the matching updates to `tests/test_aeozlayout.py` (including `OLD_NAMES_ALLOWED`) and `scripts/audit_port_diff.py` in the plan.

5. **Grill.** Put to the user every clash with an ADR in `docs/adr/`, every behaviour the rules force to change, and anything the mapping leaves open. This includes decisions about whether application-specific behaviour belongs in AEOZ, AEOZdash or shared modules, whether it should be adapted, or whether it is intentionally not relevant to AEOZ. Record the decisions in the task plan. The default answer is "same behaviour as the pull request, changed only where a rule forces it".

6. **Port.** Implement following the task plan. Start each parent commit with `uv run --frozen python scripts/port_parent_patch.py <commit> [paths ...]`: it maps the paths of the [AEOZ layout](#aeoz-layout), renames the package in imports, formats both sides of the commit like AEOZ code and merges them 3-way into the work tree, leaving conflict markers. Its report lists per file `merged`, `renamed`, `unchanged`, `added`, `skipped` (generated files: regenerate them; a parent changelog fragment comes as `added` with the note to reword it, which does not change the exit code) and, needing your attention and an exit code of 1, `conflict (n)`, `exists`, `no-home` (map by meaning), `deleted`, `binary` and files merged `unformatted`. `--output <file>` writes the mapped, formatted patch instead and reports what it leaves out (`binary`, `skipped`) or holds unformatted (`patched`). Every other rule of this skill still applies to the merged result. Port the pull request's tests too, renamed to the module they test; keep its end-to-end scenarios as acceptance tests. Regenerate generated files (`make gen-docs`: `docs/_generated/`, `openapi.json`) instead of copying them. After resolving merge conflicts, run `uv run --frozen python scripts/audit_port_diff.py diff HEAD` to surface remaining layout/ADR hits before hand-editing. When adapting tests, run `uv run --frozen python scripts/check_test_mocks.py <ported-test-files>` to catch legacy `requests`/snapshot mocks before running pytest.

   - **Port directly into AEOZ applications.** Port parent EOS changes to `applications/aeoz/` and parent EOSdash changes to `applications/aeozdash/`. Adapt the functionality to the corresponding AEOZ application's architecture, interfaces and design. Do not recreate the parent's application structure or retain parent-compatible implementations.
   - **Adapt rather than copy.** Do not blindly copy parent implementation files or force structural parity. Map functionality by responsibility; split, combine, rename or redesign modules where the AEOZ architecture requires it.
   - **Handle shared changes once.** Port generic domain, device, controller, service and server-infrastructure changes to their shared locations. Both AEOZ applications should use the shared implementation where appropriate; do not duplicate shared logic inside application directories.
   - **Keep applications independent.** Do not make `applications/aeoz/` depend on application-specific modules in `applications/aeozdash/`, or vice versa. Extract genuinely reusable functionality into shared modules when needed.
   - **Assess documentation separately.** Do not port parent documentation files as part of the code port. Determine whether the change requires an update to AEOZ documentation and write that update in the existing `docs/` structure. Do not introduce a parallel copy of the parent's documentation.
   - **Map each parent test file by the module it tests**, never by its file name: an AEOZ test file of the same name can test another module (`test_terminalvalue.py` tests GENETIC here, OHMRAKEL42 in the parent project). Done when every parent test file of the change has a row: ported to `<file>`, already covered by `<file>`, or excluded with the user's decision. A parent test file AEOZ does not have goes into the existing test module of the AEOZ code it tests, never into a new file under the parent's name (`testing` skill); split it when its tests cover several modules.
   - **Test the AEOZ implementation.** Adapt the parent's tests to exercise the relevant AEOZ application or shared module. Do not retain tests for a parent-compatible implementation that no longer exists. Where a parent change affects both AEOZ applications or shared contracts, add or adapt tests for each affected implementation. Settings of the AEOZ applications live in their own sections (`applications/aeoz/...`, `applications/aeozdash/...`, ADR 0017).
   - **Keep the diff to the port.** Apply the parent's hunks to the AEOZ version of a file. When `ruff format` or a hook rewrites hunks the port does not touch, rebuild the file from `HEAD` plus only the ported hunks; reformatting stays out of a port commit.
   - **Run the parent's tests against the port**, imports adapted, also those the mapping excludes. They are parent-project code: read each one before running it, as any ported code, and run them in an environment without credentials and without network; without one, ask the user before running them. A failure points at a missed hunk or a real bug; port the hunk, or file the bug as its own issue after asking the user.
   - **An exclusion found while porting goes back to the user** before its commit, like the ones grilled in step 5. Code that GENETIC and GENETIC0 also run (`core/`, adapters, controllers) is no reason to exclude: port the change when they behave as before, and show that they do.

7. **Prove nothing else changed.** Goldens and replay files under `tests/testdata/` keep every value while the new feature is off (ADR 0008). Check and insert allowed keys with `uv run --frozen python scripts/diff_goldens.py --base-ref main --allow-key <key> ... <files>` first; only after it exits `0`, rerun with `--set-default <key>=<json> --apply` (keep JSONL/replay files check-only). Run the GENETIC goldens with `--finalize`.

   A parent change that changes results on purpose regenerates the affected goldens only after the user decided so (in step 5 or when the change shows up), in the commit of that change, whose message names each changed golden and why: every file `git show --stat <commit> -- tests/testdata` lists, replay files included. A recorded *input* (a recorded provider answer, a request) changed or derived by hand needs its own confirmation by the user. A change of results that no golden reaches is named in the pull request body.

8. **Commit** as in [Credit and trailers](#credit-and-trailers). If the commit touched layout rules or `scripts/`, verify `tests/test_aeozlayout.py` (allowlists/patterns) and `scripts/audit_port_diff.py` (`RULES`/prefixes) match before committing. Before committing, run `uv run --frozen python scripts/audit_port_diff.py diff HEAD` on the staged/working port. After each port commit, run `uv run --frozen python scripts/audit_port_diff.py trailers HEAD` and the layout and architecture tests. At the end, audit the cumulative AEOZ diff with `uv run --frozen python scripts/audit_port_diff.py diff main..HEAD` (use AEOZ main, never the parent base). Triage every finding. Run bug review and self-review once per task per AGENTS.md.

9. **Hand over.** Push to `origin` only on the user's go-ahead; the user opens the pull request against AEOZ `main`. Pushing to the AEOZ repository and offering the port back to the parent project are the user's decisions.

## Follow-up ports

When the parent pull request changes after the port, diff the new head against the pinned commit (`git diff <pinned commit> eos/pr/<n>`) and port that diff as a new change with its own task plan and its own `Ported-from:` trailer naming the new head.

Never re-port the whole pull request. Repeat the application assessment for every follow-up change: evaluate the parent change and adapt relevant functionality directly into `applications/aeoz/`, `applications/aeozdash/` or shared modules. Port shared functionality only once.

For documentation changes in a follow-up, repeat the documentation assessment. Update AEOZ documentation only when the parent change affects AEOZ functionality, architecture, configuration, interfaces or workflows. Never synchronize the parent documentation tree.

## Deviation checklist

- **AEOZ layout:** package, environment variables, default directories and project references follow the [AEOZ layout](#aeoz-layout) table (enforced by `scripts/audit_port_diff.py diff` and `tests/test_aeozlayout.py`). Every `EOS_` name becomes `AEOZ_`, including Node-RED flow variables, test constants, and test env vars (`EOS_BASE_URL` → `AEOZ_BASE_URL`); a renamed user-set variable is a **Breaking:** line in the PR body.

- **Application layout and independence:** map parent EOS functionality to `applications/aeoz/` and parent EOSdash functionality to `applications/aeozdash/`. Adapt by responsibility rather than preserving the parent's application paths or organization. Do not recreate parent-compatible applications, duplicate shared logic into applications, or introduce cross-application imports.

- **AEOZ application client:** an AEOZdash page reaches the AEOZ application only through `AeozClient` (`applications/aeozdash/aeozclient.py`, ADR 0019). A parent EOSdash change that sends `requests` calls from a page, builds `http://{eos_host}:{eos_port}` URLs, or catches `requests` exceptions becomes a call of an `AeozClient` method; add the method when the endpoint has none. The page takes `aeoz: AeozClient` instead of `eos_host, eos_port`, catches `AeozClientError`, and its tests use the `aeoz_client_for` or `aeoz_offline` fixtures instead of patching `requests` (`ADR-0019-CLIENT` in `scripts/audit_port_diff.py`).
- **AEOZ application snapshot and visitor view state:** AEOZdash keeps no module-level state (ADR 0020). A parent EOSdash change that reads or writes `eosstatus.eos_health`, `eos_config`, `eos_plan` or `eos_solution` takes them from `aeoz.snapshot()` (the Plan page passes its snapshot down); one that adds or uses module-level view state (`config_visible`, `config_update_latest`, `plan_open_sections`, new toggles) puts it into `VisitorView` (`applications/aeozdash/viewstate.py`) or, when it comes with each request, into `PlanView` (`ADR-0020-STATE` in `scripts/audit_port_diff.py`).
- **AEOZdash configuration:** settings only AEOZdash uses live in the AEOZdash configuration (`AEOZdashSettings`, `AEOZdash.config.json`, ADR 0022). A parent EOSdash change that adds or reads `eosdash/...` settings (e.g. `eosdash/plan`) adds a field to a section of `AEOZdashSettings` and uses `AEOZDASH_CONFIG`. The AEOZ configuration migration drops the parent's `eosdash` section as a whole. Settings that the AEOZ application needs to start AEOZdash stay in `server/aeozdash`.

- **Plots and color mode:** an AEOZdash plot is built with `figure()` and embedded with `Plot(layout, header)` from `applications/aeozdash/components/plot.py`, the only module that imports Bokeh (ADR 0026); `Plot` applies the theme. The color mode comes from `context.dark_mode()` (cookie, `ColorModeMiddleware`). A parent EOSdash change that imports `bokeh`, takes or sends `dark`, or calls `bokey_apply_theme_to_plot` drops that: imports go through `plot.py` (add a missing re-export there), the theme call goes, data colors come from `chart_colors()` by index and meaning (ADR 0027), never Bokeh palettes or color names.

- **Page actions:** an AEOZdash control takes its htmx attributes from `action_attrs()` or `action_vals()` (`applications/aeozdash/components/action.py`), never a hand-written `hx_vals` string: static values go in as JSON, values read in the browser as `js={name: expression}`. A page runs its actions from a table with `dispatch()`, and shows a failed call of the AEOZ application with `client_error(tr("Can not …"), e)`. A parent EOSdash change that adds an `hx_vals` string, an `if action == …` branch or an `Error(f"…: {e}")` becomes one of these.

- **htmx 4 in AEOZdash:** AEOZdash runs its vendored htmx 4 with the meta character `-` (`AEOZDASH_HTMX_CONFIG` in `applications/aeozdash/components/theme.py`); parent EOSdash code may use htmx 2 syntax. Write event handlers as `hx-on--before-request` and listen for `htmx-before-request`: htmx 4 silently ignores `hx-on::before-request`. htmx 4 keeps no copy of the page for **Back**, so a parent htmx 2 history handler has no counterpart; see "htmx 4 history" in the `monsterui` skill. A browser test page of a ported test loads AEOZdash's htmx and its configuration (`testing` skill).

- **Documentation:** keep `docs/` as AEOZ's canonical documentation. Do not retain or synchronize parent documentation. Assess parent documentation changes for relevant technical information and adapt only what AEOZ documentation needs. Keep the existing AEOZ documentation organization unless there is an explicit reason to evolve it.

- **Optimizer layout:** code lands in `optimization/<name>/` with `<name><role>.py` names (ADR 0010, `optimizer-architecture` skill). A new module of the pull request gets the `<name>` prefix (`reserve.py` → `geneticreserve.py`).

- **Who reads what:** configuration, predictions and measurements are read only in parameter preparation; whatever the algorithm, simulation or conversion needs travels in the optimization parameters (ADR 0003). The parameters module is the contract and imports no `aeoz.devices`: a parent helper that needs device types (operation modes, device output names) goes into `prepare/`, even when the parent put it next to the parameters.

- **No shared code across optimizers, no `to_<optimizer>_*()` in settings:** settings stay optimizer-free; conversion into the optimizer's parameters happens in its preparation (ADR 0004). Shared request types (`TimeWindowSequence`, ...) are translated into the optimizer's own dataclasses.

- **Always valid:** a `raise`, `assert` or `None` return in preparation or the run becomes a fallback value reported with `report_preparation_issue()`, so it shows as an issue in the run log (`energy-domain` skill). This also holds where the parent project stops planning on purpose (colliding device ids: the device is left out). The API request validator may still reject invalid client input.

- **Diagnostics go into the run log:** AEOZ has one run log per energy management run (`core/emsrunlog.py`), not the parent's separate diagnostic reports. Port a change to `core/emsdiagnostics.py`, `ems-reports`, `/v1/energy-management/reports`, `DiagnosticEvent`, the config snapshot exclusions or forecast coverage (Akkudoktor-EOS#1809) into the run log where it applies: a new report field becomes a `RunLog` field; an exclusion becomes `json_schema_extra={"diagnostics": "omit"}` on the settings field; an event becomes a stage record (`RunLog.begin_stage()`) or a captured issue; a coverage change goes through `report_forecast_coverage()`. Report-ID plumbing through exception attributes stays out: an API error names its run explicitly (`run_id` problem member). Every diagnostic lands in the run log, its REST endpoints (`/v1/energy-management/run-log[s]`) and the AEOZdash Run Log card.

- **Error responses:** `cause=exc` only on 5xx answers (`rest-api` skill); the parent project passes it on client errors (400) too. Remove it in the AEOZ implementation.

- **Parameters are dataclasses:** Pydantic stays in the request (`<Name><Thing>Request`); the parameters are dataclasses (ADR 0009).

- **Date-times:** through `datetimeutil`, zone per the `timezones` skill.

- **Ports:** the parent project's 8503 (EOS), 8504 (EOSdash) and the example host ports 8505/8506 become 8603, 8604, 8605 and 8606, in code, docs, examples and tests (ADR 0016; `ADR-0016-PORTS` in `scripts/audit_port_diff.py`; numbers that are not ports stay).

- **Architecture test:** `tests/test_architecture.py` passes without new baseline entries (ADR 0007).

- **Every other project rule:** follow `AGENTS.md` and the skills under `ai/skills/`.

## AEOZ layout

Git follows the renamed paths (`git diff --name-status -M30 <base> main`). Map everything else by meaning, never by a blind search-and-replace. The layout test `tests/test_aeozlayout.py` enforces every row but the issue references: a changed row changes the test in the same commit.

| Parent project | AEOZ |
|---|---|
| package `src/akkudoktoreos/`, imports `akkudoktoreos.<module>` | `src/aeoz/`, `aeoz.<module>` |
| Parent EOS application entry point | AEOZ application entry point under `aeoz.applications.aeoz` |
| EOSdash in Python names (`TestEOSdash...`, `import ... as eosdash`, `EOSDASH_...`) | AEOZdash (`TestAEOZdash...`, `aeozdash`, `AEOZDASH_...`); the legacy configuration keys and options that the migration maps keep their names |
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

- **EOS** as the generic application name: class names (`ConfigEOS`, `EOSProblem`), settings, API paths, `config_eos`, `EOS.config.json`.
- **Akkudoktor-EOS** where the text means the parent project: attribution, licence, `Ported-from:` and `Refs:` trailers.

## Application layout

Parent application changes are ported directly to the corresponding AEOZ application. The parent project's directory organization is a reference for understanding responsibilities, not a layout to reproduce in AEOZ.

| Parent project | AEOZ location |
|---|---|
| `server/eos.py` | `applications/aeoz/` |
| `server/rest/<module>.py` | assess and adapt under `applications/aeoz/` or shared modules where appropriate |
| `server/eosdash.py` | `applications/aeozdash/` |
| `server/dash/<module>.py` | by role (ADR 0024): a page under `applications/aeozdash/pages/`, a component under `applications/aeozdash/components/`, the configuration edit card under `applications/aeozdash/components/configcard/`, the parent's `bokeh.py` as `components/plot.py` (`AEOZDASH_MODULES` in `scripts/port_parent_patch.py`); the parent's `components.py` has no single home (`no-home`): adapt its changes in `components/widgets.py`, `components/page.py` or `components/configcard/forms.py`, and make its imports name that module; the parent's `configuration.py` maps to `pages/configuration.py`, but only its page layout, search and read-only toggle live there: adapt changes of its setting introspection in `components/configcard/details.py`, of its change flow in `components/configcard/change.py` and of `config_card`, `get_config` and the lazy options in `components/configcard/card.py`; other modules assess and adapt under `applications/aeozdash/` or shared modules where appropriate; rewrite `fasthtml` and `monsterui` imports to `applications/aeozdash/components/html.py` (ADR 0025) |

Map by responsibility, not filename alone. A module may need to be split, combined, renamed or redesigned when adapting functionality for an AEOZ application.

Generic server infrastructure used by multiple applications remains in shared server modules. Shared domain logic, device implementations, controllers and reusable services remain in their existing shared package locations.

Do not recreate the parent application's modules in their original locations. Do not introduce dependencies between AEOZ applications through application-specific implementation modules.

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

The message body lists the deviations from the parent commit. A deviation that states what the code does at run time names the test that ran it. One whose test could not run here, such as a browser test without Chromium, says "unverified", and the pull request body lists it under "Decisions for review".
