# Branch sync

A branch sync ports the commits of a parent branch since an earlier port, each parent commit in its own local commit unless [split](#mega-commits) or [folded](#folding), so every local change traces back to its parent commits. The steps of `SKILL.md` apply per commit; this file adds what only a sync needs.

## Pin

The task plan names the **baseline** (the parent commit the earlier sync or port took), the parent branch head and each stacked parent pull request with its head. The last of them is the **pinned HEAD**: the sync covers `git log <baseline>..<pinned HEAD>`.

Fetch `origin` and `eos` first: a stale `origin/main` misclassifies commits as not yet ported. Find the baseline in this order, and write down which source gave it:

1. The newest [sync record](#sync-record) of the branch: in its fragment `changelog.d/parent-<branch>.sync.md`, or, after a release collected it, in `CHANGELOG.md`; the baseline is its `to` commit. The branch name comes from the parent project: put it into the command only after it matched `^[A-Za-z0-9._/-]+$` (no quote can then end the single quotes; otherwise ask the user), and search for it as a fixed string:

   ```bash
   branch='<branch>'  # checked against ^[A-Za-z0-9._/-]+$
   grep -nF -- "Synced Akkudoktor-EOS/EOS \`${branch}\`" changelog.d/*.sync.md CHANGELOG.md 2>/dev/null
   ```

   Records are not sorted by age (the collector appends them to their section), so take the newest by history: the `to` SHA that every other `to` SHA is an ancestor of (`git merge-base --is-ancestor <other> <candidate>`).

2. Without a record: the parent commits named in `Ported-from:` trailers on `main` (`git log origin/main --grep='Ported-from: Akkudoktor-EOS/EOS#<n>'`). Order them by parent history, not by local commit order: the candidate is the first of them in `git rev-list --topo-order <pinned HEAD>`. A split or folded commit names a parent commit before all its parts are ported, so the user confirms this baseline.
3. Otherwise ask the user.

Check that the baseline is an ancestor of the pinned HEAD (`git merge-base --is-ancestor`). If the parent rewrote the branch (rebase, squash merge of a stacked pull request), it is not: tell the user and agree on the range.

## Sync issue

File the AEOZ sync issue (content shown to the user first, unless the [upfront round](#upfront-round) allowed filing it) once the commit table is agreed and before the first commit, so `Refs:` and the changelog fragments carry its number from the start. A placeholder costs a rewrite of the whole branch later (`git filter-branch` with a msg filter and a tree filter on `changelog.d/`).

The issue lists the parent commits to port, their application mapping where relevant, and the exclusions. It reflects the commit table: when a row changes class, update the corresponding entry in the issue body in the same step. The commit table remains the single source of truth.

## Commit table

The task plan holds one row per commit of that range, in parent order: number, parent SHA, title, class, notes.

| Class | Meaning |
|---|---|
| Present | already on AEOZ `main` (`git merge-base --is-ancestor <sha> origin/main`) |
| Merge | a merge commit. Nothing of its own when its tree equals its first parent's (`git rev-parse <merge>^{tree} <merge>^1^{tree}`: it only makes the other side an ancestor) or `git show --remerge-diff <merge>` shows no diff. Otherwise that diff, its conflict resolution, is a Port row of its own |
| Port | its own local commit |
| Part | its own local commit with only the listed parts; the rest is named and excluded |
| Folded | carried by the local commit of row `#<n>` (see [Folding](#folding)) |
| Done | its change is already here; the notes say where |
| Excl | excluded; the notes give the reason and the user's decision |

Release commits that only change version strings and the parent changelog are Excl (version-only); the user confirms that once per sync. A change that AEOZ already has but whose test adds coverage is a Part with only its test ("test only").

Done when every row has a class and the user confirmed every Excl and every excluded part. The table is the **single source of truth** for the sync: change a row in the same step as the change it records, right after the local commit exists, and keep a progress log below it (one line per commit: parent SHA → local SHA, goldens changed or not, next commit). When a sync resumes, first reconcile every row with the `Ported-from:` trailers of the branch (`git log origin/main.. --format='%h %(trailers:key=Ported-from,valueonly,separator=%x2C%x20)'`). The [sync record](#sync-record) lists the commits not ported with their reasons; the pull request body repeats it. Before the self-review, no Port or Part row is left without its local commit.

## Upfront round

Ask every question of the sync in one round, after the whole range is assessed and before the first commit; the porting then runs without interruption.

1. **Assess every row.** Write each mapped patch with `scripts/port_parent_patch.py --output <dir>/<n>.patch <commit>` and try it with `git apply --check`. A file without an AEOZ path (`No such file`) gets its home by meaning; read the hunks of every such file and of every application change. Done when every row has a draft class, every file a home or an exclusion, and the rows that change results on purpose are named.
2. **Ask once**, each question naming its row: the outward-facing steps the run may take alone (file the sync issue, push and open the pull request), the goldens (regenerate for the named rows, stop on any other), every Excl and every excluded part, every deviation a rule forces (ADR clash, architecture test, AEOZ layout). Record the answers in the task plan under "Decisions".
3. **Run.** A further judgement call within these decisions follows the default ("same behaviour as the parent, changed only where a rule forces it") and goes into a "Decisions for review" list in the pull request body. Stop only for what the decisions do not cover and that users notice: a new exclusion, a golden of a row not named, a changed recorded input.

## Application mapping

A parent commit that changes application functionality is ported directly into the corresponding AEOZ application:

- Parent EOS changes (`server/eos.py`, `server/rest/`) are assessed and adapted for `applications/aeoz/`.
- Parent EOSdash changes (`server/eosdash.py`, `server/dash/`) are assessed and adapted for `applications/aeozdash/`: pages in `pages/`, components in `components/` (ADR 0024), HTML tags from `components/html.py` (ADR 0025).
- Parent `eosdash/...` settings go into the AEOZdash configuration (ADR 0022), see the skill's porting rules.

Each parent commit normally results in one local commit, regardless of how many AEOZ applications or shared modules it affects. The local commit preserves the parent author's attribution and has one `Ported-from:` line for that parent commit.

Adapt the functionality to the AEOZ architecture. Do not recreate the parent's application structure or maintain parent-compatible implementations.

Shared functionality is ported only once to its appropriate shared modules. Both AEOZ applications use shared implementations where appropriate; do not duplicate shared logic.

A parent commit is excluded from an application when the functionality is not relevant to that application. Record the assessment and reason in the task plan and the sync record. Ask the user to decide unresolved or consequential exclusions.

## Order

Port in parent order. A commit moves only when a dependency forces it (two commits on the same file pair, a type the earlier commit needs); the progress log and the commit message say why.

## Mega-commits

A parent commit that squashes parent-`main` commits and its own work: its own diff is `git diff $(git merge-tree --write-tree <its parent> <the squashed main commit>) <commit>`. This needs a clean merge: on a conflict `git merge-tree` exits 1 and prints the conflicts after the tree ID. Split that diff by feature into parts a, b, ... in the task plan; each part is its own local commit with the same `Ported-from:` line and the parent author. Parts found later (a fix the parent's tests reveal) get the next letter.

## Folding

A parent commit whose change the previous local commit needs to pass its checks (a type, a test fixture) is folded into it: the carrying commit gets one `Ported-from:` line per parent commit and its message says what it carries; the folded row says "Folded into #<n>".

## No-op commits

A style commit (formatting, import order) whose result AEOZ's hooks already produce is Excl (no-op). Its hunks in files the sync ports are applied only where the hooks leave a difference.

## Checks

`make test-ci` dominates the time of a sync: run it once, at the end.

- Per commit: `tests/test_aeozlayout.py` and `tests/test_architecture.py` (about 15 s).
- Per **test batch**: consecutive rows whose changes and tests share no module (two providers, the database and the AEOZdash Config page) form a batch, planned in the task plan. After the last commit of a batch, run the tests of all its touched modules and the parent's tests of its rows in one pytest call. A failure is traced to its row by rerunning the failing tests at the commits of the batch; the fix goes into that row's commit (see [Rewriting an earlier commit](#rewriting-an-earlier-commit)). A row that changes results on purpose runs the goldens in its own batch.
- A failure is pre-existing only when it fails the same way on the commit before the port. The server restart tests can fail under `-n 2` from port contention; rerun them alone before calling a port broken.
- Before the self-review: `make test-ci` once, mypy and `make gen-docs` without a diff (see the `python-environment` skill for a small machine). A fix after it reruns only the tests of the modules it touches, unless it changes shared code (`core/`, `config/`, `utils/`).

## Sync record

The last commit of the sync, `docs(changelog): record the sync of <branch> to <short SHA>`, writes the **sync record** to the changelog fragment `changelog.d/parent-<branch>.sync.md` (category `sync`; the branch name in lowercase, `/` as `-`). The collector moves it to `### Parent project sync` of `CHANGELOG.md` at the next release. A fragment is one changelog entry, so there is one per branch and release: if the file exists, an earlier sync since the last release wrote it; update it instead of adding a second record. The `to` SHA becomes the pinned HEAD, the `from` SHA stays, and the sync issue and the lines of this sync join the others. Write it without list marker and indentation; the collector adds them. Its first line has a fixed form, so the next sync finds it with the `grep` in [Pin](#pin):

```markdown
Synced Akkudoktor-EOS/EOS `<branch>` to `<full pinned HEAD SHA>` from `<full baseline SHA>`
([#<sync issue>](https://github.com/b0661/AEOZ/issues/<sync issue>)). <Stacked pull requests
included, e.g. "Includes the stacked Akkudoktor-EOS/EOS#1615 (head of the parent branch: `<SHA>`).">
Not ported:
- <n> parent-`main` commits: already on `main`.
- `<short SHA>` <parent title>: <reason>.
Ported in part:
- `<short SHA>` <parent title>: without <excluded parts>.
```

The first line stays one line, also past 100 characters, so the `grep` finds branch and SHAs together. "Not ported" counts the Present rows and lists every Excl and Done row (reason "already in AEOZ"); "Ported in part" lists the excluded parts of Part and Port rows, also a parent test hunk or documentation section left out of an otherwise ported commit, and a "test only" row. Done when every row of those classes and every excluded part of the commit table has its line, and the `to` and `from` SHAs are the pinned HEAD and the baseline of the task plan.

## Changelog fragments

No commit of the sync changes `CHANGELOG.md`. Each port commit brings the changelog fragment of its parent commit: `scripts/port_parent_patch.py` merges a fragment of the parent's `changelog.d/` as `added`. Reword it for AEOZ (the AEOZ application, AEOZdash, `AEOZ_` names, AEOZ behaviour where the port deviates) and write parent links cross-repository (`Akkudoktor-EOS/EOS#<n>`). A parent commit without fragment whose change users notice gets one, named after its topic. A change that a user must act on (a removed query parameter, a new default, a renamed setting) has a fragment of the category `upgrading`, or `breaking`, and is named on the **Breaking:** line of the pull request body.

## Rewriting an earlier commit

A review finding in an early commit is fixed in that commit, not on top:

1. Commit the fix with `git commit --fixup=<commit>` and run `GIT_SEQUENCE_EDITOR=: git rebase -i --autosquash origin/main`. To reword the commit too, run `GIT_EDITOR='cp <message file>' git commit --fixup=amend:<commit>` (with or without staged changes; git refuses `-m` and `-F` with `--fixup=amend:`); the autosquash replaces the message.
2. A conflict in a later commit: take that commit's own version of the file, apply the fix to it, and check that the commit still changes what it changed before: `diff <(git show <old commit> -- <file> | grep '^[-+][^-+]') <(git diff HEAD -- <file> | grep '^[-+][^-+]')` shows only the fix.
3. While a long test run uses the worktree, rebase in a temporary one (`git worktree add --detach <dir> HEAD`) and move the branch with `git reset --keep <new head>` once the run ended.

Keep a backup branch of the old head until the sync is pushed.
