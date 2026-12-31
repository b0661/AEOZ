import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from aeoz.applications.aeoz.aeozsettings import AEOZServerSettings
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.config.config import ConfigEOS
from aeoz.core.pydantic import ValidationError
from aeoz.server import server as server_module
from aeoz.server.requestaddress import is_other_address
from aeoz.server.server import (
    fix_data_directories_permissions,
    get_default_port,
    switch_user,
)
from aeoz.server.serversettings import ServerCommonSettings
from aeoz.server.trustedhosts import is_trusted_host


def test_temp_directory_alias_is_contained(
    tmp_path: Path,
    is_in_test_dir: Callable[[Path, str], bool],
    symlink_or_skip: Callable[[Path, Path], None],
) -> None:
    """Resolved path containment accepts aliases but rejects sibling directories."""
    target = tmp_path / "server"
    target.mkdir()
    alias = tmp_path / "alias"
    symlink_or_skip(alias, target)

    assert is_in_test_dir(alias / "config.json", str(target))
    assert is_in_test_dir(target / "config.json", str(alias))
    assert not is_in_test_dir(tmp_path / "server-other" / "config.json", str(target))


@pytest.mark.parametrize(
    ("method", "headers", "public_url", "expected"),
    [
        ("GET", {"Origin": "https://other.example"}, None, False),
        ("POST", {}, None, False),
        ("POST", {"Sec-Fetch-Site": "same-origin"}, None, False),
        ("POST", {"Sec-Fetch-Site": "cross-site"}, None, True),
        ("POST", {"Origin": "https://home.example"}, None, False),
        (
            "POST",
            {"Origin": "http://proxy.example:8123", "X-Forwarded-Host": "proxy.example:8123"},
            None,
            False,
        ),
        ("POST", {"Origin": "https://home.example"}, "https://home.example/api", False),
        ("POST", {"Origin": "https://other.example"}, "https://home.example/api", True),
        ("POST", {"Origin": "not a URL"}, None, True),
        ("POST", {"Origin": "null"}, None, True),
        ("POST", {"Sec-Fetch-Site": "same-site"}, None, True),
        (
            "POST",
            {"Origin": "https://home.example", "Sec-Fetch-Site": "cross-site"},
            None,
            True,
        ),
    ],
)
def test_is_other_address(
    method: str, headers: dict[str, str], public_url: Optional[str], expected: bool
) -> None:
    """Browser write requests from another address are rejected.

    Variants: Cover Origin, Fetch-Site, and configured public-URL combinations with both decisions.
    """
    from starlette.datastructures import Headers

    request_headers = Headers({"Host": "home.example", **headers})
    assert is_other_address(method, request_headers, lambda: public_url) is expected


class TestServerSettingsValidation:
    """The server settings of the AEOZ applications: HA add-on ports and mDNS options."""

    @pytest.fixture
    def ha_addon(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Run as Home Assistant add-on."""
        for module in (
            "aeoz.applications.aeoz.aeozsettings",
            "aeoz.applications.aeozdash.aeozdashsettings",
        ):
            monkeypatch.setattr(f"{module}.is_home_assistant_addon", lambda: True)

    def test_ha_addon_default_ports_ok(self, config_eos, ha_addon):
        """Default ports are accepted in HA addon mode."""
        assert config_eos.server.aeoz.port == get_default_port()  # 8603
        assert config_eos.server.aeozdash.port == get_default_port() + 1  # 8604

    def test_server_port_restriction_in_ha_addon(self, config_eos, ha_addon):
        """The port of the AEOZ application must be the default (8603) in HA addon mode."""
        with pytest.raises(ValidationError) as excinfo:
            config_eos.server.aeoz.port = 9000
        assert "Server port number `8603` for Home Assistant add-on can not be changed" in str(
            excinfo.value
        )

    def test_aeozdash_port_restriction_in_ha_addon(self, config_eos, ha_addon):
        """The AEOZdash port must be the default (8604) in HA addon mode."""
        with pytest.raises(ValidationError) as excinfo:
            config_eos.server.aeozdash.port = 9001
        assert "AEOZdash port number `8604` for Home Assistant add-on can not be changed" in str(
            excinfo.value
        )

    def test_ports_allowed_when_not_ha_addon(self, config_eos):
        """Custom ports are allowed when not in HA addon mode."""
        # is_home_assistant_addon() returns False by default in this test environment
        config_eos.set_nested_value("server/aeoz/port", 9000)
        config_eos.set_nested_value("server/aeozdash/port", 9001)
        assert config_eos.server.aeoz.port == 9000
        assert config_eos.server.aeozdash.port == 9001

    @pytest.mark.parametrize(
        ("value", "expected"),
        [("198.51.100.10", "198.51.100.10"), ("2001:DB8::1", "2001:db8::1"), (None, None)],
    )
    def test_valid_mdns_host(self, value: Optional[str], expected: Optional[str]) -> None:
        """IP addresses are accepted and normalized."""
        assert AEOZServerSettings(mdns_host=value).mdns_host == expected

    @pytest.mark.parametrize(
        "value",
        [
            "eos.example.com",
            "127.0.0.1",
            "::1",
            "0.0.0.0",
            "::",
            "fe80::1",
            "169.254.1.1",
            "224.0.0.251",
        ],
    )
    def test_invalid_mdns_host(self, value: str) -> None:
        """Host names and addresses other hosts can not reach are refused."""
        with pytest.raises(ValidationError, match="mDNS host"):
            AEOZServerSettings(mdns_host=value)

    def test_mdns_set_through_config(self, config_eos: ConfigEOS) -> None:
        """The options can be set through the configuration."""
        config_eos.set_nested_value("server/aeoz/mdns_enabled", True)
        config_eos.set_nested_value("server/aeoz/mdns_host", "198.51.100.10")
        assert config_eos.server.aeoz.mdns_enabled is True
        assert config_eos.server.aeoz.mdns_host == "198.51.100.10"


class TestTrustedServerSettings:
    """The optional host and frame allow lists accept only their documented forms."""

    @pytest.mark.parametrize("host", ["ha.local", "Docker_eos", "aeoz.local.:8603"])
    def test_valid_trusted_host(self, host: str) -> None:
        assert ServerCommonSettings(trusted_hosts=[host]).trusted_hosts == [host]

    @pytest.mark.parametrize(
        "host", ["", "http://ha.local", "ha.local/path", "*.local", "ha local"]
    )
    def test_invalid_trusted_host(self, host: str) -> None:
        with pytest.raises(ValidationError, match="Not a host name"):
            ServerCommonSettings(trusted_hosts=[host])

    @pytest.mark.parametrize(
        "origin", ["http://ha.local:8123", "https://dash.example", "http://ha.local."]
    )
    def test_valid_frame_ancestor(self, origin: str) -> None:
        assert ServerCommonSettings(frame_ancestors=[origin]).frame_ancestors == [origin]

    @pytest.mark.parametrize(
        "origin",
        [
            "",
            "ha.local",
            "ftp://ha.local",
            "http://ha.local/path",
            "http://*.local",
            "http://[fd00::1]:8123",
            "http://ha.local:0",
            "http://ha.local:65536",
        ],
    )
    def test_invalid_frame_ancestor(self, origin: str) -> None:
        with pytest.raises(ValidationError, match="Not an origin"):
            ServerCommonSettings(frame_ancestors=[origin])

    def test_trusted_host_matches_local_and_configured_addresses(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("socket.gethostname", lambda: "aeoz-container")
        settings = ServerCommonSettings(
            trusted_hosts=["homeassistant.local", "docker_eos"],
            aeoz=AEOZServerSettings(host="aeoz-host", public_url="https://api.example.com/api"),
            aeozdash=AEOZdashServerSettings(
                host="dash-host", public_url="https://dash.example.com"
            ),
        )
        for host in (
            "192.0.2.1:8603",
            "[fd00::1]:8604",
            "LOCALHOST:8123",
            "aeoz-container:8603",
            "AEoz-host:8603",
            "api.example.com",
            "dash-host",
            "dash.example.com:9443",
            "HOMEASSISTANT.LOCAL.",
            "docker_eos:8603",
        ):
            assert is_trusted_host(host, settings), host
        assert not is_trusted_host("attacker.example", settings)
        assert not is_trusted_host("", settings)


@pytest.mark.skipif(os.name == "nt", reason="Needs POSIX users")
class TestSwitchUser:
    """The servers do not go on as root if they shall run as another user."""

    @pytest.fixture
    def user(self) -> str:
        """Name of an existing user, the one that runs the tests."""
        import pwd

        return pwd.getpwuid(os.getuid()).pw_name

    @pytest.fixture
    def as_root(self, monkeypatch, user):
        """Let the process look like a process of root that may not switch the user."""
        root = SimpleNamespace(pw_name="root")
        account = SimpleNamespace(pw_name=user, pw_uid=12345, pw_gid=12345, pw_dir="/")

        def denied(*args):
            raise PermissionError("not permitted")

        monkeypatch.setattr(server_module.os, "geteuid", lambda: 0)
        monkeypatch.setattr(server_module.os, "getuid", lambda: 0)
        for name in ("setgroups", "setgid", "setuid"):
            monkeypatch.setattr(server_module.os, name, denied)
        monkeypatch.setattr(
            server_module,
            "pwd",
            SimpleNamespace(
                getpwuid=lambda uid: root, getpwnam=lambda name: {user: account, "root": root}[name]
            ),
        )

    def test_failure_as_root_stops_the_start(self, as_root, user):
        with pytest.raises(RuntimeError, match="does not start as root"):
            switch_user(user)
        with pytest.raises(RuntimeError, match="does not start as root"):
            switch_user("unknown")

    def test_root_on_purpose(self, as_root):
        switch_user(None)
        switch_user("root")

    def test_without_root_the_user_is_kept(self, user):
        """A container that is started with another user can not switch, but is not root."""
        if os.getuid() == 0:
            pytest.skip("The tests run as root")
        switch_user(user)
        switch_user("unknown")


@pytest.mark.skipif(os.name == "nt", reason="Needs POSIX users")
class TestFixDataDirectoriesPermissions:
    @pytest.fixture
    def data(self, config_eos, monkeypatch, tmp_path):
        """The only data directory."""
        data = tmp_path / "owned"
        data.mkdir()
        folders = SimpleNamespace(
            data_folder_path=data, data_output_path=None, config_folder_path=None
        )
        config = SimpleNamespace(general=folders, cache=SimpleNamespace(path=lambda: None))
        monkeypatch.setattr(server_module, "get_config", lambda: config)
        return data

    def test_links_are_not_followed(self, data, tmp_path, monkeypatch):
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "file").touch()
        (data / "file").touch()
        (data / "link").symlink_to(outside / "file")
        (data / "directory").symlink_to(outside)
        changed = {}

        def chown(path, uid, gid, *, follow_symlinks=True):
            changed[Path(path).relative_to(tmp_path).as_posix()] = follow_symlinks

        monkeypatch.setattr(server_module.os, "chown", chown)

        fix_data_directories_permissions()

        assert changed.pop("owned")
        assert changed == {"owned/file": False, "owned/link": False, "owned/directory": False}

    @pytest.mark.parametrize("error", [PermissionError("denied"), OSError("read-only")])
    def test_error_in_an_empty_directory_is_reported(self, data, monkeypatch, caplog, error):
        def chown(*args, **kwargs):
            raise error

        monkeypatch.setattr(server_module.os, "chown", chown)

        fix_data_directories_permissions()

        assert str(data) in caplog.text
