"""Place search of the AEOZdash setup wizard, by the geocoding API of Open-Meteo.

The wizard sends a search term to Open-Meteo only when the visitor asks for it, and shows the
places found with their coordinates. The visitor applies one of them; AEOZdash then sets both
coordinates through the AEOZ application. The search terms are not logged: they can name a home.
"""

import math
from typing import Any, TypedDict

import requests

#: Geocoding search of Open-Meteo.
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

#: Most places a search shows.
MAX_LOCATIONS = 10


class LocationServiceError(Exception):
    """The place search gave an answer that can not be used."""


class Location(TypedDict):
    """A place found, as the visitor sees it before applying it."""

    name: str
    latitude: float
    longitude: float


def coordinates(latitude: Any, longitude: Any) -> tuple[float, float]:
    """Check geographic coordinates from the place search or a request.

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


def search_locations(query: str, language: str) -> list[Location]:
    """Search places or postal codes at Open-Meteo.

    A place without a name or with invalid coordinates is left out. The name shown is the place
    with its municipality, districts and country, each named once; the municipality names the
    town of a district such as "Plagwitz".

    Args:
        query: The search term, 2 to 120 characters without the surrounding blanks.
        language: Language of the place names, an ISO 639 code.

    Returns:
        The places found, at most ``MAX_LOCATIONS``.

    Raises:
        ValueError: The search term is too short or too long; nothing was sent.
        requests.RequestException: Open-Meteo could not be reached or gave an error.
        LocationServiceError: The answer of Open-Meteo can not be read.
    """
    query = query.strip()
    if not 2 <= len(query) <= 120:
        raise ValueError("Search terms must contain 2 to 120 characters")
    response = requests.get(
        GEOCODING_URL,
        params={
            "name": query,
            "count": str(MAX_LOCATIONS),
            "language": language,
            "format": "json",
        },
        timeout=8,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise LocationServiceError("Invalid geocoding response") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
        raise LocationServiceError("Unexpected geocoding response")
    locations: list[Location] = []
    for item in payload.get("results", [])[:MAX_LOCATIONS]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        try:
            lat, lon = coordinates(item.get("latitude"), item.get("longitude"))
        except (TypeError, ValueError, OverflowError):
            continue
        label = ", ".join(
            dict.fromkeys(
                value
                # The municipality (admin4) names the town of a district such as "Plagwitz".
                for key in ("name", "admin4", "admin2", "admin1", "country")
                if isinstance((value := item.get(key)), str) and value
            )
        )
        locations.append({"name": label, "latitude": lat, "longitude": lon})
    return locations
