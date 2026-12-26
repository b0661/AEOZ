"""Tests for the Plan page settings in the AEOZdash configuration (ADR 0022)."""

import re
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.aeozdashconfig import AEOZDASH_CONFIG, config_file
from aeoz.applications.aeozdash.aeozdashsettings import (
    AEOZdashPlanSettings,
    AEOZdashSettings,
)
from aeoz.applications.aeozdash.pages import plan
from aeoz.config.config import SettingsEOS
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.emsrunlog import NO_RUN_LOG_TITLE
from aeoz.core.pydantic import BaseModel, PydanticDateTimeDataFrame, ValidationError
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.utils.datetimeutil import to_datetime

SERVER = "http://127.0.0.1:8603"


class TestAEOZdashPlanSettings:
    def test_defaults(self):
        settings = AEOZdashPlanSettings()
        assert settings.visible == {}
        assert settings.color == {}
        assert settings.device_alias == {}
        assert settings.plan_table_open is False
        assert settings.energy_kwh is True
        assert settings.factor_percent is True
        assert settings.price_minor_unit is True
        assert AEOZdashSettings().plan.model_dump() == settings.model_dump()

    def test_valid_values(self):
        settings = AEOZdashPlanSettings(
            color={"battery1_soc_factor": "#DAA520"},
            style={"pvforecast_ac_energy_wh": "bar"},
            width={"loadforecast_energy_wh": 5},
            line_dash={"mode_SELF_CONSUMPTION": "dotted"},
            alias={"mode_SELF_CONSUMPTION": "  Self consumption "},
        )
        assert settings.alias["mode_SELF_CONSUMPTION"] == "Self consumption"

    @pytest.mark.parametrize(
        "field, value",
        [
            ("color", {"col": "red"}),
            ("color", {"col": "#12345"}),
            ("style", {"col": "area"}),
            ("width", {"col": 0}),
            ("width", {"col": 6}),
            ("line_dash", {"col": "dashdot"}),
            ("alias", {"col": ""}),
            ("alias", {"col": "x" * 33}),
            ("device_alias", {"battery1": "   "}),
        ],
    )
    def test_invalid_values(self, field, value):
        with pytest.raises(ValidationError):
            AEOZdashPlanSettings(**{field: value})

    def test_unknown_setting_is_refused(self):
        with pytest.raises(ValidationError):
            AEOZdashPlanSettings.model_validate({"colour": {}})


class TestAEOZConfigurationHasNoAEOZdashSettings:
    def test_no_aeozdash_section(self, config_eos):
        """The AEOZ application holds no settings of AEOZdash (ADR 0022)."""
        assert "aeozdash" not in config_eos.applications.model_dump()


@pytest.fixture
def plan_settings_stored() -> AEOZdashPlanSettings:
    """Plan page settings stored in the AEOZdash configuration."""
    AEOZDASH_CONFIG.set_value(
        "plan",
        {
            "color": {"battery1_soc_factor": "#00FF00"},
            "alias": {"mode_IDLE": "Idle"},
            "device_alias": {"battery1": "House battery"},
            "price_minor_unit": False,
        },
    )
    return plan.plan_settings()


class TestPlanSettings:
    def test_defaults_without_a_file(self):
        settings = plan.plan_settings()
        assert settings.model_dump() == AEOZdashPlanSettings().model_dump()
        assert plan.plan_option("price_minor_unit", settings) is True

    def test_settings_from_the_aeozdash_configuration(self, plan_settings_stored):
        settings = plan_settings_stored
        assert plan.solution_column_color("battery1_soc_factor", settings) == "#00FF00"
        assert plan.plan_mode_label("IDLE", settings) == "Idle"
        assert plan.device_alias("battery1", settings) == "House battery"
        assert plan.device_alias("ev11", settings) == "ev11"
        assert (
            plan.column_label("battery1_soc_factor", ["battery1"], settings)
            == "House battery soc_factor"
        )
        assert plan.plan_option("price_minor_unit", settings) is False
        assert plan.plan_option("energy_kwh", settings) is True

    def test_put_stores_and_returns_the_changed_settings(self, plan_settings_stored):
        changed = plan.plan_settings_put("price_minor_unit", True)

        assert changed is not None
        assert plan.plan_option("price_minor_unit", changed) is True
        assert plan.plan_option("price_minor_unit", plan.plan_settings()) is True
        assert '"price_minor_unit"' not in config_file().read_text()  # back to the default
        assert changed.device_alias == {"battery1": "House battery"}

    def test_put_failure_changes_nothing(self, plan_settings_stored):
        with patch(
            "aeoz.applications.aeozdash.aeozdashconfig.write_atomic", side_effect=OSError("full")
        ):
            assert plan.plan_settings_put("price_minor_unit", True) is None
        assert plan.plan_option("price_minor_unit", plan.plan_settings()) is False

    def test_put_of_an_invalid_value_changes_nothing(self, plan_settings_stored):
        assert plan.plan_settings_put("color", {"load": "red"}) is None
        assert plan.plan_settings().color == {"battery1_soc_factor": "#00FF00"}

    @pytest.mark.parametrize(
        "data, key, value",
        [
            (
                {"action": "color", "renderer": "load", "color": "#abcdef"},
                "color",
                {"battery1_soc_factor": "#00FF00", "load": "#ABCDEF"},
            ),
            ({"action": "reset", "renderer": "battery1_soc_factor"}, "color", {}),
            (
                {"action": "visible", "renderer": "load", "load-visible": "true"},
                "visible",
                {"load": True},
            ),
            ({"action": "visible", "renderer": "load"}, "visible", {"load": False}),
            ({"action": "style", "renderer": "load", "style": "bar"}, "style", {"load": "bar"}),
            ({"action": "width", "renderer": "load", "width": "3"}, "width", {"load": 3}),
            (
                {"action": "dash", "renderer": "load", "dash": "dotted"},
                "line_dash",
                {"load": "dotted"},
            ),
            (
                {"action": "alias", "renderer": "load", "alias": "  House   load\x00 "},
                "alias",
                {"mode_IDLE": "Idle", "load": "House load"},
            ),
            ({"action": "alias", "renderer": "mode_IDLE", "alias": ""}, "alias", {}),
        ],
    )
    def test_solution_settings_action(self, plan_settings_stored, data, key, value):
        with patch.object(plan, "plan_settings_put") as put:
            plan.solution_settings_action(data, plan_settings_stored)
        put.assert_called_once_with(key, value)

    @pytest.mark.parametrize(
        "data",
        [
            {"action": "color", "renderer": "load", "color": "red"},
            {"action": "style", "renderer": "load", "style": "area"},
            {"action": "width", "renderer": "load", "width": "9"},
            {"action": "dash", "renderer": "load", "dash": "dashdot"},
            {"action": "color", "color": "#ABCDEF"},
            {"action": "nonsense", "renderer": "load"},
        ],
    )
    def test_solution_settings_action_invalid(self, plan_settings_stored, data):
        with patch.object(plan, "plan_settings_put") as put:
            plan.solution_settings_action(data, plan_settings_stored)
        put.assert_not_called()

    def test_plan_page_option_is_stored_and_shown_at_once(self):
        """A gear menu option of the Plan page is stored in the AEOZdash configuration."""
        transport, _, _ = _plan_transport(_health(GENERATED_AT))
        aeoz = AeozClient("127.0.0.1", 8603, transport)

        to_xml(
            plan.Plan(
                aeoz,
                {
                    "category": "plan_option",
                    "action": "set",
                    "option": "plan_table_open",
                    "plan_table_open": "true",
                },
            )
        )

        assert plan.plan_settings().plan_table_open is True
        assert all(call.args[0] == "GET" for call in transport.request.call_args_list)


class TestCurrencyMinorUnit:
    @pytest.mark.parametrize(
        "currency, expected",
        [
            ("EUR", ("ct", 100)),
            ("CHF", ("Rp.", 100)),
            ("SEK", ("1/100 SEK", 100)),
            ("KWD", ("1/1000 KWD", 1000)),
            ("JPY", None),
            (None, None),
        ],
    )
    def test_currency_minor_unit(self, currency, expected):
        assert plan.currency_minor_unit(currency) == expected

    def test_config_currency(self):
        config = SettingsEOS.model_validate({"general": {"timezone_override": "Europe/Zurich"}})
        assert plan.config_currency(config) == "CHF"


# The times are from the future on purpose. Without the check for a missing last run time, the
# page compares with the current time. A plan from the past then fetches again without the check.
GENERATED_AT = "2100-01-01T00:00:00Z"
SOLUTION_TIMES = (GENERATED_AT, "2100-01-01T01:00:00Z", "2100-01-01T02:00:00Z")


# The health answer of the AEOZ application as far as the Plan page reads it.
HealthAnswer = dict[str, dict[str, Optional[str]]]


def _health(last_run_datetime: Optional[str]) -> HealthAnswer:
    """Health answer of EOS that names the given time of the last energy management run."""
    return {"energy-management": {"last_run_datetime": last_run_datetime}}


def _get_response(model: BaseModel) -> MagicMock:
    """Response of the AEOZ application to a GET request with the JSON of the given model."""
    response = MagicMock(status_code=200)
    response.json.return_value = model.model_dump(mode="json")
    return response


def _three_row_frame(columns: dict[str, list[float]]) -> PydanticDateTimeDataFrame:
    """Data frame with one row per solution time and one column per entry."""
    return PydanticDateTimeDataFrame(
        data={
            time: {column: values[index] for column, values in columns.items()}
            for index, time in enumerate(SOLUTION_TIMES)
        },
        dtypes={column: "float64" for column in columns},
    )


def _three_row_solution() -> OptimizationSolution:
    """Optimization solution with three rows of a PV forecast and a grid consumption."""
    return OptimizationSolution(
        id="solution-test",
        generated_at=to_datetime(GENERATED_AT),
        total_losses_energy_wh=1.0,
        total_revenues_amt=0.75,
        total_costs_amt=1.05,
        fitness_score={0.3},
        prediction=_three_row_frame({"pvforecast_ac_energy_wh": [10.0, 20.0, 30.0]}),
        solution=_three_row_frame({"grid_consumption_energy_wh": [100.0, 200.0, 300.0]}),
    )


def _plan_without_instructions() -> EnergyManagementPlan:
    """Energy management plan without instructions, generated with the solution."""
    return EnergyManagementPlan(
        id="plan-test", generated_at=to_datetime(GENERATED_AT), instructions=[]
    )


class TestPlanLastRun:
    """The Plan page with the last run time that the health answer of the AEOZ application names."""

    @pytest.mark.parametrize(
        "last_run, expected",
        [
            pytest.param(None, "unknown", id="no-run"),
            pytest.param("2100-01-01T01:00:00Z", "2100-01-01T01:00:00Z", id="run"),
        ],
    )
    def test_chart_title(self, last_run: Optional[str], expected: str) -> None:
        """The title of the solution chart names the last run, or `unknown`."""
        xml = to_xml(
            plan.SolutionCard(
                _three_row_solution(),
                SettingsEOS(),
                None,
                view=plan.PlanView(),
                plan=None,
                last_run_datetime=last_run,
            )
        )
        title = re.search(r'Optimization Solution - last run: ([^"<]*)', xml)
        assert title is not None
        assert title.group(1) == expected

    @pytest.mark.parametrize(
        "first, second, fetches",
        [
            pytest.param(None, None, True, id="no-run"),
            pytest.param(GENERATED_AT, GENERATED_AT, False, id="same-run"),
            pytest.param(GENERATED_AT, "2100-01-01T01:00:00Z", True, id="later-run"),
        ],
    )
    def test_reads_the_plan_again_for_a_new_run(
        self, first: Optional[str], second: Optional[str], fetches: bool
    ) -> None:
        """Without the footer polled before, the page reads the plan; again only for a new run."""
        transport, responses, preparation_log = _plan_transport(_health(first), _health(second))
        aeoz = AeozClient("127.0.0.1", 8603, transport)

        def fetched() -> list[str]:
            urls = [
                call.args[1]
                for call in transport.request.call_args_list
                if call.args[1] != preparation_log
            ]
            transport.request.reset_mock()
            return urls

        html = to_xml(plan.Plan(aeoz, None))
        assert "Optimization Solution" in html
        assert fetched() == list(responses)
        to_xml(plan.Plan(aeoz, None))
        assert fetched() == (list(responses) if fetches else [f"{SERVER}/v1/health"])

    def test_open_sections_belong_to_the_request(self) -> None:
        """An element is open only while the request says so; nothing is kept for others."""
        transport, _, _ = _plan_transport(_health(GENERATED_AT), _health(GENERATED_AT))
        aeoz = AeozClient("127.0.0.1", 8603, transport)
        opened = to_xml(plan.Plan(aeoz, {"open": plan.SOLUTION_TOTALS_ID}))
        # A page load sends no open state; the earlier request must not leak into it.
        closed = to_xml(plan.Plan(aeoz, None))
        assert _is_open(opened, plan.SOLUTION_TOTALS_ID)
        assert not _is_open(closed, plan.SOLUTION_TOTALS_ID)


def _is_open(html: str, element_id: str) -> bool:
    """Whether the element with the id is an open ``details`` element."""
    tag = re.search(rf'<details[^>]*id="{element_id}"[^>]*>', html)
    assert tag is not None, element_id
    return re.search(r"\sopen(\s|=|>)", tag.group(0)) is not None


def _plan_transport(*health: HealthAnswer) -> tuple[MagicMock, dict[str, MagicMock], str]:
    """Transport for the Plan page: the health answers in turn, no preparation log.

    Returns:
        The transport, the answers of the snapshot by URL, and the URL of the preparation log.
    """
    health_answer = MagicMock(status_code=200)
    health_answer.json.side_effect = list(health)
    responses = {
        f"{SERVER}/v1/health": health_answer,
        f"{SERVER}/v1/config": _get_response(SettingsEOS()),
        f"{SERVER}/v1/energy-management/optimization/solution": _get_response(
            _three_row_solution()
        ),
        f"{SERVER}/v1/energy-management/plan": _get_response(_plan_without_instructions()),
    }
    # The page always reads the run log of the latest optimization; it is not part of the plan.
    preparation_log = f"{SERVER}/v1/energy-management/run-log"
    no_log = MagicMock(status_code=404)
    no_log.json.return_value = {"title": NO_RUN_LOG_TITLE}
    transport = MagicMock()
    transport.request.side_effect = lambda method, url, **_: (
        no_log if url == preparation_log else responses[url]
    )
    return transport, responses, preparation_log
