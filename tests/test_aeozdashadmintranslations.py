"""Tests for the translation cards of the category "AEOZdash configuration" of the Admin page."""

from urllib.parse import parse_qs, urlparse

import pytest
from babel.messages.catalog import Catalog
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.pages import admintranslations
from aeoz.applications.aeozdash.pages.admintranslations import (
    GITHUB_EDIT_URL,
    SHARE_URL_MAX_LENGTH,
    TRANSLATION_GUIDE_URL,
    TRANSLATION_ISSUE_URL,
    AdminTranslations,
    TranslationForm,
    share_issue_url,
)
from aeoz.applications.aeozdash.translationcoverage import (
    FormText,
    form_texts,
    save_user_catalogue,
)


def _page(component: object) -> BeautifulSoup:
    return BeautifulSoup(to_xml(component), "html.parser")


class TestCoverageCard:
    @pytest.fixture
    def card(self) -> BeautifulSoup:
        category, cards = AdminTranslations()
        assert category == "aeozdash_configuration"
        return _page(cards[0])

    def test_every_language_with_its_download(self, card: BeautifulSoup) -> None:
        rows = [row.get_text(" ", strip=True) for row in card.select("tbody tr")]

        assert any(row.startswith("English (en)") and "aeozdash.pot" in row for row in rows)
        assert any(row.startswith("Deutsch (de)") and "de.po" in row for row in rows)
        hrefs = {link["href"] for link in card.select("a[download]")}
        assert {"/aeozdash/translations/aeozdash.pot", "/aeozdash/translations/de.po"} <= hrefs

    def test_links(self, card: BeautifulSoup) -> None:
        hrefs = {link["href"] for link in card.select("a")}

        assert {TRANSLATION_GUIDE_URL, TRANSLATION_ISSUE_URL} <= hrefs
        assert GITHUB_EDIT_URL.format(file="de.po") in hrefs

    def test_cards_are_closed(self) -> None:
        _, cards = AdminTranslations()

        assert not any(_page(card).select("details[open]") for card in cards)


class TestTranslationForm:
    def test_complete_language(self) -> None:
        page = _page(TranslationForm("de"))

        assert "All texts are translated." in page.get_text()
        assert not page.select("form[method=post] input[type=text]")
        assert page.select_one("form[method=post] button[type=submit]") is not None  # download
        assert not page.select("button[hx-vals*=save]")

    def test_new_language_lists_every_text(self) -> None:
        page = _page(TranslationForm("fr"))
        download = page.select_one("form[method=post]")

        assert download is not None
        assert download["action"] == "/aeozdash/translations/fr.po"
        assert len(download.select("tbody tr")) == len(form_texts("fr"))
        # French has three plural forms, each labelled with an example number
        plural = next(row for row in download.select("tbody tr") if row.select("[name$='_2']"))
        assert [label.get_text(strip=True) for label in plural.select("label")] == [
            "n = 0",
            "n = 1000000",
            "n = 2",
        ]

    def test_fields_carry_the_placeholder_check(self, monkeypatch: pytest.MonkeyPatch) -> None:
        text = FormText(
            7,
            "Can not set {key}: {error}",
            None,
            ("{key} falsch",),
            True,
            ("error", "key"),
            ("admin.py",),
            "",
        )
        monkeypatch.setattr(admintranslations, "form_texts", lambda code, show_all, entered: [text])

        page = _page(TranslationForm("de"))
        field = page.select_one("[name=t7_0]")
        check = page.select_one("[name=t7_check]")

        assert field is not None and check is not None
        assert field["data-placeholders"] == "error key"
        assert "uk-form-danger" in field["class"]  # the guess loses {error}
        assert check.has_attr("checked")
        script = page.select_one("script")
        assert script is not None and "aeozdashTranslationCheck" in script.get_text()

    def test_controls_send_the_entered_texts(self) -> None:
        page = _page(TranslationForm("fr"))
        texts = page.select_one("#translation-texts")

        assert texts is not None and texts["data-language"] == "fr"
        assert page.select_one("[name=entered_language]")["value"] == "fr"  # type: ignore[index]
        assert all(
            "#translation-texts" in form["hx-include"] for form in page.select("form[hx-post]")
        )
        assert page.select_one("[data-confirm-switch] select[name=language]") is not None

    def test_language_switch_replaces_a_running_request(self) -> None:
        page = _page(TranslationForm("fr"))
        select = page.select_one("form[hx-trigger=change] select[name=language]")

        assert select is not None and select.parent["hx-sync"] == "replace"  # type: ignore[index]

    def test_long_texts_get_a_text_area(self, monkeypatch: pytest.MonkeyPatch) -> None:
        text = FormText(3, "Line one\nline two", None, ("",), False, (), (), "")
        monkeypatch.setattr(admintranslations, "form_texts", lambda code, show_all, entered: [text])

        assert _page(TranslationForm("de")).select_one("textarea[name=t3_0]") is not None

    def test_error_is_shown(self) -> None:
        assert "No such language" in _page(TranslationForm(error="No such language")).get_text()

    def test_entered_texts_fill_in(self) -> None:
        entered = Catalog(locale="fr")
        entered.add("Save", "Sauvegarder")

        page = _page(TranslationForm("fr", entered=entered))

        assert any(field.get("value") == "Sauvegarder" for field in page.select("input[type=text]"))


class TestShare:
    def test_catalogue_in_the_issue(self) -> None:
        url, included = share_issue_url("fr", 'msgid "Save"\nmsgstr "Sauvegarder"\n')

        query = parse_qs(urlparse(url).query)
        assert included
        assert query["template"] == ["translation.yml"]
        assert query["language"] == ["French (fr)"]
        assert query["title"] == ["[TRANSLATION]: French (fr)"]
        assert "Sauvegarder" in query["catalogue"][0]

    def test_large_catalogue_is_attached_by_hand(self) -> None:
        url, included = share_issue_url("fr", "x" * SHARE_URL_MAX_LENGTH)

        assert not included
        assert "catalogue" not in parse_qs(urlparse(url).query)

    def test_share_and_delete_after_a_save(self) -> None:
        save_user_catalogue("fr", {0: ("Premier",)}, set())

        page = _page(TranslationForm("fr"))

        share = page.select_one("a[href^='https://github.com/b0661/AEOZ/issues/new']")
        assert share is not None and share.get_text() == "Share"
        assert page.select_one("button[hx-vals*=delete]") is not None
        rows = [
            row.get_text(" ", strip=True)
            for row in _page(AdminTranslations()[1][0]).select("tbody tr")
        ]
        row = next(row for row in rows if row.startswith("Français"))
        assert "1 text of yours" in row and "Edit on GitHub" not in row

    def test_no_share_without_a_save(self) -> None:
        page = _page(TranslationForm("fr"))

        assert page.select_one("button[hx-vals*=save]") is not None
        assert page.select_one("a[href^='https://github.com/b0661/AEOZ/issues/new']") is None
