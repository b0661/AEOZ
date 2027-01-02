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

import base64
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Iterator, Literal
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from conftest import chromium_start_failure
from fasthtml.common import to_xml
from starlette.testclient import TestClient

from aeoz.applications.aeozdash.components import action
from aeoz.applications.aeozdash.components.configcard import forms
from aeoz.applications.aeozdash.components.theme import (
    AEOZDASH_HTMX_CONFIG,
    inline_script,
)
from aeoz.config.config import ConfigEOS

if TYPE_CHECKING:
    from playwright.sync_api import Browser, ConsoleMessage, Page, Request, Route

pytestmark = pytest.mark.browser

# Console messages that are known and not caused by the page under test.
KNOWN_CONSOLE_NOISE = (
    # Tailwind's browser build warns about itself.
    "cdn.tailwindcss.com should not be used in production",
    # The configuration cards include the search box of the Config page in their requests.
    # The setup wizard shows the cards without that box, so htmx reports that it is missing.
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
# The search box of the Config page.
SEARCH_BOX = "input[name='search']"
# The cards and sections of the Config page.
CONFIG_SUMMARIES = "#page-content summary"
# The name of the element that has the focus.
FOCUSED_NAME = "() => document.activeElement?.getAttribute('name')"
# htmx 4 triggers ``htmx-after-settle`` on the swap target, then ``htmx-after-swap`` on the
# request source.
ARM_SETTLE = """() => {
    window.aeozdashSettled = false
    document.querySelector('#page-content').addEventListener(
        'htmx-after-swap', () => { window.aeozdashSettled = true }, { once: true })
}"""
SETTLED = "() => window.aeozdashSettled === true"
# htmx 4 triggers ``htmx-finally-request`` when it processed the answer of a request, also an
# answer that swaps nothing.
ARM_ANSWER = """() => {
    window.aeozdashAnswered = false
    document.addEventListener(
        'htmx-finally-request', () => { window.aeozdashAnswered = true }, { once: true })
}"""
ANSWERED = "() => window.aeozdashAnswered === true"
CLIPBOARD = "() => navigator.clipboard.readText()"
HIGHLIGHTED = """() => document.readyState === 'complete'
    && [...document.querySelectorAll('pre code:not(.nohighlight):not([data-highlighted])')]
        .every(block => !block.checkVisibility())"""


class TestChromiumStartFailure:
    """The message of a browser test when headless Chromium cannot be started."""

    @pytest.mark.parametrize(
        "error, fix",
        [
            (
                "chrome-headless-shell: error while loading shared libraries: libglib-2.0.so.0",
                "playwright install-deps chromium",
            ),
            (
                "Executable doesn't exist at /home/dev/.cache/ms-playwright",
                "playwright install chromium",
            ),
        ],
    )
    def test_names_the_fix(self, error: str, fix: str) -> None:
        """A missing library needs root (and the AI sandbox image), a missing browser does not."""
        message = chromium_start_failure(error)
        assert error in message
        assert fix in message
        assert ("ai/Dockerfile" in message) == ("libraries" in error)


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

    def swap(self, action: Callable[[], object]) -> None:
        """Run an action that makes htmx swap content. Return when htmx processed it.

        htmx attaches its behavior to the new content some time after the swap. An input or a
        submit that comes before that reaches the browser and not htmx.

        htmx 4 triggers ``htmx-after-swap`` on the request source after it settles the response.
        The page-content listener catches requests from its descendants, while ignoring other
        htmx requests on the page.

        Args:
            action: The action, for example typing into the search box.
        """
        self.page.evaluate(ARM_SETTLE)
        action()
        self.page.wait_for_function(SETTLED)

    def answer(self, action: Callable[[], object]) -> None:
        """Run an action that makes htmx send a request. Return when htmx processed the answer.

        The event ``htmx-finally-request`` comes also for an answer that swaps nothing, for
        example one with the status 500. For that answer ``swap()`` does not return.

        Args:
            action: The action, for example typing into the search box.
        """
        self.page.evaluate(ARM_ANSWER)
        action()
        self.page.wait_for_function(ANSWERED)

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
            "() => { const path = location.pathname.replace(/[^/]*$/, '');"
            " document.cookie = 'aeozdash_color_mode=dark; path=' + path;"
            " Object.defineProperty(document, 'hidden', { configurable: true, value: false });"
            " document.dispatchEvent(new Event('visibilitychange')); return document.cookie; }"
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
        dash.swap(lambda: dash.page.click("#wizard-next"))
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

    def test_roof_preview_resizes_and_keeps_candidate_numbers(self, dash: DashPage) -> None:
        """The preview fills its container and keeps labels tied to candidate colors."""
        page = dash.page
        tile = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2cAAAAASUVORK5CYII="
        )
        page.route(
            "**/aeozdash/wizard/location/map/tiles/**",
            lambda route: route.fulfill(status=200, content_type="image/png", body=tile),
        )
        assert dash.open_page("/aeozdash/wizard") == 200
        page.evaluate(
            """() => {
              const results = document.createElement('div');
              results.dataset.pvRoofResults = 'true';
              const colors = ['#d946ef', '#0ea5e9'];
              const geometry = [
                [[0, 0, 0], [12, 0, 0], [12, 8, 5], [0, 8, 5]],
                [[0, 0, 0], [12, 0, 0], [12, 8, 0], [0, 8, 0]]
              ];
              colors.forEach((color, index) => {
                const candidate = document.createElement('button');
                candidate.dataset.pvRoofCandidate = 'true';
                candidate.dataset.candidateIndex = String(index);
                candidate.dataset.roofColor = color;
                candidate.dataset.geometry = JSON.stringify([geometry[index]]);
                candidate.dataset.modelType = 'citygml';
                candidate.dataset.azimuth = String(90 + index * 90);
                candidate.dataset.tilt = '30';
                candidate.dataset.source = 'Bavaria LoD2';
                candidate.textContent = `Roof face ${index + 1}`;
                results.append(candidate);
              });
              const canvas = document.createElement('div');
              canvas.id = 'wizard-pv-roof-map';
              canvas.dataset.tileUrl = '/aeozdash/wizard/location/map/tiles/{z}/{x}/{y}';
              canvas.dataset.aerialTileUrl = '/aeozdash/wizard/location/map/tiles/aerial/{z}/{x}/{y}';
              canvas.dataset.aerialAvailable = 'true';
              canvas.dataset.streetLabel = 'Street map';
              canvas.dataset.aerialLabel = 'Bavaria aerial imagery';
              canvas.dataset.layerControlLabel = 'Select map layer';
              canvas.dataset.leafletJsUrl = '/aeozdash/assets/vendor/leaflet-1.9.4.js';
              canvas.dataset.leafletCssUrl = '/aeozdash/assets/vendor/leaflet-1.9.4.css';
              canvas.dataset.latitude = '48.0417578';
              canvas.dataset.longitude = '10.8579764';
              canvas.style.height = '20rem';
              canvas.style.width = '100%';
              results.append(canvas);
              const model = document.createElement('div');
              model.dataset.pvRoofModel = 'true';
              model.style.height = '20rem';
              model.style.width = '100%';
              results.append(model);
              document.querySelector('#page-content').append(results);
            }"""
        )
        page.wait_for_selector("[data-pv-roof-model] svg")
        page.wait_for_selector(".leaflet-control-layers-title:has-text('Select map layer')")
        sizes = page.eval_on_selector(
            "[data-pv-roof-model]",
            "model => { const outer = model.getBoundingClientRect();"
            "const inner = model.querySelector('svg').getBoundingClientRect();"
            "return [outer.width, outer.height, inner.width, inner.height]; }",
        )
        assert abs(sizes[0] - sizes[2]) < 1
        assert abs(sizes[1] - sizes[3]) < 1
        mapping = page.eval_on_selector_all(
            "[data-pv-roof-model] polygon",
            "polygons => polygons.map(polygon => [polygon.dataset.candidateIndex,"
            "polygon.getAttribute('fill'), polygon.nextElementSibling.textContent])",
        )
        assert sorted(mapping) == [["0", "#d946ef", "1"], ["1", "#0ea5e9", "2"]]
        page.set_viewport_size({"width": 1000, "height": 900})
        page.wait_for_function(
            "selector => { const model = document.querySelector(selector);"
            "const svg = model?.querySelector('svg');"
            "return svg && Math.abs(svg.getBoundingClientRect().width - model.getBoundingClientRect().width) < 1; }",
            arg="[data-pv-roof-model]",
        )
        assert [
            label.strip()
            for label in page.locator(".leaflet-control-layers label").all_text_contents()
        ] == [
            "Street map",
            "Bavaria aerial imagery",
        ]
        page.evaluate(
            """() => {
              const results = document.querySelector('[data-pv-roof-results]');
              const oldMap = results.querySelector('#wizard-pv-roof-map');
              oldMap.replaceWith(oldMap.cloneNode(false));
              document.dispatchEvent(new CustomEvent('htmx-after-swap', { detail: { target: results } }));
            }"""
        )
        page.wait_for_function(
            "document.querySelectorAll('#wizard-pv-roof-map.leaflet-container').length === 1"
        )
        assert page.locator("#wizard-pv-roof-map .leaflet-control-layers").count() == 1
        assert dash.errors == []

    def test_location_map_reopens_at_the_moved_pin(self, dash: DashPage) -> None:
        """Closing and reopening a map without saved coordinates keeps its pin and view aligned."""
        page = dash.page
        page.route(
            "**/location/map/tiles/**",
            lambda route: route.fulfill(
                status=200,
                content_type="image/png",
                body=b"\x89PNG\r\n\x1a\nempty tile",
            ),
        )
        assert dash.open_page("/aeozdash/wizard") == 200
        if page.locator("#wizard-location-map-panel").count() == 0:
            dash.swap(lambda: page.click("#wizard-step-location"))
        page.click("[data-location-map-open]")
        page.wait_for_selector("#wizard-location-map-canvas.leaflet-container")
        page.locator("#wizard-location-map-canvas").click(position={"x": 130, "y": 100})
        coordinate = page.locator("#wizard-location-map-coordinate").inner_text()
        assert coordinate.startswith("Latitude ")
        page.click("[data-location-map-close]")
        page.click("[data-location-map-open]")

        assert page.locator("#wizard-location-map-coordinate").inner_text() == coordinate
        assert dash.errors == []

    def test_find_devices_adds_a_device_that_was_not_found(self, dash: DashPage) -> None:
        """The card "Find devices" of the wizard adds a controller from its form, through htmx."""
        assert dash.open_page("/aeozdash/wizard") == 200
        dash.swap(lambda: dash.page.click("#wizard-step-control"))
        card = "#wizard-device-discovery"
        dash.page.wait_for_selector(card)
        fieldset = f"{card} fieldset[data-controller-type='sma:energy-meter']"
        dash.page.fill(f"{fieldset} input[name=device_id]", "browsermeter1")
        dash.page.fill(f"{fieldset} input[name=setting_serial]", "1900123456")
        dash.swap(lambda: dash.page.click(f"{card} button:has-text('Add device')"))
        dash.page.wait_for_function(
            "selector => document.querySelector(selector)?.innerHTML.includes('browsermeter1 was added')",
            arg=PAGE_CONTENT_SELECTOR,
        )
        assert dash.page.locator("#wizard[data-aeozdash-wizard-step='control']").count() == 1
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

    def test_wizard_copy_button_uses_the_selected_language(self, dash: DashPage) -> None:
        """The wizard localizes a copy button after its collapsed example opens."""
        page = dash.page
        assert dash.open_page("/aeozdash/wizard") == 200
        page.select_option(".aeozdash-language-form select", "de")
        page.wait_for_selector("html[lang=de]")
        page.click("#wizard-step-homeassistant")
        page.click("#wizard details > summary:text-is('Beispiel')")
        page.wait_for_selector("#wizard .hljs-copy-button:text-is('Kopieren')")
        assert dash.errors == []

    def test_language_switch_keeps_the_pv_wizard_step(self, dash: DashPage) -> None:
        """A language switch applies its cookie and reopens the step the visitor was using."""
        page = dash.page
        assert dash.open_page("/aeozdash/wizard") == 200
        dash.swap(lambda: page.click("#wizard-step-pv"))
        assert page.locator("#wizard[data-aeozdash-wizard-step='pv']").count() == 1

        page.select_option(".aeozdash-language-form select", "de")

        page.wait_for_selector("html[lang=de]")
        page.wait_for_selector("#wizard[data-aeozdash-wizard-step='pv']")
        assert page.locator(".aeozdash-language-form select").input_value() == "de"
        assert dash.errors == []

    def test_server_fallback_language_cookie_can_be_changed_by_the_selector(
        self, dash: DashPage
    ) -> None:
        """A fallback response cookie remains writable by the next language selection."""
        page = dash.page
        response = page.request.post(
            f"{dash.base_url}/aeozdash/language",
            form={"language": "de"},
            max_redirects=0,
        )
        assert response.status == 303
        assert "httponly" not in response.headers["set-cookie"].lower()

        page.goto(dash.base_url, wait_until="networkidle")
        with page.expect_response(
            lambda answer: urlsplit(answer.url).path == "/aeozdash/language"
        ) as language_response:
            page.select_option(".aeozdash-language-form select", "en")
        assert language_response.value.status == 303
        assert "set-cookie" not in language_response.value.headers
        page.wait_for_selector("html[lang=en]")

    def test_language_switch_keeps_a_pending_wizard_step(self, dash: DashPage) -> None:
        """A language change during step navigation restores the requested step."""
        page = dash.page
        assert dash.open_page("/aeozdash/wizard") == 200
        held: list[Route] = []
        page.route("**/aeozdash/wizard?*", held.append, times=1)
        with page.expect_request(
            lambda request: (
                urlsplit(request.url).path == "/aeozdash/wizard" and "wizard_step=pv" in request.url
            )
        ):
            page.click("#wizard-step-pv")
        assert held

        page.select_option(".aeozdash-language-form select", "de")
        page.wait_for_selector("html[lang=de]")
        page.wait_for_selector("#wizard[data-aeozdash-wizard-step='pv']")
        page.unroute_all(behavior="ignoreErrors")
        assert page.locator(".aeozdash-language-form select").input_value() == "de"
        assert dash.errors == []

    def test_config_highlights_a_value_when_its_section_opens(self, dash: DashPage) -> None:
        """A closed section costs no highlighting. An open one highlights what it shows."""
        assert dash.open_page("/aeozdash/configuration") == 200
        # The section of the last change comes back open
        closed = "#config-sections > details:not([open])"
        assert dash.page.locator(f"{closed} code[data-highlighted]").count() == 0
        # A device added by the wizard can put the first card inside more sections.
        # Open its ancestors but leave the card itself closed, with its summary visible.
        summary = dash.page.locator(
            f"{closed} summary:has(code.language-json)"
        ).first.element_handle()
        summary.evaluate(
            """summary => {
                let section = summary.closest('details').parentElement.closest('details');
                while (section) {
                    section.open = true;
                    section = section.parentElement.closest('details');
                }
            }"""
        )
        summary.wait_for_selector(".hljs-copy-button", state="attached")
        assert dash.page.locator(f"{closed} code[data-highlighted]").count() == 0
        # The changed section comes back open. Force a toggle event before the highlight module
        # has finished loading; every visible JSON value still needs its copy button.
        dash.page.evaluate("""() => fetch('/aeozdash/configuration', { method: 'PUT',
            body: new URLSearchParams(
                { action: 'update', key: 'pvforecast.provider', value: 'null' }) })""")
        dash.page.add_init_script("""document.addEventListener('readystatechange', () => {
            if (document.readyState === 'interactive') document.dispatchEvent(new Event('toggle'))
        })""")
        dash.page.reload(wait_until="networkidle")
        dash.page.wait_for_function(HIGHLIGHTED)
        highlighted = dash.page.locator("#config-sections pre:has(code[data-highlighted])")
        assert highlighted.count() > 0
        assert highlighted.locator(".hljs-copy-button").count() == highlighted.count()
        assert dash.errors == []

    def test_config_copy_buttons_reinitialize_on_history_restore(self, dash: DashPage) -> None:
        """A cached config page's copy buttons work after htmx history restore."""
        page = dash.page
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=dash.base_url)
        buttons = page.locator("#config-sections .hljs-copy-button")

        def copy_value(number: int) -> tuple[str, str]:
            """Copy a visible JSON value."""
            button = buttons.nth(number)
            button.wait_for(state="attached", timeout=3000)
            page.evaluate("() => navigator.clipboard.writeText('before')")
            button.evaluate("button => button.click()")
            page.locator("#config-sections .hljs-copy-button[data-copied=true]").nth(
                number
            ).wait_for(state="attached")
            copied = page.evaluate(CLIPBOARD).replace("\r\n", "\n")
            value = button.evaluate(
                "button => button.closest('pre')?.querySelector('code')?.textContent || ''"
            )
            return copied, value

        response = page.goto(f"{dash.base_url}/aeozdash/configuration", wait_until="networkidle")
        assert response is not None and response.status == 200
        page.evaluate("""() => fetch('/aeozdash/configuration', { method: 'PUT',
            body: new URLSearchParams(
                { action: 'update', key: 'pvforecast.provider', value: 'null' }) })""")
        page.add_init_script("""document.addEventListener('readystatechange', () => {
            if (document.readyState === 'interactive') document.dispatchEvent(new Event('toggle'))
        })""")
        page.reload(wait_until="networkidle")
        page.wait_for_selector(SEARCH_BOX)
        values = [copy_value(number) for number in range(2)]
        assert all(copied == value != "" for copied, value in values)
        page.evaluate(
            """() => document.dispatchEvent(new CustomEvent('htmx-before-history-restore', {
                detail: { cacheMiss: false },
            }))"""
        )
        assert page.locator(".hljs-copy-alert").count() == 0
        highlighted = page.locator("#config-sections pre:has(code[data-highlighted])")
        assert highlighted.count() > 0
        assert buttons.count() == highlighted.count()
        assert [copy_value(number) for number in range(2)] == values
        assert dash.errors == []

    def test_config_search_keeps_the_focus(self, dash: DashPage) -> None:
        """A person types a search in parts. The focus stays, and **Back** brings a part back.

        A search swaps only the cards of the page and leaves the box in the page. So the
        focus stays, and the keys of the next part go into the box. htmx 4 loads the pushed
        URL of a search again on **Back**, so the part before comes back with its text and its
        cards. The search waits 250 ms after the last key, and each swap needs an answer.
        """
        page = dash.page
        assert dash.open_page("/aeozdash/configuration") == 200
        assert page.url.endswith("/aeozdash/configuration")
        page.reload()
        page.wait_for_selector(SEARCH_BOX)
        assert page.locator(NAV_LINK_SELECTOR).count() > 0
        all_cards = page.locator(CONFIG_SUMMARIES).count()
        page.click(SEARCH_BOX)
        dash.swap(lambda: page.keyboard.type("general"))
        assert page.evaluate(FOCUSED_NAME) == "search"
        general_cards = page.locator(CONFIG_SUMMARIES).count()
        assert general_cards < all_cards
        dash.swap(lambda: page.keyboard.type(".lat"))
        assert page.evaluate(FOCUSED_NAME) == "search"
        assert page.locator(SEARCH_BOX).input_value() == "general.lat"
        assert page.locator(CONFIG_SUMMARIES).count() < general_cards
        page.go_back()
        page.wait_for_function(
            "selector => document.querySelector(selector)?.value === 'general'", arg=SEARCH_BOX
        )
        page.wait_for_load_state("networkidle")
        assert page.locator(CONFIG_SUMMARIES).count() == general_cards
        assert page.locator(NAV_LINK_SELECTOR).count() > 0
        assert dash.errors == []

    def test_config_search_back_brings_the_text_that_fits_the_cards(self, dash: DashPage) -> None:
        """A search fails between 2 searches. **Back** brings the text that fits the cards.

        The answer of a search pushes its URL into the history of the browser. An answer with
        the status 500 swaps nothing and pushes nothing. So **Back** brings the search before,
        with its text and its cards. The search waits 250 ms after the last key, and each swap
        needs an answer.
        """
        page = dash.page
        assert dash.open_page("/aeozdash/configuration") == 200
        page.click(SEARCH_BOX)
        dash.swap(lambda: page.keyboard.type("general"))
        general_cards = page.locator(CONFIG_SUMMARIES).count()

        def is_failed_search(url: str) -> bool:
            """Tell whether a request is the search ``general.lat``."""
            parts = urlsplit(url)
            searches = parse_qs(parts.query).get("search", [])
            return parts.path == "/aeozdash/configuration" and searches == ["general.lat"]

        def fail(route: Route) -> None:
            """Answer the search with the status 500."""
            route.fulfill(status=500, body="Internal Server Error")

        page.route(is_failed_search, fail)
        dash.answer(lambda: page.keyboard.type(".lat"))
        # The failed answer swaps nothing, so the cards of the search before stay.
        assert page.locator(CONFIG_SUMMARIES).count() == general_cards
        dash.swap(lambda: page.keyboard.type("itude"))
        assert page.locator(SEARCH_BOX).input_value() == "general.latitude"
        assert page.locator(CONFIG_SUMMARIES).count() < general_cards
        page.go_back()
        page.wait_for_function(
            "selector => document.querySelector(selector)?.value === 'general'", arg=SEARCH_BOX
        )
        page.wait_for_load_state("networkidle")
        assert page.locator(CONFIG_SUMMARIES).count() == general_cards
        page.unroute_all(behavior="ignoreErrors")
        # Only the browser writes a console error for the answer with the status 500.
        assert len(dash.errors) == 1
        assert "status of 500" in dash.errors[0]

    def test_config_search_keeps_keys_typed_during_a_search(self, dash: DashPage) -> None:
        """A person types slowly while the answers of a search come late. Each key stays.

        The test types ``lat`` with 300 ms between 2 keys. A route answers each search
        400 ms late. So a search is on its way when the next keys come. The search swaps
        only the cards and leaves the box in the page. So each key goes into the box, and
        only the newest answer reaches the cards. A newer search replaces one that is on
        its way. So the page sends the search ``lat`` before an answer for ``la`` comes.
        The case needs about 3 seconds, because only a pause between the keys shows the
        behavior.
        """
        page = dash.page
        assert dash.open_page("/aeozdash/configuration") == 200
        events: list[tuple[str, str]] = []

        def is_search(url: str) -> bool:
            """Tell whether a request is a search of the Config page."""
            parts = urlsplit(url)
            return parts.path == "/aeozdash/configuration" and "search=" in parts.query

        def record(kind: str, url: str) -> None:
            """Put a search that the page sent or got into the list of the events."""
            if is_search(url):
                events.append((kind, parse_qs(urlsplit(url).query)["search"][0]))

        def late_answer(route: Route) -> None:
            """Answer a search 400 ms late, as a slow server does."""
            response = route.fetch()
            page.wait_for_timeout(400)
            route.fulfill(response=response)

        page.on("request", lambda request: record("request", request.url))
        page.on("response", lambda response: record("response", response.url))
        page.route(is_search, late_answer)
        page.click(SEARCH_BOX)
        page.keyboard.type("lat", delay=300)
        page.wait_for_timeout(1500)
        assert page.locator(SEARCH_BOX).input_value() == "lat"
        response = requests.get(
            f"{dash.base_url}/aeozdash/configuration", params={"search": "lat"}, timeout=10
        )
        matching = response.text.count("<summary")
        assert matching > 0
        assert page.locator(CONFIG_SUMMARIES).count() == matching
        # A newer search does not wait for the answer of an older one.
        newest = events.index(("request", "lat"))
        assert ("response", "la") not in events[:newest]
        page.unroute_all(behavior="ignoreErrors")
        assert dash.errors == []

    def test_config_update_keeps_the_search(self, dash: DashPage) -> None:
        """A person changes a value while a search is active. The page keeps the search.

        The request of the card carries the search text, so the answer shows only the
        matching cards again and the search box keeps the text.
        """
        page = dash.page
        assert dash.open_page("/aeozdash/configuration") == 200
        all_cards = page.locator(CONFIG_SUMMARIES).count()
        page.click(SEARCH_BOX)
        dash.swap(lambda: page.keyboard.type("general.latitude"))
        cards = page.locator(CONFIG_SUMMARIES).count()
        assert cards < all_cards
        value_input = "#general-latitude-update-form input[type='text']"
        page.locator(value_input).evaluate("field => field.closest('details').open = true")
        page.fill(value_input, "48.137")
        with page.expect_response(
            lambda response: (
                urlsplit(response.url).path == "/aeozdash/configuration"
                and response.request.method == "PUT"
            )
        ) as response_info:
            dash.swap(lambda: page.press(value_input, "Enter"))
        assert response_info.value.ok
        assert page.locator(SEARCH_BOX).input_value() == "general.latitude"
        assert page.locator(CONFIG_SUMMARIES).count() == cards
        assert dash.errors == []

    def test_navigation_sends_no_search(self, dash: DashPage) -> None:
        """The navigation sends no search text, and htmx reports no missing search box.

        The navigation is on every page. A search that is active on the Config page must not
        reach the other pages. The case needs a few seconds, because it loads every page.
        """
        page = dash.page
        assert dash.open_page("/aeozdash/configuration") == 200
        page.click(SEARCH_BOX)
        dash.swap(lambda: page.keyboard.type("general.lat"))
        sent: list[Request] = []
        messages: list[str] = []
        page.on("request", sent.append)
        page.on("console", lambda message: messages.append(message.text))
        for path in dash.nav_paths():
            dash.open_page(path)
        assert sent
        assert all("search" not in parse_qs(urlsplit(request.url).query) for request in sent)
        assert all("search" not in parse_qs(request.post_data or "") for request in sent)
        assert [text for text in messages if "config-search" in text] == []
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


class TestFrameAncestorsInBrowser:
    """The browser applies the configured frame-ancestors policy."""

    def test_only_own_and_listed_pages_show_a_frame(
        self, chromium: Browser, config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Home Assistant Ingress is same-origin; a standalone dashboard has its own origin."""
        monkeypatch.setattr("sys.argv", ["aeozdash"])
        from aeoz.applications.aeozdash.main import app

        monkeypatch.setattr("aeoz.applications.aeozdash.main.config_eos", config_eos)
        config_eos.server.trusted_hosts = ["ha.test", "aeozdash.test"]
        config_eos.server.frame_ancestors = ["http://ha.test:8123"]
        client = TestClient(app)

        def answer(route: Route) -> None:
            url = urlsplit(route.request.url)
            if url.path == "/":
                route.fulfill(body=f"<iframe src='{url.query}'></iframe>", content_type="text/html")
                return
            response = client.get(url.path, headers={"Host": url.netloc})
            route.fulfill(
                status=response.status_code,
                headers=dict(response.headers),
                body=response.content,
            )

        context = chromium.new_context()
        try:
            page = context.new_page()
            page.route("**", answer)
            standalone = "http://aeozdash.test:8604/aeozdash/health"
            cases = (
                ("http://ha.test:8123", "http://ha.test:8123/aeozdash/health", True),
                ("http://ha.test:8123", standalone, True),
                ("http://evil.test", standalone, False),
            )
            for outer, frame, shown in cases:
                page.goto(f"{outer}/?{frame}")
                assert (page.frames[1].url == frame) is shown, (outer, page.frames[1].url)
                assert ("alive" in page.frames[1].content()) is shown
        finally:
            context.close()
