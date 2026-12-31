# Branch sync

Ports commits of a parent branch since an earlier port: one local commit per parent commit unless [split](#commit-structure--order) or [folded](#commit-structure--order), so every local change traces to its parent. `SKILL.md` applies per commit; this file adds sync-only rules.

## Pin

In the task plan, record the **baseline** (parent commit from the prior sync/port), parent branch head, stacked PR heads, and the **pinned HEAD** (last head). Range: `git log <baseline>..<pinned HEAD>`.

Fetch `origin` and `eos` first. The baseline helper reads sync records from disk. Run it in a clean checkout of the fetched `origin/main` (use a separate worktree when resuming a topic branch). Record the baseline and its source:

1. Run `uv run --frozen python scripts/audit_port_diff.py baseline --branch <branch> --pinned-head <sha> [--pr <n>]` (checks sync records first, then `Ported-from:` trailers on `origin/main`, and verifies ancestry).
2. Confirm trailer-derived baselines with the user (split/folded commits can precede full ports). If the command fails (including missing or incomparable records) or the branch was rewritten/squashed, stop and agree on the range with the user.

## Sync issue

Open the AEOZ sync issue after the commit table is agreed and before the first commit (show content first unless approved in the [upfront round](#upfront-round)), so `Refs:` and changelog fragments have its number from the start. List commits to port, application mapping where relevant, and exclusions. Keep it synced whenever a row changes class; the commit table stays the source of truth.

The task plan keeps the commit table and progress log. Put bulky per-commit evidence, such as full mapped patch output and test logs, in linked supporting files. Keep classifications, exclusions, decisions, local commit references, and golden-change status in the table or progress log so a resumed sync can be reconciled without rereading large logs.

## Commit table

One row per commit in parent order: `#`, parent SHA, title, class, notes.

| Class | Meaning |
|---|---|
| `Present` | Already on AEOZ `main` (`git merge-base --is-ancestor <sha> origin/main`) |
| `Merge` | No-op if tree equals first parent (`git rev-parse <m>^{tree} <m>^1^{tree}`) or `git show --remerge-diff <m>` is empty; else its conflict diff is a `Port` row |
| `Port` | Own local commit |
| `Part` | Own local commit with listed parts only; rest named & excluded (e.g. "test only") |
| `Folded` | Carried by local commit of row `#<n>` (see [Commit structure & order](#commit-structure--order)) |
| `Done` | Change already present; notes say where |
| `Excl` | Excluded with reason + user decision (version-only release commits need one confirmation per sync) |

Done when every row is classified and every `Excl`/excluded part is user-confirmed. Update rows after each commit and keep a progress log below. On resume, run `uv run --frozen python scripts/audit_port_diff.py reconcile` and reconcile the task plan. Verify duplicate parent SHAs against documented splits. Before self-review, no `Port`/`Part` row may lack a local commit.

## Upfront round

Ask all sync questions in one round after assessing the range and before the first commit:

1. **Assess:** Generate mapped patches (`scripts/port_parent_patch.py --output <dir>/<n>.patch <commit>`) and run `git apply --check`. Map every `No such file` by meaning; read hunks for those and for application changes. Done when every row has a draft class, every file has a home or exclusion, and intentional result-changing rows are named.
2. **Ask once (per row):** Allowed outward actions (file issue, push, open PR), goldens to regenerate (stop on any others), every `Excl`/excluded part, and rule-forced deviations (ADR, architecture, layout). Record answers under "Decisions" in the task plan.
3. **Run:** Follow "same behaviour as the parent, changed only where a rule forces it" for routine judgement calls and list them in the PR's "Decisions for review". Stop only for unapproved exclusions, unexpected goldens, or changed recorded inputs.

## Commit structure & order

- **One parent commit → one local commit** (preserving parent author and `Ported-from:` trailer), regardless of how many AEOZ applications or shared modules it touches. Application/docs placement rules are in `SKILL.md`.
- **Order:** Port in parent order; reorder only for a dependency (same file pair, needed type) and note why in the progress log and commit message.
- **Mega-commits:** For squashed parent-`main` + feature commits, extract the own diff via `git diff $(git merge-tree --write-tree <parent> <squashed main>) <commit>` (if `merge-tree` exits 1, resolve conflicts). Split by feature into parts `a`, `b`, ...—each its own local commit with the same `Ported-from:` and parent author.
- **Folding:** If a commit is required for the previous commit to pass checks (type, fixture), fold it in: one `Ported-from:` per parent commit, explain in the message, and mark the folded row `Folded into #<n>`.
- **No-op commits:** Formatting/import-only commits already matched by AEOZ hooks are `Excl (no-op)`. Apply only hunks where hooks leave a difference.

## Checks

Run `make test-ci` **once**, at the end:

- **Per commit:** `tests/test_aeozlayout.py` and `tests/test_architecture.py` (~15 s).
- **Per test batch:** Group consecutive rows with disjoint modules in the task plan; after the last commit of a batch, run all touched-module tests + parent tests in one `pytest` call. Trace failures to their row and fix in that row's commit (below). Run intentional result-changing rows' goldens in their own batch.
- **Triage:** A failure is pre-existing only if it fails identically before the port. Server restart tests can flake under `-n 2` (port contention)—rerun alone first.
- **Before self-review** run mypy and verify `make gen-docs` leaves no diff. Run `make test-ci` after self-review clears hard violations.

## Sync record

Last commit: `docs(changelog): record the sync of <branch> to <short SHA>`, writing `changelog.d/parent-<branch>.sync.md` (lowercase branch, `/` → `-`; category `sync`). One file per branch per release: if it exists, update `to` SHA, keep `from` SHA, and append issue/entries. No leading list marker or indent (the release collector adds them). Keep line 1 unbroken (>100 chars allowed) so `Pin`'s `grep` matches:

```markdown
Synced Akkudoktor-EOS/EOS `<branch>` to `<full pinned HEAD SHA>` from `<full baseline SHA>` ([#<sync issue>](https://github.com/b0661/AEOZ/issues/<sync issue>)). <Stacked PRs, e.g. "Includes the stacked Akkudoktor-EOS/EOS#1615 (head: `<SHA>`).">
Not ported:
- <n> parent-`main` commits: already on `main`.
- `<short SHA>` <parent title>: <reason>.
Ported in part:
- `<short SHA>` <parent title>: without <excluded parts>.
```

`Not ported` counts `Present` rows and lists every `Excl`/`Done` row (`already in AEOZ`). `Ported in part` lists excluded parts of `Part`/`Port` rows (including skipped test/doc hunks) and `test only` rows.

## Changelog fragments

Never edit `CHANGELOG.md` directly. `scripts/port_parent_patch.py` brings parent fragments as `added`; reword them for AEOZ (`AEOZ_`, AEOZdash, deviations, cross-repo `Akkudoktor-EOS/EOS#<n>`). Add a topic-named fragment for user-visible parent commits that lacked one. User-action changes (removed param, new default, renamed setting) use category `upgrading` or `breaking` and a **Breaking:** line in the PR body.

## Rewriting an earlier commit

Fix review findings in the originating commit, not on top (keep a backup branch until pushed):

1. `git commit --fixup=<commit>` then `GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash origin/main`. To also edit the message: `GIT_EDITOR='cp <msg-file>' git commit --fixup=amend:<commit>` (no `-m`/`-F`).
2. On a conflict in a later commit, take that commit's version, reapply the fix, and verify only the fix changed: `diff <(git show <old> -- <file> | grep '^[-+][^-+]') <(git diff HEAD -- <file> | grep '^[-+][^-+]')`.
3. If a test run occupies the worktree, rebase in `git worktree add --detach <dir> HEAD`, then `git reset --keep <new head>`.
