"""The Location step of the setup wizard: the coordinates of the home.

Besides the configuration cards it offers a place search at Open-Meteo and a preview of the
home coordinates Home Assistant knows, each to apply in one change.
"""

from dataclasses import dataclass
from typing import Any, Callable, Optional

import requests

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import action_attrs, status_of
from aeoz.applications.aeozdash.components.html import (
    FT,
    H3,
    A,
    Button,
    ButtonT,
    Card,
    Details,
    Div,
    DivHStacked,
    Form,
    FormLabel,
    HiddenInput,
    Input,
    P,
    Summary,
)
from aeoz.applications.aeozdash.components.widgets import ConfigButton, Error, Success
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.geocoding import (
    Location,
    LocationServiceError,
    search_locations,
)
from aeoz.applications.aeozdash.pages.wizard.step import (
    WIZARD_PATH,
    StepAction,
    WizardContext,
    WizardStep,
    config_value,
)
from aeoz.applications.aeozdash.translation import N_, display_language, tr
from aeoz.utils.location import coordinates


def location_search(aeoz: AeozClient, data: dict) -> tuple[list[Location], Optional[FT]]:
    """Search places at Open-Meteo, or apply a place found, as the request asks.

    A search changes nothing. Applying a place sets both coordinates in one change of the
    configuration of the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.
        data: Request data: ``action`` ``search_location`` with ``location_query``, or
            ``apply_location`` with ``latitude`` and ``longitude``.

    Returns:
        The places found, and a message to show or None.
    """
    action = data.get("action")
    if action == "search_location":
        try:
            locations = search_locations(str(data.get("location_query", "")), display_language())
        except ValueError:
            return [], Error(
                tr("Enter a place or postal code with 2 to 120 characters, or try again.")
            )
        except (LocationServiceError, requests.RequestException):
            return [], Error(
                tr("Location search is unavailable. Try again or enter coordinates manually.")
            )
        if not locations:
            return [], P(tr("No places found. Try another search or enter coordinates manually."))
        return locations, None
    if action == "apply_location":
        try:
            lat, lon = coordinates(data.get("latitude"), data.get("longitude"))
            aeoz.update_config({"general": {"latitude": lat, "longitude": lon}})
        except (ValueError, TypeError, OverflowError, AeozClientError):
            return [], Error(
                tr(
                    "Could not confirm the location update. "
                    "Check the displayed coordinates before trying again."
                )
            )
        return [], Success(tr("Location applied. You can adjust the coordinates below."))
    return [], None


def _external_link(text: str, href: str) -> Any:
    return A(text, href=href, target="_blank", rel="noopener noreferrer")


def _apply_location_button(latitude: float, longitude: float) -> Any:
    """Button that applies a pair of coordinates from either source by the same action."""
    return ConfigButton(
        tr("Use this location"),
        hx_swap="innerHTML",
        **action_attrs(WIZARD_PATH, "apply_location", latitude=latitude, longitude=longitude),
    )


def _map_location_button(
    latitude: Optional[float], longitude: Optional[float], *, label: str, zoom: int = 15
) -> Any:
    """Open the map near a saved or searched location without changing configuration."""
    return Button(
        label,
        type="button",
        cls=ButtonT.default,
        data_location_map_open=True,
        data_latitude="" if latitude is None else str(latitude),
        data_longitude="" if longitude is None else str(longitude),
        data_zoom=str(zoom) if latitude is not None and longitude is not None else "",
    )


def _location_map() -> Div:
    """Map for refining installation coordinates before the visitor applies them."""
    return Div(
        Div(
            id="wizard-location-map-canvas",
            data_tile_url=request_url_for("/aeozdash/wizard/location/map/tiles/{z}/{x}/{y}"),
            data_leaflet_js_url=request_url_for("/aeozdash/assets/vendor/leaflet-1.9.4.js"),
            data_leaflet_css_url=request_url_for("/aeozdash/assets/vendor/leaflet-1.9.4.css"),
            style="height: 22rem; width: 100%;",
            aria_label=tr("Map to select the installation location"),
            role="application",
            cls="aeozdash-location-map",
        ),
        Input(type="hidden", id="wizard-location-map-latitude"),
        Input(type="hidden", id="wizard-location-map-longitude"),
        P(
            tr("Move the pin or select the map to set the exact point."),
            id="wizard-location-map-coordinate",
            aria_live="polite",
        ),
        P(
            tr(
                "The visible map area is requested from the configured tile source through the AEOZ application."
            ),
            cls="text-sm text-muted-foreground",
        ),
        DivHStacked(
            ConfigButton(
                tr("Use map pin"),
                hx_swap="innerHTML",
                **action_attrs(
                    WIZARD_PATH,
                    "apply_location",
                    js={
                        "latitude": "document.getElementById('wizard-location-map-latitude').value",
                        "longitude": "document.getElementById('wizard-location-map-longitude').value",
                    },
                ),
            ),
            Button(
                tr("Close map"),
                type="button",
                cls=ButtonT.default,
                data_location_map_close=True,
            ),
            cls="flex flex-wrap gap-2",
        ),
        id="wizard-location-map-panel",
        hidden=True,
        cls="space-y-3",
    )


def homeassistant_location_preview(aeoz: AeozClient) -> Div:
    """Preview of the home coordinates Home Assistant knows, to apply or dismiss.

    The AEOZ application reads them from Home Assistant; nothing changes until the visitor
    applies them. Only the preview is replaced, so unfinished entries of the form stay.

    Args:
        aeoz: Client of the AEOZ application.

    Returns:
        Div: The coordinates with the buttons to apply or dismiss them, or why there are none.
    """
    try:
        location = aeoz.homeassistant_location()
        if not isinstance(location, dict):
            raise ValueError("Invalid location")
        lat, lon = coordinates(location.get("latitude"), location.get("longitude"))
    except AeozClientError as e:
        if e.status_code == 503:
            return Div(
                Error(tr("Set up access in the Home Assistant step or enter coordinates manually."))
            )
        return Div(Error(_homeassistant_location_error()))
    except (ValueError, TypeError, OverflowError):
        return Div(Error(_homeassistant_location_error()))

    return Div(
        P(tr("Latitude"), f" {lat}° · ", tr("Longitude"), f" {lon}°"),
        Div(
            _apply_location_button(lat, lon),
            Button(
                tr("Dismiss"),
                type="button",
                cls=ButtonT.default,
                **action_attrs(
                    WIZARD_PATH, "dismiss_homeassistant_location", target="#wizard-ha-preview"
                ),
            ),
            cls="flex flex-wrap gap-2",
        ),
        cls="space-y-2 mt-2",
    )


def _homeassistant_location_error() -> str:
    """Message for a Home Assistant location that could not be read."""
    return tr(
        "Could not read the Home Assistant location. Try again or enter coordinates manually."
    )


def LocationSearch(
    locations: list[Location],
    status: Any,
    query: str = "",
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
) -> Card:
    """Card of the place search, with the places found to apply.

    Args:
        locations: The places found.
        status: Message of the last search or apply, or None.
        query: The search term to show.
        latitude: The configured installation latitude, to center the map.
        longitude: The configured installation longitude, to center the map.

    Returns:
        Card: The place search.
    """
    return Card(
        P(
            tr("Search for a town or postal code, or pinpoint the installation on a map."),
            " ",
            tr("Search terms are sent to Open-Meteo only when you submit the form."),
        ),
        Form(
            FormLabel(tr("Town or postal code"), fr="wizard-location-query"),
            Input(
                id="wizard-location-query",
                name="location_query",
                value=query,
                minlength="2",
                maxlength="120",
                required=True,
            ),
            HiddenInput(name="action", value="search_location"),
            Button(tr("Search"), type="submit", cls=ButtonT.default),
            # FastHTML can drop multipart fields when Ingress forwards a request without a length.
            enctype="application/x-www-form-urlencoded",
            hx_swap="innerHTML",
            **action_attrs(WIZARD_PATH),
        ),
        _map_location_button(
            latitude,
            longitude,
            label=tr("Pin exact location on map"),
        ),
        _location_map(),
        status,
        *[
            Div(
                P(f"{place['name']} ({place['latitude']:.4f}, {place['longitude']:.4f})"),
                DivHStacked(
                    _apply_location_button(place["latitude"], place["longitude"]),
                    _map_location_button(
                        place["latitude"],
                        place["longitude"],
                        label=tr("Adjust on map"),
                        zoom=18,
                    ),
                    cls="flex flex-wrap gap-2",
                ),
            )
            for place in locations
        ],
        Details(
            Summary(tr("Location data sources"), cls="cursor-pointer text-sm"),
            P(
                tr("Location data: GeoNames via Open-Meteo (CC BY 4.0)."),
                " ",
                _external_link("Open-Meteo", "https://open-meteo.com/"),
                " · ",
                _external_link("GeoNames", "https://www.geonames.org/"),
                " · ",
                _external_link("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
                cls="text-sm text-muted-foreground",
            ),
            cls="rounded-md border px-3 py-2",
        ),
        Div(
            Button(
                tr("Preview location from Home Assistant"),
                type="button",
                cls=ButtonT.default,
                hx_disabled_elt="this",
                **action_attrs(
                    WIZARD_PATH, "preview_homeassistant_location", target="#wizard-ha-preview"
                ),
            ),
            Div(id="wizard-ha-preview", aria_live="polite"),
            cls="border-t pt-4 mt-4",
        ),
        header=H3(tr("Find location")),
    )


@dataclass(frozen=True)
class LocationStep(WizardStep):
    """The location step: the place search and the Home Assistant preview besides the cards."""

    def actions(self, context: WizardContext) -> dict[str, StepAction]:
        """Search places or apply a place found; the places found go to the content."""

        def location(data: dict) -> Optional[FT]:
            locations, location_status = location_search(context.aeoz, data)
            context.found["locations"] = locations
            return location_status

        return {"search_location": location, "apply_location": location}

    def partial_actions(self, context: WizardContext) -> dict[str, Callable[[dict], FT]]:
        """Show or dismiss the preview of the Home Assistant location, only the preview."""
        return {
            "preview_homeassistant_location": lambda data: homeassistant_location_preview(
                context.aeoz
            ),
            "dismiss_homeassistant_location": lambda data: Div(),
        }

    def content(self, context: WizardContext, status: Optional[FT]) -> list[FT]:
        """The place search, with the places found and the status of the last search or apply."""
        latitude: Optional[float] = None
        longitude: Optional[float] = None
        configured_latitude = config_value(context.config_details, "general.latitude")
        configured_longitude = config_value(context.config_details, "general.longitude")
        if configured_latitude is not None and configured_longitude is not None:
            try:
                latitude, longitude = coordinates(configured_latitude, configured_longitude)
            except (TypeError, ValueError, OverflowError):
                pass
        return [
            LocationSearch(
                context.found.get("locations", []),
                status_of(context.data, status, "search_location", "apply_location"),
                str(context.data.get("location_query", "")),
                latitude,
                longitude,
            )
        ]


STEP = LocationStep(
    id="location",
    title=N_("Location"),
    summary=N_(
        "Set your home's coordinates so EOS can fetch local forecasts and use the correct time zone."
    ),
    intro=N_("""
The EOS needs to know where your home is. The weather forecast and the PV forecast are made for
this location, and the EOS looks up your **time zone** from it. All times in the predictions and
in the plan are local times of this time zone.

- `general.latitude` - decimal degrees, north is positive.
- `general.longitude` - decimal degrees, east is positive.
- `general.timezone_override` - only needed if the time zone the EOS looks up is not the one you
  want. Leave it at `null` otherwise.
"""),
    example=N_("""
A house in Munich: latitude `48.137`, longitude `11.575`. The EOS looks up the time zone
`Europe/Berlin`. Three decimal places are precise enough (about 100 m).

To set the time zone yourself use an IANA name such as `Europe/Vienna`.
"""),
    config_names=("general.latitude", "general.longitude", "general.timezone_override"),
    checked=True,
)
