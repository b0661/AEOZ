"""Tests for the AEOZ application client of AEOZdash.

The client is tested through its interface: against the real REST routes of the AEOZ application
in this process, and against a stand-in transport for the answers the AEOZ application only
gives when something is wrong.
"""

from typing import Any, Iterator, Optional
from unittest.mock import MagicMock

import httpx
import pytest
import requests

from aeoz.applications.aeozdash.aeozclient import (
    AeozClient,
    AeozClientError,
    AeozConfigChanged,
    response_detail,
)
from aeoz.config.config import ConfigEOS, SettingsEOS
from aeoz.config.readiness import ConfigReadiness
from aeoz.core.emplan import EnergyManagementPlan
from aeoz.core.emsettings import EnergyManagementMode
from aeoz.core.emsrunlog import NO_RUN_LOG_TITLE, RunLog
from aeoz.core.pydantic import PydanticDateTimeDataFrame
from aeoz.optimization.optimization import OptimizationSolution
from aeoz.utils.datetimeutil import to_datetime


def answer(status: int, body: Any = None, text: str = "", headers: Optional[dict] = None) -> Any:
    """Answer of the AEOZ application; ``body`` None means a body that is not JSON."""
    response = MagicMock(status_code=status, text=text, headers=headers or {}, content=b"")
    if body is None:
        response.json.side_effect = ValueError("Expecting value")
    else:
        response.json.return_value = body
    return response


def client_answering(*answers: Any) -> tuple[AeozClient, MagicMock]:
    """Client whose transport gives the answers in turn."""
    transport = MagicMock()
    transport.request.side_effect = list(answers)
    return AeozClient("localhost", 8603, transport), transport


@pytest.fixture
def aeoz(
    config_eos: ConfigEOS, aeoz_client_for: Any
) -> Iterator[tuple[AeozClient, list[tuple[str, str]]]]:
    """Client of the AEOZ application in this process, and the requests it sent."""
    from aeoz.applications.aeoz.main import app

    yield aeoz_client_for(app)


class TestAeozClientAddress:
    def test_base_url(self) -> None:
        aeoz = AeozClient("192.168.1.2", "8603")
        assert (aeoz.host, aeoz.port, aeoz.base_url) == (
            "192.168.1.2",
            8603,
            "http://192.168.1.2:8603",
        )

    def test_requests_go_to_the_address_with_a_timeout(self) -> None:
        aeoz, transport = client_answering(answer(200, {"status": "alive"}))
        aeoz.health()
        transport.request.assert_called_once_with(
            "GET", "http://localhost:8603/v1/health", timeout=10
        )

    def test_database_vacuum_waits_longer(self) -> None:
        aeoz, transport = client_answering(answer(200, {}))
        aeoz.vacuum_database()
        assert transport.request.call_args.kwargs["timeout"] == 30


class TestAeozClientErrors:
    @pytest.mark.parametrize(
        "error",
        [
            requests.exceptions.ConnectionError("refused"),
            requests.exceptions.Timeout("timed out"),
            OSError("network down"),
            httpx.ConnectError("refused"),
            httpx.ReadTimeout("timed out"),
        ],
    )
    def test_unreachable(self, error: Exception) -> None:
        aeoz, _ = client_answering(error)
        with pytest.raises(AeozClientError, match="AEOZ application not reachable") as info:
            aeoz.health()
        assert info.value.status_code is None

    @pytest.mark.parametrize(
        "body, text, detail",
        [
            ({"detail": "No such key"}, "", "No such key"),
            (
                {"detail": [{"msg": "Field required"}, {"msg": "Not a number"}]},
                "",
                "Field required; Not a number",
            ),
            ({"title": "Internal Server Error"}, "", "Internal Server Error"),
            (None, "Bad Gateway", "Bad Gateway"),
        ],
    )
    def test_error_answer(self, body: Any, text: str, detail: str) -> None:
        aeoz, _ = client_answering(answer(502, body, text))
        with pytest.raises(AeozClientError) as info:
            aeoz.config()
        assert (info.value.status_code, info.value.detail) == (502, detail)
        assert str(info.value) == f"502: {detail}"

    def test_answer_without_json(self) -> None:
        aeoz, _ = client_answering(answer(200, None, "<html>"))
        with pytest.raises(AeozClientError, match="answered no JSON") as info:
            aeoz.config()
        assert info.value.status_code is None

    def test_invalid_answer(self) -> None:
        aeoz, _ = client_answering(answer(200, {"ready": "maybe"}))
        with pytest.raises(AeozClientError, match="invalid ConfigReadiness") as info:
            aeoz.config_readiness()
        assert info.value.status_code is None

    def test_response_detail_of_a_list_body(self) -> None:
        assert response_detail(answer(400, ["a", "b"])) == "['a', 'b']"


class TestAeozClientConfiguration:
    def test_config_and_settings(self, aeoz) -> None:
        client, calls = aeoz
        config = client.config()
        assert config["general"]["latitude"] == client.settings().general.latitude
        assert calls == [("get", "/v1/config"), ("get", "/v1/config")]
        assert isinstance(client.settings(), SettingsEOS)

    def test_config_value_by_name(self, aeoz) -> None:
        client, calls = aeoz
        latitude = client.config()["general"]["latitude"]
        assert client.config_value("general.latitude") == latitude
        assert calls[-1] == ("get", "/v1/config/general/latitude")

    def test_set_config(self, aeoz) -> None:
        client, _ = aeoz
        config = client.set_config("general.latitude", 47.5)
        assert isinstance(config, SettingsEOS)
        assert config.general is not None and config.general.latitude == 47.5
        assert client.config_value("general/latitude") == 47.5

    def test_update_config_writes_values_together(self, aeoz) -> None:
        client, calls = aeoz
        hours = client.config()["prediction"]["hours"]
        config = client.update_config({"general": {"latitude": 47.5, "longitude": 9.5}})
        assert config.general is not None
        assert (config.general.latitude, config.general.longitude) == (47.5, 9.5)
        assert calls[-1] == ("put", "/v1/config")
        assert client.config()["prediction"]["hours"] == hours

    def test_set_config_refused(self, aeoz) -> None:
        client, _ = aeoz
        with pytest.raises(AeozClientError) as info:
            client.set_config("general.latitude", "north")
        assert info.value.status_code is not None and info.value.status_code >= 400

    def test_change_config_from_the_current_value(self, aeoz) -> None:
        client, calls = aeoz
        before = client.config_value("general.latitude")
        config = client.change_config("general.latitude", lambda current: current + 1)
        assert config.general is not None and config.general.latitude == before + 1
        assert calls[-2:] == [
            ("get", "/v1/config/general/latitude"),
            ("put", "/v1/config/general/latitude"),
        ]

    def test_change_config_changed_meanwhile(self, aeoz) -> None:
        client, _ = aeoz

        def changed_elsewhere(current: Any) -> Any:
            client.set_config("general.latitude", 10.0)
            return 20.0

        with pytest.raises(AeozConfigChanged) as info:
            client.change_config("general.latitude", changed_elsewhere)
        assert info.value.status_code == 412
        assert client.config_value("general.latitude") == 10.0

    def test_change_config_refused_by_the_change(self, aeoz) -> None:
        client, calls = aeoz

        def not_as_shown(current: Any) -> Any:
            raise AeozConfigChanged("It was changed meanwhile.")

        with pytest.raises(AeozConfigChanged):
            client.change_config("general.latitude", not_as_shown)
        assert all(method == "get" for method, _ in calls)

    def test_change_config_without_entity_tag(self) -> None:
        aeoz, transport = client_answering(answer(200, 1.0))
        with pytest.raises(AeozClientError, match="can not change it safely"):
            aeoz.change_config("general.latitude", lambda current: 2.0)
        assert transport.request.call_count == 1

    def test_readiness(self, aeoz) -> None:
        client, _ = aeoz
        assert isinstance(client.config_readiness(), ConfigReadiness)

    def test_backups(self, aeoz) -> None:
        client, calls = aeoz
        assert isinstance(client.config_backups(), dict)
        assert calls == [("get", "/v1/config/backup")]

    def test_save_config_file_names_the_file(self) -> None:
        aeoz, transport = client_answering(
            answer(200, {"general": {"config_file_path": "/data/EOS.config.json"}})
        )
        assert aeoz.save_config_file() == "/data/EOS.config.json"
        assert transport.request.call_args.args[:2] == (
            "PUT",
            "http://localhost:8603/v1/config/file",
        )

    @pytest.mark.parametrize("body", [{"general": {}}, {}, []])
    def test_save_config_file_without_file(self, body: Any) -> None:
        aeoz, _ = client_answering(answer(200, body))
        with pytest.raises(AeozClientError, match="named no configuration file") as info:
            aeoz.save_config_file()
        assert info.value.status_code is None

    def test_invalid_configuration_answer(self) -> None:
        aeoz, _ = client_answering(answer(200, {"general": {"latitude": "north"}}))
        with pytest.raises(AeozClientError, match="invalid SettingsEOS") as info:
            aeoz.set_config("general.latitude", "north")
        assert info.value.status_code is None

    def test_revert(self) -> None:
        aeoz, transport = client_answering(answer(200, {"general": {}}))
        assert isinstance(aeoz.revert_config("2026-12-21"), SettingsEOS)
        assert transport.request.call_args.args[:2] == (
            "PUT",
            "http://localhost:8603/v1/config/revert",
        )
        assert transport.request.call_args.kwargs["params"] == {"backup_id": "2026-12-21"}


class TestAeozClientEnergyManagement:
    def test_no_run_log_yet(self) -> None:
        aeoz, _ = client_answering(answer(404, {"title": NO_RUN_LOG_TITLE}))
        assert aeoz.run_log() is None

    def test_run_log_endpoint_missing(self) -> None:
        aeoz, _ = client_answering(answer(404, {"detail": "Not Found"}))
        with pytest.raises(AeozClientError, match="404: Not Found"):
            aeoz.run_log()

    def test_run_log_of_a_mode(self) -> None:
        log = RunLog(start_datetime=to_datetime("2026-12-09T10:00:00Z"))
        aeoz, transport = client_answering(answer(200, log.model_dump(mode="json")))
        result = aeoz.run_log(EnergyManagementMode.OPTIMIZATION)
        assert result is not None and result.run_id == log.run_id
        assert transport.request.call_args.args[:2] == (
            "GET",
            "http://localhost:8603/v1/energy-management/run-log",
        )
        assert transport.request.call_args.kwargs["params"] == {"mode": "OPTIMIZATION"}


class TestAeozClientPredictions:
    def test_series_of_an_unknown_key_is_none(self) -> None:
        aeoz, transport = client_answering(answer(404, {"detail": "No such key"}))
        assert aeoz.prediction_series("x", "15 minutes", "mean", "linear") is None
        assert transport.request.call_args.kwargs["params"] == {
            "key": "x",
            "interval": "15 minutes",
            "processing": "resampled",
            "resample_method": "mean",
            "fill_method": "linear",
        }

    def test_series(self) -> None:
        aeoz, _ = client_answering(
            answer(200, {"data": {"2026-10-30T00:00:00Z": 1.0}, "dtype": "float64", "tz": "UTC"})
        )
        series = aeoz.prediction_series("x", "15 minutes", "mean", "linear")
        assert series is not None and series.to_series().tolist() == [1.0]

    def test_cec_names_are_read_once(self) -> None:
        aeoz, transport = client_answering(answer(200, {"Module A": {}, "Module B": {}}))
        assert aeoz.pvlib_cec_names("modules") == ("Module A", "Module B")
        assert aeoz.pvlib_cec_names("modules") == ("Module A", "Module B")
        assert transport.request.call_count == 1

    def test_module_search_sends_only_selected_filter_parameters(self) -> None:
        aeoz, transport = client_answering(answer(200, []))

        assert (
            aeoz.pvlib_module_search(
                "Example",
                technology="Mono-c-Si",
                min_power_w=400.0,
                min_width_m=1.0,
                min_n_s=144,
            )
            == []
        )

        assert transport.request.call_args.kwargs["params"] == {
            "query": "Example",
            "limit": 20,
            "technology": "Mono-c-Si",
            "min_power_w": 400.0,
            "min_width_m": 1.0,
            "min_n_s": 144,
        }

    def test_module_search_options(self) -> None:
        options = {"width_m": [1.04], "length_m": [1.72], "cells_in_series": [144]}
        aeoz, transport = client_answering(answer(200, options))

        assert aeoz.pvlib_module_search_options() == options
        assert transport.request.call_args.args[:2] == (
            "GET",
            "http://localhost:8603/v1/prediction/pvforecast/pvlib/modules/search/options",
        )

    def test_saving_local_module_invalidates_cached_module_names(self) -> None:
        module = {"cec_identifier": "Example_Solar_ES_430W"}
        aeoz, transport = client_answering(
            answer(200, {"Module A": {}}),
            answer(201, module),
            answer(200, {"Module A": {}, "Example_Solar_ES_430W": {}}),
        )

        assert aeoz.pvlib_cec_names("modules") == ("Module A",)
        aeoz.save_local_pv_module({"manufacturer": "Example Solar"})
        assert aeoz.pvlib_cec_names("modules") == ("Module A", "Example_Solar_ES_430W")
        assert transport.request.call_args_list[1].args[:2] == (
            "POST",
            "http://localhost:8603/v1/prediction/pvforecast/pvlib/modules/local",
        )

    def test_failed_module_mutation_invalidates_cached_module_names(self) -> None:
        aeoz, _ = client_answering(
            answer(200, {"Module A": {}}),
            requests.exceptions.Timeout("response lost"),
            answer(200, {"Module A": {}, "Module B": {}}),
        )
        assert aeoz.pvlib_cec_names("modules") == ("Module A",)

        with pytest.raises(AeozClientError):
            aeoz.save_local_pv_module({"manufacturer": "Example"})

        assert aeoz.pvlib_cec_names("modules") == ("Module A", "Module B")

    def test_unknown_cec_database(self) -> None:
        with pytest.raises(ValueError):
            AeozClient("localhost", 8603, MagicMock()).pvlib_cec_names("cables")


class TestAeozClientControl:
    def test_magnetic_declination_uses_location_api(self) -> None:
        aeoz, transport = client_answering(answer(200, {"declination": -2.34}))

        assert aeoz.magnetic_declination(48.0, 11.0) == -2.34
        assert transport.request.call_args.args[1].endswith("/v1/location/magnetic-declination")
        assert transport.request.call_args.kwargs["params"] == {
            "latitude": 48.0,
            "longitude": 11.0,
        }

    def test_map_tile_is_read_from_the_shared_location_cache(self) -> None:
        tile = answer(200, {}, headers={"content-type": "image/png"})
        tile.content = b"png"
        aeoz, transport = client_answering(tile)

        assert aeoz.map_tile(18, 12345, 6543) == (b"png", "image/png")
        assert transport.request.call_args.args[1].endswith("/v1/location/map/tiles/18/12345/6543")

    def test_aerial_map_tile_uses_the_shared_location_cache(self) -> None:
        tile = answer(200, {}, headers={"content-type": "image/jpeg"})
        tile.content = b"jpeg"
        aeoz, transport = client_answering(tile)

        assert aeoz.map_tile(18, 12345, 6543, source="aerial") == (b"jpeg", "image/jpeg")
        assert transport.request.call_args.args[1].endswith(
            "/v1/location/map/tiles/aerial/18/12345/6543"
        )

    def test_roof_data_uses_location_api(self) -> None:
        candidates = [{"name": "Roof face 1", "azimuth": 180.0, "tilt": 35.0}]
        aeoz, transport = client_answering(answer(200, candidates))

        assert aeoz.roof_data(48.0, 11.0, "bavaria", force_update=True) == candidates
        assert transport.request.call_args.args[1].endswith("/v1/location/roof-data")
        assert transport.request.call_args.kwargs["params"] == {
            "latitude": 48.0,
            "longitude": 11.0,
            "source": "bavaria",
            "force_update": True,
        }

    def test_picture(self) -> None:
        picture = answer(200, {}, headers={"content-type": "image/PNG; q=1"})
        picture.content = b"png"
        aeoz, transport = client_answering(picture)
        assert aeoz.controller_type_picture("sma:energy-meter") == (b"png", "image/png")
        assert transport.request.call_args.args[1].endswith(
            "/v1/control/types/sma%3Aenergy-meter/image"
        )

    @pytest.mark.parametrize(
        "result", [answer(404, {"detail": "No picture"}), requests.exceptions.ConnectionError("x")]
    )
    def test_no_picture(self, result: Any) -> None:
        aeoz, _ = client_answering(result)
        assert aeoz.controller_type_picture("sma:energy-meter") is None

    def test_discovery_report_and_clear(self) -> None:
        aeoz, transport = client_answering(
            answer(404, {}), answer(200, {"devices": []}), answer(204, {})
        )
        assert aeoz.discovery_report("sma:speedwire") is None
        assert aeoz.discovery_report("sma:speedwire") == {"devices": []}
        aeoz.clear_discovery_report("sma:speedwire")
        method, url = transport.request.call_args.args
        assert (method, url.split("8603")[1]) == (
            "DELETE",
            "/v1/control/discovery/sma:speedwire/report",
        )

    def test_discovery_job_requests(self) -> None:
        """Estimate and start post the methods; no job (404) is None for state and cancel."""
        aeoz, transport = client_answering(
            answer(200, {"estimate_s": 4.0}),
            answer(202, {"job_id": "j"}),
            answer(404, {}),
            answer(200, {"job_id": "j"}),
            answer(404, {}),
        )
        methods = {"sma:speedwire": {"duration_s": 3}}
        assert aeoz.discovery_estimate(methods) == {"estimate_s": 4.0}
        assert aeoz.start_discovery_job(methods) == {"job_id": "j"}
        assert aeoz.discovery_job() is None
        assert aeoz.discovery_job() == {"job_id": "j"}
        assert aeoz.cancel_discovery_job() is None
        calls = [
            (c.args[0], c.args[1].split("8603")[1], c.kwargs.get("json"))
            for c in transport.request.call_args_list
        ]
        assert calls == [
            ("POST", "/v1/control/discovery/estimate", {"methods": methods}),
            ("POST", "/v1/control/discovery/job", {"methods": methods}),
            ("GET", "/v1/control/discovery/job", None),
            ("GET", "/v1/control/discovery/job", None),
            ("DELETE", "/v1/control/discovery/job", None),
        ]

    @pytest.mark.parametrize(
        ("status", "loc", "named"),
        [
            (422, ["duration_s"], " (duration_s: too long)"),
            (422, None, ""),
            (422, "x", ""),
            (409, None, ""),
        ],
    )
    def test_refused_search_is_named(self, status: int, loc: Any, named: str) -> None:
        """A problem names its title, a 422 the invalid hints by location; an odd loc is left out."""
        problem = {
            "title": "Refused",
            "detail": "The hints are invalid.",
            "errors": [{"loc": loc, "msg": "too long"}],
        }
        aeoz, _ = client_answering(answer(status, problem))
        with pytest.raises(AeozClientError) as excinfo:
            aeoz.start_discovery_job({"sma:speedwire": {"duration_s": 11}})
        assert str(excinfo.value) == f"{status}: Refused: The hints are invalid.{named}"


RUN = "2100-01-01T00:00:00Z"
LATER_RUN = "2100-01-01T01:00:00Z"
SNAPSHOT_PARTS = (
    "/v1/config",
    "/v1/energy-management/optimization/solution",
    "/v1/energy-management/plan",
)


def _solution() -> OptimizationSolution:
    """Optimization solution with one row."""
    frame = PydanticDateTimeDataFrame(data={RUN: {"load": 1.0}}, dtypes={"load": "float64"})
    return OptimizationSolution(
        id="solution",
        generated_at=to_datetime(RUN),
        total_losses_energy_wh=0.0,
        total_revenues_amt=0.0,
        total_costs_amt=0.0,
        fitness_score={0.0},
        prediction=frame,
        solution=frame,
    )


class SnapshotTransport:
    """Stand-in for the AEOZ application: the health names the runs in turn."""

    def __init__(self, *runs: Optional[str]) -> None:
        self.runs = list(runs)
        self.paths: list[str] = []
        self.fail: Optional[str] = None
        self.answers = {
            "/v1/config": SettingsEOS().model_dump(mode="json"),
            "/v1/energy-management/optimization/solution": _solution().model_dump(mode="json"),
            "/v1/energy-management/plan": EnergyManagementPlan(
                id="plan", generated_at=to_datetime(RUN), instructions=[]
            ).model_dump(mode="json"),
        }

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        """Answer the request; record its path."""
        path = url.removeprefix("http://localhost:8603")
        self.paths.append(path)
        if path == self.fail:
            return answer(500, {"detail": "boom"})
        if path == "/v1/health":
            return answer(
                200,
                {"status": "alive", "energy-management": {"last_run_datetime": self.runs.pop(0)}},
            )
        if path.startswith("/v1/config/"):
            return answer(200, {"general": {"latitude": 1.5}})
        return answer(200, self.answers[path])

    def taken(self) -> list[str]:
        """Paths requested since the last call."""
        paths, self.paths = self.paths, []
        return paths


class TestAeozClientSnapshot:
    def test_first_snapshot_reads_everything(self) -> None:
        transport = SnapshotTransport(RUN)
        snapshot = AeozClient("localhost", 8603, transport).snapshot()
        assert transport.taken() == ["/v1/health", *SNAPSHOT_PARTS]
        assert isinstance(snapshot.config, SettingsEOS)
        assert isinstance(snapshot.solution, OptimizationSolution)
        assert isinstance(snapshot.plan, EnergyManagementPlan)
        assert snapshot.last_run_datetime == RUN
        assert snapshot.refreshed_at.timezone_name == "UTC"

    def test_same_run_reads_only_the_health(self) -> None:
        transport = SnapshotTransport(RUN, RUN)
        aeoz = AeozClient("localhost", 8603, transport)
        first = aeoz.snapshot()
        transport.taken()
        second = aeoz.snapshot()
        assert transport.taken() == ["/v1/health"]
        assert second.plan is first.plan
        assert second.refreshed_at == first.refreshed_at

    @pytest.mark.parametrize("runs", [(RUN, LATER_RUN), (None, None)], ids=["new-run", "no-run"])
    def test_new_run_or_no_run_reads_again(self, runs: tuple[Optional[str], ...]) -> None:
        transport = SnapshotTransport(*runs)
        aeoz = AeozClient("localhost", 8603, transport)
        aeoz.snapshot()
        transport.taken()
        aeoz.snapshot()
        assert transport.taken() == ["/v1/health", *SNAPSHOT_PARTS]

    def test_a_configuration_change_is_taken_over(self) -> None:
        transport = SnapshotTransport(RUN, RUN)
        aeoz = AeozClient("localhost", 8603, transport)
        aeoz.snapshot()
        aeoz.set_config("general.latitude", 1.5)
        transport.taken()
        snapshot = aeoz.snapshot()
        assert transport.taken() == ["/v1/health"]
        assert snapshot.config.general is not None and snapshot.config.general.latitude == 1.5

    @pytest.mark.parametrize(
        "path, part",
        [
            ("/v1/config", "configuration"),
            ("/v1/energy-management/optimization/solution", "optimization solution"),
            ("/v1/energy-management/plan", "plan"),
        ],
    )
    def test_an_error_names_the_part(self, path: str, part: str) -> None:
        transport = SnapshotTransport(RUN)
        transport.fail = path
        with pytest.raises(
            AeozClientError, match=f"Can not retrieve the {part}: 500: boom"
        ) as info:
            AeozClient("localhost", 8603, transport).snapshot()
        assert info.value.status_code == 500

    def test_unreachable(self, aeoz_offline: AeozClient) -> None:
        with pytest.raises(AeozClientError, match="not reachable"):
            aeoz_offline.snapshot()
