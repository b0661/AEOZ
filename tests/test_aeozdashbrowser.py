"""AEOZdash in a real (headless) browser.

These tests run only with ``pytest --browser-test`` (marker ``browser``) and need the browser:
``uv run --extra dev playwright install chromium``. They start the AEOZ application (which starts
AEOZdash) with temporary directories and check what unit tests cannot see: that the pages render
in a browser, in light and dark mode, without JavaScript errors and without requests to other
hosts, and that the navigation menu and the color mode work.

Keep these tests few and coarse; test the logic of the pages in unit tests.
What only needs a form and htmx intercepts the requests and starts no server.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any, Iterator, Literal
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.components import action
from aeoz.applications.aeozdash.components.configcard import forms
from aeoz.applications.aeozdash.components.theme import (
    AEOZDASH_HTMX_CONFIG,
    inline_script,
)

if TYPE_CHECKING:
    from playwright.sync_api import Browser, ConsoleMessage, Page, Request, Route

pytestmark = pytest.mark.browser

# Console messages that are known and not caused by the page under test.
KNOWN_CONSOLE_NOISE = (
    # Tailwind's browser build warns about itself.
    "cdn.tailwindcss.com should not be used in production",
    # The navigation includes the search box of the Config page in its requests;
    # on the other pages htmx reports that it is missing.
    'The selector "#config-search" on hx-include returned no matches',
)

# Time to wait for AEOZdash (started by the AEOZ application after it is up) [s].
AEOZDASH_STARTUP_S = 60
# Time to wait for page actions [ms].
PAGE_TIMEOUT_MS = 30000

# Element the navigation swaps the page content into.
PAGE_CONTENT_SELECTOR = "#page-content"
# Navigation links.
NAV_LINK_SELECTOR = "a.aeozdash-nav-link"


class DashPage:
    """A browser page on AEOZdash that records JavaScript errors and foreign requests."""

    def __init__(self, page: Page, base_url: str) -> None:
        """Wrap a browser page and start recording.

        Args:
            page: Browser page to use.
            base_url: Base URL of AEOZdash, e.g. ``http://127.0.0.1:8604``.
        """
        self.page = page
        self.base_url = base_url
        self.errors: list[str] = []
        self.foreign_requests: list[str] = []
        page.set_default_timeout(PAGE_TIMEOUT_MS)
        page.on("pageerror", lambda exc: self.errors.append(f"pageerror: {exc}"))
        page.on("console", self._console)
        page.on("request", self._request)

    def _console(self, message: ConsoleMessage) -> None:
        """Record console errors that are not known noise."""
        if message.type != "error":
            return
        if any(noise in message.text for noise in KNOWN_CONSOLE_NOISE):
            return
        self.errors.append(f"console: {message.text}")

    def _request(self, request: Request) -> None:
        """Record requests to other hosts than AEOZdash (e.g. a CDN)."""
        url = urlsplit(request.url)
        if url.scheme in ("data", "blob"):
            return
        if url.netloc != urlsplit(self.base_url).netloc:
            self.foreign_requests.append(request.url)

    def open(self) -> None:
        """Open the AEOZdash start page and wait until it is loaded."""
        self.page.goto(f"{self.base_url}/", wait_until="networkidle")

    def nav_paths(self) -> list[str]:
        """Return the paths of the navigation links."""
        paths: list[str] = self.page.eval_on_selector_all(
            NAV_LINK_SELECTOR, "links => links.map(link => link.getAttribute('hx-get'))"
        )
        return paths

    def page_content(self) -> str:
        """Return the HTML of the page content area."""
        return self.page.inner_html(PAGE_CONTENT_SELECTOR)

    def open_page(self, path: str) -> int:
        """Click a navigation link and wait until its content is swapped in.

        The content area is emptied before the click, so content left over from the previous
        page cannot be mistaken for the new page.

        Args:
            path: Path of the page, as in the ``hx-get`` attribute of its link.

        Returns:
            HTTP status of the page request.
        """
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

        self.page.eval_on_selector(PAGE_CONTENT_SELECTOR, "element => element.replaceChildren()")
        # The links add query values (e.g. dark=true): compare the path only.
        with self.page.expect_response(
            lambda response: urlsplit(response.url).path == path
        ) as response_info:
            self.page.click(f"{NAV_LINK_SELECTOR}[hx-get='{path}']")
        response = response_info.value
        if response.ok:
            try:
                self.page.wait_for_function(
                    "selector => document.querySelector(selector)?.innerHTML.trim() !== ''",
                    arg=PAGE_CONTENT_SELECTOR,
                )
            except PlaywrightTimeoutError:
                # Nothing was swapped in; the caller's content check reports it.
                pass
        return response.status

    def is_dark(self) -> bool:
        """Return whether the page is shown in dark mode."""
        dark: bool = self.page.evaluate("document.documentElement.classList.contains('dark')")
        return dark


def wait_for_aeozdash(base_url: str) -> None:
    """Wait until AEOZdash answers; the AEOZ application starts it after its own startup."""
    deadline = time.monotonic() + AEOZDASH_STARTUP_S
    while time.monotonic() < deadline:
        try:
            if requests.get(f"{base_url}/aeozdash/health", timeout=2).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(1)
    pytest.fail(f"AEOZdash at {base_url} did not start within {AEOZDASH_STARTUP_S} s")


@pytest.fixture(scope="class")
def servers(server_setup_for_class: dict[str, Any]) -> dict[str, Any]:
    """AEOZ application and AEOZdash, started with temporary directories for the test class."""
    wait_for_aeozdash(str(server_setup_for_class["aeozdash_server"]))
    return server_setup_for_class


class TestAEOZdashInBrowser:
    """AEOZdash pages rendered in headless Chromium."""

    @pytest.fixture
    def dash(
        self, chromium: Browser, servers: dict[str, Any], request: pytest.FixtureRequest
    ) -> Iterator[DashPage]:
        """A fresh page; parametrize ``dash`` indirectly with "light" or "dark" for the system.

        ``chromium`` comes before ``servers`` so that a missing browser fails before the servers
        are started. Each page gets a new browser context: no color mode is stored yet.
        """
        color_scheme: Literal["light", "dark"] = (
            "dark" if getattr(request, "param", "light") == "dark" else "light"
        )
        context = chromium.new_context(
            viewport={"width": 1400, "height": 1000}, color_scheme=color_scheme
        )
        try:
            page = DashPage(context.new_page(), str(servers["aeozdash_server"]))
            page.open()
            yield page
        finally:
            context.close()

    @pytest.mark.parametrize("dash", ["light", "dark"], indirect=True)
    def test_every_page_renders_without_errors(self, dash: DashPage) -> None:
        """Every page loads and renders without JavaScript errors and without CDN requests."""
        paths = dash.nav_paths()
        assert len(paths) == 8
        for path in paths:
            status = dash.open_page(path)
            assert status == 200, f"{path}: HTTP {status}"
            assert dash.page_content().strip(), f"{path}: no content rendered"
        assert dash.errors == []
        assert dash.foreign_requests == []

    @pytest.mark.parametrize("dash", ["light", "dark"], indirect=True)
    def test_auto_mode_follows_the_system(self, dash: DashPage, request) -> None:
        """Without a chosen mode the page follows the system's color scheme."""
        dark = request.node.callspec.params["dash"] == "dark"
        assert dash.is_dark() == dark
        assert dash.page.eval_on_selector("[data-aeozdash-mode-select]", "s => s.value") == "auto"
        # The server renders the plots in the resolved mode of the cookie
        assert f"aeozdash_color_mode={'dark' if dark else 'light'}" in dash.page.evaluate(
            "document.cookie"
        )

    def test_chosen_mode_is_applied_and_kept(self, dash: DashPage) -> None:
        """A chosen color mode applies at once and is kept after a reload."""
        dash.page.select_option("[data-aeozdash-mode-select]", "dark")
        assert dash.is_dark()
        dash.open()
        assert dash.is_dark()
        assert dash.page.eval_on_selector("[data-aeozdash-mode-select]", "s => s.value") == "dark"
        dash.page.select_option("[data-aeozdash-mode-select]", "light")
        assert not dash.is_dark()
        assert "aeozdash_color_mode=light" in dash.page.evaluate("document.cookie")
        # Another tab writes its mode; this tab claims its own when the visitor turns to it again
        claimed = dash.page.evaluate(
            "() => { document.cookie = 'aeozdash_color_mode=dark; path=/';"
            " window.dispatchEvent(new Event('pageshow')); return document.cookie; }"
        )
        assert "aeozdash_color_mode=light" in claimed
        assert "aeozdash_color_mode=dark" not in claimed
        assert dash.errors == []

    def test_palette_is_fixed(self, dash: DashPage) -> None:
        """The AEOZ theme is applied and no other Franken UI theme is active."""
        themes = dash.page.evaluate(
            "[...document.documentElement.classList].filter(c => c.startsWith('uk-theme-'))"
        )
        assert themes == ["uk-theme-aeoz"]

    def test_navigation_menu_on_small_screens(self, dash: DashPage) -> None:
        """Below 1200 px the navigation is behind the menu button, and the menu opens."""
        dash.page.set_viewport_size({"width": 900, "height": 900})
        assert not dash.page.is_visible(NAV_LINK_SELECTOR)
        dash.page.click("[data-aeozdash-menu-toggle]")
        assert dash.page.is_visible(NAV_LINK_SELECTOR)
        paths = dash.nav_paths()
        assert dash.open_page(paths[0]) == 200
        # Choosing a page closes the menu again.
        assert not dash.page.is_visible(NAV_LINK_SELECTOR)
        assert dash.errors == []

    def test_navigation_updates_title_and_active_link(self, dash: DashPage) -> None:
        """The page title and the active link follow the navigation."""
        assert dash.open_page("/aeozdash/plan") == 200
        assert dash.page.inner_text("[data-aeozdash-page-title]") == "Plan"
        active = dash.page.eval_on_selector_all(
            f"{NAV_LINK_SELECTOR}.uk-active", "links => links.map(l => l.dataset.pageTitle)"
        )
        assert active == ["Plan"]
        # The loading overlay is hidden again once the page is there (after its fade-out).
        dash.page.wait_for_selector("#aeozdash-page-loading", state="hidden")

    def test_setup_wizard_stays_on_step_after_config_update(self, dash: DashPage) -> None:
        """A configuration card in the setup wizard updates the value and returns to the wizard.

        The card's request carries the wizard step, added by the AEOZdash script (htmx 4 does
        not merge the ``hx-vals`` of the wizard with those of the card).
        """
        assert dash.open_page("/aeozdash/wizard") == 200
        dash.page.click("#wizard-next")
        dash.page.wait_for_selector("#wizard-back")

        dash.page.click("#wizard summary:has-text('general.latitude')")
        value_input = "#general-latitude-update-form input[type='text']"
        dash.page.fill(value_input, "48.137")
        with dash.page.expect_response(
            lambda response: (
                urlsplit(response.url).path == "/aeozdash/configuration"
                and response.request.method == "PUT"
            )
        ) as response_info:
            dash.page.press(value_input, "Enter")
        assert response_info.value.ok
        # FastHTML forms send multipart form data.
        body = response_info.value.request.post_data or ""
        assert 'name="wizard_step"\r\n\r\nlocation\r\n' in body
        dash.page.wait_for_function(
            "selector => document.querySelector(selector)?.innerHTML.includes('48.137')",
            arg=PAGE_CONTENT_SELECTOR,
        )

        # Still the location step of the wizard, not the Config page
        assert dash.page.locator("#wizard[data-aeozdash-wizard-step='location']").count() == 1
        assert "Step 2 of" in dash.page_content()
        assert dash.errors == []

    def test_translation_form_keeps_entered_texts(self, dash: DashPage) -> None:
        """The controls of the translation form keep entered texts, and a switch asks first."""
        page = dash.page
        assert dash.open_page("/aeozdash/admin") == 200
        page.click("summary:has-text('Translate')")
        page.fill("#translation-form input[name='language'][type='text']", "fr")
        page.click("#translation-form button:has-text('Start a new language')")
        page.wait_for_selector("#translation-texts[data-language='fr']")
        first = "#translation-texts input[type='text']"
        page.locator(first).first.fill("Premier")

        # "Show all texts" sends the entered texts along and shows them again
        page.check("#translation-form input[name='show_all']")
        page.wait_for_selector("#translation-texts[data-language='fr'][data-entered='true']")
        assert page.locator(first).first.input_value() == "Premier"

        # Switching the language asks first; cancelled, nothing changes
        page.once("dialog", lambda dialog: dialog.dismiss())
        page.select_option("#translation-form select[name='language']", "de")
        assert page.eval_on_selector("#translation-form select", "s => s.value") == "fr"
        assert page.locator(first).first.input_value() == "Premier"

        # Confirmed, the other language is shown
        page.once("dialog", lambda dialog: dialog.accept())
        page.select_option("#translation-form select[name='language']", "de")
        page.wait_for_selector("#translation-texts[data-language='de']")
        assert dash.errors == []

    def test_setup_requires_a_provider_selection_before_sending_an_update(
        self, dash: DashPage
    ) -> None:
        """Only an actual option can be submitted, including the explicit None option."""
        assert dash.open_page("/aeozdash/wizard") == 200
        dash.page.click("#wizard-step-load")
        dash.page.wait_for_selector("#wizard[data-aeozdash-wizard-step='load']")
        dash.page.click("#wizard summary:has-text('load.provider')")
        select = dash.page.locator("#load-provider-value-select")
        set_button = dash.page.locator("#load-provider-update-value-form button")
        # Exercise the placeholder even when a missing provider is displayed as None.
        select.evaluate("field => field.selectedIndex = 0")
        assert select.input_value() == ""

        select.evaluate(
            """field => field.addEventListener('invalid', () => {
                field.dataset.validationReported = 'true'
            }, {once: true})"""
        )
        updates: list[Request] = []

        def capture_update(request: Request) -> None:
            if request.method == "PUT" and urlsplit(request.url).path == "/aeozdash/configuration":
                updates.append(request)

        dash.page.on("request", capture_update)
        set_button.click()
        assert select.get_attribute("data-validation-reported") == "true"

        select.select_option("None")
        with dash.page.expect_response(
            lambda response: (
                urlsplit(response.url).path == "/aeozdash/configuration"
                and response.request.method == "PUT"
            )
        ) as response_info:
            set_button.click()
        response = response_info.value
        assert response.ok
        assert len(updates) == 1
        assert 'id="wizard"' in response.text()
        params = parse_qs(response.request.post_data or "")
        assert params["key"] == ["load.provider"]
        assert params["value"] == ["None"]
        assert params["wizard_step"] == ["load"]
        assert dash.errors == []

    def test_language_switch_while_a_request_is_running(self, dash: DashPage) -> None:
        """A language switch while "Show all texts" still loads is sent, not dropped."""
        page = dash.page
        assert dash.open_page("/aeozdash/admin") == 200
        page.click("summary:has-text('Translate')")
        page.fill("#translation-form input[name='language'][type='text']", "fr")
        page.click("#translation-form button:has-text('Start a new language')")
        page.wait_for_selector("#translation-texts[data-language='fr']")
        page.locator("#translation-texts input[type='text']").first.fill("Premier")

        # The answer to "Show all texts" is held back: the request is still running
        held: list[Route] = []
        page.route("**/aeozdash/translations", held.append, times=1)
        with page.expect_request("**/aeozdash/translations"):
            page.check("#translation-form input[name='show_all']")

        page.once("dialog", lambda dialog: dialog.accept())
        page.select_option("#translation-form select[name='language']", "de")
        page.wait_for_selector("#translation-texts[data-language='de']")
        page.unroute_all(behavior="ignoreErrors")
        assert dash.errors == []


class TestConfigMapFormInBrowser:
    """The map editor with htmx, without servers: the requests it sends are intercepted."""

    URL = "http://aeozdash.test/"

    @pytest.mark.parametrize(
        "available, incomplete",
        [
            (["K"], [("", ""), ("K", ""), ("", "V")]),
            (None, [("", ""), ("K", ""), ("", "V"), ("  ", "V"), ("K", "  ")]),
        ],
        ids=["dropdowns", "text"],
    )
    def test_set_sends_only_complete_entries(
        self,
        chromium: Browser,
        monkeypatch: pytest.MonkeyPatch,
        available: list[str] | None,
        incomplete: list[tuple[str, str]],
    ) -> None:
        """An entry without key or value is not sent, a complete one is."""
        monkeypatch.setattr(action, "request_url_for", lambda path: self.URL + path[1:])
        factory = forms.make_config_update_map_form(available, available and ["V"])
        html = (
            "<html><head>"
            f"{to_xml(AEOZDASH_HTMX_CONFIG)}{to_xml(inline_script('htmx-4.0.2.min.js'))}</head>"
            "<body><div id='config-search'></div>"
            f"<div id='page-content'></div>{to_xml(factory('a.b', '{}'))}</body></html>"
        )
        sent: list[str] = []

        def answer(route: Route) -> None:
            if route.request.method == "PUT":
                sent.append(parse_qs(route.request.post_data or "")["value"][0])
                route.fulfill(body="")
            else:
                route.fulfill(body=html, content_type="text/html")

        context = chromium.new_context()
        try:
            page = context.new_page()
            page.route(f"{self.URL}**", answer)
            page.goto(self.URL)
            button = page.get_by_role("button", name="Set")

            def enter(key: str, value: str) -> None:
                for name, text in (("a-b_set_key", key), ("a-b_set_value", value)):
                    field = page.locator(f"[name='{name}']")
                    if available is None:
                        field.fill(text)
                    elif text:
                        field.select_option(text)

            for key, value in incomplete:
                page.reload()
                enter(key, value)
                button.click()
            page.reload()
            enter("K", "V")
            with page.expect_request(lambda request: request.method == "PUT"):
                button.click()
            assert sent == ['{"K":"V"}']
        finally:
            context.close()
