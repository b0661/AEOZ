---
name: aeoz-migration
description: Use when rebranding the repository as AEOZ, migrating its Python package or namespaces, or deciding whether project references should use AEOZ, aeoz, EOS, or Akkudoktor-EOS.
---

# AEOZ migration

## Mission

Manage the selective rebranding and namespace migration of this repository to **AEOZ**, while preserving its identity as a fork of **Akkudoktor-EOS**.

This skill defines project identity, naming, package namespaces, environment prefixes, metadata, and branding. It does not prescribe architectural changes or the process for porting changes from the parent project.

## Naming rules

| Name | Meaning and usage |
|---|---|
| **AEOZ** | This repository, its project identity and distribution branding. |
| **aeoz** | Python distribution and import package. |
| **EOS** | Generic application name, domain concepts, APIs, settings and architecture. |
| **Akkudoktor-EOS** | The parent project; retain its name in attribution and parent-project references. |

Apply these rules contextually:

- Migrate project-specific package paths, imports and source directories from `akkudoktoreos` to `aeoz`.
- Migrate project-specific environment prefixes from `EOS_` to `AEOZ_`.
- Migrate project-specific documentation path from `akkudoktoreos` to `eos`.
- Rename project-specific metadata, paths and infrastructure references where appropriate.
- Retain generic EOS terminology, including application concepts, class names, settings and API terminology, unless a specific technical reason requires a change.
- Never perform blind global replacements of `EOS` or `akkudoktoreos`.

Use `GLOSSARY.md` as the authoritative source for project terminology and Git remote definitions.

## Migration principles

- Treat rebranding as a selective migration, not an architectural rewrite.
- Preserve existing functionality, architecture, Git history, licensing and attribution.
- Keep the repository's relationship with the parent project intact, including the ability to compare and integrate changes.
- Evaluate each reference according to its meaning rather than its spelling alone.
- Validate package imports, configuration, environment variables, tests, documentation and build/release metadata after changes.

## Relationship to parent-project-port

The two skills have distinct responsibilities:

- **This skill** defines AEOZ identity and naming conventions.
- **`parent-project-port`** defines how changes from Akkudoktor-EOS are fetched, mapped, adapted, tested, attributed and integrated into AEOZ.

When porting changes, follow `parent-project-port` for the workflow and architecture, and this skill for branding and namespace decisions. Do not duplicate porting procedures here.

Akkudoktor-EOS is the **parent project**, not the upstream project. Follow `GLOSSARY.md` for the precise distinction between the parent project, this repository and their Git remotes.
