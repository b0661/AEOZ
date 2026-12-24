"""Reported absences enter the presence forecast through one REST entry point, never as a command."""

from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from aeoz.applications.aeoz.main import app
from aeoz.core.coreabc import get_measurement, get_prediction
from aeoz.core.pydantic import ValidationError
from aeoz.prediction.presence import PresenceHistory
from aeoz.thermal.thermalabsences import AbsenceInput, AbsenceStore
from aeoz.utils.datetimeutil import Duration, to_datetime


@pytest.fixture
def presence_provider(config_eos, tmp_path):
    config_eos.general.data_folder_path = tmp_path
    config_eos.merge_settings_from_dict(
        {
            "presence": {
                "provider": "PresenceHistory",
                "zones": {"area1": {"measurement_key": "motion"}},
            },
            "measurement": {"channels": {"motion": {"quantity": "presence", "unit": "1"}}},
        }
    )
    provider = next(row for row in get_prediction().providers if isinstance(row, PresenceHistory))
    provider._absence_store = None
    get_measurement()._db_reset_state()  # ensure empty database
    return provider


class TestAbsenceErrors:
    """Endpoint failures identify their cause without logging tracebacks for client errors."""

    @pytest.mark.parametrize(
        "method,suffix,body,status,title",
        [
            (
                "POST",
                "",
                {"start": "2026-03-01T10:00:00Z", "end": "2026-03-01T09:00:00Z"},
                422,
                "Invalid absence",
            ),
            (
                "PUT",
                "/example",
                {"start": "2026-03-01T10:00:00Z", "end": "2026-03-01T09:00:00Z"},
                422,
                "Invalid absence",
            ),
            ("DELETE", "/unknown", None, 404, "Unknown absence"),
        ],
    )
    def test_client_errors_return_problem_details(
        self,
        presence_provider: PresenceHistory,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        suffix: str,
        body: dict[str, str] | None,
        status: int,
        title: str,
    ) -> None:
        log_exception = Mock()
        monkeypatch.setattr("aeoz.applications.aeoz.api.error.logger.exception", log_exception)
        url = "/v1/thermal/absences" + suffix
        response = TestClient(app).request(method, url, json=body)
        assert response.status_code == status
        assert response.headers["content-type"] == "application/problem+json"
        problem = response.json()
        assert (problem["title"], problem["status"], problem["instance"]) == (title, status, url)
        assert problem["detail"] and problem["type"] == "about:blank"
        log_exception.assert_not_called()

    def test_missing_provider_returns_service_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prediction = Mock()
        prediction.provider_by_id.side_effect = ValueError("provider missing")
        monkeypatch.setattr(
            "aeoz.applications.aeoz.api.presence.get_prediction", lambda: prediction
        )
        url = "/v1/thermal/absences"
        response = TestClient(app).get(url)
        assert response.status_code == 503
        assert response.json()["title"] == "Presence provider not available"


class TestAbsenceStore:
    """Stored absence times retain their meaning through a daylight-saving transition."""

    def test_repeated_hour_uses_instants_for_bounds_order_and_revocation(
        self, tmp_path: Path
    ) -> None:
        zone = "Europe/Berlin"
        store = AbsenceStore(tmp_path / "absences.json", zone)
        first_fold = to_datetime("2026-10-25T02:55:00+02:00", in_timezone=zone)
        second_fold = to_datetime("2026-10-25T02:05:00+01:00", in_timezone=zone)

        upcoming = store.add(AbsenceInput(start=second_fold), now=first_fold)
        crossing = store.add(
            AbsenceInput(start=first_fold.naive(), end=second_fold), now=first_fold
        )
        assert crossing.active_at(first_fold.add(minutes=1))
        assert not crossing.active_at(second_fold)
        assert [row.id for row in store.entries()] == [crossing.id, upcoming.id]
        assert store.summary(now=first_fold)["next"]["id"] == upcoming.id

        with pytest.raises(ValidationError, match="Absence end must be after its start"):
            store.add(AbsenceInput(start=second_fold, end=first_fold), now=first_fold)

        returned = first_fold.add(minutes=7)
        ended = store.revoke(crossing.id, now=returned)
        assert ended is not None
        assert ended.end == returned
        assert store.summary(now=returned)["absences"][0]["end"] == "2026-10-25T02:02:00+01:00"

    def test_retention_uses_local_calendar_days(self, tmp_path: Path) -> None:
        zone = "Europe/Berlin"
        store = AbsenceStore(tmp_path / "absences.json", zone, history_days=0)
        now = to_datetime("2026-10-26T07:00:00Z", in_timezone="UTC")
        # Two days earlier, 08:00 in Berlin was 06:00 UTC.
        cutoff = to_datetime("2026-10-24T06:00:00Z", in_timezone="UTC")
        store.add(AbsenceInput(start=cutoff.subtract(hours=1), end=cutoff), now=now)
        assert store.entries() == []
        retained = store.add(AbsenceInput(start=cutoff, end=cutoff.add(minutes=30)), now=now)

        assert [row.id for row in store.entries()] == [retained.id]


class TestAbsenceRestApi:
    """The absence endpoints under /v1/thermal/absences."""

    def test_reported_absence_is_stored_and_listed(self, presence_provider):
        client = TestClient(app)
        end = (to_datetime(in_timezone="UTC") + Duration(hours=3)).isoformat()
        created = client.post("/v1/thermal/absences", json={"end": end, "label": "Node-RED"})
        assert created.status_code == 200
        ident = created.json()["id"]
        assert client.get("/v1/thermal/absences").json()["absences"][0]["id"] == ident
        assert (
            tmp := presence_provider.absence_store().path
        ).exists() and tmp.name == "presence-absences.json"

    def test_reported_absence_reaches_the_presence_forecast_as_evidence_not_a_command(
        self,
        presence_provider,
    ):
        import asyncio

        client = TestClient(app)
        start = to_datetime(in_timezone="UTC") - Duration(minutes=5)
        client.post(
            "/v1/thermal/absences",
            json={"start": start.isoformat(), "end": (start + Duration(hours=3)).isoformat()},
        )
        now = to_datetime(in_timezone="UTC")
        starts = [now + Duration(minutes=15 * i) for i in range(1, 5)]
        estimates = asyncio.run(
            presence_provider.forecast_zone("area1", now=now, starts=starts, publish=False)
        )
        assert [row.source for row in estimates] == ["reported_absence"] * 4
        assert not any(row.require_comfort for row in estimates)

    def test_back_home_ends_the_running_absence_and_keeps_it_for_learning(self, presence_provider):
        client = TestClient(app)
        start = to_datetime(in_timezone="UTC") - Duration(hours=1)
        ident = client.post(
            "/v1/thermal/absences",
            json={"start": start.isoformat(), "end": (start + Duration(hours=9)).isoformat()},
        ).json()["id"]
        ended = client.post("/v1/thermal/absences/back").json()["ended"]
        assert [row["id"] for row in ended] == [ident]
        assert client.get("/v1/thermal/absences").json()["active"] is None

    def test_back_home_sets_the_end_to_now_and_the_forecast_wants_comfort_again(
        self, presence_provider
    ):
        import asyncio

        client = TestClient(app)
        start = to_datetime(in_timezone="UTC") - Duration(minutes=30)
        client.post(
            "/v1/thermal/absences",
            json={"start": start.isoformat(), "end": (start + Duration(hours=9)).isoformat()},
        )
        before = to_datetime(in_timezone="UTC")
        ended = client.post("/v1/thermal/absences/back").json()["ended"]
        after = to_datetime(in_timezone="UTC")
        assert len(ended) == 1
        end = to_datetime(ended[0]["end"])
        assert before - Duration(seconds=1) <= end <= after + Duration(seconds=1)
        now = to_datetime(in_timezone="UTC")
        starts = [now + Duration(minutes=15 * i) for i in range(1, 5)]
        estimates = asyncio.run(
            presence_provider.forecast_zone("area1", now=now, starts=starts, publish=False)
        )
        assert all(row.require_comfort for row in estimates)
        assert "reported_absence" not in {row.source for row in estimates}

    def test_a_future_absence_is_the_next_one_and_a_delete_removes_it(self, presence_provider):
        client = TestClient(app)
        empty = client.get("/v1/thermal/absences").json()
        assert (empty["active"], empty["next"], empty["absences"]) == (None, None, [])
        start = to_datetime(in_timezone="UTC") + Duration(hours=100)  # beyond the planning horizon
        ident = client.post(
            "/v1/thermal/absences",
            json={"start": start.isoformat(), "end": (start + Duration(hours=5)).isoformat()},
        ).json()["id"]
        listed = client.get("/v1/thermal/absences").json()
        assert listed["active"] is None
        assert listed["next"]["id"] == ident
        assert client.delete(f"/v1/thermal/absences/{ident}").status_code == 200
        assert client.get("/v1/thermal/absences").json()["absences"] == []
        assert client.delete(f"/v1/thermal/absences/{ident}").status_code == 404

    def test_a_reported_absence_beyond_the_horizon_leaves_the_forecast_of_the_next_hours(
        self,
        presence_provider,
    ):
        import asyncio

        client = TestClient(app)
        now = to_datetime(in_timezone="UTC")
        start = now + Duration(hours=100)
        client.post(
            "/v1/thermal/absences",
            json={"start": start.isoformat(), "end": (start + Duration(hours=5)).isoformat()},
        )
        starts = [now + Duration(hours=i) for i in range(1, 73)]
        estimates = asyncio.run(
            presence_provider.forecast_zone("area1", now=now, starts=starts, publish=False)
        )
        assert "reported_absence" not in {row.source for row in estimates}

    def test_the_room_target_of_node_red_is_accepted_as_a_temperature_sample(
        self, config_eos, tmp_path
    ):
        config_eos.general.data_folder_path = tmp_path
        config_eos.merge_settings_from_dict(
            {
                "measurement": {
                    "channels": {"room_target": {"quantity": "temperature", "unit": "degC"}}
                }
            }
        )
        client = TestClient(app)
        now = to_datetime(in_timezone="UTC")
        body = [
            {
                "date_time": now.isoformat(),
                "key": "room_target",
                "value": 21,  # Node-RED sends the slider value as a JSON integer
                "quality": {"status": "measured"},
            }
        ]
        assert client.put("/v1/measurement/samples", json=body).json() == {"updated": 1}
        read = client.get(
            "/v1/measurement/samples",
            params={
                "key": "room_target",
                "start": (now - Duration(minutes=1)).isoformat(),
                "end": (now + Duration(minutes=1)).isoformat(),
            },
        ).json()
        assert [row["value"] for row in read] == [21.0]

    def test_an_invalid_absence_is_a_problem_422(self, presence_provider):
        client = TestClient(app)
        start = to_datetime(in_timezone="UTC") + Duration(hours=2)
        body = {"start": start.isoformat(), "end": (start - Duration(hours=1)).isoformat()}
        response = client.post("/v1/thermal/absences", json=body)
        assert response.status_code == 422
        response = client.put("/v1/thermal/absences/trip", json=body)
        assert response.status_code == 422

    def test_revoking_an_unknown_absence_is_a_problem_404(self, presence_provider):
        response = TestClient(app).delete("/v1/thermal/absences/no-such-absence")
        assert response.status_code == 404
        assert response.json()["title"] == "Unknown absence"

    def test_without_the_presence_provider_the_absences_are_a_problem_503(self, monkeypatch):
        from aeoz.applications.aeoz.api import presence as rest

        class NoProvider:
            def provider_by_id(self, provider_id):
                return None

        monkeypatch.setattr(rest, "get_prediction", lambda: NoProvider())
        response = TestClient(app).get("/v1/thermal/absences")
        assert response.status_code == 503
        assert response.json()["title"] == "Presence provider not available"
