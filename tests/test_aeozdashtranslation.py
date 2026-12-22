"""Tests of the display language of AEOZdash and its translation catalogues (ADR 0021)."""

import importlib.util
import io
import re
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
    LANGUAGES,
    LanguageMiddleware,
    display_language,
    language_name,
    load_catalogues,
    preferred_language,
    tr,
    trn,
    using_display_language,
)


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
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)[^{}]*\}")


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
    catalogues = load_catalogues(tmp_path)
    monkeypatch.setattr(translation, "CATALOGUES", catalogues)
    monkeypatch.setattr(translation, "LANGUAGES", {"en": "English", "fr": "Français"})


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
        assert set(LANGUAGES) == {"en"} | {
            path.stem for path in update_translations.TRANSLATIONS_DIRECTORY.glob("*.po")
        }

    @pytest.mark.parametrize("code", sorted(set(LANGUAGES) - {"en"}))
    def test_catalogue_is_up_to_date(self, template: Catalog, code: str) -> None:
        path = update_translations.TRANSLATIONS_DIRECTORY / f"{code}.po"
        packaged = update_translations.read_catalog(path, code)
        updated = update_translations.updated_catalog(path, template)
        assert update_translations.entries(packaged) == update_translations.entries(updated), (
            "Run make translations"
        )

    @pytest.mark.parametrize("code", sorted(set(LANGUAGES) - {"en"}))
    def test_translations_keep_the_placeholders(self, code: str) -> None:
        path = update_translations.TRANSLATIONS_DIRECTORY / f"{code}.po"
        wrong = []
        for message in update_translations.read_catalog(path, code):
            if not message.id or not message.string:
                continue
            ids = message.id if isinstance(message.id, tuple) else (message.id,)
            strings = message.string if isinstance(message.string, tuple) else (message.string,)
            expected = set().union(*(_PLACEHOLDER.findall(text) for text in ids))
            for string in strings:
                found = set(_PLACEHOLDER.findall(string))
                # A plural form may name its number in words, e.g. "one device"
                plural_in_words = len(ids) > 1 and found == expected - {"n"}
                if string and found != expected and not plural_in_words:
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
