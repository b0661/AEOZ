---
name: backport-to-parent
description: Backport AEOZ functionality to the parent project Akkudoktor-EOS, adapted to its architecture and rules. Use for any backport; the Control adapter backport has its own reference in CONTROL.md.
---

# Backport to the parent project

A **backport** carries selected AEOZ functionality into Akkudoktor-EOS, adapted to the parent's
architecture, naming and rules. It is an adaptation, not a reverse merge: where the two projects
differ, the parent's structure wins and the AEOZ behaviour is rebuilt inside it. The opposite
direction, a parent change into AEOZ, is the `parent-project-port` skill.

For the Control adapter, its REST API and its dashboard tab, read [CONTROL.md](CONTROL.md) before
writing the task plan.

## Repositories and branches

| | AEOZ (source) | Akkudoktor-EOS (target) |
|---|---|---|
| Repository | `b0661/AEOZ`, remote `origin` | `Akkudoktor-EOS/EOS`, remote `eos` |
| Package | `aeoz` | `akkudoktoreos` |
| Reference branch | `main` | `eosmain`, local, tracks `eos/main` |

- **`eosmain` mirrors `eos/main`** and carries no commits of its own. Bring it up to date at the
  start of every backport: `git fetch eos`; when `git rev-list --count eos/main..eosmain` is 0,
  fast-forward it (`git branch -f eosmain eos/main`, or `git merge --ff-only eos/main` where it is
  checked out). A commit of its own on `eosmain` is a question for the user.
- **A backport branch is `backport/<topic>`**, created from `eosmain`. A backport split into
  stacked pull requests uses `backport/<topic>-<n>-<part>`, each branch based on the one before;
  git refuses `backport/<topic>` next to `backport/<topic>/<part>`.
  The parent's commitizen `branch_pattern` allows only `feat|fix|chore|docs|refactor|test/...`:
  a `backport/` branch fails its local pre-push hook (not its CI). Ask the user before the first
  push.
- **`b0661/AEOZ` is a GitHub fork of `Akkudoktor-EOS/EOS`**: the branch is pushed to `origin`, and
  the pull request is opened on `Akkudoktor-EOS/EOS` with head `b0661:backport/<topic>`.
- **A worktree and a venv of its own**: `git worktree add ~/.cache/aeoz-backport-<topic>-wt
  backport/<topic>`, with `UV_PROJECT_ENVIRONMENT=$HOME/.cache/eos-venv-backport-<topic>` and
  `TMPDIR=$HOME/.cache/eos-pytest-tmp`. The shared venv holds the editable `aeoz` of `/workspace`;
  the parent installs `akkudoktoreos`, and a `uv run` in the worktree with the shared venv breaks
  every run in `/workspace`.
- **Task plan and pull request body** live in `/workspace/.scratch/backport/<topic>/` (`plan.md`,
  `pr.md`): `.scratch/` of the worktree is not where later sessions look.

## The parent's rules govern

In the worktree, the parent's `AGENTS.md`, `CONTRIBUTING.md`, `GLOSSARY.md`, skills and ADRs are
the standards, not AEOZ's. Read them from the worktree before planning. Known differences:

- **Naming**: Akkudoktor-EOS, EOS and EOSdash throughout; package `akkudoktoreos`; environment
  variables `EOS_...`; ports 8503 and 8504.
- **Optimization parameters**: the parent validates them before planning and lets some inputs fail
  the run (its `energy-domain` skill); AEOZ never fails a run. Ported code follows the parent.
- **Diagnostics**: the run log (`core/emsrunlog.py`) is the AEOZ form of the parent's diagnostic
  reports (`core/emsdiagnostics.py`). A backport maps run-log features onto the parent's report
  (a field, a snapshot exclusion, an event); it carries the run-log architecture over only when
  the user asks for it.
- **Skills**: the parent has no `device-controller`, `eos-fastapi`, `optimizer-architecture` or
  `parent-project-port` skill. Code ported from an area such a skill governs still follows it;
  carrying the skill over is a scope decision.
- **ADRs**: numbered independently. An AEOZ ADR carried over gets the number after the parent's
  highest, its text adapted, and the line `Backported-from: b0661/AEOZ ADR <number>` under its
  title.
- **Self-review gate**: the parent has the same `## Self-review` section and CI check (its ADRs 0001
  and 0002). Run it with the parent's standards and its `scripts/check_pr_self_review.py`.

## AEOZ applications and the parent applications

AEOZ maintains its own implementations in `aeoz.applications`:

- **AEOZ application** (`aeoz.applications.aeoz`): the EOS server application, including its REST
  API.
- **AEOZdash** (`aeoz.applications.aeozdash`): the dashboard application.

The parent project has its own EOS server and EOSdash implementations. These are the targets for
backports. AEOZ no longer maintains parent-compatible application implementations in
`aeoz.server`.

For a backport, take the behaviour from the AEOZ applications and the target structure, conventions
and existing functionality from the parent worktree. Do not use an old AEOZ copy of the parent's
implementation as an intermediate reference.

An endpoint, view or other functionality that exists only in AEOZ is a scope decision for the user.
Determine whether it should be introduced into the parent project or remain AEOZ-specific.

## Naming map

| AEOZ | Akkudoktor-EOS |
|---|---|
| `aeoz.<module>` | `akkudoktoreos.<module>` |
| `aeoz.applications.aeoz.api.<module>` | `akkudoktoreos.server.rest.<module>` |
| `aeoz.applications.aeozdash.<module>`, `aeoz.applications.aeozdash.pages.<module>`, `aeoz.applications.aeozdash.components.<module>`, `aeoz.applications.aeozdash.components.configcard.<module>` (ADR 0024) | `akkudoktoreos.server.dash.<module>` |
| AEOZ application routes (`/v1/...`) | Corresponding parent REST API routes |
| imports from `aeoz.applications.aeozdash.components.html` (ADR 0025) | the parent's own `fasthtml.common` and `monsterui.franken` imports |
| AEOZdash routes (`/aeozdash/...`) | Corresponding parent EOSdash routes (`/eosdash/...`) |
| AEOZ application, AEOZdash (prose) | EOS, EOSdash |
| `aeoz: AeozClient` page argument, `aeoz.<method>()`, `AeozClientError` (ADR 0019) | the parent page's `eos_host, eos_port` arguments and its own `requests` calls and error handling, in the style of the parent module |
| `aeoz.snapshot()`, `PlanView`, `VisitorView` (ADR 0020) | the parent's `eosstatus` globals and module-level view state of the page |
| `AEOZ_...` | `EOS_...` |
| ports 8603, 8604 | ports 8503, 8504 |
| `docs/eos/` | `docs/akkudoktoreos/` |
| `from aeoz.core.pydantic import Field, ...` | `from pydantic import Field, ...`; only the parent's own classes (`PydanticBaseModel`, ...) come from `akkudoktoreos.core.pydantic` |

The **leak check** passes when both commands print nothing:

```bash
git diff eosmain...HEAD | grep -iE '^\+.*aeoz' | grep -v 'Backported-from:'
git log eosmain..HEAD --format=%B | grep -i aeoz | grep -v 'Backported-from:'
```

It catches names, not numbers. Grep the diff also for each AEOZ ADR number and link that the task
plan renumbers, and for the AEOZ ports: a kept `ADR 0012` names a different ADR in the parent.

## Steps

1. **Pin the source.** Choose the AEOZ commit to backport from, usually `origin/main`, and list the
   commits that built the feature: `git log --reverse --format='%h %s' <pin> -- <paths>`. For a
   follow-up backport of the same feature, take the pin of the previous one from its parent pull
   request: only `git log <previous pin>..<pin> -- <paths>` is new. Done when the task plan holds
   the full pin SHA, the AEOZ pull requests and commits, and the previous pin if any.
2. **Set up the baseline.** Fast-forward `eosmain`, create `backport/<topic>` and its worktree, and
   install the parent's development environment there (its `Makefile` and `python-environment`
   skill). Done when the plan records the `eosmain` SHA and the parent's tests collect in the
   worktree.
3. **Take the inventory.** Give every source file of the feature a disposition and a target path:
   code, tests, documentation, ADRs, skills, generated files. A disposition is one of port, adapt,
   replaced by existing parent functionality, or exclude. Close the imports: every
   `from aeoz.<module> import <name>` in a ported file maps to a parent module that defines
   `<name>`; one that does not is a dependency to port, or code to adapt around. Compare the
   third-party dependencies in both `pyproject.toml` files: a library the parent lacks is a
   dependency decision. Done when no file, import and library is left without a disposition.
4. **Plan and decide.** Write `plan.md`: pin, baseline, mapping table, dependencies, exclusions, the
   split into commits and pull requests, and the decisions. Put every decision that changes the
   parent's architecture, behaviour, dependencies or scope to the user, numbered and each with a
   recommendation. Done when the user has answered every decision and the plan holds the answers.
5. **Implement, one functional part per commit.** AEOZ's history was rewritten to `src/aeoz/`
   paths, so its commits do not apply to the parent as they are. Stage the files of the pin
   (`git archive <pin> <paths> | tar -x -C <stage>`), reverse there what belongs to a later part
   (`git show <later commit> -- <paths> | patch -R -p1`), and map the staged AEOZ application and
   shared-module files to their parent targets. The parent worktree supplies the target structure,
   existing APIs, conventions and implementation patterns; do not use a duplicate parent-compatible
   application in AEOZ as an intermediate source. A change to a module the parent already has is
   the source commit's own diff, mapped and applied with `patch`; finish its rejected hunks by hand
   against the parent's code, which may have moved on. Text that names what a later part adds (a
   page, an endpoint, a tab) moves with that part. Each commit passes the parent's tests on its own
   and follows the parent's commit conventions. Trailers: `Backported-from: b0661/AEOZ@<full SHA of the pin>`,
   with `#<pull request>` when a single AEOZ pull request is the source, and the parent's
   `Assisted-by:` line. Regenerate generated files (`openapi.json`, `docs/_generated/`)
   with the parent's tooling (`make gen-docs`) after the format hooks: the version hash covers the
   source, so a formatting change changes the generated files. Done when every part of the plan
   is in a commit and each commit's tests pass.
6. **Adapt the tests by intent.** Name the behaviour each source test protects, keep it with the
   parent's fixtures and conventions, keep the edge cases and failure paths, and record in the
   plan which tests are left out and why. Test fakes serve every register, endpoint or file the
   ported code reads: code that reads something new fails every test whose fake refuses it. Done
   when every source test is adapted or listed as left out, and the adapted tests pass.
7. **Run the checks as the parent's CI runs them.** No git pre-commit hook is installed in this
   sandbox, so a commit does not run the hooks. At the head to be pushed:
   - `uv run --locked --exact --extra dev pre-commit run --all-files`, CI's own command, in the
     worktree (in `/workspace` the read-only `ai/` files make it crash): a run on a subset of files
     let an isort failure through to CI in AEOZ PR #56;
   - the parent's pytest as its `.github/workflows/` run it, with `--finalize`;
   - the Sphinx build after `rm -f build/.sphinx_hash.json`: the docs test skips a build when only
     `docs/` changed (AEOZ issue #57);
   - `make gen-docs` leaves no diff;
   - the leak check.

   Done when all pass and `pr.md` lists each command with its result.
8. **Self-review and pull request body.** Follow the parent's `AGENTS.md`: the `code-review` skill
   against `eosmain` with the parent's standards and the task plan as spec, every hard violation
   fixed, judgement calls listed. `pr.md` follows the parent's `.github/pull_request_template.md`
   and passes its `scripts/check_pr_self_review.py` (`--commits-file` takes one commit message
   per line as a JSON string, not an object). Done when the check passes at the head to be
   pushed.
9. **Push and open, with the user's consent.** Ask before the first push, before opening the pull
   request, and before every force-push. Open it with `gh pr create --repo Akkudoktor-EOS/EOS
   --base main --head b0661:backport/<topic> --body-file <pr.md>`. Before every later push, rerun
   the self-review and rewrite the section; right after the push, replace the body with
   `gh api --method PATCH repos/Akkudoktor-EOS/EOS/pulls/<n> -F body=@<pr.md>` (`gh pr edit`
   fails here, and the sandbox has no `jq` to build a JSON body).
10. **Clean up after the merge.** Remove the worktree, the local branch, the venv and the scratch
    folder, and fast-forward `eosmain`. Done when `git worktree list` no longer shows the worktree.

## Scope

Classify every change as **required**, **required adaptation** (the parent's architecture
differs), **optional** or **excluded**, and ask the user when a required dependency broadens the
scope. Leave unrelated AEOZ changes that share a commit or a pull request with the feature behind,
and port no AEOZ-only infrastructure: the parent never depends on the `aeoz` package, its
application layout, its settings prefixes or its documentation structure. AEOZ application-specific
implementation modules are not shared dependencies: when backporting functionality used by both
AEOZ applications, identify and port the required shared behaviour rather than introducing a
cross-application dependency into the parent.

Settings of the AEOZdash configuration (`AEOZdashSettings`, ADR 0022) are a **required
adaptation**: the parent keeps EOSdash settings in its EOS configuration, so a section such as
`plan` maps back to `eosdash/plan` there, read and written through the parent's configuration
API.

## Handover

Tell the user the AEOZ pin, the `eosmain` baseline and the resulting commits; what was backported
and how it was adapted; what was left out and why; every check with its result, and what remains
unverified; and the known limitations.

## Changing this skill

A companion file that names the parent's layout, like `CONTROL.md`, goes into
`OLD_NAMES_ALLOWED` of `tests/test_aeozlayout.py`; otherwise the layout test fails in CI. Before
pushing a change to the skill, run `tests/test_aeozlayout.py` and `tests/test_ai.py`.

## Decision rule

When the AEOZ implementation and the parent's architecture conflict, resolve it neither by copying
AEOZ's design nor by weakening the behaviour: describe the conflict and a viable adaptation, and
ask the user when the choice changes architecture, behaviour or scope.
