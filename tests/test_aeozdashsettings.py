"""Tests for the AEOZdash settings in the EOS configuration (applications/aeozdash/plan)."""

import re
from collections.abc import Iterator
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest
from fasthtml.common import to_xml

import aeoz.applications.aeozdash.eosstatus as eosstatus
from aeoz.applications.aeozdash import plan
from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.aeozdashsettings import (
    AEOZdashCommonSettings,
    AEOZdashPlanSettings,
)
from aeoz.applications.applicationsettings import ApplicationsCommonSettings
from aeoz.config.config import SettingsEOS
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.pydantic import BaseModel, PydanticDateTimeDataFrame, ValidationError
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.optimization.preparationlog import NO_PREPARATION_LOG_TITLE
from aeoz.utils.datetimeutil import to_datetime

SERVER = "http://127.0.0.1:8603"
AEOZ = AeozClient("127.0.0.1", 8603, MagicMock())


class TestEOSdashPlanSettings:
    def test_defaults(self):
        settings = AEOZdashPlanSettings()
        assert settings.visible == {}
        assert settings.color == {}
        assert settings.device_alias == {}
        assert settings.plan_table_open is False
        assert settings.energy_kwh is True
        assert settings.factor_percent is True
        assert settings.price_minor_unit is True
        assert AEOZdashCommonSettings().plan.model_dump() == settings.model_dump()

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


class TestAEOZdashConfig:
    def test_config_has_aeozdash_section(self, config_eos):
        assert config_eos.applications.aeozdash.plan.model_dump() == AEOZdashPlanSettings().model_dump()

    def test_set_nested_value(self, config_eos):
        config_eos.set_nested_value("applications/aeozdash/plan/color", {"battery1_soc_factor": "#FF0000"})
        config_eos.set_nested_value("applications/aeozdash/plan/price_minor_unit", False)
        assert config_eos.applications.aeozdash.plan.color == {"battery1_soc_factor": "#FF0000"}
        assert config_eos.applications.aeozdash.plan.price_minor_unit is False
        with pytest.raises(ValueError):
            config_eos.set_nested_value("applications/aeozdash/plan/color", {"battery1_soc_factor": "red"})

    def test_merge_settings_from_dict(self, config_eos):
        config_eos.merge_settings_from_dict(
            {"applications": {"aeozdash": {"plan": {"device_alias": {"battery1": "House battery"}}}}}
        )
        assert config_eos.applications.aeozdash.plan.device_alias == {"battery1": "House battery"}
        # Other plan settings keep their defaults
        assert config_eos.applications.aeozdash.plan.energy_kwh is True


@pytest.fixture
def eosdash_config():
    """AEOZdash copy of the EOS configuration, restored after the test."""
    saved = eosstatus.eos_config
    eosstatus.eos_config = SettingsEOS(
        applications=ApplicationsCommonSettings(
            aeozdash=AEOZdashCommonSettings(
                plan=AEOZdashPlanSettings(
                    color={"battery1_soc_factor": "#00FF00"},
                    alias={"mode_IDLE": "Idle"},
                    device_alias={"battery1": "House battery"},
                    price_minor_unit=False,
                )
            )
        )
    )
    yield eosstatus.eos_config
    eosstatus.eos_config = saved


def put_response(config: SettingsEOS) -> MagicMock:
    """Response of EOS to a configuration update."""
    response = MagicMock(status_code=200)
    response.json.return_value = config.model_dump(mode="json")
    return response


class TestPlanSettings:
    def test_defaults_without_config(self):
        saved = eosstatus.eos_config
        eosstatus.eos_config = None
        try:
            assert plan.plan_settings().model_dump() == AEOZdashPlanSettings().model_dump()
            assert plan.plan_option("price_minor_unit") is True
        finally:
            eosstatus.eos_config = saved

    def test_settings_from_config(self, eosdash_config):
        assert plan.solution_column_color("battery1_soc_factor") == "#00FF00"
        assert plan.plan_mode_label("IDLE") == "Idle"
        assert plan.device_alias("battery1") == "House battery"
        assert plan.device_alias("ev11") == "ev11"
        assert plan.column_label("battery1_soc_factor", ["battery1"]) == "House battery soc_factor"
        assert plan.plan_option("price_minor_unit") is False
        assert plan.plan_option("energy_kwh") is True

    def test_put_replaces_config(self, eosdash_config):
        updated = eosdash_config.model_copy(deep=True)
        updated.applications.aeozdash.plan.price_minor_unit = True
        transport = MagicMock()
        transport.request.return_value = put_response(updated)
        plan.plan_settings_put(AeozClient("127.0.0.1", 8603, transport), "price_minor_unit", True)
        transport.request.assert_called_once_with(
            "PUT",
            f"{SERVER}/v1/config/applications/aeozdash/plan/price_minor_unit",
            timeout=10,
            json=True,
        )
        assert plan.plan_option("price_minor_unit") is True

    def test_put_failure_keeps_config(self, eosdash_config):
        transport = MagicMock()
        transport.request.side_effect = OSError("no connection")
        plan.plan_settings_put(AeozClient("127.0.0.1", 8603, transport), "price_minor_unit", True)
        assert plan.plan_option("price_minor_unit") is False

    @pytest.mark.parametrize(
        "data, key, value",
        [
            (
                {"action": "color", "renderer": "load", "color": "#abcdef"},
                "color",
                {"battery1_soc_factor": "#00FF00", "load": "#ABCDEF"},
            ),
            ({"action": "reset", "renderer": "battery1_soc_factor"}, "color", {}),
            ({"action": "visible", "renderer": "load", "load-visible": "true"}, "visible", {"load": True}),
            ({"action": "visible", "renderer": "load"}, "visible", {"load": False}),
            ({"action": "style", "renderer": "load", "style": "bar"}, "style", {"load": "bar"}),
            ({"action": "width", "renderer": "load", "width": "3"}, "width", {"load": 3}),
            ({"action": "dash", "renderer": "load", "dash": "dotted"}, "line_dash", {"load": "dotted"}),
            (
                {"action": "alias", "renderer": "load", "alias": "  House   load\x00 "},
                "alias",
                {"mode_IDLE": "Idle", "load": "House load"},
            ),
            ({"action": "alias", "renderer": "mode_IDLE", "alias": ""}, "alias", {}),
        ],
    )
    def test_solution_settings_action(self, eosdash_config, data, key, value):
        with patch.object(plan, "plan_settings_put") as put:
            plan.solution_settings_action(AEOZ, data)
        put.assert_called_once_with(AEOZ, key, value)

    @pytest.mark.parametrize(
        "data",
        [
            {"action": "color", "renderer": "load", "color": "red"},
            {"action": "style", "renderer": "load", "style": "area"},
            {"action": "width", "renderer": "load", "width": "9"},
            {"action": "dash", "renderer": "load", "dash": "dashdot"},
            {"action": "color", "color": "#ABCDEF"},
        ],
    )
    def test_solution_settings_action_invalid(self, eosdash_config, data):
        with patch.object(plan, "plan_settings_put") as put:
            plan.solution_settings_action(AEOZ, data)
        put.assert_not_called()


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

    @pytest.fixture
    def plan_cache(self) -> Iterator[None]:
        """Cached configuration, solution and plan of the Plan page, without a health answer."""
        saved = (
            eosstatus.eos_config,
            eosstatus.eos_solution,
            eosstatus.eos_plan,
            eosstatus.eos_health,
        )
        eosstatus.eos_config = SettingsEOS()
        eosstatus.eos_solution = _three_row_solution()
        eosstatus.eos_plan = _plan_without_instructions()
        eosstatus.eos_health = None
        yield
        (
            eosstatus.eos_config,
            eosstatus.eos_solution,
            eosstatus.eos_plan,
            eosstatus.eos_health,
        ) = saved

    @pytest.mark.parametrize(
        "health, expected",
        [
            pytest.param(None, "unknown", id="no-health-answer"),
            pytest.param(_health(None), "unknown", id="no-run"),
            pytest.param(_health("2100-01-01T01:00:00Z"), "2100-01-01T01:00:00Z", id="run"),
        ],
    )
    def test_chart_title(
        self, plan_cache: None, health: Optional[HealthAnswer], expected: str
    ) -> None:
        """The title of the solution chart names the last run, or `unknown`."""
        eosstatus.eos_health = health
        xml = to_xml(plan.SolutionCard(_three_row_solution(), SettingsEOS(), None))
        title = re.search(r'Optimization Solution - last run: ([^"<]*)', xml)
        assert title is not None
        assert title.group(1) == expected

    @pytest.mark.parametrize(
        "health, fetches",
        [
            pytest.param(None, True, id="no-health-answer"),
            pytest.param(_health(None), True, id="no-run"),
            pytest.param(_health("2099-12-31T23:00:00Z"), False, id="run-before-plan"),
            pytest.param(_health(GENERATED_AT), False, id="run-with-plan"),
            pytest.param(_health("2100-01-01T01:00:00Z"), True, id="run-after-plan"),
        ],
    )
    def test_fetches_again(
        self, plan_cache: None, health: Optional[HealthAnswer], fetches: bool
    ) -> None:
        """The page asks the AEOZ application again without a health answer, without a run, or for a later run."""
        eosstatus.eos_health = health
        responses = {
            f"{SERVER}/v1/config": _get_response(SettingsEOS()),
            f"{SERVER}/v1/energy-management/optimization/solution": _get_response(
                _three_row_solution()
            ),
            f"{SERVER}/v1/energy-management/plan": _get_response(_plan_without_instructions()),
        }
        # The page always reads the parameter preparation log; it is not part of the plan.
        preparation_log = f"{SERVER}/v1/energy-management/optimization/preparation-log"
        no_log = MagicMock(status_code=404)
        no_log.json.return_value = {"title": NO_PREPARATION_LOG_TITLE}
        transport = MagicMock()
        transport.request.side_effect = lambda method, url, **_: (
            no_log if url == preparation_log else responses[url]
        )
        to_xml(plan.Plan(AeozClient("127.0.0.1", 8603, transport), None))
        fetched = [
            call.args[1]
            for call in transport.request.call_args_list
            if call.args[1] != preparation_log
        ]
        assert fetched == (list(responses) if fetches else [])
