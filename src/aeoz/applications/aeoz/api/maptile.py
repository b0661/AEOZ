"""Map tiles for AEOZdash, fetched from the configured public tile source and cached locally."""

import hashlib
import os
import re
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Optional

import requests
from fastapi import APIRouter
from fastapi import Path as FastapiPath
from fastapi.responses import Response

from aeoz.applications.aeoz.api.error import EOSProblem
from aeoz.core.cache import CacheFileStore
from aeoz.core.version import __version__
from aeoz.utils.datetimeutil import DateTime, to_datetime

router = APIRouter(prefix="/v1/location/map", tags=["location"])

#: Default free map tile source. Override with AEOZ_MAP_TILE_URL when self-hosting tiles or using
#: another source that fits the installation.
DEFAULT_TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
#: Bavaria's free official orthophoto tiles in Web Mercator.
DEFAULT_AERIAL_TILE_URL = "https://wmtsod1.bayernwolke.de/wmts/by_dop/smerc/{z}/{x}/{y}"
#: Tile zooms AEOZdash allows.
MAX_TILE_ZOOM = 19
#: Largest tile accepted from a tile source [bytes].
MAX_TILE_BYTES = 2 * 1024 * 1024
#: OSM tile-policy fallback when a source sends no readable cache lifetime [seconds].
FALLBACK_TILE_CACHE_SECONDS = 7 * 24 * 60 * 60
#: Tile request timeout [s].
TILE_TIMEOUT_S = (5.0, 15.0)
#: Identify AEOZ to the upstream tile source.
TILE_USER_AGENT = f"AEOZ/{__version__} (+https://github.com/b0661/AEOZ)"
#: Contactable referrer when this endpoint relays a tile request.
TILE_REFERER = "https://github.com/b0661/AEOZ"

_MAX_AGE = re.compile(r"(?:^|,)\s*max-age\s*=\s*(\d+)", re.IGNORECASE)
_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})


class MapTileError(Exception):
    """The configured map tile source failed or returned an unusable tile."""


@dataclass(frozen=True)
class MapTile:
    """A map tile and its media type."""

    content: bytes
    media_type: str


def _tile_source(source: str = "street") -> str:
    """Return an allowlisted map tile URL template."""
    if source == "street":
        template = os.environ.get("AEOZ_MAP_TILE_URL", DEFAULT_TILE_URL)
    elif source == "aerial":
        template = os.environ.get("AEOZ_MAP_AERIAL_TILE_URL", DEFAULT_AERIAL_TILE_URL)
    else:
        raise MapTileError("Unsupported map tile source")
    try:
        url = template.format(z=0, x=0, y=0)
    except (IndexError, KeyError, ValueError) as exc:
        raise MapTileError("The map tile URL must contain {z}, {x} and {y} placeholders") from exc
    if not url.startswith(("https://", "http://")):
        raise MapTileError("The map tile URL must use HTTP or HTTPS")
    return template


def _cache_until(headers: Mapping[str, str], now: DateTime) -> Optional[DateTime]:
    """Return when a tile may be cached, honoring upstream cache headers.

    If the source provides no readable cache lifetime, retain the tile for seven days as required
    by the OpenStreetMap standard tile policy. Explicit no-store/private and max-age=0 responses
    are not cached.
    """
    cache_control = headers.get("Cache-Control", headers.get("cache-control", ""))
    directives = {part.strip().lower() for part in cache_control.split(",")}
    if {"no-store", "no-cache", "private"} & directives:
        return None
    match = _MAX_AGE.search(cache_control)
    if match:
        seconds = int(match.group(1))
        return now.add(seconds=seconds) if seconds > 0 else None
    expires = headers.get("Expires", headers.get("expires"))
    if expires:
        try:
            until = to_datetime(expires, in_timezone="UTC")
        except (TypeError, ValueError):
            pass
        else:
            return until if (until - now).total_seconds() > 0 else None
    return now.add(seconds=FALLBACK_TILE_CACHE_SECONDS)


def fetch_tile(url: str) -> tuple[bytes, str, Mapping[str, str]]:
    """Fetch one tile from the configured source.

    Args:
        url: Fully formatted tile URL.

    Returns:
        Tile bytes, the accepted image media type, and upstream headers.

    Raises:
        MapTileError: The request fails or the source returns an unsupported or oversized body.
    """
    try:
        with requests.get(
            url,
            headers={"User-Agent": TILE_USER_AGENT, "Referer": TILE_REFERER},
            timeout=TILE_TIMEOUT_S,
            stream=True,
        ) as response:
            response.raise_for_status()
            media_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if media_type not in _IMAGE_TYPES:
                raise MapTileError(f"Map tile content type '{media_type}' is not supported")
            content = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                content.extend(chunk)
                if len(content) > MAX_TILE_BYTES:
                    raise MapTileError(f"Map tile is larger than {MAX_TILE_BYTES} bytes")
    except requests.RequestException as exc:
        raise MapTileError(str(exc)) from exc
    if not content:
        raise MapTileError("Map tile is empty")
    if _media_type(bytes(content)) != media_type:
        raise MapTileError("Map tile content does not match its declared image type")
    return bytes(content), media_type, response.headers


class MapTileCache:
    """Shared, thread-safe tile cache backed by AEOZ's configured file cache."""

    def __init__(self) -> None:
        """Create striped locks so identical tile misses share a fetch without serializing a map."""
        self._store: Optional[CacheFileStore] = None
        self._locks = tuple(threading.Lock() for _ in range(32))

    def get(self, zoom: int, x: int, y: int, source: str = "street") -> MapTile:
        """Return a tile, fetching and caching it when no unexpired copy exists.

        Args:
            zoom: Tile zoom, from zero to ``MAX_TILE_ZOOM``.
            x: Horizontal tile coordinate at this zoom.
            y: Vertical tile coordinate at this zoom.
            source: Allowlisted tile source name.

        Returns:
            The tile data and media type.

        Raises:
            ValueError: A tile coordinate is outside its zoom level.
            MapTileError: The tile source cannot provide a supported tile.
        """
        if not 0 <= zoom <= MAX_TILE_ZOOM or not 0 <= x < 2**zoom or not 0 <= y < 2**zoom:
            raise ValueError("Map tile coordinates are outside the selected zoom level")
        url = _tile_source(source).format(z=zoom, x=x, y=y)
        key = "map-tile:" + hashlib.sha256(url.encode("utf-8")).hexdigest()
        lock = self._locks[hash(key) % len(self._locks)]
        with lock:
            store = self._store
            if store is None:
                store = CacheFileStore()
                self._store = store
            now = to_datetime(in_timezone="UTC")
            cached = store.get(key, at_datetime=now)
            if cached is not None:
                cached.seek(0)
                content = cached.read()
                media_type = _media_type(content)
                if media_type:
                    return MapTile(content, media_type)
                store.delete(key, before_datetime=now)
            content, media_type, headers = fetch_tile(url)
            now = to_datetime(in_timezone="UTC")
            until = _cache_until(headers, now)
            if until is not None:
                store.delete(key, before_datetime=now)
                cache_file = store.create(key, until_datetime=until)
                cache_file.seek(0)
                cache_file.truncate()
                cache_file.write(content)
                cache_file.flush()
            return MapTile(content, media_type)


def _media_type(content: bytes) -> Optional[str]:
    """Identify the supported tile image type by file signature."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return None


map_tiles = MapTileCache()


@router.get("/tiles/{zoom}/{x}/{y}", response_class=Response)
def get_map_tile(
    zoom: Annotated[int, FastapiPath(ge=0, le=MAX_TILE_ZOOM)],
    x: Annotated[int, FastapiPath(ge=0)],
    y: Annotated[int, FastapiPath(ge=0)],
) -> Response:
    """Return a shared cached map tile for AEOZdash.

    Args:
        zoom: Tile zoom level.
        x: Horizontal tile coordinate.
        y: Vertical tile coordinate.

    Returns:
        The requested image tile. The browser revalidates with the AEOZ application, which
        controls the upstream cache lifetime.

    Raises:
        EOSProblem: The tile coordinates are invalid or the configured source is unavailable.
    """
    if x >= 2**zoom or y >= 2**zoom:
        raise EOSProblem(
            status=400, title="Invalid map tile", detail="Tile coordinates are invalid."
        )
    try:
        tile = map_tiles.get(zoom, x, y)
    except ValueError as exc:
        raise EOSProblem(status=400, title="Invalid map tile", detail=str(exc)) from exc
    except MapTileError as exc:
        raise EOSProblem(
            status=502,
            title="Map tile unavailable",
            detail="The configured map tile source could not provide this tile.",
            cause=exc,
        ) from exc
    return Response(
        content=tile.content,
        media_type=tile.media_type,
        headers={"Cache-Control": "public, max-age=0, must-revalidate"},
    )


@router.get("/tiles/aerial/{zoom}/{x}/{y}", response_class=Response)
def get_aerial_map_tile(
    zoom: Annotated[int, FastapiPath(ge=0, le=MAX_TILE_ZOOM)],
    x: Annotated[int, FastapiPath(ge=0)],
    y: Annotated[int, FastapiPath(ge=0)],
) -> Response:
    """Return an orthophoto tile from the shared Bavaria tile cache.

    Args:
        zoom: Tile zoom level.
        x: Horizontal tile coordinate.
        y: Vertical tile coordinate.

    Returns:
        The requested image tile.

    Raises:
        EOSProblem: The tile coordinates are invalid or the configured source is unavailable.
    """
    if x >= 2**zoom or y >= 2**zoom:
        raise EOSProblem(
            status=400, title="Invalid map tile", detail="Tile coordinates are invalid."
        )
    try:
        tile = map_tiles.get(zoom, x, y, source="aerial")
    except ValueError as exc:
        raise EOSProblem(status=400, title="Invalid map tile", detail=str(exc)) from exc
    except MapTileError as exc:
        raise EOSProblem(
            status=502,
            title="Map tile unavailable",
            detail="The configured aerial tile source could not provide this tile.",
            cause=exc,
        ) from exc
    return Response(
        content=tile.content,
        media_type=tile.media_type,
        headers={"Cache-Control": "public, max-age=0, must-revalidate"},
    )
