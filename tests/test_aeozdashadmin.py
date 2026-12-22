"""Tests for the cache cards of the AEOZdash Admin page."""

import json
from collections.abc import Iterator
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
import requests
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash import admin
from aeoz.applications.aeozdash.aeozclient import AeozClient

SERVER = "http://127.0.0.1:8603"
CLEAR = {"category": "cache", "action": "clear"}
CLEAR_EXPIRED = {"category": "cache", "action": "clear-expired"}
DETAIL = "Cache folder can not be cleared"
ERROR_TEXT = "EOS did not answer"
HTTP_ERROR_TEXT = "400"

CACHE_ACTION_FAILS: list[pytest.ParameterSet] = [
    pytest.param(
        CLEAR,
        "Clear all",
        "Clear expired",
        "Can not clear all cache files on the AEOZ application",
        id="clear",
    ),
    pytest.param(
        CLEAR_EXPIRED,
        "Clear expired",
        "Clear all",
        "Can not clear expired cache files on the AEOZ application",
        id="clear-expired",
    ),
]


class TestAdminCache:
    """The cache cards of the Admin page show what EOS did after a click."""

    @pytest.fixture
    def eos(self) -> MagicMock:
        """The transport to the AEOZ application, replaced so that no request leaves the test."""
        return MagicMock()

    @staticmethod
    def cards(eos: MagicMock, data: Optional[dict[str, str]]) -> dict[str, BeautifulSoup]:
        """The cache cards as pages, by the text of their button."""
        _, cards = admin.AdminCache(AeozClient("127.0.0.1", 8603, eos), data, None)
        pages: dict[str, BeautifulSoup] = {}
        for card in cards:
            page = BeautifulSoup(to_xml(card), "html.parser")
            for button in page.select("button"):
                pages[button.get_text()] = page
        return pages

    @staticmethod
    def message(card: BeautifulSoup) -> Optional[str]:
        """The status message in the header of the card, or `None` when the card shows none."""
        alert = card.select_one('summary [role="alert"]')
        return alert.get_text(strip=True) if alert else None

    @pytest.mark.parametrize(
        "data, button, other, message, url",
        [
            pytest.param(
                CLEAR,
                "Clear all",
                "Clear expired",
                "Cleared all cache files on the AEOZ application",
                f"{SERVER}/v1/admin/cache/clear",
                id="clear",
            ),
            pytest.param(
                CLEAR_EXPIRED,
                "Clear expired",
                "Clear all",
                "Cleared expired cache files on the AEOZ application",
                f"{SERVER}/v1/admin/cache/clear-expired",
                id="clear-expired",
            ),
        ],
    )
    def test_accepted(
        self,
        eos: MagicMock,
        data: dict[str, str],
        button: str,
        other: str,
        message: str,
        url: str,
    ) -> None:
        """After EOS accepted the action, only the card of the action shows the message."""
        eos.request.return_value = MagicMock(status_code=200)

        cards = self.cards(eos, data)

        assert self.message(cards[button]) == message
        assert self.message(cards[other]) is None
        eos.request.assert_called_once_with("POST", url, timeout=10)

    @pytest.mark.parametrize("data, button, other, first_part", CACHE_ACTION_FAILS)
    def test_http_error(
        self, eos: MagicMock, data: dict[str, str], button: str, other: str, first_part: str
    ) -> None:
        """After EOS answered with an HTTP error, only the card of the action shows a message.

        It names the error and the detail.
        """
        response = MagicMock(status_code=400)
        response.json.return_value = {"detail": DETAIL}
        eos.request.return_value = response

        cards = self.cards(eos, data)

        text = self.message(cards[button])

        assert text is not None
        assert text.startswith(first_part)
        assert HTTP_ERROR_TEXT in text
        assert DETAIL in text
        assert self.message(cards[other]) is None

    @pytest.mark.parametrize("data, button, other, first_part", CACHE_ACTION_FAILS)
    def test_no_answer(
        self, eos: MagicMock, data: dict[str, str], button: str, other: str, first_part: str
    ) -> None:
        """After EOS did not answer, only the card of the action shows a message.

        It names the error and the text of the exception.
        """
        eos.request.side_effect = requests.exceptions.ConnectionError(ERROR_TEXT)

        cards = self.cards(eos, data)

        text = self.message(cards[button])

        assert text is not None
        assert text.startswith(first_part)
        assert ERROR_TEXT in text
        assert self.message(cards[other]) is None

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param(None, id="no-data"),
            pytest.param({"category": "database", "action": "vacuum"}, id="database-action"),
        ],
    )
    def test_without_cache_action(self, eos: MagicMock, data: Optional[dict[str, str]]) -> None:
        """Without a cache action no cache card shows a message. AEOZdash sends nothing to EOS."""
        messages = {label: self.message(card) for label, card in self.cards(eos, data).items()}

        assert messages == {"Clear all": None, "Clear expired": None}
        eos.request.assert_not_called()

    @pytest.mark.parametrize(
        "button, action",
        [
            pytest.param("Clear all", CLEAR, id="clear"),
            pytest.param("Clear expired", CLEAR_EXPIRED, id="clear-expired"),
        ],
    )
    def test_button_request(self, eos: MagicMock, button: str, action: dict[str, str]) -> None:
        """A button posts its cache action to the Admin page, which replaces the page content."""
        element = self.cards(eos, None)[button].select_one("button")

        assert element is not None
        assert element["hx-post"] == "/aeozdash/admin"
        assert element["hx-target"] == "#page-content"
        assert element["hx-swap"] == "innerHTML"
        posted = element["hx-vals"]
        assert isinstance(posted, str)
        assert json.loads(posted) == action


class TestAdminTranslations:
    """The translation cards of the Admin page show how far each language is translated."""

    @staticmethod
    def page(data: Optional[dict[str, str]] = None) -> BeautifulSoup:
        category, cards = admin.AdminTranslations(data)
        assert category == "translations"
        return BeautifulSoup("".join(to_xml(card) for card in cards), "html.parser")

    def test_every_language_with_its_download(self) -> None:
        page = self.page()
        rows = [row.get_text(" ", strip=True) for row in page.select("tbody tr")]

        assert any(row.startswith("English (en)") and "aeozdash.pot" in row for row in rows)
        assert any(row.startswith("Deutsch (de)") and "de.po" in row for row in rows)
        hrefs = {link["href"] for link in page.select("a[download]")}
        assert {"/aeozdash/translations/aeozdash.pot", "/aeozdash/translations/de.po"} <= hrefs

    def test_links_to_the_guide_and_the_issue_template(self) -> None:
        hrefs = {link["href"] for link in self.page().select("a")}

        assert admin.TRANSLATION_GUIDE_URL in hrefs
        assert admin.TRANSLATION_ISSUE_URL in hrefs

    def test_complete_language_has_no_missing_texts(self) -> None:
        assert "All texts are translated." in self.page().get_text()

    def test_missing_texts_are_closed_until_a_language_is_chosen(self) -> None:
        closed = self.page().select("details")
        chosen = self.page({"category": "translations", "action": "missing", "language": "de"})

        assert not any(details.has_attr("open") for details in closed)
        assert chosen.select("details")[-1].has_attr("open")

    def test_missing_texts_are_capped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        text = admin.MissingText(singular="Save", plural=None, guess=None, files=(), comment="")
        monkeypatch.setattr(admin, "missing_texts", lambda code: [text] * 203)

        page = BeautifulSoup(to_xml(admin.MissingTexts("de")), "html.parser")

        assert len(page.select("tbody tr")) == admin.MISSING_TEXTS_SHOWN
        assert "3 more texts are not shown" in page.get_text()
