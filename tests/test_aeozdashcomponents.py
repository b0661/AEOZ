"""Tests for the shared AEOZdash components."""

import json
from collections.abc import Callable

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import FT, to_xml
from monsterui import franken
from monsterui.franken import Grid

from aeoz.applications.aeozdash.aeozclient import AeozClientError
from aeoz.applications.aeozdash.components import action, html
from aeoz.applications.aeozdash.components.configcard.forms import (
    ConfigCard,
    UpdateError,
    make_config_update_list_form,
    make_config_update_map_form,
    make_config_update_time_windows_windows_form,
    make_config_update_value_form,
)
from aeoz.applications.aeozdash.components.markdown import Markdown
from aeoz.applications.aeozdash.components.page import (
    DashboardFooter,
    DashboardPageLoader,
    DashboardTabs,
)
from aeoz.applications.aeozdash.components.tree import Tree, TreeLeaf, TreeNode
from aeoz.applications.aeozdash.components.widgets import (
    STATUS_TONES,
    Error,
    Info,
    JsonView,
    Success,
)


class TestJsonView:
    """Highlighting of values displayed as JSON."""

    @pytest.mark.parametrize(
        ("data", "highlighted"),
        [
            (None, False),
            (0.5, False),
            ("x" * 80, False),
            ("x" * 81, True),
            ([], False),
            ([0], True),
            ({"a": None}, True),
        ],
    )
    def test_only_structured_data_and_long_text_is_highlighted(
        self, data: object, highlighted: bool
    ) -> None:
        """Hundreds of simple values on the Config page must not cost highlighting time."""
        code = BeautifulSoup(to_xml(JsonView(data)), "html.parser").select_one("pre code")
        assert code is not None
        assert code["class"] == (["language-json"] if highlighted else ["nohighlight"])
        assert json.loads(code.text) == data


class TestMarkdown:
    def test_content_uses_theme_background_and_foreground(self) -> None:
        page = BeautifulSoup(to_xml(Markdown("**PV orientation**")), "html.parser")
        content = page.select_one("div")

        assert content is not None
        assert {"bg-background", "text-foreground"}.issubset(content["class"])
        strong = content.select_one("strong")
        assert strong is not None
        assert strong.get_text() == "PV orientation"


class TestConfigUpdateValueForm:
    """The form selects exactly one option, including when there is no match."""

    @pytest.mark.parametrize(
        ("value", "selected"),
        [
            ('"OpenMeteo"', "OpenMeteo"),
            ("OpenMeteo", "OpenMeteo"),
            ("UnknownProvider", ""),
            ("null", "None"),
        ],
    )
    def test_selected_option(self, value: str, selected: str) -> None:
        form = make_config_update_value_form(["BrightSky", "OpenMeteo", "None"])
        page = BeautifulSoup(to_xml(form("weather.provider", value)), "html.parser")
        options = page.select("option[selected]")
        assert [option["value"] for option in options] == [selected]
        assert options[0].has_attr("disabled") == (selected == "")

    def test_literal_null_option(self) -> None:
        form = make_config_update_value_form(["loadforecast_power_w", "None", "null"])
        page = BeautifulSoup(to_xml(form("load.example", "null")), "html.parser")
        assert [option["value"] for option in page.select("option[selected]")] == ["null"]


class TestConfigCard:
    """The card of a configuration value whose last edit the AEOZ application rejected."""

    @pytest.mark.parametrize(
        ("form", "value", "rejected"),
        [
            (make_config_update_list_form(["A", "B"]), '["A"]', "foo"),
            (make_config_update_map_form(), '{"a": "A"}', "foo"),
            (make_config_update_time_windows_windows_form(), '[{"start_time": "08:00"}]', "foo"),
            (make_config_update_list_form(["A", "B"]), '["A"]', '["foo"]'),
        ],
        ids=["list", "map", "time_windows", "list-valid-json"],
    )
    def test_rejected_edit_keeps_the_current_value_in_the_editor(
        self, form: Callable[[str, str], Grid], value: str, rejected: str
    ) -> None:
        """The editor builds on the current value. The text field keeps the rejected input."""
        card = ConfigCard(
            config_name="test.setting",
            config_type="test",
            read_only="rw",
            value=value,
            default="null",
            description="",
            deprecated=None,
            scope=None,
            update_error="Can not set test.setting",
            update_value=rejected,
            update_open=True,
            update_form_factory=form,
        )
        page = BeautifulSoup(to_xml(card), "html.parser")
        editor_buttons = page.select("button[hx-vals*='\"shown\":']")
        assert editor_buttons
        assert all(f'"shown": {json.dumps(value)}' in str(b["hx-vals"]) for b in editor_buttons)
        field = page.select_one("#test-setting-update-form input[type='text']")
        assert field is not None
        assert field["value"] == rejected


class TestTree:
    def test_nodes_nest_open_and_carry_badges(self) -> None:
        tree = Tree(
            TreeNode(
                "192.0.2.6",
                TreeNode("Port 502", TreeLeaf("a device"), open=False),
                TreeLeaf("a note"),
                badges=[html.Span("configured", cls="badge")],
                data_host="192.0.2.6",
            ),
            id="t",
        )
        page = BeautifulSoup(to_xml(tree), "html.parser")
        host = page.select_one("#t.aeozdash-tree > details[data-host='192.0.2.6']")
        assert host is not None and host.has_attr("open")
        summary = host.select_one(":scope > summary")
        assert summary is not None and summary.select_one(".aeozdash-tree-chevron") is not None
        assert [b.text for b in summary.select(".badge")] == ["configured"]  # after the label
        children = host.select(":scope > .aeozdash-tree-children > *")
        assert [c.name for c in children] == ["details", "div"]
        assert not children[0].has_attr("open")  # closed on request
        assert [leaf.text for leaf in children[0].select(".aeozdash-tree-leaf")] == ["a device"]
        assert children[1].text == "a note"
        assert "<script" not in to_xml(tree)  # opens and closes without JavaScript


class TestHtmlTags:
    """The tags of components.html where MonsterUI's own do not work for AEOZdash (ADR 0025)."""

    @pytest.mark.parametrize(
        ("tag", "monsterui", "expected"),
        [
            # MonsterUI's Select is a <uk-select> with a hidden native select.
            (html.Select(name="n"), franken.Select(name="n"), '<select name="n" class="uk-select'),
            # MonsterUI's Input shows a hidden field: uk-input is display: inline-block.
            (
                html.HiddenInput(name="n"),
                franken.Input(type="hidden", name="n"),
                '<input type="hidden" name="n">',
            ),
        ],
    )
    def test_tag_renders_what_monsterui_does_not(
        self, tag: FT, monsterui: FT, expected: str
    ) -> None:
        assert expected in to_xml(tag)
        assert expected not in to_xml(monsterui)


class TestActions:
    """The controls of page actions, their dispatch and their errors (components.action)."""

    @pytest.mark.parametrize(
        ("vals", "expected"),
        [
            (
                action.action_vals("clear", category="cache"),
                {"action": "clear", "category": "cache"},
            ),
            (action.action_vals(wizard_step="pv"), {"wizard_step": "pv"}),
            (action.action_vals("set", values={"dyn": 1}), {"action": "set", "dyn": 1}),
            # A value can not break out of the JSON
            (action.action_vals("x", key='a", evil: "b'), {"action": "x", "key": 'a", evil: "b'}),
        ],
    )
    def test_static_values_are_json(self, vals: str, expected: dict) -> None:
        assert json.loads(vals) == expected

    def test_values_read_in_the_browser_are_javascript(self) -> None:
        vals = action.action_vals("x", js={"v": "this.value"}, key='a"b')
        assert vals == 'js:{ "action": "x", "key": "a\\"b", "v": this.value }'

    def test_attrs_post_to_the_page_content(self) -> None:
        assert action.action_attrs("/aeozdash/admin", "clear") == {
            "hx_post": "/aeozdash/admin",
            "hx_target": "#page-content",
            "hx_vals": '{"action": "clear"}',
        }
        # A form sends its fields, no values
        assert action.action_attrs("/aeozdash/wizard", method="put", target=None) == {
            "hx_put": "/aeozdash/wizard"
        }

    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            (None, None),
            ({}, None),
            ({"category": "cache"}, None),
            ({"category": "database", "action": "clear"}, None),
            ({"category": "cache", "action": "clear"}, "cleared"),
        ],
    )
    def test_dispatch_runs_the_handler_of_the_category(
        self, data: dict | None, expected: str | None
    ) -> None:
        assert (
            action.dispatch(data, {"clear": lambda data: "cleared"}, category="cache") == expected
        )

    def test_dispatch_shows_an_unknown_action(self) -> None:
        data = {"category": "cache", "action": "nonsense"}
        status = action.dispatch(data, {"clear": lambda data: "cleared"}, category="cache")
        assert "Unknown action 'nonsense'." in to_xml(status)
        assert action.unknown_status(data, status, {"clear": None}) is status
        assert action.status_of(data, status, "clear") is None
        assert action.status_of(data, status, "clear", "nonsense") is status
        # A known action's status is shown at its control, not as unknown
        assert action.unknown_status({"action": "clear"}, "cleared", {"clear": None}) is None

    def test_client_error_appends_the_error(self) -> None:
        error = AeozClientError("503: busy", status_code=503)
        html = to_xml(action.client_error("Can not clear the cache", error))
        assert "Can not clear the cache: 503: busy" in html
        assert 'role="alert"' in html


class TestDashboardTabsAndFooter:
    """The menu tabs, the footer and the page loader are on every page.

    They send no value of the Config page.
    """

    @pytest.mark.parametrize(
        "component",
        [
            pytest.param(lambda: DashboardTabs({"Config": "/aeozdash/configuration"}), id="tabs"),
            pytest.param(lambda: DashboardFooter("AEOZ", path="/aeozdash/footer"), id="footer"),
            pytest.param(lambda: DashboardPageLoader("/aeozdash/configuration"), id="loader"),
        ],
    )
    def test_includes_no_search_box(self, component: Callable[[], FT]) -> None:
        page = BeautifulSoup(to_xml(component()), "html.parser")
        includes = [element["hx-include"] for element in page.select("[hx-include]")]
        assert all("config-search" not in include for include in includes)


class TestStatusMessages:
    """Status messages use the colors of the AEOZdash theme, readable in light and dark mode."""

    @pytest.mark.parametrize(
        ("component", "tone"),
        [(Success, "success"), (Info, "info"), (Error, "error")],
    )
    def test_message_uses_the_theme_colors(self, component, tone):
        html = to_xml(component("Saved battery profile 'x'."))
        box_cls, icon_cls = STATUS_TONES[tone]
        assert 'role="alert"' in html
        assert "text-foreground" in html
        assert box_cls in html
        assert icon_cls in html
        assert "Saved battery profile" in html

    @pytest.mark.parametrize("component", [Success, Info, Error, UpdateError])
    def test_no_daisy_alert_colors(self, component):
        """DaisyUI's alert colors come from its own theme: dark text on green or gray."""
        html = to_xml(component("message"))
        assert "alert-success" not in html
        assert "alert-info" not in html
        assert "alert-error" not in html

    def test_update_error_keeps_the_details(self):
        html = to_xml(UpdateError("first line\nsecond line"))
        assert "<details" in html
        assert "first line" in html
        assert STATUS_TONES["error"][0] in html
