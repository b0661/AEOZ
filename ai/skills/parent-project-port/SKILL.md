---
name: parent-project-port
description: Use when porting a pull request from the parent project (Akkudoktor-EOS) onto AEOZ main, or following up on changes to an already ported one.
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

## Steps

1. **Fetch and pin.** `git fetch eos pull/<n>/head:refs/remotes/eos/pr/<n>`. Note the full head SHA (the **pinned commit**), the base (`git merge-base eos/main eos/pr/<n>`) and the linked parent-project issue. Done when all three are in the task plan.

2. **Branch.** Bring `develop` up to `main`, then cut a topic branch from it: `feat/<topic>` (or `fix/`, ...). The pre-push hook (`scripts/cz_check_branch.py`) only accepts `(feat|fix|chore|docs|refactor|test)/...`, so the port is never pushed as `develop`. The task plan lives in `.scratch/<branch>/plan.md`.

3. **Measure the drift.** List what `main` changed since the base in the files the pull request touches: `git diff --name-status -M30 <base> main -- <paths>` and `git log --oneline <base>..main -- <paths>`. Done when every file of the pull request has a current home: an unchanged path, a renamed path, or a split (see [GENETIC layout](#genetic-layout)).

4. **Map and deviate.** Write the file mapping table into the task plan, then go through the [deviation checklist](#deviation-checklist) and list every place where the pull request breaks a rule of this repository, with the change that fixes it.

   Done when each changed hunk of the pull request is covered by a mapping row and each checklist item is marked "applies" (with the change) or "n/a".

5. **Grill.** Put to the user every clash with an ADR in `docs/adr/`, every behaviour the rules force to change, and anything the mapping leaves open. Record the decisions in the task plan. The default answer is "same behaviour as the pull request, changed only where a rule forces it".

6. **Port.** Implement following the task plan. Port the pull request's tests too, renamed to the module they test; keep its end-to-end scenarios as acceptance tests. Regenerate generated files (`make gen-docs`: `docs/_generated/`, `openapi.json`) instead of copying them.

7. **Prove nothing else changed.** Goldens and replay files under `tests/testdata/` keep every value while the new feature is off (ADR 0008). Goldens that echo the request or the settings gain the new keys (a `null` request field, a penalty default): show with a comparison that tolerates only those keys that nothing else changed, then insert exactly those keys with a script. Regenerating goldens is a decision for the user, never part of a port. Run the GENETIC goldens with `--finalize`.

8. **Commit** as in [Credit and trailers](#credit-and-trailers), then run the self-review: its spec is the parent-project issue plus the task plan.

9. **Hand over.** Push to `origin` only on the user's go-ahead; the user opens the pull request against AEOZ `main`. Pushing to the AEOZ repository and offering the port back to the parent project are the user's decisions.

## Follow-up ports

When the parent pull request changes after the port, diff the new head against the pinned commit (`git diff <pinned commit> eos/pr/<n>`) and port that diff as a new change with its own task plan and its own `Ported-from:` trailer naming the new head.

Never re-port the whole pull request.

## Deviation checklist

- **AEOZ layout:** package, docs paths, environment variables, default directories and project references follow the [AEOZ layout](#aeoz-layout) table. The layout test `tests/test_aeozlayout.py` fails on the parent project's names; grep the ported diff for `akkudoktor|EOS_` as well and check each hit the test cannot know, such as prose.

- **Optimizer layout:** code lands in `optimization/<name>/` with `<name><role>.py` names (ADR 0010, `optimizer-architecture` skill). A new module of the pull request gets the `<name>` prefix (`reserve.py` → `geneticreserve.py`).

- **Who reads what:** configuration, predictions and measurements are read only in parameter preparation; whatever the algorithm, simulation or conversion needs travels in the optimization parameters (ADR 0003).

- **No shared code across optimizers, no `to_<optimizer>_*()` in settings:** settings stay optimizer-free; conversion into the optimizer's parameters happens in its preparation (ADR 0004). Shared request types (`TimeWindowSequence`, ...) are translated into the optimizer's own dataclasses.

- **Always valid:** a `raise`, `assert` or `None` return in preparation or the run becomes a fallback value plus an error log (`energy-domain` skill). The API request validator may still reject invalid client input.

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
| `docs/akkudoktoreos/` | `docs/eos/` |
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

Parent-project references are always written cross-repository (`Akkudoktor-EOS/EOS#<n>`); a plain `#<n>` points at AEOZ. The pull request body credits the parent pull request the same way.
