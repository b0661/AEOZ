"""Tests for the PVLib module list and local CEC extension API."""

from collections.abc import Iterator
from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aeoz.applications.aeoz.api import pvlib
from aeoz.applications.aeoz.api.error import EOSProblem, register_problem_handlers
from aeoz.prediction import pvforecastpvlib, pvmodule
from aeoz.prediction.pvmodulesstore import PVModuleStore


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, config_eos) -> Iterator[TestClient]:
    """Client with an isolated module store and empty packaged CEC databases."""
    store = PVModuleStore(tmp_path / "pv_modules.json")
    monkeypatch.setattr(pvlib, "get_pv_module_store", lambda: store)
    monkeypatch.setattr(pvmodule, "get_pv_module_store", lambda: store)
    monkeypatch.setattr(pvlib, "_cec_modules", lambda: pd.DataFrame())
    monkeypatch.setattr(pvforecastpvlib, "_cec_modules", lambda: pd.DataFrame())
    monkeypatch.setattr(pvlib, "_cec_inverters", lambda: pd.DataFrame())
    app = FastAPI()
    register_problem_handlers(app)
    app.include_router(pvlib.router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def module_document() -> dict[str, object]:
    """An incomplete but peak-power-ready module document."""
    return {
        "manufacturer": "Example Solar",
        "model": "ES-430W",
        "technology": "Mono-c-Si",
        "stc_w": 430,
        "n_s": 144,
        "length_m": 1.72,
        "width_m": 1.04,
        "source_description": "Manufacturer datasheet",
    }


class TestLocalPVModuleAPI:
    """Server-local module CRUD and lookup routes."""

    def test_create_update_list_search_and_delete(self, client, module_document):
        base = "/v1/prediction/pvforecast/pvlib/modules"
        created = client.post(f"{base}/local", json=module_document)
        assert created.status_code == 201
        assert created.json()["cec_identifier"] == "Example_Solar_ES_430W"
        assert created.json()["cec_parameters"] is None

        listed = client.get(f"{base}/local")
        assert listed.status_code == 200
        assert listed.json()[0]["manufacturer"] == "Example Solar"
        filter_options = client.get(f"{base}/search/options")
        assert filter_options.status_code == 200
        assert filter_options.json() == {
            "width_m": [1.04],
            "length_m": [1.72],
            "cells_in_series": [144],
        }
        assert client.get(f"{base}/Example_Solar_ES_430W").json()["source"] == "local"
        assert (
            client.get(f"{base}/search", params={"query": "Example Solar 430W"}).json()[0][
                "identifier"
            ]
            == "Example_Solar_ES_430W"
        )
        filtered = client.get(
            f"{base}/search",
            params={
                "technology": "Mono-c-Si",
                "min_power_w": 400,
                "max_power_w": 450,
                "min_width_m": 1.0,
                "max_width_m": 1.1,
                "min_length_m": 1.7,
                "max_length_m": 1.8,
                "min_n_s": 140,
                "max_n_s": 150,
            },
        )
        assert [match["identifier"] for match in filtered.json()] == ["Example_Solar_ES_430W"]

        updated = client.put(
            f"{base}/local/Example_Solar_ES_430W",
            json={**module_document, "stc_w": 435},
        )
        assert updated.status_code == 200
        assert updated.json()["stc_w"] == 435
        removed = client.delete(f"{base}/local/Example_Solar_ES_430W")
        assert removed.status_code == 200
        assert client.get(f"{base}/Example_Solar_ES_430W").status_code == 404

    def test_create_duplicate_and_update_identifier_change_are_conflicts(
        self, client, module_document
    ):
        base = "/v1/prediction/pvforecast/pvlib/modules/local"
        assert client.post(base, json=module_document).status_code == 201
        duplicate = client.post(base, json=module_document)
        assert duplicate.status_code == 409
        changed = client.put(
            f"{base}/Example_Solar_ES_430W",
            json={**module_document, "model": "ES-435W"},
        )
        assert changed.status_code == 422

    def test_delete_is_refused_while_a_plane_uses_the_module(
        self, client, module_document, config_eos
    ) -> None:
        base = "/v1/prediction/pvforecast/pvlib/modules/local"
        assert client.post(base, json=module_document).status_code == 201
        config_eos.set_nested_value(
            "pvforecast/planes", [{"name": "West", "module_model": "Example_Solar_ES_430W"}]
        )

        removed = client.delete(f"{base}/Example_Solar_ES_430W")

        assert removed.status_code == 409
        assert "selected on: West" in removed.json()["detail"]
        assert (
            client.get("/v1/prediction/pvforecast/pvlib/modules/Example_Solar_ES_430W").status_code
            == 200
        )

    def test_plane_configuration_rejects_missing_or_unready_module(
        self, client, module_document
    ) -> None:
        assert (
            client.post(
                "/v1/prediction/pvforecast/pvlib/modules/local", json=module_document
            ).status_code
            == 201
        )

        with pytest.raises(EOSProblem, match="missing or has no usable CEC model"):
            pvlib.validate_pv_module_configuration(
                "pvforecast/planes",
                [{"name": "West", "module_model": "Example_Solar_ES_430W"}],
            )

        with pytest.raises(EOSProblem, match="missing or has no usable CEC model"):
            pvlib.validate_pv_module_configuration(
                "pvforecast/planes/0/module_model", "Missing_Module"
            )

    def test_update_is_refused_when_it_would_unready_a_referenced_module(
        self, client, module_document, config_eos
    ) -> None:
        base = "/v1/prediction/pvforecast/pvlib/modules/local/Example_Solar_ES_430W"
        assert (
            client.post(
                "/v1/prediction/pvforecast/pvlib/modules/local", json=module_document
            ).status_code
            == 201
        )
        config_eos.set_nested_value(
            "pvforecast/planes", [{"name": "West", "module_model": "Example_Solar_ES_430W"}]
        )

        updated = client.put(base, json=module_document)

        assert updated.status_code == 409
        assert "selected on: West" in updated.json()["detail"]

    def test_existing_module_name_list_contract_is_preserved(self, client, monkeypatch):
        monkeypatch.setattr(
            pvlib,
            "_cec_modules",
            lambda: pd.DataFrame(columns=["Packaged Module"]),
        )
        monkeypatch.setattr(
            pvlib,
            "_cec_inverters",
            lambda: pd.DataFrame(columns=["Packaged Inverter"]),
        )
        base = "/v1/prediction/pvforecast/pvlib"
        assert client.get(f"{base}/modules").json() == ["Packaged Module"]
        assert client.get(f"{base}/inverters").json() == ["Packaged Inverter"]
