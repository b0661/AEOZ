"""Tests of the AEOZ application (``aeoz.applications.aeoz``), see ADR 0017.

The EOS server (``aeoz.server.eos``) is tested in ``tests/test_server.py``.
"""

import re
import time
from http import HTTPStatus

import pytest
import requests

from aeoz.server.server import get_host_ip


@pytest.fixture
def aeoz_client(config_eos):
    """In-process client of the AEOZ application."""
    from fastapi.testclient import TestClient

    from aeoz.applications.aeoz.main import app

    return TestClient(app, follow_redirects=False)


class TestAeozHealth:
    """Health endpoint of the AEOZ application."""

    def test_health_reports_alive(self, aeoz_client):
        response = aeoz_client.get("/v1/health")

        assert response.status_code == HTTPStatus.OK
        assert response.json()["status"] == "alive"


class TestAeozApplicationsConfig:
    """The ``applications`` configuration section through the AEOZ application REST API."""

    def test_aeozdash_plan_settings_roundtrip(self, aeoz_client, config_eos):
        """AEOZdash stores its plan page settings at applications/aeozdash/plan."""
        response = aeoz_client.put(
            "/v1/config/applications/aeozdash/plan/plan_table_open", json=True
        )
        assert response.status_code == HTTPStatus.OK

        response = aeoz_client.get("/v1/config")
        assert response.status_code == HTTPStatus.OK
        assert response.json()["applications"]["aeozdash"]["plan"]["plan_table_open"] is True
        assert config_eos.applications.aeozdash.plan.plan_table_open is True
        assert config_eos.eosdash.plan.plan_table_open is False



class TestAeozdashRedirect:
    """Redirects of the AEOZ application to AEOZdash target an address the client can reach.

    Same rules as for AEOZdash (see ``tests/test_server.py``), with the settings in
    ``server.aeozdash`` and the AEOZdash paths ``/aeozdash/...``.
    """

    @pytest.fixture
    def client(self, config_eos):
        from fastapi.testclient import TestClient

        from aeoz.applications.aeoz.main import app

        config_eos.server.aeozdash.host = "127.0.0.1"
        config_eos.server.aeozdash.port = 8604
        return TestClient(app, follow_redirects=False)

    @pytest.mark.parametrize("host", ["localhost:8603", "127.0.0.1:8603"])
    def test_root_redirect_uses_request_host(self, client, host):
        """The root redirect points to the host the client used, not to the bind address."""
        response = client.get("/", headers={"Host": host})
        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == f"http://{host.split(':')[0]}:8604/"

    def test_root_redirect_uses_host_ip_of_the_eos_machine(self, client):
        """Access by the IP address of the EOS machine redirects to that address."""
        host_ip = get_host_ip()
        response = client.get("/", headers={"Host": f"{host_ip}:8603"})
        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == f"http://{host_ip}:8604/"

    def test_root_redirect_ignores_untrusted_forwarded_headers(self, client):
        """Raw forwarding headers cannot override the public dashboard address."""
        response = client.get(
            "/",
            headers={
                "Host": "localhost",
                "X-Forwarded-Host": "eos.example.com",
                "X-Forwarded-Proto": "https",
            },
        )
        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == "http://localhost:8604/"

    def test_root_redirect_keeps_local_host(self, client):
        """Local access still redirects to the local AEOZdash."""
        response = client.get("/", headers={"Host": "127.0.0.1:8603"})
        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == "http://127.0.0.1:8604/"

    def test_untrusted_request_host_is_not_reflected(self, client):
        """An unknown Host header must not become the redirect target."""
        response = client.get("/", headers={"Host": "attacker.example"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert "attacker.example:8604" not in response.text
        assert "server.aeozdash.public_url" in response.text

    def test_untrusted_request_host_on_unknown_path(self, client):
        """The 404 page offers no link for an unknown Host header."""
        response = client.get("/no-such-page", headers={"Host": "attacker.example"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert "attacker.example:8604" not in response.text

    def test_aeozdash_path_redirect_keeps_path(self, client):
        """The path is preserved when redirecting to AEOZdash."""
        response = client.get("/aeozdash/health", headers={"Host": "localhost:8603"})
        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == "http://localhost:8604/aeozdash/health"

    def test_encoded_path_stays_in_dashboard_path(self, client, config_eos) -> None:
        """Escaped filename characters stay in the path under the public base URL."""
        config_eos.server.aeozdash.public_url = "https://energy.example.com/dashboard"
        path = "/aeozdash/export%3Fweekly%23summary"

        response = client.get(path, headers={"Host": "localhost:8603"})

        assert response.status_code == HTTPStatus.SEE_OTHER
        assert response.headers["location"] == f"https://energy.example.com/dashboard{path}"

    @pytest.mark.parametrize(
        ("path", "expected"),
        [("aeozdash/assets/../health", "aeozdash/health"), ("aeozdash/assets/..", "aeozdash/")],
    )
    def test_sanitizer_normalizes_path_segments(self, path: str, expected: str) -> None:
        """Dot segments resolve before the path is appended to the dashboard base."""
        from aeoz.applications.aeoz.main import _sanitize_redirect_path

        assert _sanitize_redirect_path(path) == expected

    @pytest.mark.parametrize(
        "path",
        [
            "/aeozdash:payload",
            "/aeozdash+custom:payload",
            "/aeozdash:%09payload",
            "/aeozdash:%0Apayload",
        ],
    )
    def test_scheme_bearing_path_is_rejected(self, client, path):
        """User paths must not replace the configured dashboard URL with a scheme."""
        response = client.get(path, headers={"Host": "localhost:8603"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert "location" not in response.headers

    @pytest.mark.parametrize(
        "path",
        ["aeozdash:payload", "./aeozdash:payload", "aeozdash:\tpayload", "aeozdash:\npayload"],
    )
    def test_sanitizer_rejects_schemes_after_normalization(self, path):
        """Normalization must not turn an accepted path into a scheme-bearing URL."""
        from aeoz.applications.aeoz.main import _sanitize_redirect_path

        assert _sanitize_redirect_path(path) is None

    def test_unknown_path_error_page_links_to_request_host(self, client):
        """The 404 page links to AEOZdash on the host the client used."""
        response = client.get("/no-such-page", headers={"Host": "localhost:8603"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        # The link must be real HTML, the error page escapes the message it is given.
        assert "&lt;a href" not in response.text
        # Compare the whole link target, a substring check would also accept a foreign host.
        hrefs = [href for href in re.findall(r'href="([^"]*)"', response.text) if href != "/docs"]
        assert hrefs == ["http://localhost:8604/"]

    def test_error_page_escapes_request_url(self, client):
        """A crafted URL is shown as text, never as markup."""
        response = client.get(
            "/%3Cscript%3Ealert(1)%3C/script%3E", headers={"Host": "localhost:8603"}
        )
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert "<script>alert(1)</script>" not in response.text

    @pytest.mark.parametrize("host", ["[::1]", "[::1]:8603"])
    def test_direct_ipv6_preserves_address(self, client, host):
        """An IPv6 address keeps its brackets in the redirect."""
        response = client.get("/", headers={"Host": host})
        assert response.headers["location"] == "http://[::1]:8604/"

    def test_untrusted_ipv6_host_is_not_reflected(self, client):
        """An IPv6 address that the configuration does not know is not reflected."""
        response = client.get("/", headers={"Host": "[2001:db8::1234]:8603"})
        assert response.status_code == HTTPStatus.NOT_FOUND
        assert "2001:db8::1234" not in response.headers.get("location", "")

    @pytest.mark.parametrize(
        "public_url",
        [
            "https://energy.example.com",
            "https://energy.example.com:443",
            "https://energy.example.com:9443/dashboard",
            "https://[2001:db8::1234]/dashboard",
        ],
    )
    def test_public_url_preserves_proxy_port_and_prefix(self, client, config_eos, public_url):
        config_eos.server.aeozdash.public_url = public_url + "/"
        headers = {"Host": "internal:8603", "X-Forwarded-Host": "wrong.example"}
        response = client.get("/", headers=headers)
        assert response.headers["location"] == public_url + "/"
        response = client.get("/aeozdash/health", headers=headers)
        assert response.headers["location"] == public_url + "/aeozdash/health"
        response = client.get("/missing", headers=headers)
        hrefs = [href for href in re.findall(r'href="([^"]*)"', response.text) if href != "/docs"]
        assert hrefs == [public_url + "/"]

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "/dashboard",
            "//example.com",
            "ftp://example.com",
            "https://user:password@example.com",
            "https://example.com?token=a",
            "https://example.com#fragment",
            "https://example.com:99999",
            "https://example.com:0",
            "https://example.com\\evil",
            "https://example.com/\nheader",
            "https://example.com/a b",
        ],
    )
    def test_invalid_public_url_rejected(self, config_eos, value):
        with pytest.raises(ValueError):
            config_eos.server.aeozdash.public_url = value


class TestAeozServer:
    """The AEOZ application starts AEOZdash and redirects to it (separate server processes)."""

    eos_application = "aeoz"

    def test_aeoz_and_aeozdash_alive(self, server_setup_for_class):
        """Both servers answer their health endpoints."""
        server = server_setup_for_class["server"]
        eosdash_server = server_setup_for_class["eosdash_server"]
        timeout = server_setup_for_class["timeout"]

        result = requests.get(f"{server}/v1/health", timeout=10)
        assert result.status_code == HTTPStatus.OK
        assert result.json()["status"] == "alive"

        # AEOZdash is started by the AEOZ application, it may need some time.
        deadline = time.monotonic() + timeout
        error = None
        while time.monotonic() < deadline:
            try:
                result = requests.get(f"{eosdash_server}/aeozdash/health", timeout=2)
                if result.status_code == HTTPStatus.OK:
                    break
            except requests.RequestException as e:
                error = e
            time.sleep(1)
        else:
            pytest.fail(f"AEOZdash did not start at {eosdash_server}: {error}")
        assert result.json()["status"] == "alive"

        result = requests.get(f"{server}/aeozdash/health", allow_redirects=False, timeout=10)
        assert result.status_code == HTTPStatus.SEE_OTHER
        assert result.headers["location"] == f"{eosdash_server}/aeozdash/health"
