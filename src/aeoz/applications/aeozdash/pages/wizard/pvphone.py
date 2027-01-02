"""Phone page and short-lived links for PV plane orientation."""

import ipaddress
import json
import math
import secrets
import socket
import threading
import time
from dataclasses import dataclass
from html import escape
from typing import Any, Optional
from urllib.parse import quote

import psutil
import qrcode  # type: ignore[import-untyped]
from qrcode.image.svg import SvgPathImage  # type: ignore[import-untyped]
from starlette.requests import Request
from starlette.responses import HTMLResponse

from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashServerSettings
from aeoz.applications.aeozdash.components.action import action_attrs
from aeoz.applications.aeozdash.components.configcard.change import change_entry
from aeoz.applications.aeozdash.components.html import (
    Button,
    ButtonT,
    Card,
    Div,
    Form,
    FormLabel,
    Input,
    NotStr,
    Option,
    P,
    Select,
    Span,
    to_xml,
)
from aeoz.applications.aeozdash.components.widgets import Error, Success
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import (
    display_language,
    tr,
    using_display_language,
)
from aeoz.applications.aeozdash.viewstate import VisitorView
from aeoz.config.readiness import PV_PLANES
from aeoz.core.coreabc import get_config
from aeoz.core.pydantic import ValidationError
from aeoz.prediction.pvforecast import PVForecastPlaneSetting
from aeoz.server.server import get_host_ip

PHONE_LINK_LIFETIME_S = 600.0
PHONE_LINK_PATH = "/aeozdash/wizard/pv-orientation"
MAX_PHONE_LINKS = 256
ANY_IPV4 = str(ipaddress.IPv4Address(0))
ANY_IPV6 = str(ipaddress.IPv6Address(0))
LOOPBACKS = {
    "localhost",
}


def _aeozdash_settings() -> AEOZdashServerSettings:
    """Return the AEOZdash listener settings on this AEOZdash host."""
    return get_config().server.aeozdash


def _is_loopback(host: str) -> bool:
    """Whether an IP address or host name refers only to this computer."""
    if host.lower() in LOOPBACKS:
        return True
    try:
        return ipaddress.ip_address(host.split("%", maxsplit=1)[0]).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class PhoneOrientationLink:
    """One temporary phone link and the PV plane snapshot it may update."""

    planes: list[dict[str, Any]]
    declination: float
    expires_at: float
    language: str


class PhoneOrientationLinks:
    """Bounded in-memory store of random, short-lived phone orientation links."""

    def __init__(self) -> None:
        self._links: dict[str, PhoneOrientationLink] = {}
        self._lock = threading.Lock()

    def create(self, planes: list[dict[str, Any]], declination: float) -> str:
        """Create a link scoped to the displayed planes and magnetic declination."""
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._remove_expired()
            if len(self._links) >= MAX_PHONE_LINKS:
                oldest = min(self._links, key=lambda key: self._links[key].expires_at)
                del self._links[oldest]
            self._links[token] = PhoneOrientationLink(
                planes=json.loads(json.dumps(planes)),
                declination=declination,
                expires_at=time.monotonic() + PHONE_LINK_LIFETIME_S,
                language=display_language(),
            )
        return token

    def get(self, token: str) -> Optional[PhoneOrientationLink]:
        """Return a live link, or remove and reject an expired or unknown token."""
        with self._lock:
            link = self._links.get(token)
            if link is None or link.expires_at <= time.monotonic():
                self._links.pop(token, None)
                return None
            return link

    def update_planes(self, token: str, planes: list[dict[str, Any]]) -> None:
        """Refresh the link's snapshots after a successful plane update."""
        with self._lock:
            link = self._links.get(token)
            if link is not None:
                self._links[token] = PhoneOrientationLink(
                    planes, link.declination, link.expires_at, link.language
                )

    def _remove_expired(self) -> None:
        now = time.monotonic()
        self._links = {token: link for token, link in self._links.items() if link.expires_at > now}


PHONE_ORIENTATION_LINKS = PhoneOrientationLinks()


def _phone_url(token: str) -> tuple[str, bool, bool]:
    """Return a phone URL, reachability estimate and secure-context status."""
    settings = _aeozdash_settings()
    if settings.public_url:
        return (
            f"{settings.public_url.rstrip('/')}{PHONE_LINK_PATH}/{quote(token)}",
            True,
            settings.public_url.startswith("https://"),
        )
    configured_host = str(settings.host)
    host = get_host_ip()
    port = settings.port or 8604
    if configured_host not in (ANY_IPV4, ANY_IPV6) and not _is_loopback(configured_host):
        host = configured_host
    url_host = f"[{host}]" if ":" in host else host
    base = f"http://{url_host}:{port}"
    try:
        link_host_is_link_local = ipaddress.ip_address(host).is_link_local
    except ValueError:
        link_host_is_link_local = False
    reachable = (
        configured_host != ANY_IPV6
        and not _is_loopback(configured_host)
        and not _is_loopback(host)
        and not link_host_is_link_local
    )
    return f"{base}{PHONE_LINK_PATH}/{quote(token)}", reachable, False


def interface_options(current_host: str) -> list[tuple[str, str]]:
    """List usable local interface addresses as binding choices."""
    options: list[tuple[str, str]] = [(tr("All IPv4 interfaces (0.0.0.0)"), ANY_IPV4)]
    seen = {ANY_IPV4}
    try:
        interfaces = psutil.net_if_addrs()
    except (psutil.Error, OSError):
        interfaces = {}
    for name, addresses in sorted(interfaces.items()):
        for address in addresses:
            if address.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            host = address.address.split("%", maxsplit=1)[0]
            if host in seen or host in (ANY_IPV4, ANY_IPV6) or _is_loopback(host):
                continue
            if ipaddress.ip_address(host).is_link_local:
                continue
            seen.add(host)
            options.append((f"{name}: {host}", host))
    if current_host not in seen:
        options.append((tr("Current setting: {host}", host=current_host), current_host))
    return options


def phone_orientation_card(planes: list[dict[str, Any]], declination: float) -> Card:
    """Show a QR code for the compact phone orientation page."""
    token = PHONE_ORIENTATION_LINKS.create(planes, declination)
    phone_url, reachable, secure = _phone_url(token)
    qr = qrcode.QRCode(border=2, box_size=6)
    qr.add_data(phone_url)
    qr.make(fit=True)
    image = qr.make_image(image_factory=SvgPathImage)
    reachability: list[Any] = [
        Success(tr("AEOZdash appears reachable from another device on this network."))
        if reachable
        else Error(
            tr(
                "AEOZdash may not be reachable from the phone. Set its listening interface to a "
                "network address below, save it, then restart AEOZdash."
            )
        ),
    ]
    if not secure:
        reachability.append(
            Error(
                tr(
                    "Phone orientation sensors may require HTTPS. Configure an HTTPS AEOZdash "
                    "public URL when the phone browser blocks sensor access."
                )
            )
        )
    settings = _aeozdash_settings()
    options = [
        Option(label, value=host, selected=host == settings.host)
        for label, host in interface_options(settings.host)
    ]
    return Card(
        P(tr("Scan this code with the phone. The temporary link expires in 10 minutes.")),
        Div(
            NotStr(image.to_string().decode("utf-8")),
            cls="w-56 max-w-full rounded-md bg-white p-3",
            aria_label=tr("Phone orientation QR code"),
        ),
        P(phone_url, cls="break-all text-xs"),
        *reachability,
        Form(
            FormLabel(tr("AEOZdash listening interface"), fr="wizard-pv-phone-interface"),
            Select(
                *options,
                name="host",
                id="wizard-pv-phone-interface",
                aria_label=tr("AEOZdash listening interface"),
            ),
            Input(type="hidden", name="action", value="set_phone_interface"),
            Button(tr("Save interface"), type="submit", cls=ButtonT.secondary),
            P(
                tr(
                    "Binding to all interfaces can expose AEOZdash to every connected network. "
                    "A changed interface takes effect after AEOZdash restarts."
                ),
                cls="text-xs text-muted-foreground",
            ),
            **action_attrs(
                "/aeozdash/wizard",
                target="#wizard-pv-phone-interface-status",
            ),
        ),
        Button(
            tr("Restart AEOZdash"),
            type="button",
            hx_confirm=tr(
                "Restart AEOZdash now? The dashboard will be unavailable briefly while it restarts."
            ),
            **action_attrs("/aeozdash/admin/restart", target="#aeozdash-restart-status"),
        ),
        Div(id="aeozdash-restart-status", aria_live="polite"),
        Div(id="wizard-pv-phone-interface-status", aria_live="polite"),
        id="wizard-pv-phone-link",
        cls="space-y-2",
    )


def start_phone_orientation(data: dict[str, Any]) -> Any:
    """Create the compact phone page and QR code for the shown PV planes."""
    try:
        planes = json.loads(str(data.get("shown", "[]")))
        declination = float(str(data.get("declination", "0")))
        if (
            not isinstance(planes, list)
            or not planes
            or any(not isinstance(plane, dict) for plane in planes)
            or not math.isfinite(declination)
            or not -180 <= declination <= 180
        ):
            raise ValueError
    except (ValueError, TypeError, json.JSONDecodeError):
        return Error(tr("Select a PV plane and enter a valid magnetic declination."))
    try:
        return phone_orientation_card(planes, declination)
    except (OSError, ValueError) as error:
        return Error(tr("Can not create the phone link: {error}", error=error))


def set_phone_interface(data: dict[str, Any]) -> Any:
    """Save the selected AEOZdash bind address in the local EOS configuration."""
    try:
        config = get_config()
        settings = config.server.aeozdash
        host = str(data.get("host", ""))
        if host not in {value for _, value in interface_options(settings.host)}:
            return Error(tr("Select a local AEOZdash interface."))
        config.set_nested_value("server/aeozdash/host", host)
        config.to_config_file()
    except (OSError, ValueError) as error:
        return Error(tr("Can not save the AEOZdash interface: {error}", error=error))
    return Success(
        tr(
            "Saved AEOZdash listening interface {host}. Use Restart AEOZdash before scanning the "
            "new address.",
            host=host,
        )
    )


def _phone_page(link: PhoneOrientationLink, token: str, message: str = "") -> str:
    """Render a small standalone page for sensor reading and applying the selected plane."""
    with using_display_language(link.language):
        options = [
            Option(
                f"{index + 1}: {plane.get('name') or tr('plane')}",
                value=str(index),
                selected=index == 0,
            )
            for index, plane in enumerate(link.planes)
        ]
        page = Div(
            P(tr("PV plane orientation"), cls="text-xl font-semibold"),
            P(message, aria_live="polite") if message else None,
            P(tr("Select the plane, hold the phone flat against it, then read the orientation.")),
            FormLabel(tr("PV plane"), fr="pv-phone-plane"),
            Select(*options, name="plane", id="pv-phone-plane"),
            Button(
                tr("Read phone orientation"),
                type="button",
                data_pv_orientation_start=True,
                data_reading=tr("Hold the phone steady for 2 seconds…"),
                data_unavailable=tr("This browser does not provide orientation sensors."),
                data_denied=tr("Phone sensor permission was denied."),
                data_timeout=tr("No stable sensor reading was available."),
                data_cancelled=tr("Phone reading canceled."),
                data_ready=tr("Corrected azimuth {azimuth}°, tilt {tilt}°. Ready to set."),
            ),
            Span(tr("No reading yet."), data_pv_orientation_status=True, aria_live="polite"),
            Form(
                Input(type="hidden", name="declination", value=str(link.declination)),
                Input(type="hidden", name="plane", value="0", data_pv_orientation_plane=True),
                Input(type="hidden", name="azimuth", data_pv_orientation_azimuth=True),
                Input(type="hidden", name="tilt", data_pv_orientation_tilt=True),
                Button(tr("Set this orientation"), type="submit", cls=ButtonT.primary),
                method="post",
                id="pv-phone-apply",
            ),
            cls="mx-auto grid max-w-md gap-4 p-5",
            data_pv_orientation_phone=True,
        )
    html = to_xml(page)
    return (
        f'<!doctype html><html lang="{escape(link.language, quote=True)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>PV plane orientation</title><style>body{font:18px system-ui;margin:0}"
        "main{max-width:36rem;margin:auto;padding:1rem}select,button{font:inherit;padding:.75rem;"
        "width:100%;margin:.25rem 0}button{min-height:3rem}</style></head><body>"
        f"<main>{html}</main><script>{_PHONE_SCRIPT}</script></body></html>"
    )


_PHONE_SCRIPT = """
const form = document.querySelector('#pv-phone-apply');
const plane = document.querySelector('#pv-phone-plane');
const status = document.querySelector('[data-pv-orientation-status]');
plane.addEventListener('change', () => {
  form.querySelector('[data-pv-orientation-plane]').value = plane.value;
  form.querySelector('[data-pv-orientation-azimuth]').value = '';
  form.querySelector('[data-pv-orientation-tilt]').value = '';
  status.textContent = 'Read the phone orientation for the selected plane.';
});
document.querySelector('[data-pv-orientation-start]').addEventListener('click', async (event) => {
  const button = event.currentTarget;
  const SensorEvent = window.DeviceOrientationEvent;
  if (!SensorEvent) { status.textContent = button.dataset.unavailable; return; }
  if (typeof SensorEvent.requestPermission === 'function') {
    try { if (await SensorEvent.requestPermission(true) !== 'granted') throw new Error(); }
    catch { status.textContent = button.dataset.denied; return; }
  }
  const samples = [];
  status.textContent = button.dataset.reading;
  const read = (event) => {
    const heading = Number.isFinite(event.webkitCompassHeading) ? event.webkitCompassHeading
      : (event.type === 'deviceorientationabsolute' || event.absolute === true)
        && Number.isFinite(event.alpha) ? 360 - event.alpha : NaN;
    if (!Number.isFinite(heading) || !Number.isFinite(event.beta) || !Number.isFinite(event.gamma)) return;
    const rad = Math.PI / 180;
    const vertical = Math.abs(Math.cos(event.beta * rad) * Math.cos(event.gamma * rad));
    samples.push({azimuth:(heading + 360) % 360, tilt:Math.acos(Math.min(1, vertical)) / rad});
  };
  window.addEventListener('deviceorientationabsolute', read);
  window.addEventListener('deviceorientation', read);
  await new Promise(resolve => setTimeout(resolve, 2000));
  window.removeEventListener('deviceorientationabsolute', read);
  window.removeEventListener('deviceorientation', read);
  if (samples.length < 5) { status.textContent = button.dataset.timeout; return; }
  const x = samples.reduce((sum, item) => sum + Math.cos(item.azimuth * Math.PI / 180), 0);
  const y = samples.reduce((sum, item) => sum + Math.sin(item.azimuth * Math.PI / 180), 0);
  const correction = Number(form.querySelector('[name=declination]').value) || 0;
  const azimuth = (Math.atan2(y, x) * 180 / Math.PI + correction + 360) % 360;
  const tilt = samples.reduce((sum, item) => sum + item.tilt, 0) / samples.length;
  form.querySelector('[data-pv-orientation-plane]').value = plane.value;
  form.querySelector('[data-pv-orientation-azimuth]').value = azimuth.toFixed(1);
  form.querySelector('[data-pv-orientation-tilt]').value = tilt.toFixed(1);
  status.textContent = button.dataset.ready.replace('{azimuth}', azimuth.toFixed(1)).replace('{tilt}', tilt.toFixed(1));
});
"""


def _apply_phone_orientation(services: PageServices, token: str, form: Any) -> HTMLResponse:
    """Apply a phone reading to the plane selected in the temporary link."""
    link = PHONE_ORIENTATION_LINKS.get(token)
    if link is None:
        return HTMLResponse(
            "<p>This phone link has expired. Create a new QR code.</p>", status_code=410
        )
    try:
        index = int(str(form.get("plane", "")))
        azimuth = float(str(form.get("azimuth", "")))
        tilt = float(str(form.get("tilt", "")))
        if (
            not 0 <= index < len(link.planes)
            or not math.isfinite(azimuth)
            or not math.isfinite(tilt)
        ):
            raise ValueError
        PVForecastPlaneSetting(surface_azimuth=azimuth, surface_tilt=tilt)
    except (ValueError, TypeError, ValidationError):
        return HTMLResponse("<p>Read a valid orientation before setting it.</p>", status_code=400)
    error = change_entry(
        services.aeoz,
        PV_PLANES,
        index,
        link.planes[index],
        {"surface_azimuth": azimuth, "surface_tilt": tilt},
        VisitorView(),
    )
    if error:
        return HTMLResponse(f"<p>{escape(error)}</p>", status_code=409)
    planes = list(link.planes)
    planes[index] = {
        **planes[index],
        "surface_azimuth": azimuth,
        "surface_tilt": tilt,
    }
    PHONE_ORIENTATION_LINKS.update_planes(token, planes)
    updated = PHONE_ORIENTATION_LINKS.get(token)
    if updated is None:
        return HTMLResponse(
            "<p>This phone link has expired. Create a new QR code.</p>", status_code=410
        )
    return HTMLResponse(_phone_page(updated, token, f"Set orientation for plane {index + 1}."))


def register_routes(app: Any, services: PageServices) -> None:
    """Register phone-only page and QR image routes."""

    @app.get(f"{PHONE_LINK_PATH}/{{token}}")
    def get_phone_orientation(token: str) -> HTMLResponse:
        link = PHONE_ORIENTATION_LINKS.get(token)
        if link is None:
            return HTMLResponse(
                "<p>This phone link has expired. Create a new QR code.</p>", status_code=410
            )
        return HTMLResponse(_phone_page(link, token))

    @app.post(f"{PHONE_LINK_PATH}/{{token}}")
    async def post_phone_orientation(token: str, request: Request) -> HTMLResponse:
        return _apply_phone_orientation(services, token, await request.form())
