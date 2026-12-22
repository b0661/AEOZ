"""Tests for the translation coverage of AEOZdash, shown on the Admin page."""

from pathlib import Path

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po

from aeoz.applications.aeozdash import translationcoverage
from aeoz.applications.aeozdash.translation import CATALOGUES, TEMPLATE_FILE
from aeoz.applications.aeozdash.translationcoverage import (
    LanguageCoverage,
    MissingText,
    catalogue_files,
    language_coverage,
    missing_texts,
)

PLURAL = ("{n} item", "{n} items")


def _write(path: Path, catalog: Catalog) -> None:
    with path.open("wb") as file:
        write_po(file, catalog)


@pytest.fixture
def catalogues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A template with four texts and a French catalogue that translates one of them."""
    template = Catalog()
    template.add("Save", locations=[("admin.py", 0)])
    template.add(
        "Delete", locations=[("admin.py", 0), ("profile.py", 0)], auto_comments=["A button"]
    )
    template.add("Cancel", locations=[("wizard.py", 0)])
    template.add(PLURAL, locations=[("plan.py", 0)])
    _write(tmp_path / "aeozdash.pot", template)

    french = Catalog(locale="fr")
    french.add("Save", "Enregistrer")
    french.add("Delete", "Effacer", flags=["fuzzy"])
    french.add("Cancel", "")
    french.add(PLURAL, ("{n} élément", "", ""))
    _write(tmp_path / "fr.po", french)

    monkeypatch.setattr(translationcoverage, "TRANSLATIONS_DIRECTORY", tmp_path)
    monkeypatch.setattr(translationcoverage, "TEMPLATE_FILE", tmp_path / "aeozdash.pot")
    monkeypatch.setattr(translationcoverage, "CATALOGUES", {"fr": object()})
    return tmp_path


class TestLanguageCoverage:
    def test_counts_only_shown_translations(self, catalogues: Path) -> None:
        assert language_coverage() == [
            LanguageCoverage(code="en", name="English", total=4, translated=4, fuzzy=0),
            LanguageCoverage(code="fr", name="Français", total=4, translated=1, fuzzy=1),
        ]

    def test_percent_is_rounded_down(self) -> None:
        assert LanguageCoverage("fr", "Français", 3, 2, 0).percent == 66

    def test_percent_without_texts(self) -> None:
        assert LanguageCoverage("fr", "Français", 0, 0, 0).percent == 100

    def test_shipped_german_is_complete(self) -> None:
        german = next(entry for entry in language_coverage() if entry.code == "de")

        assert german.translated == german.total > 0
        assert german.fuzzy == 0


class TestMissingTexts:
    def test_untranslated_fuzzy_and_incomplete_plural_texts(self, catalogues: Path) -> None:
        assert missing_texts("fr") == [
            MissingText(
                singular="Delete",
                plural=None,
                guess="Effacer",
                files=("admin.py", "profile.py"),
                comment="A button",
            ),
            MissingText(singular="Cancel", plural=None, guess=None, files=("wizard.py",), comment=""),
            MissingText(
                singular="{n} item", plural="{n} items", guess=None, files=("plan.py",), comment=""
            ),
        ]

    def test_source_language_misses_nothing(self, catalogues: Path) -> None:
        assert missing_texts("en") == []

    def test_language_not_shipped(self, catalogues: Path) -> None:
        with pytest.raises(ValueError, match="not shipped"):
            missing_texts("xx")


class TestCatalogueFiles:
    def test_template_and_shipped_catalogues(self) -> None:
        files = catalogue_files()

        assert files["aeozdash.pot"] == TEMPLATE_FILE
        assert set(files) == {"aeozdash.pot"} | {f"{code}.po" for code in CATALOGUES}
        assert all(path.is_file() for path in files.values())
