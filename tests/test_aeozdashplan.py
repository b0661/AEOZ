"""Tests of the AEOZdash plan page controls."""

from typing import Any, Optional
from unittest.mock import MagicMock, patch

import pytest
from bs4 import BeautifulSoup
from fasthtml.common import to_xml

from aeoz.applications.aeozdash import plan
from aeoz.applications.aeozdash.plan import AliasMenu
from aeoz.optimization.preparationlog import PreparationIssue, PreparationLog
from aeoz.utils.datetimeutil import to_datetime


class TestAliasMenu:
    def test_remove_sends_an_empty_alias(self):
        """Remove posts the alias form with an empty alias, which removes the alias.

        htmx 4 has no ``hx-params``: the button's values replace the alias typed into the form.
        """
        vals = {"category": "device_alias", "action": "alias", "device": "battery1"}
        menu = BeautifulSoup(
            to_xml(AliasMenu("battery1-alias-menu", "battery1", "Home battery", vals)),
            "html.parser",
        )
        remove = menu.find("button", string="Remove")
        assert remove is not None
        assert not remove.has_attr("hx-params")
        assert '"alias": ""' in remove["hx-vals"]
        assert '"action": "alias"' in remove["hx-vals"]
        assert remove.find_parent("form") is not None


def _preparation_log(*issues: PreparationIssue) -> PreparationLog:
    return PreparationLog(
        algorithm="GENETIC",
        start_datetime=to_datetime("2026-12-09T10:00:00Z"),
        issues=list(issues),
    )


def _issue(severity: str, component: str, **kwargs: str) -> PreparationIssue:
    return PreparationIssue(
        timestamp=to_datetime("2026-12-09T10:00:01Z"),
        severity=severity,  # type: ignore[arg-type]
        component=component,
        message=kwargs.pop("message", "A problem."),
        **kwargs,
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
            (404, {"title": "Preparation log retrieval failed"}, False, False),
            # A server without the endpoint, e.g. an EOS server, is an error, not "no log".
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
        if expected_error:
            response.raise_for_status.side_effect = RuntimeError(f"{status} Server Error")
        with patch.object(plan.requests, "get", return_value=response) as get:
            log, error = plan.fetch_preparation_log("http://localhost:8603")
        assert get.call_args.args[0].endswith("/v1/energy-management/optimization/preparation-log")
        assert (log is not None, error is not None) == (expected_log, expected_error)
