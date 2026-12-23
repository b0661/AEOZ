"""Tests for the place search of the AEOZdash setup wizard."""

from typing import Any

import pytest

from aeoz.applications.aeozdash import geocoding
from aeoz.utils.location import coordinates


class Response:
    """Answer of the geocoding API."""

    def __init__(self, value: Any) -> None:
        self.value = value

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self.value


class TestLocationSearch:
    """The external place search is explicit, bounded and validated."""

    def test_search_uses_open_meteo_and_filters_bad_results(self, monkeypatch):
        calls = []
        answer = {
            "results": [
                {
                    "name": "München",
                    "admin1": "Bayern",
                    "country": "Deutschland",
                    "latitude": 48.137,
                    "longitude": 11.575,
                },
                {"name": "Bad", "latitude": 999, "longitude": 1},
            ]
        }

        def get(url, **kwargs):
            calls.append((url, kwargs))
            return Response(answer)

        monkeypatch.setattr(geocoding.requests, "get", get)
        assert geocoding.search_locations(" München ", "de") == [
            {"name": "München, Bayern, Deutschland", "latitude": 48.137, "longitude": 11.575}
        ]
        assert calls[0][0] == geocoding.GEOCODING_URL
        assert calls[0][1]["params"]["name"] == "München"
        assert calls[0][1]["params"]["language"] == "de"

    def test_a_district_names_its_town(self, monkeypatch):
        """A district carries its town; a town that is its own municipality is named once."""
        answer = {
            "results": [
                {
                    "name": "Leipzig",
                    "admin1": "Sachsen",
                    "admin4": "Leipzig",
                    "country": "Deutschland",
                    "latitude": 51.34,
                    "longitude": 12.37,
                },
                {
                    "name": "Plagwitz",
                    "admin1": "Sachsen",
                    "admin4": "Leipzig",
                    "country": "Deutschland",
                    "latitude": 51.33,
                    "longitude": 12.33,
                },
            ]
        }
        monkeypatch.setattr(geocoding.requests, "get", lambda *a, **k: Response(answer))
        names = [location["name"] for location in geocoding.search_locations("Leipzig", "de")]
        assert names == ["Leipzig, Sachsen, Deutschland", "Plagwitz, Leipzig, Sachsen, Deutschland"]

    @pytest.mark.parametrize("query", ["", "a", "x" * 121])
    def test_rejects_bad_queries_without_network(self, monkeypatch, query):
        monkeypatch.setattr(
            geocoding.requests, "get", lambda *a, **k: pytest.fail("network called")
        )
        with pytest.raises(ValueError):
            geocoding.search_locations(query, "en")

    def test_empty_results_and_malformed_response(self, monkeypatch):
        monkeypatch.setattr(geocoding.requests, "get", lambda *a, **k: Response({}))
        assert geocoding.search_locations("Berlin", "en") == []
        monkeypatch.setattr(geocoding.requests, "get", lambda *a, **k: Response({"results": {}}))
        with pytest.raises(geocoding.LocationServiceError):
            geocoding.search_locations("Berlin", "en")

    @pytest.mark.parametrize("lat,lon", [("nan", 1), (91, 1), (1, -181), (True, 1), (None, 1)])
    def test_rejects_invalid_coordinates(self, lat, lon):
        with pytest.raises((ValueError, TypeError)):
            coordinates(lat, lon)
