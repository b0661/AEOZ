"""Geographic coordinates shared by the AEOZ application and the AEOZdash setup wizard."""

import math
from typing import Any, TypedDict


class LocationCoordinates(TypedDict):
    """A complete location in decimal degrees."""

    latitude: float
    longitude: float


# WGS84 bounds published for the Bavarian WMTS orthophoto layer ``by_dop``.
BAVARIA_AERIAL_BOUNDS = (
    47.248466288051446,
    8.945107890491915,
    50.57987000589413,
    13.90891310401004,
)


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


def is_bavaria_aerial_covered(latitude: Any, longitude: Any) -> bool:
    """Check whether coordinates fall within Bavaria's published orthophoto bounds.

    Args:
        latitude: WGS84 latitude in decimal degrees.
        longitude: WGS84 longitude in decimal degrees.

    Returns:
        Whether the point lies inside the layer's published WGS84 bounding box.
    """
    lat, lon = coordinates(latitude, longitude)
    south, west, north, east = BAVARIA_AERIAL_BOUNDS
    return south <= lat <= north and west <= lon <= east
