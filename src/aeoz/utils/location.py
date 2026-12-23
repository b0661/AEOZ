"""Geographic coordinates shared by the AEOZ application and the AEOZdash setup wizard."""

import math
from typing import Any

# FastAPI answers with this type; Pydantic needs the TypedDict of typing_extensions before 3.12.
from typing_extensions import TypedDict


class LocationCoordinates(TypedDict):
    """A complete location in decimal degrees."""

    latitude: float
    longitude: float


def coordinates(latitude: Any, longitude: Any) -> tuple[float, float]:
    """Check geographic coordinates from an external service or a request.

    Args:
        latitude: Latitude in decimal degrees, north positive.
        longitude: Longitude in decimal degrees, east positive.

    Returns:
        The latitude and longitude as numbers.

    Raises:
        ValueError: A coordinate is no finite number in its range, or a boolean.
        TypeError: A coordinate is no number and no text.
    """
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise ValueError("Invalid coordinates")
    lat, lon = float(latitude), float(longitude)
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not (-90 <= lat <= 90 and -180 <= lon <= 180)
    ):
        raise ValueError("Invalid coordinates")
    return lat, lon
