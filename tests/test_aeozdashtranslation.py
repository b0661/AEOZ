"""Tests of the display language of AEOZdash and its translation catalogues (ADR 0021)."""

import importlib.util
import io
from pathlib import Path
from types import ModuleType

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from aeoz.applications.aeozdash import translation
from aeoz.applications.aeozdash.translation import (
    COOKIE_NAME,
    TRANSLATIONS_DIRECTORY,
    LanguageMiddleware,
    catalogue_codes,
    display_language,
    language_name,
    load_catalogues,
    preferred_language,
    tr,
    trn,
    using_display_language,
)
from aeoz.applications.aeozdash.translationcoverage import fits_placeholders


def _load_script() -> ModuleType:
    """Load the script of make translations from its source file.

    Raises:
        ImportError: If the module cannot be loaded.
    """
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "update_translations.py"
    spec = importlib.util.spec_from_file_location("update_translations", script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load the script from {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


update_translations = _load_script()
# Placeholders of a text, e.g. {"device_id"} for "{device_id} is offline."
def _write_catalogue(directory: Path, code: str, *messages: tuple[object, object, bool]) -> None:
    """Write a catalogue of (id, translation, fuzzy) entries."""
    catalog = Catalog(locale=code)
    for message_id, string, fuzzy in messages:
        catalog.add(message_id, string, flags=("fuzzy",) if fuzzy else ())  # type: ignore[arg-type]
    buffer = io.BytesIO()
    write_po(buffer, catalog)
    (directory / f"{code}.po").write_bytes(buffer.getvalue())


@pytest.fixture
def french(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ship a small French catalogue instead of the packaged ones."""
    _write_catalogue(
        tmp_path,
        "fr",
        ("Apply", "Appliquer", False),
        ("{device_id} is offline.", "{device_id} est hors ligne.", False),
        ("{name} is broken.", "{nom} est cassé.", False),
        ("Fuzzy", "Flou", True),
        ("Untranslated", "", False),
        (
            ("{n} device", "{n} devices"),
            ("{n} appareil", "{n} d’appareils", "{n} appareils"),
            False,
        ),
    )
    monkeypatch.setattr(translation, "CATALOGUES", translation.Catalogues(tmp_path))


class TestLanguageName:
    @pytest.mark.parametrize(
        "code, name", [("de", "Deutsch"), ("fr", "Français"), ("en", "English"), ("xx", "xx")]
    )
    def test_in_its_own_language(self, code: str, name: str) -> None:
        assert language_name(code) == name


class TestLoadCatalogues:
    def test_files_not_named_by_a_language_are_skipped(self, tmp_path: Path) -> None:
        for code in ("fr", "xx", "de_AT", "en"):
            _write_catalogue(tmp_path, code, ("Apply", "x", False))
        assert list(load_catalogues(tmp_path)) == ["fr"]

    def test_user_texts_win_per_text_where_shown(self, tmp_path: Path) -> None:
        packaged, user = tmp_path / "packaged", tmp_path / "user"
        packaged.mkdir()
        user.mkdir()
        _write_catalogue(
            packaged, "fr", ("Apply", "Appliquer", False), ("Cancel", "Annuler", False)
        )
        _write_catalogue(
            user,
            "fr",
            ("Apply", "Valider", False),  # shown: wins
            ("Cancel", "Abandonner", True),  # needs a check: the packaged text applies
            ("Close", "Fermer", False),  # not packaged: added
        )

        french = load_catalogues(packaged, user)["fr"]

        assert french.gettext("Apply") == "Valider"
        assert french.gettext("Cancel") == "Annuler"
        assert french.gettext("Close") == "Fermer"

    def test_user_catalogue_adds_a_language(self, tmp_path: Path) -> None:
        _write_catalogue(tmp_path, "pl", ("Apply", "Zastosuj", False))

        assert load_catalogues(tmp_path / "none", tmp_path)["pl"].gettext("Apply") == "Zastosuj"

    def test_unreadable_user_catalogue_is_skipped(self, tmp_path: Path) -> None:
        packaged, user = tmp_path / "packaged", tmp_path / "user"
        packaged.mkdir()
        user.mkdir()
        _write_catalogue(packaged, "fr", ("Apply", "Appliquer", False))
        (user / "fr.po").write_bytes(b'msgid "Apply"\nmsgstr "unterminated\n\xff')

        assert load_catalogues(packaged, user)["fr"].gettext("Apply") == "Appliquer"


class TestUserCatalogues:
    """The catalogues of the user, in the user data directory of AEOZdash, apply at once."""

    def test_change_by_hand_applies_after_the_recheck(
        self, french: None, aeozdash_user_data_directory: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = [100.0]
        monkeypatch.setattr(translation.time, "monotonic", lambda: clock[0])
        with using_display_language("fr"):
            assert tr("Apply") == "Appliquer"
            directory = aeozdash_user_data_directory / "translations"
            directory.mkdir(parents=True)
            _write_catalogue(directory, "fr", ("Apply", "Valider", False))

            clock[0] += translation.USER_CATALOGUE_RECHECK_S / 2
            assert tr("Apply") == "Appliquer"
            clock[0] += translation.USER_CATALOGUE_RECHECK_S
            assert tr("Apply") == "Valider"

    def test_changed_applies_at_once(self, french: None, aeozdash_user_data_directory: Path) -> None:
        with using_display_language("fr"):
            assert tr("Apply") == "Appliquer"
            directory = aeozdash_user_data_directory / "translations"
            directory.mkdir(parents=True)
            _write_catalogue(directory, "pl", ("Apply", "Zastosuj", False))
            translation.CATALOGUES.changed()

            assert "pl" in translation.languages()
            assert preferred_language("pl", "") == "pl"


class TestTr:
    def test_english_without_catalogue(self) -> None:
        with using_display_language("en"):
            assert tr("{device_id} is offline.", device_id="bat1") == "bat1 is offline."

    def test_translated(self, french: None) -> None:
        with using_display_language("fr"):
            assert tr("Apply") == "Appliquer"
            assert tr("{device_id} is offline.", device_id="bat1") == "bat1 est hors ligne."

    @pytest.mark.parametrize("text", ["Fuzzy", "Untranslated", "Not in the catalogue"])
    def test_missing_translations_are_english(self, french: None, text: str) -> None:
        with using_display_language("fr"):
            assert tr(text) == text

    def test_translation_with_wrong_placeholders_is_english(self, french: None) -> None:
        with using_display_language("fr"):
            assert tr("{name} is broken.", name="bat1") == "bat1 is broken."

    def test_text_without_values_keeps_its_braces(self) -> None:
        assert tr("JSON {like} this") == "JSON {like} this"

    def test_language_is_only_set_inside_the_block(self) -> None:
        with using_display_language("de"):
            assert display_language() == "de"
        assert display_language() == "en"


class TestTrn:
    @pytest.mark.parametrize(
        "language, n, text",
        [
            ("en", 1, "1 device"),
            ("en", 2, "2 devices"),
            ("fr", 1, "1 appareil"),
            ("fr", 3, "3 appareils"),
            ("fr", 1000000, "1000000 d’appareils"),
        ],
    )
    def test_plural(self, french: None, language: str, n: int, text: str) -> None:
        with using_display_language(language):
            assert trn("{n} device", "{n} devices", n) == text


class TestPreferredLanguage:
    @pytest.mark.parametrize(
        "cookie, accept_language, language",
        [
            ("de", "en", "de"),  # the chosen language wins
            ("xx", "de", "de"),  # a language that is not shipped is ignored
            (None, "de-AT,de;q=0.9", "de"),  # the primary subtag counts
            (None, "fr-FR,de;q=0.8,en;q=0.5", "de"),  # the best shipped language
            (None, "en;q=0.9,de;q=0.95", "de"),
            (None, "de;q=0", "en"),  # q=0 means not acceptable
            (None, "de;q=abc", "en"),
            (None, "fr", "en"),
            (None, "", "en"),
        ],
    )
    def test_choice(self, cookie: str | None, accept_language: str, language: str) -> None:
        assert preferred_language(cookie, accept_language) == language


class TestLanguageMiddleware:
    @pytest.fixture
    def client(self) -> TestClient:
        def language(request: Request) -> PlainTextResponse:
            return PlainTextResponse(display_language())

        app = Starlette(
            routes=[Route("/", language)], middleware=[Middleware(LanguageMiddleware)]
        )
        return TestClient(app)

    def test_language_of_each_request(self, client: TestClient) -> None:
        german = client.get("/", headers={"Accept-Language": "de-DE"})
        assert german.text == "de"
        assert german.headers["Content-Language"] == "de"
        assert "Accept-Language" in german.headers["Vary"]
        assert "Cookie" in german.headers["Vary"]
        assert client.get("/").text == "en"
        client.cookies.set(COOKIE_NAME, "de")
        assert client.get("/", headers={"Accept-Language": "en"}).text == "de"
        assert display_language() == "en"


class TestCatalogueFiles:
    """The template and the catalogues are up to date with the marked texts (make translations)."""

    @pytest.fixture(scope="class")
    def template(self) -> Catalog:
        return update_translations.extract_template()

    def test_template_is_up_to_date(self, template: Catalog) -> None:
        packaged = update_translations.read_catalog(update_translations.TEMPLATE_FILE)
        assert update_translations.entries(packaged) == update_translations.entries(template), (
            "Run make translations"
        )

    def test_shipped_languages(self) -> None:
        assert set(translation.languages()) == {"en"} | {
            path.stem for path in update_translations.TRANSLATIONS_DIRECTORY.glob("*.po")
        }

    @pytest.mark.parametrize("code", catalogue_codes(TRANSLATIONS_DIRECTORY))
    def test_catalogue_is_up_to_date(self, template: Catalog, code: str) -> None:
        path = update_translations.TRANSLATIONS_DIRECTORY / f"{code}.po"
        packaged = update_translations.read_catalog(path, code)
        updated = update_translations.updated_catalog(path, template)
        assert update_translations.entries(packaged) == update_translations.entries(updated), (
            "Run make translations"
        )

    @pytest.mark.parametrize("code", catalogue_codes(TRANSLATIONS_DIRECTORY))
    def test_translations_keep_the_placeholders(self, code: str) -> None:
        path = update_translations.TRANSLATIONS_DIRECTORY / f"{code}.po"
        wrong = []
        for message in update_translations.read_catalog(path, code):
            if not message.id or not message.string:
                continue
            ids = message.id if isinstance(message.id, tuple) else (message.id,)
            strings = message.string if isinstance(message.string, tuple) else (message.string,)
            for string in strings:
                if not fits_placeholders(ids, string):
                    wrong.append(f"{ids[0]!r}: {string!r}")
        assert not wrong

    def test_german_is_complete(self) -> None:
        path = update_translations.TRANSLATIONS_DIRECTORY / "de.po"
        missing = [
            message.id
            for message in update_translations.read_catalog(path, "de")
            if message.id
            and (
                message.fuzzy
                or not all(
                    message.string if isinstance(message.string, tuple) else (message.string,)
                )
            )
        ]
        assert not missing, "Translate these texts into German in de.po"
