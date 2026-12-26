"""Snapshot of the rendered AEOZdash pages, to show that a change keeps them as they are.

The test runs only with ``--aeozdash-snapshot <dir>``: it renders every page and a request of
every action family, with a reachable and an unreachable AEOZ application, and writes the HTML
and the route table to ``<dir>``, as rendered; the script removes the values that change from
run to run when it compares. ``scripts/aeozdash_snapshot.py`` takes two snapshots, of
``main`` and of a branch, and compares them.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.config.config import ConfigEOS

# Pages and partials, rendered in the light color mode; a path in DARK also in the dark one
GETS = [
    "/",
    "/?page=plan",
    "/aeozdash/footer",
    "/aeozdash/about",
    "/aeozdash/admin",
    "/aeozdash/configuration",
    "/aeozdash/profile",
    "/aeozdash/wizard",
    "/aeozdash/plan",
    "/aeozdash/control",
    "/aeozdash/prediction",
    "/aeozdash/health",
]
DARK = ["/aeozdash/plan", "/aeozdash/control", "/aeozdash/prediction"]

# One request of every action family of every page
POSTS = [
    ("/aeozdash/admin", {"category": "configuration", "action": "save_to_file"}),
    ("/aeozdash/plan", {"action": "toggle"}),
    ("/aeozdash/profile", {"action": "unknown"}),
    ("/aeozdash/wizard", {"step": "location"}),
    ("/aeozdash/configuration", {"key": "general/latitude", "value": "52.5"}),
    ("/aeozdash/configuration", {"action": "update", "key": "general.latitude", "value": "52.5"}),
    ("/aeozdash/configuration", {"action": "update", "key": "general.latitude", "value": "x"}),
    ("/aeozdash/configuration", {"search": "planes"}),
    ("/aeozdash/configuration", {"search": "controllers", "open": "adapter.control.controllers"}),
    (
        "/aeozdash/configuration",
        {
            "action": "visible",
            "renderer": "config-visible-read-only",
            "config-visible-read-only-visible": "true",
            "search": "general",
        },
    ),
    (
        "/aeozdash/wizard",
        {
            "wizard_step": "pv",
            "action": "update",
            "key": "pvforecast.provider",
            "value": "PVForecastAkkudoktor",
        },
    ),
    ("/aeozdash/wizard", {"wizard_step": "pv"}),
    ("/aeozdash/wizard", {"wizard_step": "devices"}),
    (
        "/aeozdash/wizard",
        {
            "wizard_step": "load",
            "action": "add_entry",
            "key": "devices.home_appliances",
            "value": "{}",
        },
    ),
    ("/aeozdash/admin", {"category": "cache", "action": "clear"}),
    ("/aeozdash/admin", {"category": "cache", "action": "clear-expired"}),
    ("/aeozdash/admin", {"category": "database", "action": "vacuum"}),
    (
        "/aeozdash/admin",
        {"category": "configuration", "action": "revert_to_backup", "backup_metadata": "x"},
    ),
    (
        "/aeozdash/admin",
        {"category": "configuration", "action": "import_from_file", "import_file_name": "nope"},
    ),
    ("/aeozdash/admin", {"category": "cache", "action": "nonsense"}),
    (
        "/aeozdash/plan",
        {
            "category": "solution",
            "action": "visible",
            "renderer": "load_energy_wh",
            "load_energy_wh-visible": "true",
        },
    ),
    (
        "/aeozdash/plan",
        {
            "category": "solution",
            "action": "color",
            "renderer": "load_energy_wh",
            "color": "#112233",
        },
    ),
    (
        "/aeozdash/plan",
        {"category": "solution", "action": "style", "renderer": "load_energy_wh", "style": "bar"},
    ),
    (
        "/aeozdash/plan",
        {"category": "solution", "action": "width", "renderer": "load_energy_wh", "width": "2"},
    ),
    (
        "/aeozdash/plan",
        {"category": "solution", "action": "dash", "renderer": "load_energy_wh", "dash": "dashed"},
    ),
    (
        "/aeozdash/plan",
        {"category": "solution", "action": "alias", "renderer": "load_energy_wh", "alias": "Load"},
    ),
    ("/aeozdash/plan", {"category": "solution", "action": "reset", "renderer": "load_energy_wh"}),
    (
        "/aeozdash/plan",
        {"category": "device_alias", "action": "alias", "device": "battery1", "alias": "Bat"},
    ),
    ("/aeozdash/plan", {"category": "plan_option", "option": "nonsense"}),
    ("/aeozdash/profile", {"action": "kind", "kind": "inverter"}),
    ("/aeozdash/profile", {"action": "select", "kind": "battery", "profile_name": "generic-lfp"}),
    ("/aeozdash/profile", {"action": "edit", "kind": "battery"}),
    ("/aeozdash/profile", {"action": "close", "kind": "battery"}),
    ("/aeozdash/profile", {"action": "preview", "kind": "battery", "document": "no json"}),
    (
        "/aeozdash/profile",
        {"action": "save", "kind": "battery", "profile_name": "x", "document": "{}"},
    ),
    ("/aeozdash/profile", {"action": "delete", "kind": "battery", "profile_name": "nope"}),
    (
        "/aeozdash/wizard",
        {
            "wizard_step": "location",
            "action": "apply_location",
            "latitude": "48.1",
            "longitude": "11.5",
        },
    ),
    (
        "/aeozdash/wizard",
        {
            "wizard_step": "location",
            "action": "apply_location",
            "latitude": "x",
            "longitude": "11.5",
        },
    ),
    ("/aeozdash/wizard", {"wizard_step": "location", "action": "preview_homeassistant_location"}),
    ("/aeozdash/wizard", {"wizard_step": "location", "action": "dismiss_homeassistant_location"}),
    (
        "/aeozdash/wizard",
        {
            "wizard_step": "pv",
            "action": "peakpower_from_modules",
            "plane": "0",
            "shown": "[]",
            "modules": "2",
            "module_power": "400",
        },
    ),
    ("/aeozdash/wizard", {"wizard_step": "finish", "action": "save_to_file"}),
    ("/aeozdash/wizard", {"wizard_step": "prices", "action": "nonsense"}),
    ("/aeozdash/wizard", {"wizard_step": "measurements"}),
    ("/aeozdash/wizard", {"wizard_step": "homeassistant"}),
    ("/aeozdash/wizard", {"wizard_step": "start"}),
    ("/aeozdash/wizard", {"wizard_step": "location"}),
    ("/aeozdash/wizard", {"wizard_step": "horizon"}),
    ("/aeozdash/wizard", {"wizard_step": "weather"}),
    ("/aeozdash/wizard", {"wizard_step": "prices"}),
    ("/aeozdash/wizard", {"wizard_step": "load"}),
    ("/aeozdash/wizard", {"wizard_step": "finish"}),
    (
        "/aeozdash/wizard",
        {"wizard_step": "location", "action": "search_location", "location_query": "Munich"},
    ),
    ("/aeozdash/wizard", {"wizard_step": "prices", "action": "save_to_file"}),
    ("/aeozdash/wizard", {"wizard_step": "unknown"}),
    ("/aeozdash/wizard", {"wizard_step": "control"}),
    ("/aeozdash/control", {"device_id": "nope"}),
    (
        "/aeozdash/configuration",
        {"action": "add_entry", "key": "devices.batteries", "entry_key": "b9", "entry": "{}"},
    ),
    (
        "/aeozdash/configuration",
        {"action": "delete_entry", "key": "devices.batteries", "entry_key": "b9"},
    ),
    ("/aeozdash/configuration", {"action": "nonsense"}),
]


@pytest.mark.parametrize("online", [True, False], ids=["online", "offline"])
def test_aeozdash_snapshot(
    online: bool,
    request: pytest.FixtureRequest,
    config_eos: ConfigEOS,
    aeoz_client_for: Callable[[Any], tuple[AeozClient, list[tuple[str, str]]]],
    aeoz_offline: AeozClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Write the rendered pages, actions and the route table to the snapshot directory."""
    snapshot_dir = request.config.getoption("--aeozdash-snapshot")
    if not snapshot_dir:
        pytest.skip("snapshot: enable with --aeozdash-snapshot <dir>")
    monkeypatch.setattr("sys.argv", ["aeozdash"])
    from aeoz.applications.aeoz.main import app as aeoz_app
    from aeoz.applications.aeozdash import main as aeozdash

    aeoz = aeoz_client_for(aeoz_app)[0] if online else aeoz_offline
    monkeypatch.setattr(aeozdash.page_services, "aeoz", aeoz)
    out = Path(snapshot_dir) / ("online" if online else "offline")
    out.mkdir(parents=True, exist_ok=True)
    routes = sorted(
        f"{route.path} {','.join(sorted(getattr(route, 'methods', None) or []))}"
        for route in aeozdash.app.routes
    )
    (out / "routes.txt").write_text("\n".join(routes) + "\n", encoding="utf-8")
    client = TestClient(aeozdash.app, headers={"HX-Request": "true"})
    pages = [(path, "light") for path in GETS] + [(path, "dark") for path in DARK]
    for i, (path, mode) in enumerate(pages):
        client.cookies.set("aeozdash_color_mode", mode)
        response = client.get(path)
        (out / f"get{i:02d}.html").write_text(
            f"{path} {mode} {response.status_code}\n{response.text}", encoding="utf-8"
        )
    client.cookies.set("aeozdash_color_mode", "light")
    for i, (path, data) in enumerate(POSTS):
        response = client.post(path, data=data)
        (out / f"post{i:02d}.html").write_text(
            f"{path} {data} {response.status_code}\n{response.text}", encoding="utf-8"
        )
