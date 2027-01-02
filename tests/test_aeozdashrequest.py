"""Requests to the AEOZdash application in this process, without servers."""

import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from babel.messages.catalog import Catalog, Message
from babel.messages.pofile import read_po
from bs4 import BeautifulSoup
from fasthtml.common import to_xml
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from aeoz.applications.aeozdash import context
from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.configcard import change
from aeoz.applications.aeozdash.pages import about, admin, plan, prediction, profile
from aeoz.applications.aeozdash.pages.wizard import page as wizard_page
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.config import ConfigEOS

INGRESS = "/api/hassio_ingress/visitor"


def _entry(catalog: Catalog, message_id: str) -> Message:
    """The entry of a text in a catalogue, which must be there."""
    entry = catalog.get(message_id)
    assert entry is not None
    return entry


@pytest.fixture
def dash(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The AEOZdash module."""
    monkeypatch.setattr("sys.argv", ["aeozdash"])
    from aeoz.applications.aeozdash import main as aeozdash

    return aeozdash


@pytest.fixture
def client(dash: Any) -> TestClient:
    return TestClient(dash.app)


class TestCompression:
    """Response compression and caching of the chart library."""

    def test_only_large_answers_are_compressed(self, client: TestClient) -> None:
        """Compression makes a small answer larger, so it is sent as it is."""
        small = client.get("/aeozdash/health")
        assert "content-encoding" not in small.headers
        assert small.headers["content-length"] == str(len(small.content))
        assert client.get("/aeozdash/about").headers["content-encoding"] == "gzip"

    @pytest.mark.parametrize("ingress", ["", INGRESS])
    def test_bokehjs_is_a_file_that_browsers_keep(self, client: TestClient, ingress: str) -> None:
        """The page links BokehJS instead of containing it, also below the Ingress path."""
        page = client.get("/", headers={"X-Ingress-Path": ingress} if ingress else {})
        assert f'action="{ingress}/aeozdash/language"' in page.text
        assert page.headers["content-encoding"] == "gzip"
        scripts = BeautifulSoup(page.text, "html.parser").select('script[src*="bokeh"]')
        assert len(scripts) == 1
        url = str(scripts[0]["src"])
        assert url.startswith(f"{ingress}/aeozdash/assets/")
        response = client.get(url.removeprefix(ingress))
        # AEOZdash inlines its other vendored libraries (about 1.4 MB).
        assert len(page.content) < 1_600_000
        assert response.content not in page.content
        assert response.status_code == 200
        assert "immutable" in response.headers["cache-control"]
        assert client.get("/aeozdash/assets/bokeh-0.0.0.min.js").status_code == 404

    def test_bokehjs_does_not_depend_on_the_cookies_or_the_language(
        self, client: TestClient
    ) -> None:
        """A browser loads a kept file again when a request header in ``Vary`` changes.

        Home Assistant sets a new cookie for each session, and the language is a cookie, too.
        """
        page = BeautifulSoup(client.get("/").text, "html.parser")
        script = page.select_one('script[src*="bokeh"]')
        assert script is not None
        response = client.get(str(script["src"]))
        assert response.status_code == 200
        assert response.headers["vary"] == "Accept-Encoding"
        assert "content-language" not in response.headers
        assert "Cookie" in client.get("/aeozdash/health").headers["vary"]


class TestIngress:
    def test_path_is_kept_per_request(
        self, dash: Any, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A visitor never gets links with the ingress path of another one."""
        monkeypatch.setattr(
            about, "About", lambda *args, **kwargs: context.request_url_for("footer")
        )

        def link(**headers: str) -> str:
            return client.get("/aeozdash/about", headers=headers).text

        assert f"{INGRESS}/aeozdash/footer" in link(**{"X-Ingress-Path": INGRESS})
        assert f"{INGRESS}/aeozdash/footer" in link(**{"X-Forwarded-Prefix": INGRESS})
        # A trailing slash of the prefix is ignored.
        assert f"{INGRESS}/aeozdash/footer" in link(**{"X-Forwarded-Prefix": INGRESS + "/"})
        assert f"{INGRESS}//" not in link(**{"X-Forwarded-Prefix": INGRESS + "/"})
        assert "hassio_ingress" not in link()
        assert "evil" not in link(**{"X-Ingress-Path": "//evil.example/"})
        assert context.request_url_for("footer") == "/aeozdash/footer"

    @pytest.mark.parametrize(
        ("prefix", "kept"),
        [
            ("/dash", False),
            ("/dash", True),
            ("/aeozdash", False),
            ("/aeozdash", True),
            ("/aeozdash/home", False),
            ("/aeozdash/home", True),
        ],
    )
    def test_pages_below_prefix(self, client: TestClient, prefix: str, kept: bool) -> None:
        """The proxy may strip or keep the prefix, also if the own routes start with it."""
        for path in ("", "/", "/favicon.ico", "/aeozdash/about"):
            response = client.get(
                (prefix if kept else "") + path, headers={"X-Forwarded-Prefix": prefix}
            )
            assert response.status_code == 200, path


class TestDisplayLanguage:
    """The language selector stores the choice before redirecting the dashboard."""

    @pytest.fixture
    def page(self, dash: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
        """The dashboard page, without the AEOZ application."""
        monkeypatch.setattr(dash, "About", lambda *args, **kwargs: "About page")
        monkeypatch.setattr(dash, "Footer", lambda *args, **kwargs: "Footer")

        def get(client: TestClient, **params: str) -> str:
            return client.get("/", params=params).text

        return get

    def test_language_redirect_keeps_ingress_and_page(self, client: TestClient) -> None:
        response = client.post(
            "/aeozdash/language",
            data={
                "language": "de",
                "page": "/aeozdash/plan",
                "query": "search=lat&display=chart",
            },
            headers={"X-Ingress-Path": INGRESS},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == (
            f"{INGRESS}/?page=%2Faeozdash%2Fplan&search=lat&display=chart"
        )
        assert "aeozdash_language=de" in response.headers["set-cookie"]
        assert f"Path={INGRESS}/" in response.headers["set-cookie"]

    def test_selector_submits_when_the_language_changes(self, client: TestClient) -> None:
        for prefix in ("", INGRESS):
            headers = {"X-Ingress-Path": prefix} if prefix else {}
            page = BeautifulSoup(client.get("/", headers=headers).text, "html.parser")
            selector = page.select_one(".aeozdash-language-form select")
            assert selector is not None
            onchange = selector.get("onchange")
            assert isinstance(onchange, str)
            assert "document.cookie" in onchange
            assert "Path=' + this.form.dataset.languageCookiePath" in onchange
            assert "this.form.requestSubmit()" in onchange
            form = selector.find_parent("form")
            assert form is not None
            assert form.get("data-language-cookie-path") == f"{prefix}/"

    def test_matching_browser_cookie_is_not_reissued(self, client: TestClient) -> None:
        client.cookies.set("aeozdash_language", "de", path="/")
        response = client.post(
            "/aeozdash/language", data={"language": "de"}, follow_redirects=False
        )
        assert response.status_code == 303
        assert "set-cookie" not in response.headers

    @pytest.mark.parametrize("page", ["", "https://evil.example/", "/aeozdash/assets/x.png"])
    def test_only_dashboard_pages_are_reopened(self, client: TestClient, page: str) -> None:
        response = client.post(
            "/aeozdash/language", data={"language": "en", "page": page}, follow_redirects=False
        )
        assert response.headers["location"] == "/"

    def test_language_not_shipped(self, client: TestClient) -> None:
        response = client.post("/aeozdash/language", data={"language": "xx"})
        assert response.status_code == 400
        assert "set-cookie" not in response.headers

    def test_page_in_the_chosen_language(self, client: TestClient, page: Any) -> None:
        assert ">Über<" not in page(client)
        changed = client.post("/aeozdash/language", data={"language": "de"})
        assert changed.status_code == 200
        assert changed.headers["content-language"] == "de"
        assert client.cookies.get("aeozdash_language") == "de"
        german = page(client)
        assert ">Über<" in german
        assert ">Prognose<" in german
        assert 'document.documentElement.lang = "de";' in german
        assert '<option value="de" selected lang="de">Deutsch</option>' in german

    def test_reopens_the_page(self, client: TestClient, page: Any) -> None:
        plan = page(client, page="/aeozdash/plan")
        assert 'hx-trigger="load"' in plan
        assert 'hx-get="/aeozdash/plan"' in plan
        assert "About page" not in plan
        direct = client.get("/aeozdash/plan", headers={"Accept": "text/html"})
        assert 'hx-replace-url="true"' in direct.text
        assert 'hx-trigger="load"' in direct.text
        assert "Footer" in direct.text
        # The search of a Config page that Back or a reload opens again goes to its loader.
        config = page(client, page="/aeozdash/configuration", search="general lat")
        assert 'hx-get="/aeozdash/configuration?search=general+lat"' in config
        assert "About page" in page(client, page="https://evil.example/")


class TestGetRequests:
    """A link to a page displays something, it never executes an action."""

    @pytest.mark.parametrize("path", ["/", "/aeozdash/footer"])
    def test_api_link_is_only_displayed_outside_ingress(
        self, client: TestClient, path: str
    ) -> None:
        """The footer links to the AEOZ application only when the browser can reach it."""
        direct = client.get(path)
        ingress = client.get(path, headers={"X-Ingress-Path": INGRESS})
        assert direct.status_code == ingress.status_code == 200
        direct_links = {
            str(tag["href"]) for tag in BeautifulSoup(direct.text, "html.parser").select("a[href]")
        }
        ingress_links = {
            str(tag["href"]) for tag in BeautifulSoup(ingress.text, "html.parser").select("a[href]")
        }
        api_links = {link for link in direct_links if link.endswith(":8603/docs")}
        assert len(api_links) == 1
        assert not api_links & ingress_links
        assert "https://aeoz.readthedocs.io/en/latest/" in ingress_links

    @pytest.mark.parametrize(
        "page, query, shown",
        [
            (
                "Profile",
                {"action": "delete", "kind": "inverter", "profile_name": "mine", "dark": "true"},
                {"kind": "inverter", "profile_name": "mine"},
            ),
            (
                "Wizard",
                {"action": "update", "key": "ems.mode", "value": "x", "wizard_step": "pv"},
                {"wizard_step": "pv"},
            ),
            (
                "Plan",
                {"category": "plan_option", "option": "energy_kwh", "open": "plan-chart"},
                {"open": "plan-chart"},
            ),
        ],
    )
    def test_only_display_parameters(
        self,
        dash: Any,
        client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        page: str,
        query: dict[str, str],
        shown: dict[str, str],
    ) -> None:
        received: list[dict] = []

        def render(aeoz: Any, data: dict, **kwargs: Any) -> str:
            received.append(data)
            return ""

        modules = {"Profile": profile, "Wizard": wizard_page, "Plan": plan}
        monkeypatch.setattr(modules[page], page, render)
        url = f"/aeozdash/{page.lower()}"

        assert client.get(url, params=query).status_code == 200
        assert client.post(url, data=query).status_code == 200

        assert received == [shown, query]

    def test_prediction_gets_no_query_values(
        self, dash: Any, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A link with an action can not reach the Prediction page, which reads no data.

        The color mode comes from the cookie (``ColorModeMiddleware``), not from the query.
        """
        received: list[tuple] = []

        def render(*args: Any, **kwargs: Any) -> str:
            """Stand-in for the page. It records what the route gives it."""
            received.append(args[1:])
            return ""

        monkeypatch.setattr(prediction, "Prediction", render)
        link = {"dark": "true", "action": "update", "key": "general.longitude", "value": "1.11"}

        assert client.get("/aeozdash/prediction", params=link).status_code == 200

        assert received == [()]


class TestColorMode:
    """The color mode of a request comes from the cookie the browser keeps it in."""

    @pytest.fixture
    def client(self) -> TestClient:
        def color_mode(request: Request) -> PlainTextResponse:
            return PlainTextResponse("dark" if context.dark_mode() else "light")

        app = Starlette(
            routes=[Route("/", color_mode)], middleware=[Middleware(context.ColorModeMiddleware)]
        )
        return TestClient(app)

    def test_color_mode_of_each_request(self, client: TestClient) -> None:
        light = client.get("/")
        assert light.text == "light"  # without the cookie, e.g. the very first request
        assert "Cookie" in light.headers["Vary"]
        client.cookies.set(context.COLOR_MODE_COOKIE, "dark")
        assert client.get("/").text == "dark"
        client.cookies.set(context.COLOR_MODE_COOKIE, "nonsense")
        assert client.get("/").text == "light"
        assert not context.dark_mode()


class TestPageActions:
    """Every page answers an action it does not know with an error, never with a crash."""

    @pytest.mark.parametrize(
        ("page", "data"),
        [
            ("/aeozdash/admin", {"category": "cache"}),
            ("/aeozdash/admin", {"category": "configuration"}),
            ("/aeozdash/admin", {"category": "database"}),
            ("/aeozdash/configuration", {}),
            ("/aeozdash/profile", {}),
            ("/aeozdash/wizard", {"wizard_step": "location"}),
        ],
    )
    def test_unknown_action_shows_an_error(
        self,
        dash: Any,
        aeoz_client_for: Callable[[Any], tuple[AeozClient, Any]],
        monkeypatch: pytest.MonkeyPatch,
        page: str,
        data: dict[str, str],
    ) -> None:
        from aeoz.applications.aeoz.main import app as aeoz_app

        aeoz, calls = aeoz_client_for(aeoz_app)
        monkeypatch.setattr(dash.page_services, "aeoz", aeoz)

        response = TestClient(dash.app, headers={"HX-Request": "true"}).post(
            page, data={**data, "action": "nonsense"}
        )

        assert response.status_code == 200
        assert "Unknown action 'nonsense'." in response.text
        # Nothing is changed on the AEOZ application
        assert all(method == "get" for method, _ in calls)


class TestAssets:
    def test_packaged_asset(self, client: TestClient) -> None:
        response = client.get("/aeozdash/assets/logo.png")
        assert response.status_code == 200
        assert response.content.startswith(b"\x89PNG")

    @pytest.mark.parametrize(
        "path, status", [("missing.png", 404), ("%2e%2e/plan.py", 403), ("%2Fetc/hosts", 403)]
    )
    def test_no_asset(self, client: TestClient, path: str, status: int) -> None:
        assert client.get(f"/aeozdash/assets/{path}").status_code == status


class TestLocationMap:
    def test_map_tile_relay_uses_the_aeoz_application(self, dash, client, monkeypatch) -> None:
        aeoz = MagicMock(spec=AeozClient)
        aeoz.map_tile.return_value = (b"tile", "image/png")
        monkeypatch.setattr(dash.page_services, "aeoz", aeoz)

        response = client.get("/aeozdash/wizard/location/map/tiles/17/12345/6543")

        assert response.status_code == 200
        assert response.content == b"tile"
        assert response.headers["content-type"] == "image/png"
        aeoz.map_tile.assert_called_once_with(17, 12345, 6543)


class TestConfigExport:
    @pytest.fixture(autouse=True)
    def directory(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        directory = tmp_path / "exports"
        directory.mkdir()
        monkeypatch.setattr(admin, "export_import_directory", directory)
        return directory

    @staticmethod
    def export(tag: str) -> str:
        data = {"category": "configuration", "action": "export_to_file", "export_to_file_tag": tag}
        _, cards = admin.AdminConfig(
            AeozClient("localhost", 8603, MagicMock()), data, {"ems": {"interval": 300}}, {}
        )
        return "".join(to_xml(card) for card in cards)

    def test_encrypted_download(self, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        password = "a&b=ä c+%20"
        download = MagicMock()
        download.return_value.content = b'{"format":"encrypted"}'
        download.return_value.status_code = 200
        download.return_value.headers = {"Content-Disposition": "attachment"}
        monkeypatch.setattr(AeozClient, "config_export", download)
        path = "/aeozdash/admin/config/export/secrets"
        assert client.post(path, data={}).status_code == 400
        download.assert_not_called()
        response = client.post(path, data={"password": password})
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.content == download.return_value.content
        download.assert_called_once_with(secrets=True, password=password)

    def test_export(self, directory: Path) -> None:
        assert "Exported to" in self.export("2026-07 winter.1")
        exported = directory / "eos_config_2026-07 winter.1.json"
        assert json.loads(exported.read_text()) == {"ems": {"interval": 300}}

    def test_restore_from_upload_uses_the_action_card_layout(self) -> None:
        _, cards = admin.AdminConfig(
            AeozClient("localhost", 8603, MagicMock()), None, {"ems": {"interval": 300}}, {}
        )
        page = BeautifulSoup("".join(to_xml(card) for card in cards), "html.parser")
        button = next(
            button
            for button in page.find_all("button")
            if button.get_text(strip=True) == "Restore from upload"
        )
        details = button.find_parent("details")
        summary = button.find_parent("summary")

        assert details is not None
        assert summary is not None
        assert summary.select_one(".aeozdash-admin-action-row") is not None
        assert summary.select_one(".aeozdash-admin-action-status") is not None
        assert summary.select_one("#restore_config_file") is not None
        assert summary.select_one("#restore_config_password") is not None
        assert details.select_one(".aeozdash-admin-action-description") is not None

    def test_backup_downloads_use_the_action_card_layout(self) -> None:
        _, cards = admin.AdminConfig(
            AeozClient("localhost", 8603, MagicMock()), None, {"ems": {"interval": 300}}, {}
        )
        page = BeautifulSoup("".join(to_xml(card) for card in cards), "html.parser")
        button = page.find("a", string="Download shareable configuration")

        assert button is not None
        details = button.find_parent("details")
        summary = button.find_parent("summary")
        assert details is not None
        assert summary is not None
        assert summary.select_one(".aeozdash-admin-action-row uk-icon[icon='download']") is not None
        assert summary.find("a", string="Download full backup") is not None
        assert summary.find("form", action="/aeozdash/admin/config/export/secrets") is not None
        assert details.select_one(".aeozdash-admin-action-description") is not None

    @pytest.mark.parametrize("tag", ["x/../../other", "/../other", "a\\b", "a\n"])
    def test_other_directories_are_refused(self, directory: Path, tag: str) -> None:
        before = set(directory.parent.rglob("*"))
        assert "Can not export" in self.export(tag)
        assert set(directory.parent.rglob("*")) == before

    def test_symbolic_links_are_refused(
        self, directory: Path, symlink_or_skip: Callable[[Path, Path], None]
    ) -> None:
        target = directory.parent / "target.json"
        target.write_text("{}")
        symlink_or_skip(directory / "eos_config_link.json", target)
        assert "Can not export" in self.export("link")
        assert target.read_text() == "{}"


class TestSubmittedSecrets:
    """The remembered updates are shown again, so there must not be a secret in them."""

    SECRET = "dummy-credential"

    @pytest.mark.parametrize("status", [200, 400])
    @pytest.mark.parametrize(
        "key, value, remembered_on_error",
        [
            ("elecprice.tibber.access_token", SECRET, "***"),
            ("elecprice.tibber", json.dumps({"access_token": SECRET, "x": 1}), '"x": 1'),
            ("elecprice.tibber", '{"access_token": "' + SECRET, ""),
            ("measurement.load_emr_keys", '["meter"]', '["meter"]'),
        ],
    )
    def test_not_remembered(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status: int,
        key: str,
        value: str,
        remembered_on_error: str,
    ) -> None:
        sent: list[Any] = []

        def put(method: str, url: str, json: Any, timeout: float) -> Any:
            assert method == "PUT"
            sent.append(json)
            response = MagicMock(status_code=status)
            # A success answers the configuration, an error its reason.
            response.json.return_value = {} if status == 200 else {"detail": f"Invalid: {value}"}
            return response

        transport = MagicMock()
        transport.request.side_effect = put
        view = VisitorView()

        change.apply_change(
            AeozClient("localhost", 8603, transport),
            {"action": "update", "key": key, "value": value},
            view,
        )

        latest = view.config_update_latest[key]
        if status == 200:
            assert latest["value"] == ""
        else:
            assert remembered_on_error in str(latest["value"])
        assert (latest["error"] is None) == (status == 200)
        if self.SECRET in value:
            assert self.SECRET in str(sent)
            assert self.SECRET not in f"{latest['value']} {latest['error']}"
        elif status == 400:
            assert value in str(latest["error"])


class TestTranslationFiles:
    """Translators download the template and the catalogues from the Admin page."""

    @pytest.mark.parametrize("filename", ["aeozdash.pot", "de.po"])
    def test_download(self, client: TestClient, filename: str) -> None:
        answer = client.get(f"/aeozdash/translations/{filename}")

        assert answer.status_code == 200
        assert answer.headers["content-type"].startswith("text/x-gettext")
        assert f'filename="{filename}"' in answer.headers["content-disposition"]
        assert b'msgid "' in answer.content

    @pytest.mark.parametrize("filename", ["fr.po", "en.po", "aeozdash.po", "..%2Fmain.py"])
    def test_other_files_are_not_served(self, client: TestClient, filename: str) -> None:
        assert client.get(f"/aeozdash/translations/{filename}").status_code == 404


class TestTranslationForm:
    """Translators translate in a form of the Admin page and download the result."""

    @staticmethod
    def two_texts() -> tuple[tuple[int, str], tuple[int, str]]:
        """Two texts without placeholders or plural forms: their fields and English texts."""
        from aeoz.applications.aeozdash.translationcoverage import form_texts

        texts = [
            (row.index, row.singular)
            for row in form_texts("fr", show_all=True)
            if row.plural is None and not row.placeholders and not row.multiline
        ]
        return texts[0], texts[1]

    def test_shipped_language(self, client: TestClient) -> None:
        answer = client.post("/aeozdash/translations", data={"action": "show", "language": "de"})

        assert answer.status_code == 200
        assert "All texts are translated." in answer.text

    def test_new_language(self, client: TestClient) -> None:
        answer = client.post("/aeozdash/translations", data={"action": "new", "language": "fr"})

        assert 'action="/aeozdash/translations/fr.po"' in answer.text

    def test_refused_language_in_the_display_language(self, client: TestClient) -> None:
        answer = client.post(
            "/aeozdash/translations",
            data={"action": "new", "language": "xx"},
            headers={"Accept-Language": "de"},
        )

        assert "'xx' ist keine bekannte Sprache." in answer.text

    def test_import_saves_the_file(
        self, client: TestClient, aeozdash_user_data_directory: Path
    ) -> None:
        catalogue = (
            'msgid ""\nmsgstr ""\n"Language: fr\\n"\n"Content-Type: text/plain; charset=utf-8\\n"\n\n'
            'msgid "Save"\nmsgstr "Sauvegarder"\n'
        )

        answer = client.post(
            "/aeozdash/translations",
            data={"action": "import", "show_all": "true"},
            files={"catalogue": ("fr.po", catalogue.encode(), "text/x-gettext")},
        )

        assert "Imported: 1 text of yours is saved." in answer.text
        assert 'action="/aeozdash/translations/fr.po"' in answer.text
        assert 'value="Sauvegarder"' in answer.text
        assert (aeozdash_user_data_directory / "translations" / "fr.po").is_file()

    def test_save_shows_the_texts_at_once(
        self, client: TestClient, aeozdash_user_data_directory: Path
    ) -> None:
        from aeoz.applications.aeozdash.translation import tr, using_display_language

        (first, first_text), _ = self.two_texts()

        answer = client.post(
            "/aeozdash/translations",
            data={"action": "save", "entered_language": "fr", f"t{first}_0": "Premier"},
        )

        assert "Saved: AEOZdash shows your translations now (1 text of yours)." in answer.text
        assert "Share" in answer.text and "Delete your translations" in answer.text
        assert (aeozdash_user_data_directory / "translations" / "fr.po").is_file()
        with using_display_language("fr"):
            assert tr(first_text) == "Premier"
        # The new language can be chosen
        chosen = client.post("/aeozdash/language", data={"language": "fr"}, follow_redirects=False)
        assert chosen.status_code == 303

        # The download holds the saved text
        catalog = read_po(io.BytesIO(client.get("/aeozdash/translations/fr.po").content), "fr")
        assert _entry(catalog, first_text).string == "Premier"

        # Deleted, the packaged texts apply again
        answer = client.post(
            "/aeozdash/translations", data={"action": "delete", "entered_language": "fr"}
        )
        assert "Deleted: AEOZdash shows the packaged texts again." in answer.text
        assert not (aeozdash_user_data_directory / "translations" / "fr.po").exists()
        with using_display_language("fr"):
            assert tr(first_text) == first_text
        assert client.get("/aeozdash/translations/fr.po").status_code == 404

    def test_save_of_nothing_writes_no_file(
        self, client: TestClient, aeozdash_user_data_directory: Path
    ) -> None:
        answer = client.post(
            "/aeozdash/translations", data={"action": "save", "entered_language": "fr"}
        )

        assert "(0 texts of yours)" in answer.text
        assert not (aeozdash_user_data_directory / "translations").exists()

    def test_save_that_fails_keeps_the_entered_texts(
        self, client: TestClient, aeozdash_user_data_directory: Path
    ) -> None:
        (first, _), _ = self.two_texts()
        aeozdash_user_data_directory.parent.mkdir(parents=True, exist_ok=True)
        aeozdash_user_data_directory.write_text("no directory", encoding="utf-8")

        answer = client.post(
            "/aeozdash/translations",
            data={"action": "save", "entered_language": "fr", f"t{first}_0": "Premier"},
        )

        assert "The translation cannot be saved in" in answer.text
        assert 'value="Premier"' in answer.text

    def test_show_all_keeps_the_entered_texts(self, client: TestClient) -> None:
        (first, _), _ = self.two_texts()

        answer = client.post(
            "/aeozdash/translations",
            data={
                "action": "show",
                "language": "fr",
                "show_all": "true",
                "entered_language": "fr",
                f"t{first}_0": "Premier",
            },
        )

        assert 'value="Premier"' in answer.text
        assert 'data-entered="true"' in answer.text

    def test_refused_input_keeps_the_entered_texts(self, client: TestClient) -> None:
        (first, _), _ = self.two_texts()

        answer = client.post(
            "/aeozdash/translations",
            data={
                "action": "new",
                "language": "xx",
                "entered_language": "fr",
                f"t{first}_0": "Premier",
            },
        )

        assert "'xx' is no known language." in answer.text
        assert 'action="/aeozdash/translations/fr.po"' in answer.text
        assert 'value="Premier"' in answer.text

    def test_other_language_drops_the_entered_texts(self, client: TestClient) -> None:
        (first, _), _ = self.two_texts()

        answer = client.post(
            "/aeozdash/translations",
            data={
                "action": "show",
                "language": "pl",
                "entered_language": "fr",
                f"t{first}_0": "Premier",
            },
        )

        assert 'action="/aeozdash/translations/pl.po"' in answer.text
        assert 'value="Premier"' not in answer.text

    def test_import_without_a_file(self, client: TestClient) -> None:
        answer = client.post("/aeozdash/translations", data={"action": "import"})

        assert "Choose a catalogue file (.po) to import." in answer.text

    def test_download(self, client: TestClient) -> None:
        (first, first_text), (second, second_text) = self.two_texts()

        answer = client.post(
            "/aeozdash/translations/fr.po",
            data={
                f"t{first}_0": "Premier",
                f"t{second}_0": "Deux\r\nlignes",
                f"t{second}_check": "on",
            },
        )

        assert answer.status_code == 200
        assert answer.headers["content-type"].startswith("text/x-gettext")
        assert 'filename="fr.po"' in answer.headers["content-disposition"]
        catalog = read_po(io.BytesIO(answer.content), locale="fr")
        assert _entry(catalog, first_text).string == "Premier"
        assert _entry(catalog, second_text).string == "Deux\nlignes"
        assert _entry(catalog, second_text).fuzzy

    def test_download_with_all_texts(self, client: TestClient) -> None:
        """A form with all texts has more fields than Starlette takes by default."""
        data = {f"t{index}_{form}": "" for index in range(600) for form in range(2)}

        assert client.post("/aeozdash/translations/fr.po", data=data).status_code == 200

    @pytest.mark.parametrize("filename", ["en.po", "xx.po", "fr.txt", "fr"])
    def test_download_names_a_language(self, client: TestClient, filename: str) -> None:
        assert client.post(f"/aeozdash/translations/{filename}", data={}).status_code == 404
