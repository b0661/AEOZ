"""Regression tests for browser-facing links in the AEOZdash footer."""

from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.footer import Footer


@pytest.mark.parametrize(
    "bind_host,request_host,expected_host",
    [
        ("0.0.0.0", "energy.example.com", "energy.example.com"),
        ("::", "2001:db8::1", "[2001:db8::1]"),
        ("api.example.com", "dashboard.example.com", "api.example.com"),
    ],
)
def test_footer_docs_link_uses_reachable_host(bind_host, request_host, expected_host):
    """The browser link must not expose a wildcard bind address."""
    with patch("aeoz.applications.aeozdash.footer.get_alive", return_value="alive") as health:
        footer = BeautifulSoup(to_xml(Footer(bind_host, 8603, request_host)), "html.parser")

    link = footer.find("a", href=f"http://{expected_host}:8603/docs")
    assert link is not None
    assert link.get_text(strip=True) == f"EOS {expected_host}:8603"
    health.assert_called_once_with(bind_host, 8603)


@pytest.mark.parametrize(
    ("alive", "state"),
    [("alive", "is-online"), ("Connection refused", "is-offline")],
)
def test_footer_status_dot(alive, state):
    """The status dot shows whether the EOS server answers."""
    with patch("aeoz.applications.aeozdash.footer.get_alive", return_value=alive):
        footer = BeautifulSoup(to_xml(Footer("127.0.0.1", 8603, "localhost")), "html.parser")

    dot = footer.find("span", class_="aeozdash-footer-status-dot")
    assert dot is not None
    assert state in dot["class"]
    assert dot["aria-hidden"] == "true"
