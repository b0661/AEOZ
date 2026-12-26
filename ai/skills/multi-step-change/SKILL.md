---
name: multi-step-change
description: Use when a change is too large for one pull request and goes in numbered steps under an umbrella issue.
---

# Multi-step change

A change too large to review as one pull request goes as **indexed steps**: one **umbrella
issue**, one branch and pull request per step, merged one after the other (`GLOSSARY.md`).
Example: the AEOZdash revamp, b0661/AEOZ#118, steps 1 to 10.

## Umbrella issue

- The issue states the goal and lists the steps, one line each, in merge order:

  ```markdown
  - [ ] **3 Config card** (`refactor/aeozdash-3-configcard`): <what the step delivers>.
  ```

- The step number is part of the branch name: `<type>/<topic>-<n>-<name>`, with the type of the
  step's main commit (`feat`, `fix`, `refactor`, `docs`, `chore`, `test`).
- The last step is a retrospective (`ai/skills/engineering/retro/SKILL.md`): what to change in the
  environment so the next multi-step change goes better.
- Agree the step list with the user before the first step. Work found on the way becomes a new
  step: a new line of the issue, added with the user's consent.

## Each step

1. Branch from `main` after the previous step merged; one step runs at a time.
2. Agree the step's interface with the user before its code: names, signatures, where the code
   lives, what stays as it is (grilling rounds). Write the decisions to the task plan
   `.scratch/<branch>/plan.md`.
3. Implement, self-review and write the pull request body as for any change (`AGENTS.md`). Each
   commit has the footer `Refs: #<n>` (commit-messages skill). The pull request body names the
   issue with `Refs #<n>`; the body of the last step closes it with `Closes #<n>`.
4. Push and open the pull request when the user agrees. Update the step's line in the issue with
   what was built and the pull request.
5. After the merge: fast-forward `main`, delete the local branch, remove the step's `.scratch`
   folder, tick the step in the issue.

Behaviour that a step promises to keep (a refactor) is shown, not claimed: compare the pages, routes
or results of `main` and the branch, e.g. with AEOZdash page snapshots
(`scripts/aeozdash_snapshot.py`), and name the comparison in the pull request's Evidence.
