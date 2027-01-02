"""REST API for PVLib's CEC model lists and local PV module entries."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Query, status

from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.prediction.pvforecastpvlib import _cec_inverters, _cec_modules
from aeoz.prediction.pvmodule import (
    PVModuleEntry,
    PVModuleInput,
    PVModuleMatch,
    PVModuleSearchOptions,
    get_pv_module_match,
    pv_module_entry,
    pv_module_search_options,
    search_pv_modules,
)
from aeoz.prediction.pvmodulesstore import get_pv_module_store

router = APIRouter(prefix="/v1/prediction/pvforecast/pvlib", tags=["prediction"])


@router.get("/modules", response_model=list[str])
def get_pvlib_modules() -> list[str]:
    """Return packaged and ready local CEC PV module names."""
    return _cec_modules().columns.tolist()


@router.get("/inverters", response_model=list[str])
def get_pvlib_inverters() -> list[str]:
    """Return CEC inverter names."""
    return _cec_inverters().columns.tolist()


@router.get("/modules/search", response_model=list[PVModuleMatch])
async def search_pvlib_modules(
    query: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    technology: Annotated[str | None, Query()] = None,
    min_power_w: Annotated[float | None, Query(ge=0, le=2000)] = None,
    max_power_w: Annotated[float | None, Query(ge=0, le=2000)] = None,
    min_width_m: Annotated[float | None, Query(ge=0, le=10)] = None,
    max_width_m: Annotated[float | None, Query(ge=0, le=10)] = None,
    min_length_m: Annotated[float | None, Query(ge=0, le=10)] = None,
    max_length_m: Annotated[float | None, Query(ge=0, le=10)] = None,
    min_n_s: Annotated[int | None, Query(ge=1, le=500)] = None,
    max_n_s: Annotated[int | None, Query(ge=1, le=500)] = None,
) -> list[PVModuleMatch]:
    """Search packaged and local modules by name, technology, power, dimensions and cells."""
    try:
        matches = await asyncio.to_thread(
            search_pv_modules,
            query,
            limit,
            technology=technology,
            min_power_w=min_power_w,
            max_power_w=max_power_w,
            min_width_m=min_width_m,
            max_width_m=max_width_m,
            min_length_m=min_length_m,
            max_length_m=max_length_m,
            min_n_s=min_n_s,
            max_n_s=max_n_s,
        )
    except ValueError as exc:
        raise EOSProblem(
            status=500,
            title="PV module search failed",
            detail=str(exc),
            cause=exc,
        ) from exc
    return [PVModuleMatch.model_validate(match) for match in matches]


@router.get("/modules/search/options", response_model=PVModuleSearchOptions)
async def get_pvlib_module_search_options() -> PVModuleSearchOptions:
    """Return available module dimensions and CEC series-cell values for search controls."""
    try:
        return await asyncio.to_thread(pv_module_search_options)
    except ValueError as exc:
        raise EOSProblem(
            status=500,
            title="PV module filter options failed",
            detail=str(exc),
            cause=exc,
        ) from exc


@router.get("/modules/local", response_model=list[PVModuleEntry])
async def get_local_pv_modules() -> list[PVModuleEntry]:
    """Return all module entries stored on this AEOZ application."""
    try:
        return await asyncio.to_thread(get_pv_module_store().entries)
    except ValueError as exc:
        raise EOSProblem(
            status=500,
            title="Local PV module retrieval failed",
            detail=str(exc),
            cause=exc,
        ) from exc


@router.get("/modules/{identifier}", response_model=PVModuleMatch)
async def get_pvlib_module(identifier: str) -> PVModuleMatch:
    """Return the rated power and eligibility of one packaged or local module."""
    try:
        match = await asyncio.to_thread(get_pv_module_match, identifier)
    except ValueError as exc:
        raise EOSProblem(
            status=500,
            title="PV module lookup failed",
            detail=str(exc),
            cause=exc,
        ) from exc
    if match is None:
        raise EOSProblem(
            status=404,
            title="PV module not found",
            detail=f"CEC module '{identifier}' was not found.",
        )
    return PVModuleMatch.model_validate(match)


@router.post("/modules/local", response_model=PVModuleEntry, status_code=status.HTTP_201_CREATED)
async def create_local_pv_module(module: PVModuleInput) -> PVModuleEntry:
    """Validate and save a local PV module entry."""
    store = get_pv_module_store()
    identifier = module.identifier
    cec_modules = await asyncio.to_thread(_cec_modules)
    if identifier in cec_modules.columns:
        raise EOSProblem(
            status=409,
            title="CEC module already exists",
            detail=f"A packaged CEC module named '{identifier}' is already available.",
        )
    entry = await asyncio.to_thread(pv_module_entry, module)
    try:
        await asyncio.to_thread(store.save, entry)
    except ValueError as exc:
        if "already exists" in str(exc):
            raise EOSProblem(
                status=409,
                title="Local PV module already exists",
                detail=f"A local module named '{identifier}' already exists; edit that entry instead.",
            ) from exc
        raise EOSProblem(
            status=500,
            title="Local PV module save failed",
            detail=str(exc),
            cause=exc,
        ) from exc
    except OSError as exc:
        raise EOSProblem(
            status=500,
            title="Local PV module save failed",
            detail=str(exc),
            cause=exc,
        ) from exc
    return entry


@router.put("/modules/local/{identifier}", response_model=PVModuleEntry)
async def update_local_pv_module(identifier: str, module: PVModuleInput) -> PVModuleEntry:
    """Replace a local module entry while keeping its CEC identifier stable."""
    store = get_pv_module_store()
    try:
        await asyncio.to_thread(store.get, identifier)
    except KeyError as exc:
        raise EOSProblem(status=404, title="Local PV module not found", detail=str(exc)) from exc
    if module.identifier != identifier:
        raise EOSProblem(
            status=422,
            title="PV module identifier changed",
            detail=(
                "Manufacturer and model form the CEC identifier. Delete this entry and add it "
                "again to change either value."
            ),
        )
    entry = await asyncio.to_thread(pv_module_entry, module)
    try:
        await asyncio.to_thread(store.save, entry, replace=True, require_existing=True)
    except KeyError as exc:
        raise EOSProblem(status=404, title="Local PV module not found", detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise EOSProblem(
            status=500,
            title="Local PV module update failed",
            detail=str(exc),
            cause=exc,
        ) from exc
    return entry


@router.delete("/modules/local/{identifier}", response_model=PVModuleEntry)
async def delete_local_pv_module(identifier: str) -> PVModuleEntry:
    """Delete one local module entry."""
    try:
        return await asyncio.to_thread(get_pv_module_store().delete, identifier)
    except KeyError as exc:
        raise EOSProblem(status=404, title="Local PV module not found", detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise EOSProblem(
            status=500,
            title="Local PV module deletion failed",
            detail=str(exc),
            cause=exc,
        ) from exc
