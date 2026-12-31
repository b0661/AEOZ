"""Tests of the AEOZ application (``aeoz.applications.aeoz``), see ADR 0017.

The shared server functions (``aeoz.server``) are tested in ``tests/test_server.py``.
"""

import asyncio
import importlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from http import HTTPStatus
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, Mock

import lmdb
import psutil
import pytest
import requests
import uvicorn
import yaml
from conftest import cleanup_aeoz_aeozdash, is_owned_pid
from loguru import logger

from aeoz.config.config import ConfigEOS, ConfigSaveMode
from aeoz.core.dataabc import DataContainer
from aeoz.core.version import __version__
from aeoz.server.retentionmanager import RetentionManager
from aeoz.server.server import get_default_host, get_host_ip, wait_for_port_free

# Seconds a request to a test server may take; a prediction update may fetch data online.
REQUEST_TIMEOUT = 60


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


class TestRequestAddress:
    """Browser write requests must use the address that served the page."""

    def test_api_rejects_write_from_other_address(self, aeoz_client):
        response = aeoz_client.put(
            "/v1/config",
            json={},
            headers={"Origin": "https://other.example", "Host": "home.example"},
        )
        assert response.status_code == HTTPStatus.FORBIDDEN

    def test_aeozdash_rejects_write_from_other_address(self, config_eos):
        from fastapi.testclient import TestClient

        from aeoz.applications.aeozdash.main import app

        response = TestClient(app).post(
            "/",
            headers={"Origin": "https://other.example", "Host": "home.example"},
        )
        assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.parametrize(
    ("application", "path"),
    [("aeoz", "/v1/health"), ("aeozdash", "/aeozdash/health")],
)
class TestTrustedHostMiddleware:
    """Both applications enforce the configured host and frame policies."""

    def test_refuses_unknown_host(
        self,
        application: str,
        path: str,
        config_eos: ConfigEOS,
        aeoz_client: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from fastapi.testclient import TestClient

        client = aeoz_client
        if application == "aeozdash":
            from aeoz.applications.aeozdash import main as aeozdash

            monkeypatch.setattr(aeozdash, "config_eos", config_eos)
            client = TestClient(aeozdash.app)
        config_eos.server.trusted_hosts = ["trusted.example"]
        assert client.get(path, headers={"Host": "unknown.example"}).status_code == (
            HTTPStatus.FORBIDDEN
        )
        assert client.get(path, headers={"Host": "trusted.example"}).status_code == HTTPStatus.OK

    def test_adds_frame_policy(
        self, application: str, path: str, config_eos: ConfigEOS, aeoz_client: Any
    ) -> None:
        from fastapi.testclient import TestClient

        client = aeoz_client
        if application == "aeozdash":
            from aeoz.applications.aeozdash.main import app

            client = TestClient(app)
        config_eos.server.frame_ancestors = ["https://portal.example:8443"]
        response = client.get(path)
        assert response.headers["content-security-policy"] == (
            "frame-ancestors 'self' https://portal.example:8443"
        )


class TestAeozApplicationsConfig:
    """The ``applications`` configuration section through the AEOZ application REST API."""

    def test_no_aeozdash_settings(self, aeoz_client):
        """AEOZdash keeps its settings itself (ADR 0022): the AEOZ application has none of them."""
        response = aeoz_client.put(
            "/v1/config/applications/aeozdash/plan/plan_table_open", json=True
        )
        assert response.status_code != HTTPStatus.OK

        response = aeoz_client.get("/v1/config")
        assert response.status_code == HTTPStatus.OK
        assert "aeozdash" not in response.json()["applications"]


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

    @pytest.mark.parametrize(
        ("header", "prefix"),
        [(None, ""), ("/api/", "/api"), ("/v1", "/v1"), ("//evil.example", "")],
    )
    def test_api_docs_use_path_prefix_of_proxy(
        self, client: Any, header: Optional[str], prefix: str
    ) -> None:
        """The API documentation, its server and the links to it keep a valid path prefix."""
        headers = {"Host": "localhost:8603"}
        if header:
            headers["X-Forwarded-Prefix"] = header
        assert f"url: '{prefix}/openapi.json'" in client.get("/docs", headers=headers).text
        servers = client.get("/openapi.json", headers=headers).json().get("servers")
        assert servers == ([{"url": prefix}] if prefix else None)
        response = client.get("/site-map", headers=headers)
        assert response.headers["location"] == f"{prefix}/docs"
        assert client.get("/v1/health", headers=headers).status_code == HTTPStatus.OK
        missing = client.get("/missing", headers=headers).text
        assert f'href="{prefix}/docs"' in missing
        assert f"http://localhost:8603{prefix}/missing" in missing


class TestAeozServer:
    """The AEOZ application starts AEOZdash and redirects to it (separate server processes)."""

    def test_health_has_no_last_run_datetime_before_the_first_run(self, server_setup_for_class):
        """An AEOZ application that started without a run answers no last run time."""
        server = server_setup_for_class["server"]

        result = requests.get(f"{server}/v1/health", timeout=2)
        assert result.status_code == HTTPStatus.OK
        assert result.json()["energy-management"]["last_run_datetime"] is None

    def test_aeoz_and_aeozdash_alive(self, server_setup_for_class):
        """Both servers answer their health endpoints."""
        server = server_setup_for_class["server"]
        aeozdash_server = server_setup_for_class["aeozdash_server"]
        timeout = server_setup_for_class["timeout"]

        result = requests.get(f"{server}/v1/health", timeout=10)
        assert result.status_code == HTTPStatus.OK
        assert result.json()["status"] == "alive"

        # AEOZdash is started by the AEOZ application, it may need some time.
        deadline = time.monotonic() + timeout
        error = None
        while time.monotonic() < deadline:
            try:
                result = requests.get(f"{aeozdash_server}/aeozdash/health", timeout=2)
                if result.status_code == HTTPStatus.OK:
                    break
            except requests.RequestException as e:
                error = e
            time.sleep(1)
        else:
            pytest.fail(f"AEOZdash did not start at {aeozdash_server}: {error}")
        assert result.json()["status"] == "alive"

        result = requests.get(f"{server}/aeozdash/health", allow_redirects=False, timeout=10)
        assert result.status_code == HTTPStatus.SEE_OTHER
        assert result.headers["location"] == f"{aeozdash_server}/aeozdash/health"

    def test_works_in_the_test_directory(self, server_setup_for_class, is_in_test_dir):
        """The server uses the configuration and data folders of the test."""
        server = server_setup_for_class["server"]
        eos_dir = server_setup_for_class["eos_dir"]

        # Assure server is running
        result = requests.get(f"{server}/v1/health", timeout=2)
        assert result.status_code == HTTPStatus.OK
        health = result.json()
        assert health["status"] == "alive"
        assert health["version"] == __version__

        result = requests.get(f"{server}/v1/config", timeout=2)
        assert result.status_code == HTTPStatus.OK

        # Get testing config
        config_json = result.json()
        config_folder_path = Path(config_json["general"]["config_folder_path"])
        config_file_path = Path(config_json["general"]["config_file_path"])
        data_folder_path = Path(config_json["general"]["data_folder_path"])
        data_ouput_path = Path(config_json["general"]["data_output_path"])
        # Assure we are working in test environment
        assert is_in_test_dir(config_folder_path, eos_dir)
        assert is_in_test_dir(config_file_path, eos_dir)
        assert is_in_test_dir(data_folder_path, eos_dir)
        assert is_in_test_dir(data_ouput_path, eos_dir)


def wait_for_aeozdash(aeozdash_server: str, timeout: float) -> int:
    """Return the PID of the AEOZdash that answers the health check."""
    deadline = time.monotonic() + timeout
    error = "no answer"
    while True:
        try:
            response = requests.get(f"{aeozdash_server}/aeozdash/health", timeout=2)
            if response.status_code == HTTPStatus.OK:
                return response.json()["pid"]
            error = f"{response.status_code}, {response.text}"
        except requests.RequestException as ex:
            error = str(ex)
        if time.monotonic() >= deadline:
            pytest.fail(f"Connection to {aeozdash_server}/aeozdash/health failed: {error}")
        time.sleep(0.5)


class TestAeozdashStop:
    """The AEOZ application stops the AEOZdash it started (Akkudoktor-EOS/EOS#1659)."""

    @pytest.mark.skipif(os.name == "nt", reason="Needs POSIX signals")
    @pytest.mark.asyncio
    async def test_stop_aeozdash_terminates_the_process(self, monkeypatch, tmp_path):
        """AEOZdash ends when the AEOZ application asks it to."""
        monkeypatch.setenv("AEOZ_DIR", str(tmp_path))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(tmp_path))

        from aeoz.applications.aeoz.api import startaeozdash

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            monkeypatch.setattr(startaeozdash, "aeozdash_proc", process)

            await startaeozdash.stop_aeozdash()

            assert process.returncode == -signal.SIGTERM
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    @pytest.mark.skipif(os.name == "nt", reason="Needs POSIX signals")
    @pytest.mark.asyncio
    async def test_stop_aeozdash_kills_after_the_timeout(self, monkeypatch, tmp_path):
        """AEOZdash that ignores the request is killed after the timeout."""
        monkeypatch.setenv("AEOZ_DIR", str(tmp_path))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(tmp_path))

        from aeoz.applications.aeoz.api import startaeozdash

        # The child prints when its handler ignores SIGTERM.
        ignore_sigterm = (
            "import signal, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n"
        )
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            ignore_sigterm,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            stdout = process.stdout
            assert stdout is not None
            assert await stdout.readline() == b"ready\n"
            monkeypatch.setattr(startaeozdash, "aeozdash_proc", process)
            monkeypatch.setattr(startaeozdash, "AEOZDASH_STOP_TIMEOUT", 0.5)

            await startaeozdash.stop_aeozdash()

            assert process.returncode == -signal.SIGKILL
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    @pytest.mark.skipif(os.name == "nt", reason="The stop of AEOZdash is verified on POSIX only")
    @pytest.mark.parametrize("stop", ["shutdown endpoint", "SIGTERM"])
    def test_server_shutdown_stops_aeozdash(self, server_setup_for_function, stop):
        """The AEOZdash that the AEOZ application started ends with it, its port is closed."""
        server = server_setup_for_function["server"]
        aeozdash_server = server_setup_for_function["aeozdash_server"]
        timeout = server_setup_for_function["timeout"]

        aeozdash = psutil.Process(wait_for_aeozdash(aeozdash_server, timeout))

        if stop == "SIGTERM":
            result = requests.get(f"{server}/v1/health", timeout=2)
            assert result.status_code == HTTPStatus.OK
            psutil.Process(result.json()["pid"]).send_signal(signal.SIGTERM)
        else:
            result = requests.post(f"{server}/v1/admin/server/shutdown", timeout=2)
            assert result.status_code == HTTPStatus.OK

        _, alive = psutil.wait_procs([aeozdash], timeout=timeout)
        assert not alive, "AEOZdash outlived the AEOZ application that started it"
        with pytest.raises(requests.RequestException):
            requests.get(f"{aeozdash_server}/aeozdash/health", timeout=2)

    @pytest.mark.skipif(os.name == "nt", reason="Server restart not supported on Windows")
    def test_server_restart_stops_the_old_aeozdash(self, server_setup_for_function):
        """After a restart the AEOZdash of the new AEOZ application serves the dashboard."""
        server = server_setup_for_function["server"]
        aeozdash_server = server_setup_for_function["aeozdash_server"]
        timeout = server_setup_for_function["timeout"]

        old_aeozdash = psutil.Process(wait_for_aeozdash(aeozdash_server, timeout))

        result = requests.post(f"{server}/v1/admin/server/restart", timeout=2)
        assert result.status_code == HTTPStatus.OK
        new_pid = result.json()["pid"]

        _, alive = psutil.wait_procs([old_aeozdash], timeout=timeout)
        assert not alive, "The AEOZdash from before the restart is still alive"

        aeozdash_pid = wait_for_aeozdash(aeozdash_server, timeout)
        assert aeozdash_pid != old_aeozdash.pid
        assert psutil.Process(aeozdash_pid).ppid() == new_pid

    @pytest.mark.skipif(os.name == "nt", reason="Server restart not supported on Windows")
    def test_server_restart(self, server_setup_for_function, is_system_test, is_in_test_dir):
        """Test server restart."""
        server = server_setup_for_function["server"]
        eos_dir = server_setup_for_function["eos_dir"]
        timeout = server_setup_for_function["timeout"]

        result = requests.get(f"{server}/v1/config", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK

        # Get testing config
        config_json = result.json()
        config_folder_path = Path(config_json["general"]["config_folder_path"])
        config_file_path = Path(config_json["general"]["config_file_path"])
        data_folder_path = Path(config_json["general"]["data_folder_path"])
        data_ouput_path = Path(config_json["general"]["data_output_path"])
        cache_file_path = data_folder_path.joinpath(config_json["cache"]["subpath"]).joinpath(
            "cachefilestore.json"
        )
        # Assure we are working in test environment
        assert is_in_test_dir(config_folder_path, eos_dir)
        assert is_in_test_dir(config_file_path, eos_dir)
        assert is_in_test_dir(data_folder_path, eos_dir)
        assert is_in_test_dir(data_ouput_path, eos_dir)

        if is_system_test:
            # Prepare cache entry and get cached data
            result = requests.put(
                f"{server}/v1/config/weather/provider", json="BrightSky", timeout=REQUEST_TIMEOUT
            )
            assert result.status_code == HTTPStatus.OK

            result = requests.post(
                f"{server}/v1/prediction/update/BrightSky", timeout=REQUEST_TIMEOUT
            )
            assert result.status_code == HTTPStatus.OK

            result = requests.get(
                f"{server}/v1/prediction/series?key=weather_temp_air", timeout=REQUEST_TIMEOUT
            )
            assert result.status_code == HTTPStatus.OK
            data = result.json()
            assert data["data"] != {}

            result = requests.put(f"{server}/v1/config/file", timeout=REQUEST_TIMEOUT)
            assert result.status_code == HTTPStatus.OK

        # Save cache
        result = requests.post(f"{server}/v1/admin/cache/save", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        cache = result.json()

        assert cache_file_path.exists()

        result = requests.get(f"{server}/v1/admin/cache", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        cache = result.json()

        result = requests.get(f"{server}/v1/health", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        pid = result.json()["pid"]

        result = requests.post(f"{server}/v1/admin/server/restart", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        assert "Restarting the AEOZ application.." in result.json()["message"]
        new_pid = result.json()["pid"]

        # Wait for server to shut down
        for retries in range(10):
            try:
                result = requests.get(f"{server}/v1/health", timeout=2)
                if result.status_code == HTTPStatus.OK:
                    pid = result.json()["pid"]
                    if pid == new_pid:
                        # Already started
                        break
                else:
                    break
            except Exception:
                break
            time.sleep(3)

        # Assure the AEOZ application is up again
        startup = False
        error = ""
        for retries in range(int(timeout / 5)):
            try:
                result = requests.get(f"{server}/v1/health", timeout=2)
                if result.status_code == HTTPStatus.OK:
                    startup = True
                    break
                error = f"{result.status_code}, {str(result.content)}"
            except Exception as ex:
                error = str(ex)
            time.sleep(5)

        assert startup, f"Connection to {server}/v1/health failed: {error}"
        assert result.json()["status"] == "alive"
        pid = result.json()["pid"]
        assert pid == new_pid
        # No run happened since the start of the new AEOZ application.
        assert result.json()["energy-management"]["last_run_datetime"] is None

        result = requests.get(f"{server}/v1/admin/cache", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        new_cache = result.json()

        assert cache.items() <= new_cache.items()

        if is_system_test:
            result = requests.get(f"{server}/v1/config", timeout=REQUEST_TIMEOUT)
            assert result.status_code == HTTPStatus.OK
            assert result.json()["weather"]["provider"] == "BrightSky"

            # Wait for initialisation task to have finished
            time.sleep(5)

            result = requests.get(
                f"{server}/v1/prediction/series?key=weather_temp_air", timeout=REQUEST_TIMEOUT
            )
            assert result.status_code == HTTPStatus.OK
            assert result.json() == data

        # Shutdown the newly created server
        result = requests.post(f"{server}/v1/admin/server/shutdown", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK
        assert "Stopping the AEOZ application.." in result.json()["message"]
        new_pid = result.json()["pid"]


class TestAeozSwitchUser:
    """The AEOZ applications refuse to start as root without the user switch (Akkudoktor-EOS/EOS#1699)."""

    @pytest.mark.parametrize(
        "module, run",
        [("aeoz.main", "run_eos"), ("aeozdash.main", "run_aeozdash")],
    )
    def test_servers_do_not_start(self, config_eos, monkeypatch, module, run):
        """The failure reaches the start functions before they open a port."""
        monkeypatch.setattr("sys.argv", [module])
        server = importlib.import_module(f"aeoz.applications.{module}")

        def failed(run_as_user):
            raise RuntimeError("switch failed")

        monkeypatch.setattr(server, "switch_user", failed)
        for name in ("wait_for_port_free", "get_config", "setup_eos_config"):
            monkeypatch.setattr(server, name, lambda *args, **kwargs: config_eos, raising=False)
        monkeypatch.setattr(
            server, "fix_data_directories_permissions", lambda run_as_user: None, raising=False
        )
        monkeypatch.setattr(server.uvicorn, "run", lambda *args, **kwargs: pytest.fail("started"))
        with pytest.raises(RuntimeError, match="switch failed"):
            getattr(server, run)()


class TestAeozdashLogStream:
    """The AEOZ application forwards the log of AEOZdash."""

    @pytest.mark.asyncio
    async def test_forward_stream_ends_at_eof(self, monkeypatch, tmp_path):
        """The last line needs no newline, and only the rest of a too long line is dropped."""
        monkeypatch.setenv("AEOZ_DIR", str(tmp_path))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(tmp_path))

        from aeoz.applications.aeoz.api import startaeozdash

        class Reader(asyncio.StreamReader):
            """Fails instead of hanging if it is read again and again after its end."""

            reads = 0

            async def readuntil(self, separator=b"\n"):
                self.reads += 1
                assert self.reads < 100, "Endless loop"
                return await super().readuntil(separator)

        monkeypatch.setattr(startaeozdash, "aeozdash_log_queue", None)
        monkeypatch.setattr(startaeozdash, "AEOZDASH_LOG_MAX_LINE_BYTES", 100)
        reader = Reader(limit=64)
        long_line = b"INFO | " + b"X" * 300
        reader.feed_data(long_line + b"\nINFO | second\nINFO | last")
        reader.feed_eof()
        messages = []
        logger_id = logger.add(lambda message: messages.append(message.record["message"]))
        try:
            await startaeozdash.forward_stream(reader)
        finally:
            logger.remove(logger_id)

        assert messages[0].startswith("XXX")
        assert messages[0].endswith("[TRUNCATED]")
        assert messages[1:] == ["second", "last"]

    @pytest.mark.asyncio
    async def test_forward_stream_truncates_very_long_line(self, monkeypatch, tmp_path):
        """Test logging from AEOZdash can also handle very long lines."""
        eos_dir = tmp_path
        monkeypatch.setenv("AEOZ_DIR", str(eos_dir))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(eos_dir))

        # Import after env vars are set
        from aeoz.applications.aeoz.api import startaeozdash
        from aeoz.applications.aeoz.api.startaeozdash import (
            AEOZDASH_LOG_MAX_LINE_BYTES,
            _aeozdash_log_worker,
            forward_stream,
        )

        # ---- Queue + worker of this test ----
        # A queue left behind by an earlier test of this process (test_supervisor_starts_aeozdash)
        # has no worker and belongs to a closed event loop. monkeypatch restores the value.
        log_queue: asyncio.Queue = asyncio.Queue(maxsize=10)
        monkeypatch.setattr(startaeozdash, "aeozdash_log_queue", log_queue)
        worker_task = asyncio.create_task(_aeozdash_log_worker())

        long_message = "X" * (AEOZDASH_LOG_MAX_LINE_BYTES + 10_000)
        raw_line = f"INFO some.module:123 some_func - {long_message}\n"
        raw_bytes = raw_line.encode()

        reader = asyncio.StreamReader()
        reader.feed_data(raw_bytes)
        reader.feed_eof()

        # ---- Capture Loguru output ----
        records = []

        def sink(message):
            records.append(message.record)

        logger_id = logger.add(sink, level="INFO")

        try:
            await forward_stream(reader)

            # Allow log worker to flush queue
            await asyncio.sleep(0)

        finally:
            logger.remove(logger_id)

            # Clean shutdown of worker (important for pytest)
            log_queue.put_nowait(None)
            await worker_task

        # ---- Assert ----
        assert len(records) == 1, "Expected exactly one log record"

        record = records[0]
        msg = record["message"]

        assert msg.endswith("[TRUNCATED]"), "Expected truncation marker"
        assert len(msg) <= AEOZDASH_LOG_MAX_LINE_BYTES + 20

    @pytest.mark.asyncio
    async def test_forward_stream_drops_lines_when_queue_is_full(self, monkeypatch, tmp_path):
        """Lines that do not fit into the log queue are dropped with a single warning."""
        eos_dir = tmp_path
        monkeypatch.setenv("AEOZ_DIR", str(eos_dir))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(eos_dir))

        # Import after env vars are set
        from aeoz.applications.aeoz.api import startaeozdash
        from aeoz.applications.aeoz.api.startaeozdash import forward_stream

        # A queue for one entry and no worker: the second and the third line find it full.
        log_queue: asyncio.Queue = asyncio.Queue(maxsize=1)
        monkeypatch.setattr(startaeozdash, "aeozdash_log_queue", log_queue)
        monkeypatch.setattr(startaeozdash, "aeozdash_last_drop_warning", float("-inf"))

        reader = asyncio.StreamReader()
        reader.feed_data(
            b"INFO | some/module.py:123 | some_func | first\n"
            b"INFO | some/module.py:124 | some_func | second\n"
            b"a line without log metadata\n"
        )
        reader.feed_eof()

        records = []

        def sink(message):
            records.append(message.record)

        logger_id = logger.add(sink, level="WARNING")
        try:
            await forward_stream(reader)
        finally:
            logger.remove(logger_id)

        assert log_queue.qsize() == 1
        drop_warnings = [record for record in records if "queue full" in record["message"]]
        assert len(drop_warnings) == 1, "Expected one rate-limited warning for two dropped lines"


class TestSaveAeozState:
    """Saving the AEOZ application state at the stop and before a restart."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("database_open", [True, False])
    async def test_flush_follows_database_saves(
        self, database_open: bool, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aeoz.applications.aeoz import main as eos

        calls: list[str] = []

        async def record(action: str) -> None:
            calls.append(action)

        monkeypatch.setattr(
            eos, "get_prediction", lambda: SimpleNamespace(save=lambda: record("prediction"))
        )
        monkeypatch.setattr(
            eos, "get_measurement", lambda: SimpleNamespace(save=lambda: record("measurement"))
        )
        monkeypatch.setattr(
            eos,
            "get_database",
            lambda: SimpleNamespace(
                is_open=database_open,
                resume_writes=lambda: False,
                flush=lambda: record("flush"),
            ),
        )
        monkeypatch.setattr(eos, "cache_save", lambda: calls.append("cache"))

        await eos.save_eos_state()

        flush = ["flush"] if database_open else []
        assert calls == ["measurement", *flush, "prediction", *flush, "cache"]

    @pytest.fixture
    def measurement(self, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
        """Measurements that only count their saves."""
        from aeoz.applications.aeoz import main as eos

        measurement = SimpleNamespace(save=AsyncMock())
        monkeypatch.setattr(eos, "get_measurement", lambda: measurement)
        return measurement

    @pytest.fixture
    def update_lock(self, monkeypatch: pytest.MonkeyPatch) -> asyncio.Lock:
        """The lock an update of the predictions holds while the providers download their data."""
        from aeoz.applications.aeoz import main as eos

        class Predictions(DataContainer):
            """Has no providers, and a lock of its own."""

        predictions = Predictions()
        monkeypatch.setattr(eos, "get_prediction", lambda: predictions)
        return predictions._container_lock

    @pytest.mark.asyncio
    async def test_a_stop_does_not_wait_for_a_prediction_update(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        measurement: SimpleNamespace,
        update_lock: asyncio.Lock,
    ) -> None:
        """A provider can take longer than the container has for its stop; the rest is saved."""
        from aeoz.applications.aeoz import main as eos
        from aeoz.applications.aeoz.api.startaeozdash import AEOZDASH_STOP_TIMEOUT

        addon = yaml.safe_load((Path(__file__).parents[1] / "config.yaml").read_text("utf-8"))
        waits = eos.GRACEFUL_SHUTDOWN_SECONDS + eos.JOBS_SHUTDOWN_SECONDS
        assert waits + 2 * eos.SAVE_TIMEOUT_SECONDS + AEOZDASH_STOP_TIMEOUT < addon["timeout"]

        cache_save = Mock()
        monkeypatch.setattr(eos, "cache_save", cache_save)
        monkeypatch.setattr(eos, "SAVE_TIMEOUT_SECONDS", 0.05)

        async with update_lock:
            await asyncio.wait_for(eos.save_eos_state(), timeout=1)

        measurement.save.assert_awaited_once()
        cache_save.assert_called_once()
        assert "The save of the predictions did not end within" in caplog.text

    @pytest.mark.asyncio
    async def test_the_periodic_save_of_the_measurements_is_a_job_of_its_own(
        self,
        config_eos: ConfigEOS,
        monkeypatch: pytest.MonkeyPatch,
        measurement: SimpleNamespace,
        update_lock: asyncio.Lock,
    ) -> None:
        """It ends during a prediction update: the manager starts no job again that still waits."""
        from aeoz.applications.aeoz import main as eos

        class JobsRegistered(Exception):
            """Ends the startup after the part under test."""

        jobs: list[Callable] = []

        def run(manager: RetentionManager, **kwargs: Any) -> None:
            for job in manager._jobs.values():
                if job.interval_attr == "database/autosave_interval_sec":
                    jobs.append(job.func)
            raise JobsRegistered

        monkeypatch.setattr(RetentionManager, "run", run)
        monkeypatch.setattr(eos, "load_eos_state", AsyncMock())
        with pytest.raises(JobsRegistered):
            async with eos.lifespan(eos.app):
                pass

        async with update_lock:
            tasks = [asyncio.create_task(job()) for job in jobs]
            done, _ = await asyncio.wait(tasks, timeout=1, return_when=asyncio.FIRST_COMPLETED)
            assert len(done) == 1
            measurement.save.assert_awaited_once()
        await asyncio.gather(*tasks)

    @pytest.fixture
    def state(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """Replace the other parts of the state; returns the save of the measurements."""
        from aeoz.applications.aeoz import main as aeoz_main

        measurement = Mock(save=AsyncMock())
        monkeypatch.setattr(aeoz_main, "get_prediction", lambda: Mock(save=AsyncMock()))
        monkeypatch.setattr(aeoz_main, "get_measurement", lambda: measurement)
        monkeypatch.setattr(aeoz_main, "cache_save", Mock())
        return measurement.save

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", [ConfigSaveMode.AUTOMATIC, ConfigSaveMode.MANUAL])
    async def test_stop_saves_the_configuration(
        self, mode: ConfigSaveMode, config_eos: ConfigEOS, state: AsyncMock
    ) -> None:
        from aeoz.applications.aeoz import main as aeoz_main

        config_eos.merge_settings_from_dict(
            {"general": {"config_save_mode": mode, "latitude": 48.1}}
        )
        path = config_eos.general.config_file_path
        assert path is not None

        await aeoz_main.save_eos_state()

        saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        automatic = mode == ConfigSaveMode.AUTOMATIC
        assert (saved.get("general", {}).get("latitude") == 48.1) is automatic
        state.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stop_saves_the_rest_without_the_configuration(
        self, state: AsyncMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from aeoz.applications.aeoz import main as aeoz_main

        monkeypatch.setattr(aeoz_main, "autosave_config", Mock(side_effect=OSError("disk full")))

        await aeoz_main.save_eos_state()

        state.assert_awaited_once()


class TestAeozShutdownTask:
    """The shutdown that the admin endpoints start in the background."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("flush_fails", "cache_fails"),
        [(False, False), (True, False), (True, True)],
    )
    async def test_it_ends_without_an_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        flush_fails: bool,
        cache_fails: bool,
    ) -> None:
        """The task saves, stops AEOZdash and signals the process, then simply returns.

        An exception left in the task is logged as "Task exception was never retrieved".
        """
        from aeoz.applications.aeoz import main as eos

        calls: list[str] = []

        async def record(name: str) -> None:
            calls.append(name)

        async def no_wait(seconds: float) -> None:
            calls.append(f"sleep {seconds}")

        async def flush() -> None:
            await record("flush")
            if flush_fails:
                raise lmdb.DiskError("disk unavailable")

        def save_cache() -> None:
            calls.append("cache")
            if cache_fails:
                raise OSError("disk unavailable")

        monkeypatch.setattr(
            eos, "get_prediction", lambda: SimpleNamespace(save=lambda: record("prediction"))
        )
        monkeypatch.setattr(
            eos, "get_measurement", lambda: SimpleNamespace(save=lambda: record("measurement"))
        )
        monkeypatch.setattr(
            eos,
            "get_database",
            lambda: SimpleNamespace(is_open=True, resume_writes=lambda: False, flush=flush),
        )
        monkeypatch.setattr(eos, "cache_save", save_cache)
        monkeypatch.setattr(eos, "stop_aeozdash", lambda: record("stop aeozdash"))
        monkeypatch.setattr(eos, "terminate_eos", lambda: calls.append("terminate"))
        monkeypatch.setattr(eos.asyncio, "sleep", no_wait)

        await eos.server_shutdown_task()

        assert calls == [
            "measurement",
            "flush",
            "prediction",
            "flush",
            "cache",
            "sleep 5",
            "stop aeozdash",
            "terminate",
        ]
        assert ("Could not save the measurements" in caplog.text) == flush_fails
        assert ("Could not save the predictions" in caplog.text) == flush_fails
        assert ("Could not save the cache" in caplog.text) == cache_fails

    @pytest.mark.asyncio
    async def test_a_failed_save_does_not_prevent_the_rest(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Each part is saved on its own, and the process still ends."""
        from aeoz.applications.aeoz import main as eos

        calls: list[str] = []

        class Storage:
            def __init__(self, name: str) -> None:
                self.name = name

            async def save(self) -> None:
                calls.append(self.name)
                raise RuntimeError("disk full")

        async def no_wait(seconds: float) -> None:
            """Do not wait."""

        async def broken_stop() -> None:
            raise RuntimeError("AEOZdash does not stop")

        monkeypatch.setattr(eos, "get_prediction", lambda: Storage("predictions"))
        monkeypatch.setattr(eos, "get_measurement", lambda: Storage("measurements"))
        monkeypatch.setattr(eos, "cache_save", lambda: calls.append("cache"))
        monkeypatch.setattr(eos, "stop_aeozdash", broken_stop)
        monkeypatch.setattr(eos, "terminate_eos", lambda: calls.append("terminate"))
        monkeypatch.setattr(eos.asyncio, "sleep", no_wait)

        with pytest.raises(RuntimeError, match="AEOZdash"):
            await eos.server_shutdown_task()

        assert calls == ["measurements", "predictions", "cache", "terminate"]
        assert "Could not save the measurements" in caplog.text

    @pytest.fixture
    def main_process(self, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
        """The AEOZ application is the main process of a Linux container (PID 1).

        The signal handlers are restored.
        """
        from aeoz.applications.aeoz import main as eos

        # Only for the AEOZ application: psutil also reads the PID, and Windows has no process 1.
        container_os = {
            "name": "posix",
            "getpid": lambda: 1,
            # Never send a signal to the real process 1.
            "kill": lambda pid, sig: signal.raise_signal(sig),
        }
        monkeypatch.setattr(eos, "os", SimpleNamespace(**{**vars(os), **container_os}))
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        yield
        for sig, handler in handlers.items():
            signal.signal(sig, handler)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("stop", [None, "before", "after", "endpoint"])
    async def test_a_stop_after_a_restart_request_stops(
        self,
        monkeypatch: pytest.MonkeyPatch,
        config_eos: ConfigEOS,
        main_process: None,
        stop: Optional[str],
    ) -> None:
        """The signal of the container comes before or after the one the process sends itself."""
        from aeoz.applications.aeoz import main as eos

        received: list[int] = []
        restarts: list[Any] = []
        signal.signal(signal.SIGTERM, lambda sig, frame: received.append(sig))
        monkeypatch.setattr(eos, "_restart_environment", None)
        monkeypatch.setattr(eos, "save_eos_state", AsyncMock())
        monkeypatch.setattr(eos, "start_server_shutdown", Mock())
        monkeypatch.setattr(eos.os, "execve", lambda *args: restarts.append(args))

        await eos.fastapi_admin_server_restart_post()
        if stop == "before":
            signal.raise_signal(signal.SIGTERM)
        elif stop == "endpoint":
            await eos.fastapi_admin_server_shutdown_post()
        eos.terminate_eos()
        if stop == "after":
            signal.raise_signal(signal.SIGTERM)
        eos.restart_in_place()

        assert len(restarts) == (stop is None)
        assert len(received) == (2 if stop in ("before", "after") else 1)

    @pytest.mark.usefixtures("main_process")
    def test_the_main_process_ends_after_the_shutdown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Uvicorn raises the signal again at its end. Linux ignores it for PID 1 by default."""
        from aeoz.applications.aeoz import main as eos

        exits: list[int] = []
        monkeypatch.setattr(eos.os, "_exit", exits.append)

        eos.end_main_process_on_stop()
        server = uvicorn.Server(uvicorn.Config(eos.app))
        with server.capture_signals():
            signal.raise_signal(signal.SIGTERM)
            assert server.should_exit
            assert exits == []  # Uvicorn shuts down first
        assert exits == [0]

    @pytest.mark.asyncio
    async def test_the_main_process_of_a_container_restarts_in_place(
        self, monkeypatch: pytest.MonkeyPatch, config_eos: ConfigEOS, main_process: None
    ) -> None:
        """A new process would end with the container, whose main process (PID 1) it is."""
        from aeoz.applications.aeoz import main as eos

        calls: list[Any] = []

        async def no_save() -> None:
            """Save nothing."""

        monkeypatch.setattr(eos, "_restart_environment", None)
        monkeypatch.setattr(eos, "save_eos_state", no_save)
        monkeypatch.setattr(eos, "start_server_shutdown", lambda: calls.append("shutdown"))
        monkeypatch.setattr(eos.subprocess, "Popen", lambda *args, **kwargs: calls.append("Popen"))
        monkeypatch.setattr(eos.os, "execve", lambda *args: calls.append(args))
        monkeypatch.setattr(sys, "argv", ["aeoz", "--host", "192.0.2.1"])

        eos.restart_in_place()
        assert calls == []

        assert (await eos.fastapi_admin_server_restart_post())["pid"] == 1
        eos.restart_in_place()

        stop, (program, arguments, environment) = calls
        assert stop == "shutdown"
        assert (program, arguments) == (
            sys.executable,
            [sys.executable, "aeoz", "--host", "192.0.2.1"],
        )
        assert environment["AEOZ_CONFIG_DIR"] == str(config_eos.general.config_folder_path)

    @pytest.mark.parametrize(
        ("os_name", "expected"),
        [("nt", ("raise", signal.SIGINT)), ("posix", ("kill", signal.SIGTERM))],
    )
    def test_terminate_signals_the_own_process(self, monkeypatch, os_name, expected):
        """On Windows the AEOZ application raises SIGINT in itself: a CTRL_C_EVENT for its pid is not delivered."""
        from aeoz.applications.aeoz import main as eos

        sent: list[tuple[str, int]] = []
        monkeypatch.setattr(eos.os, "name", os_name)
        monkeypatch.setattr(eos.signal, "raise_signal", lambda sig: sent.append(("raise", sig)))
        monkeypatch.setattr(eos.os, "kill", lambda pid, sig: sent.append(("kill", sig)))

        eos.terminate_eos()

        assert sent == [expected]

    @pytest.mark.asyncio
    async def test_the_endpoint_keeps_the_task(self, monkeypatch):
        """The event loop holds tasks only weakly; the AEOZ application keeps the shutdown task until it ends."""
        from aeoz.applications.aeoz import main as eos

        started = asyncio.Event()
        release = asyncio.Event()

        async def shutdown() -> None:
            started.set()
            await release.wait()

        monkeypatch.setattr(eos, "server_shutdown_task", shutdown)

        await eos.fastapi_admin_server_shutdown_post()
        await started.wait()

        assert len(eos.background_shutdown_tasks) == 1
        release.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not eos.background_shutdown_tasks


class TestAeozdashStart:
    """The AEOZ application starts AEOZdash."""

    @pytest.mark.eos_server
    @pytest.mark.asyncio
    async def test_supervisor_starts_aeozdash(self, config_eos, monkeypatch, tmp_path):
        """Test the AEOZdash startup from the AEOZ application.

        Do not use any fixture as this will make pytest the owner of the AEOZdash port.
        The test binds the fixed AEOZdash port itself, hence the ``eos_server`` marker.

        Tests that:
        1. AEOZdash starts via the supervisor
        2. The /aeozdash/health endpoint returns OK
        3. AEOZdash reports correct status and version
        4. AEOZdash can be terminated cleanly
        """
        eos_dir = tmp_path
        monkeypatch.setenv("AEOZ_DIR", str(eos_dir))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(eos_dir))

        # Import with environment vars set to prevent creation of EOS.config.json in wrong dir.
        from aeoz.applications.aeoz.api import startaeozdash

        # The supervisor creates the log queue in this test's event loop. monkeypatch
        # removes it again, so no later test of the process finds a queue of a closed loop.
        monkeypatch.setattr(startaeozdash, "aeozdash_log_queue", None)

        config_eos.server.aeoz.host = get_default_host()
        config_eos.server.aeoz.port = 8603
        config_eos.server.aeozdash.host = config_eos.server.aeoz.host
        config_eos.server.aeozdash.port = 8604
        timeout = 120

        aeozdash_server = (
            f"http://{config_eos.server.aeozdash.host}:{config_eos.server.aeozdash.port}"
        )

        # Port may be blocked
        assert wait_for_port_free(
            config_eos.server.aeozdash.port, timeout=120, waiting_app_name="AEOZdash"
        )

        owned_processes: list[psutil.Process] = []
        try:
            await startaeozdash.supervise_aeozdash()
            process = startaeozdash.aeozdash_proc
            assert process is not None, "AEOZdash supervisor did not start a process"
            owned_processes.append(psutil.Process(process.pid))

            startup = False
            error = ""
            for _ in range(int(timeout / 3)):
                try:
                    resp = requests.get(f"{aeozdash_server}/aeozdash/health", timeout=2)
                    if resp.status_code == HTTPStatus.OK:
                        startup = True
                        break
                    error = f"{resp.status_code}, {str(resp.content)}"
                except requests.RequestException as ex:
                    error = str(ex)
                await asyncio.sleep(3)

            assert startup, f"Connection to {aeozdash_server}/aeozdash/health failed: {error}"
            health = resp.json()
            assert health.get("status") == "alive"
            assert health.get("version") == __version__
            assert is_owned_pid(owned_processes[0], health.get("pid"))

            # Terminate the process started by this test, then reap it via asyncio.
            process.terminate()
            await asyncio.wait_for(process.wait(), timeout=timeout)
            try:
                resp = requests.get(f"{aeozdash_server}/aeozdash/health", timeout=2)
            except requests.RequestException:
                pass
            else:
                assert resp.status_code != HTTPStatus.OK
        finally:
            cleanup_aeoz_aeozdash(
                host=config_eos.server.aeoz.host,
                port=config_eos.server.aeoz.port,
                aeozdash_host=config_eos.server.aeozdash.host,
                aeozdash_port=config_eos.server.aeozdash.port,
                server_timeout=timeout,
                owned_processes=owned_processes,
                config_dir=str(config_eos.general.config_folder_path),
            )
            if startaeozdash.aeozdash_proc is not None:
                await asyncio.wait_for(startaeozdash.aeozdash_proc.wait(), timeout=timeout)


class TestAeozServerWithEnv:
    eos_env = {
        "AEOZ_SERVER__AEOZDASH__PORT": "8555",
    }

    def test_server_setup_for_class(self, server_setup_for_class):
        """Ensure server is started with environment passed to configuration."""
        server = server_setup_for_class["server"]

        assert server_setup_for_class["aeozdash_port"] == int(
            self.eos_env["AEOZ_SERVER__AEOZDASH__PORT"]
        )

        result = requests.get(f"{server}/v1/config", timeout=REQUEST_TIMEOUT)
        assert result.status_code == HTTPStatus.OK

        # Get testing config
        config_json = result.json()

        # Assure config got configuration from environment
        assert config_json["server"]["aeozdash"]["port"] == int(
            self.eos_env["AEOZ_SERVER__AEOZDASH__PORT"]
        )


class TestAeozServerReload:
    """The AEOZ application with uvicorn's auto-reload (``server.aeoz.reload``, ``make run-dev``)."""

    STARTUP_TIMEOUT_S = 90

    @staticmethod
    def free_port() -> int:
        """Return a free TCP port on the default host that EOS accepts (1024..49151).

        Starts above the ports of the other server tests (8603, 8604, 8555).
        """
        for port in range(8613, 8700):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                try:
                    sock.bind((get_default_host(), port))
                except OSError:
                    continue
                return port
        pytest.fail("No free port for the EOS reload test in 8613..8699")

    @staticmethod
    def stop_process_tree(process: subprocess.Popen) -> None:
        """Stop a process and all of its descendants (reloader, worker)."""
        try:
            parent = psutil.Process(process.pid)
            processes = [*parent.children(recursive=True), parent]
        except psutil.NoSuchProcess:
            return
        for proc in processes:
            try:
                proc.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(processes, timeout=15)
        for proc in alive:
            try:
                proc.kill()
            except psutil.NoSuchProcess:
                pass
        process.wait(timeout=15)

    def test_server_starts_with_reload(self, tmp_path: Path) -> None:
        """The reload worker initializes the singletons that run_aeoz() set up in the parent.

        The worker process imports the app afresh. Without initialization in the
        app's lifespan, the startup fails with 'access before init'.
        """
        eos_dir = tmp_path / "eos"
        eos_dir.mkdir()
        # An empty config file, so EOS does not fall back to the user's config file.
        (eos_dir / "EOS.config.json").write_text("{}", encoding="utf-8")
        host = get_default_host()
        port = self.free_port()
        env = os.environ.copy()
        env.update(
            {
                "AEOZ_DIR": str(eos_dir),
                "AEOZ_CONFIG_DIR": str(eos_dir),
                "PYTHONIOENCODING": "utf-8",
            }
        )
        log_path = tmp_path / "eos.log"
        with log_path.open("w", encoding="utf-8") as log_file:
            # cwd: the reloader watches the working directory, not the repository.
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "aeoz.applications.aeoz.main",
                    "--host",
                    host,
                    "--port",
                    str(port),
                    "--reload",
                    "true",
                    "--startup_aeozdash",
                    "false",
                ],
                cwd=tmp_path,
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
            )
            try:
                health: dict = {}
                deadline = time.monotonic() + self.STARTUP_TIMEOUT_S
                while time.monotonic() < deadline and process.poll() is None:
                    try:
                        response = requests.get(f"http://{host}:{port}/v1/health", timeout=2)
                        if response.status_code == HTTPStatus.OK:
                            health = response.json()
                            break
                    except requests.RequestException:
                        pass
                    time.sleep(1)
                worker_pids = (
                    {child.pid for child in psutil.Process(process.pid).children(recursive=True)}
                    if process.poll() is None
                    else set()
                )
            finally:
                self.stop_process_tree(process)

        log = log_path.read_text(encoding="utf-8", errors="replace")
        assert health.get("status") == "alive", (
            f"The AEOZ application with --reload did not start:\n{log}"
        )
        assert "before init" not in log, log
        # The app runs in the reload worker, a child of the started process.
        assert health.get("pid") in worker_pids
