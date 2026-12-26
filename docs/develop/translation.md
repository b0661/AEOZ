% SPDX-License-Identifier: Apache-2.0
(develop-translation-page)=

# Translate AEOZdash

AEOZdash shows its own texts in the display language of each visitor: the language picked in the
selector next to the color mode, otherwise the first language of the browser that AEOZdash ships,
otherwise English. English is the source language. The texts in other languages live in gettext
catalogues, one per language. You need no tools and no development setup to translate: AEOZdash
itself has a translation form.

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

Translations you save in AEOZdash are kept in its user data directory, in
`aeozdash/translations/<code>.po` of the data directory: `/data/aeozdash/translations/` in the
container and in Home Assistant, where `/data` persists; otherwise below `AEOZ_DATA_DIR`, or the
data folder of your user (e.g. `~/.local/share/AEOZ/aeozdash/translations/` on Linux). Such a
catalogue holds only the texts you changed. Per text, your translation wins over the packaged one
when it is filled in and not marked as a guess; otherwise the packaged text applies. It may also
add a language. AEOZdash shows a saved translation at once, and a file changed by hand within a
second. The packaged catalogues change only through an issue or a pull request on GitHub.

## Translate in AEOZdash

The category **AEOZdash configuration** of the **Admin** page shows how far each language is
translated, how many texts of yours each has, and offers the template and every catalogue for
download. Its card **Translate** is a form:

1. Choose the language, or enter the code of a new one (e.g. `fr`) and click **Start a new
   language**.
2. Translate the texts. The form shows the texts the language still misses, with the files that
   use them and the comments for translators; **Show all texts** also shows the translated ones,
   for corrections. A guessed translation is filled in and marked **Needs a check**: correct it,
   or tick the mark for a translation you are not sure about. A field turns red when the
   translation does not keep the placeholders of the English text.
3. Click **Save**. AEOZdash keeps your translations in its user data directory and shows them at
   once, to everyone who uses this AEOZdash in that language.
4. Click **Share** to send them to the AEOZ project, so that AEOZ ships them for everyone: it
   opens a [Translation issue](https://github.com/b0661/AEOZ/issues/new?template=translation.yml)
   with your saved translations filled in (a free GitHub account is needed; AEOZdash itself sends
   nothing). If they are too many for the link, click **Download translation** and attach the
   `<code>.po` file to the issue.

Texts you entered and did not save are lost when you leave the page or switch the language; the
form asks first. **Download translation** gives the whole catalogue with your saved and entered
translations, without saving them. **Import a file** saves the translations of a catalogue, e.g.
one downloaded earlier or edited in Poedit, as yours; your other saved translations are kept.
**Delete your translations** removes your catalogue of the language: AEOZdash shows the packaged
texts again. A translation that loses a placeholder is saved marked as a guess, so AEOZdash does
not show it until it is corrected.

## Other ways

- **GitHub's web editor**: the link **Edit on GitHub** next to a language opens its catalogue in
  GitHub's editor (a free GitHub account is needed). GitHub creates a copy of the repository for
  you and opens a pull request when you save; the checks of the pull request test your
  translation.
- **A gettext editor** such as [Poedit](https://poedit.net/): download the catalogue from the
  Admin page, or open `translations/<code>.po` of a copy of the repository. Translate the empty
  entries and correct the others. Entries marked as fuzzy (*needs work* in Poedit) are guesses
  from similar texts: check them and remove the mark. Send the file with a Translation issue, or,
  with a development setup, check it with `make translations` and the tests (below) and open a
  pull request.
- **A new language with a development setup**: `make translations LANGUAGE=fr` creates
  `translations/fr.po` with all texts untranslated. The selector offers the language as soon as
  the catalogue exists.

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

Translate in a text editor or in AEOZdash. A script that writes a catalogue reads and writes it
with `read_catalog` and `render` of `scripts/update_translations.py`: Babel's own defaults wrap
the lines at another width and rewrite every entry of the file.
