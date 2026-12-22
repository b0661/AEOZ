"""How far each shipped language of AEOZdash is translated, for the Admin page (#78).

Reads the packaged template ``aeozdash.pot`` and the catalogues ``<code>.po`` on every call: they
are small, and the Admin page is rarely opened. A text counts as translated with the same rule
AEOZdash shows it by: its translation is not empty and not fuzzy, for a plural text in every form
(ADR 0021).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import read_po

from aeoz.applications.aeozdash.translation import (
    CATALOGUES,
    SOURCE_LANGUAGE,
    TEMPLATE_FILE,
    TRANSLATIONS_DIRECTORY,
    language_name,
)


@dataclass(frozen=True)
class LanguageCoverage:
    """How far one language is translated.

    Attributes:
        code: ISO 639 language code, e.g. ``de``.
        name: Name of the language in the language itself, e.g. ``Deutsch``.
        total: Number of texts to translate.
        translated: Number of texts with a translation AEOZdash shows.
        fuzzy: Number of texts with a guessed translation that still needs a check.
    """

    code: str
    name: str
    total: int
    translated: int
    fuzzy: int

    @property
    def percent(self) -> int:
        """Share of translated texts, rounded down to whole percent; 100 for no texts."""
        return 100 * self.translated // self.total if self.total else 100


@dataclass(frozen=True)
class MissingText:
    """A text a language has no translation for yet.

    Attributes:
        singular: English text, the singular of a plural text.
        plural: English plural, None for a text without plural forms.
        guess: The guessed translation of a fuzzy text, its forms joined by " / "; None if
            there is none.
        files: Source files that use the text.
        comment: Comment for translators, empty if there is none.
    """

    singular: str
    plural: Optional[str]
    guess: Optional[str]
    files: tuple[str, ...]
    comment: str


def catalogue_files() -> dict[str, Path]:
    """The files translators can download, by file name: the template and every catalogue.

    Returns:
        ``aeozdash.pot`` and ``<code>.po`` of every shipped language.
    """
    files = {TEMPLATE_FILE.name: TEMPLATE_FILE}
    for code in sorted(CATALOGUES):
        path = TRANSLATIONS_DIRECTORY / f"{code}.po"
        files[path.name] = path
    return files


def _read(path: Path, locale: Optional[str] = None) -> Catalog:
    """Read a template or catalogue."""
    with path.open("rb") as file:
        return read_po(file, locale=locale)


def _texts(catalog: Catalog) -> list[Message]:
    """The texts of a template or catalogue, without its header."""
    return [message for message in catalog if message.id]


def _is_translated(message: Optional[Message]) -> bool:
    """Whether AEOZdash shows a translation of a text: not empty, every form, not fuzzy."""
    if message is None or message.fuzzy:
        return False
    if isinstance(message.string, (tuple, list)):
        return bool(message.string) and all(message.string)
    return bool(message.string)


def _guess(message: Optional[Message]) -> Optional[str]:
    """The guessed translation of a fuzzy text, None if there is none."""
    if message is None or not message.fuzzy:
        return None
    forms = message.string if isinstance(message.string, (tuple, list)) else (message.string,)
    guess = " / ".join(form for form in forms if form)
    return guess or None


def language_coverage() -> list[LanguageCoverage]:
    """How far each shipped language is translated, English first as the source language.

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
    for code in sorted(CATALOGUES):
        catalog = _read(TRANSLATIONS_DIRECTORY / f"{code}.po", code)
        entries = [catalog.get(text.id) for text in texts]
        coverage.append(
            LanguageCoverage(
                code=code,
                name=language_name(code),
                total=total,
                translated=sum(_is_translated(entry) for entry in entries),
                fuzzy=sum(entry is not None and entry.fuzzy for entry in entries),
            )
        )
    return coverage


def missing_texts(code: str) -> list[MissingText]:
    """The texts a shipped language has no translation for, in the order of the template.

    Args:
        code: Language code of a shipped language.

    Returns:
        The untranslated and fuzzy texts; empty for the source language.

    Raises:
        ValueError: The language is not shipped.
    """
    if code == SOURCE_LANGUAGE:
        return []
    if code not in CATALOGUES:
        raise ValueError(f"Language '{code}' is not shipped")
    catalog = _read(TRANSLATIONS_DIRECTORY / f"{code}.po", code)
    missing = []
    for text in _texts(_read(TEMPLATE_FILE)):
        entry = catalog.get(text.id)
        if _is_translated(entry):
            continue
        if isinstance(text.id, (tuple, list)):
            singular, plural = str(text.id[0]), str(text.id[1])
        else:
            singular, plural = text.id, None
        missing.append(
            MissingText(
                singular=singular,
                plural=plural,
                guess=_guess(entry),
                files=tuple(dict.fromkeys(location[0] for location in text.locations)),
                comment="\n".join(text.auto_comments),
            )
        )
    return missing
