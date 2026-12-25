"""Tests of the AEOZdash page shell, served in-process by the AEOZdash app."""

import re
from http import HTTPStatus
from unittest.mock import patch

import pytest

from aeoz.applications.aeozdash.components.theme import AEOZDASH_THEME_CLASS

NAV_ITEMS = {
    "Plan": "/aeozdash/plan",
    "Prediction": "/aeozdash/prediction",
    "Config": "/aeozdash/configuration",
    "Profiles": "/aeozdash/profile",
    "Control": "/aeozdash/control",
    "Setup": "/aeozdash/wizard",
    "Admin": "/aeozdash/admin",
    "About": "/aeozdash/about",
}


@pytest.fixture
def client(config_eos):
    """In-process client of AEOZdash; the AEOZ application is reported as not reachable."""
    from starlette.testclient import TestClient

    # Imported lazily: importing the app initializes the configuration.
    from aeoz.applications.aeozdash import main

    with patch(
        "aeoz.applications.aeozdash.components.footer.get_health",
        return_value=("Connection refused", None),
    ):
        yield TestClient(main.app)


@pytest.fixture
def home(client) -> str:
    response = client.get("/")
    assert response.status_code == HTTPStatus.OK
    return response.text


class TestPageShell:
    def test_shell_regions(self, home):
        for cls in (
            "aeozdash-shell",
            "aeozdash-header",
            "aeozdash-nav-panel",
            "aeozdash-topbar",
            "aeozdash-content",
            "aeozdash-loading-overlay",
            "aeozdash-footer",
        ):
            assert f'class="{cls}' in home or f" {cls}" in home, cls

    def test_navigation_links(self, home):
        """Every page is reachable from the navigation, without a page reload."""
        for name, path in NAV_ITEMS.items():
            link = re.search(rf'<a[^>]*data-page-title="{name}"[^>]*>', home)
            assert link, name
            assert f'hx-get="{path}"' in link.group(0)
            assert 'hx-target="#page-content"' in link.group(0)

    def test_first_page_is_active(self, home):
        """The first page shows About: its title is shown and its navigation link is active."""
        assert re.search(r"<h1[^>]*aeozdash-page-heading[^>]*>About</h1>", home)
        active = re.findall(r'<a[^>]*class="aeozdash-nav-link uk-active"[^>]*>', home)
        assert len(active) == 1
        assert 'data-page-title="About"' in active[0]

    def test_navigation_sends_chosen_color_mode(self, home):
        """Pages render plots for the chosen color mode, not the system setting."""
        assert 'document.documentElement.classList.contains("dark")' in home
        assert "prefers-color-scheme" not in re.sub(r"<script.*?</script>", "", home, flags=re.S)

    def test_color_mode_select(self, home):
        select = re.search(r"<select[^>]*data-aeozdash-mode-select[^>]*>.*?</select>", home, re.S)
        assert select
        assert re.findall(r'value="(\w+)"', select.group(0)) == ["auto", "light", "dark"]

    def test_no_color_theme_picker(self, home):
        """The palette is fixed, only the color mode can be chosen."""
        assert "<uk-theme-switcher" not in home

    def test_logo_for_light_and_dark(self, home):
        for cls in ("aeozdash-logo-light", "aeozdash-logo-dark"):
            assert re.search(rf'<img[^>]*src="data:image/png;base64,[^"]+"[^>]*{cls}', home), cls

    def test_footer_shows_offline_status(self, home):
        assert "aeozdash-footer-status-dot is-offline" in home

    def test_theme_in_head(self, home):
        assert AEOZDASH_THEME_CLASS in home
        assert 'id="aeozdash-init"' in home

    def test_scripts_use_htmx_4_events(self, home):
        """The page's own scripts listen to htmx 4 event names, spelled with the meta character.

        htmx 4 renamed its events (htmx:beforeSwap is htmx:before:swap) and replaces ``:`` in
        them by the configured meta character ``-``: it fires ``htmx-before-swap``.
        """
        from bs4 import BeautifulSoup

        own_scripts = [
            script.get_text()
            for script in BeautifulSoup(home, "html.parser").find_all("script")
            if not str(script.get("id", "")).startswith("aeozdash-vendor-")
        ]
        assert own_scripts
        events = [
            event
            for script in own_scripts
            for event in re.findall(r"addEventListener\(\s*['\"](htmx[^'\"]*)['\"]", script)
        ]
        assert events
        assert [e for e in events if not re.fullmatch(r"htmx(?:-[a-z]+)+", e)] == []

    def test_no_external_scripts_or_styles(self, home):
        """AEOZdash makes no CDN request."""
        scripts = re.findall(r'<script[^>]*src="(?:https?:)?//[^"]*"', home)
        styles = re.findall(r'<link[^>]*rel="stylesheet"[^>]*href="(?:https?:)?//[^"]*"', home)
        assert scripts == []
        assert styles == []


class TestIngress:
    def test_navigation_under_ingress_path(self, client):
        """Behind Home Assistant ingress all page requests stay under the ingress path."""
        prefix = "/api/hassio_ingress/TOKEN"
        response = client.get("/", headers={"X-Ingress-Path": prefix})
        assert response.status_code == HTTPStatus.OK
        urls = re.findall(r'hx-(?:get|post|put)="([^"]+)"', response.text)
        assert urls
        assert [url for url in urls if not url.startswith(prefix + "/")] == []


class TestAssets:
    def test_logo(self, client):
        response = client.get("/aeozdash/assets/logo-tight.png")
        assert response.status_code == HTTPStatus.OK

    @pytest.mark.parametrize(
        "path", ["../main.py", "..%2Fmain.py", "%2E%2E/main.py", "vendor/../../main.py"]
    )
    def test_path_outside_assets_is_refused(self, client, path):
        response = client.get(f"/aeozdash/assets/{path}")
        assert response.status_code in (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND)
        assert "def get_aeozdash" not in response.text

    def test_health(self, client):
        response = client.get("/aeozdash/health")
        assert response.status_code == HTTPStatus.OK
        assert response.json()["status"] == "alive"
