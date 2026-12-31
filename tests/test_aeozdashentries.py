"""AEOZdash adds and deletes one entry of a group without losing changes made elsewhere."""

import importlib
import json
from types import ModuleType
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import urlsplit

import pytest
import requests
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.components.configcard.mapcard import (
    _add_control as map_add_control,
)
from aeoz.applications.aeozdash.translation import using_display_language
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.config import ConfigEOS
from aeoz.devices.settings.batterysettings import BatteriesCommonSettings
from aeoz.prediction.pvforecast import PVForecastPlaneSetting

BATTERY: dict[str, Any] = {"device_id": "bat1", "min_soc_percentage": 10}
PLANE_A: dict[str, Any] = {"surface_tilt": 30.0, "surface_azimuth": 180.0, "peakpower": 5.0}
PLANE_B: dict[str, Any] = {"surface_tilt": 45.0, "surface_azimuth": 90.0, "peakpower": 3.0}
PLANE_C: dict[str, Any] = {"surface_tilt": 10.0, "surface_azimuth": 270.0, "peakpower": 1.0}


# The REST server and the dashboard that talks to it, by application.
APPLICATIONS: dict[str, tuple[str, str]] = {
    "aeoz": ("aeoz.applications.aeoz.main", "aeoz.applications.aeozdash"),
}


class Application(NamedTuple):
    """The REST application and the dashboard modules of one application."""

    app: Any
    components: ModuleType
    card: ModuleType
    change: ModuleType
    configuration: ModuleType
    details: ModuleType
    wizard: ModuleType
    wizard_pv: ModuleType


@pytest.fixture(params=sorted(APPLICATIONS))
def application(request: pytest.FixtureRequest) -> Application:
    """The AEOZ application with AEOZdash."""
    server, dash = APPLICATIONS[request.param]

    def module(name: str) -> ModuleType:
        return importlib.import_module(f"{dash}.{name}")

    return Application(
        app=importlib.import_module(server).app,
        components=module("components.configcard.forms"),
        card=module("components.configcard.card"),
        change=module("components.configcard.change"),
        configuration=module("pages.configuration"),
        details=module("components.configcard.details"),
        wizard=module("pages.wizard.page"),
        wizard_pv=module("pages.wizard.steps.pv"),
    )


def battery(device_id: str) -> dict[str, Any]:
    return {**BATTERY, "device_id": device_id}


@pytest.fixture
def eos(config_eos: ConfigEOS, application: Application) -> TestClient:
    """EOS in this process, with one battery and two planes."""
    http = TestClient(application.app)
    assert (
        http.put("/v1/config/devices/batteries", json={"bat1": battery("bat1")}).status_code == 200
    )
    assert http.put("/v1/config/pvforecast/planes", json=[PLANE_A, PLANE_B]).status_code == 200
    return http


class EosTransport:
    """Transport of the AEOZ application client to the in-process EOS.

    It records the values sent with PUT and lets a test act after a GET, e.g. change the
    configuration elsewhere between reading and writing.
    """

    def __init__(self, eos: TestClient) -> None:
        self.eos = eos
        self.sent: list[Any] = []
        self.after_get: Optional[Callable[[Any], None]] = None

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout", None)
        if method == "PUT":
            self.sent.append(kwargs.get("json"))
        response = self.eos.request(method, urlsplit(url).path, **kwargs)
        if method == "GET" and self.after_get is not None:
            self.after_get(response)
        return response


@pytest.fixture
def transport(eos: TestClient) -> EosTransport:
    """The connection of the dashboard to the in-process EOS."""
    return EosTransport(eos)


@pytest.fixture
def dashboard(
    transport: EosTransport, application: Application, monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The dashboard talking to the in-process EOS: returns the remembered result of a change."""
    aeoz = AeozClient("localhost", 8603, transport)
    view = VisitorView()

    def change(data: dict[str, Any]) -> dict[str, Any]:
        assert application.change.apply_change(aeoz, data, view)
        return dict(view.config_update_latest[data["key"]])

    change.sent = transport.sent  # type: ignore[attr-defined]
    change.aeoz = aeoz  # type: ignore[attr-defined]
    change.view = view  # type: ignore[attr-defined]
    return change


@pytest.fixture
def update(
    dashboard: Callable[[dict[str, Any]], dict[str, Any]],
    application: Application,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """The dashboard setting a whole value, as its list, map and time window forms do."""

    def change(data: dict[str, Any]) -> dict[str, Any]:
        view = dashboard.view  # type: ignore[attr-defined]
        aeoz = dashboard.aeoz  # type: ignore[attr-defined]
        assert application.change.apply_change(aeoz, {"action": "update", **data}, view)
        return dict(view.config_update_latest[data["key"]])

    change.sent = dashboard.sent  # type: ignore[attr-defined]
    return change


def shown(application: Application, eos: TestClient, key: str) -> str:
    """The value of a configuration key as the configuration page shows it to its forms."""
    return json.dumps(
        application.details.get_nested_value(eos.get("/v1/config").json(), key.split("."))
    )


def delete_controls(application: Application, dashboard: Callable[..., Any], key: str) -> list[str]:
    """The ``hx-vals`` of the delete controls of the card of a group, as the page renders it."""
    aeoz = dashboard.aeoz  # type: ignore[attr-defined]
    details = application.card.read_config(aeoz)
    card = to_xml(application.card.config_card(details[key], details, view=VisitorView()))
    return [
        str(element["hx-vals"])
        for element in BeautifulSoup(card, "html.parser").select("[hx-vals]")
        if "delete_entry" in str(element["hx-vals"])
    ]


def batteries(eos: TestClient) -> list[str]:
    return sorted(eos.get("/v1/config/devices/batteries").json())


def planes(eos: TestClient) -> list[dict[str, Any]]:
    return [
        {key: plane[key] for key in PLANE_A}
        for plane in eos.get("/v1/config/pvforecast/planes").json()
    ]


def put_elsewhere(eos: TestClient, path: str, value: Any) -> None:
    """A change in another browser tab, the wizard or a REST client."""
    assert eos.put(f"/v1/config/{path}", json=value).status_code == 200


class TestEntryOfAMap:
    def test_adding_keeps_an_entry_added_elsewhere_meanwhile(self, eos, dashboard) -> None:
        # The page shows bat1 only; meanwhile bat2 is added elsewhere.
        put_elsewhere(eos, "devices/batteries", {"bat1": battery("bat1"), "bat2": battery("bat2")})

        result = dashboard(
            {
                "action": "add_entry",
                "key": "devices.batteries",
                "entry_key": "bat3",
                "entry": json.dumps(battery("bat3")),
            }
        )

        assert result["error"] is None
        assert batteries(eos) == ["bat1", "bat2", "bat3"]

    def test_deleting_keeps_an_entry_added_elsewhere_meanwhile(self, eos, dashboard) -> None:
        put_elsewhere(eos, "devices/batteries", {"bat1": battery("bat1"), "bat2": battery("bat2")})

        result = dashboard(
            {"action": "delete_entry", "key": "devices.batteries", "entry_key": "bat1"}
        )

        assert result["error"] is None
        assert batteries(eos) == ["bat2"]

    def test_a_new_vehicle_gets_the_vehicle_default(self, eos, dashboard) -> None:
        name = "devices.electric_vehicles"
        control = to_xml(
            map_add_control(name, {"": BatteriesCommonSettings}, None, "devices-electric-vehicles")
        )
        button = BeautifulSoup(control, "html.parser").select_one("button[hx-vals]")
        assert button is not None
        assert '"battery_profile"' not in str(button["hx-vals"])
        entry = {"device_id": "car"}

        result = dashboard(
            {"action": "add_entry", "key": name, "entry_key": "car", "entry": json.dumps(entry)}
        )

        assert result["error"] is None
        car = eos.get("/v1/config/devices/electric_vehicles/car").json()
        assert car["battery_profile"] == "generic-ev"

    def test_deleting_an_entry_deleted_elsewhere_sends_nothing(self, eos, dashboard) -> None:
        put_elsewhere(eos, "devices/batteries", {"bat2": battery("bat2")})

        result = dashboard(
            {"action": "delete_entry", "key": "devices.batteries", "entry_key": "bat1"}
        )

        assert "not there any more" in str(result["error"])
        assert dashboard.sent == []
        assert batteries(eos) == ["bat2"]

    def test_an_entry_without_a_name_is_refused(self, eos, dashboard) -> None:
        result = dashboard(
            {"action": "add_entry", "key": "devices.batteries", "entry_key": "", "entry": "{}"}
        )

        assert "name of the entry is missing" in str(result["error"])
        assert batteries(eos) == ["bat1"]

    def test_the_delete_control_does_not_carry_the_group_as_shown(
        self, application, dashboard
    ) -> None:
        # Sending the group as shown would drop every entry added after the page was shown.
        controls = delete_controls(application, dashboard, "devices.batteries")

        assert len(controls) == 1 and "bat1" in controls[0]
        assert "min_soc_percentage" not in controls[0]


class TestItemOfAList:
    def test_adding_keeps_an_item_added_elsewhere_meanwhile(self, eos, dashboard) -> None:
        put_elsewhere(eos, "pvforecast/planes", [PLANE_A, PLANE_B, PLANE_C])

        result = dashboard(
            {"action": "add_entry", "key": "pvforecast.planes", "entry": json.dumps(PLANE_A)}
        )

        assert result["error"] is None
        assert planes(eos) == [PLANE_A, PLANE_B, PLANE_C, PLANE_A]

    @pytest.mark.parametrize(
        "elsewhere",
        [
            pytest.param([PLANE_C, PLANE_A, PLANE_B], id="inserted-before"),
            pytest.param([PLANE_B], id="deleted-before"),
        ],
    )
    def test_a_moved_item_is_not_deleted_by_its_former_position(
        self, eos, dashboard, elsewhere: list[dict[str, Any]]
    ) -> None:
        shown = eos.get("/v1/config/pvforecast/planes").json()  # the page shows [A, B]
        put_elsewhere(eos, "pvforecast/planes", elsewhere)
        current = planes(eos)

        # The user deletes B, shown at index 1.
        result = dashboard(
            {
                "action": "delete_entry",
                "key": "pvforecast.planes",
                "entry_key": "1",
                "entry": json.dumps(shown[1]),
            }
        )

        assert "changed meanwhile" in str(result["error"])
        assert planes(eos) == current

    def test_the_item_still_at_its_position_is_deleted(self, eos, dashboard) -> None:
        shown = eos.get("/v1/config/pvforecast/planes").json()

        result = dashboard(
            {
                "action": "delete_entry",
                "key": "pvforecast.planes",
                "entry_key": "0",
                "entry": json.dumps(shown[0]),
            }
        )

        assert result["error"] is None
        assert planes(eos) == [PLANE_B]

    @pytest.mark.parametrize(
        ("elsewhere", "changed", "expected", "earlier_result_kept"),
        [
            # Plane B is still there: its peak power is set, the card of the field forgets the
            # result of the earlier change.
            (None, True, [PLANE_A, {**PLANE_B, "peakpower": 4.0}], False),
            # Plane B was replaced meanwhile: nothing is changed.
            ([PLANE_A, PLANE_C], False, [PLANE_A, PLANE_C], True),
        ],
    )
    def test_changing_fields_of_an_item_needs_the_item_still_there(
        self, application, eos, dashboard, elsewhere, changed, expected, earlier_result_kept
    ) -> None:
        view = dashboard.view
        field = "pvforecast.planes.1.peakpower"
        view.config_update_latest[field] = {"error": "earlier", "value": "x", "open": True}
        shown = eos.get("/v1/config/pvforecast/planes").json()[1]  # plane B with all its fields
        if elsewhere:
            put_elsewhere(eos, "pvforecast/planes", elsewhere)

        error = application.change.change_entry(
            dashboard.aeoz, "pvforecast.planes", 1, shown, {"peakpower": 4.0}, view
        )

        assert (error is None) == changed
        assert planes(eos) == expected
        assert (field in view.config_update_latest) == earlier_result_kept

    def test_the_delete_control_does_not_carry_the_list_as_shown(
        self, application, dashboard
    ) -> None:
        controls = delete_controls(application, dashboard, "pvforecast.planes")

        # Each control carries its own item, to check it is still there, and nothing else.
        assert len(controls) == 2
        assert "180.0" in controls[0] and "180.0" not in controls[1]  # azimuth of plane A
        assert "45.0" in controls[1] and "45.0" not in controls[0]  # tilt of plane B


class TestPrecondition:
    def test_the_value_read_has_an_entity_tag_that_changes_with_it(self, eos) -> None:
        before = eos.get("/v1/config/devices/batteries").headers["ETag"]
        put_elsewhere(eos, "devices/batteries", {"bat2": battery("bat2")})

        assert eos.get("/v1/config/devices/batteries").headers["ETag"] != before

    def test_a_change_with_the_current_tag_is_made(self, eos) -> None:
        tag = eos.get("/v1/config/devices/batteries").headers["ETag"]

        answer = eos.put(
            "/v1/config/devices/batteries",
            json={"bat2": battery("bat2")},
            headers={"If-Match": tag},
        )

        assert answer.status_code == 200
        assert batteries(eos) == ["bat2"]

    def test_a_change_after_another_one_is_refused_and_changes_nothing(self, eos) -> None:
        tag = eos.get("/v1/config/devices/batteries").headers["ETag"]
        put_elsewhere(eos, "devices/batteries", {"bat1": battery("bat1"), "bat2": battery("bat2")})

        answer = eos.put(
            "/v1/config/devices/batteries",
            json={"bat3": battery("bat3")},
            headers={"If-Match": tag},
        )

        assert answer.status_code == 412
        assert answer.json()["title"] == "Configuration changed meanwhile"
        assert batteries(eos) == ["bat1", "bat2"]

    def test_any_tag_and_no_tag_change_as_before(self, eos) -> None:
        assert (
            eos.put(
                "/v1/config/devices/batteries",
                json={"bat2": battery("bat2")},
                headers={"If-Match": "*"},
            ).status_code
            == 200
        )
        assert (
            eos.put("/v1/config/devices/batteries", json={"bat3": battery("bat3")}).status_code
            == 200
        )
        assert batteries(eos) == ["bat3"]

    def test_a_change_between_reading_and_writing_is_not_overwritten(
        self, eos, dashboard, transport
    ) -> None:
        transport.after_get = lambda response: put_elsewhere(
            eos, "devices/batteries", {"bat1": battery("bat1"), "bat2": battery("bat2")}
        )

        result = dashboard(
            {
                "action": "add_entry",
                "key": "devices.batteries",
                "entry_key": "bat3",
                "entry": json.dumps(battery("bat3")),
            }
        )

        assert "changed meanwhile" in str(result["error"])
        assert batteries(eos) == ["bat1", "bat2"]

    def test_the_refusal_is_shown_in_the_display_language(self, eos, dashboard, transport) -> None:
        transport.after_get = lambda response: put_elsewhere(
            eos, "devices/batteries", {"bat1": battery("bat1"), "bat2": battery("bat2")}
        )

        with using_display_language("de"):
            result = dashboard(
                {
                    "action": "add_entry",
                    "key": "devices.batteries",
                    "entry_key": "bat3",
                    "entry": json.dumps(battery("bat3")),
                }
            )

        error = str(result["error"])
        assert "inzwischen geändert" in error
        assert "changed meanwhile" not in error


class TestEdgeCases:
    def test_the_first_plane_is_added_to_a_configuration_without_planes(
        self, eos, dashboard
    ) -> None:
        put_elsewhere(eos, "pvforecast/planes", None)

        result = dashboard(
            {"action": "add_entry", "key": "pvforecast.planes", "entry": json.dumps(PLANE_A)}
        )

        assert result["error"] is None
        assert planes(eos) == [PLANE_A]

    def test_nothing_is_changed_without_an_entity_tag(self, eos, dashboard, transport) -> None:
        def read_from_an_older_eos(response: Any) -> None:
            del response.headers["ETag"]

        transport.after_get = read_from_an_older_eos

        result = dashboard(
            {"action": "delete_entry", "key": "devices.batteries", "entry_key": "bat1"}
        )

        assert "can not change it safely" in str(result["error"])
        assert batteries(eos) == ["bat1"]

    def test_a_refused_change_leaves_no_stale_group_for_the_editor(
        self, eos, dashboard, transport
    ) -> None:
        transport.after_get = lambda response: put_elsewhere(
            eos, "devices/batteries", {"bat2": battery("bat2")}
        )

        result = dashboard(
            {"action": "delete_entry", "key": "devices.batteries", "entry_key": "bat1"}
        )

        # The editor of the card shows the group as it is, not the refused one.
        assert result["error"] and not result["value"]

    def test_the_wizard_passes_entry_changes_on(
        self, application, monkeypatch: pytest.MonkeyPatch, aeoz_offline
    ) -> None:
        wizard = application.wizard
        changes: list[dict[str, Any]] = []
        monkeypatch.setattr(wizard, "apply_change", lambda aeoz, data, view: changes.append(data))
        monkeypatch.setattr(wizard, "read_config", lambda aeoz: {})
        data = {
            "wizard_step": "pv",
            "action": "add_entry",
            "key": "pvforecast.planes",
            "entry": "{}",
        }

        wizard.Wizard(aeoz_offline, data, view=VisitorView())

        assert changes == [data]


class TestEntityTag:
    def test_a_changed_secret_changes_the_tag_but_not_the_answer(self, eos) -> None:
        put_elsewhere(eos, "elecprice/tibber/access_token", "first-dummy")
        before = eos.get("/v1/config/elecprice/tibber")
        put_elsewhere(eos, "elecprice/tibber/access_token", "second-dummy")
        after = eos.get("/v1/config/elecprice/tibber")

        assert after.json() == before.json()  # masked either way
        assert after.headers["ETag"] != before.headers["ETag"]
        assert "dummy" not in after.headers["ETag"]

    def test_an_unchanged_value_keeps_its_tag(self, eos) -> None:
        first = eos.get("/v1/config/devices/batteries").headers["ETag"]

        assert eos.get("/v1/config/devices/batteries").headers["ETag"] == first

    def test_the_same_value_at_two_paths_has_two_tags(self, eos) -> None:
        # Otherwise a guess written to one secret would confirm the masked other one.
        put_elsewhere(eos, "elecprice/tibber/access_token", "same-dummy")
        put_elsewhere(eos, "load/vrm/token", "same-dummy")

        assert (
            eos.get("/v1/config/elecprice/tibber/access_token").headers["ETag"]
            != eos.get("/v1/config/load/vrm/token").headers["ETag"]
        )

    def test_the_api_documents_the_tag_and_the_refusal(self, application) -> None:
        operations = application.app.openapi()["paths"]["/v1/config/{path}"]

        assert "ETag" in operations["get"]["responses"]["200"]["headers"]
        assert "412" in operations["put"]["responses"]


LIST_KEY = "adapter.homeassistant.load_emr_entity_ids"
WINDOWS_KEY = "elecprice.elecpricefixed.elecprice_marketprice_amt_kwh.windows"
WINDOW: dict[str, Any] = {"start_time": "08:00", "duration": "PT2H", "value": 0.3}


class TestWholeValueForms:
    """The list, map and time window forms send the whole value, built from the value shown."""

    def test_a_list_changed_elsewhere_meanwhile_is_not_overwritten(
        self, application, eos, update
    ) -> None:
        put_elsewhere(eos, LIST_KEY.replace(".", "/"), ["sensor.a"])
        page = shown(application, eos, LIST_KEY)
        put_elsewhere(eos, LIST_KEY.replace(".", "/"), ["sensor.a", "sensor.b"])

        result = update(
            {
                "action": "update",
                "key": LIST_KEY,
                "shown": page,
                "value": json.dumps(["sensor.a", "sensor.c"]),
            }
        )

        assert "changed meanwhile" in str(result["error"])
        assert update.sent == []
        assert result["value"] == ""  # the card shows the value as it is
        assert eos.get("/v1/config/" + LIST_KEY.replace(".", "/")).json() == [
            "sensor.a",
            "sensor.b",
        ]

    def test_a_list_as_shown_is_changed(self, application, eos, update) -> None:
        put_elsewhere(eos, LIST_KEY.replace(".", "/"), ["sensor.a"])

        result = update(
            {
                "action": "update",
                "key": LIST_KEY,
                "shown": shown(application, eos, LIST_KEY),
                "value": json.dumps(["sensor.a", "sensor.c"]),
            }
        )

        assert result["error"] is None
        assert eos.get("/v1/config/" + LIST_KEY.replace(".", "/")).json() == [
            "sensor.a",
            "sensor.c",
        ]

    def test_time_windows_as_shown_are_changed(self, application, eos, update) -> None:
        result = update(
            {
                "action": "update",
                "key": WINDOWS_KEY,
                "shown": shown(application, eos, WINDOWS_KEY),
                "value": json.dumps([WINDOW]),
            }
        )

        assert result["error"] is None
        assert len(eos.get("/v1/config/" + WINDOWS_KEY.replace(".", "/")).json()) == 1

    def test_a_time_window_added_elsewhere_is_not_deleted(self, application, eos, update) -> None:
        page = shown(application, eos, WINDOWS_KEY)
        put_elsewhere(eos, WINDOWS_KEY.replace(".", "/"), [WINDOW])

        result = update(
            {"action": "update", "key": WINDOWS_KEY, "shown": page, "value": json.dumps([])}
        )

        assert "changed meanwhile" in str(result["error"])
        assert len(eos.get("/v1/config/" + WINDOWS_KEY.replace(".", "/")).json()) == 1

    def test_a_form_without_the_shown_value_sets_it_as_before(self, eos, update) -> None:
        result = update({"action": "update", "key": LIST_KEY, "value": json.dumps(["sensor.x"])})

        assert result["error"] is None
        assert eos.get("/v1/config/" + LIST_KEY.replace(".", "/")).json() == ["sensor.x"]

    @pytest.mark.parametrize(
        "make_form, value",
        [
            (lambda c: c.make_config_update_list_form(["sensor.a"]), '["sensor.a"]'),
            (lambda c: c.make_config_update_map_form(), '{"a": "b"}'),
            (
                lambda c: c.make_config_update_time_windows_windows_form(value_description="Price"),
                json.dumps([WINDOW]),
            ),
        ],
        ids=["list", "map", "time_windows"],
    )
    def test_every_change_of_the_forms_sends_the_value_they_show(
        self, application, make_form, value
    ) -> None:
        soup = BeautifulSoup(
            to_xml(make_form(application.components)("some.key", value)), "html.parser"
        )
        vals = [str(element["hx-vals"]) for element in soup.select("[hx-vals]")]

        changes = [v for v in vals if '"action": "update"' in v]
        assert len(changes) >= 2
        assert all('"shown": ' in v for v in changes)


class TestStalePage:
    """A form changes a value only if it is still the one the page shows."""

    @staticmethod
    def submit(
        application: Application, dashboard: Any, search: str, key: str, value: Callable[[str], str]
    ) -> dict[str, Any]:
        """Render the page, return the data its form sends with a new value."""
        page = to_xml(
            application.configuration.Configuration(
                dashboard.aeoz, {"search": search}, view=dashboard.view
            )
        )
        forms = BeautifulSoup(page, "html.parser").find_all("form")
        form = next(f for f in forms if f.find("input", {"id": "key", "value": key}))
        data = {str(i["name"]): str(i["value"]) for i in form.find_all("input")}
        return {**data, "value": value(data["value"])}

    def test_field_of_a_plane_that_moved(
        self, eos: TestClient, dashboard: Any, update: Any, application: Application
    ) -> None:
        key = "pvforecast.planes.1.peakpower"
        data = self.submit(application, dashboard, "pvforecast.planes", key, lambda shown: "3.5")
        put_elsewhere(eos, "pvforecast/planes", [PLANE_B, PLANE_C])

        latest = update(data)

        assert "changed meanwhile" in str(latest["error"])
        assert latest["value"] == "3.5"  # the text is offered again
        assert [plane["peakpower"] for plane in planes(eos)] == [3.0, 1.0]

        # The page now shows the current value, so the change can be repeated.
        again = self.submit(application, dashboard, "pvforecast.planes", key, lambda text: text)
        assert update(again)["error"] is None
        assert eos.get("/v1/config/pvforecast/planes/1/peakpower").json() == 3.5

    def test_json_text_of_a_group(
        self, eos: TestClient, dashboard: Any, update: Any, application: Application
    ) -> None:
        key = "devices.batteries"
        data = self.submit(application, dashboard, key, key, lambda text: text.replace("10", "15"))
        put_elsewhere(eos, "devices/batteries", {name: battery(name) for name in ("bat1", "bat2")})

        assert "changed meanwhile" in str(update(data)["error"])
        assert batteries(eos) == ["bat1", "bat2"]

    def test_select_forms_send_the_shown_value(self, application: Application) -> None:
        components = application.components
        for factory in (
            components.make_config_update_value_form(["a", "b"]),
            components.make_config_update_lazy_select_form("source"),
        ):
            for value, sent in (('"a"', True), (components.UNKNOWN_VALUE, False)):
                soup = BeautifulSoup(to_xml(factory("x.y", value)), "html.parser")
                button = soup.find("button")
                assert button is not None
                assert (f'"shown": {json.dumps(value)}' in str(button["hx-vals"])) == sent


class TestPeakpowerHelper:
    """The wizard sets the peak power of the plane its form shows, or of none."""

    @pytest.fixture(autouse=True)
    def provider(self, eos: TestClient) -> None:
        put_elsewhere(eos, "pvforecast/provider", "PVForecastAkkudoktor")

    @staticmethod
    def page(application: Application, dashboard: Any, data: dict[str, Any]) -> str:
        """Render the wizard of the dashboard for a request."""
        return to_xml(
            application.wizard.Wizard(
                dashboard.aeoz,
                data,
                view=dashboard.view,
            )
        )

    def form(self, application: Application, dashboard: Any, plane: int) -> dict[str, str]:
        """Render the PV step and fill in its form for a plane: 3 modules of 500 Wp."""
        html = self.page(application, dashboard, {"wizard_step": "pv"})
        button = BeautifulSoup(html, "html.parser").select_one("#wizard-peakpower-set")
        assert button is not None
        form = button.find_parent("form")
        assert form is not None
        assert form.select_one(f"option[value='{plane}']") is not None
        hidden = {str(i["name"]): str(i["value"]) for i in form.select("input[type=hidden]")}
        return {
            **hidden,
            "wizard_step": "pv",
            "plane": str(plane),
            "modules": "3",
            "module_power": "500",
        }

    def test_the_plane_shown_is_changed(self, eos, dashboard, application, update) -> None:
        # The error of a value typed into the card before is outdated then
        rejected = update({"key": "pvforecast.planes.1.peakpower", "value": "abc"})
        assert "Can not set pvforecast.planes.1.peakpower" in rejected["error"]

        html = self.page(application, dashboard, self.form(application, dashboard, 1))

        assert planes(eos) == [PLANE_A, {**PLANE_B, "peakpower": 1.5}]
        assert "Set pvforecast.planes.1.peakpower to 1.5 kW." in html
        assert "Can not set pvforecast.planes.1.peakpower" not in html

    def test_a_plane_added_elsewhere_is_kept(self, eos, dashboard, application) -> None:
        data = self.form(application, dashboard, 1)
        put_elsewhere(eos, "pvforecast/planes", [PLANE_A, PLANE_B, PLANE_C])

        self.page(application, dashboard, data)

        assert planes(eos) == [PLANE_A, {**PLANE_B, "peakpower": 1.5}, PLANE_C]

    @pytest.mark.parametrize(
        ("plane", "elsewhere"),
        [
            pytest.param(1, [PLANE_A], id="deleted"),
            pytest.param(0, [PLANE_B], id="shifted"),
        ],
    )
    def test_a_deleted_or_shifted_plane_changes_nothing(
        self, eos, dashboard, application, plane: int, elsewhere: list[dict[str, Any]]
    ) -> None:
        data = self.form(application, dashboard, plane)
        put_elsewhere(eos, "pvforecast/planes", elsewhere)

        html = self.page(application, dashboard, data)

        assert planes(eos) == elsewhere
        assert dashboard.sent == []
        assert "The list was changed meanwhile, nothing was changed." in html
        assert "Set pvforecast.planes" not in html

    def test_a_value_the_application_refuses_is_an_error(
        self, eos, dashboard, application, monkeypatch
    ) -> None:
        data = self.form(application, dashboard, 0)
        monkeypatch.setattr(
            application.wizard_pv, "peakpower_from_modules", lambda modules, power: "none"
        )

        html = self.page(application, dashboard, data)

        assert planes(eos) == [PLANE_A, PLANE_B]
        assert "Can not" in html and "pvforecast.planes" in html
        assert "Set pvforecast.planes" not in html


class TestEntryNames:
    @pytest.mark.parametrize("name", ["Akku 2.0", "a/b"])
    def test_a_name_that_can_not_be_edited_is_refused(
        self, eos: TestClient, dashboard: Any, name: str
    ) -> None:
        entry = json.dumps(battery(name))
        latest = dashboard(
            {"key": "devices.batteries", "action": "add_entry", "entry_key": name, "entry": entry}
        )
        assert "contains a dot or a slash" in latest["error"]
        assert batteries(eos) == ["bat1"]

    def test_a_name_is_no_script(self, application: Application) -> None:
        """The request values are evaluated as JavaScript in the browser of the user."""
        components = application.components
        name = """x"+(XSS=1)+"']"""
        for factory in (
            components.make_config_update_form(),
            components.make_config_update_value_form(["a"]),
            components.make_config_update_list_form(["a"]),
            components.make_config_update_list_form(["a"], free_text=True),
            components.make_config_update_lazy_select_form("source"),
            components.make_config_update_map_form(),
            components.make_config_update_time_windows_windows_form("value"),
            components.make_config_update_optional_model_form(PVForecastPlaneSetting, "null"),
            components.make_config_update_optional_model_form(PVForecastPlaneSetting, "{}"),
        ):
            soup = BeautifulSoup(to_xml(factory(f"devices.{name}.field", "null")), "html.parser")
            for element in soup.select("[hx-vals]"):
                script = str(element["hx-vals"]).replace(json.dumps(f"devices.{name}.field"), "")
                assert "XSS=1" not in script.replace("xss", "XSS")


class TestNoAnswer:
    """The AEOZ application does not answer, e.g. while it restarts.

    htmx shows no answer with an error status, so the page tells it.
    """

    @pytest.fixture
    def unreachable(self, config_eos: ConfigEOS) -> AeozClient:
        class Transport:
            def request(self, *args: Any, **kwargs: Any) -> None:
                raise requests.exceptions.ReadTimeout("timed out")

        return AeozClient("localhost", 8603, Transport())

    def test_configuration(self, unreachable: AeozClient, application: Application) -> None:
        page = to_xml(application.configuration.Configuration(unreachable, view=VisitorView()))
        assert "Can not retrieve configuration" in page

    @pytest.mark.parametrize(
        "change",
        [
            {"action": "update", "key": "general.latitude", "value": "50.0"},
            {"action": "add_entry", "key": "devices.batteries", "entry_key": "a", "entry": "{}"},
        ],
    )
    def test_change(
        self, unreachable: AeozClient, application: Application, change: dict[str, str]
    ) -> None:
        page = to_xml(
            application.configuration.Configuration(unreachable, change, view=VisitorView())
        )
        assert f"Check whether {change['key']} was changed" in page

    def test_prediction(self, unreachable: AeozClient) -> None:
        from aeoz.applications.aeozdash.pages import prediction

        page = to_xml(prediction.Prediction(unreachable))
        assert "Can not retrieve configuration" in page
