"""Look up free public roof orientation data for the location API."""

import math
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

import requests
from defusedxml import ElementTree as ET  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]
from fastapi import APIRouter, Query

from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.core.cache import cache_in_file, cache_save
from aeoz.core.pydantic import PydanticBaseModel
from aeoz.core.version import __version__

router = APIRouter(prefix="/v1/location", tags=["location"])

OSM_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
BAVARIA_LOD2_URL = "https://download1.bayernwolke.de/a/lod2/citygml/{east}_{north}.gml"
_ROOF_LOOKUP_SLOTS = threading.BoundedSemaphore(2)
_ROOF_LOOKUP_USER_AGENT = f"AEOZ/{__version__} (+https://github.com/b0661/AEOZ)"


class RoofLookupError(Exception):
    """A roof orientation source could not provide usable data."""


class RoofDataCandidate(PydanticBaseModel):
    """Public roof candidate returned by a roof data source."""

    name: str
    azimuth: float | None
    tilt: float | None
    source: Literal["Bavaria LoD2", "OpenStreetMap"]
    geometry: list[list[float]] | list[list[list[float]]]
    model_type: Literal["citygml", "orientation-schematic", "outline"]


@router.get("/roof-data", response_model=list[RoofDataCandidate])
def get_roof_data(
    latitude: Annotated[float, Query(ge=-90, le=90)],
    longitude: Annotated[float, Query(ge=-180, le=180)],
    source: Literal["bavaria", "osm"],
    force_update: bool = False,
) -> list[RoofDataCandidate]:
    """Return nearby roof candidates, cached by the AEOZ application.

    Args:
        latitude: WGS84 latitude in decimal degrees.
        longitude: WGS84 longitude in decimal degrees.
        source: Public roof data source.
        force_update: Whether to bypass a valid cached result.

    Returns:
        Candidate roof faces with available geometry and orientation values.

    Raises:
        EOSProblem: Coordinates are outside source coverage or the public source failed.
    """
    lookup = search_bavaria_roofs if source == "bavaria" else search_osm_roofs
    try:
        candidates = lookup(latitude, longitude, force_update=force_update)
    except ValueError as exc:
        raise EOSProblem(status=400, title="Invalid location", detail=str(exc)) from exc
    except (requests.RequestException, RoofLookupError) as exc:
        raise EOSProblem(
            status=502,
            title="Roof data unavailable",
            detail="The selected public roof data source could not provide roof data.",
            cause=exc,
        ) from exc
    cache_save()
    return [RoofDataCandidate.model_validate(candidate) for candidate in candidates]


@contextmanager
def _roof_lookup_slot() -> Iterator[None]:
    """Limit concurrent external roof lookups so slow public sources cannot exhaust workers."""
    if not _ROOF_LOOKUP_SLOTS.acquire(blocking=False):
        raise RoofLookupError("Another roof lookup is already running. Try again shortly.")
    try:
        yield
    finally:
        _ROOF_LOOKUP_SLOTS.release()


def _coordinates(latitude: Any, longitude: Any) -> tuple[float, float]:
    """Validate WGS84 coordinates and return latitude and longitude."""
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Enter a latitude and longitude") from exc
    if (
        not math.isfinite(lat)
        or not math.isfinite(lon)
        or not -90 <= lat <= 90
        or not -180 <= lon <= 180
    ):
        raise ValueError("Invalid latitude or longitude")
    return lat, lon


def search_osm_roofs(
    latitude: Any, longitude: Any, *, force_update: bool = False
) -> list[dict[str, Any]]:
    """Find nearby OSM buildings with roof orientation tags.

    Args:
        latitude: WGS84 latitude in decimal degrees.
        longitude: WGS84 longitude in decimal degrees.
        force_update: Whether to bypass a valid cached result.

    Returns:
        Nearby tagged buildings with available azimuth and tilt values.

    Raises:
        ValueError: Coordinates are invalid.
        requests.RequestException: Overpass could not be reached.
        RoofLookupError: The response could not be interpreted.
    """
    lat, lon = _coordinates(latitude, longitude)
    return _search_osm_roofs_cached(lat, lon, force_update=force_update)


@cache_in_file(with_ttl="1 day")
def _search_osm_roofs_cached(
    lat: float, lon: float, force_update: bool = False
) -> list[dict[str, Any]]:
    """Fetch tagged OSM roof candidates, cached by the validated lookup coordinates."""
    query = (
        "[out:json][timeout:20];(way(around:60,{lat},{lon})[building];"
        "relation(around:60,{lat},{lon})[building];);out body geom;"
    ).format(lat=lat, lon=lon)
    with _roof_lookup_slot():
        response = requests.post(
            OSM_OVERPASS_URL,
            data={"data": query},
            headers={"User-Agent": _ROOF_LOOKUP_USER_AGENT},
            timeout=25,
        )
        response.raise_for_status()
        try:
            elements = response.json()["elements"]
        except (ValueError, KeyError, TypeError) as exc:
            raise RoofLookupError("Unexpected OpenStreetMap response") from exc
    if not isinstance(elements, list):
        raise RoofLookupError("Unexpected OpenStreetMap response")
    result: list[dict[str, Any]] = []
    for element in elements:
        if not isinstance(element, dict):
            continue
        tags = element.get("tags", {})
        if not isinstance(tags, dict):
            continue
        azimuth = _osm_degrees(tags.get("roof:direction"), cardinal=True)
        tilt = _osm_degrees(tags.get("roof:angle"))
        if azimuth is None and tilt is None:
            continue
        geometry = _osm_geometry(element, lat, lon)
        result.append(
            {
                "name": tags.get("name")
                or " ".join(
                    value
                    for value in (
                        tags.get("addr:housenumber"),
                        tags.get("addr:street"),
                        tags.get("addr:city"),
                    )
                    if isinstance(value, str) and value
                )
                or f"{element.get('type')} {element.get('id')}",
                "azimuth": azimuth,
                "tilt": tilt,
                "source": "OpenStreetMap",
                "geometry": geometry,
                "model_type": (
                    "orientation-schematic"
                    if geometry and azimuth is not None and tilt is not None
                    else "outline"
                ),
            }
        )
    return result


def _osm_geometry(
    element: dict[str, Any], anchor_latitude: float, anchor_longitude: float
) -> list[list[list[float]]]:
    """Return building outline rings as local east/north metres around the lookup point."""
    outlines: list[list[dict[str, Any]]] = []
    geometry = element.get("geometry")
    if isinstance(geometry, list):
        outlines.append(geometry)
    members = element.get("members")
    if isinstance(members, list):
        outlines.extend(
            member["geometry"]
            for member in members
            if isinstance(member, dict)
            and member.get("role") == "outer"
            and isinstance(member.get("geometry"), list)
        )
    latitude_scale = 111_132.0
    longitude_scale = 111_320.0 * math.cos(math.radians(anchor_latitude))
    result: list[list[list[float]]] = []
    for outline in outlines:
        points: list[list[float]] = []
        for coordinate in outline:
            if not isinstance(coordinate, dict):
                continue
            try:
                latitude, longitude = float(coordinate["lat"]), float(coordinate["lon"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if not math.isfinite(latitude) or not math.isfinite(longitude):
                continue
            points.append(
                [
                    round((longitude - anchor_longitude) * longitude_scale, 2),
                    round((latitude - anchor_latitude) * latitude_scale, 2),
                    0.0,
                ]
            )
        if len(points) >= 3:
            result.append(points)
    return result


def _osm_degrees(value: Any, cardinal: bool = False) -> float | None:
    """Parse an OSM degree value, including cardinal directions when requested."""
    if isinstance(value, str) and cardinal:
        compass = {"N": 0, "NE": 45, "E": 90, "SE": 135, "S": 180, "SW": 225, "W": 270, "NW": 315}
        if value.upper() in compass:
            return float(compass[value.upper()])
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isfinite(number) and (0 <= number <= 360 if cardinal else 0 <= number <= 90):
        return number
    return None


def _utm32(latitude: float, longitude: float) -> tuple[float, float]:
    """Project WGS84 coordinates to ETRS89 / UTM zone 32N for Bavaria tile selection."""
    a, eccentricity_squared, scale = 6378137.0, 0.00669437999014, 0.9996
    lat, lon = math.radians(latitude), math.radians(longitude)
    origin_lon = math.radians(9.0)
    ep2 = eccentricity_squared / (1 - eccentricity_squared)
    n = a / math.sqrt(1 - eccentricity_squared * math.sin(lat) ** 2)
    t, c, aa = math.tan(lat) ** 2, ep2 * math.cos(lat) ** 2, math.cos(lat) * (lon - origin_lon)
    m = a * (
        (
            1
            - eccentricity_squared / 4
            - 3 * eccentricity_squared**2 / 64
            - 5 * eccentricity_squared**3 / 256
        )
        * lat
        - (
            3 * eccentricity_squared / 8
            + 3 * eccentricity_squared**2 / 32
            + 45 * eccentricity_squared**3 / 1024
        )
        * math.sin(2 * lat)
        + (15 * eccentricity_squared**2 / 256 + 45 * eccentricity_squared**3 / 1024)
        * math.sin(4 * lat)
        - (35 * eccentricity_squared**3 / 3072) * math.sin(6 * lat)
    )
    east = 500000 + scale * n * (
        aa + (1 - t + c) * aa**3 / 6 + (5 - 18 * t + t**2 + 72 * c - 58 * ep2) * aa**5 / 120
    )
    north = scale * (
        m
        + n
        * math.tan(lat)
        * (
            aa**2 / 2
            + (5 - t + 9 * c + 4 * c**2) * aa**4 / 24
            + (61 - 58 * t + t**2 + 600 * c - 330 * ep2) * aa**6 / 720
        )
    )
    return east, north


def _roof_face(
    surface: Any,
) -> tuple[float, float, float, float, tuple[tuple[float, float, float], ...]] | None:
    """Return a CityGML roof centroid, azimuth, tilt, and its 3D polygon vertices."""
    coordinates: list[tuple[float, float, float]] = []
    for element in surface.iter():
        if element.tag.rsplit("}", 1)[-1] == "posList" and element.text:
            try:
                values = [float(value) for value in element.text.split()]
                dimension = int(element.attrib.get("srsDimension", "3"))
            except (TypeError, ValueError):
                continue
            if dimension == 3 and len(values) >= 9 and len(values) % 3 == 0:
                coordinates = list(zip(values[0::3], values[1::3], values[2::3]))
                if len(coordinates) >= 3:
                    break
    if len(coordinates) < 3:
        return None
    first = coordinates[0]
    normal: tuple[float, float, float] | None = None
    for second_index in range(1, len(coordinates) - 1):
        second = coordinates[second_index]
        for third in coordinates[second_index + 1 :]:
            ux, uy, uz = (second[index] - first[index] for index in range(3))
            vx, vy, vz = (third[index] - first[index] for index in range(3))
            candidate = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
            if math.sqrt(sum(component * component for component in candidate)) > 1e-9:
                normal = candidate
                break
        if normal is not None:
            break
    if normal is None:
        return None
    nx, ny, nz = normal
    if nz < 0:
        nx, ny, nz = -nx, -ny, -nz
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length == 0:
        return None
    azimuth = (math.degrees(math.atan2(nx, ny)) + 360) % 360
    tilt = math.degrees(math.atan2(math.hypot(nx, ny), nz))
    return (
        sum(point[0] for point in coordinates) / len(coordinates),
        sum(point[1] for point in coordinates) / len(coordinates),
        azimuth,
        tilt,
        tuple(coordinates),
    )


def search_bavaria_roofs(
    latitude: Any, longitude: Any, *, force_update: bool = False
) -> list[dict[str, Any]]:
    """Find candidate roof faces in the free Bavarian LoD2 tile at a location.

    Args:
        latitude: WGS84 latitude in decimal degrees.
        longitude: WGS84 longitude in decimal degrees.
        force_update: Whether to bypass a valid cached result.

    Returns:
        Roof faces from the nearest CityGML building in the selected tile.

    Raises:
        ValueError: Coordinates are invalid or outside Bavaria's UTM zone 32N.
        requests.RequestException: The open data host could not be reached.
        RoofLookupError: The tile was missing or had no usable roof geometry.
    """
    lat, lon = _coordinates(latitude, longitude)
    if not 6 <= lon <= 14 or not 47 <= lat <= 51:
        raise ValueError("The Bavaria LoD2 source covers Bavaria only")
    return _search_bavaria_roofs_cached(lat, lon, force_update=force_update)


@cache_in_file(with_ttl="30 days")
def _search_bavaria_roofs_cached(
    lat: float, lon: float, force_update: bool = False
) -> list[dict[str, Any]]:
    """Fetch Bavarian LoD2 candidates, cached by the validated lookup coordinates."""
    east, north = _utm32(lat, lon)
    tile_east, tile_north = math.floor(east / 2000) * 2, math.floor(north / 2000) * 2
    point_east, point_north = east, north
    best_distance = float("inf")
    best_faces: list[dict[str, Any]] = []
    east_offsets = [0]
    north_offsets = [0]
    east_within_tile = east - tile_east * 1000
    north_within_tile = north - tile_north * 1000
    if east_within_tile < 80:
        east_offsets.append(-2)
    if east_within_tile > 1920:
        east_offsets.append(2)
    if north_within_tile < 80:
        north_offsets.append(-2)
    if north_within_tile > 1920:
        north_offsets.append(2)
    with _roof_lookup_slot():
        for east_offset in east_offsets:
            for north_offset in north_offsets:
                try:
                    response = requests.get(
                        BAVARIA_LOD2_URL.format(
                            east=tile_east + east_offset, north=tile_north + north_offset
                        ),
                        headers={"User-Agent": _ROOF_LOOKUP_USER_AGENT},
                        timeout=(8, 60),
                        stream=True,
                    )
                except requests.RequestException:
                    if east_offset == 0 and north_offset == 0:
                        raise
                    continue
                try:
                    try:
                        response.raise_for_status()
                    except requests.RequestException:
                        if east_offset == 0 and north_offset == 0:
                            raise
                        continue
                    response.raw.decode_content = True
                    for _, building in ET.iterparse(response.raw, events=("end",)):
                        if building.tag.rsplit("}", 1)[-1] == "cityObjectMember":
                            building.clear()
                            continue
                        if building.tag.rsplit("}", 1)[-1] != "Building":
                            continue
                        faces = [
                            face
                            for surface in building.iter()
                            if surface.tag.rsplit("}", 1)[-1] == "RoofSurface"
                            if (face := _roof_face(surface)) is not None
                        ]
                        if faces:
                            cx = sum(face[0] for face in faces) / len(faces)
                            cy = sum(face[1] for face in faces) / len(faces)
                            distance = math.hypot(cx - point_east, cy - point_north)
                            if distance < best_distance:
                                best_distance = distance
                                building_base_height = min(
                                    vertex[2] for face in faces for vertex in face[4]
                                )
                                best_faces = [
                                    {
                                        "name": f"Roof face {index + 1}",
                                        "azimuth": round(face[2], 1),
                                        "tilt": round(face[3], 1),
                                        "source": "Bavaria LoD2",
                                        "model_type": "citygml",
                                        "geometry": [
                                            [
                                                round(vertex[0] - point_east, 2),
                                                round(vertex[1] - point_north, 2),
                                                round(vertex[2] - building_base_height, 2),
                                            ]
                                            for vertex in face[4]
                                        ],
                                    }
                                    for index, face in enumerate(faces)
                                ]
                        building.clear()
                except (ET.ParseError, DefusedXmlException) as exc:
                    raise RoofLookupError("The Bavaria LoD2 tile could not be read") from exc
                finally:
                    response.close()
    if not best_faces or best_distance > 80:
        raise RoofLookupError("No nearby Bavaria LoD2 roof was found")
    return best_faces
