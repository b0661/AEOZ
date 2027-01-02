"""Tests for the AEOZdash setup wizard."""

from __future__ import annotations

import gzip
import json
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
import yaml
from bs4 import BeautifulSoup, Tag
from defusedxml import ElementTree as ET  # type: ignore[import-untyped]
from fasthtml.common import to_xml
from urllib3.response import HTTPResponse

from aeoz.applications.aeoz.api import roofdata as pvplaneorientation
from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.configcard import card, change
from aeoz.applications.aeozdash.components.configcard.details import (
    create_config_details,
)
from aeoz.applications.aeozdash.pages.wizard import page as page_module
from aeoz.applications.aeozdash.pages.wizard import step as step_module
from aeoz.applications.aeozdash.pages.wizard.page import (
    WIZARD_STEPS,
    Wizard,
)
from aeoz.applications.aeozdash.pages.wizard.step import (
    StepRegistry,
    WizardStep,
    config_value,
    step_config_names,
    step_todo,
)
from aeoz.applications.aeozdash.pages.wizard.steps import control, finish, location, pv
from aeoz.applications.aeozdash.pages.wizard.steps.pv import peakpower_from_modules
from aeoz.applications.aeozdash.translation import using_display_language
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.config import ConfigEOS, GeneralSettings
from aeoz.config.readiness import (
    PROVIDER_REQUIREMENTS,
    PV_PLANES,
    ConfigReadiness,
    config_readiness,
)
from aeoz.devices.devicesabc import BatteryOperationMode
from aeoz.optimization.optimization import OptimizationAlgorithm
from aeoz.utils.location import is_bavaria_aerial_covered

# Client of an AEOZ application the tests never reach: they replace its access in the wizard.
AEOZ = AeozClient("localhost", 8603, MagicMock())


def empty_pv_module_search_options() -> dict[str, list[float] | list[int]]:
    """Return no dimensions for the inert wizard client used by these tests."""
    return {"width_m": [], "length_m": [], "cells_in_series": []}


setattr(AEOZ, "pvlib_module_search_options", empty_pv_module_search_options)

DEFAULT_LOCATION = (
    GeneralSettings.model_fields["latitude"].default,
    GeneralSettings.model_fields["longitude"].default,
)


@pytest.fixture
def config(config_eos) -> dict[str, Any]:
    """The default EOS configuration as the AEOZ application returns it."""
    return json.loads(config_eos.model_dump_json())


@pytest.fixture
def config_details(config_eos, config) -> dict[str, dict]:
    """Configuration details of the default EOS configuration."""
    return create_config_details(type(config_eos), config)


def set_value(config_details: dict[str, dict], name: str, value: Any) -> None:
    """Set the current value in configuration details."""
    config_details[name]["value"] = json.dumps(value)


class TestWizardSteps:
    """The step definitions."""

    def test_step_ids_are_unique(self):
        ids = [step.id for step in WIZARD_STEPS.steps()]
        assert len(ids) == len(set(ids))

    def test_steps_have_title_and_intro(self):
        for step in WIZARD_STEPS.steps():
            assert step.title
            assert step.summary.strip()
            assert step.intro.strip()

    def test_config_names_exist(self, config_details):
        """A renamed configuration value must not silently drop out of the wizard."""
        for step in WIZARD_STEPS.steps():
            names = list(step.config_names)
            for choice in step.choices:
                assert choice.name in step.config_names, f"{step.id}: {choice.name}"
                for chosen in choice.config_names.values():
                    names.extend(chosen)
            for name in names:
                assert name in config_details, f"Step {step.id}: unknown {name}."
                assert config_details[name]["read-only"] == "rw", name
                assert not config_details[name]["deprecated"], name

    def test_choice_values_exist(self, config_details):
        """A renamed provider must not silently lose its settings in the wizard."""
        for step in WIZARD_STEPS.steps():
            for choice in step.choices:
                if choice.name == "optimization.algorithm":
                    available = [algorithm.value for algorithm in OptimizationAlgorithm]
                else:
                    assert choice.name.endswith(".provider")
                    available = config_value(config_details, f"{choice.name}s")
                for value in choice.config_names:
                    assert value in available, f"Step {step.id}: unknown {value}."

    def test_control_step_names_every_controller_type(self):
        """A new controller type must not be missing from the Device control step."""
        from aeoz.adapter.control import controller_types

        for controller_type in controller_types():
            assert f"`{controller_type}`" in WIZARD_STEPS.step("control").intro

    def test_checked_steps_are_the_readiness_areas(self, config):
        """Each checked step shows the area of the same id, and every area has a step."""
        fields = GeneralSettings.model_fields
        areas = config_readiness(
            config,
            default_location=(fields["latitude"].default, fields["longitude"].default),
            addon=False,
        ).areas
        assert {step.id for step in WIZARD_STEPS.steps() if step.checked} == set(areas)

    def test_planes_providers_show_the_planes(self):
        """Providers that need planes show them in the PV step."""
        choice = WIZARD_STEPS.step("pv").choices[0]
        for provider, names in PROVIDER_REQUIREMENTS["pvforecast"].items():
            if PV_PLANES in names:
                assert PV_PLANES in choice.config_names[provider], provider

    def test_choice_follows_value(self, config_details):
        step = WIZARD_STEPS.step("load")
        set_value(config_details, "load.provider", "LoadVrm")
        assert step_config_names(step, config_details) == [
            "load.provider",
            "load.vrm.site_id",
            "load.vrm.token",
        ]
        set_value(config_details, "load.provider", None)
        assert step_config_names(step, config_details) == ["load.provider"]

    def test_choice_with_list_value(self, config_details):
        step = WIZARD_STEPS.step("measurements")
        set_value(config_details, "adapter.provider", ["HomeAssistant", "NodeRED"])
        names = step_config_names(step, config_details)
        assert "adapter.nodered.host" in names
        assert "adapter.nodered.port" in names
        assert len(names) == len(set(names))

    def test_homeassistant_step_shows_all_adapter_settings(self, config_details):
        """Every writable setting of the Home Assistant adapter is in its step."""
        adapter_names = [
            name
            for name, details in config_details.items()
            if name.startswith("adapter.homeassistant.")
            and name.count(".") == 2
            and details["read-only"] == "rw"
            and not details["deprecated"]
        ]
        assert adapter_names
        names = step_config_names(WIZARD_STEPS.step("homeassistant"), config_details)
        assert sorted(names) == sorted(adapter_names)

    def test_homeassistant_soc_template_requires_valid_percentage(self) -> None:
        """The wizard must not turn a missing battery reading into an empty battery."""
        example = WIZARD_STEPS.step("homeassistant").example
        block = example.split("```yaml", 1)[1].split("```", 1)[0]
        sensor = yaml.safe_load(block)["template"][0]["sensor"][0]

        assert sensor["availability"] == (
            "{{ states('sensor.battery_soc') | is_number and "
            "0 <= (states('sensor.battery_soc') | float(-1)) <= 100 }}"
        )
        assert sensor["state"] == "{{ (states('sensor.battery_soc') | float / 100) | round(3) }}"

    @pytest.mark.parametrize("algorithm", [algorithm.value for algorithm in OptimizationAlgorithm])
    def test_horizon_follows_algorithm(self, config_details, algorithm):
        set_value(config_details, "optimization.algorithm", algorithm)
        names = step_config_names(WIZARD_STEPS.step("horizon"), config_details)
        horizons = [name for name in names if name.endswith(".horizon_hours")]
        assert horizons == [f"optimization.{algorithm.lower()}.horizon_hours"]

    @pytest.mark.parametrize(
        ("algorithm", "expected"),
        [
            ("GENETIC", ["optimization.genetic.measurement_max_age_seconds"]),
            ("GENETIC0", []),
            ("OHMRAKEL42", ["optimization.ohmrakel42.measurement_max_age_seconds"]),
        ],
    )
    def test_measurement_age_follows_algorithm(self, config_details, algorithm, expected):
        set_value(config_details, "optimization.algorithm", algorithm)
        names = step_config_names(WIZARD_STEPS.step("measurements"), config_details)
        assert [name for name in names if name.endswith("measurement_max_age_seconds")] == expected

    def test_registry_orders_by_number(self):
        """Steps are ordered by their number, not by when they were registered."""
        registry = StepRegistry()
        with pytest.raises(ValueError, match="No wizard step"):
            registry.step("first")
        later = registry.register(20, WizardStep(id="later", title="Later", intro="2"))
        first = registry.register(10, WizardStep(id="first", title="First", intro="1"))
        assert registry.steps() == (first, later)
        assert registry.step("later") is later
        assert registry.step("unknown") is first
        with pytest.raises(ValueError, match="number 10"):
            registry.register(10, WizardStep(id="other", title="Other", intro="3"))
        with pytest.raises(ValueError, match="'later' is registered twice"):
            registry.register(30, WizardStep(id="later", title="Again", intro="4"))

    def test_every_step_module_is_registered(self):
        """A step module the page does not register would silently be missing."""
        import importlib
        import pkgutil

        from aeoz.applications.aeozdash.pages.wizard import steps

        defined = sorted(
            importlib.import_module(f"{steps.__name__}.{module.name}").STEP.id
            for module in pkgutil.iter_modules(steps.__path__)
        )
        assert defined == sorted(step.id for step in WIZARD_STEPS.steps())

    def test_wizard_step(self):
        assert WIZARD_STEPS.step("location").id == "location"
        assert WIZARD_STEPS.step(None) is WIZARD_STEPS.steps()[0]
        assert WIZARD_STEPS.step("unknown") is WIZARD_STEPS.steps()[0]

    def test_config_value(self, config_details):
        assert config_value(config_details, "prediction.hours") == 48
        assert config_value(config_details, "no.such.value", "default") == "default"


class TestWizardStatus:
    """What the steps show as still to do: the result of the AEOZ application."""

    def test_step_shows_its_area(self):
        readiness = ConfigReadiness(
            ready=False, areas={"location": ["one"], "pv": []}, hints={"pv": ["hint"]}
        )
        assert step_todo(WIZARD_STEPS.step("location"), readiness) == ["one"]
        assert step_todo(WIZARD_STEPS.step("pv"), readiness) == []
        assert step_module.step_hints(WIZARD_STEPS.step("pv"), readiness) == ["hint"]
        assert step_module.step_hints(WIZARD_STEPS.step("location"), readiness) == []

    def test_step_shows_its_area_in_the_display_language(self, config):
        without_latitude = {**config, "general": {**config["general"], "latitude": None}}
        readiness = config_readiness(
            without_latitude, default_location=DEFAULT_LOCATION, addon=False
        )
        with using_display_language("de"):
            assert step_todo(WIZARD_STEPS.step("location"), readiness) == [
                "Breiten- und Längengrad sind nicht eingestellt."
            ]
            # Sentences without matching items, e.g. from another version, stay English
            readiness.area_items["location"] = []
            assert step_todo(WIZARD_STEPS.step("location"), readiness) == [
                "Latitude and longitude are not set."
            ]

    def test_values_are_not_translated(self, config):
        devices = {**config["devices"], "batteries": {"Plan": {}}}
        devices["inverters"] = {key: {"battery_id": "Plan"} for key in ("inv1", "inv2")}
        readiness = config_readiness(
            {**config, "devices": devices, "adapter": {**config["adapter"], "provider": []}},
            default_location=DEFAULT_LOCATION,
            addon=False,
        )
        with using_display_language("de"):
            (todo,) = step_todo(WIZARD_STEPS.step("measurements"), readiness)
            assert (
                "Plan ist mehreren Wechselrichtern zugeordnet (inv1, inv2). "
                'Siehe "Several inverters at one battery" in der Dokumentation.'
            ) in step_todo(WIZARD_STEPS.step("devices"), readiness)
        assert "Ladezustand von Plan bekannt" in todo

    def test_step_without_check_has_nothing_to_do(self):
        readiness = ConfigReadiness(ready=False, areas={"start": ["x"]}, hints={"start": ["y"]})
        assert step_todo(WIZARD_STEPS.step("start"), readiness) == []
        assert step_module.step_hints(WIZARD_STEPS.step("start"), readiness) == []

    def test_unknown_readiness_reports_nothing(self):
        assert step_todo(WIZARD_STEPS.step("location"), None) == []
        assert step_module.step_hints(WIZARD_STEPS.step("location"), None) == []

    def test_hints_do_not_make_a_step_undone(self):
        readiness = ConfigReadiness(ready=True, areas={"prices": []}, hints={"prices": ["hint"]})
        html = to_xml(step_module.todo_list(WIZARD_STEPS.step("prices"), readiness))
        assert "Nothing left to do in this step." in html
        assert "hint" in html

    def test_get_readiness(self, monkeypatch):
        transport = MagicMock()
        transport.request.return_value = MagicMock(
            status_code=200, json=lambda: {"ready": False, "areas": {"location": ["one"]}}
        )
        readiness = page_module.get_readiness(AeozClient("localhost", 8603, transport))
        assert readiness is not None
        assert (readiness.ready, readiness.areas, readiness.hints) == (
            False,
            {"location": ["one"]},
            {},
        )
        assert [call.args[1] for call in transport.request.call_args_list] == [
            "http://localhost:8603/v1/config/readiness"
        ]

    def test_get_readiness_without_server(self, aeoz_offline):
        assert page_module.get_readiness(aeoz_offline) is None


class TestWizardPage:
    """The rendered wizard page."""

    @pytest.fixture
    def eos(self, monkeypatch, config) -> dict[str, list]:
        """Replace the access to the AEOZ application; records the calls."""
        calls: dict[str, list] = {"update": [], "save": []}

        def save_config(aeoz):
            calls["save"].append(aeoz)
            return "saved-by-test"

        monkeypatch.setattr(
            page_module, "read_config", lambda aeoz: create_config_details(ConfigEOS, config)
        )
        fields = GeneralSettings.model_fields
        monkeypatch.setattr(
            page_module,
            "get_readiness",
            lambda aeoz: config_readiness(
                config,
                default_location=(fields["latitude"].default, fields["longitude"].default),
                addon=False,
            ),
        )

        def apply_change(aeoz, data, view) -> bool:
            if data.get("action") != "update":
                return False
            calls["update"].append(data)
            return True

        monkeypatch.setattr(page_module, "apply_change", apply_change)
        monkeypatch.setattr(finish, "save_config", save_config)
        # The Device control step lists the discovery methods of the AEOZ application.
        monkeypatch.setattr(AeozClient, "discovery_methods", lambda self: [])
        monkeypatch.setattr(AeozClient, "discovery_job", lambda self: None)
        monkeypatch.setattr(AeozClient, "controller_types", lambda self: [])
        return calls

    def test_first_step_is_default(self, eos):
        html = to_xml(Wizard(AEOZ, view=VisitorView()))
        assert f"Step 1 of {len(WIZARD_STEPS.steps())}: Start" in html
        assert 'id="wizard-next"' in html
        assert 'id="wizard-back"' not in html

    @pytest.mark.parametrize("step_id", [step.id for step in WIZARD_STEPS.steps()])
    def test_every_step_renders(self, eos, step_id):
        """Every step shows its number and its title.

        Variants: one per step of the wizard.
        """
        html = to_xml(Wizard(AEOZ, {"wizard_step": step_id}, view=VisitorView()))
        number = [step.id for step in WIZARD_STEPS.steps()].index(step_id) + 1
        assert (
            f"Step {number} of {len(WIZARD_STEPS.steps())}: {WIZARD_STEPS.step(step_id).title}"
            in html
        )

    def test_step_shows_only_its_config(self, eos):
        html = to_xml(Wizard(AEOZ, {"wizard_step": "location"}, view=VisitorView()))
        assert "Location" in html
        assert "general.latitude" in html
        assert "general.longitude" in html
        page = BeautifulSoup(html, "html.parser")
        sections = {}
        for section in page.select("details"):
            section_summary = section.find("summary")
            if section_summary is not None:
                sections[section_summary.get_text(" ", strip=True)] = section
        summary = WIZARD_STEPS.step("location").summary
        assert summary in page.get_text(" ", strip=True)
        assert "Description" in sections and "open" not in sections["Description"].attrs
        assert "Example" in sections and "open" not in sections["Example"].attrs
        # Example, status and navigation
        assert "Munich" in html
        assert "still the default values" in html
        assert 'id="wizard-back"' in html
        assert 'id="wizard-next"' in html
        # Configuration of other steps is not shown
        assert "ems.interval" not in html
        assert "server.aeoz.port" not in html

    def test_translated_description_renders_markdown_table(
        self: TestWizardPage, eos: dict[str, list], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Translated detailed guidance can include a Markdown table."""
        steps = StepRegistry()
        steps.register(
            10,
            WizardStep(
                id="markdown",
                title="Markdown",
                summary="Short summary",
                intro="source description",
            ),
        )
        translated_description = """| German label | Value |
| --- | --- |
| Dachneigung | 30° |"""
        monkeypatch.setattr(page_module, "WIZARD_STEPS", steps)
        monkeypatch.setattr(
            page_module,
            "tr",
            lambda message, **kwargs: (
                translated_description if message == "source description" else message
            ),
        )

        page = BeautifulSoup(to_xml(Wizard(AEOZ, view=VisitorView())), "html.parser")

        table = page.select_one("details table")
        assert table is not None
        assert [cell.get_text(strip=True) for cell in table.select("th, td")] == [
            "German label",
            "Value",
            "Dachneigung",
            "30°",
        ]

    def test_requests_carry_the_step(self, eos):
        """Updates sent by the configuration cards must come back to the wizard."""
        page = Wizard(AEOZ, {"wizard_step": "horizon"}, view=VisitorView())
        assert page.attrs["id"] == "wizard"
        # The AEOZdash script adds the step to every request from within.
        assert page.attrs["data-aeozdash-wizard-step"] == "horizon"
        assert "hx-vals" not in page.attrs

    def test_provider_settings_are_shown(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastSolcast"
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        assert "pvforecast.solcast.api_key" in html
        assert "pvforecast.vrm.token" not in html

    def test_weather_provider_select(self, eos: dict[str, list], config: dict[str, Any]) -> None:
        """Offer the providers of the AEOZ application and show the selected one's settings."""
        config["weather"]["provider"] = "WeatherImport"
        html = to_xml(Wizard(AEOZ, {"wizard_step": "weather"}, view=VisitorView()))
        page = BeautifulSoup(html, "html.parser")
        options = page.select("#weather-provider-value-select option[value]:not([disabled])")
        assert [option["value"] for option in options] == [
            *config["weather"]["providers"],
            "None",
        ]
        assert (
            page.select_one(
                '#weather-provider-value-select option[value="WeatherImport"][selected]'
            )
            is not None
        )
        assert "weather.weatherimport.import_file_path" in html

    def test_update(self, eos):
        data = {
            "wizard_step": "location",
            "action": "update",
            "key": "general.latitude",
            "value": "48.137",
        }
        html = to_xml(Wizard(AEOZ, data, view=VisitorView()))
        assert eos["update"] == [data]
        assert eos["save"] == []
        assert f"Step 2 of {len(WIZARD_STEPS.steps())}: Location" in html

    def test_search_does_not_change_config(self, eos, monkeypatch):
        monkeypatch.setattr(
            location,
            "search_locations",
            lambda query, language: [
                {"name": "München, Bayern, Deutschland", "latitude": 48.137, "longitude": 11.575}
            ],
        )
        aeoz = MagicMock(spec=AeozClient)
        with using_display_language("de"):
            html = to_xml(
                Wizard(
                    aeoz,
                    {
                        "wizard_step": "location",
                        "action": "search_location",
                        "location_query": "München",
                    },
                    view=VisitorView(),
                )
            )
        assert "München, Bayern, Deutschland" in html
        assert "Diesen Standort übernehmen" in html
        assert "Auf der Karte anpassen" in html
        aeoz.update_config.assert_not_called()

    def test_search_uses_the_display_language(self, eos, monkeypatch):
        languages: list[str] = []

        def search(query: str, language: str) -> list:
            languages.append(language)
            return []

        monkeypatch.setattr(location, "search_locations", search)
        with using_display_language("de"):
            html = to_xml(
                Wizard(
                    AEOZ,
                    {"wizard_step": "location", "action": "search_location", "location_query": "x"},
                    view=VisitorView(),
                )
            )
        assert languages == ["de"]
        assert "Keine Orte gefunden" in html

    def test_location_search_form_through_ingress(self, eos: dict[str, list]) -> None:
        """Send the query and the current wizard step without multipart encoding."""
        html = to_xml(Wizard(AEOZ, {"wizard_step": "location"}, view=VisitorView()))
        page = BeautifulSoup(html, "html.parser")
        query = page.select_one("input[name=location_query]")
        assert query is not None
        assert page.select_one("#wizard-location-map-canvas") is not None
        assert page.select_one("[data-location-map-open]") is not None
        assert "Search terms are sent to Open-Meteo only when you submit the form." in html
        data_sources = next(
            (
                summary
                for summary in page.select("details > summary")
                if summary.get_text(strip=True) == "Location data sources"
            ),
            None,
        )
        assert data_sources is not None
        assert "The visible map area is requested from the configured tile source" in html
        assert "wizard/location/map/tiles/{z}/{x}/{y}" in str(
            page.select_one("#wizard-location-map-canvas")
        )
        assert "assets/vendor/leaflet-1.9.4.js" in str(
            page.select_one("#wizard-location-map-canvas")
        )
        form = query.find_parent("form")
        assert form is not None
        assert form["enctype"] == "application/x-www-form-urlencoded"
        assert form.select_one("input[name=action][value=search_location]") is not None
        wizard_page = form.find_parent(id="wizard")
        assert wizard_page is not None
        # The AEOZdash script adds the step of this attribute to every request from within.
        assert wizard_page["data-aeozdash-wizard-step"] == "location"

    def test_find_devices_search_and_add(
        self, eos: dict[str, list], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The Device control step searches devices and adds a found one; so does Devices."""
        monkeypatch.setattr(control, "read_config", page_module.read_config)  # as the eos fixture
        aeoz = MagicMock(spec=AeozClient)
        aeoz.discovery_methods.return_value = [
            {
                "method_id": "sma:speedwire",
                "description": "Finds SMA devices.",
                "hints_schema": {"properties": {"duration_s": {"type": "number"}}},
                "default_hints": {"duration_s": 3.0},
            }
        ]
        meter: dict[str, Any] = {
            "vendor": "SMA",
            "product": "Energy Meter 2.0",
            "last_seen": "2026-12-28T10:00:00+00:00",
            "proposals": [{"controller_type": "sma:energy-meter", "settings": {"serial": 7}}],
        }
        aeoz.discovery_estimate.return_value = {"estimate_s": 4.0}
        aeoz.start_discovery_job.return_value = {"job_id": "j1"}
        aeoz.discovery_job.return_value = None  # no search yet
        aeoz.discovery_report.return_value = None
        step = {"wizard_step": "control"}

        def render(**data: Any) -> BeautifulSoup:
            page = Wizard(aeoz, {**step, **data}, view=VisitorView())
            return BeautifulSoup(to_xml(page), "html.parser")

        page = render()
        search = page.select_one("#wizard-device-discovery form")
        assert search is not None and search.select_one(
            "input[name='hint_sma:speedwire:duration_s']"
        )
        # The AEOZ application keeps what the search found in the report of the method.
        report = {"time": "2026-12-28T10:00:00+00:00", "hints": {}, "notes": [], "devices": [meter]}
        aeoz.discovery_report.return_value = report
        found = render(
            **{
                "action": "search_devices",
                "discovery_methods": "sma:speedwire",
                "hint_sma:speedwire:duration_s": "2",
            }
        )
        aeoz.start_discovery_job.assert_called_once_with({"sma:speedwire": {"duration_s": 2.0}})
        assert "Energy Meter 2.0" in found.text
        # The state of the running job answers its poll alone, not the whole step.
        aeoz.discovery_job.return_value = {"job_id": "j1", "status": "running", "methods": []}
        state = render(action="discovery_job_status", job_id="j1", found="0", running="1")
        assert state.select_one("#discovery-job[hx-trigger]") is not None
        assert state.select_one("#wizard") is None
        # The results it reloads answer alone too, with the devices found so far.
        results = render(action="discovery_reports")
        assert results.select_one("#discovery-reports") is not None
        assert results.select_one("#wizard") is None and "Energy Meter 2.0" in results.text
        # It reads the configuration itself (partial actions come first): with meter1 taken by
        # hand meanwhile, the found meter gets another id.
        taken = {"adapter.control.controllers": {"value": json.dumps({"meter1": {}})}}
        with monkeypatch.context() as patched:
            patched.setattr(control, "read_config", lambda aeoz: taken)
            again = render(action="discovery_reports").select_one("input[name=device_id_0]")
        assert again is not None and again["value"] == "meter2"
        add = found.select_one("form:has(input[name=proposals])")
        assert add is not None
        posted = {str(i["name"]): str(i.get("value", "")) for i in add.select("input[name]")}
        assert posted["action"] == "add_device" and posted["device_id_0"] == "meter1"
        meter["proposals"][0]["configured_as"] = "meter1"  # as the AEOZ application then reports
        result = render(**posted)
        key, change_group = aeoz.change_config.call_args.args
        assert key == "adapter.control.controllers"
        assert change_group({})["meter1"]["serial"] == 7
        assert "Added: meter1" in result.text
        # The Devices step shows the same card.
        devices = render(wizard_step="devices")
        assert devices.select_one("#wizard-device-discovery form:has(input[name=proposals])")

    def test_homeassistant_location_preview_dismiss_and_apply(self, eos: dict[str, list]) -> None:
        """Only the confirmation of the pair shown changes the configuration."""
        aeoz = MagicMock(spec=AeozClient)
        aeoz.homeassistant_location.return_value = {"latitude": 0.0, "longitude": -8.123456}
        step = {"wizard_step": "location"}

        def render(**action: Any) -> BeautifulSoup:
            with using_display_language("de"):
                page = Wizard(aeoz, {**step, **action}, view=VisitorView())
                return BeautifulSoup(to_xml(page), "html.parser")

        page = render()
        aeoz.homeassistant_location.assert_not_called()
        button = page.find("button", string="Standort aus Home Assistant anzeigen")
        assert button is not None
        assert button["hx-target"] == "#wizard-ha-preview"
        assert page.select_one("#wizard-ha-preview[aria-live=polite]") is not None
        action = json.loads(str(button["hx-vals"]))
        preview = render(**action)
        aeoz.homeassistant_location.assert_called_once_with()
        assert "Breitengrad" in preview.text and "0.0°" in preview.text
        assert "Längengrad" in preview.text and "-8.123456°" in preview.text
        assert "general.latitude" not in preview.text
        dismiss = preview.find("button", string="Verwerfen")
        assert dismiss is not None
        assert dismiss["hx-target"] == "#wizard-ha-preview"
        assert not render(**json.loads(str(dismiss["hx-vals"]))).text.strip()
        aeoz.homeassistant_location.assert_called_once()
        aeoz.update_config.assert_not_called()
        assert eos == {"update": [], "save": []}

        apply = render(**action).find("button", string="Diesen Standort übernehmen")
        assert apply is not None
        result = render(**json.loads(str(apply["hx-vals"])))
        aeoz.update_config.assert_called_once_with(
            {"general": {"latitude": 0.0, "longitude": -8.123456}}
        )
        assert "Standort übernommen" in result.text
        assert result.select_one("#wizard-location-query") is not None

    @pytest.mark.parametrize("failure", ["unreachable", "access", "invalid"])
    def test_homeassistant_location_unavailable(self, eos: dict[str, list], failure: str) -> None:
        """A failed preview offers manual entry without the details of the failure."""
        aeoz = MagicMock(spec=AeozClient)
        if failure == "invalid":
            aeoz.homeassistant_location.return_value = {"latitude": 52, "longitude": "private"}
        else:
            aeoz.homeassistant_location.side_effect = AeozClientError(
                "private", status_code=503 if failure == "access" else None, detail="private"
            )
        data = {"wizard_step": "location", "action": "preview_homeassistant_location"}
        html = to_xml(Wizard(aeoz, data, view=VisitorView()))
        assert "enter coordinates manually" in html
        assert "private" not in html
        assert "apply_location" not in html
        aeoz.update_config.assert_not_called()

    def test_apply_location_updates_both_coordinates(self, eos):
        aeoz = MagicMock(spec=AeozClient)
        html = to_xml(
            Wizard(
                aeoz,
                {
                    "wizard_step": "location",
                    "action": "apply_location",
                    "latitude": "48.137",
                    "longitude": "11.575",
                },
                view=VisitorView(),
            )
        )
        aeoz.update_config.assert_called_once_with(
            {"general": {"latitude": 48.137, "longitude": 11.575}}
        )
        assert "Location applied" in html

    @pytest.mark.parametrize(
        "latitude,refused", [("NaN", False), ("48.137", True)], ids=["invalid", "refused"]
    )
    def test_location_not_applied(self, eos, latitude, refused):
        aeoz = MagicMock(spec=AeozClient)
        if refused:
            aeoz.update_config.side_effect = AeozClientError("refused")
        html = to_xml(
            Wizard(
                aeoz,
                {
                    "wizard_step": "location",
                    "action": "apply_location",
                    "latitude": latitude,
                    "longitude": "11",
                },
                view=VisitorView(),
            )
        )
        assert aeoz.update_config.called is refused
        assert "Could not confirm the location update" in html

    def test_failed_search_never_updates_coordinates(self, eos, monkeypatch):
        def fail(*args, **kwargs):
            raise requests.Timeout("service unavailable")

        monkeypatch.setattr(location, "search_locations", fail)
        aeoz = MagicMock(spec=AeozClient)
        with using_display_language("de"):
            html = to_xml(
                Wizard(
                    aeoz,
                    {
                        "wizard_step": "location",
                        "action": "search_location",
                        "location_query": "Berlin",
                    },
                    view=VisitorView(),
                )
            )
        aeoz.update_config.assert_not_called()
        assert "Die Ortssuche ist nicht erreichbar" in html

    def test_finish_step(self, eos):
        html = to_xml(Wizard(AEOZ, {"wizard_step": "finish"}, view=VisitorView()))
        assert 'id="wizard-save"' in html
        assert 'id="wizard-next"' not in html
        # Summary of all steps with a check
        assert "still the default values" in html
        assert eos["save"] == []

    def test_unknown_readiness_is_reported(self, eos, monkeypatch):
        monkeypatch.setattr(page_module, "get_readiness", lambda aeoz: None)
        html = to_xml(Wizard(AEOZ, {"wizard_step": "location"}, view=VisitorView()))
        assert "Can not read from EOS what is still to do." in html
        assert "Nothing left to do" not in html

    def test_unavailable_server(self, aeoz_offline):
        """Without an answer of EOS the wizard says so instead of failing."""
        page = Wizard(aeoz_offline, {"wizard_step": "location"}, view=VisitorView())
        html = to_xml(page)
        assert "Can not read the configuration from &#x27;localhost&#x27;" in html or (
            "Can not read the configuration from 'localhost'" in html
        )
        assert json.loads(page.attrs["hx-vals"]) == {"wizard_step": "location"}
        assert page.attrs["data-aeozdash-wizard-step"] == "location"
        # The navigation stays
        assert 'id="wizard-next"' in html
        assert 'id="wizard-step-pv"' in html

    def test_unavailable_server_on_update(self, eos, monkeypatch, aeoz_offline):
        """A failing update shows the error instead of failing the page.

        The configuration is read again, only the change gets no answer.
        """
        monkeypatch.setattr(page_module, "apply_change", change.apply_change)
        page = Wizard(
            aeoz_offline,
            {
                "wizard_step": "location",
                "action": "update",
                "key": "general.latitude",
                "value": "1",
            },
            view=VisitorView(),
        )
        assert "Check whether general.latitude was changed" in to_xml(page)

    def test_configuration_error_of_the_server(self, eos, monkeypatch):
        """A configuration the server could not give is no empty setup."""

        def read_config(aeoz):
            raise AeozClientError("500: configuration not available", status_code=500)

        monkeypatch.setattr(page_module, "read_config", read_config)
        html = to_xml(Wizard(AEOZ, {"wizard_step": "location"}, view=VisitorView()))
        assert "Can not read the configuration from" in html
        assert "Nothing left to do" not in html
        assert 'id="wizard-back"' in html

    def test_server_error_without_detail(self, monkeypatch):
        """An error answer of the server without ``detail`` is no crash."""
        transport = MagicMock()
        transport.request.return_value = MagicMock(
            status_code=500,
            text="Internal Server Error",
            json=lambda: {"title": "Internal Server Error"},
        )
        aeoz = AeozClient("localhost", 8603, transport)
        with pytest.raises(AeozClientError, match="500: Internal Server Error"):
            card.read_config(aeoz)
        html = to_xml(Wizard(aeoz, {"wizard_step": "location"}, view=VisitorView()))
        assert "Can not read the configuration from" in html

    def test_tibber_feed_in_shows_the_tibber_token(self):
        """FeedInTariffTibber needs the token of the electricity price: the step shows it."""
        choice = next(
            c for c in WIZARD_STEPS.step("prices").choices if c.name == "feedintariff.provider"
        )
        assert "elecprice.tibber.access_token" in choice.config_names["FeedInTariffTibber"]

    def test_save(self, eos):
        html = to_xml(
            Wizard(AEOZ, {"wizard_step": "finish", "action": "save_to_file"}, view=VisitorView())
        )
        assert eos["save"] == [AEOZ]
        assert "saved-by-test" in html

    def test_actions_belong_to_their_step(self, eos):
        """An action of another step is unknown and does nothing."""
        html = to_xml(
            Wizard(AEOZ, {"wizard_step": "prices", "action": "save_to_file"}, view=VisitorView())
        )
        assert eos["save"] == []
        assert "Unknown action" in html
        assert 'id="wizard-save"' not in html

    def test_devices_step_has_an_example_for_every_device_type(self, eos):
        html = to_xml(Wizard(AEOZ, {"wizard_step": "devices"}, view=VisitorView()))
        for device_type in ("Battery", "Inverter", "Electric vehicle", "Home appliance"):
            assert f"<strong>{device_type}</strong>" in html

    def test_devices_step_names_existing_settings(self, eos):
        """The device settings the step names exist (they moved into profiles before)."""
        from aeoz.devices.settings.batterysettings import (
            BatteriesCommonSettings,
            BatteryProfileAdjustment,
        )
        from aeoz.devices.settings.invertersettings import (
            InverterCommonSettings,
            InverterProfileAdjustment,
        )

        html = to_xml(Wizard(AEOZ, {"wizard_step": "devices"}, view=VisitorView()))
        for model, names in (
            (BatteriesCommonSettings, ("battery_profile", "min_soc_percentage")),
            (BatteryProfileAdjustment, ("nominal_capacity_wh", "max_charge_power_w")),
            (InverterCommonSettings, ("inverter_profile", "battery_id")),
            (InverterProfileAdjustment, ("nominal_power_w",)),
        ):
            for name in names:
                assert name in model.model_fields
                assert f"<code>{name}</code>" in html or f"profile_adjustment.{name}" in html
        for stale in (
            "<code>capacity_wh</code>",
            "<code>charging_efficiency</code>",
            "<code>max_power_w</code>",
        ):
            assert stale not in html

    def test_homeassistant_example_handles_every_battery_mode(self):
        """No mode in which the battery must not discharge ends up in self consumption."""
        example = next(step.example for step in WIZARD_STEPS.steps() if step.id == "homeassistant")
        text = next(part for part in example.split("```yaml") if "automation:" in part)
        actions = yaml.safe_load(text.split("```")[0])["automation"][0]["actions"][0]
        options = {
            choice["conditions"].split("'")[1]: choice["sequence"][-1]["data"]["option"]
            for choice in actions["choose"]
        }

        assert options == {
            "forced_charge": "Charge from grid",
            "self_consumption": "Self consumption",
            "grid_support_export": "Feed into grid",
            "non_export": "Charge from PV only",
            "idle": "Stop",
        }
        assert {mode.upper() for mode in options} <= {mode.value for mode in BatteryOperationMode}
        default = [action["action"] for action in actions["default"]]
        assert default == ["persistent_notification.create"]

    def test_homeassistant_step_example_renders_yaml(self, eos):
        html = to_xml(Wizard(AEOZ, {"wizard_step": "homeassistant"}, view=VisitorView()))
        assert "<pre" in html
        assert "sensor.eos_battery1" in html
        assert "add-on" in html


class TestPeakpowerHelper:
    """Peak power of a plane from its modules."""

    @pytest.mark.parametrize(
        ("modules", "module_power", "expected"),
        [
            ("4", "500", 2.0),
            ("3", "445", 1.335),
            (20, 430.5, 8.61),
            ("2", "445,5", 0.891),
        ],
    )
    def test_peakpower_from_modules(self, modules, module_power, expected):
        assert peakpower_from_modules(modules, module_power) == expected

    @pytest.mark.parametrize(
        ("modules", "module_power"),
        [("", "500"), ("4", ""), ("0", "500"), ("2.5", "500"), ("4", "-1"), ("4", "5000")],
    )
    def test_peakpower_from_modules_invalid(self, modules, module_power):
        with pytest.raises(ValueError):
            peakpower_from_modules(modules, module_power)

    @pytest.fixture
    def eos(self, monkeypatch, config) -> dict[str, list]:
        """Replace the access to the AEOZ application; records the changes."""
        calls: dict[str, list] = {"change": []}

        monkeypatch.setattr(AEOZ, "local_pv_modules", lambda: [])

        def change_entry(aeoz, key, index, entry, change, view):
            calls["change"].append({"key": key, "index": index, "entry": entry, "change": change})
            return None

        monkeypatch.setattr(
            page_module, "read_config", lambda aeoz: create_config_details(ConfigEOS, config)
        )
        monkeypatch.setattr(page_module, "get_readiness", lambda aeoz: None)
        monkeypatch.setattr(pv, "change_entry", change_entry)
        return calls

    def test_shown_with_the_planes(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [
            {"name": "West", "surface_azimuth": 270.0, "surface_tilt": 40.0},
            {"name": "East", "surface_azimuth": 90.0, "surface_tilt": 25.0},
        ]
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        assert "Peak power from modules" in html
        assert 'id="wizard-peakpower-set"' in html
        assert "1: West" in html
        assert "2: East" in html
        assert "Starting a roof lookup sends these coordinates" in html

    def test_roof_lookup_fields_keep_zero_coordinates(
        self: TestPeakpowerHelper, eos: dict[str, list], config: dict[str, Any]
    ) -> None:
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        config["general"]["latitude"] = 0
        config["general"]["longitude"] = 0

        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))

        page = BeautifulSoup(html, "html.parser")
        latitude = page.select_one("#wizard-pv-latitude")
        longitude = page.select_one("#wizard-pv-longitude")
        assert latitude is not None and latitude["value"] == "0"
        assert longitude is not None and longitude["value"] == "0"
        lookup_buttons = page.select("button[hx-sync]")
        assert len(lookup_buttons) == 2
        assert all(
            button["hx-sync"] == "#wizard-pv-roof-results:replace" for button in lookup_buttons
        )
        assert all(
            "document.getElementById('wizard-pv-force-refresh').checked" in button["hx-vals"]
            for button in lookup_buttons
        )
        assert page.select_one("#wizard-pv-force-refresh[type=checkbox]") is not None
        assert "Bypass cached results for the next lookup" in html
        assert {button["hx-indicator"] for button in lookup_buttons} == {
            "#wizard-pv-bavaria-loading",
            "#wizard-pv-osm-loading",
        }
        assert page.select_one("#wizard-pv-bavaria-loading.htmx-indicator[role=status]") is not None
        assert "Searching Bavaria LoD2 roof data" in html
        assert "Searching OpenStreetMap roof data" in html
        apply_button = page.select_one("#wizard-pv-orientation-apply")
        assert apply_button is not None
        orientation_form = apply_button.find_parent("form")
        assert orientation_form is not None
        method_details = orientation_form.find_all("details", recursive=False)
        method_summaries = []
        for item in method_details:
            summary = item.find("summary")
            assert summary is not None
            method_summaries.append(summary.get_text(" ", strip=True))
        assert method_summaries == ["By phone", "By public roof data"]
        qr_target = page.select_one("#wizard-pv-phone-link")
        assert qr_target is not None
        phone_card = qr_target.find_parent("details")
        assert phone_card is not None and phone_card.has_attr("open")
        phone_summary = phone_card.find("summary")
        assert phone_summary is not None
        assert phone_summary.get_text(" ", strip=True) == "By phone"
        right_panel = qr_target.find_parent("div", class_="space-y-2")
        assert right_panel is not None
        phone_layout = right_panel.parent
        assert isinstance(phone_layout, Tag)
        phone_classes = phone_layout.get("class")
        assert isinstance(phone_classes, list)
        assert "md:grid-cols-2" in phone_classes
        phone_panels = phone_layout.find_all("div", recursive=False)
        assert len(phone_panels) == 2
        assert "By phone sensor" in phone_panels[0].get_text()
        assert "By phone with QR code" in phone_panels[1].get_text()
        assert right_panel.select_one("button[hx-vals*='start_phone_orientation']") is not None
        assert apply_button.find_parent("details") is None
        assert "Set PV plane orientation" in html
        pv_help = page.select("details > summary")
        assert "About magnetic declination" in [item.get_text() for item in pv_help]

    def test_asks_for_a_plane_first(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = None
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        assert "Add a plane in pvforecast.planes first" in html
        assert 'id="wizard-peakpower-set"' not in html

    def test_not_shown_without_planes_provider(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastSolcast"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        assert 'id="wizard-peakpower-set"' not in html

    def test_not_shown_for_a_provider_without_peakpower(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastPVLib"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        assert "pvforecast.planes" in html
        assert 'id="wizard-peakpower-set"' not in html

    def test_form_through_ingress(self, eos, config):
        """Send the form without multipart encoding, like the location search."""
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        html = to_xml(Wizard(AEOZ, {"wizard_step": "pv"}, view=VisitorView()))
        button = BeautifulSoup(html, "html.parser").select_one("#wizard-peakpower-set")
        assert button is not None
        form = button.find_parent("form")
        assert form is not None
        assert form["enctype"] == "application/x-www-form-urlencoded"
        wizard_page = form.find_parent(id="wizard")
        assert wizard_page is not None
        # The AEOZdash script adds the step of this attribute to every request from within.
        assert wizard_page["data-aeozdash-wizard-step"] == "pv"

    def test_invalid_input_sets_nothing(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        data = {
            "wizard_step": "pv",
            "action": "peakpower_from_modules",
            "plane": "0",
            "shown": '[{"name": "West"}]',
            "modules": "0",
            "module_power": "500",
        }
        html = to_xml(Wizard(AEOZ, data, view=VisitorView()))
        assert eos["change"] == []
        assert "at least 1" in html

    def test_apply_plane_orientation_updates_selected_plane(
        self: TestPeakpowerHelper, eos: dict[str, list], config: dict[str, Any]
    ) -> None:
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [
            {"name": "West", "surface_azimuth": 270, "surface_tilt": 40}
        ]
        data = {
            "wizard_step": "pv",
            "action": "apply_plane_orientation",
            "plane": "0",
            "shown": json.dumps(config["pvforecast"]["planes"]),
            "azimuth": "225.5",
            "tilt": "35.2",
        }

        html = to_xml(Wizard(AEOZ, data, view=VisitorView()))

        assert eos["change"] == [
            {
                "key": PV_PLANES,
                "index": 0,
                "entry": config["pvforecast"]["planes"][0],
                "change": {"surface_azimuth": 225.5, "surface_tilt": 35.2},
            }
        ]
        assert "Applied orientation and tilt" in html

    @pytest.mark.parametrize("azimuth,tilt", [("361", "30"), ("180", "91"), ("nan", "30")])
    def test_invalid_orientation_sets_nothing(
        self: TestPeakpowerHelper,
        eos: dict[str, list],
        config: dict[str, Any],
        azimuth: str,
        tilt: str,
    ) -> None:
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        data = {
            "wizard_step": "pv",
            "action": "apply_plane_orientation",
            "plane": "0",
            "shown": json.dumps(config["pvforecast"]["planes"]),
            "azimuth": azimuth,
            "tilt": tilt,
        }

        html = to_xml(Wizard(AEOZ, data, view=VisitorView()))

        assert eos["change"] == []
        assert "Read the plane orientation before applying it." in html

    def test_texts_in_german(self, eos, config):
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        data = {
            "wizard_step": "pv",
            "action": "peakpower_from_modules",
            "plane": "0",
            "shown": '[{"name": "West"}]',
            "modules": "1",
            "module_power": "500",
        }
        with using_display_language("de"):
            html = to_xml(Wizard(AEOZ, data, view=VisitorView()))
        assert eos["change"][0]["change"] == {"peakpower": 0.5}
        assert "Leistung aus den Modulen" in html
        assert "pvforecast.planes.0.peakpower auf 0.5 kW gesetzt." in html

    @pytest.mark.parametrize("shown", ["", "[]", "no json"])
    def test_a_form_without_the_plane_sets_nothing(self, eos, config, shown):
        config["pvforecast"]["provider"] = "PVForecastAkkudoktor"
        config["pvforecast"]["planes"] = [{"name": "West"}]
        data = {
            "wizard_step": "pv",
            "action": "peakpower_from_modules",
            "plane": "0",
            "shown": shown,
            "modules": "3",
            "module_power": "500",
        }
        html = to_xml(Wizard(AEOZ, data, view=VisitorView()))
        assert eos["change"] == []
        assert "Select a plane." in html

    @pytest.mark.parametrize("ready", [False, True])
    def test_module_peakpower_updates_only_peakpower(
        self, monkeypatch: pytest.MonkeyPatch, ready: bool
    ) -> None:
        client = MagicMock(spec=AeozClient)
        client.pvlib_module.return_value = {"rated_power_w": 430.0, "pvlib_ready": ready}
        changes: list[dict[str, Any]] = []

        def change_entry(aeoz, key, index, entry, change, view):
            changes.append(change)
            return None

        monkeypatch.setattr(pv, "change_entry", change_entry)
        result = pv.set_peakpower_from_module(
            client,
            {
                "plane": "0",
                "shown": '[{"name":"West","modules_per_string":12,"strings_per_inverter":2}]',
                "module": "Example_Solar_ES_430W",
                "modules": "20",
            },
            VisitorView(),
        )

        assert changes == [{"peakpower": 8.6}]
        assert "Set peakpower" in to_xml(result)

    def test_module_selection_rejects_an_incomplete_local_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MagicMock(spec=AeozClient)
        client.pvlib_module.return_value = {"rated_power_w": 430.0, "pvlib_ready": False}
        monkeypatch.setattr(pv, "change_entry", lambda *args: pytest.fail("must not update"))

        result = pv.select_pv_module(
            client,
            {
                "plane": "0",
                "shown": '[{"name":"West"}]',
                "module": "Example_Solar_ES_430W",
            },
            VisitorView(),
        )

        assert "cannot be selected for PVLib" in to_xml(result)

    def test_module_selection_saves_the_cec_identifier_on_the_selected_plane(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MagicMock(spec=AeozClient)
        client.pvlib_module.return_value = {
            "identifier": "Example_Solar_ES_430W",
            "rated_power_w": 430.0,
            "pvlib_ready": True,
        }
        changes: list[dict[str, Any]] = []

        def change_entry(aeoz, key, index, entry, change, view):
            changes.append(change)
            return None

        monkeypatch.setattr(pv, "change_entry", change_entry)
        result = pv.select_pv_module(
            client,
            {
                "plane": "1",
                "shown": '[{"name":"West"},{"name":"East"}]',
                "module": "Example_Solar_ES_430W",
            },
            VisitorView(),
        )

        assert changes == [{"module_model": "Example_Solar_ES_430W"}]
        assert "Set module model" in to_xml(result)


class TestPVModuleHelper:
    """The wizard exposes local module search, CRUD and contribution controls."""

    def test_module_search_uses_bounded_selectors_and_named_plane_paths(self) -> None:
        client = MagicMock(spec=AeozClient)
        client.pvlib_module_search.return_value = [
            {
                "identifier": "Example_Solar_ES_430W",
                "rated_power_w": 430.0,
                "pvlib_ready": True,
            },
            {
                "identifier": "Example_Solar_ES_420W",
                "rated_power_w": 420.0,
                "pvlib_ready": False,
            },
        ]

        result = BeautifulSoup(
            to_xml(
                pv.PVModuleSearchResults(
                    client,
                    {
                        "module_query": "Example Solar",
                        "shown": '[{"name":"West"},{"name":"East"}]',
                    },
                )
            ),
            "html.parser",
        )

        client.pvlib_module_search.assert_called_once_with("Example Solar", limit=20)
        assert len(result.select('select[name="module"]')) == 2
        assert len(result.select('select[name="plane"]')) == 2
        assert "pvforecast.planes.0 · West" in result.get_text()
        assert "pvforecast.planes.1 · East" in result.get_text()
        assert "Example_Solar_ES_430W · 430 W" in result.get_text()

    def test_module_search_truncates_long_results_to_the_rolling_limit(self) -> None:
        client = MagicMock(spec=AeozClient)
        client.pvlib_module_search.return_value = [
            {"identifier": f"Example_Solar_ES_{power}W", "rated_power_w": power}
            for power in range(300, 330)
        ]

        result = BeautifulSoup(
            to_xml(
                pv.PVModuleSearchResults(
                    client,
                    {"module_query": "Example Solar", "shown": '[{"name":"West"}]'},
                )
            ),
            "html.parser",
        )

        assert len(result.select('select[name="module"] option')) == 20

    def test_local_entry_edit_delete_and_contribution_controls(self, config_details) -> None:
        client = MagicMock(spec=AeozClient)
        client.local_pv_modules.return_value = [
            {
                "cec_identifier": "Example_Solar_ES_430W",
                "manufacturer": "Example Solar",
                "model": "ES-430W",
                "technology": "Mono-c-Si",
                "stc_w": 430.0,
                "source_description": "Manufacturer datasheet",
                "cec_parameters": None,
            }
        ]
        client.pvlib_module_search_options.return_value = {
            "width_m": [1.04, 1.05],
            "length_m": [1.72, 1.73],
            "cells_in_series": [144, 156],
        }
        details = config_details
        set_value(details, "pvforecast.provider", "PVForecastPVLib")
        set_value(details, PV_PLANES, [{"name": "West", "module_model": "Example_Solar_ES_430W"}])

        page = BeautifulSoup(
            to_xml(
                pv.PVModuleHelper(
                    client,
                    details,
                    {
                        "min_width_m": "1.04",
                        "max_length_m": "1.73",
                        "min_n_s": "144",
                    },
                )
            ),
            "html.parser",
        )

        assert page.select_one('textarea[name="module_json"]') is not None
        assert any("Copy AI Prompt" in button.get_text() for button in page.select("button"))
        remove = next(
            button for button in page.select("button") if button.get_text() == "Remove module"
        )
        assert "selected on: West" in remove["hx-confirm"]
        assert page.select_one('a[href*="issues/new?template=pv-module.yml"]') is not None
        assert page.select_one('select[name="technology"]') is not None
        assert page.select_one('input[name="min_power_w"]') is not None
        for field in ("width_m", "length_m", "n_s"):
            assert page.select_one(f'select[name="min_{field}"]') is not None
            assert page.select_one(f'select[name="max_{field}"]') is not None
        assert page.select_one('select[name="min_width_m"] option[value="1.04"]') is not None
        assert page.select_one('select[name="max_length_m"] option[value="1.73"]') is not None
        assert page.select_one('select[name="min_n_s"] option[value="144"]') is not None
        assert page.select_one('select[name="min_width_m"] option[selected][value="1.04"]')
        assert page.select_one('select[name="max_length_m"] option[selected][value="1.73"]')
        assert page.select_one('select[name="min_n_s"] option[selected][value="144"]')
        assert "Anzahl Zellen" in page.get_text()
        assert "Spannung (MPP)" in page.get_text()
        clear_form = next(
            form
            for form in page.select("form")
            if "clear_pv_module_search" in str(form.get("hx-vals", ""))
        )
        assert clear_form.get("hx-target") == "#wizard-pvmodule-results"


class TestPvPlaneOrientationLookup:
    """Free public roof data parsing for the wizard orientation editor."""

    def test_phone_declination_is_loaded_from_noaa_and_left_editable(self) -> None:
        aeoz = MagicMock(spec=AeozClient)
        aeoz.magnetic_declination.return_value = -2.34

        result = pv.lookup_magnetic_declination(aeoz, {"latitude": "48.0", "longitude": "10.8"})
        html = to_xml(result)

        aeoz.magnetic_declination.assert_called_once_with(48.0, 10.8)
        assert 'id="wizard-pv-declination"' in html
        assert 'value="-2.3"' in html
        assert "You can edit the value." in html

    def test_phone_declination_autoload_uses_site_coordinates(self, config_details) -> None:
        details = config_details
        set_value(details, "general.latitude", 48.0)
        set_value(details, "general.longitude", 10.8)
        set_value(details, PV_PLANES, [{"name": "West"}])

        page = BeautifulSoup(to_xml(pv.PlaneOrientationHelper(details, {})), "html.parser")

        request = page.select_one('[hx-vals*="lookup_magnetic_declination"]')
        assert request is not None
        assert request.get("hx-trigger") == "load"
        assert '"latitude": 48.0' in str(request.get("hx-vals"))
        assert '"longitude": 10.8' in str(request.get("hx-vals"))

        qr_button = page.select_one('[hx-vals*="start_phone_orientation"]')
        assert qr_button is not None
        assert qr_button.get("hx-target") == "#wizard-pv-phone-link"
        assert qr_button.get("hx-swap") == "outerHTML"

    @pytest.mark.parametrize("lookup_fails", [False, True])
    def test_bavaria_lookup_keeps_location_map_without_roof_candidates(
        self: TestPvPlaneOrientationLookup, lookup_fails: bool
    ) -> None:
        aeoz = MagicMock(spec=AeozClient)
        if lookup_fails:
            aeoz.roof_data.side_effect = AeozClientError("No nearby Bavaria LoD2 roof was found")
        else:
            aeoz.roof_data.return_value = []

        html = to_xml(
            pv.roof_lookup_results(
                aeoz,
                {"latitude": "48.0417578", "longitude": "10.8579764"},
                "Bavaria LoD2",
            )
        )

        page = BeautifulSoup(html, "html.parser")
        map_canvas = page.select_one("#wizard-pv-roof-map")
        assert map_canvas is not None
        assert map_canvas["data-latitude"] == "48.0417578"
        assert map_canvas["data-longitude"] == "10.8579764"
        assert map_canvas["data-layer-control-label"] == "Select map layer"
        assert map_canvas["data-aerial-available"] == "true"
        assert page.select_one("[data-pv-roof-results]") is not None
        expected_message = (
            "Roof lookup unavailable" if lookup_fails else "No tagged roof orientation"
        )
        assert expected_message in html

    def test_bavaria_lookup_reports_completed_candidate_count_and_color(
        self: TestPvPlaneOrientationLookup,
    ) -> None:
        aeoz = MagicMock(spec=AeozClient)
        aeoz.roof_data.return_value = [
            {
                "name": "Roof face 1",
                "azimuth": 180.0,
                "tilt": 35.0,
                "geometry": [],
                "model_type": "citygml",
            },
            {
                "name": "Roof face 2",
                "azimuth": 90.0,
                "tilt": 30.0,
                "geometry": [],
                "model_type": "citygml",
            },
        ]
        html = to_xml(
            pv.roof_lookup_results(
                aeoz,
                {"latitude": "48.0417578", "longitude": "10.8579764"},
                "Bavaria LoD2",
            )
        )

        page = BeautifulSoup(html, "html.parser")
        candidates = page.select("[data-pv-roof-candidate]")
        assert "Bavaria LoD2 lookup complete: 2 roof candidates found" in html
        assert 'id="wizard-pv-roof-map"' in html
        assert [candidate["data-roof-color"] for candidate in candidates] == [
            "#d946ef",
            "#0ea5e9",
        ]
        results = page.select_one("[data-pv-roof-results]")
        assert results is not None
        assert "lg:grid-cols-[minmax(13rem,0.8fr)_minmax(0,2fr)]" in str(results.get("class"))

    def test_roof_lookup_can_force_a_fresh_result(self: TestPvPlaneOrientationLookup) -> None:
        aeoz = MagicMock(spec=AeozClient)
        aeoz.roof_data.return_value = []

        pv.roof_lookup_results(
            aeoz,
            {"latitude": "48.0", "longitude": "11.0"},
            "Bavaria LoD2",
            force_update=True,
        )

        aeoz.roof_data.assert_called_once_with(48.0, 11.0, "bavaria", force_update=True)

    def test_bavaria_aerial_uses_published_orthophoto_bounds(
        self: TestPvPlaneOrientationLookup,
    ) -> None:
        assert is_bavaria_aerial_covered(48.0417578, 10.8579764)
        assert is_bavaria_aerial_covered(47.248466288051446, 8.945107890491915)
        assert not is_bavaria_aerial_covered(48.0, 8.9)
        assert not is_bavaria_aerial_covered(50.58, 13.9)

    def test_osm_uses_roof_direction_and_angle(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = MagicMock()
        response.json.return_value = {
            "elements": [
                {
                    "type": "way",
                    "id": 1,
                    "tags": {
                        "addr:housenumber": "1",
                        "addr:street": "Main Street",
                        "roof:direction": "135",
                        "roof:angle": "25",
                    },
                    "geometry": [
                        {"lat": 48.1, "lon": 11.5},
                        {"lat": 48.1, "lon": 11.5001},
                        {"lat": 48.1001, "lon": 11.5},
                        {"lat": 48.1, "lon": 11.5},
                    ],
                },
                {
                    "type": "way",
                    "id": 2,
                    "tags": {"roof:orientation": "along", "roof:angle": "10"},
                },
            ]
        }
        monkeypatch.setattr(pvplaneorientation.requests, "post", lambda *args, **kwargs: response)

        roofs = pvplaneorientation.search_osm_roofs(48.1, 11.5)

        assert [roof["name"] for roof in roofs] == ["1 Main Street", "way 2"]
        assert roofs[0]["azimuth"] == 135.0
        assert roofs[0]["tilt"] == 25.0
        assert roofs[0]["source"] == "OpenStreetMap"
        assert roofs[0]["geometry"][0][1][0] == pytest.approx(7.4, abs=0.1)
        assert roofs[0]["geometry"][0][2][1] == pytest.approx(11.1, abs=0.1)
        assert roofs[0]["model_type"] == "orientation-schematic"
        assert roofs[1]["geometry"] == []
        assert roofs[1]["model_type"] == "outline"
        response.raise_for_status.assert_called_once_with()

    def test_osm_lookup_caches_success_by_coordinates(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        response = MagicMock()
        response.json.return_value = {
            "elements": [
                {
                    "type": "way",
                    "id": 89123,
                    "tags": {"roof:direction": "90", "roof:angle": "30"},
                    "geometry": [
                        {"lat": 48.1234, "lon": 11.5678},
                        {"lat": 48.1234, "lon": 11.5679},
                        {"lat": 48.1235, "lon": 11.5678},
                    ],
                }
            ]
        }
        post = MagicMock(return_value=response)
        monkeypatch.setattr(pvplaneorientation.requests, "post", post)

        first = pvplaneorientation.search_osm_roofs(48.1234, 11.5678, force_update=True)
        cached = pvplaneorientation.search_osm_roofs(48.1234, 11.5678)
        other_location = pvplaneorientation.search_osm_roofs(48.1234, 11.5681)

        assert first == cached
        assert len(other_location) == 1
        assert post.call_count == 2

    def test_bavaria_roof_face_calculates_downhill_azimuth_and_tilt(
        self: TestPvPlaneOrientationLookup,
    ) -> None:
        surface = ET.fromstring(
            '<RoofSurface><posList srsDimension="3">0 0 0 0 1 0 1 1 1 0 0 0</posList></RoofSurface>'
        )

        face = pvplaneorientation._roof_face(surface)

        assert face is not None
        assert face[2:4] == (270.0, 45.0)
        assert face[4] == (
            (0.0, 0.0, 0.0),
            (0.0, 1.0, 0.0),
            (1.0, 1.0, 1.0),
            (0.0, 0.0, 0.0),
        )

    def test_bavaria_roof_face_skips_collinear_leading_vertices(
        self: TestPvPlaneOrientationLookup,
    ) -> None:
        surface = ET.fromstring(
            "<RoofSurface><posList srsDimension='3'>"
            "0 0 0 1 0 1 2 0 2 2 1 2 0 1 0"
            "</posList></RoofSurface>"
        )

        face = pvplaneorientation._roof_face(surface)

        assert face is not None
        assert face[3] == pytest.approx(45.0)

    def test_bavaria_roof_face_skips_malformed_pos_lists(
        self: TestPvPlaneOrientationLookup,
    ) -> None:
        surface = ET.fromstring(
            "<RoofSurface><posList srsDimension='3'>0 0 bad</posList></RoofSurface>"
        )

        assert pvplaneorientation._roof_face(surface) is None

    def test_bavaria_lookup_accepts_eastern_bavaria_longitudes(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pvplaneorientation, "_utm32", lambda lat, lon: (700_000, 5_301_000))
        urls: list[str] = []

        def get(url: str, **kwargs: Any) -> Any:
            urls.append(url)
            response = MagicMock()
            response.raw = BytesIO(b"<CityModel />")
            return response

        monkeypatch.setattr(pvplaneorientation.requests, "get", get)

        with pytest.raises(pvplaneorientation.RoofLookupError, match="No nearby"):
            pvplaneorientation.search_bavaria_roofs(48.5, 13.2)

        assert len(urls) == 2

    def test_bavaria_lookup_checks_adjacent_tile_near_tile_edge(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pvplaneorientation, "_utm32", lambda lat, lon: (700_001, 5_301_000))
        roof = (
            "<CityModel><cityObjectMember><Building><boundedBy><RoofSurface>"
            "<posList srsDimension='3'>"
            "699940 5300990 100 699960 5300990 100 699960 5301010 110 699940 5301010 110"
            "</posList></RoofSurface><RoofSurface><posList srsDimension='3'>"
            "699980 5300990 108 700000 5300990 108 700000 5301010 120 699980 5301010 120"
            "</posList></RoofSurface></boundedBy></Building></cityObjectMember></CityModel>"
        ).encode()
        urls: list[str] = []

        def get(url: str, **kwargs: Any) -> Any:
            urls.append(url)
            response = MagicMock()
            response.raw = BytesIO(roof if "/698_" in url else b"<CityModel />")
            return response

        monkeypatch.setattr(pvplaneorientation.requests, "get", get)

        roofs = pvplaneorientation.search_bavaria_roofs(48.5, 11.51, force_update=True)
        cached_roofs = pvplaneorientation.search_bavaria_roofs(48.5, 11.51)

        assert len(urls) == 2
        assert any("/698_" in url for url in urls)
        assert len(roofs) == 2 and roofs[0]["source"] == "Bavaria LoD2"
        assert cached_roofs == roofs
        first_face_minimum = min(point[2] for point in roofs[0]["geometry"])
        second_face_minimum = min(point[2] for point in roofs[1]["geometry"])
        assert first_face_minimum == 0
        assert second_face_minimum == 8

    def test_bavaria_lookup_keeps_current_tile_when_neighbor_is_missing(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pvplaneorientation, "_utm32", lambda lat, lon: (700_001, 5_301_000))
        roof = (
            "<CityModel><cityObjectMember><Building><boundedBy><RoofSurface>"
            "<posList srsDimension='3'>"
            "699990 5300990 10 700010 5300990 10 700010 5301010 20 699990 5301010 20"
            "</posList></RoofSurface></boundedBy></Building></cityObjectMember></CityModel>"
        ).encode()
        urls: list[str] = []

        def get(url: str, **kwargs: Any) -> Any:
            urls.append(url)
            response = MagicMock()
            if "/698_" in url:
                response.raise_for_status.side_effect = requests.HTTPError("tile not found")
            else:
                response.raw = BytesIO(roof)
            return response

        monkeypatch.setattr(pvplaneorientation.requests, "get", get)

        roofs = pvplaneorientation.search_bavaria_roofs(48.5, 11.52)

        assert len(urls) == 2
        assert roofs and roofs[0]["source"] == "Bavaria LoD2"

    def test_bavaria_lookup_decodes_gzip_tiles(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pvplaneorientation, "_utm32", lambda lat, lon: (701_000, 5_301_000))
        roof = (
            "<CityModel><cityObjectMember><Building><boundedBy><RoofSurface>"
            "<posList srsDimension='3'>"
            "700990 5300990 10 701010 5300990 10 701010 5301010 20 700990 5301010 20"
            "</posList></RoofSurface></boundedBy></Building></cityObjectMember></CityModel>"
        ).encode()
        response = MagicMock()
        response.raw = HTTPResponse(
            body=BytesIO(gzip.compress(roof)),
            headers={"Content-Encoding": "gzip"},
            preload_content=False,
        )
        monkeypatch.setattr(pvplaneorientation.requests, "get", lambda *args, **kwargs: response)

        roofs = pvplaneorientation.search_bavaria_roofs(48.5, 11.53)

        assert roofs and roofs[0]["source"] == "Bavaria LoD2"

    def test_roof_lookup_limits_concurrent_external_requests(
        self: TestPvPlaneOrientationLookup, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert pvplaneorientation._ROOF_LOOKUP_SLOTS.acquire(blocking=False)
        assert pvplaneorientation._ROOF_LOOKUP_SLOTS.acquire(blocking=False)
        post = MagicMock()
        monkeypatch.setattr(pvplaneorientation.requests, "post", post)
        try:
            with pytest.raises(pvplaneorientation.RoofLookupError, match="already running"):
                pvplaneorientation.search_osm_roofs(48.1111, 11.5111, force_update=True)
        finally:
            pvplaneorientation._ROOF_LOOKUP_SLOTS.release()
            pvplaneorientation._ROOF_LOOKUP_SLOTS.release()
        post.assert_not_called()
