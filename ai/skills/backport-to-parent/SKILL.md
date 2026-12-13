---
name: backport-to-parent
description: Backport selected functionality and changes from AEOZ to its parent project, Akkudoktor-EOS. Adapt implementation, tests, and dashboard integration to the parent project's architecture and conventions. Particularly useful for backporting the Control adapter and its related functionality.
---

# Backport to parent project

## Purpose

Backport selected functionality and improvements from **AEOZ** to its parent project, **Akkudoktor-EOS**.

A backport is an intentional adaptation of functionality. It is not a reverse merge, a blind reverse port, or an attempt to make the two repositories structurally identical.

The general procedure applies to any AEOZ functionality. The current focus is the device Control adapter, its tests, the related REST API, and the Control tab in EOSdash.

## Repository definitions

- **Source project:** AEOZ, repository `b0661/AEOZ`, remote `origin`.
- **Target project:** Akkudoktor-EOS, repository `Akkudoktor-EOS/EOS`, remote `eos`.
- **Backport:** An implementation of selected AEOZ functionality in the parent project, adapted to the parent's architecture, interfaces, naming, configuration, dependencies, and conventions.

Use the actual repository names, remotes, branches, and commit SHAs from the current Git configuration. Do not assume that a previous checkout or branch name is still current.

## Core principles

1. **Backport behaviour, not repository structure.** Preserve the intended functionality while using the target project's existing architecture.
2. **The parent project's architecture takes precedence.** AEOZ implementation details are not automatically appropriate for the parent.
3. **Do not blindly reverse-port.** Analyse every relevant source change and adapt it deliberately.
4. **Keep the scope explicit.** Include necessary dependencies, but avoid unrelated AEOZ features and refactoring.
5. **Preserve existing parent behaviour.** A backport must not silently change unrelated functionality.
6. **Adapt tests by intent.** Preserve meaningful coverage while following the target project's fixtures, naming, and testing conventions.
7. **Do not introduce AEOZ dependencies.** The parent project must not depend on the AEOZ package, application layout, or AEOZ-specific infrastructure.
8. **Verify the result in the parent repository.** Passing tests in AEOZ does not establish that the backport is correct.

## Path and naming conventions

Repository paths are case-sensitive. Always use the actual paths and spelling found in the target repository.

Before implementing a backport:

1. Inspect the target repository's current tree.
2. Inspect the source PR's complete changed-file list and patches.
3. Identify existing target modules and their actual paths.
4. Determine which source files should be adapted, relocated, combined, or omitted.
5. Record the source-to-target mapping in the backport plan.

The paths below are the currently verified conventions and expected locations for the Control backport. Recheck them against the live repository before every backport.

| Purpose | AEOZ source | Parent-project target |
|---|---|---|
| Control adapter | `src/aeoz/adapter/control.py` | `src/akkudoktoreos/adapter/control.py` |
| Controller framework | `src/aeoz/adapter/controllers/` | `src/akkudoktoreos/adapter/controllers/` |
| Control REST API | `src/aeoz/server/rest/control.py` | `src/akkudoktoreos/server/rest/control.py` |
| Control dashboard | `src/aeoz/server/dash/control.py` | `src/akkudoktoreos/server/dash/control.py` |
| Adapter tests | `tests/test_adaptcontrol*.py` | `tests/test_adaptcontrol*.py` |
| Dashboard tests | `tests/test_eosdashcontrol.py` | `tests/test_eosdashcontrol.py` |

These are mapping examples, not permission to create every listed file. Inspect the current target tree and source patch to determine what is actually required.

In particular:

- The parent project already has `src/akkudoktoreos/adapter/`, `src/akkudoktoreos/server/rest/`, and `src/akkudoktoreos/server/dash/`.
- Extend these existing packages rather than creating parallel application directories.
- Keep tests under the existing lowercase `tests/` directory.
- Preserve the target project's existing module and test naming conventions.
- Do not use the conceptual names `Adapter/Control`, `Tests/test_adapt*`, or `Server/dash/control` as literal filesystem paths.

## General workflow

### 1. Identify and pin the source

Identify the AEOZ change to backport.

Record:

- AEOZ repository and branch.
- Full source commit SHA.
- Source PR or issue, if available.
- Source PR title and purpose.
- The exact source tree or PR head being used.
- Any follow-up commits or review fixes relevant to the feature.

Use the complete source PR patch, including all changed-file pages. Do not rely solely on the PR description, summary, or a partial diff.

### 2. Establish the parent baseline

Before changing anything:

- Fetch the latest parent-project references.
- Identify the intended target branch and its current commit.
- Inspect the existing parent implementation and relevant interfaces.
- Inspect existing tests and dashboard conventions.
- Identify any parent-project changes that have occurred since the AEOZ implementation was created.

Do not assume the parent repository still has the same structure as when the AEOZ change was developed.

### 3. Create a backport plan

Create a concise plan before implementation.

Include:

- Source PR and full source SHA.
- Parent target branch and baseline SHA.
- Functionality to backport.
- Source files and their intended target locations.
- Existing parent modules to extend.
- Tests to add or adapt.
- Dependencies and supporting changes.
- Explicit exclusions.
- Architectural differences.
- Risks and unresolved design decisions.

Separate essential dependencies from optional improvements.

If an architectural decision would materially change the parent project's design or behaviour, discuss it with the user before proceeding.

### 4. Analyse architectural differences

Compare the source and target implementations.

At a minimum, inspect:

- Module and package organisation.
- Existing adapter interfaces and lifecycle.
- Device and controller abstractions.
- Configuration models and migration.
- Environment-variable conventions.
- Data models and shared data access.
- Measurement and energy-meter integration.
- REST API registration and error handling.
- Logging and diagnostics.
- Server and dashboard lifecycle.
- Dashboard components, navigation, and styling.
- Dependencies and supported Python versions.
- Test fixtures, markers, and conventions.

Identify which AEOZ abstractions can be reused conceptually and which must be implemented differently.

Do not introduce an AEOZ abstraction into the parent simply because it exists in the source.

### 5. Implement the backport

Implement the feature in the parent project's existing structure.

Rules:

- Prefer extending existing parent abstractions over adding parallel frameworks.
- Follow the parent's naming and typing conventions.
- Reuse parent utilities and shared functionality where appropriate.
- Keep application-specific code in the appropriate parent modules.
- Avoid unrelated refactoring.
- Avoid unnecessary dependencies.
- Preserve existing public interfaces unless a change is explicitly intended.
- Do not introduce AEOZ-specific package imports, settings prefixes, paths, or application names.
- Keep changes small enough to review and test independently.

If a source module combines responsibilities that are separated in the parent, split the implementation according to the parent architecture.

If multiple AEOZ modules can be represented by one existing parent module, do not reproduce the source structure unnecessarily.

### 6. Adapt and add tests

Tests must verify the intended behaviour in the parent project.

For each relevant source test:

1. Identify the behaviour it protects.
2. Find the equivalent parent fixture and test conventions.
3. Adapt the test to the parent implementation.
4. Preserve important edge cases and failure conditions.
5. Add integration tests where component-level tests are insufficient.
6. Record tests that are intentionally omitted and explain why.

Do not mechanically copy tests that depend on AEOZ-only infrastructure.

Do not weaken assertions merely to make the backport pass.

Run the new tests first, then the relevant existing parent tests, and finally the appropriate broader test suite.

### 7. Review and verify

Review the complete backport against the source patch and target baseline.

Verify that:

- Every relevant source change has been considered.
- Every source file has an explicit disposition: ported, adapted, replaced by existing functionality, or excluded.
- All new paths follow the actual lowercase target repository structure.
- No AEOZ package or application dependency has been introduced.
- Parent conventions and interfaces are respected.
- Configuration defaults and migration behaviour are correct.
- The adapter and dashboard are integrated correctly.
- Tests cover normal operation, failure handling, and relevant lifecycle behaviour.
- Existing parent functionality remains intact.
- No unrelated files or generated artefacts have been changed unnecessarily.

Run formatting, linting, typing, and tests according to the parent project's current instructions.

Do not claim full verification if only selected tests have been run. State exactly what was executed and what remains unverified.

### 8. Commit and hand over

Keep the backport reviewable.

Where practical, separate commits by functional purpose, for example:

- Controller framework and device controllers.
- Control adapter and configuration integration.
- Measurement and REST integration.
- Dashboard integration.
- Tests and documentation.

Use commit messages following the parent project's conventions.

Add source attribution where appropriate. For example:

`Backported-from: b0661/AEOZ#14 (<full source SHA>)`

If there is no source PR, reference the source commit instead.

Do not push, open a PR, or merge without the user's authorisation.

The handover should include:

- Source PR and SHA.
- Parent baseline and resulting commit(s).
- Summary of the implemented behaviour.
- Important architectural adaptations.
- Excluded changes and reasons.
- Tests and checks performed, including results.
- Known limitations and remaining work.

---

## Current focus: device Control adapter

The primary feature is the Control adapter introduced in AEOZ PR #14:

`https://github.com/b0661/AEOZ/pull/14`

The PR introduces device controllers, a Control adapter, measurement integration, REST endpoints, and the EOSdash Control tab. It also contains supporting changes to configuration, devices, documentation, and shared functionality.

Treat the feature as an integrated whole, but keep its implementation and review organised into independently understandable parts.

### A. Controller framework and device controllers

Inspect the source implementation under:

- `src/aeoz/adapter/control.py`
- `src/aeoz/adapter/controllers/`

The source PR includes controller infrastructure and device-specific implementations, including SMA and BYD controllers.

Evaluate each component against the parent project's existing adapter and device architecture.

Pay particular attention to:

- Controller interfaces and responsibilities.
- Controller lifecycle, startup, shutdown, and restart behaviour.
- Threading and shared data.
- Device communication and protocol handling.
- Controller configuration and validation.
- Device status and measurements.
- Diagnostics, events, and diagnostic series.
- Error handling and recovery.
- Logging and observability.
- Dependencies and platform compatibility.

Do not assume that every source controller or capability must be included in the first backport. Establish the intended scope with the user if the required functionality is unclear.

### B. Control adapter integration

Adapt the Control adapter to the parent project's existing adapter framework.

Check:

- Adapter registration and provider selection.
- Configuration model and defaults.
- Configuration migration.
- Controller creation and reconciliation.
- Controller lifecycle management.
- Reading collection and shared data.
- Mapping readings to measurements.
- Integration with existing devices and energy-management functionality.
- Behaviour when no controllers are configured.
- Behaviour when a controller is unavailable or reports invalid data.

Preserve the principle that the feature should be optional and should not affect existing installations when it is not configured.

### C. Measurement integration

The source PR maps controller readings to the measurement model.

Treat this as a functional dependency of the Control adapter, not merely a documentation change.

Inspect the mapping rules and their interaction with:

- Device measurement keys.
- Energy-meter readings.
- Load, grid import, grid export, and PV production.
- Measurement storage and retention.
- Existing measurement configuration.
- Forecasting and optimisation consumers.

Preserve the meaning and units of measurements. Avoid introducing duplicate or ambiguous measurement keys.

### D. REST API

The source implementation is in:

`src/aeoz/server/rest/control.py`

Adapt the API to the parent's existing REST registration, response models, error handling, and conventions.

Consider the source endpoints and their intended behaviour:

- List configured controllers and their states.
- Retrieve controller status.
- Retrieve diagnostics.
- Retrieve recent events.

Use the parent's existing error and response mechanisms rather than copying AEOZ-specific infrastructure without evaluation.

Add or adapt REST tests using the parent's conventions.

### E. Control dashboard tab

The source implementation is:

`src/aeoz/server/dash/control.py`

The parent destination is expected to be:

`src/akkudoktoreos/server/dash/control.py`

Inspect the existing parent dashboard before implementing the tab.

Adapt:

- Navigation and tab registration.
- Controller status presentation.
- Device readings.
- Diagnostic graphs and series.
- Events and diagnostic information.
- Refresh and update behaviour.
- Error and unavailable states.
- Dark-mode behaviour and styling.
- Shared dashboard components.

Keep presentation logic in the dashboard layer. Do not move controller or device responsibilities into dashboard code.

The dashboard should use the parent's existing REST or service interfaces where appropriate. Avoid duplicating controller logic.

### F. Tests

The source PR includes adapter tests named `tests/test_adaptcontrol*.py`, as well as:

- `tests/test_eosdashcontrol.py`
- `tests/test_serverrestcontrol.py`

Inspect the complete source test list and patches before deciding what to backport.

Adapt tests to the parent project's existing fixtures, naming, markers, and test organisation.

The adapter tests should cover the controller framework, device-specific behaviour, configuration, lifecycle, diagnostics, and measurement mapping as applicable.

The dashboard and REST tests should verify integration through the parent project's actual interfaces.

Do not assume that every source test must be copied unchanged. Preserve its behavioural intent and explain any exclusions.

### G. Integration acceptance criteria

Treat the adapter, REST API, measurement integration, and dashboard as one functional feature.

Verify that:

1. The Control adapter can be configured and enabled using the parent's configuration mechanisms.
2. Configured controllers are created and managed correctly.
3. Controllers expose their status and readings.
4. Readings are mapped to the intended measurements.
5. REST endpoints expose controller information and diagnostics.
6. EOSdash can display controller status and relevant diagnostic information.
7. Dashboard error states correctly reflect unavailable or misconfigured controllers.
8. The system behaves correctly when the Control adapter is not configured.
9. Existing adapters, measurements, dashboard tabs, and server functionality continue to work.
10. No AEOZ-specific dependencies or paths have leaked into the parent project.

---

## Scope control for AEOZ PR #14

Do not treat the entire AEOZ PR as an automatic backport unit.

PR #14 includes changes beyond the Control adapter itself, including shared controller infrastructure, SMA and BYD implementations, configuration and migration, measurement integration, REST API, dashboard functionality, inverter profiles, documentation, and generated files.

Review the complete patch and classify changes into:

- **Required:** Necessary for the agreed Control functionality.
- **Required adaptation:** Necessary because the parent architecture differs.
- **Optional:** Useful but not necessary for the agreed backport.
- **Excluded:** Outside the agreed scope or unsuitable for the parent architecture.

In particular:

- Do not automatically backport all inverter profiles or unrelated device changes.
- Do not blindly copy generated documentation or generated OpenAPI files; regenerate them using the parent project's tooling when appropriate.
- Do not backport AEOZ-specific naming, settings prefixes, package paths, or documentation structure.
- Do not backport unrelated optimizer or forecasting changes merely because they occur in the same source PR.
- Do not omit a shared dependency without checking whether the Control feature actually requires it.

If a supporting change is essential but substantially broadens the scope, explain the dependency and ask the user before proceeding.

## Completion checklist

- [ ] Source PR, branch, and full commit SHA identified.
- [ ] Complete source patch and changed-file list inspected.
- [ ] Parent baseline and current repository tree inspected.
- [ ] Actual lowercase target paths verified.
- [ ] Backport plan and scope agreed.
- [ ] Every relevant source change classified.
- [ ] Parent architecture and interfaces respected.
- [ ] Controller framework adapted.
- [ ] Control adapter integrated.
- [ ] Measurement mapping integrated.
- [ ] REST API integrated.
- [ ] Control dashboard tab integrated.
- [ ] Relevant tests adapted or added.
- [ ] Existing parent tests executed.
- [ ] Formatting, linting, and typing checks executed as appropriate.
- [ ] No AEOZ-specific dependencies introduced.
- [ ] No unrelated changes included.
- [ ] Exclusions and architectural deviations documented.
- [ ] Source attribution included.
- [ ] User given an accurate verification and handover summary.

## Important decision rule

When there is a conflict between the AEOZ implementation and the existing parent-project architecture, do not resolve it automatically by copying AEOZ's design or by weakening the functionality.

Explain the conflict, describe the viable adaptation, and ask the user when the decision changes architecture, behaviour, or scope materially.
