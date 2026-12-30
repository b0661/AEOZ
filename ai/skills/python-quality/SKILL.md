---
name: python-quality
description: Use when writing or modifying Python code. Enforces Ruff, mypy, typing and tooling conventions of this project.
---

# Python Quality and Type Checking

These rules add to the rules for every change in `AGENTS.md` (typing,
docstrings, naming, `assert`, logging, dependencies).

- Follow the project's Ruff configuration for lint and format. Ruff runs as a
  pre-commit hook, not in the virtual environment:
  `uv run --frozen pre-commit run --files <files>` lints, formats and type-checks.
- Keep compatible with the project's mypy configuration; do not add new type errors.
- Prefer explicit, narrow types over `Any`.
- Handle optional values and error cases explicitly.
- Keep abstractions proportionate; avoid unnecessary complexity.
- Use the project's configured tools; do not introduce competing formatters or
  linters.

- Numeric code on the way to a plan uses the deterministic math functions, see the
  `energy-domain` skill.

## Pydantic

- Import every Pydantic name from `aeoz.core.pydantic`, in source
  and tests (`from aeoz.core.pydantic import Field, ValidationError`).
  It is the one seam to `pydantic`, `pydantic_core`, `pydantic_settings`,
  `pydantic_extra_types` and `numpydantic` (ADR 0015); only it and
  `utils/datetimeutil.py` import these packages.
- A name it does not re-export yet: add it to its imports and to `__all__`
  in the same change.
- `tests/test_architecture.py` (rule `pydantic-import`) enforces this.
