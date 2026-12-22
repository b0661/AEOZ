#!/usr/bin/env python3
"""Update the translation catalogues of AEOZdash from the marked texts (``make translations``).

Extracts the texts marked with ``tr()``, ``trn()`` and ``N_()`` from AEOZdash and from the
readiness checks into the template ``aeozdash.pot``, then updates every ``<code>.po`` from it:
new texts are added untranslated (or as fuzzy guesses from similar ones), texts no longer in the
code are dropped. A file is only rewritten when its entries changed, so its dates stay put
otherwise.

The tests use the same functions to check that the template and the catalogues are up to date
(ADR 0021).
"""

import argparse
import io
import re
import sys
from collections.abc import Iterable
from pathlib import Path

from babel import UnknownLocaleError
from babel.messages.catalog import Catalog
from babel.messages.extract import extract_from_file
from babel.messages.pofile import read_po, write_po

from aeoz.utils.datetimeutil import to_datetime

REPOSITORY = Path(__file__).resolve().parents[1]
SOURCE_DIRECTORY = REPOSITORY / "src"

#: Directory of the catalogues, see ``aeoz.applications.aeozdash.translation``.
TRANSLATIONS_DIRECTORY = SOURCE_DIRECTORY / "aeoz" / "applications" / "aeozdash" / "translations"
TEMPLATE_FILE = TRANSLATIONS_DIRECTORY / "aeozdash.pot"

#: Files with marked texts: AEOZdash and the readiness checks it shows.
SOURCE_GLOBS = (
    "aeoz/applications/aeozdash/**/*.py",
    "aeoz/config/readiness.py",
)

#: Marker functions and the positions of their message arguments.
KEYWORDS: dict[str, tuple[int, ...]] = {"tr": (1,), "trn": (1, 2), "N_": (1,)}

#: Comments above a marked text that the extraction passes to the translators.
COMMENT_TAGS = ("Translators:",)

#: Line width of the written catalogues. Locations name the file only, not the line, so the
#: files change only when a text changes or moves to another file.
WIDTH = 100


def source_files() -> list[Path]:
    """Files to extract the marked texts from, in a stable order."""
    return sorted({path for pattern in SOURCE_GLOBS for path in SOURCE_DIRECTORY.glob(pattern)})


def new_catalog(locale: str | None = None) -> Catalog:
    """An empty catalogue with the header of AEOZdash, created now.

    Args:
        locale: Language code of a catalogue; None for the template.
    """
    now = to_datetime(in_timezone="UTC")
    return Catalog(
        locale=locale,
        project="AEOZdash",
        msgid_bugs_address="https://github.com/b0661/AEOZ/issues",
        copyright_holder="AEOZ contributors",
        creation_date=now,
        revision_date=now,
        fuzzy=False,
    )


def extract_template(files: Iterable[Path] | None = None) -> Catalog:
    """Extract the marked texts into a template.

    Args:
        files: Files to extract from; default ``source_files()``.

    Returns:
        The template, with the locations of each text and the comments for the translators.
        A text with placeholders is flagged ``python-brace-format``.
    """
    template = new_catalog()
    for path in source_files() if files is None else files:
        location = path.relative_to(SOURCE_DIRECTORY).as_posix()
        for lineno, message, comments, context in extract_from_file(
            "python",
            str(path),
            keywords=KEYWORDS,
            comment_tags=COMMENT_TAGS,
            strip_comment_tags=True,
        ):
            text = message if isinstance(message, str) else "".join(message)
            template.add(
                message,
                locations=[(location, lineno)],
                auto_comments=comments,
                context=context,
                flags=("python-brace-format",) if "{" in text else (),
            )
    return template


def read_catalog(path: Path, locale: str | None = None) -> Catalog:
    """Read a template or catalogue file.

    Args:
        path: The ``.pot`` or ``.po`` file.
        locale: Language code of a catalogue; None for the template.
    """
    with path.open("rb") as file:
        return read_po(file, locale=locale)


def render(catalog: Catalog) -> bytes:
    """A template or catalogue as written to its file, without obsolete entries."""
    buffer = io.BytesIO()
    write_po(
        buffer,
        catalog,
        width=WIDTH,
        ignore_obsolete=True,
        include_previous=False,
        include_lineno=False,
    )
    # One newline at the end, as the end-of-file hook wants it
    return buffer.getvalue().rstrip(b"\n") + b"\n"


def entries(catalog: Catalog) -> bytes:
    """A template or catalogue as written, without its header: what the comparison looks at."""
    buffer = io.BytesIO()
    write_po(
        buffer,
        catalog,
        width=WIDTH,
        ignore_obsolete=True,
        include_lineno=False,
        omit_header=True,
    )
    return buffer.getvalue()


def updated_catalog(path: Path, template: Catalog) -> Catalog:
    """A catalogue updated from the template: new texts added, texts not in it dropped.

    Args:
        path: The ``<code>.po`` file.
        template: The extracted template.
    """
    catalog = read_catalog(path, locale=path.stem)
    catalog.update(template, update_header_comment=False)
    return catalog


def write_if_changed(path: Path, catalog: Catalog) -> bool:
    """Write a template or catalogue if its entries differ from the file.

    Returns:
        Whether the file was written.
    """
    if path.exists():
        locale = None if path.suffix == ".pot" else path.stem
        if entries(read_catalog(path, locale)) == entries(catalog):
            return False
        if locale is not None:
            catalog.revision_date = to_datetime(in_timezone="UTC")
    path.write_bytes(render(catalog))
    return True


def init_catalog(locale: str, template: Catalog) -> Catalog:
    """A new, untranslated catalogue of a language from the template.

    Args:
        locale: ISO 639 language code, e.g. ``fr``.
        template: The extracted template.

    Raises:
        ValueError: If the code is no lowercase language code.
        UnknownLocaleError: If Babel does not know the language.
    """
    if not re.fullmatch(r"[a-z]{2,3}", locale):
        raise ValueError(f"{locale!r} is no lowercase ISO 639 language code, e.g. 'fr'")
    catalog = new_catalog(locale)
    catalog.update(template)
    return catalog


def main(argv: list[str] | None = None) -> int:
    """Update ``aeozdash.pot`` and every ``<code>.po``; print the files written."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--init",
        metavar="CODE",
        help="also start the catalogue of a new language, e.g. --init fr",
    )
    args = parser.parse_args(argv)
    template = extract_template()
    if args.init:
        path = TRANSLATIONS_DIRECTORY / f"{args.init}.po"
        if path.exists():
            parser.error(f"{path.relative_to(REPOSITORY)} exists already")
        try:
            catalog = init_catalog(args.init, template)
        except (ValueError, UnknownLocaleError) as exc:
            parser.error(f"Cannot start the catalogue of {args.init!r}: {exc}")
        path.write_bytes(render(catalog))
        print(f"Created {path.relative_to(REPOSITORY)}")
    if write_if_changed(TEMPLATE_FILE, template):
        print(f"Updated {TEMPLATE_FILE.relative_to(REPOSITORY)}")
    for path in sorted(TRANSLATIONS_DIRECTORY.glob("*.po")):
        if write_if_changed(path, updated_catalog(path, template)):
            print(f"Updated {path.relative_to(REPOSITORY)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
