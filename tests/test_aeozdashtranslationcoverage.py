"""Tests for the translation coverage and the catalogue downloads of AEOZdash."""

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import read_po, write_po

from aeoz.applications.aeozdash import translationcoverage
from aeoz.applications.aeozdash.translation import (
    TEMPLATE_FILE,
    TRANSLATIONS_DIRECTORY,
    catalogue_codes,
)
from aeoz.applications.aeozdash.translationcoverage import (
    PLACEHOLDER_MISMATCH_COMMENT,
    UPLOAD_MAX_BYTES,
    FormText,
    LanguageCoverage,
    TranslatorInputError,
    build_catalogue,
    catalogue_files,
    check_language,
    delete_user_catalogue,
    entered_catalogue,
    entered_texts,
    fits_placeholders,
    form_texts,
    import_user_catalogue,
    language_coverage,
    read_uploaded_catalogue,
    read_user_catalogue,
    save_user_catalogue,
    user_catalogue_path,
)
from aeoz.core.version import __version__

PLURAL = ("{n} item", "{n} items")


def _entry(catalog: Catalog, message_id: str) -> Message:
    """The entry of a text in a catalogue, which must be there."""
    entry = catalog.get(message_id)
    assert entry is not None
    return entry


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


def _row(**changes: object) -> FormText:
    """A row of the French form of the ``catalogues`` fixture, with changes."""
    rows = {
        "Save": FormText(0, "Save", None, ("Enregistrer",), False, (), ("admin.py",), ""),
        "Delete": FormText(
            1, "Delete", None, ("Effacer",), True, (), ("admin.py", "profile.py"), "A button"
        ),
        "Cancel": FormText(2, "Cancel", None, ("",), False, (), ("wizard.py",), ""),
        "{n} item": FormText(
            3, "{n} item", "{n} items", ("{n} élément", "", ""), False, ("n",), ("plan.py",), ""
        ),
    }
    row = rows[str(changes.pop("singular"))]
    return FormText(**{**row.__dict__, **changes})


def _parse(content: bytes) -> Catalog:
    return read_po(io.BytesIO(content), locale="fr")


class TestFitsPlaceholders:
    @pytest.mark.parametrize(
        ("sources", "translation", "fits"),
        [
            (("Can not set {key}: {error}",), "{key} kann nicht gesetzt werden: {error}", True),
            (("Can not set {key}: {error}",), "{key} kann nicht gesetzt werden", False),
            (("Can not set {key}: {error}",), "{schlüssel}: {error}", False),
            (("Speed {value:.1f}",), "Tempo {value:.1f}", True),
            (("{n} item", "{n} items"), "ein Element", True),
            (("{n} item", "{n} items"), "{n} Elemente", True),
            (("{n} of {total}", "{n} of {total}"), "eins", False),
            (("Save",), "", True),
        ],
    )
    def test_rule(self, sources: tuple[str, ...], translation: str, fits: bool) -> None:
        assert fits_placeholders(sources, translation) is fits


class TestCheckLanguage:
    def test_known_language(self) -> None:
        assert check_language("fr") == "fr"

    @pytest.mark.parametrize("code", ["en", "FR", "fr-CA", "xx", "", "../de"])
    def test_refused(self, code: str) -> None:
        with pytest.raises(TranslatorInputError):
            check_language(code)

    def test_error_carries_its_template(self) -> None:
        with pytest.raises(TranslatorInputError) as info:
            check_language("xx")

        assert info.value.template == "'{code}' is no known language."
        assert info.value.values == {"code": "xx"}
        assert str(info.value) == "'xx' is no known language."


class TestFormTexts:
    def test_untranslated_fuzzy_and_incomplete_plural_texts(self, catalogues: Path) -> None:
        assert form_texts("fr") == [
            _row(singular="Delete"),
            _row(singular="Cancel"),
            _row(singular="{n} item"),
        ]

    def test_all_texts(self, catalogues: Path) -> None:
        assert [text.singular for text in form_texts("fr", show_all=True)] == [
            "Save",
            "Delete",
            "Cancel",
            "{n} item",
        ]

    def test_new_language_has_every_text_empty(self, catalogues: Path) -> None:
        texts = form_texts("pl")

        assert len(texts) == 4
        assert texts[3].forms == ("", "", "")  # Polish has three plural forms
        assert all(not any(text.forms) for text in texts)

    def test_entered_texts_fill_in_and_add_their_changes(self, catalogues: Path) -> None:
        entered = Catalog(locale="fr")
        entered.add("Save", "Sauvegarder")
        entered.add("Cancel", "Annuler")

        texts = form_texts("fr", entered=entered)

        assert [(text.singular, text.forms) for text in texts] == [
            ("Save", ("Sauvegarder",)),
            ("Delete", ("Effacer",)),
            ("Cancel", ("Annuler",)),
            ("{n} item", ("{n} élément", "", "")),
        ]

    def test_long_texts_are_multiline(self) -> None:
        assert FormText(0, "a\nb", None, ("",), False, (), (), "").multiline
        assert FormText(0, "x" * 81, None, ("",), False, (), (), "").multiline
        assert not FormText(0, "Save", None, ("",), False, (), (), "").multiline


class TestEnteredTexts:
    def test_forms_checks_and_line_breaks(self, catalogues: Path) -> None:
        values, needs_check = entered_texts(
            [
                ("t3_0", "{n} élément"),
                ("t3_2", "{n} d'éléments"),
                ("t2_0", "Deux\r\nlignes"),
                ("t2_check", "on"),
                ("entered_language", "fr"),
            ]
        )

        assert values == {3: ("{n} élément", "", "{n} d'éléments"), 2: ("Deux\nlignes",)}
        assert needs_check == {2}

    @pytest.mark.parametrize("name", ["t4_0", "t99999_0", "t0_6", "t0_999999999", "t1_x"])
    def test_texts_and_forms_the_template_lacks_are_ignored(
        self, catalogues: Path, name: str
    ) -> None:
        assert entered_texts([(name, "x")]) == ({}, set())


class TestEnteredCatalogue:
    def test_unchanged_form_is_nothing_entered(self, catalogues: Path) -> None:
        # The form as shown: the guess still marked, the missing texts empty
        values = {1: ("Effacer",), 2: ("",), 3: ("{n} élément", "", "")}

        assert entered_catalogue("fr", values, {1}) is None

    def test_changed_form(self, catalogues: Path) -> None:
        entered = entered_catalogue("fr", {1: ("Effacer",), 2: ("Annuler",)}, set())

        assert entered is not None
        assert not _entry(entered, "Delete").fuzzy  # the guess was confirmed
        assert _entry(entered, "Cancel").string == "Annuler"


class TestReadUploadedCatalogue:
    def test_language_from_the_header(self, catalogues: Path) -> None:
        code, catalog = read_uploaded_catalogue((catalogues / "fr.po").read_bytes())

        assert code == "fr"
        assert _entry(catalog, "Save").string == "Enregistrer"

    def test_region_is_dropped(self, catalogues: Path) -> None:
        content = (catalogues / "fr.po").read_bytes().replace(b"Language: fr", b"Language: fr_CA")

        assert read_uploaded_catalogue(content)[0] == "fr"

    @pytest.mark.parametrize(
        "content",
        [
            b"",
            b"x" * (UPLOAD_MAX_BYTES + 1),
            b'msgid "Save"\nmsgstr "Enregistrer"\n',  # no language in the header
            b'msgid "unterminated\n',
        ],
    )
    def test_refused(self, catalogues: Path, content: bytes) -> None:
        with pytest.raises(TranslatorInputError):
            read_uploaded_catalogue(content)


class TestBuildCatalogue:
    def test_entered_texts_replace_the_packaged_ones(self, catalogues: Path) -> None:
        catalog = _parse(
            build_catalogue(
                "fr", {2: ("Annuler",), 3: ("{n} élément", "{n} éléments", "{n} d'éléments")}, set()
            )
        )

        assert _entry(catalog, "Save").string == "Enregistrer"  # not in the form: packaged
        assert _entry(catalog, "Cancel").string == "Annuler"
        assert _entry(catalog, "{n} item").string == (
            "{n} élément",
            "{n} éléments",
            "{n} d'éléments",
        )
        assert _entry(catalog, "Delete").fuzzy  # still the packaged guess

    def test_needs_check_and_cleared_texts(self, catalogues: Path) -> None:
        catalog = _parse(build_catalogue("fr", {1: ("",), 2: ("Annuler",)}, {1, 2}))

        assert _entry(catalog, "Delete").string == ""
        assert not _entry(catalog, "Delete").fuzzy
        assert _entry(catalog, "Cancel").fuzzy

    def test_placeholder_mismatch_is_fuzzy_with_a_comment(self, catalogues: Path) -> None:
        catalog = _parse(build_catalogue("fr", {3: ("élément", "éléments", "")}, set()))
        entry = _entry(catalog, "{n} item")

        assert not entry.fuzzy  # a plural form may name its number in words
        catalog = _parse(build_catalogue("fr", {3: ("{total} élément", "", "")}, set()))
        entry = _entry(catalog, "{n} item")

        assert entry.fuzzy
        assert PLACEHOLDER_MISMATCH_COMMENT in entry.user_comments

    def test_header_has_no_personal_data(self, catalogues: Path) -> None:
        content = build_catalogue("fr", {}, set())
        catalog = _parse(content)

        assert catalog.locale is not None and str(catalog.locale) == "fr"
        assert catalog.num_plurals == 3
        assert b'"Project-Id-Version: AEOZdash ' + __version__.encode() + b'\\n"' in content
        assert b'"Last-Translator: \\n"' in content
        assert b'"Language-Team: \\n"' in content

    def test_new_language(self, catalogues: Path) -> None:
        catalog = read_po(io.BytesIO(build_catalogue("pl", {2: ("Anuluj",)}, set())), locale="pl")

        assert _entry(catalog, "Cancel").string == "Anuluj"
        assert _entry(catalog, "Save").string == ""


class TestCatalogueFiles:
    def test_template_and_shipped_catalogues(self) -> None:
        files = catalogue_files()

        assert files["aeozdash.pot"] == TEMPLATE_FILE
        assert set(files) == {"aeozdash.pot"} | {
            f"{code}.po" for code in catalogue_codes(TRANSLATIONS_DIRECTORY)
        }
        assert all(path.is_file() for path in files.values())


class TestUserCatalogue:
    """Saving keeps the texts that differ from the packaged catalogue, in the user data directory."""

    def test_save_keeps_only_changes(self, catalogues: Path) -> None:
        # "Save" as packaged, "Delete" confirmed, "Cancel" new, the plural left as it is
        count = save_user_catalogue(
            "fr", {0: ("Enregistrer",), 1: ("Effacer",), 2: ("Annuler",)}, set()
        )

        user = read_user_catalogue("fr")
        assert count == 2 and user is not None
        assert [message.id for message in user if message.id] == ["Delete", "Cancel"]
        assert not _entry(user, "Delete").fuzzy

    def test_save_adds_to_the_saved_texts(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())
        save_user_catalogue("fr", {0: ("Sauver",)}, {0})

        user = read_user_catalogue("fr")
        assert user is not None
        assert _entry(user, "Cancel").string == "Annuler"
        assert _entry(user, "Save").string == "Sauver" and _entry(user, "Save").fuzzy

    def test_saved_texts_fill_in_the_form(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())

        assert "Cancel" not in [text.singular for text in form_texts("fr")]
        assert ("Annuler",) in [text.forms for text in form_texts("fr", show_all=True)]
        # Unchanged, the saved texts are nothing entered
        assert entered_catalogue("fr", {2: ("Annuler",)}, set()) is None

    def test_save_without_changes_removes_the_file(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())
        assert user_catalogue_path("fr").is_file()

        assert save_user_catalogue("fr", {2: ("",)}, set()) == 0
        assert not user_catalogue_path("fr").exists()

    def test_coverage_counts_what_is_shown(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {1: ("Effacer",), 2: ("Annuler",)}, set())
        save_user_catalogue("pl", {0: ("Zapisz",)}, set())

        assert language_coverage()[1:] == [
            LanguageCoverage("fr", "Français", 4, translated=3, fuzzy=0, changed=2),
            LanguageCoverage("pl", "polski".capitalize(), 4, 1, 0, changed=1, packaged=False),
        ]

    def test_import_keeps_the_other_saved_texts(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())
        imported = Catalog(locale="fr")
        imported.add("Save", "Sauver")
        imported.add("Cancel", "")  # empty in the file: the saved text is kept
        imported.add("Unknown", "Inconnu")
        buffer = io.BytesIO()
        write_po(buffer, imported)

        assert import_user_catalogue(buffer.getvalue()) == ("fr", 2)
        user = read_user_catalogue("fr")
        assert user is not None
        assert _entry(user, "Save").string == "Sauver"
        assert _entry(user, "Cancel").string == "Annuler"
        assert user.get("Unknown") is None

    def test_delete(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())

        assert delete_user_catalogue("fr")
        assert not delete_user_catalogue("fr")
        assert read_user_catalogue("fr") is None

    def test_download_holds_the_saved_texts(self, catalogues: Path) -> None:
        save_user_catalogue("fr", {2: ("Annuler",)}, set())

        catalog = _parse(build_catalogue("fr", {}, set()))
        assert _entry(catalog, "Cancel").string == "Annuler"
        assert _entry(catalog, "Save").string == "Enregistrer"

    def test_concurrent_saves_keep_each_others_texts(self, catalogues: Path) -> None:
        texts = [(0, "Sauver"), (1, "Supprimer"), (2, "Annuler")] * 4
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(
                pool.map(
                    lambda item: save_user_catalogue("fr", {item[0]: (item[1],)}, set()), texts
                )
            )

        user = read_user_catalogue("fr")
        assert user is not None
        assert [_entry(user, text).string for text in ("Save", "Delete", "Cancel")] == [
            "Sauver",
            "Supprimer",
            "Annuler",
        ]
