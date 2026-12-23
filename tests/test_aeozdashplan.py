"""Tests of the AEOZdash plan page controls."""

import json
import re
from typing import Any, Optional
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
from bokeh.models import CustomJSTickFormatter, DatetimeTickFormatter
from bs4 import BeautifulSoup
from fastapi.encoders import jsonable_encoder
from fasthtml.common import to_xml

from aeoz.applications.aeozdash import plan
from aeoz.applications.aeozdash.aeozclient import AeozClient
from aeoz.applications.aeozdash.aeozdashconfig import AEOZDASH_CONFIG
from aeoz.applications.aeozdash.plan import AliasMenu, PlanView, column_axis
from aeoz.config.config import SettingsEOS
from aeoz.core.emplan import EnergyManagementPlan, FRBCInstruction
from aeoz.core.emsrunlog import NO_RUN_LOG_TITLE, RunIssue, RunLog
from aeoz.core.pydantic import PydanticDateTimeDataFrame
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.utils.datetimeutil import DateTime, to_datetime


class TestAliasMenu:
    def test_remove_sends_an_empty_alias(self):
        """Remove posts the alias form with an empty alias, which removes the alias.

        htmx 4 has no ``hx-params``: the button's values replace the alias typed into the form.
        """
        vals = {"category": "device_alias", "action": "alias", "device": "battery1"}
        menu = BeautifulSoup(
            to_xml(AliasMenu("battery1-alias-menu", "battery1", "Home battery", vals, view=PlanView())),
            "html.parser",
        )
        remove = menu.find("button", string="Remove")
        assert remove is not None
        assert not remove.has_attr("hx-params")
        assert '"alias": ""' in remove["hx-vals"]
        assert '"action": "alias"' in remove["hx-vals"]
        assert remove.find_parent("form") is not None


def _preparation_log(*issues: RunIssue) -> RunLog:
    return RunLog(
        algorithm="GENETIC",
        start_datetime=to_datetime("2026-12-09T10:00:00Z"),
        issues=list(issues),
    )


def _issue(severity: str, component: str, **kwargs: str) -> RunIssue:
    return RunIssue.model_validate(
        {
            "timestamp": to_datetime("2026-12-09T10:00:01Z"),
            "severity": severity,
            "component": component,
            "message": kwargs.pop("message", "A problem."),
            **kwargs,
        }
    )


class TestPreparationLogCard:
    """The Plan tab shows the problems of the parameter preparation."""

    def test_lists_errors_and_warnings_with_their_consequence(self) -> None:
        log = _preparation_log(
            _issue(
                "ERROR",
                "optimization.genetic",
                parameter="horizon_hours",
                message="optimization.genetic.horizon_hours 0 is not positive.",
                consequence="Using 24.",
            ),
            _issue("WARNING", "devices.batteries.battery1", consequence="Counting from SoC."),
        )
        html = to_xml(plan.PreparationLogCard(log, None, open=True, timezone="UTC"))
        assert "Parameter Preparation Log (1 error, 1 warning)" in html
        assert html.index("ERROR") < html.index("WARNING")
        for text in (
            "optimization.genetic",
            "horizon_hours",
            "is not positive.",
            "Using 24.",
            "devices.batteries.battery1",
            "Counting from SoC.",
        ):
            assert text in html
        # Errors and warnings differ in icon, not only in color.
        assert "circle-x" in html and "triangle-alert" in html
        # Errors take the color of the AEOZdash theme.
        assert "text-destructive" in html
        assert f'id="{plan.PREPARATION_LOG_ID}"' in html and "open" in html

    def test_empty_log_says_there_were_no_problems(self) -> None:
        html = to_xml(plan.PreparationLogCard(_preparation_log(), None, open=False, timezone="UTC"))
        assert "(0 errors, 0 warnings)" in html
        assert "met no problems" in html
        assert "<table" not in html

    def test_run_start_in_the_location_zone(self) -> None:
        html = to_xml(
            plan.PreparationLogCard(
                _preparation_log(), None, open=False, timezone="Europe/Berlin"
            )
        )
        assert "11:00:00" in html  # 10:00 UTC

    def test_before_the_first_run_and_on_errors(self) -> None:
        assert "stopped before its preparation" in to_xml(
            plan.PreparationLogCard(None, None, open=False, timezone="UTC")
        )
        assert "server down" in to_xml(
            plan.PreparationLogCard(None, "server down", open=False, timezone="UTC")
        )

    def test_a_full_log_says_how_many_problems_are_not_listed(self) -> None:
        log = _preparation_log(_issue("ERROR", "prediction"))
        log.omitted = 3
        html = to_xml(plan.PreparationLogCard(log, None, open=False, timezone="UTC"))
        assert "3 further problems were not listed" in html

    @pytest.mark.parametrize(
        "status, body, expected_log, expected_error",
        [
            (404, {"title": NO_RUN_LOG_TITLE}, False, False),
            # A server without the endpoint, e.g. the parent project's EOS server, is an error, not "no log".
            (404, {"detail": "Not Found"}, False, True),
            (500, {"title": "Internal"}, False, True),
            (200, None, True, False),
        ],
    )
    def test_fetch_preparation_log(
        self,
        status: int,
        body: Optional[dict[str, Any]],
        expected_log: bool,
        expected_error: bool,
    ) -> None:
        response = MagicMock(status_code=status)
        response.json.return_value = (
            _preparation_log().model_dump(mode="json") if body is None else body
        )
        transport = MagicMock()
        transport.request.return_value = response
        log, error = plan.fetch_preparation_log(AeozClient("localhost", 8603, transport))
        assert transport.request.call_args.args[1].endswith(
            "/v1/energy-management/run-log"
        )
        assert transport.request.call_args.kwargs["params"] == {"mode": "OPTIMIZATION"}
        assert (log is not None, error is not None) == (expected_log, expected_error)


BERLIN = "Europe/Berlin"


def make_solution(
    start: DateTime, columns: dict[str, list[Any]], **prediction: list[Any]
) -> OptimizationSolution:
    """Solution with hourly values, as AEOZdash receives it from the AEOZ application."""
    count = len(next(iter(columns.values())))
    times = [start.add(hours=hour) for hour in range(count)]

    def frame(data: dict[str, list[Any]]) -> PydanticDateTimeDataFrame:
        index = pd.DatetimeIndex(times)
        series = {
            key: pd.Series(values, index=index, dtype=object if None in values else None)
            for key, values in data.items()
        }
        return PydanticDateTimeDataFrame.from_dataframe(pd.DataFrame(series))

    solution = OptimizationSolution(
        id="solution",
        generated_at=start,
        total_losses_energy_wh=0.0,
        total_revenues_amt=0.0,
        total_costs_amt=0.0,
        fitness_score={0.0},
        prediction=frame({"pv_energy_wh": [0.0] * count, **prediction}),
        solution=frame(columns),
    )
    return OptimizationSolution(**json.loads(json.dumps(jsonable_encoder(solution))))


def make_plan(*steps: tuple[DateTime, str]) -> EnergyManagementPlan:
    """Plan with the operation modes of a battery."""
    return EnergyManagementPlan(
        id="plan",
        generated_at=steps[0][0],
        instructions=[
            FRBCInstruction(
                id=f"battery1@{number}",
                execution_time=time,
                actuator_id="battery1",
                operation_mode_id=mode,
                operation_mode_factor=1.0,
            )
            for number, (time, mode) in enumerate(steps)
        ],
    )


@pytest.fixture
def plots(monkeypatch: pytest.MonkeyPatch, config: SettingsEOS) -> list[Any]:
    """The plots of the rendered cards."""
    rendered: list[Any] = []

    def render(plot: Any) -> str:
        rendered.append(plot)
        return ""

    monkeypatch.setattr(plan, "Bokeh", render)
    return rendered


@pytest.fixture
def view() -> PlanView:
    """Plan page settings of the AEOZdash configuration that show the grid energy, nothing open."""
    AEOZDASH_CONFIG.set_value("plan/visible", {"grid_energy_wh": True})
    return PlanView(settings=plan.plan_settings())


@pytest.fixture
def config() -> SettingsEOS:
    return SettingsEOS.model_validate(
        {
            "general": {"latitude": 52.5, "longitude": 13.4},
        }
    )


class TestPlanChartCard:
    @staticmethod
    def bars(plot: Any) -> list[tuple[str, float, str]]:
        """Mode, length in hours and displayed period of the bars."""
        data = next(r for r in plot.renderers if "mode" in r.data_source.data).data_source.data
        hours = (pd.DatetimeIndex(data["end"]) - pd.DatetimeIndex(data["start"])).total_seconds()
        return list(zip(data["mode"], hours / 3600, data["period"]))

    def test_repeated_hour(self, plots: list[Any], config: SettingsEOS, view: PlanView) -> None:
        """Both hours from 02:00 to 03:00 have a bar when the clock is set back."""
        start = to_datetime("2026-10-25T01:00:00+02:00", in_timezone=BERLIN)
        steps = make_plan(
            (start, "SELF_CONSUMPTION"),
            (start.add(hours=1), "GRID_SUPPORT_IMPORT"),
            (start.add(hours=2), "IDLE"),
        )

        plan.PlanChartCard(
            steps, make_solution(start, {"grid_energy_wh": [1.0] * 4}), config, None, view=view
        )

        assert self.bars(plots[0]) == [
            ("SELF_CONSUMPTION", 1, "25.10. 01:00 +02:00 - 25.10. 02:00 +02:00"),
            ("GRID_SUPPORT_IMPORT", 1, "25.10. 02:00 +02:00 - 25.10. 02:00 +01:00"),
            ("IDLE", 2, "25.10. 02:00 +01:00 - 25.10. 04:00 +01:00"),
        ]
        formatter = plots[0].xaxis[0].formatter
        assert isinstance(formatter, CustomJSTickFormatter)
        # The axis goes on with 03:00, which is 02:00 after the change
        assert formatter.args == {
            "change": pd.Timestamp("2026-10-25T03:00:00Z").timestamp() * 1000,
            "shift": -3_600_000,
        }

    def test_usual_day(self, plots: list[Any], config: SettingsEOS, view: PlanView) -> None:
        start = to_datetime("2026-10-20T01:00:00+02:00", in_timezone=BERLIN)

        plan.PlanChartCard(
            make_plan((start, "IDLE")),
            make_solution(start, {"grid_energy_wh": [1.0] * 4}),
            config,
            None,
            view=view,
        )

        assert self.bars(plots[0]) == [("IDLE", 4, "20.10. 01:00 - 20.10. 05:00")]
        assert plots[0].x_range.start == pd.Timestamp("2026-10-20T01:00:00")
        assert isinstance(plots[0].xaxis[0].formatter, DatetimeTickFormatter)


class TestSolutionCard:
    def test_unknown_optional_values(
        self, plots: list[Any], config: SettingsEOS, view: PlanView
    ) -> None:
        """Values EOS does not know, e.g. of the presence, do not hide the solution."""
        start = to_datetime("2026-10-20T01:00:00+02:00", in_timezone=BERLIN)
        solution = make_solution(
            start,
            {"grid_energy_wh": [1.0, 2.0, 3.0]},
            house_presence_probability=[None, None, None],
            flat_presence_probability=[None, 0.5, 1.0],
        )

        card = plan.SolutionCard(
            solution, config, None, view=view, plan=None, last_run_datetime=None
        )

        data = plots[0].renderers[0].data_source.data
        assert list(data["grid_energy_wh"]) == pytest.approx([0.001, 0.002, 0.003])
        assert "house_presence_probability" not in data
        assert "flat_presence_probability" in data
        assert "Not known: house_presence_probability" in to_xml(card)

    def test_repeated_hour(self, plots: list[Any], config: SettingsEOS, view: PlanView) -> None:
        start = to_datetime("2026-10-25T01:00:00+02:00", in_timezone=BERLIN)

        plan.SolutionCard(
            make_solution(start, {"grid_energy_wh": [1.0] * 4}),
            config,
            None,
            view=view,
            plan=None,
            last_run_datetime=None,
        )

        data = plots[0].renderers[0].data_source.data
        assert data["time_label"] == [
            "25.10. 01:00 +02:00",
            "25.10. 02:00 +02:00",
            "25.10. 02:00 +01:00",
            "25.10. 03:00 +01:00",
        ]
        assert pd.Series(data["date_time_local"]).is_unique


    @staticmethod
    def column_colors(card: Any) -> dict[str, str]:
        """Color of each column control, by column."""
        controls = BeautifulSoup(to_xml(card), "html.parser").find_all("input", type="color")
        colors: dict[str, str] = {}
        for control in controls:
            renderer = re.search(r'"renderer": "([^"]+)"', str(control["hx-vals"]))
            assert renderer is not None
            colors[renderer.group(1)] = str(control["value"])
        return colors

    def card_with(self, view: PlanView, config: SettingsEOS, *columns: str) -> Any:
        """Solution card of a solution with the given columns."""
        start = to_datetime("2026-10-20T01:00:00+02:00", in_timezone=BERLIN)
        solution = make_solution(start, {column: [1.0] * 2 for column in columns})
        return plan.SolutionCard(
            solution, config, None, view=view, plan=None, last_run_datetime=None
        )

    def test_an_earlier_request_does_not_change_the_colors(
        self, plots: list[Any], config: SettingsEOS, view: PlanView
    ) -> None:
        """The default colors belong to the request, not to the first one that showed a column."""
        # A process-wide cache would keep the color zzz got alone, the one aaa gets now.
        self.card_with(view, config, "zzz_energy_wh")
        both = self.column_colors(self.card_with(view, config, "aaa_energy_wh", "zzz_energy_wh"))
        assert both["aaa_energy_wh"] != both["zzz_energy_wh"]
        assert self.column_colors(self.card_with(view, config, "aaa_energy_wh", "zzz_energy_wh")) == both


class TestPlanTimezone:
    @pytest.fixture
    def config(self) -> SettingsEOS:
        """Configuration without a location."""
        config = SettingsEOS.model_validate(
            {
                "general": {"latitude": None, "longitude": None},
                }
        )
        assert config.general is not None and config.general.timezone is None
        return config

    def test_without_a_location_the_plan_is_shown_in_utc_like_the_backend(
        self, plots: list[Any], config: SettingsEOS, view: PlanView
    ) -> None:
        start = to_datetime("2026-10-20T01:00:00+02:00", in_timezone=BERLIN)
        solution = make_solution(start, {"grid_energy_wh": [1.0] * 2})

        plan.SolutionCard(solution, config, None, view=view, plan=None, last_run_datetime=None)
        plan.PlanChartCard(make_plan((start, "IDLE")), solution, config, None, view=view)

        assert plots[0].renderers[0].data_source.data["time_label"] == [
            "19.10. 23:00",
            "20.10. 00:00",
        ]
        assert TestPlanChartCard.bars(plots[1]) == [("IDLE", 2, "19.10. 23:00 - 20.10. 01:00")]


class TestInstructionCard:
    @pytest.mark.parametrize(
        ("mode", "icon"),
        [("FORCED_CHARGE", "battery-charging"), ("SELF_CONSUMPTION", "battery")],
    )
    def test_a_battery_shows_charging_while_it_charges_from_the_grid(
        self, config_eos: Any, mode: str, icon: str
    ) -> None:
        config_eos.merge_settings_from_dict(
            {"devices": {"batteries": {"battery1": {"device_id": "battery1"}}}}
        )
        instruction = make_plan((to_datetime("2026-10-20T01:00:00Z"), mode)).instructions[0]

        card = to_xml(plan.InstructionCard(instruction, config_eos, None, view=PlanView()))

        assert f'icon="{icon}"' in card


def test_the_plan_page_reports_an_unreachable_aeoz_application(
    capsys: pytest.CaptureFixture[str],
    aeoz_offline: AeozClient,
) -> None:
    """The page shows the error and logs with the logger, not on standard output."""
    html = to_xml(plan.Plan(aeoz_offline, {"dark": "true"}))

    assert "Can not read from http://localhost:8603" in html
    assert "AEOZ application not reachable" in html
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("column", "axis"),
    [
        ("bat1_pv_charge_limit_w", "power"),
        ("inv1_power_w", "power"),
        ("bat1_energy_wh", "energy"),
    ],
)
def test_column_axis_of_power_columns(column: str, axis: str) -> None:
    """A PV charge limit in W shares the power axis with the other power columns."""
    assert column_axis(column) == axis
