import re
import time
from http import HTTPStatus
from unittest.mock import patch

import pytest
import requests
from bs4 import BeautifulSoup

from aeoz.applications.aeozdash import context
from aeoz.applications.aeozdash.context import request_url_for

# Seconds a request to a test server may take; a prediction update may fetch data online.
REQUEST_TIMEOUT = 60

# -----------------------------------------------------
# URL filtering logic
# -----------------------------------------------------

ALLOWED_PREFIXES = [
    "/api/hassio_ingress/",
    "http://",
    "https://",  # external URLs
    "mailto:",
    "tel:",  # contact URLs
    "#",  # anchor links
    "data:",  # embedded content, not a link
]


def is_allowed_prefix(url: str) -> bool:
    return any(url.startswith(p) for p in ALLOWED_PREFIXES)


ABSOLUTE_URL = re.compile(r"^/[^/].*")
RELATIVE_PARENT = re.compile(r"^\.\./")
WS_REGEX = re.compile(r'new\s+WebSocket\s*\(\s*[\'"]([^\'"]*)[\'"]')


# -----------------------------------------------------
# Core HTML parser
# -----------------------------------------------------


def scan_html_for_link_issues(html: str):
    soup = BeautifulSoup(html, "html.parser")

    found_absolute: list[str] = []
    found_relative_up: list[str] = []
    all_urls = []

    def add_issue(lst, tag, attr, value) -> None:
        lst.append(f"<{tag.name} {attr}='{value}'>")

    for tag in soup.find_all(True):
        for attr in ("href", "src", "action"):
            if attr not in tag.attrs:
                continue

            value = tag[attr]
            if not isinstance(value, str):
                continue

            all_urls.append(value)

            # (1) absolute URL
            if ABSOLUTE_URL.match(value) and not is_allowed_prefix(value):
                add_issue(found_absolute, tag, attr, value)

            # (2) relative going up
            if RELATIVE_PARENT.match(value):
                add_issue(found_relative_up, tag, attr, value)

    # (3) mixed usage check: both absolute + relative appear
    used_absolute = any(u.startswith("/") for u in all_urls if not is_allowed_prefix(u))
    used_relative = any(not u.startswith("/") for u in all_urls if not is_allowed_prefix(u))

    mixed_usage = used_absolute and used_relative

    # (4) detect absolute WebSocket URLs in JS
    ws_bad = []
    for m in WS_REGEX.findall(html):
        if m.startswith("/") and not is_allowed_prefix(m):
            ws_bad.append(m)

    return found_absolute, found_relative_up, mixed_usage, ws_bad


# htmx 2 passed these attributes on to the elements within; htmx 4 does so only if the
# attribute is marked as inherited (``hx-target-inherited``, metaCharacter "-").
HTMX_INHERITABLE = (
    "hx-target",
    "hx-swap",
    "hx-include",
    "hx-indicator",
    "hx-vals",
    "hx-confirm",
    "hx-headers",
    "hx-sync",
    "hx-encoding",
    "hx-select",
    "hx-push-url",
    "hx-validate",
    "hx-params",
    "hx-disabled-elt",
    "hx-ext",
)
# htmx 2 merged these attributes of all ancestors into the request, even if the element has its own.
HTMX_MERGED = ("hx-vals", "hx-headers")
HTMX_VERBS = ("hx-get", "hx-post", "hx-put", "hx-patch", "hx-delete")


def find_implicit_htmx_inheritance(html: str) -> list[str]:
    """Find request elements that rely on an htmx attribute of an ancestor without marking it.

    Args:
        html: Page HTML.

    Returns:
        One description per element and attribute that htmx 4 no longer inherits.
    """
    soup = BeautifulSoup(html, "html.parser")
    issues = []
    for element in soup.find_all(lambda tag: any(tag.has_attr(verb) for verb in HTMX_VERBS)):
        for name in HTMX_INHERITABLE:
            own = element.has_attr(name) or element.has_attr(f"{name}-inherited")
            if own and name not in HTMX_MERGED:
                continue
            parent = element.find_parent(lambda tag: tag.has_attr(name))
            if parent is not None:
                issues.append(
                    f"<{element.name} id={element.get('id')!r}> {name} of "
                    f"<{parent.name} id={parent.get('id')!r}>"
                )
    return issues


def collect_testable_routes(app):
    urls = []
    for r in app.routes:
        if not hasattr(r, "path"):
            continue
        path = r.path

        # skip API-style or binary endpoints:
        if path.startswith("/api"):
            continue
        # A full config backup is intentionally disabled unless the operator opts in.
        if path == "/aeozdash/admin/config/export/secrets":
            continue
        if path.endswith(".js") or path.endswith(".css"):
            continue
        # Routes with path parameters (e.g. the assets) are not pages to request as they are.
        if "{" in path:
            continue
        # Form targets such as the language selection answer POST only.
        if "GET" not in (getattr(r, "methods", None) or {"GET"}):
            continue

        urls.append(path)
    return sorted(set(urls))


class TestAEOZdash:
    def _assert_server_alive(self, base_url: str, timeout: int):
        """Poll the /aeozdash/health endpoint until it's alive or timeout reached."""
        startup = False
        error = ""
        result = None

        for _ in range(int(timeout / 3)):
            try:
                result = requests.get(f"{base_url}/aeozdash/health", timeout=2)
                if result.status_code == HTTPStatus.OK:
                    startup = True
                    break
                error = f"{result.status_code}, {str(result.content)}"
            except Exception as ex:
                error = str(ex)
            time.sleep(3)

        assert startup, f"Connection to {base_url}/aeozdash/health failed: {error}"
        assert result is not None
        assert result.json()["status"] == "alive"

    def test_aeozdash_started(self, server_setup_for_class, is_system_test):
        """Test the AEOZdash server is started by the AEOZ application."""
        aeozdash_server = server_setup_for_class["aeozdash_server"]
        timeout = server_setup_for_class["timeout"]
        self._assert_server_alive(aeozdash_server, timeout)

    def test_aeozdash_proxied_by_aeoz(self, server_setup_for_class, is_system_test):
        """Test the AEOZdash server proxied by the AEOZ application."""
        server = server_setup_for_class["server"]
        timeout = server_setup_for_class["timeout"]
        self._assert_server_alive(server, timeout)

    def test_ingress_safe_links(self, server_setup_for_class, monkeypatch, tmp_path):
        base = server_setup_for_class["aeozdash_server"]
        # The fixture waits for EOS only; EOS starts AEOZdash after its own startup.
        self._assert_server_alive(base, server_setup_for_class["timeout"])

        with patch("aeoz.applications.aeozdash.context.ROOT_PATH", "/api/hassio_ingress/TOKEN/"):
            eos_dir = tmp_path
            monkeypatch.setenv("AEOZ_DIR", str(eos_dir))
            monkeypatch.setenv("AEOZ_CONFIG_DIR", str(eos_dir))

            # Import with environment vars set to prevent creation of EOS.config.json in wrong dir.
            from aeoz.applications.aeozdash.main import app

            for path in collect_testable_routes(app):
                url = f"{base}{path}"
                resp = requests.get(url, timeout=REQUEST_TIMEOUT)
                resp.raise_for_status()

                abs_issues, rel_up_issues, mixed_usage, ws_issues = scan_html_for_link_issues(
                    resp.text
                )

                # assert not abs_issues, (
                #    f"Forbidden absolute paths detected on {path}:\n" +
                #    "\n".join(abs_issues)
                # )

                assert not rel_up_issues, (
                    f"Relative paths navigating up (`../`) detected on {path}:\n"
                    + "\n".join(rel_up_issues)
                )

                assert not mixed_usage, f"Mixed absolute/relative linking detected on page {path}"

                assert not ws_issues, (
                    f"Forbidden WebSocket paths detected on {path}:\n" + "\n".join(ws_issues)
                )

    def test_no_implicit_htmx_inheritance(self, server_setup_for_class):
        """No page relies on htmx 2's implicit attribute inheritance (htmx 4 has none)."""
        from aeoz.applications.aeozdash.pages.wizard.page import WIZARD_STEPS

        base = server_setup_for_class["aeozdash_server"]
        self._assert_server_alive(base, server_setup_for_class["timeout"])

        home = requests.get(f"{base}/", timeout=30)
        home.raise_for_status()
        pages = {"/": home.text}
        nav = re.findall(r'<a[^>]*class="aeozdash-nav-link[^"]*"[^>]*hx-get="([^"]+)"', home.text)
        nav += re.findall(r'<a[^>]*hx-get="([^"]+)"[^>]*class="aeozdash-nav-link', home.text)
        assert len(set(nav)) == 8
        for path in sorted(set(nav)):
            response = requests.get(f"{base}{path}", timeout=60)
            response.raise_for_status()
            pages[path] = response.text
        for step in WIZARD_STEPS.steps():
            response = requests.get(
                f"{base}/aeozdash/wizard", params={"wizard_step": step.id}, timeout=60
            )
            response.raise_for_status()
            pages[f"/aeozdash/wizard?wizard_step={step.id}"] = response.text

        issues = {
            path: found
            for path, html in pages.items()
            if (found := find_implicit_htmx_inheritance(html))
        }
        assert issues == {}

    @pytest.mark.parametrize(
        "root_path,path,expected",
        [
            ("/", "/aeozdash/footer", "/aeozdash/footer"),
            ("/", "aeozdash/footer", "/aeozdash/footer"),
            ("/", "footer", "/aeozdash/footer"),
            ("/", "aeozdash/assets/logo.png", "/aeozdash/assets/logo.png"),
            (
                "/api/hassio_ingress/TOKEN/",
                "/api/hassio_ingress/TOKEN/aeozdash/footer",
                "/api/hassio_ingress/TOKEN/aeozdash/footer",
            ),
            (
                "/api/hassio_ingress/TOKEN/",
                "/aeozdash/footer",
                "/api/hassio_ingress/TOKEN/aeozdash/footer",
            ),
            (
                "/api/hassio_ingress/TOKEN/",
                "aeozdash/footer",
                "/api/hassio_ingress/TOKEN/aeozdash/footer",
            ),
            ("/api/hassio_ingress/TOKEN/", "footer", "/api/hassio_ingress/TOKEN/aeozdash/footer"),
            (
                "/api/hassio_ingress/TOKEN/",
                "assets/logo.png",
                "/api/hassio_ingress/TOKEN/aeozdash/assets/logo.png",
            ),
        ],
    )
    def test_request_url_for(self, root_path, path, expected):
        """Test that request_url_for produces absolute non-rewritable URLs.

        Args:
            root_path (str): Root path.
            path (str): Path passed to request_url_for().
            expected (str): Final produced path.
        """
        result = request_url_for(path, root_path=root_path)
        assert result == expected, (
            f"URL rewriting mismatch. "
            f"root_path={root_path}, path={path}, expected={expected}, got={result}"
        )

        # Test fallback to the root path of the current request
        token = context._request_root_path.set(root_path)
        try:
            result = request_url_for(path, root_path=None)
        finally:
            context._request_root_path.reset(token)

        assert result == expected, (
            f"URL rewriting mismatch. "
            f"root_path={root_path}, path={path}, expected={expected}, got={result}"
        )
