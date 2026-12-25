"""Tests for the shared AEOZdash components."""

import json
from collections.abc import Callable

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import FT, to_xml
from monsterui import franken
from monsterui.franken import Grid

from aeoz.applications.aeozdash.components import html
from aeoz.applications.aeozdash.components.configcard.forms import (
    ConfigCard,
    UpdateError,
    make_config_update_list_form,
    make_config_update_map_form,
    make_config_update_time_windows_windows_form,
    make_config_update_value_form,
)
from aeoz.applications.aeozdash.components.widgets import (
    STATUS_TONES,
    Error,
    Info,
    Success,
)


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
        editor_buttons = page.select("button[hx-vals*='shown:']")
        assert editor_buttons
        assert all(f"shown: {json.dumps(value)}" in str(b["hx-vals"]) for b in editor_buttons)
        field = page.select_one("#test-setting-update-form input[type='text']")
        assert field is not None
        assert field["value"] == rejected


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
            # MonsterUI's Script and Style escape the code.
            (html.Script("a => a && b"), franken.Script("a => a && b"), "a => a && b"),
            (html.Style("a > b {}"), franken.Style("a > b {}"), "a > b {}"),
        ],
    )
    def test_tag_renders_what_monsterui_does_not(
        self, tag: FT, monsterui: FT, expected: str
    ) -> None:
        assert expected in to_xml(tag)
        assert expected not in to_xml(monsterui)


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
