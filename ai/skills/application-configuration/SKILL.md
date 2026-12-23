---
name: application-configuration
description: Use when changing configuration models, defaults, persisted formats, external input validation, or migration behavior, of the AEOZ configuration or the AEOZdash configuration.
---

# Configuration and Compatibility

- Follow existing Pydantic and configuration-management patterns.
- Validate external input at appropriate boundaries.
- Preserve established configuration behavior and migration compatibility.
- Do not silently change defaults, persisted configuration formats, or public
  API behavior.
- Update tests and documentation when configuration behavior changes.

## Two configurations

Place every new setting by who reads it (ADR 0022):

- **AEOZ configuration** (`SettingsEOS`, `EOS.config.json`, REST API `/v1/config`, `AEOZ_...`
  environment variables): what the energy management needs, and what the AEOZ application needs
  to start and reach AEOZdash (`server/aeozdash`). A change of its persisted format gets an
  entry in `MIGRATION_MAP` (`aeoz/config/configmigrate.py`) and regenerated docs
  (`make gen-docs`).
- **AEOZdash configuration** (`AEOZdashSettings` in `aeozdash/aeozdashsettings.py`,
  `AEOZdash.config.json` in the AEOZdash user data directory, read and written by
  `aeozdash/aeozdashconfig.py`): settings only AEOZdash uses, e.g. display settings. Add them as
  a field of a section of `AEOZdashSettings`; AEOZdash changes them with
  `AEOZDASH_CONFIG.set_value()`, never through the AEOZ application client. The file has no
  environment overrides and no REST API; the Admin page manages it. A change of its persisted
  format needs a migration of the AEOZdash configuration, keyed by its `version`.
