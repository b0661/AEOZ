# Porting helper scripts

Companion reference for the helper scripts used by `parent-project-port`. Keep `SKILL.md` focused on workflow and rules; put usage examples, limitations, and expected triage notes here.

## Scripts

### `scripts/port_parent_patch.py`
Primary 3-way patch mapper and formatter for parent commits.

- **When to run:** Start of Step 6 for each parent commit (`uv run --frozen python scripts/port_parent_patch.py <commit> [paths ...]`).
- **Options:** `--output <file>` writes the mapped, formatted patch instead of merging into the working tree. `--verbose` shows every file result. By default, the command prints a count summary and lists only files that need attention.
- **Notes:** Handles path mapping, package import renames, and formatting before conflict triage. Still requires manual semantic adaptation for moved/split modules (`components.py`, `configuration.py`, GENETIC refactor) and ADR deviations. Exit code `1` flags `conflict (n)`, `exists`, `no-home`, `deleted`, `binary`, or `unformatted` files needing attention.

### `scripts/audit_port_diff.py`
Heuristic checks for selected deviations and trailer order. Review the full checklist manually.

- **Commands:**
  - `uv run --frozen python scripts/audit_port_diff.py diff HEAD` — working-tree/index audit during Step 6 and before committing.
  - `uv run --frozen python scripts/audit_port_diff.py diff main..HEAD` — cumulative branch/commit-range audit in Step 8.
  - `uv run --frozen python scripts/audit_port_diff.py trailers HEAD` — checks trailer presence and ordering in Step 8.
  - `uv run --frozen python scripts/audit_port_diff.py symbols <Name>...` — maps top-level functions/classes in `src/aeoz/applications/aeozdash` during Step 3 drift measurement.
  - `uv run --frozen python scripts/audit_port_diff.py baseline --branch <branch> --pinned-head <sha> [--pr <n>]` — resolves the sync baseline from local sync records (run in a clean checkout of the fetched `origin/main`) or `Ported-from:` trailers on `origin/main` and verifies ancestry against `<pinned-head>`.
  - `uv run --frozen python scripts/audit_port_diff.py reconcile [--base-ref origin/main]` — lists branch commits, their `Ported-from:` trailers, and any duplicate parent SHAs for resuming a sync.
- **Expected false positives (triage, do not blindly rewrite):**
  - `LAYOUT-ORG`: legitimate attribution, license text, or cross-repo references (`Akkudoktor-EOS/EOS#<n>`).
  - `REST-5XX-CAUSE`: `cause=exc` on actual 5xx responses (only 4xx/client errors must drop it).
  - `ADR-0016-PORTS`: non-port numbers matching `8503`–`8506`.
- **Limitations:**
  - Working-tree audits include untracked files unless `--no-include-untracked` is set. Commit ranges exclude them by default.
  - Path prefixes for dash/optimizer rules assume `src/aeoz/...`; update `RULES` if those roots move.

### `scripts/check_test_mocks.py`
AST check for parent-style mocks and patches in ported test files (ADR 0019 / ADR 0020).

- **Command:** `uv run --frozen python scripts/check_test_mocks.py <ported-test-files>`
- **Expected false positives:** Low-level or non-dashboard tests that legitimately test raw client/fallback behavior outside `src/aeoz/applications/aeozdash/`.
- **Limitations:** Static AST/name heuristics only; does not verify whether a test fake implements every attribute or endpoint read by the ported code.

### `scripts/diff_goldens.py`
Golden JSON comparison and controlled default-key insertion for Step 7.

- **Commands:**
  - Check first: `uv run --frozen python scripts/diff_goldens.py --base-ref main --allow-key <key> ... <files>`
  - Apply only after exit `0`: `uv run --frozen python scripts/diff_goldens.py --base-ref main --allow-key <key> --set-default <key>=<json> --apply <files>`
- **Options:** `--verbose` prints per-file passes and full diffs. The default prints one summary and concise findings.
- **Limitations:**
  - Only new keys are allowed. A bare key matches at any depth during comparison. Defaults target explicit object paths, require matching `--allow-key` flags and are written only after the whole batch passes. Use non-replay JSON objects for `--apply`; keep JSONL/replay files in check-only mode and inspect diffs manually.
  - Does not replace `--finalize` runs for GENETIC goldens or user confirmation for changed recorded inputs.

### `scripts/cz_check_branch.py`
Branch-name pre-push hook (referenced in Step 2).

- **Rule:** Accepts only `(feat|fix|chore|docs|refactor|test)/...` branch names; a port branch is never pushed as `develop`.
- **When to run:** Enforced on push; follow it when cutting the topic branch in Step 2.

### `scripts/check_pr_self_review.py`
Pull request self-review gate (used in Step 8 / PR preparation).

- **Purpose:** Validates the `## Self-review` section of the PR body against the repository's self-review gate.
- **Note:** If passing `--commits-file`, format it with one commit message per line as a JSON string (not an object).

### `make gen-docs`
Generated-file regeneration target (referenced in Step 6).

- **Purpose:** Regenerates `docs/_generated/` and `openapi.json` from the AEOZ source instead of copying generated files from the parent commit.
- **When to run:** After porting and formatting hooks (the version hash covers the source, so formatting changes affect generated output).

## Layout-test reminder

Review layout failures individually. Keep exceptions narrow and document why a legacy name must remain.
