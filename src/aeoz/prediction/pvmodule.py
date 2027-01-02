"""PV module input, CEC conversion and lookup."""

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Literal

import numpy as np
import pandas as pd
from loguru import logger

from aeoz.core.pydantic import BaseModel, ConfigDict, Field, model_validator
from aeoz.prediction.pvmodulesstore import (
    PVModuleStore,
)
from aeoz.prediction.pvmodulesstore import get_pv_module_store as _get_pv_module_store

CEC_TECHNOLOGY = Literal["Mono-c-Si", "Multi-c-Si", "Poly-c-Si", "CIS", "CIGS", "CdTe", "Amorphous"]
_CEC_TECHNOLOGY_CODE = {
    "Mono-c-Si": "monoSi",
    "Multi-c-Si": "multiSi",
    "Poly-c-Si": "polySi",
    "CIS": "cis",
    "CIGS": "cigs",
    "CdTe": "cdte",
    "Amorphous": "amorphous",
}
_CEC_CODE_TECHNOLOGY = {value.casefold(): key for key, value in _CEC_TECHNOLOGY_CODE.items()}
_CEC_NAME_TRANSLATION = str.maketrans({character: "_" for character in ' -.()[]:+/",'})
_CEC_IDENTIFIER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{0,159}")
_MODULE_POWER_SUFFIX = re.compile(r"(?:[_ -]?\d{3,4}\s?W)$", re.IGNORECASE)


def cec_module_identifier(manufacturer: str, model: str) -> str:
    """Return a CEC-style identifier for a manufacturer and full module model.

    pvlib normalizes CEC source names by replacing spaces and selected punctuation with
    underscores. AEOZ uses the same mapping for local names and joins the manufacturer and model
    with one underscore.

    Args:
        manufacturer: Module manufacturer.
        model: Full module model including any power-class suffix.

    Returns:
        The CEC database identifier.

    Raises:
        ValueError: If either part is empty or the normalized identifier is invalid.
    """
    manufacturer_part = manufacturer.strip().translate(_CEC_NAME_TRANSLATION)
    model_part = model.strip().translate(_CEC_NAME_TRANSLATION)
    identifier = f"{manufacturer_part}_{model_part}"
    if not manufacturer_part.strip("_") or not model_part.strip("_"):
        raise ValueError("Enter both the module manufacturer and model.")
    if not _CEC_IDENTIFIER_PATTERN.fullmatch(identifier):
        raise ValueError(
            "The manufacturer and model must use letters, digits, spaces, and CEC punctuation."
        )
    return identifier


class PVModuleInput(BaseModel):
    """Datasheet values and provenance supplied for one PV module."""

    model_config = ConfigDict(extra="forbid")

    manufacturer: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=120)
    technology: CEC_TECHNOLOGY
    bifacial: bool = False
    stc_w: float | None = Field(default=None, gt=0, le=2000, allow_inf_nan=False)
    v_oc_ref: float | None = Field(default=None, gt=0, le=250, allow_inf_nan=False)
    i_sc_ref: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    v_mp_ref: float | None = Field(default=None, gt=0, le=250, allow_inf_nan=False)
    i_mp_ref: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    alpha_sc: float | None = Field(default=None, allow_inf_nan=False)
    alpha_sc_unit: Literal["A/C", "%/C"] = "A/C"
    beta_oc: float | None = Field(default=None, allow_inf_nan=False)
    beta_oc_unit: Literal["V/C", "%/C"] = "V/C"
    gamma_pmp: float | None = Field(default=None, allow_inf_nan=False)
    t_noct: float | None = Field(default=None, gt=0, le=100, allow_inf_nan=False)
    n_s: int | None = Field(default=None, gt=0, le=500)
    length_m: float | None = Field(default=None, gt=0, le=10, allow_inf_nan=False)
    width_m: float | None = Field(default=None, gt=0, le=10, allow_inf_nan=False)
    source_description: str = Field(min_length=1, max_length=500)
    source_url: str | None = Field(default=None, max_length=2048)
    datasheet_revision: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def validate_cec_identifier(self) -> "PVModuleInput":
        """Reject values that cannot form a CEC-style identifier at input validation time."""
        cec_module_identifier(self.manufacturer, self.model)
        return self

    @model_validator(mode="after")
    def validate_physical_values(self) -> "PVModuleInput":
        """Check available STC values and require a usable rated power."""
        if self.stc_w is None and (self.v_mp_ref is None or self.i_mp_ref is None):
            raise ValueError("Enter STC power or both Vmp and Imp to calculate module power.")
        if self.v_mp_ref is not None and self.v_oc_ref is not None:
            if self.v_mp_ref > self.v_oc_ref:
                raise ValueError("Vmp must not exceed Voc.")
        if self.i_mp_ref is not None and self.i_sc_ref is not None:
            if self.i_mp_ref > self.i_sc_ref:
                raise ValueError("Imp must not exceed Isc.")
        if self.stc_w is not None and self.v_mp_ref is not None and self.i_mp_ref is not None:
            calculated = self.v_mp_ref * self.i_mp_ref
            if abs(self.stc_w - calculated) / self.stc_w > 0.03:
                raise ValueError("STC power must agree with Vmp × Imp within 3%.")
        if self.stc_w is None and self.v_mp_ref is not None and self.i_mp_ref is not None:
            if self.v_mp_ref * self.i_mp_ref > 2000:
                raise ValueError("Module rated power must not exceed 2000 W.")
        return self

    @property
    def rated_power_w(self) -> float:
        """Rated module power in watts, from STC or the maximum-power point."""
        if self.stc_w is not None:
            return self.stc_w
        if self.v_mp_ref is None or self.i_mp_ref is None:
            raise ValueError("STC power or both Vmp and Imp are required.")
        return self.v_mp_ref * self.i_mp_ref

    @property
    def normalized_alpha_sc(self) -> float | None:
        """Short-circuit current coefficient in A/°C."""
        if self.alpha_sc is None:
            return None
        if self.alpha_sc_unit == "%/C":
            if self.i_sc_ref is None:
                return None
            return self.alpha_sc / 100.0 * self.i_sc_ref
        return self.alpha_sc

    @property
    def normalized_beta_oc(self) -> float | None:
        """Open-circuit voltage coefficient in V/°C."""
        if self.beta_oc is None:
            return None
        if self.beta_oc_unit == "%/C":
            if self.v_oc_ref is None:
                return None
            return self.beta_oc / 100.0 * self.v_oc_ref
        return self.beta_oc

    @property
    def identifier(self) -> str:
        """CEC-style identifier derived from manufacturer and full model name."""
        return cec_module_identifier(self.manufacturer, self.model)


class PVModuleEntry(PVModuleInput):
    """A local PV module entry and its derived CEC single-diode parameters."""

    cec_identifier: str
    cec_parameters: dict[str, float] | None = None
    fit_error: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_identifier(self) -> "PVModuleEntry":
        """Keep the persisted key consistent with its manufacturer and model."""
        if self.cec_identifier != self.identifier:
            raise ValueError("The stored CEC identifier does not match manufacturer and model.")
        if self.cec_parameters is not None:
            required = {"I_L_ref", "I_o_ref", "R_s", "R_sh_ref", "a_ref", "Adjust"}
            if set(self.cec_parameters) != required:
                raise ValueError("The stored CEC parameters are incomplete or unexpected.")
            if not all(np.isfinite(value) for value in self.cec_parameters.values()):
                raise ValueError("The stored CEC parameters contain a non-finite value.")
            if any(
                self.cec_parameters[key] <= 0
                for key in ("I_L_ref", "I_o_ref", "R_s", "R_sh_ref", "a_ref")
            ):
                raise ValueError("The stored CEC model contains a non-positive physical value.")
        return self

    @property
    def pvlib_ready(self) -> bool:
        """Whether the record contains a complete derived CEC model."""
        return self.cec_parameters is not None


class PVModuleMatch(BaseModel):
    """Compact search result for a packaged or local PV module."""

    identifier: str
    manufacturer: str | None = None
    rated_power_w: float | None = None
    pvlib_ready: bool
    source: Literal["packaged", "local"]


class PVModuleSearchOptions(BaseModel):
    """Available dimension and CEC series-cell values for module search filters."""

    width_m: list[float]
    length_m: list[float]
    cells_in_series: list[int]


def fit_cec_parameters(module: PVModuleInput) -> tuple[dict[str, float] | None, str | None]:
    """Fit CEC parameters when the required datasheet values are present.

    Args:
        module: Validated user-supplied module values.

    Returns:
        The derived CEC model parameters and no error, or no parameters with an explanation.
    """
    values = {
        "Vmp": module.v_mp_ref,
        "Imp": module.i_mp_ref,
        "Voc": module.v_oc_ref,
        "Isc": module.i_sc_ref,
        "alpha_sc": module.normalized_alpha_sc,
        "beta_oc": module.normalized_beta_oc,
        "gamma_pmp": module.gamma_pmp,
        "number of cells in series": module.n_s,
    }
    missing = [name for name, value in values.items() if value is None]
    if missing:
        return None, "Missing values needed to fit the CEC model: " + ", ".join(missing) + "."
    if (
        module.v_mp_ref is None
        or module.i_mp_ref is None
        or module.v_oc_ref is None
        or module.i_sc_ref is None
        or module.normalized_alpha_sc is None
        or module.normalized_beta_oc is None
        or module.gamma_pmp is None
        or module.n_s is None
    ):
        return None, "Missing values needed to fit the CEC model."
    celltype = _CEC_TECHNOLOGY_CODE[module.technology]
    try:
        from pvlib.ivtools.sdm import fit_cec_sam

        fitted = fit_cec_sam(
            celltype,
            float(module.v_mp_ref),
            float(module.i_mp_ref),
            float(module.v_oc_ref),
            float(module.i_sc_ref),
            float(module.normalized_alpha_sc),
            float(module.normalized_beta_oc),
            float(module.gamma_pmp),
            int(module.n_s),
        )
    except (ImportError, RuntimeError, ValueError) as exc:
        return None, f"CEC parameter fitting failed: {exc}"
    keys = ("I_L_ref", "I_o_ref", "R_s", "R_sh_ref", "a_ref", "Adjust")
    if len(fitted) != len(keys):
        return None, "CEC parameter fitting returned an unexpected number of values."
    parameters = {key: float(value) for key, value in zip(keys, fitted, strict=True)}
    if not all(np.isfinite(value) for value in parameters.values()):
        return None, "CEC parameter fitting returned a non-finite value."
    if any(parameters[key] <= 0 for key in ("I_L_ref", "I_o_ref", "R_s", "R_sh_ref", "a_ref")):
        return None, "CEC parameter fitting returned a non-positive physical parameter."
    return parameters, None


def pv_module_entry(module: PVModuleInput) -> PVModuleEntry:
    """Create a stored entry, retaining peak-power data if CEC fitting is incomplete or fails."""
    parameters, error = fit_cec_parameters(module)
    return PVModuleEntry(
        **module.model_dump(),
        cec_identifier=module.identifier,
        cec_parameters=parameters,
        fit_error=error,
    )


def pv_module_series(module: PVModuleEntry, columns: pd.Index) -> pd.Series:
    """Return the CEC database row for a ready local module."""
    if module.cec_parameters is None:
        raise ValueError(f"PV module '{module.identifier}' has no usable CEC model.")
    values: dict[str, Any] = {
        "Manufacturer": module.manufacturer,
        "Technology": module.technology,
        "Bifacial": int(module.bifacial),
        "STC": module.rated_power_w,
        "N_s": module.n_s,
        "I_sc_ref": module.i_sc_ref,
        "V_oc_ref": module.v_oc_ref,
        "I_mp_ref": module.i_mp_ref,
        "V_mp_ref": module.v_mp_ref,
        "alpha_sc": module.normalized_alpha_sc,
        "beta_oc": module.normalized_beta_oc,
        "gamma_pmp": module.gamma_pmp,
        "T_NOCT": module.t_noct,
        "Length": module.length_m,
        "Width": module.width_m,
        "Version": "AEOZ local",
        **module.cec_parameters,
    }
    if module.length_m is not None and module.width_m is not None:
        values["A_c"] = module.length_m * module.width_m
    row = pd.Series(np.nan, index=columns, dtype=object)
    for key, value in values.items():
        if key in row.index and value is not None:
            row[key] = value
    return row


def get_pv_module_store() -> PVModuleStore:
    """Return the configured local module store.

    This compatibility export keeps existing imports working; new storage code belongs in
    ``aeoz.prediction.pvmodulesstore``.
    """
    return _get_pv_module_store()


@dataclass(frozen=True)
class _PVModuleSearchRecord:
    """CEC values used to filter one module search result."""

    identifier: str
    rated_power_w: float | None
    pvlib_ready: bool
    source: str
    manufacturer: str | None
    technology: str | None
    width_m: float | None
    length_m: float | None
    n_s: int | None


def _search_number(series: pd.Series, field: str) -> float | None:
    """Return a finite numeric CEC field or None when it is unavailable."""
    value = series.get(field)
    if value is None or pd.isna(value):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if np.isfinite(number) else None


def _in_search_range(value: float | None, minimum: float | None, maximum: float | None) -> bool:
    """Whether an available value satisfies the requested inclusive range."""
    if minimum is None and maximum is None:
        return True
    return (
        value is not None
        and (minimum is None or value >= minimum)
        and (maximum is None or value <= maximum)
    )


def search_pv_modules(
    query: str = "",
    limit: int = 20,
    *,
    technology: str | None = None,
    min_power_w: float | None = None,
    max_power_w: float | None = None,
    min_width_m: float | None = None,
    max_width_m: float | None = None,
    min_length_m: float | None = None,
    max_length_m: float | None = None,
    min_n_s: int | None = None,
    max_n_s: int | None = None,
) -> list[dict[str, Any]]:
    """Search packaged and local CEC modules by normalized name and power-class variants.

    Args:
        query: Optional manufacturer or model text.
        limit: Maximum number of matches.
        technology: Optional CEC technology name.
        min_power_w: Inclusive lower bound for rated power in watts.
        max_power_w: Inclusive upper bound for rated power in watts.
        min_width_m: Inclusive lower bound for module width in meters.
        max_width_m: Inclusive upper bound for module width in meters.
        min_length_m: Inclusive lower bound for module length in meters.
        max_length_m: Inclusive upper bound for module length in meters.
        min_n_s: Inclusive lower bound for cells in series.
        max_n_s: Inclusive upper bound for cells in series.

    Returns:
        Matches sorted by search relevance, each with its rating and pvlib eligibility.
    """
    from aeoz.prediction.pvforecastpvlib import _cec_modules

    normalized_query = re.sub(r"[^a-z0-9]+", "", query.casefold())
    has_filters = any(
        value is not None
        for value in (
            technology,
            min_power_w,
            max_power_w,
            min_width_m,
            max_width_m,
            min_length_m,
            max_length_m,
            min_n_s,
            max_n_s,
        )
    )
    if not normalized_query and not has_filters:
        return []
    query_without_power = _MODULE_POWER_SUFFIX.sub("", query.casefold()).replace(" ", "")
    records: dict[str, _PVModuleSearchRecord] = {}
    for identifier, series in _cec_modules().items():
        manufacturer = series.get("Manufacturer")
        technology_value = series.get("Technology")
        if technology_value is not None and not pd.isna(technology_value):
            technology_value = _CEC_CODE_TECHNOLOGY.get(
                str(technology_value).casefold(), str(technology_value)
            )
        n_s = _search_number(series, "N_s")
        records[str(identifier)] = _PVModuleSearchRecord(
            identifier=str(identifier),
            rated_power_w=_search_number(series, "STC"),
            pvlib_ready=True,
            source="packaged",
            manufacturer=None
            if manufacturer is None or pd.isna(manufacturer)
            else str(manufacturer),
            technology=None if technology_value is None else str(technology_value),
            width_m=_search_number(series, "Width"),
            length_m=_search_number(series, "Length"),
            n_s=None if n_s is None else int(n_s),
        )
    try:
        local_entries = get_pv_module_store().entries()
    except (OSError, ValueError) as exc:
        logger.warning(f"Local PV module extension could not be searched: {exc}")
        local_entries = []
    for entry in local_entries:
        records.setdefault(
            entry.identifier,
            _PVModuleSearchRecord(
                identifier=entry.identifier,
                rated_power_w=entry.rated_power_w,
                pvlib_ready=entry.pvlib_ready,
                source="local",
                manufacturer=entry.manufacturer,
                technology=entry.technology,
                width_m=entry.width_m,
                length_m=entry.length_m,
                n_s=entry.n_s,
            ),
        )
    matches: list[tuple[float, dict[str, Any]]] = []
    for record in records.values():
        if technology is not None and record.technology != technology:
            continue
        if not _in_search_range(record.rated_power_w, min_power_w, max_power_w):
            continue
        if not _in_search_range(record.width_m, min_width_m, max_width_m):
            continue
        if not _in_search_range(record.length_m, min_length_m, max_length_m):
            continue
        if not _in_search_range(
            None if record.n_s is None else float(record.n_s),
            None if min_n_s is None else float(min_n_s),
            None if max_n_s is None else float(max_n_s),
        ):
            continue
        candidate = re.sub(r"[^a-z0-9]+", "", record.identifier.casefold())
        candidate_without_power = _MODULE_POWER_SUFFIX.sub(
            "", record.identifier.casefold()
        ).replace("_", "")
        abbreviation_candidate = ""
        if record.manufacturer:
            manufacturer_words = re.findall(r"[a-z0-9]+", record.manufacturer.casefold())
            manufacturer_name = "".join(manufacturer_words)
            if candidate.startswith(manufacturer_name):
                manufacturer_initials = "".join(word[0] for word in manufacturer_words)
                model_name = candidate[len(manufacturer_name) :]
                abbreviation_candidate = manufacturer_initials + model_name
        if normalized_query:
            score = max(
                SequenceMatcher(None, normalized_query, candidate).ratio(),
                SequenceMatcher(None, query_without_power, candidate_without_power).ratio(),
                SequenceMatcher(None, normalized_query, abbreviation_candidate).ratio(),
            )
            if normalized_query in candidate or (
                abbreviation_candidate and normalized_query in abbreviation_candidate
            ):
                score = max(score, 0.8)
            if score < 0.25:
                continue
        else:
            score = 0.0
        matches.append(
            (
                score,
                {
                    "identifier": record.identifier,
                    "manufacturer": record.manufacturer,
                    "rated_power_w": record.rated_power_w,
                    "pvlib_ready": record.pvlib_ready,
                    "source": record.source,
                },
            )
        )
    matches.sort(key=lambda result: (-result[0], result[1]["identifier"].casefold()))
    return [result for _, result in matches[:limit]]


def pv_module_search_options() -> PVModuleSearchOptions:
    """Return distinct module dimensions and series-cell values available for filtering.

    Packaged modules take precedence over local entries with the same CEC identifier, matching
    module search and forecast behavior.
    """
    from aeoz.prediction.pvforecastpvlib import _cec_modules

    modules = _cec_modules()
    widths: set[float] = set()
    lengths: set[float] = set()
    cells_in_series: set[int] = set()
    for _, series in modules.items():
        width = _search_number(series, "Width")
        length = _search_number(series, "Length")
        cell_count = _search_number(series, "N_s")
        if width is not None:
            widths.add(width)
        if length is not None:
            lengths.add(length)
        if cell_count is not None:
            cells_in_series.add(int(cell_count))

    try:
        local_entries = get_pv_module_store().entries()
    except (OSError, ValueError) as exc:
        logger.warning(f"Local PV module extension could not provide filter options: {exc}")
        local_entries = []
    for entry in local_entries:
        if entry.identifier in modules.columns:
            continue
        if entry.width_m is not None:
            widths.add(entry.width_m)
        if entry.length_m is not None:
            lengths.add(entry.length_m)
        if entry.n_s is not None:
            cells_in_series.add(entry.n_s)

    return PVModuleSearchOptions(
        width_m=sorted(widths),
        length_m=sorted(lengths),
        cells_in_series=sorted(cells_in_series),
    )


def get_pv_module_match(identifier: str) -> dict[str, Any] | None:
    """Return one packaged or local module summary by its CEC identifier.

    Packaged modules take precedence over a local entry with the same identifier, matching the
    model used by PV forecasts and by module search.
    """
    from aeoz.prediction.pvforecastpvlib import _cec_modules

    modules = _cec_modules()
    if identifier in modules.columns:
        series = modules[identifier]
        power = series.get("STC")
        manufacturer = series.get("Manufacturer")
        if pd.isna(power):
            power = None
        if pd.isna(manufacturer):
            manufacturer = None
        return {
            "identifier": identifier,
            "manufacturer": None if manufacturer is None else str(manufacturer),
            "rated_power_w": None if power is None else float(power),
            "pvlib_ready": True,
            "source": "packaged",
        }
    try:
        entry = get_pv_module_store().get(identifier)
    except KeyError:
        return None
    return {
        "identifier": entry.identifier,
        "manufacturer": entry.manufacturer,
        "rated_power_w": entry.rated_power_w,
        "pvlib_ready": entry.pvlib_ready,
        "source": "local",
    }
