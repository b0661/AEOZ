"""Translation coverage and the catalogues of the user, for the Admin page (#78, #81).

Reads the packaged template ``aeozdash.pot``, the packaged catalogues ``<code>.po`` and those of
the user on every call: they are small, and the Admin page is rarely opened. A text counts as
translated with the same rule AEOZdash shows it by: its translation is not empty and not fuzzy,
for a plural text in every form (ADR 0021).

Translators translate in a form of the Admin page. Saving keeps the texts that differ from the
packaged catalogue in the catalogue of the user, in the user data directory of AEOZdash
(``translation.user_translations_directory()``); AEOZdash shows them at once. The packaged
catalogues change only by an issue or pull request on GitHub: translators download the result,
or share their catalogue in an issue.
"""

import io
import os
import re
import tempfile
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

from babel import Locale, UnknownLocaleError
from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import PoFileError, read_po, write_po
from loguru import logger

from aeoz.applications.aeozdash.translation import (
    CATALOGUES,
    N_,
    SOURCE_LANGUAGE,
    TEMPLATE_FILE,
    TRANSLATIONS_DIRECTORY,
    catalogue_codes,
    is_shown,
    language_name,
    merge_catalogues,
    read_catalogue,
    user_translations_directory,
)
from aeoz.core.version import __version__
from aeoz.utils.datetimeutil import to_datetime

#: Largest catalogue a translator may import, in bytes.
UPLOAD_MAX_BYTES = 1024 * 1024

#: Comment on a downloaded translation whose placeholders do not match the English text.
PLACEHOLDER_MISMATCH_COMMENT = "Translators: placeholders do not match the English text"

# A placeholder such as {name} or {value:.1f}; its name is the group
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)[^{}]*\}")

# A lowercase ISO 639 language code
_LANGUAGE_CODE = re.compile(r"[a-z]{2,3}")

# A field of the translation form: the translation of a text per form, or its "needs check" mark
_FIELD = re.compile(r"t(?P<index>\d{1,5})_(?P<form>\d|check)")

# The most plural forms a language has in gettext (Arabic)
_MAX_PLURAL_FORMS = 6

# Line width of written catalogues, as make translations writes them
_WIDTH = 100

# A text this long, or with a line break, gets a multi-line input field
_MULTILINE_LENGTH = 80

# Serializes the writes of the catalogues of the user
_WRITE_LOCK = threading.Lock()


class TranslatorInputError(ValueError):
    """Why the input of a translator is refused.

    The message is English, for the log; ``template`` and ``values`` give it in the display
    language with ``tr(error.template, **error.values)``.

    Attributes:
        template: English text with ``{name}`` placeholders, marked for translation.
        values: Values of the placeholders.
    """

    def __init__(self, template: str, **values: object) -> None:
        super().__init__(template.format(**values))
        self.template = template
        self.values = values


@dataclass(frozen=True)
class LanguageCoverage:
    """How far one language is translated.

    Attributes:
        code: ISO 639 language code, e.g. ``de``.
        name: Name of the language in the language itself, e.g. ``Deutsch``.
        total: Number of texts to translate.
        translated: Number of texts with a translation AEOZdash shows.
        fuzzy: Number of texts with a guessed translation that still needs a check.
        changed: Number of texts the catalogue of the user changes.
        packaged: Whether AEOZ ships a catalogue of the language.
    """

    code: str
    name: str
    total: int
    translated: int
    fuzzy: int
    changed: int = 0
    packaged: bool = True

    @property
    def percent(self) -> int:
        """Share of translated texts, rounded down to whole percent; 100 for no texts."""
        return 100 * self.translated // self.total if self.total else 100


@dataclass(frozen=True)
class FormText:
    """A text of the template as a row of the translation form.

    Attributes:
        index: Position of the text in the template; names its input fields.
        singular: English text, the singular of a plural text.
        plural: English plural, None for a text without plural forms.
        forms: Current translation per form: one for a text without plural forms, as many as the
            language has plural forms otherwise; empty strings for missing ones.
        needs_check: Whether the current translation is a guess that still needs a check.
        placeholders: Names of the placeholders the translation must keep.
        files: Source files that use the text.
        comment: Comment for translators, empty if there is none.
    """

    index: int
    singular: str
    plural: Optional[str]
    forms: tuple[str, ...]
    needs_check: bool
    placeholders: tuple[str, ...]
    files: tuple[str, ...]
    comment: str

    @property
    def multiline(self) -> bool:
        """Whether the text is long enough for a multi-line input field."""
        return "\n" in self.singular or len(self.singular) > _MULTILINE_LENGTH


def placeholder_names(text: str) -> set[str]:
    """The names of the placeholders of a text, e.g. ``{"key", "error"}``."""
    return set(_PLACEHOLDER.findall(text))


def fits_placeholders(sources: tuple[str, ...], translation: str) -> bool:
    """Whether a translation keeps the placeholders of its English text.

    An empty translation fits. A form of a plural text may name its number in words and leave out
    ``{n}``, e.g. "one device".

    Args:
        sources: The English text, or its singular and plural.
        translation: One form of the translation.

    Returns:
        Whether the translation uses exactly the placeholders of the English text.
    """
    if not translation:
        return True
    expected = set().union(*(placeholder_names(text) for text in sources))
    found = placeholder_names(translation)
    return found == expected or (len(sources) > 1 and found == expected - {"n"})


def catalogue_files() -> dict[str, Path]:
    """The packaged files translators can download, by file name: template and catalogues.

    Returns:
        ``aeozdash.pot`` and ``<code>.po`` of every shipped language.
    """
    files = {TEMPLATE_FILE.name: TEMPLATE_FILE}
    for code in _packaged_codes():
        files[f"{code}.po"] = _catalogue_path(code)
    return files


def _packaged_codes() -> list[str]:
    """The languages AEOZ ships a catalogue of."""
    return catalogue_codes(TRANSLATIONS_DIRECTORY)


def _catalogue_path(code: str) -> Path:
    """The packaged catalogue of a language."""
    return TRANSLATIONS_DIRECTORY / f"{code}.po"


def user_catalogue_path(code: str) -> Path:
    """The catalogue of the user for a language; it need not exist."""
    return user_translations_directory() / f"{code}.po"


def user_languages() -> list[str]:
    """The languages the user has a catalogue of."""
    return catalogue_codes(user_translations_directory())


def read_user_catalogue(code: str) -> Optional[Catalog]:
    """The catalogue of the user for a language; None if there is none or it cannot be read."""
    return read_catalogue(user_catalogue_path(code), code)


def _read(path: Path, locale: Optional[str] = None) -> Catalog:
    """Read a template or catalogue."""
    with path.open("rb") as file:
        return read_po(file, locale=locale)


def _texts(catalog: Catalog) -> list[Message]:
    """The texts of a template or catalogue, without its header."""
    return [message for message in catalog if message.id]


def _sources(message: Message) -> tuple[str, ...]:
    """The English text of a message, or its singular and plural."""
    if isinstance(message.id, (tuple, list)):
        return tuple(str(text) for text in message.id)
    return (str(message.id),)


def _strings(message: Optional[Message]) -> tuple[str, ...]:
    """The translation of a message per form; empty for none."""
    if message is None or not message.string:
        return ()
    if isinstance(message.string, (tuple, list)):
        return tuple(str(text) for text in message.string)
    return (str(message.string),)


def _is_translated(message: Optional[Message]) -> bool:
    """Whether AEOZdash shows a translation of a text: not empty, every form, not fuzzy."""
    return is_shown(message)


def _changes(message: Optional[Message], before: Optional[Message]) -> bool:
    """Whether a translation differs from another one in its texts or its "needs check" mark."""
    if message is None:
        return False
    return _strings(message) != _strings(before) or message.fuzzy != bool(
        before is not None and before.fuzzy
    )


def language_coverage() -> list[LanguageCoverage]:
    """How far each language is translated, English first as the source language.

    Counts the texts as AEOZdash shows them: with the catalogue of the user, if there is one.

    Returns:
        One entry per language a visitor can choose.
    """
    texts = _texts(_read(TEMPLATE_FILE))
    total = len(texts)
    coverage = [
        LanguageCoverage(
            code=SOURCE_LANGUAGE,
            name=language_name(SOURCE_LANGUAGE),
            total=total,
            translated=total,
            fuzzy=0,
        )
    ]
    packaged_codes = _packaged_codes()
    for code in sorted({*packaged_codes, *user_languages()}):
        packaged = read_catalogue(_catalogue_path(code), code) if code in packaged_codes else None
        user = read_user_catalogue(code)
        if packaged is None and user is None:
            continue
        shown = merge_catalogues(code, packaged, user, shown_only=True)
        working = merge_catalogues(code, packaged, user, shown_only=False)
        coverage.append(
            LanguageCoverage(
                code=code,
                name=language_name(code),
                total=total,
                translated=sum(_is_translated(shown.get(text.id)) for text in texts),
                fuzzy=sum(bool((entry := working.get(text.id)) and entry.fuzzy) for text in texts),
                changed=sum(user is not None and user.get(text.id) is not None for text in texts),
                packaged=packaged is not None,
            )
        )
    return coverage


def check_language(code: str) -> str:
    """Check a language code a translator may translate into.

    Args:
        code: Code of a shipped language, or of a new one.

    Returns:
        The code.

    Raises:
        TranslatorInputError: The code is the source language, no lowercase ISO 639 code, or a
            language Babel does not know.
    """
    if code == SOURCE_LANGUAGE:
        raise TranslatorInputError(N_("English is the source language, choose another one."))
    if not _LANGUAGE_CODE.fullmatch(code):
        raise TranslatorInputError(
            N_("'{code}' is no lowercase ISO 639 language code, such as 'fr'."), code=code
        )
    try:
        Locale.parse(code)
    except (UnknownLocaleError, ValueError) as exc:
        raise TranslatorInputError(N_("'{code}' is no known language."), code=code) from exc
    return code


def packaged_catalogue(code: str) -> Catalog:
    """The packaged catalogue of a language; an empty one for a language not shipped yet.

    Args:
        code: Code of a language a translator may translate into.

    Raises:
        TranslatorInputError: See ``check_language()``.
    """
    check_language(code)
    if code in _packaged_codes():
        return _read(_catalogue_path(code), code)
    return Catalog(locale=code)


def working_catalogue(code: str) -> Catalog:
    """The catalogue a translator translates in: the packaged one with the texts of the user.

    Every text of the user wins, also one that still needs a check.

    Args:
        code: Code of a language a translator may translate into.

    Raises:
        TranslatorInputError: See ``check_language()``.
    """
    return merge_catalogues(code, packaged_catalogue(code), read_user_catalogue(code), False)


def read_uploaded_catalogue(content: bytes) -> tuple[str, Catalog]:
    """Read a catalogue a translator imports.

    Args:
        content: The uploaded ``.po`` file.

    Returns:
        The language of the catalogue, from its header, and the catalogue.

    Raises:
        TranslatorInputError: The file is empty, too large, is no catalogue, or names no language
            a translator may translate into.
    """
    if not content:
        raise TranslatorInputError(N_("Choose a catalogue file (.po) to import."))
    if len(content) > UPLOAD_MAX_BYTES:
        raise TranslatorInputError(
            N_("The file is larger than {size} KiB."), size=UPLOAD_MAX_BYTES // 1024
        )
    try:
        catalog = read_po(io.BytesIO(content))
    except (PoFileError, UnicodeDecodeError, ValueError) as exc:
        raise TranslatorInputError(
            N_("The file is no gettext catalogue: {error}"), error=exc
        ) from exc
    if catalog.locale is None:
        raise TranslatorInputError(N_("The file names no language in its header."))
    # AEOZdash ships languages by their primary code (ADR 0021): "de_DE" is read as "de"
    code = check_language(str(catalog.locale.language))
    return code, read_po(io.BytesIO(content), locale=code)


def entered_texts(
    fields: Iterable[tuple[str, object]],
) -> tuple[dict[int, tuple[str, ...]], set[int]]:
    """The translations entered in the translation form, from its fields.

    The fields ``t<index>_<form>`` hold the translation of the text ``<index>`` of the template
    per form, ``t<index>_check`` marks it as still to check. Other fields, and fields of texts
    or forms the template does not have, are ignored.

    Args:
        fields: Name and value of each field, as the form sends them.

    Returns:
        The translations per form by the index of their text, and the indexes marked to check.
    """
    count = len(_texts(_read(TEMPLATE_FILE)))
    forms: dict[int, dict[int, str]] = {}
    needs_check: set[int] = set()
    for name, value in fields:
        match = _FIELD.fullmatch(name)
        if match is None or not isinstance(value, str):
            continue
        index = int(match["index"])
        if index >= count or (match["form"] != "check" and int(match["form"]) >= _MAX_PLURAL_FORMS):
            continue
        if match["form"] == "check":
            needs_check.add(index)
        else:
            # Browsers send the line breaks of a text area as CRLF
            forms.setdefault(index, {})[int(match["form"])] = value.replace("\r\n", "\n")
    values = {
        index: tuple(by_form.get(form, "") for form in range(max(by_form) + 1))
        for index, by_form in forms.items()
    }
    return values, needs_check


def entered_catalogue(
    code: str, values: dict[int, tuple[str, ...]], needs_check: set[int]
) -> Optional[Catalog]:
    """The catalogue the form shows with the entered translations, to fill it in again.

    Args:
        code: Code of the language the texts were entered for.
        values: Entered translations per form, see ``entered_texts()``.
        needs_check: Indexes of entered texts marked as still to check.

    Returns:
        The catalogue; None if the entered texts change nothing of the working catalogue.

    Raises:
        TranslatorInputError: See ``check_language()``.
    """
    if not values:
        return None
    working = working_catalogue(code)
    entered = _catalogue_with(code, working, values, needs_check)
    for message in _texts(entered):
        if _changes(message, working.get(message.id, message.context)):
            return entered
    return None


def _pad(strings: tuple[str, ...], count: int) -> tuple[str, ...]:
    """Translation forms cut or filled up with empty ones to exactly ``count`` forms."""
    return strings[:count] + ("",) * (count - len(strings))


def _forms(message: Optional[Message], count: int) -> tuple[str, ...]:
    """The translation of a message as exactly ``count`` forms."""
    return _pad(_strings(message), count)


def form_texts(
    code: str, show_all: bool = False, entered: Optional[Catalog] = None
) -> list[FormText]:
    """The texts of the translation form of a language, in the order of the template.

    Shows the texts the working catalogue (see ``working_catalogue()``) does not translate, and
    those the entered texts change; with ``show_all`` every text. The entered texts fill in the
    form.

    Args:
        code: Code of a language a translator may translate into.
        show_all: Whether to show translated texts too, for corrections.
        entered: Texts entered and not saved yet, see ``entered_catalogue()``; None for none.

    Raises:
        TranslatorInputError: See ``check_language()``.
    """
    working = working_catalogue(code)
    plural_forms = working.num_plurals
    rows = []
    for index, text in enumerate(_texts(_read(TEMPLATE_FILE))):
        entry = working.get(text.id)
        unsaved = entered.get(text.id) if entered is not None else None
        changed = _changes(unsaved, entry)
        if not (show_all or changed or not _is_translated(entry)):
            continue
        current = unsaved if changed else entry
        sources = _sources(text)
        rows.append(
            FormText(
                index=index,
                singular=sources[0],
                plural=sources[1] if len(sources) > 1 else None,
                forms=_forms(current, plural_forms if len(sources) > 1 else 1),
                needs_check=current is not None and current.fuzzy and any(_strings(current)),
                placeholders=tuple(sorted(set().union(*map(placeholder_names, sources)))),
                files=tuple(dict.fromkeys(location[0] for location in text.locations)),
                comment="\n".join(text.auto_comments),
            )
        )
    return rows


def _new_catalogue(code: str) -> Catalog:
    """An empty catalogue of a language with the header of the AEOZdash catalogues."""
    now = to_datetime(in_timezone="UTC")
    catalog = Catalog(
        locale=code,
        project="AEOZdash",
        version=__version__,
        msgid_bugs_address="https://github.com/b0661/AEOZ/issues",
        copyright_holder="AEOZ contributors",
        creation_date=now,
        revision_date=now,
        fuzzy=False,
    )
    # No personal data: Babel would fill in its placeholders for empty values
    catalog.last_translator = ""
    catalog.language_team = ""
    catalog.header_comment = (
        f"# {language_name(code)} translation of AEOZdash.\n"
        "# This file is distributed under the same license as the AEOZ project."
    )
    return catalog


def _catalogue_with(
    code: str, base: Catalog, values: dict[int, tuple[str, ...]], needs_check: set[int]
) -> Catalog:
    """A catalogue of every text of the template: the texts of ``base`` with the entered ones.

    An entered text whose placeholders do not fit its English text is fuzzy, with a comment, so
    AEOZdash does not show it.
    """
    catalog = _new_catalogue(code)
    for index, text in enumerate(_texts(_read(TEMPLATE_FILE))):
        sources = _sources(text)
        entry = base.get(text.id)
        fuzzy = entry is not None and entry.fuzzy
        user_comments: list[str] = list(entry.user_comments) if entry is not None else []
        strings = _strings(entry)
        if index in values:
            strings = values[index] if any(values[index]) else ()
            fuzzy = index in needs_check and bool(strings)
            user_comments = [
                comment for comment in user_comments if comment != PLACEHOLDER_MISMATCH_COMMENT
            ]
            if not all(fits_placeholders(sources, form) for form in strings):
                fuzzy = True
                user_comments = [PLACEHOLDER_MISMATCH_COMMENT]
        string: Union[str, tuple[str, ...]]
        if len(sources) > 1:
            string = _pad(strings, catalog.num_plurals)
        else:
            string = strings[0] if strings else ""
        catalog.add(
            text.id,
            string,
            locations=text.locations,
            flags=[flag for flag in text.flags if flag != "fuzzy"] + (["fuzzy"] if fuzzy else []),
            auto_comments=text.auto_comments,
            user_comments=user_comments,
        )
    return catalog


def _po_bytes(catalog: Catalog) -> bytes:
    """A catalogue as a ``.po`` file, written as ``make translations`` writes them."""
    buffer = io.BytesIO()
    write_po(buffer, catalog, width=_WIDTH, include_lineno=False)
    return buffer.getvalue().rstrip(b"\n") + b"\n"


def build_catalogue(
    code: str,
    values: dict[int, tuple[str, ...]],
    needs_check: set[int],
) -> bytes:
    """The catalogue of a language with the texts a translator entered in the form.

    Starts from the working catalogue (the packaged one with the texts of the user) and puts in
    the entered texts. An entered text whose placeholders do not fit its English text is written
    as fuzzy, with a comment, so AEOZdash does not show it.

    Args:
        code: Code of a language a translator may translate into.
        values: Entered translations per form, by the index of the text in the template.
        needs_check: Indexes of entered texts the translator marked as still to check.

    Returns:
        The ``<code>.po`` file.

    Raises:
        TranslatorInputError: See ``check_language()``.
    """
    return _po_bytes(_catalogue_with(code, working_catalogue(code), values, needs_check))


def _user_changes(code: str, catalog: Catalog) -> Catalog:
    """The texts of a catalogue that change the packaged one: the catalogue of the user.

    An empty text changes nothing: the packaged one applies.
    """
    packaged = packaged_catalogue(code)
    changes = _new_catalogue(code)
    for message in _texts(catalog):
        if any(_strings(message)) and _changes(message, packaged.get(message.id, message.context)):
            changes[message.id] = message
    return changes


def _write_atomic(path: Path, content: bytes) -> None:
    """Write a file so that a reader sees the old or the new content, never a part."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def save_user_catalogue(
    code: str, values: dict[int, tuple[str, ...]], needs_check: set[int]
) -> int:
    """Save the texts entered in the form in the catalogue of the user; AEOZdash shows them at once.

    The catalogue keeps the texts it had and gets the entered ones; it holds only texts that
    differ from the packaged catalogue. Without such texts it is removed.

    Args:
        code: Code of a language a translator may translate into.
        values: Entered translations per form, see ``entered_texts()``.
        needs_check: Indexes of entered texts marked as still to check.

    Returns:
        The number of texts in the catalogue of the user.

    Raises:
        TranslatorInputError: See ``check_language()``; or the catalogue cannot be written.
    """
    path = user_catalogue_path(code)
    try:
        # Read, merge and write under one lock: two saves must not drop each other's texts
        with _WRITE_LOCK:
            changes = _user_changes(
                code, _catalogue_with(code, working_catalogue(code), values, needs_check)
            )
            count = len(_texts(changes))
            if count:
                _write_atomic(path, _po_bytes(changes))
            else:
                path.unlink(missing_ok=True)
    except OSError as exc:
        logger.error("Translation catalogue {} cannot be saved: {}", path, exc)
        raise TranslatorInputError(
            N_("The translation cannot be saved in {path}: {error}"), path=path, error=exc
        ) from exc
    finally:
        CATALOGUES.changed()
    logger.info("Saved {} texts of the user in translation catalogue {}", count, path)
    return count


def import_user_catalogue(content: bytes) -> tuple[str, int]:
    """Save the texts of an imported catalogue in the catalogue of the user.

    The texts of the file replace those of the user; the other texts of the user are kept.
    Texts the template does not have are ignored.

    Args:
        content: The imported ``.po`` file.

    Returns:
        The language of the file and the number of texts in the catalogue of the user.

    Raises:
        TranslatorInputError: See ``read_uploaded_catalogue()`` and ``save_user_catalogue()``.
    """
    code, catalog = read_uploaded_catalogue(content)
    values: dict[int, tuple[str, ...]] = {}
    needs_check: set[int] = set()
    for index, text in enumerate(_texts(_read(TEMPLATE_FILE))):
        entry = catalog.get(text.id)
        # An empty text of the file changes nothing: the saved text of the user is kept
        if entry is None or not any(_strings(entry)):
            continue
        values[index] = _strings(entry)
        if entry.fuzzy:
            needs_check.add(index)
    return code, save_user_catalogue(code, values, needs_check)


def delete_user_catalogue(code: str) -> bool:
    """Remove the catalogue of the user for a language; the packaged texts apply again at once.

    Args:
        code: Code of a language a translator may translate into.

    Returns:
        Whether there was a catalogue to remove.

    Raises:
        TranslatorInputError: See ``check_language()``; or the catalogue cannot be removed.
    """
    check_language(code)
    path = user_catalogue_path(code)
    try:
        with _WRITE_LOCK:
            existed = path.exists()
            path.unlink(missing_ok=True)
    except OSError as exc:
        logger.error("Translation catalogue {} cannot be removed: {}", path, exc)
        raise TranslatorInputError(
            N_("The translation cannot be removed from {path}: {error}"), path=path, error=exc
        ) from exc
    finally:
        CATALOGUES.changed()
    return existed
