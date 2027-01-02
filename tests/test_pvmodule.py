"""Tests for PV module CEC entry validation, fitting and local storage."""

import json
import runpy
from pathlib import Path

import pandas as pd
import pytest

from aeoz.prediction.pvmodule import (
    PVModuleEntry,
    PVModuleInput,
    cec_module_identifier,
    fit_cec_parameters,
    get_pv_module_match,
    pv_module_entry,
    pv_module_series,
)
from aeoz.prediction.pvmodulesstore import PVModuleStore


def module_input(**overrides: object) -> PVModuleInput:
    """Return a small, valid PV module input for tests."""
    values: dict[str, object] = {
        "manufacturer": "Example Solar",
        "model": "ES-430W",
        "technology": "Mono-c-Si",
        "stc_w": 430.0,
        "v_oc_ref": 49.0,
        "i_sc_ref": 11.0,
        "v_mp_ref": 41.0,
        "i_mp_ref": 10.49,
        "alpha_sc": 0.0044,
        "beta_oc": -0.12,
        "gamma_pmp": -0.35,
        "n_s": 144,
        "source_description": "Manufacturer datasheet",
    }
    values.update(overrides)
    return PVModuleInput.model_validate(values)


class TestCECModuleIdentifier:
    """CEC-compatible identifiers for local module entries."""

    @pytest.mark.parametrize(
        ("manufacturer", "model", "expected"),
        [
            ("Example Solar", "ES-430W", "Example_Solar_ES_430W"),
            ("A+B", "M (430W)", "A_B_M__430W_"),
        ],
    )
    def test_normalizes_like_pvlib(self, manufacturer: str, model: str, expected: str) -> None:
        assert cec_module_identifier(manufacturer, model) == expected


class TestPVModuleInput:
    """Input validation and normalized rated-power units."""

    def test_percent_coefficients_are_normalized(self) -> None:
        module = module_input(
            alpha_sc=0.04,
            alpha_sc_unit="%/C",
            beta_oc=-0.28,
            beta_oc_unit="%/C",
        )
        assert module.normalized_alpha_sc == pytest.approx(0.0044)
        assert module.normalized_beta_oc == pytest.approx(-0.1372)

    def test_rated_power_uses_vmp_and_imp_when_stc_is_missing(self) -> None:
        module = module_input(stc_w=None)
        assert module.rated_power_w == pytest.approx(430.09)

    @pytest.mark.parametrize(
        "overrides",
        [
            {"model": "bad?model"},
            {"manufacturer": "M" * 100, "model": "X" * 120},
        ],
    )
    def test_rejects_values_that_cannot_form_a_cec_identifier(
        self, overrides: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="CEC punctuation|identifier"):
            module_input(**overrides)

    @pytest.mark.parametrize(
        "overrides,message",
        [
            ({"stc_w": None, "v_mp_ref": None}, "STC power"),
            ({"v_mp_ref": 50.0}, "Vmp must not exceed Voc"),
            ({"i_mp_ref": 11.2}, "Imp must not exceed Isc"),
            ({"stc_w": 500.0}, "STC power must agree"),
        ],
    )
    def test_rejects_missing_or_inconsistent_power(
        self, overrides: dict[str, object], message: str
    ) -> None:
        with pytest.raises(ValueError, match=message):
            module_input(**overrides)


class TestPVModuleSearch:
    """CEC lookup supports the filter fields available in module databases."""

    def test_search_filters_by_technology_power_dimensions_and_series_cells(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib, pvmodule

        modules = pd.DataFrame(
            {
                "Example_Solar_ES_430W": {
                    "Manufacturer": "Example Solar",
                    "Technology": "monoSi",
                    "STC": 430.0,
                    "Width": 1.04,
                    "Length": 1.72,
                    "N_s": 144,
                },
                "Example_Solar_ES_350W": {
                    "Manufacturer": "Example Solar",
                    "Technology": "multiSi",
                    "STC": 350.0,
                    "Width": 0.99,
                    "Length": 1.65,
                    "N_s": 72,
                },
            }
        )
        store = PVModuleStore(tmp_path / "pv_modules.json")
        monkeypatch.setattr(pvforecastpvlib, "_cec_modules", lambda: modules)
        monkeypatch.setattr(pvmodule, "get_pv_module_store", lambda: store)

        matches = pvmodule.search_pv_modules(
            technology="Mono-c-Si",
            min_power_w=400,
            max_power_w=450,
            min_width_m=1.0,
            max_width_m=1.1,
            min_length_m=1.7,
            max_length_m=1.8,
            min_n_s=140,
            max_n_s=150,
        )

        assert [match["identifier"] for match in matches] == ["Example_Solar_ES_430W"]

    def test_exact_lookup_prefers_packaged_entry_on_local_identifier_collision(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib, pvmodule

        identifier = "Example_Solar_ES_430W"
        modules = pd.DataFrame({identifier: {"Manufacturer": "Example Solar", "STC": 440.0}})
        store = PVModuleStore(tmp_path / "pv_modules.json")
        store.save(pv_module_entry(module_input(alpha_sc=None)))
        monkeypatch.setattr(pvforecastpvlib, "_cec_modules", lambda: modules)
        monkeypatch.setattr(pvmodule, "get_pv_module_store", lambda: store)

        match = get_pv_module_match(identifier)

        assert match == {
            "identifier": identifier,
            "manufacturer": "Example Solar",
            "rated_power_w": 440.0,
            "pvlib_ready": True,
            "source": "packaged",
        }

    def test_search_without_text_or_filters_has_no_results(self) -> None:
        from aeoz.prediction.pvmodule import search_pv_modules

        assert search_pv_modules() == []

    def test_search_accepts_manufacturer_initials_with_model_text(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib, pvmodule

        modules = pd.DataFrame(
            {
                "Canadian_Solar_CS_430W": {
                    "Manufacturer": "Canadian Solar",
                    "Technology": "monoSi",
                    "STC": 430.0,
                }
            }
        )
        store = PVModuleStore(tmp_path / "pv_modules.json")
        monkeypatch.setattr(pvforecastpvlib, "_cec_modules", lambda: modules)
        monkeypatch.setattr(pvmodule, "get_pv_module_store", lambda: store)

        matches = pvmodule.search_pv_modules("CS 430W")

        assert [match["identifier"] for match in matches] == ["Canadian_Solar_CS_430W"]

    def test_search_uses_packaged_modules_when_local_store_is_unreadable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib, pvmodule

        modules = pd.DataFrame(
            {
                "Example_Solar_ES_430W": {
                    "Manufacturer": "Example Solar",
                    "Technology": "monoSi",
                    "STC": 430.0,
                }
            }
        )
        store = PVModuleStore(tmp_path / "pv_modules.json")

        def unreadable_entries() -> list[object]:
            raise ValueError("Invalid local PV module file.")

        monkeypatch.setattr(pvforecastpvlib, "_cec_modules", lambda: modules)
        monkeypatch.setattr(pvmodule, "get_pv_module_store", lambda: store)
        monkeypatch.setattr(store, "entries", unreadable_entries)

        matches = pvmodule.search_pv_modules("Example Solar")

        assert [match["identifier"] for match in matches] == ["Example_Solar_ES_430W"]


class TestFitCECParameters:
    """CEC model derivation from complete datasheet values."""

    def test_fit_maps_technology_and_coefficients(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pvlib.ivtools import sdm

        calls: list[tuple[object, ...]] = []

        def fake_fit(*args: object) -> tuple[float, ...]:
            calls.append(args)
            return (10.4, 1e-10, 0.2, 800.0, 1.8, 0.0)

        monkeypatch.setattr(sdm, "fit_cec_sam", fake_fit)
        module = module_input(alpha_sc=0.04, alpha_sc_unit="%/C")
        parameters, error = fit_cec_parameters(module)
        assert error is None
        assert parameters is not None and parameters["R_s"] == 0.2
        assert calls[0][0] == "monoSi"
        assert calls[0][5] == pytest.approx(0.0044)

    def test_missing_values_leave_entry_usable_for_peak_power(self) -> None:
        entry = pv_module_entry(module_input(alpha_sc=None))
        assert entry.rated_power_w == 430.0
        assert not entry.pvlib_ready
        assert "alpha_sc" in (entry.fit_error or "")

    def test_fit_failure_leaves_entry_usable_for_peak_power(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from pvlib.ivtools import sdm

        def fail_fit(*args: object) -> tuple[float, ...]:
            raise RuntimeError("could not converge")

        monkeypatch.setattr(sdm, "fit_cec_sam", fail_fit)
        entry = pv_module_entry(module_input())
        assert entry.rated_power_w == 430.0
        assert not entry.pvlib_ready
        assert "could not converge" in (entry.fit_error or "")

    def test_series_contains_fit_values_and_module_specs(self) -> None:
        entry = pv_module_entry(module_input(alpha_sc=None))
        entry.cec_parameters = {
            "I_L_ref": 10.4,
            "I_o_ref": 1e-10,
            "R_s": 0.2,
            "R_sh_ref": 800.0,
            "a_ref": 1.8,
            "Adjust": 0.0,
        }
        row = pv_module_series(
            entry, pd.Index(["Manufacturer", "Technology", "STC", "I_L_ref", "R_s"])
        )
        assert row["STC"] == 430.0
        assert row["I_L_ref"] == 10.4
        assert row["Manufacturer"] == "Example Solar"


class TestPVModuleStore:
    """Atomic persistence of server-local CEC entries."""

    def test_store_class_remains_available_from_pvmodule(self) -> None:
        from aeoz.prediction.pvmodule import PVModuleStore as CompatPVModuleStore

        assert CompatPVModuleStore is PVModuleStore

    def test_save_replace_and_delete(self, tmp_path: Path) -> None:
        store = PVModuleStore(tmp_path / "pv_modules.json")
        entry = pv_module_entry(module_input(alpha_sc=None))
        store.save(entry)
        assert store.get(entry.identifier).rated_power_w == 430.0
        with pytest.raises(ValueError, match="already exists"):
            store.save(entry)
        updated = pv_module_entry(module_input(alpha_sc=None, stc_w=429.0))
        store.save(updated, replace=True)
        assert store.get(updated.identifier).rated_power_w == 429.0
        assert store.delete(updated.identifier).rated_power_w == 429.0
        with pytest.raises(KeyError, match="was not found"):
            store.save(updated, replace=True, require_existing=True)
        assert store.entries() == []

    def test_unreadable_store_is_preserved(self, tmp_path: Path) -> None:
        path = tmp_path / "pv_modules.json"
        path.write_text("{broken", encoding="utf-8")
        store = PVModuleStore(path)
        with pytest.raises(ValueError, match="unreadable"):
            store.entries()
        assert path.read_text(encoding="utf-8") == "{broken"

    def test_store_document_round_trips_as_json(self, tmp_path: Path) -> None:
        store = PVModuleStore(tmp_path / "pv_modules.json")
        entry = pv_module_entry(module_input(alpha_sc=None))
        store.save(entry)
        payload = json.loads(store.path.read_text(encoding="utf-8"))
        assert payload["modules"][0]["cec_identifier"] == "Example_Solar_ES_430W"


class TestPVModuleForecastMerge:
    """The runtime CEC database keeps packaged models and adds ready local entries."""

    @pytest.fixture(autouse=True)
    def cec_databases(self) -> None:
        """Use the real merge function with a stub packaged database."""

    def test_ready_local_entry_is_merged_into_cec_modules(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib

        parameters = {
            "I_L_ref": 10.4,
            "I_o_ref": 1e-10,
            "R_s": 0.2,
            "R_sh_ref": 800.0,
            "a_ref": 1.8,
            "Adjust": 0.0,
        }
        module = module_input()
        entry = PVModuleEntry.model_validate(
            {
                **module.model_dump(),
                "cec_identifier": module.identifier,
                "cec_parameters": parameters,
            }
        )
        store = PVModuleStore(tmp_path / "pv_modules.json")
        store.save(entry)
        columns = pd.DataFrame(
            {
                "Packaged_Module": {
                    "Manufacturer": "Packaged",
                    "STC": 300.0,
                    "R_s": 0.1,
                }
            },
            dtype=object,
        )
        monkeypatch.setattr(pvforecastpvlib, "_load_cec_database", lambda _path: columns)
        monkeypatch.setattr(pvforecastpvlib, "_cec_modules_path", lambda: tmp_path / "cec.pkl")
        monkeypatch.setattr(pvforecastpvlib, "get_pv_module_store", lambda: store)

        modules = pvforecastpvlib._cec_modules()

        assert modules["Packaged_Module"]["STC"] == 300.0
        assert modules[entry.identifier]["STC"] == 430.0
        assert modules[entry.identifier]["R_s"] == 0.2

    def test_unreadable_local_store_keeps_packaged_cec_modules(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from aeoz.prediction import pvforecastpvlib

        packaged = pd.DataFrame(
            {
                "Packaged_Module": {
                    "Manufacturer": "Packaged",
                    "STC": 300.0,
                    "R_s": 0.1,
                }
            },
            dtype=object,
        )
        store = PVModuleStore(tmp_path / "pv_modules.json")

        def unreadable_entries() -> list[PVModuleEntry]:
            raise ValueError("Invalid local PV module file.")

        monkeypatch.setattr(pvforecastpvlib, "_load_cec_database", lambda _path: packaged)
        monkeypatch.setattr(pvforecastpvlib, "_cec_modules_path", lambda: tmp_path / "cec.pkl")
        monkeypatch.setattr(pvforecastpvlib, "get_pv_module_store", lambda: store)
        monkeypatch.setattr(store, "entries", unreadable_entries)

        modules = pvforecastpvlib._cec_modules()

        assert modules.equals(packaged)


class TestPVModuleIssueValidation:
    """Contribution issue bodies must contain validated, fit-ready module data."""

    def test_issue_body_requires_fit_ready_module(self) -> None:
        validate = runpy.run_path("scripts/validate_pv_module_issue.py")[
            "validate_pv_module_issue_body"
        ]
        body = (
            "### Module data (JSON)\n\n```json\n"
            + json.dumps(module_input(alpha_sc=None).model_dump(mode="json"))
            + "\n```\n\n### Notes for maintainers\n\nnone"
        )
        valid, message = validate(body)
        assert not valid
        assert "alpha_sc" in message

    def test_issue_body_reports_success_when_fit_succeeds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from pvlib.ivtools import sdm

        validate = runpy.run_path("scripts/validate_pv_module_issue.py")[
            "validate_pv_module_issue_body"
        ]
        monkeypatch.setattr(sdm, "fit_cec_sam", lambda *args: (10.4, 1e-10, 0.2, 800.0, 1.8, 0.0))
        body = (
            "### Module data (JSON)\n\n```json\n"
            + json.dumps(module_input().model_dump(mode="json"))
            + "\n```"
        )
        valid, message = validate(body)
        assert valid
        assert "Example_Solar_ES_430W" in message
