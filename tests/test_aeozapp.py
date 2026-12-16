"""Tests of the AEOZ application (``aeoz.applications.aeoz``), see ADR 0017.

The EOS server (``aeoz.server.eos``) is tested in ``tests/test_server.py``.
"""

import asyncio
import importlib
import os
import re
import signal
import sys
import time
from http import HTTPStatus

import psutil
import pytest
import requests
from loguru import logger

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

    def test_health_has_no_last_run_datetime_before_the_first_run(self, server_setup_for_class):
        """An AEOZ application that started without a run answers no last run time."""
        server = server_setup_for_class["server"]

        result = requests.get(f"{server}/v1/health", timeout=2)
        assert result.status_code == HTTPStatus.OK
        assert result.json()["energy-management"]["last_run_datetime"] is None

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

    eos_application = "aeoz"

    @pytest.mark.skipif(os.name == "nt", reason="Needs POSIX signals")
    @pytest.mark.asyncio
    async def test_stop_eosdash_terminates_the_process(self, monkeypatch, tmp_path):
        """AEOZdash ends when the AEOZ application asks it to."""
        monkeypatch.setenv("AEOZ_DIR", str(tmp_path))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(tmp_path))

        from aeoz.applications.aeoz.api import starteosdash

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            monkeypatch.setattr(starteosdash, "eosdash_proc", process)

            await starteosdash.stop_eosdash()

            assert process.returncode == -signal.SIGTERM
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()

    @pytest.mark.skipif(os.name == "nt", reason="Needs POSIX signals")
    @pytest.mark.asyncio
    async def test_stop_eosdash_kills_after_the_timeout(self, monkeypatch, tmp_path):
        """AEOZdash that ignores the request is killed after the timeout."""
        monkeypatch.setenv("AEOZ_DIR", str(tmp_path))
        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(tmp_path))

        from aeoz.applications.aeoz.api import starteosdash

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
            monkeypatch.setattr(starteosdash, "eosdash_proc", process)
            monkeypatch.setattr(starteosdash, "AEOZDASH_STOP_TIMEOUT", 0.5)

            await starteosdash.stop_eosdash()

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
        aeozdash_server = server_setup_for_function["eosdash_server"]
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
        aeozdash_server = server_setup_for_function["eosdash_server"]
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

        from aeoz.applications.aeoz.api import starteosdash

        class Reader(asyncio.StreamReader):
            """Fails instead of hanging if it is read again and again after its end."""

            reads = 0

            async def readuntil(self, separator=b"\n"):
                self.reads += 1
                assert self.reads < 100, "Endless loop"
                return await super().readuntil(separator)

        monkeypatch.setattr(starteosdash, "eosdash_log_queue", None)
        monkeypatch.setattr(starteosdash, "AEOZDASH_LOG_MAX_LINE_BYTES", 100)
        reader = Reader(limit=64)
        long_line = b"INFO | " + b"X" * 300
        reader.feed_data(long_line + b"\nINFO | second\nINFO | last")
        reader.feed_eof()
        messages = []
        logger_id = logger.add(lambda message: messages.append(message.record["message"]))
        try:
            await starteosdash.forward_stream(reader)
        finally:
            logger.remove(logger_id)

        assert messages[0].startswith("XXX")
        assert messages[0].endswith("[TRUNCATED]")
        assert messages[1:] == ["second", "last"]


class TestAeozShutdownTask:
    """The shutdown that the admin endpoints start in the background."""

    @pytest.mark.asyncio
    async def test_it_ends_without_an_exception(self, monkeypatch):
        """The task saves, stops AEOZdash and signals the process, then simply returns.

        An exception left in the task is logged as "Task exception was never retrieved".
        """
        from aeoz.applications.aeoz import main as eos

        calls: list[str] = []

        async def record(name: str) -> None:
            calls.append(name)

        async def no_wait(seconds: float) -> None:
            calls.append(f"sleep {seconds}")

        monkeypatch.setattr(eos, "save_eos_state", lambda: record("save"))
        monkeypatch.setattr(eos, "stop_eosdash", lambda: record("stop aeozdash"))
        monkeypatch.setattr(eos, "terminate_eos", lambda: calls.append("terminate"))
        monkeypatch.setattr(eos.asyncio, "sleep", no_wait)

        await eos.server_shutdown_task()

        assert calls == ["save", "sleep 5", "stop aeozdash", "terminate"]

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
