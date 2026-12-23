"""Read-only Home Assistant suggestions for the setup of the AEOZ application."""

import requests
from fastapi import APIRouter, Response

from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.config.homeassistantaccess import homeassistant_api
from aeoz.core.coreabc import get_config
from aeoz.utils.location import LocationCoordinates, coordinates

router = APIRouter(prefix="/v1/homeassistant", tags=["homeassistant"])


@router.get(
    "/location",
    summary="Preview the Home Assistant location",
    responses={
        502: {"description": "Home Assistant did not provide valid coordinates"},
        503: {"description": "Home Assistant access is not configured"},
    },
)
def get_homeassistant_location(response: Response) -> LocationCoordinates:
    """Preview the home coordinates from Home Assistant without changing the configuration.

    Uses the configured Home Assistant access or the add-on Supervisor, even when
    the measurement adapter is inactive. Only the two coordinates are returned.
    """
    settings = get_config().adapter.homeassistant
    try:
        base_url, headers = homeassistant_api(settings, "adapter.homeassistant")
    except RuntimeError as exc:
        raise EOSProblem(
            status=503,
            title="Home Assistant access unavailable",
            detail="Configure Home Assistant access or run the AEOZ application as an add-on.",
        ) from exc

    try:
        result = requests.get(
            f"{base_url}/config", headers=headers, timeout=5, allow_redirects=False
        )
        if result.status_code != 200:
            raise ValueError("Home Assistant configuration unavailable")
        payload = result.json()
        if not isinstance(payload, dict):
            raise ValueError("Invalid Home Assistant configuration")
        lat, lon = coordinates(payload.get("latitude"), payload.get("longitude"))
    except (requests.RequestException, ValueError, TypeError, OverflowError) as exc:
        # The URL, headers and response may contain credentials or private home data.
        raise EOSProblem(
            status=502,
            title="Home Assistant location unavailable",
            detail="Could not read valid home coordinates from Home Assistant.",
        ) from exc

    response.headers["Cache-Control"] = "no-store"
    return {"latitude": lat, "longitude": lon}
