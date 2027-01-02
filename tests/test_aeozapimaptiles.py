"""Tests for the shared location map tile API and cache."""

from collections.abc import Iterator
from typing import Any

import pytest
import requests
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aeoz.applications.aeoz.api import location, magneticdeclination, maptile, roofdata
from aeoz.applications.aeoz.api.error import register_problem_handlers
from aeoz.core.cache import CacheFileStore

PNG_TILE = b"\x89PNG\r\n\x1a\nsmall tile"


@pytest.fixture
def client(config_eos: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """Give the shared tile cache a clean per-test file store."""
    CacheFileStore.reset_instance()
    monkeypatch.setattr(maptile, "map_tiles", maptile.MapTileCache())
    app = FastAPI()
    register_problem_handlers(app)
    app.include_router(location.router)
    with TestClient(app) as test_client:
        yield test_client
    CacheFileStore().clear(clear_all=True)
    CacheFileStore.reset_instance()


class TestLocationMapTiles:
    """AEOZ shares viewed tiles through its application API."""

    def test_tile_is_cached_in_the_aeoz_application(self, client, monkeypatch) -> None:
        calls: list[str] = []

        def fetch(url: str) -> tuple[bytes, str, dict[str, str]]:
            calls.append(url)
            return PNG_TILE, "image/png", {"Cache-Control": "max-age=3600"}

        monkeypatch.setattr(maptile, "fetch_tile", fetch)
        first = client.get("/v1/location/map/tiles/1/1/0")
        second = client.get("/v1/location/map/tiles/1/1/0")

        assert first.status_code == second.status_code == 200
        assert first.content == second.content == PNG_TILE
        assert first.headers["content-type"] == "image/png"
        assert calls == ["https://tile.openstreetmap.org/1/1/0.png"]

    def test_tile_coordinate_outside_zoom_is_refused(self, client, monkeypatch) -> None:
        monkeypatch.setattr(maptile, "fetch_tile", lambda url: pytest.fail("tile fetched"))

        response = client.get("/v1/location/map/tiles/1/2/0")

        assert response.status_code == 400
        assert response.json()["title"] == "Invalid map tile"

    def test_aerial_tile_uses_bavaria_source_and_shared_cache(self, client, monkeypatch) -> None:
        calls: list[str] = []

        def fetch(url: str) -> tuple[bytes, str, dict[str, str]]:
            calls.append(url)
            return PNG_TILE, "image/png", {"Cache-Control": "max-age=3600"}

        monkeypatch.setattr(maptile, "fetch_tile", fetch)
        first = client.get("/v1/location/map/tiles/aerial/1/1/0")
        second = client.get("/v1/location/map/tiles/aerial/1/1/0")

        assert first.status_code == second.status_code == 200
        assert calls == ["https://wmtsod1.bayernwolke.de/wmts/by_dop/smerc/1/1/0"]


class TestLocationRoofData:
    """The location API owns public roof lookups and their persistent cache."""

    def test_roof_lookup_saves_cache_before_answering(self, client, monkeypatch) -> None:
        calls: list[tuple[float, float, bool]] = []
        saved: list[bool] = []

        def lookup(latitude: float, longitude: float, *, force_update: bool = False) -> list[dict]:
            calls.append((latitude, longitude, force_update))
            return [
                {
                    "name": "Roof face 1",
                    "azimuth": 180.0,
                    "tilt": 35.0,
                    "source": "Bavaria LoD2",
                    "geometry": [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
                    "model_type": "citygml",
                }
            ]

        monkeypatch.setattr(roofdata, "search_bavaria_roofs", lookup)
        monkeypatch.setattr(roofdata, "cache_save", lambda: saved.append(True))

        response = client.get(
            "/v1/location/roof-data",
            params={
                "latitude": 48.0417578,
                "longitude": 10.8579764,
                "source": "bavaria",
                "force_update": "true",
            },
        )

        assert response.status_code == 200
        assert response.json()[0]["name"] == "Roof face 1"
        assert response.json()[0]["source"] == "Bavaria LoD2"
        assert response.json()[0]["model_type"] == "citygml"
        assert calls == [(48.0417578, 10.8579764, True)]
        assert saved == [True]

    def test_cache_lifetime_honors_source_max_age(self) -> None:
        now = maptile.to_datetime("2027-01-01T00:00:00Z")

        until = maptile._cache_until({"Cache-Control": "public, max-age=120"}, now)

        assert until == now.add(seconds=120)

    def test_cache_lifetime_uses_osm_fallback_without_headers(self) -> None:
        now = maptile.to_datetime("2027-01-01T00:00:00Z")

        until = maptile._cache_until({}, now)

        assert until == now.add(seconds=maptile.FALLBACK_TILE_CACHE_SECONDS)


class TestLocationMagneticDeclination:
    """The AEOZ application caches NOAA declination by site coordinates."""

    def test_declination_is_cached_by_the_aeoz_application(self, client, monkeypatch) -> None:
        calls: list[tuple[str, dict[str, str | float], float]] = []

        class Response:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, list[dict[str, float]]]:
                return {"result": [{"declination": -2.34}]}

        def fetch(url: str, *, params: dict[str, str | float], timeout: float) -> Response:
            calls.append((url, params, timeout))
            return Response()

        monkeypatch.setattr(magneticdeclination.requests, "get", fetch)

        first = client.get(
            "/v1/location/magnetic-declination",
            params={"latitude": 48.0, "longitude": 10.8},
        )
        second = client.get(
            "/v1/location/magnetic-declination",
            params={"latitude": 48.0, "longitude": 10.8},
        )

        assert first.status_code == second.status_code == 200
        assert first.json() == second.json() == {"declination": -2.34}
        assert calls == [
            (
                magneticdeclination.NOAA_DECLINATION_URL,
                {
                    "lat1": 48.0,
                    "lon1": 10.8,
                    "key": magneticdeclination.NOAA_DECLINATION_KEY,
                    "resultFormat": "json",
                },
                10,
            )
        ]

    def test_noaa_failure_is_a_gateway_problem(self, client, monkeypatch) -> None:
        def fail(*args, **kwargs):
            raise requests.Timeout("service unavailable")

        monkeypatch.setattr(magneticdeclination.requests, "get", fail)

        response = client.get(
            "/v1/location/magnetic-declination",
            params={"latitude": 48.0, "longitude": 10.8},
        )

        assert response.status_code == 502
        assert response.json()["title"] == "Magnetic declination unavailable"
