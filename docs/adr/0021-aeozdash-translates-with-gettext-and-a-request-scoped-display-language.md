# AEOZdash translates with gettext catalogues and a request-scoped display language

EOSdash, the dashboard of the parent project, gained translations (Akkudoktor-EOS#1759): JSON
catalogues keyed by the English text, a language cookie, and regular expressions that recognize
the sentences of the readiness check. AEOZdash ports the feature with a different implementation:

- **gettext catalogues read through Babel**: texts are marked with `tr()` and `trn()` (plural),
  with `{name}` placeholders; the catalogues are `.po` files keyed by the English text, read at
  startup without a compiled `.mo`. A test extracts the marked texts and fails on a missing,
  stale or fuzzy entry, or on a translation that drops a placeholder. Babel is already a
  dependency.
- **The display language lives in its own cookie**, not in the visitor view state (ADR 0020):
  it is a lasting preference of a few bytes without secrets, which a restart of AEOZdash or the
  bounded visitor store must not forget.
- **The display language reaches the rendering code through a request-scoped `ContextVar`**,
  set by a middleware. This is an exception to ADR 0020's rule that page functions take what
  they need as arguments: nearly every component renders text, and threading a translator
  through all of them would change every signature for no gain in testability.
- **Readiness answers carry their templates**: `/v1/config/readiness` adds, next to each
  sentence, its template and values; AEOZdash translates the template. The values are setting
  names, ids and numbers and are never translated.

## Considered Options

- **The parent's JSON catalogues**: rejected. They port without conversion, but nothing finds
  untranslated or stale entries, and they have no plural forms. With AEOZdash diverging from
  EOSdash, an unchecked catalogue drifts. The parent's German texts are converted into `.po`
  at each sync instead.
- **Symbolic message keys** (`nav.plan`): rejected. Harder to read in the code and nothing to
  share with the parent.
- **Matching the readiness sentences with regular expressions** (the parent's way): rejected.
  Any rewording in the AEOZ application silently stops the translation; AEOZ owns both sides.
- **The language as a setting of the AEOZ application**: rejected. Under Home Assistant Ingress
  several people with different languages use one AEOZdash.

## Consequences

- Texts of the AEOZ application other than readiness, e.g. validation errors, configuration
  names and the descriptions of the configuration schema, stay English.
- The core module `aeoz.config.readiness` marks its templates with a no-op marker, so the
  extraction finds them without the core importing AEOZdash.
