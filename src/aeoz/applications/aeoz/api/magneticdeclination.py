"""Magnetic declination endpoint provided by the AEOZ location API."""

import math
from typing import Annotated

import requests
from fastapi import APIRouter, Query

from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.core.cache import cache_in_file, cache_save
from aeoz.core.pydantic import PydanticBaseModel

router = APIRouter(prefix="/v1/location", tags=["location"])

NOAA_DECLINATION_URL = "https://www.ngdc.noaa.gov/geomag-web/calculators/calculateDeclination"
NOAA_DECLINATION_KEY = "zNEw7"


class MagneticDeclination(PydanticBaseModel):
    """Magnetic declination at a WGS84 coordinate, in degrees east-positive."""

    declination: float


@router.get("/magnetic-declination", response_model=MagneticDeclination)
def get_magnetic_declination(
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
) -> MagneticDeclination:
    """Return NOAA magnetic declination, cached by the AEOZ application.

    Args:
        latitude: WGS84 latitude in decimal degrees.
        longitude: WGS84 longitude in decimal degrees.

    Returns:
        Magnetic declination in degrees, east-positive.

    Raises:
        EOSProblem: NOAA could not provide a valid declination value.
    """
    try:
        declination = _noaa_magnetic_declination(latitude, longitude)
    except (KeyError, TypeError, ValueError, OverflowError, requests.RequestException) as exc:
        raise EOSProblem(
            status=502,
            title="Magnetic declination unavailable",
            detail="NOAA could not provide magnetic declination for this location.",
            cause=exc,
        ) from exc
    cache_save()
    return MagneticDeclination(declination=declination)


@cache_in_file(with_ttl="1 day")
def _noaa_magnetic_declination(latitude: float, longitude: float) -> float:
    """Fetch and validate NOAA WMM declination for one coordinate pair."""
    params: dict[str, str | float] = {
        "lat1": latitude,
        "lon1": longitude,
        "key": NOAA_DECLINATION_KEY,
        "resultFormat": "json",
    }
    response = requests.get(
        NOAA_DECLINATION_URL,
        params=params,
        timeout=10,
    )
    response.raise_for_status()
    payload = response.json()
    results = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        raise ValueError("NOAA returned no declination value.")
    declination = float(results[0]["declination"])
    if not math.isfinite(declination) or not -180 <= declination <= 180:
        raise ValueError("NOAA returned an invalid declination value.")
    return declination
