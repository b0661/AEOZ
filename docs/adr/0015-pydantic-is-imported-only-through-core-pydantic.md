# Pydantic is imported only through `core.pydantic`

Nearly every part of EOS defines Pydantic models: configuration, predictions, measurements,
devices, optimization requests, the server. When each module imports Pydantic itself, a Pydantic
upgrade (up to a v3), a workaround for one of its bugs or a change of a companion package touches
the whole code base, and nothing steers a model towards the project's own base classes, which add
the time zone aware `DateTime` handling, nested value access and stable hashing. So
`akkudoktoreos.core.pydantic` is the one seam to Pydantic: it alone imports `pydantic`,
`pydantic_core`, `pydantic_settings`, `pydantic_extra_types` and `numpydantic`, and re-exports the
names the code base uses (explicitly, listed in `__all__`). Every other module and every test
imports these names from `akkudoktoreos.core.pydantic`.

The one exception is `akkudoktoreos.utils.datetimeutil`: `core.pydantic` imports it, so it keeps
its own Pydantic imports for the `DateTime` and `Duration` types it defines.

The architecture test ([0007](0007-architecture-test-with-shrinking-baseline.md)) enforces the rule
for `src/akkudoktoreos` and `tests` (rule `pydantic-import`). It started without a baseline: all
existing imports were rewritten when the rule was introduced.

## Considered Options

- **Import Pydantic directly, as before**: rejected. An upgrade or a workaround has to find every
  import, and plain `BaseModel` stays one import away.
- **A separate re-export module next to `core.pydantic`**: rejected. Two modules would serve the
  same purpose, and code would need both.
- **Fix only new code and keep the existing imports in a baseline**: rejected. Each fix is a
  one-line import change, and a baseline of about 140 entries would only add noise.

## Consequences

- Code that needs a Pydantic name `core.pydantic` does not re-export yet adds it there, to the
  imports and to `__all__`, in the same change.
- Every importer of `core.pydantic` loads Pydantic Settings and numpydantic as well; both were
  already loaded by every process through the configuration and the data containers.
- Plain `BaseModel` stays re-exported and allowed, for `isinstance` checks and for models that
  need value equality. `PydanticBaseModel` keeps a private UUID per instance for its hash, and
  Pydantic compares private attributes, so two of its instances with equal fields are not equal,
  and it validates every assignment. Moving the value models (`ThermalModel`,
  `MeasurementSample`, `ProfileEntry`, …) onto it breaks their equality, so the rule covers imports,
  not base classes, until the base classes offer value equality
  ([#2](https://github.com/b0661/AEOZ/issues/2)).
- mypy's Pydantic and numpydantic plugins resolve the re-exported names to their origin, so
  type checking does not change.
