% SPDX-License-Identifier: Apache-2.0
(develop-translation-page)=

# Translate AEOZdash

AEOZdash shows its own texts in the display language of each visitor: the language picked in the
selector next to the color mode, otherwise the first language of the browser that AEOZdash ships,
otherwise English. English is the source language. The texts in other languages live in gettext
catalogues, one per language, that you can edit with any gettext editor, e.g.
[Poedit](https://poedit.net/), without a development setup.

Only AEOZdash's own texts are translated: the names of the pages, buttons, labels, hints, error
messages of AEOZdash and the setup assistant. Configuration names, the descriptions of the
settings, error messages of the AEOZ application, log output and the documentation stay English.

## Files

The catalogues are in `src/aeoz/applications/aeozdash/translations/`:

| File | Content |
|---|---|
| `aeozdash.pot` | Template: all texts to translate, generated from the code. |
| `<code>.po` | Catalogue of one language, e.g. `de.po`; `<code>` is the ISO 639-1 code. |

AEOZdash ships every language that has a catalogue. German (`de`) must be complete; other
languages may be partial: a text without a translation is shown in English.

The section **Translations** of the **Admin** page shows how far each language is translated and
lists the texts a language still misses, with the files that use them and the comments for
translators. It also offers the template and every catalogue for download, so you can start
without a copy of the repository.

## Improve a language

1. Open `translations/<code>.po` in Poedit or another gettext editor.
2. Translate the empty entries, correct the others. Entries marked as fuzzy (*needs work* in
   Poedit) are guesses from similar texts: check them and remove the mark. AEOZdash shows the
   English text until the mark is gone.
3. Save the file.

Without a development setup, send the file with a
[Translation issue](https://github.com/b0661/AEOZ/issues/new?template=translation.yml). With a
development setup, check it with `make translations` and the tests (below) and open a pull
request.

## Start a new language

```bash
make translations LANGUAGE=fr
```

creates `translations/fr.po` with all texts untranslated. Translate as many as you like; the
selector offers the language as soon as the catalogue exists. Without a development setup, ask
for a new language with a Translation issue, or start from a copy of `aeozdash.pot` renamed to
`<code>.po`.

## Rules for translations

- **Keep placeholders.** Texts like `Can not set {key}: {error}` contain placeholders in braces.
  Keep each placeholder unchanged, in the order your language needs: `{key} kann nicht gesetzt
  werden: {error}`. Do not translate the names inside the braces. A translation that loses or
  renames a placeholder is shown in English.
- **Plural forms.** Texts like `{n} item` / `{n} items` have one translation per plural form of
  your language; Poedit shows a tab for each. A form that is unambiguous may leave out `{n}`, e.g.
  `Last event` for one.
- **Keep Markdown.** Longer texts, e.g. the steps of the setup assistant, are Markdown: keep the
  `**bold**` marks, the lists and the `code` in backticks. Configuration names, paths and values
  in backticks stay as they are.
- **Comments.** Entries may carry a comment for translators (`Translators: ...`) that explains
  where the text appears.
- **Address the user** the way the language's software usually does; German uses *du*.

## For developers

Mark every text AEOZdash shows with the functions of `aeoz.applications.aeozdash.translation`
(ADR 0021):

- `tr("Can not set {key}: {error}", key=key, error=error)`: translates and fills in the
  placeholders. Pass values only as names, never format the text before (no f-strings, no `%`).
- `trn("{n} item", "{n} items", count)`: plural forms; `{n}` is the count.
- `N_("Prediction")`: marks a text in a table built on import without translating it; translate
  it with `tr(text)` where it is shown.
- A comment `# Translators: ...` right above the call is copied into the catalogues.

Build whole sentences: do not glue translated pieces together, as the word order differs between
languages. Values filled in are names, ids and numbers, not other English text.

After changing texts run

```bash
make translations
```

It updates `aeozdash.pot` and every catalogue: new texts are added untranslated, or as fuzzy
guesses, and removed texts are dropped. Commit the changed files and translate the new German
texts in `de.po`. The tests (`tests/test_aeozdashtranslation.py`) fail if the template or a
catalogue is out of date, if a translation loses a placeholder, or if German is not complete.
