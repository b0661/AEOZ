"""Regression tests for browser-facing links in the AEOZdash footer."""

from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.aeozdashconfig import (
    AEOZDASH_CONFIG,
    AEOZdashConfigError,
)
from aeoz.applications.aeozdash.components import footer as footer_module
from aeoz.applications.aeozdash.components.footer import Footer, running_versions


class TestFooter:
    """The footer links the API docs and shows whether the AEOZ application answers."""

    @pytest.mark.parametrize("api_link", [True, False])
    def test_public_url_only_changes_the_browser_link(self, api_link: bool) -> None:
        """A public URL works behind ingress without redirecting health checks."""
        with pytest.raises(AEOZdashConfigError, match="aeoz_public_url"):
            AEOZDASH_CONFIG.set_value("links/aeoz_public_url", "api.example.com")
        AEOZDASH_CONFIG.set_value("links/aeoz_public_url", "https://api.example.com/api/")
        aeoz = AeozClient("127.0.0.1", 8603)
        with patch.object(footer_module, "get_health", return_value=("alive", {})) as health:
            footer = BeautifulSoup(
                to_xml(Footer(aeoz, "localhost", api_link=api_link)), "html.parser"
            )
        link = footer.find("a", href="https://api.example.com/api/docs")
        assert link is not None
        assert link.get_text(strip=True) == "EOS api.example.com/api"
        health.assert_called_once_with(aeoz)

    @pytest.mark.parametrize(
        "bind_host,request_host,expected_host",
        [
            ("0.0.0.0", "energy.example.com", "energy.example.com"),
            ("::", "2001:db8::1", "[2001:db8::1]"),
            ("api.example.com", "dashboard.example.com", "api.example.com"),
        ],
    )
    def test_docs_link_uses_reachable_host(self, bind_host, request_host, expected_host):
        """The browser link must not expose a wildcard bind address."""
        with patch(
            "aeoz.applications.aeozdash.components.footer.get_health", return_value=("alive", {})
        ) as health:
            aeoz = AeozClient(bind_host, 8603)
            footer = BeautifulSoup(to_xml(Footer(aeoz, request_host)), "html.parser")

        link = footer.find("a", href=f"http://{expected_host}:8603/docs")
        assert link is not None
        assert link.get_text(strip=True) == f"EOS {expected_host}:8603"
        health.assert_called_once_with(aeoz)

    @pytest.mark.parametrize(
        ("alive", "state"),
        [("alive", "is-online"), ("Connection refused", "is-offline")],
    )
    def test_status_dot(self, alive, state):
        """The status dot shows whether the AEOZ application answers."""
        with patch(
            "aeoz.applications.aeozdash.components.footer.get_health", return_value=(alive, None)
        ):
            footer = BeautifulSoup(
                to_xml(Footer(AeozClient("127.0.0.1", 8603), "localhost")), "html.parser"
            )

        dot = footer.find("span", class_="aeozdash-footer-status-dot")
        assert dot is not None
        assert state in dot["class"]
        assert dot["aria-hidden"] == "true"

    def test_tells_why_the_aeoz_application_is_offline(self, aeoz_offline):
        """Without an answer the footer shows the reason instead of the address."""
        text = BeautifulSoup(to_xml(Footer(aeoz_offline, "localhost")), "html.parser").get_text()

        assert "AEOZ application not reachable" in text


class TestFooterVersion:
    """The footer shows the version of the running AEOZ application."""

    def test_the_footer_shows_the_application_version(self, monkeypatch):
        monkeypatch.setattr(footer_module, "__version__", "0.4.2.dev1")
        health = ("alive", {"status": "alive", "version": "0.4.2.dev1"})
        with patch("aeoz.applications.aeozdash.components.footer.get_health", return_value=health):
            footer = Footer(AeozClient("127.0.0.1", 8603), "localhost")
            text = BeautifulSoup(to_xml(footer), "html.parser")
        assert "v0.4.2.dev1" in text.get_text(" ", strip=True)

    def test_no_version_while_the_application_does_not_answer(self):
        health = ("Connection refused", None)
        with patch("aeoz.applications.aeozdash.components.footer.get_health", return_value=health):
            footer = Footer(AeozClient("127.0.0.1", 8603), "localhost")
            text = BeautifulSoup(to_xml(footer), "html.parser")
        assert " v0." not in text.get_text(" ", strip=True)

    @pytest.mark.parametrize(
        ("health", "expected"),
        [
            ({"version": "0.4.2"}, "v0.4.2"),
            ({"version": "0.4.3"}, "v0.4.3 · AEOZdash v0.4.2"),
            ({"status": "alive"}, None),
            (None, None),
        ],
    )
    def test_running_versions(self, monkeypatch, health, expected):
        monkeypatch.setattr(footer_module, "__version__", "0.4.2")
        assert running_versions(health) == expected
