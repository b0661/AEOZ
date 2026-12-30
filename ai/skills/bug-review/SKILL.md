---
name: bug-review
description: Runs the bug review of a code change in AEOZ. Compares the behavior the change touches with the base branch and has an independent reviewer with a fresh context prove bugs of the change. Use before changing code, before the self-review of a code change and before every later push of one, or when asked for a "bug review", an "independent review", to "look for regressions" or to "compare with main". Not for checking the project rules or the task, which is the self-review with the code-review skill.
---

# Bug review

The self-review checks the project rules and the task, not whether the change breaks something.
The bug review does that, before the self-review. It carries out "Protect existing behavior" in
`AGENTS.md`.

## Important

- Every bug needs a proof: a test that fails or a run whose output shows it. No proof, no fix.
- The reviewer starts with a fresh context and never gets your reasoning.
- Stop when a round proves no bug of the change. After three rounds that each proved new bugs, ask
  the user.
- Report pre-existing bugs. Only fix them when explicitly requested, in a separate fix commit with its own fragment.
  Behavior that the change is meant to add or to fix is the exception: if it fails, fix it.

## Which changes

The kind of file decides, not its directory:

- **Text-only change:** it changes only hand-written Markdown files (documentation, changelog
  fragments, skills, templates), or only comments and docstrings. It needs no bug review; write
  `Bug review: 0 rounds, 0 fixed, 0 unproven`. Tests read some of these texts: endpoint docstrings
  end up in `openapi.json` and `docs/_generated/`, all docstrings must be valid reStructuredText,
  and tests quote skills. Run `tests/test_doc.py`, `tests/test_docstringrst.py`, `tests/test_ai.py`
  and the tests that `grep -rl <changed file name> tests` finds. If one fails, the change is a code
  change. Generated Markdown such as `docs/_generated/` is never text-only.
- **Code change:** every other change, e.g. to Python, shell scripts, YAML, TOML, JSON,
  `Dockerfile`, `Makefile` or `uv.lock`, also inside `ai/` or `.github/`. It needs a bug review.
- **Small fix** (a task that needs no task plan): one round is enough. If that round proves a bug
  of the change, continue with further rounds as for any code change.

## 1. Collect the affected behavior

Before you change code:

- Find the callers of the code you change (`grep`, the tests that import it) and the features that
  share its state: configuration, stored data, REST API, adapters, AEOZdash.
- Write the affected features into the task plan, if there is one, and the intended changes of
  existing behavior. Each intended change goes into the pull request under **Breaking:**.

## 2. Compare with the base branch

Check the affected features in normal use, on errors and after restart. Run existing tests.
For uncovered behavior, reproduce the same scenario on both branches. Use the reviewed base SHA,
usually the current AEOZ main, and a detached worktree outside the workspace. Keep both checkouts,
data directories and Python environments separate. See the `python-environment` skill.

```bash
base=$(git rev-parse main)
comparison=$(mktemp -d)
git worktree add --detach "$comparison/base" "$base"
(
    cd "$comparison/base" || exit 1
    unset AEOZ_DATA_DIR
    export UV_PROJECT_ENVIRONMENT="$comparison/venv"
    export AEOZ_DIR="$comparison/data" AEOZ_CONFIG_DIR="$comparison/data"
    mkdir -p "$AEOZ_DIR"
    uv sync --frozen --extra dev
    uv run --frozen pytest tests/test_architecture.py
)
```

For a server run, create a fresh `EOS.config.json` in the temporary configuration directory.
Stop the first server before starting another on its ports. Record the commands, inputs, outputs
and the base SHA. Add a regression test for behavior that could break unnoticed.
Remove the temporary checkout with `git worktree remove "$comparison/base"` after checking its status.

## 3. Independent reviewer rounds

A round reviews commits: commit the change before each round, so that the diff command shows it.
Start a sub-agent with a fresh context for each round. Give it only:

- the diff command: `git diff <base commit>..HEAD` with the SHA of the base commit (section 2) for
  the first rounds, `git diff <last reviewed>..HEAD` before a later push (see below), and the base
  branch,
- what the change is meant to add or to fix, as a list of behavior without reasons, so that it can
  tell an incomplete change from a pre-existing bug,
- the intended changes of existing behavior (the **Breaking:** list) and the affected features,
  so that it does not report what the change is meant to do.

Do not give it your reasoning, the task plan's rationale or the findings of earlier rounds: they
anchor the reviewer on your view.

Include the check commands and current results from `AGENTS.md` in the reviewer brief.

```text
Look for bugs that the change `<diff command>` brings into this repository. The base branch is
<base>. The change is meant to add or to fix: <list>. If any of this fails, it is a bug of the
change, also if the base commit fails the same way. These changes of existing behavior are
intended, do not report them: <Breaking list, or "none">. Affected features: <list>.

Prove every bug: with a test that fails on HEAD, or with a run whose output shows it. Compare with
the base branch as described in ai/skills/bug-review/SKILL.md, section 2. Do not change existing
files in the workspace. Put a test that proves a bug into a new file `tests/test_bugreview<n>.py`
and name it in the report. Report in this form, nothing else:

proven:       <file:line> <what fails> | <test or command> | <output that shows it>
unproven:     <file:line> <suspicion> | <why it could not be shown>
pre-existing: <file:line> <bug> | <proof that it fails on the base commit with the same error>
none:         if you found nothing
```

If your tool has no sub-agents, ask the user to start a new session with this prompt and to paste
its answer back.

## 4. Act on the findings

Wait for the reviewer before you change files again: it works in the same workspace.

- **proven:** fix it. A test that proves the bug becomes the regression test of the fix: move it
  into the existing test module of the code, following the `testing` skill. Delete every
  `tests/test_bugreview<n>.py`, commit the fix, then start a new reviewer.
- **unproven:** do not fix on suspicion. Report it to the user with the reason, and list it in the
  self-review.
- **pre-existing:** report it to the user. Follow the pre-existing bug rule in `AGENTS.md`.

Stop when a round proves no bug of the change. After three rounds that each proved new bugs, stop
and ask the user how to proceed. Propose splitting out a part that keeps producing bugs.

## Before a later push

Before every push of further commits, e.g. fixes after review feedback, run a new round for the
commits since the last reviewed one (`git diff <last reviewed>..HEAD`), with the base branch for
the comparison. If the base branch was merged into the branch or the branch was rebased since then,
that diff also holds the changes of the base branch: use `git diff <base commit>..HEAD` with the
new base commit instead. Text-only commits need no round. Then rerun the self-review.

Code fixes that the self-review leads to need a round, too, also before the first push: commit
them, run the round, then rerun the self-review.

## Record

The self-review section of the pull request body carries one line, summed over all rounds of the
pull request:

```text
Bug review: <r> rounds, <f> fixed, <u> unproven
```

List each unproven and pre-existing finding below it as `- unproven: ...` or
`- pre-existing: ...`.

## Example

A change moves the reviewer how-to from `AGENTS.md` into this skill. Round 1 reports:

```text
proven:       ai/skills/bug-review/SKILL.md:49 worktree add fails if main is checked out
              | git worktree add ../wt main | fatal: 'main' is already used by worktree, rc=128
unproven:     ai/skills/bug-review/SKILL.md:48 origin may be a fork | origin is upstream here
```

Actions: fix the snippet (`--detach`), commit, start round 2 with a new sub-agent; report the
unproven finding to the user and list it in the self-review. Round 2 reports `none`: write
`Bug review: 2 rounds, 1 fixed, 1 unproven`.

## Troubleshooting

If the diff is empty, check the base SHA and confirm that all reviewed changes are committed.
When the base branch already has a worktree, use a detached worktree at the specific base SHA.
If a server port is busy, stop the test server you started before repeating the comparison.
