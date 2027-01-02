"""AEOZdash shell styling, color theme and small interaction helpers for MonsterUI.

The color theme ``uk-theme-aeoz`` is derived from the AEOZ logo: its yellow (``#f4e338``), its
gray (``#aaaaaa``) and the green-tinted near-white of its dark variant (``#eaf3ed``). The primary
color is a yellow-green between the logo yellow and that green tint. Light mode uses gray
neutrals and the primary green as focus ring; dark mode uses neutrals tinted to the green hue and
the logo yellow as focus ring.
"""

import colorsys
import json
from typing import Any
from urllib.parse import quote

from aeoz.applications.aeozdash.components.html import (
    Meta,
    NotStr,
    Script,
    Style,
    def_htmx_cfg,
    scrollspy_style,
)
from aeoz.applications.aeozdash.context import ASSETS_DIRECTORY, COLOR_MODE_COOKIE

#: Name of the Franken UI theme class that carries the AEOZdash palette.
AEOZDASH_THEME_CLASS = "uk-theme-aeoz"

#: Browser local storage key of the color mode chosen by the user: ``auto``, ``light`` or ``dark``.
AEOZDASH_MODE_STORAGE_KEY = "aeozdash.mode"

#: Directory of the vendored frontend libraries (htmx, fasthtml-js, Franken UI, Tailwind CSS,
#: highlight.js).
VENDOR_DIR = ASSETS_DIRECTORY / "vendor"

#: Color variables of the AEOZdash palette per mode, as Franken UI ``"<hue> <saturation>% <lightness>%"``.
#: ``chart-1`` to ``chart-8`` are the colors of the data series of plots (ADR 0027): hues 45 degrees
#: apart in OKLCH, starting at the primary green, in an order that keeps neighbours apart also
#: for color-blind readers; the dark steps are lighter for the dark card.
AEOZDASH_PALETTE: dict[str, dict[str, str]] = {
    "light": {
        "background": "0 0% 100%",
        "foreground": "0 0% 9%",
        "muted": "0 0% 96%",
        "muted-foreground": "0 0% 40%",
        "popover": "0 0% 100%",
        "popover-foreground": "0 0% 9%",
        "card": "0 0% 100%",
        "card-foreground": "0 0% 9%",
        "border": "0 0% 88%",
        "input": "0 0% 88%",
        "primary": "90 65% 30%",
        "primary-foreground": "0 0% 100%",
        "secondary": "0 0% 96%",
        "secondary-foreground": "0 0% 9%",
        "accent": "55 89% 92%",
        "accent-foreground": "90 65% 20%",
        "destructive": "0 72% 45%",
        "destructive-foreground": "0 0% 98%",
        "ring": "90 65% 30%",
        "chart-1": "85.8 94.2% 27.1%",  # green
        "chart-2": "279.4 40.4% 52%",  # violet
        "chart-3": "170.8 91.5% 27.8%",  # teal
        "chart-4": "20.9 85.4% 40.2%",  # orange
        "chart-5": "192 98.8% 31.8%",  # cyan
        "chart-6": "44.7 91.1% 43.9%",  # yellow
        "chart-7": "225.6 59.1% 55.9%",  # blue
        "chart-8": "335.3 47% 49.6%",  # rose
    },
    "dark": {
        "background": "140 12% 8%",
        "foreground": "140 30% 94%",
        "muted": "140 8% 16%",
        "muted-foreground": "140 6% 67%",
        "popover": "140 10% 11%",
        "popover-foreground": "140 30% 94%",
        "card": "140 10% 11%",
        "card-foreground": "140 30% 94%",
        "border": "140 8% 20%",
        "input": "140 8% 20%",
        "primary": "80 75% 55%",
        "primary-foreground": "90 60% 10%",
        "secondary": "140 8% 16%",
        "secondary-foreground": "140 30% 94%",
        "accent": "140 8% 18%",
        "accent-foreground": "54.6 89.4% 58.8%",
        "destructive": "0 62.8% 45%",
        "destructive-foreground": "0 0% 98%",
        "ring": "54.6 89.4% 58.8%",
        "chart-1": "91.7 46.1% 45.1%",  # green
        "chart-2": "279.2 53.7% 65.3%",  # violet
        "chart-3": "171.1 88% 36.1%",  # teal
        "chart-4": "18.1 70.9% 56.9%",  # orange
        "chart-5": "191.7 96.2% 40.8%",  # cyan
        "chart-6": "44.7 92.9% 38.8%",  # yellow
        "chart-7": "224.5 82.5% 68.6%",  # blue
        "chart-8": "337 62.2% 63.7%",  # rose
    },
}


def hsl_to_hex(hsl: str) -> str:
    """Convert a Franken UI color value to a hex color.

    Args:
        hsl (str): Color as ``"<hue> <saturation>% <lightness>%"``, e.g. ``"90 65% 30%"``.

    Returns:
        str: The color as ``"#rrggbb"``.

    Raises:
        ValueError: If ``hsl`` is not of the expected form.
    """
    parts = hsl.replace("%", "").split()
    if len(parts) != 3:
        raise ValueError(f"Invalid HSL color value: '{hsl}'")
    hue, saturation, lightness = (float(part) for part in parts)
    red, green, blue = colorsys.hls_to_rgb(hue / 360, lightness / 100, saturation / 100)
    return "#" + "".join(f"{round(channel * 255):02x}" for channel in (red, green, blue))


def _checkmark_image(fill: str, mark: str) -> str:
    """Return a CSS ``url()`` with a checked box in the given colors.

    Franken UI draws checked checkboxes and radio buttons with an SVG image whose colors are
    fixed per theme, so the AEOZdash theme has to provide its own.

    Args:
        fill (str): Hex color of the box.
        mark (str): Hex color of the check mark.

    Returns:
        str: The CSS ``url("data:image/svg+xml,...")`` value.
    """
    svg = (
        "<svg width='15' height='15' viewBox='0 0 15 15' xmlns='http://www.w3.org/2000/svg'>"
        f"<rect width='100%' height='100%' fill='{fill}'/>"
        "<path d='M11.47 3.73L6.95 11.37 3.7 8.71 4.55 7.79 6.75 9.79 10.6 3.91Z' "
        f"fill='{mark}'/></svg>"
    )
    encoded = quote(svg, safe="")
    return f'url("data:image/svg+xml,{encoded}")'


def _theme_css() -> str:
    """Return the CSS that defines the ``uk-theme-aeoz`` palette for light and dark mode.

    Returns:
        str: CSS rules for ``.uk-theme-aeoz`` and ``.dark.uk-theme-aeoz``.
    """
    rules: list[str] = []
    for mode, selector in (
        ("light", f".{AEOZDASH_THEME_CLASS}"),
        ("dark", f".dark.{AEOZDASH_THEME_CLASS}"),
    ):
        palette = AEOZDASH_PALETTE[mode]
        checkmark = _checkmark_image(
            hsl_to_hex(palette["primary"]), hsl_to_hex(palette["primary-foreground"])
        )
        declarations = [f"--{name}: {value};" for name, value in palette.items()]
        declarations.append(f"--uk-form-checkbox-image: {checkmark};")
        declarations.append(f"--uk-form-radio-image: {checkmark};")
        rules.append(f"{selector} {{ {' '.join(declarations)} }}")
    return "\n".join(rules)


AEOZDASH_THEME_STYLES = Style(_theme_css(), id="aeozdash-theme")

AEOZDASH_STYLES = Style(
    """
    *, *::before, *::after { box-sizing: border-box; }
    .uk-btn {
        max-width: 100%; height: auto; min-height: 2.5rem; padding: .5rem .85rem;
        line-height: 1.25; white-space: normal; overflow-wrap: normal;
    }
    .uk-btn.uk-btn-sm { min-height: 2rem; padding: .35rem .65rem; }
    .uk-btn.uk-btn-xs { min-height: 1.75rem; padding: .2rem .5rem; }
    .uk-btn.uk-btn-lg { min-height: 3rem; padding: .7rem 1rem; }
    html, body { min-height: 100%; }
    body { margin: 0; overflow-x: hidden; }
    .aeozdash-shell { min-height: 100vh; background: hsl(var(--background)); color: hsl(var(--foreground)); }
    .aeozdash-header {
        position: sticky; top: 0; z-index: 50; background: hsl(var(--card) / .97);
        border-bottom: 1px solid hsl(var(--border)); backdrop-filter: blur(8px);
    }
    .aeozdash-header-row {
        width: 100%; max-width: 100rem; min-height: 4.25rem; margin: 0 auto; padding: .5rem 1.25rem;
        display: flex; align-items: center; gap: 1.25rem;
    }
    .aeozdash-brand {
        flex: 0 0 auto; display: flex; align-items: center; gap: .65rem;
    }
    .aeozdash-brand img { height: 2.25rem; width: auto; object-fit: contain; }
    .aeozdash-device { display: inline-flex; align-items: center; gap: .75rem; }
    .aeozdash-device-picture {
        flex: 0 0 auto; display: flex; align-items: center; justify-content: center;
        width: 8rem; height: 5rem; border-radius: .375rem; background: #fff; padding: .25rem;
    }
    .aeozdash-device-small .aeozdash-device-picture { width: 4rem; height: 2.5rem; }
    .aeozdash-device-picture img { max-width: 100%; max-height: 100%; object-fit: contain; }
    .aeozdash-location-map { min-height: 22rem; overflow: hidden; border-radius: .375rem; }
    .leaflet-control-layers.leaflet-control-layers-expanded {
        border: 1px solid hsl(var(--border)) !important; border-radius: .5rem !important;
        background: hsl(var(--card)) !important; color: hsl(var(--card-foreground)) !important;
        box-shadow: 0 2px 8px rgb(0 0 0 / .18) !important;
    }
    .leaflet-control-layers-title {
        margin: 0 0 .35rem; padding: 0 0 .35rem; border-bottom: 1px solid hsl(var(--border));
        color: hsl(var(--foreground)); font-size: .75rem; font-weight: 650;
    }
    .leaflet-control-layers label { color: hsl(var(--card-foreground)); font-size: .8rem; }
    .leaflet-control-layers-selector { accent-color: hsl(var(--primary)); }
    .aeozdash-location-pin {
        width: 1.25rem !important; height: 1.25rem !important; margin: 0 !important;
        border: 3px solid white; border-radius: 50%; background: hsl(var(--primary));
        box-shadow: 0 1px 5px rgb(0 0 0 / .65);
    }
    .aeozdash-logo-dark { display: none !important; }
    .dark .aeozdash-logo-dark { display: block !important; }
    .dark .aeozdash-logo-light { display: none !important; }
    .aeozdash-brand-name { font-size: 1.05rem; font-weight: 700; }
    .aeozdash-brand-subtitle { color: hsl(var(--muted-foreground)); font-size: .75rem; }
    .aeozdash-nav-panel { flex: 1 1 auto; min-width: 0; display: flex; align-items: center; justify-content: space-between; gap: 1rem; }
    .aeozdash-nav { display: flex !important; align-items: center; gap: .25rem; padding: 0; }
    .aeozdash-nav li { margin: 0; }
    .aeozdash-nav-link {
        display: flex !important; align-items: center; gap: .5rem; white-space: nowrap;
        border-radius: .375rem; padding: .55rem .7rem !important;
    }
    .aeozdash-nav-link:hover, .aeozdash-nav-link.uk-active {
        color: hsl(var(--primary)); background: hsl(var(--primary) / .10);
    }
    .aeozdash-nav-link { border-bottom: 2px solid transparent; }
    .aeozdash-nav-link.uk-active { border-bottom-color: hsl(var(--ring)); }
    .aeozdash-header-tools { flex: 0 0 auto; display: flex; align-items: center; gap: .5rem; }
    .aeozdash-header-tools > select { display: block; width: 7.5rem; min-width: 0; }
    .aeozdash-language-form { display: flex; align-items: center; gap: .25rem; margin: 0; }
    .aeozdash-language-form > select { width: 7.5rem; min-width: 0; }
    .aeozdash-main { min-height: calc(100vh - 4.25rem); }
    .aeozdash-topbar {
        width: 100%; max-width: 100rem; min-height: 3.5rem; margin: 0 auto; display: flex;
        align-items: center; justify-content: space-between; padding: .55rem 1.25rem;
        background: hsl(var(--background));
        border-bottom: 1px solid hsl(var(--border));
    }
    .aeozdash-content {
        width: 100%; max-width: 100rem; min-width: 0; margin: 0 auto; padding: 1.25rem;
        overflow-wrap: anywhere;
    }
    .aeozdash-content > * { min-width: 0; }
    .aeozdash-content img { max-width: 100%; height: auto; }
    .aeozdash-loading-overlay {
        position: fixed; inset: 0; z-index: 45; display: grid; place-items: center;
        background: hsl(var(--background) / .58); backdrop-filter: blur(1px);
        opacity: 0; visibility: hidden; pointer-events: none;
        transition: opacity .14s ease, visibility 0s linear .14s;
    }
    .aeozdash-loading-overlay.htmx-request {
        opacity: 1; visibility: visible; pointer-events: auto;
        transition-delay: .08s, 0s;
    }
    .aeozdash-loading-spinner { color: hsl(var(--ring)); }
    .aeozdash-loading-spinner.uk-spinner > * > * { stroke-width: 2; }
    @media (prefers-reduced-motion: reduce) {
        .aeozdash-loading-spinner.uk-spinner > *,
        .aeozdash-loading-spinner.uk-spinner > * > * { animation-duration: 2.4s; }
    }
    .aeozdash-tree details.aeozdash-tree-node { border: 0; border-radius: 0; }
    .aeozdash-tree summary.aeozdash-tree-label {
        list-style: none; padding: .25rem .25rem; border-radius: .375rem;
    }
    .aeozdash-tree summary.aeozdash-tree-label::-webkit-details-marker { display: none; }
    .aeozdash-tree-chevron { transition: transform .15s ease; }
    .aeozdash-tree details[open] > summary > .aeozdash-tree-chevron { transform: rotate(90deg); }
    .aeozdash-tree-children {
        margin-left: .75rem; padding-left: .875rem; border-left: 1px solid hsl(var(--border));
    }
    .aeozdash-footer {
        width: 100%; max-width: 100rem; margin: 0 auto; padding: 0 1.25rem 1.25rem;
        color: hsl(var(--muted-foreground)); font-size: .8125rem;
    }
    .aeozdash-footer-links {
        display: grid !important; grid-template-columns: repeat(4, max-content);
        justify-content: start; align-items: center; gap: .75rem 1.5rem;
    }
    .aeozdash-footer-links > * { margin: 0; min-width: 0; }
    .aeozdash-footer-status { display: flex; align-items: center; gap: .45rem; min-height: 1.5rem; }
    .aeozdash-footer-status-dot { width: .5rem; height: .5rem; border-radius: 50%; flex: 0 0 auto; }
    .aeozdash-footer-status-dot.is-online { background: hsl(var(--primary)); }
    .aeozdash-footer-status-dot.is-offline { background: hsl(var(--destructive)); }
    .aeozdash-footer-status-link { color: inherit; overflow-wrap: anywhere; }
    .aeozdash-page-heading { font-size: 1.25rem; font-weight: 650; margin: 0; }
    .aeozdash-status-dot { width: .55rem; height: .55rem; border-radius: 999px; background: hsl(var(--primary)); display: inline-block; }
    .aeozdash-section { border: 1px solid hsl(var(--border)); border-radius: .4rem; background: hsl(var(--card)); }
    .aeozdash-section > summary { padding: .9rem 1rem; }
    .aeozdash-section[open] > summary { border-bottom: 1px solid hsl(var(--border)); }
    .aeozdash-section > div { padding: 1rem; }
    .aeozdash-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; }
    .aeozdash-config-readonly-toggle { display: flex; align-items: center; gap: .625rem; }
    .aeozdash-config-readonly-toggle > input { flex: 0 0 auto; margin: 0; }
    .aeozdash-config-settings { display: grid; gap: .625rem; }
    .aeozdash-config-section > summary { padding: .55rem .75rem; }
    .aeozdash-config-section > summary h3 {
        margin: 0; font-size: 1rem; line-height: 1.5rem; font-weight: 600;
    }
    .aeozdash-config-section > div { margin-top: 0; }
    details:not(.aeozdash-tree-node) > summary.aeozdash-admin-action-summary {
        display: grid; grid-template-columns: .45rem minmax(0, 1fr);
        align-items: start; gap: .5rem; min-width: 0;
    }
    .aeozdash-admin-action-row {
        display: grid; grid-column: 2; grid-template-columns: 1.25rem minmax(0, 1fr);
        align-items: start; gap: .5rem .75rem; min-width: 0; flex: 1 1 0;
    }
    .aeozdash-admin-action-row > uk-icon { display: inline-flex; justify-content: center; }
    .aeozdash-admin-action-content { display: grid; gap: .4rem; min-width: 0; }
    .aeozdash-admin-action-controls { display: flex; align-items: center; flex-wrap: wrap; gap: .5rem; min-width: 0; }
    .aeozdash-admin-action-button { width: auto; min-width: 0; flex: 0 1 auto; justify-content: center; justify-self: start; }
    .aeozdash-admin-action-control { width: auto; max-width: 100%; min-width: 0; margin: 0; }
    .aeozdash-admin-filename { display: flex; align-items: center; flex-wrap: wrap; gap: .4rem; min-width: 0; }
    .aeozdash-admin-file-tag { width: auto; min-width: 0; flex: 1 1 8rem; }
    .aeozdash-admin-action-status:empty { display: none; }
    .aeozdash-admin-action-description { margin-top: .5rem; color: hsl(var(--muted-foreground)); }
    .aeozdash-json-editor { min-height: 32rem; resize: vertical; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; line-height: 1.55; tab-size: 2; }
    .aeozdash-card-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(18rem, 1fr)); gap: .75rem; }
    .aeozdash-config-set { flex: 0 0 auto; min-width: 4rem; white-space: nowrap; overflow-wrap: normal; }
    summary { cursor: pointer; }
    details:not(.aeozdash-tree-node) > summary {
        display: flex; align-items: center; gap: .5rem; list-style: none;
    }
    details:not(.aeozdash-tree-node) > summary::before {
        content: ""; flex: 0 0 .45rem; width: .45rem; height: .45rem;
        border-right: 1.5px solid currentColor; border-bottom: 1.5px solid currentColor;
        transform: rotate(-45deg); transition: transform .15s ease;
    }
    details:not(.aeozdash-tree-node)[open] > summary::before { transform: rotate(45deg); }
    details > summary::-webkit-details-marker { display: none; }
    @media (max-width: 1199px) {
        .aeozdash-header-row { padding: .5rem .875rem; justify-content: space-between; position: relative; }
        .aeozdash-nav-panel {
            display: none; position: absolute; top: 100%; left: 0; right: 0; align-items: stretch;
            padding: .75rem .875rem; background: hsl(var(--card)); border-bottom: 1px solid hsl(var(--border));
            box-shadow: 0 12px 28px rgb(0 0 0 / .14);
        }
        .aeozdash-nav-panel.aeozdash-open { display: block; }
        .aeozdash-nav { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .25rem; }
        .aeozdash-nav-link { width: 100%; }
        .aeozdash-header-tools { width: 100%; margin-top: .75rem; padding-top: .75rem; border-top: 1px solid hsl(var(--border)); }
        .aeozdash-topbar { padding: .55rem .875rem; }
        .aeozdash-content { padding: .875rem; }
        .aeozdash-footer { padding: 0 .875rem .875rem; }
        .aeozdash-footer-links { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    }
    @media (min-width: 1200px) { .aeozdash-mobile-only { display: none !important; } }
    """
)


# JavaScript statement that writes the resolved color mode of the local variable ``dark`` to the
# cookie the server renders the plots by (ADR 0026), for the paths of this AEOZdash, also under
# Home Assistant Ingress.
WRITE_MODE_COOKIE_JS = (
    f"document.cookie = '{COLOR_MODE_COOKIE}=' + (dark ? 'dark' : 'light')"
    " + '; path=' + location.pathname.replace(/[^/]*$/, '') + '; max-age=31536000; SameSite=Lax';"
)


AEOZDASH_SCRIPT = Script(
    """
    (() => {
      const root = document.documentElement;
      let requestedWizardStep = null;
      const isDark = () => root.classList.contains('dark');
      window.aeozdashTheme = { isDark };

      // Color mode: auto (follow the system), light or dark; the palette itself is fixed.
      const modeKey = '__AEOZDASH_MODE_STORAGE_KEY__';
      const systemDark = window.matchMedia('(prefers-color-scheme: dark)');
      const storedMode = () => {
        try { return localStorage.getItem(modeKey) || 'auto'; } catch (error) { return 'auto'; }
      };
      const applyMode = (mode) => {
        const dark = mode === 'dark' || (mode !== 'light' && systemDark.matches);
        // Before the class change reloads the page content in the new mode
        __AEOZDASH_WRITE_MODE_COOKIE__
        root.classList.toggle('dark', dark);
        root.dataset.aeozdashMode = mode;
        document.querySelectorAll('[data-aeozdash-mode-select]').forEach((select) => { select.value = mode; });
      };
      document.addEventListener('change', (event) => {
        if (!event.target.matches?.('[data-aeozdash-mode-select]')) return;
        try { localStorage.setItem(modeKey, event.target.value); } catch (error) { /* private mode */ }
        applyMode(event.target.value);
      });
      systemDark.addEventListener('change', () => applyMode(storedMode()));
      // Tabs share the cookie: the tab the visitor turns to renders in its own mode again
      const claimMode = () => { const dark = isDark(); __AEOZDASH_WRITE_MODE_COOKIE__ };
      document.addEventListener('visibilitychange', () => { if (!document.hidden) claimMode(); });
      window.addEventListener('pageshow', claimMode);
      document.addEventListener('DOMContentLoaded', () => applyMode(storedMode()));

      const closeMenu = () => document.querySelector('.aeozdash-nav-panel')?.classList.remove('aeozdash-open');

      const locationMaps = new WeakMap();
      const ensureLeaflet = (canvas) => {
        if (window.L) return Promise.resolve();
        if (window.aeozdashLeafletLoading) return window.aeozdashLeafletLoading;
        window.aeozdashLeafletLoading = new Promise((resolve, reject) => {
          const stylesheet = document.createElement('link');
          stylesheet.rel = 'stylesheet';
          stylesheet.href = canvas.dataset.leafletCssUrl;
          document.head.appendChild(stylesheet);
          const script = document.createElement('script');
          script.src = canvas.dataset.leafletJsUrl;
          script.onload = resolve;
          script.onerror = reject;
          document.head.appendChild(script);
        });
        return window.aeozdashLeafletLoading;
      };
      const openLocationMap = async (button) => {
        const panel = document.getElementById('wizard-location-map-panel');
        const canvas = document.getElementById('wizard-location-map-canvas');
        const output = document.getElementById('wizard-location-map-coordinate');
        const latitudeInput = document.getElementById('wizard-location-map-latitude');
        const longitudeInput = document.getElementById('wizard-location-map-longitude');
        if (!panel || !canvas || !output || !latitudeInput || !longitudeInput) return;
        panel.hidden = false;
        try {
          await ensureLeaflet(canvas);
        } catch (error) {
          output.textContent = 'The map library is unavailable. Enter coordinates manually.';
          return;
        }
        if (!window.L) {
          output.textContent = 'The map library is unavailable. Enter coordinates manually.';
          return;
        }
        const parseCoordinate = (value) => value === '' ? NaN : Number(value);
        const latitude = parseCoordinate(button.dataset.latitude || '');
        const longitude = parseCoordinate(button.dataset.longitude || '');
        const hasCoordinates = Number.isFinite(latitude) && Number.isFinite(longitude)
          && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180;
        let state = locationMaps.get(canvas);
        const initial = hasCoordinates
          ? [latitude, longitude]
          : state ? state.marker.getLatLng() : [51.1657, 10.4515];
        const zoom = Number(button.dataset.zoom) || (hasCoordinates ? 15 : state ? state.map.getZoom() : 6);
        const setPoint = (point) => {
          state.marker.setLatLng(point);
          latitudeInput.value = point.lat.toFixed(7);
          longitudeInput.value = point.lng.toFixed(7);
          output.textContent = `Latitude ${latitudeInput.value}°, longitude ${longitudeInput.value}°`;
        };
        if (!state) {
          const map = window.L.map(canvas, { zoomControl: false, maxZoom: 19 });
          window.L.tileLayer(canvas.dataset.tileUrl, {
            maxZoom: 19,
            updateWhenIdle: true,
            keepBuffer: 1,
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          }).addTo(map);
          const marker = window.L.marker(initial, {
            draggable: true,
            icon: window.L.divIcon({ className: 'aeozdash-location-pin', iconSize: [20, 20], iconAnchor: [10, 10] })
          }).addTo(map);
          state = { map, marker };
          locationMaps.set(canvas, state);
          map.on('click', (event) => setPoint(event.latlng));
          marker.on('dragend', () => setPoint(marker.getLatLng()));
        } else {
          state.map.setView(initial, zoom);
          setPoint(initial);
        }
        setPoint(state.marker.getLatLng());
        if (hasCoordinates) state.map.setView(initial, zoom);
        window.requestAnimationFrame(() => state.map.invalidateSize());
      };

      const roofPreviewMaps = new WeakMap();
      const roofPreviewColors = ['#d946ef', '#0ea5e9', '#f59e0b', '#22c55e', '#ef4444', '#8b5cf6'];
      const roofCandidates = (card) => Array.from(card.querySelectorAll('[data-pv-roof-candidate]'));
      const roofCandidateColor = (candidate, index) => candidate.dataset.roofColor || roofPreviewColors[index % roofPreviewColors.length];
      const observedRoofModels = new WeakSet();
      const roofGeometry = (candidate) => {
        try {
          const value = JSON.parse(candidate.dataset.geometry || '[]');
          if (!Array.isArray(value)) return [];
          if (value.length && typeof value[0]?.[0] === 'number') return [value];
          return value.filter((ring) => Array.isArray(ring) && ring.length >= 3);
        } catch (error) {
          return [];
        }
      };
      const roofModelGeometry = (candidate) => {
        const rings = roofGeometry(candidate);
        if (candidate.dataset.modelType !== 'orientation-schematic') return rings;
        const azimuth = Number(candidate.dataset.azimuth);
        const tilt = Number(candidate.dataset.tilt);
        if (!Number.isFinite(azimuth) || !Number.isFinite(tilt)) return rings;
        const radians = azimuth * Math.PI / 180;
        const slope = Math.tan(Math.min(tilt, 80) * Math.PI / 180);
        const points = rings.flat();
        if (!points.length) return rings;
        const dot = (point) => point[0] * Math.sin(radians) + point[1] * Math.cos(radians);
        const highest = Math.max(...points.map(dot));
        return rings.map((ring) => ring.map((point) => [point[0], point[1], (highest - dot(point)) * slope]));
      };
      const roofCamera = (points) => {
        const centerX = points.reduce((sum, point) => sum + point[0], 0) / points.length;
        const centerY = points.reduce((sum, point) => sum + point[1], 0) / points.length;
        const highest = Math.max(...points.map((point) => point[2] || 0));
        const horizontalOffset = 5 / Math.sqrt(2);
        const camera = [centerX - horizontalOffset, centerY - horizontalOffset, highest + 20];
        const target = [centerX, centerY, highest];
        const normalize = (vector) => {
          const length = Math.hypot(...vector) || 1;
          return vector.map((value) => value / length);
        };
        const cross = (first, second) => [
          first[1] * second[2] - first[2] * second[1],
          first[2] * second[0] - first[0] * second[2],
          first[0] * second[1] - first[1] * second[0]
        ];
        const dot = (first, second) => first.reduce((sum, value, index) => sum + value * second[index], 0);
        const forward = normalize(target.map((value, index) => value - camera[index]));
        const right = normalize(cross(forward, [0, 0, 1]));
        const up = cross(right, forward);
        const project = (point) => {
          const relative = point.map((value, index) => value - camera[index]);
          const depth = dot(relative, forward);
          return { point: [dot(relative, right) / depth, dot(relative, up) / depth], depth };
        };
        return { project };
      };
      const renderRoofModel = (card, selectedIndex = -1) => {
        const model = card.querySelector('[data-pv-roof-model]');
        if (!model) return;
        const faces = roofCandidates(card)
          .flatMap((candidate, index) => roofModelGeometry(candidate).map((ring) => ({ candidate, index, ring })));
        const worldPoints = faces.flatMap((face) => face.ring);
        if (!worldPoints.length) {
          const message = document.createElement('p');
          message.className = 'text-sm text-muted-foreground';
          message.textContent = model.dataset.noGeometry;
          model.replaceChildren(message);
          return;
        }
        const camera = roofCamera(worldPoints);
        for (const face of faces) {
          const projected = face.ring.map(camera.project);
          face.depth = projected.reduce((sum, point) => sum + point.depth, 0) / projected.length;
          face.projected = projected.map((point) => point.point);
        }
        faces.sort((first, second) => second.depth - first.depth);
        const points = faces.flatMap((face) => face.projected);
        const minX = Math.min(...points.map((point) => point[0]));
        const maxX = Math.max(...points.map((point) => point[0]));
        const minY = Math.min(...points.map((point) => point[1]));
        const maxY = Math.max(...points.map((point) => point[1]));
        const width = Math.max(20, model.clientWidth);
        const height = Math.max(20, model.clientHeight);
        const scaleX = (width - 20) / Math.max(1, maxX - minX);
        const scaleY = (height - 20) / Math.max(1, maxY - minY);
        const project = (point) => [10 + (point[0] - minX) * scaleX, 10 + (maxY - point[1]) * scaleY];
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
        svg.setAttribute('width', String(width));
        svg.setAttribute('height', String(height));
        svg.setAttribute('preserveAspectRatio', 'none');
        svg.style.display = 'block';
        svg.style.position = 'absolute';
        svg.style.inset = '0';
        svg.style.width = '100%';
        svg.style.height = '100%';
        svg.style.maxWidth = 'none';
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', model.getAttribute('aria-label') || '3D roof preview');
        for (const face of faces) {
          const polygon = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
          polygon.setAttribute('points', face.projected.map((point) => project(point).join(',')).join(' '));
          polygon.setAttribute('fill', roofCandidateColor(face.candidate, face.index));
          polygon.setAttribute('fill-opacity', face.index === selectedIndex ? '0.85' : '0.48');
          polygon.setAttribute('stroke', face.index === selectedIndex ? '#111827' : '#334155');
          polygon.setAttribute('stroke-width', face.index === selectedIndex ? '3' : '1.5');
          polygon.dataset.candidateIndex = String(face.index);
          polygon.style.cursor = 'pointer';
          polygon.addEventListener('click', () => selectRoofCandidate(card, face.candidate));
          svg.appendChild(polygon);
          const center = face.projected.reduce((sum, point) => {
            const projected = project(point);
            return [sum[0] + projected[0] / face.ring.length, sum[1] + projected[1] / face.ring.length];
          }, [0, 0]);
          const label = document.createElementNS('http://www.w3.org/2000/svg', 'text');
          label.setAttribute('x', String(center[0]));
          label.setAttribute('y', String(center[1]));
          label.setAttribute('text-anchor', 'middle');
          label.setAttribute('dominant-baseline', 'central');
          label.setAttribute('fill', '#111827');
          label.setAttribute('font-size', '16');
          label.setAttribute('font-weight', '700');
          label.textContent = String(face.index + 1);
          svg.appendChild(label);
        }
        model.replaceChildren(svg);
      };
      const selectRoofCandidate = (card, candidate) => {
        const index = Number(candidate.dataset.candidateIndex);
        card.querySelectorAll('[data-pv-roof-candidate]').forEach((item) => {
          const selected = item === candidate;
          item.classList.toggle('uk-active', selected);
          item.setAttribute('aria-pressed', String(selected));
        });
        const form = document.querySelector('#wizard [data-pv-orientation-start]')?.closest('form');
        if (form) {
          if (candidate.dataset.azimuth) form.querySelector('[data-pv-orientation-azimuth]').value = candidate.dataset.azimuth;
          if (candidate.dataset.tilt) form.querySelector('[data-pv-orientation-tilt]').value = candidate.dataset.tilt;
          const status = form.querySelector('[data-pv-orientation-status]');
          if (status) status.textContent = `${candidate.dataset.source}: review the values, then apply to save.`;
        }
        const state = roofPreviewMaps.get(card);
        if (state) {
          state.layers.forEach(({ layer, itemIndex }) => layer.setStyle({
            color: itemIndex === index ? '#111827' : roofCandidateColor(roofCandidates(card)[itemIndex], itemIndex),
            fillOpacity: itemIndex === index ? 0.8 : 0.4,
            weight: itemIndex === index ? 4 : 2
          }));
        }
        renderRoofModel(card, index);
      };
      const roofModelResizeObserver = new ResizeObserver((entries) => {
        for (const entry of entries) {
          const card = entry.target.closest('[data-pv-roof-results]');
          if (card) renderRoofModel(card);
        }
      });
      const initializeRoofPreview = async (card) => {
        const canvas = card.querySelector('#wizard-pv-roof-map');
        if (!canvas) return;
        const model = card.querySelector('[data-pv-roof-model]');
        if (model && !observedRoofModels.has(model)) {
          observedRoofModels.add(model);
          model.style.position = 'relative';
          model.style.overflow = 'hidden';
          roofModelResizeObserver.observe(model);
        }
        renderRoofModel(card);
        try { await ensureLeaflet(canvas); } catch (error) { return; }
        if (!window.L) return;
        const previous = roofPreviewMaps.get(card);
        if (previous?.container === canvas && canvas.isConnected) return;
        if (previous) {
          previous.map.remove();
          roofPreviewMaps.delete(card);
        }
        const latitude = Number(canvas.dataset.latitude);
        const longitude = Number(canvas.dataset.longitude);
        if (!Number.isFinite(latitude) || !Number.isFinite(longitude)) return;
        const map = window.L.map(canvas, { zoomControl: true, maxZoom: 19 }).setView([latitude, longitude], 19);
        const street = window.L.tileLayer(canvas.dataset.tileUrl, {
          maxZoom: 19,
          updateWhenIdle: true,
          keepBuffer: 1,
          attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        });
        const layers = [];
        if (canvas.dataset.aerialAvailable === 'true' && canvas.dataset.aerialTileUrl) {
          const aerial = window.L.tileLayer(canvas.dataset.aerialTileUrl, {
            maxZoom: 19,
            updateWhenIdle: true,
            keepBuffer: 1,
            attribution: 'Datenquelle: Bayerische Vermessungsverwaltung – www.geodaten.bayern.de; Copernicus Sentinel-2 Daten 2018, verarbeitet durch das BKG'
          }).addTo(map);
          const layersControl = window.L.control.layers(
            { [canvas.dataset.streetLabel]: street, [canvas.dataset.aerialLabel]: aerial },
            null,
            { collapsed: false }
          ).addTo(map);
          const layersHeading = document.createElement('div');
          layersHeading.className = 'leaflet-control-layers-title';
          layersHeading.textContent = canvas.dataset.layerControlLabel;
          layersControl.getContainer().prepend(layersHeading);
          layersControl.getContainer().setAttribute('aria-label', canvas.dataset.layerControlLabel);
        } else street.addTo(map);
        const candidates = roofCandidates(card);
        const bounds = [];
        candidates.forEach((candidate, index) => {
          for (const ring of roofGeometry(candidate)) {
            const coordinates = ring.map((point) => [latitude + point[1] / 111132, longitude + point[0] / (111320 * Math.cos(latitude * Math.PI / 180))]);
            if (coordinates.length < 3) continue;
            const layer = window.L.polygon(coordinates, {
              color: roofCandidateColor(candidate, index),
              fillColor: roofCandidateColor(candidate, index),
              fillOpacity: 0.4,
              weight: 2
            }).addTo(map);
            layer.bindTooltip(`${index + 1}. ${candidate.textContent.trim()}`);
            layer.on('click', () => selectRoofCandidate(card, candidate));
            layers.push({ layer, itemIndex: index });
            bounds.push(layer.getBounds());
          }
        });
        if (bounds.length === 0) {
          window.L.circleMarker([latitude, longitude], {
            radius: 7,
            color: '#111827',
            fillColor: '#facc15',
            fillOpacity: 1,
            weight: 2
          }).addTo(map).bindTooltip(canvas.dataset.locationLabel);
        }
        roofPreviewMaps.set(card, { map, layers, container: canvas });
        if (bounds.length) map.fitBounds(window.L.latLngBounds(bounds), { maxZoom: 19, padding: [24, 24] });
        window.requestAnimationFrame(() => map.invalidateSize());
      };

      document.addEventListener('click', (event) => {
        const mapButton = event.target.closest('[data-location-map-open]');
        if (mapButton) void openLocationMap(mapButton);
        if (event.target.closest('[data-location-map-close]')) {
          const panel = document.getElementById('wizard-location-map-panel');
          if (panel) panel.hidden = true;
        }
        if (event.target.closest('[data-aeozdash-menu-toggle]')) {
          document.querySelector('.aeozdash-nav-panel')?.classList.toggle('aeozdash-open');
        }
        const nav = event.target.closest('.aeozdash-nav-link');
        if (nav) {
          document.querySelectorAll('.aeozdash-nav-link').forEach((item) => item.classList.remove('uk-active'));
          nav.classList.add('uk-active');
          const heading = document.querySelector('[data-aeozdash-page-title]');
          if (heading) heading.textContent = nav.dataset.pageTitle || nav.textContent.trim();
          closeMenu();
        }
      });

      const validateJson = (editor) => {
        const message = document.querySelector('[data-json-error]');
        try {
          JSON.parse(editor.value);
          editor.setCustomValidity('');
          editor.removeAttribute('aria-invalid');
          if (message) {
            message.textContent = '';
            message.hidden = true;
          }
          return true;
        } catch (error) {
          editor.setCustomValidity(error.message);
          editor.setAttribute('aria-invalid', 'true');
          if (message) {
            message.textContent = `Invalid JSON: ${error.message}`;
            message.hidden = false;
          }
          return false;
        }
      };

      document.addEventListener('input', (event) => {
        if (event.target.matches('[data-json-editor]')) validateJson(event.target);
      });
      document.addEventListener('keydown', (event) => {
        const editor = event.target.closest?.('[data-json-editor]');
        if (!editor) return;
        if (event.key === 'Tab') {
          event.preventDefault();
          const start = editor.selectionStart;
          editor.setRangeText('  ', start, editor.selectionEnd, 'end');
          editor.dispatchEvent(new Event('input', { bubbles: true }));
        }
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
          event.preventDefault();
          if (validateJson(editor)) editor.form?.requestSubmit();
          else editor.reportValidity();
        }
      });
      // Changing the language reopens the dashboard on the same page and query state.
      document.addEventListener('submit', (event) => {
        const page = event.target.querySelector?.('[data-aeozdash-language-page]');
        const query = event.target.querySelector?.('[data-aeozdash-language-query]');
        const active = document.querySelector('.aeozdash-nav-link.uk-active');
        if (page && active) page.value = active.dataset.pagePath || '';
        if (query) {
          const params = new URLSearchParams(window.location.search);
          params.delete('page');
          const wizard = document.querySelector('[data-aeozdash-wizard-step]');
          if (wizard) {
            params.set('wizard_step', requestedWizardStep || wizard.dataset.aeozdashWizardStep);
          }
          query.value = params.toString();
        }
      });
      document.addEventListener('submit', (event) => {
        const editor = event.target.querySelector?.('[data-json-editor]');
        if (editor && !validateJson(editor)) {
          event.preventDefault();
          editor.reportValidity();
        }
      });

      // Requests from within the setup wizard carry its current step, unless they choose one.
      document.addEventListener('htmx-config-request', (event) => {
        const ctx = event.detail.ctx;
        const wizard = ctx.sourceElement?.closest?.('[data-aeozdash-wizard-step]');
        if (wizard && ctx.request.body) {
          const step = ctx.request.body.get('wizard_step') || wizard.dataset.aeozdashWizardStep;
          if (!ctx.request.body.has('wizard_step')) ctx.request.body.set('wizard_step', step);
          requestedWizardStep = step;
        }
      });

      document.addEventListener('htmx-before-swap', (event) => {
        const ctx = event.detail.ctx;
        const form = ctx.sourceElement?.closest?.('[data-aeozdash-upload-form]');
        if (!form || ctx.swap === 'none' || !(ctx.response?.status < 400)) return;

        const modal = form.closest('[data-uk-modal]');
        form.reset();
        if (modal && window.UIkit?.modal) window.UIkit.modal(modal).hide();
      });

      // Read a PV plane's orientation only after the visitor asks, from a user gesture.
      let activeOrientationRead = null;
      const cancelOrientationRead = (showMessage = false) => {
        const session = activeOrientationRead;
        if (!session) return;
        activeOrientationRead = null;
        window.clearTimeout(session.timeout);
        if (session.readOrientation) {
          window.removeEventListener('deviceorientation', session.readOrientation);
          window.removeEventListener('deviceorientationabsolute', session.readOrientation);
        }
        session.button.disabled = false;
        if (showMessage) session.status.textContent = session.button.dataset.cancelled;
      };
      document.addEventListener('change', (event) => {
        const select = event.target.closest?.('select[name="plane"]');
        if (!select) return;
        cancelOrientationRead(true);
        const form = select.closest('form');
        try {
          const plane = JSON.parse(form.querySelector('input[name="shown"]').value)[Number(select.value)];
          form.querySelector('[data-pv-orientation-azimuth]').value = plane.surface_azimuth ?? 180;
          form.querySelector('[data-pv-orientation-tilt]').value = plane.surface_tilt ?? 30;
        } catch (error) {
          return;
        }
      });
      document.addEventListener('click', (event) => {
        const candidate = event.target.closest?.('[data-pv-roof-candidate]');
        if (!candidate) return;
        cancelOrientationRead(true);
        const card = candidate.closest('[data-pv-roof-results]');
        if (card) selectRoofCandidate(card, candidate);
      });
      document.addEventListener('htmx-after-swap', (event) => {
        const target = event.detail?.target || event.target;
        const results = target?.matches?.('[data-pv-roof-results]')
          ? target
          : target?.querySelector?.('[data-pv-roof-results]');
        if (results) void initializeRoofPreview(results);
      });
      const roofPreviewObserver = new MutationObserver((mutations) => {
        for (const mutation of mutations) {
          for (const node of mutation.addedNodes) {
            if (!(node instanceof Element)) continue;
            const results = node.matches('[data-pv-roof-results]')
              ? node
              : node.querySelector('[data-pv-roof-results]');
            if (results) void initializeRoofPreview(results);
          }
        }
      });
      roofPreviewObserver.observe(document.documentElement, { childList: true, subtree: true });
      document.addEventListener('click', async (event) => {
        const button = event.target.closest?.('[data-pv-orientation-start]');
        if (!button || activeOrientationRead) return;
        const form = button.closest('form');
        const status = form?.querySelector('[data-pv-orientation-status]');
        const SensorEvent = window.DeviceOrientationEvent;
        if (!form || !status || !SensorEvent) {
          if (status) status.textContent = button.dataset.unavailable;
          return;
        }
        const session = { button, form, status, samples: [], readOrientation: null, timeout: null };
        activeOrientationRead = session;
        button.disabled = true;
        if (typeof SensorEvent.requestPermission === 'function') {
          try {
            if (await SensorEvent.requestPermission(true) !== 'granted') {
              cancelOrientationRead();
              status.textContent = button.dataset.denied;
              return;
            }
          } catch (error) {
            cancelOrientationRead();
            status.textContent = button.dataset.denied;
            return;
          }
        }
        if (activeOrientationRead !== session) return;
        status.textContent = button.dataset.reading;
        const finish = () => {
          if (activeOrientationRead !== session) return;
          cancelOrientationRead();
          if (session.samples.length < 5) {
            status.textContent = button.dataset.timeout;
            return;
          }
          const x = session.samples.reduce(
            (sum, item) => sum + Math.cos(item.azimuth * Math.PI / 180), 0
          );
          const y = session.samples.reduce(
            (sum, item) => sum + Math.sin(item.azimuth * Math.PI / 180), 0
          );
          const declination = Number(form.querySelector('[data-pv-orientation-declination]').value) || 0;
          const azimuth = (Math.atan2(y, x) * 180 / Math.PI + declination + 360) % 360;
          const tilt = session.samples.reduce((sum, item) => sum + item.tilt, 0)
            / session.samples.length;
          form.querySelector('[data-pv-orientation-azimuth]').value = azimuth.toFixed(1);
          form.querySelector('[data-pv-orientation-tilt]').value = tilt.toFixed(1);
          status.textContent = button.dataset.ready
            .replace('{azimuth}', azimuth.toFixed(1)).replace('{tilt}', tilt.toFixed(1));
        };
        const readOrientation = (reading) => {
          const heading = Number.isFinite(reading.webkitCompassHeading)
            ? reading.webkitCompassHeading
            : (reading.type === 'deviceorientationabsolute' || reading.absolute === true)
                && Number.isFinite(reading.alpha)
              ? 360 - reading.alpha : NaN;
          if (!Number.isFinite(heading) || !Number.isFinite(reading.beta)
              || !Number.isFinite(reading.gamma)) return;
          const radians = Math.PI / 180;
          const vertical = Math.abs(
            Math.cos(reading.beta * radians) * Math.cos(reading.gamma * radians)
          );
          const tilt = Math.acos(Math.min(1, vertical)) / radians;
          session.samples.push({ azimuth: (heading + 360) % 360, tilt });
        };
        session.readOrientation = readOrientation;
        window.addEventListener('deviceorientationabsolute', readOrientation);
        window.addEventListener('deviceorientation', readOrientation);
        session.timeout = window.setTimeout(finish, 2000);
      });
      document.addEventListener('submit', (event) => {
        if (event.target.querySelector?.('[data-pv-orientation-start]')) cancelOrientationRead();
      }, true);

      let dark = isDark();
      new MutationObserver(() => {
        const next = isDark();
        if (next === dark) return;
        dark = next;
        const active = document.querySelector('.aeozdash-nav-link.uk-active');
        if (active && window.htmx) window.htmx.trigger(active, 'click');
      }).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    })();
    """.replace("__AEOZDASH_MODE_STORAGE_KEY__", AEOZDASH_MODE_STORAGE_KEY).replace(
        "__AEOZDASH_WRITE_MODE_COOKIE__", WRITE_MODE_COOKIE_JS
    )
)

# Set the color mode and the theme classes before the page is rendered, to prevent a flash of the
# wrong theme. Theme classes of other Franken UI themes are removed: the palette is fixed.
AEOZDASH_INIT_SCRIPT = Script(
    NotStr(
        """
    (() => {
      const root = document.documentElement;
      let mode = 'auto';
      try { mode = localStorage.getItem('__AEOZDASH_MODE_STORAGE_KEY__') || 'auto'; } catch (error) { /* private mode */ }
      const dark = mode === 'dark'
        || (mode !== 'light' && window.matchMedia('(prefers-color-scheme: dark)').matches);
      // Before the first request of the page content
      __AEOZDASH_WRITE_MODE_COOKIE__
      root.classList.toggle('dark', dark);
      root.dataset.aeozdashMode = mode;
      [...root.classList].filter((cls) => cls.startsWith('uk-theme-')).forEach((cls) => root.classList.remove(cls));
      root.classList.add('__AEOZDASH_THEME_CLASS__', 'uk-radii-sm', 'uk-shadows-sm', 'uk-font-sm');
    })();
    """.replace("__AEOZDASH_MODE_STORAGE_KEY__", AEOZDASH_MODE_STORAGE_KEY)
        .replace("__AEOZDASH_THEME_CLASS__", AEOZDASH_THEME_CLASS)
        .replace("__AEOZDASH_WRITE_MODE_COOKIE__", WRITE_MODE_COOKIE_JS)
    ),
    id="aeozdash-init",
)

# highlight.js setup: copy button, Python, light or dark style following the color mode.
AEOZDASH_HIGHLIGHT_SCRIPT = Script(
    NotStr(
        """
    hljs.addPlugin(new CopyButtonPlugin());
    // The copy buttons are added in the browser: show them in the display language of the page.
    const localizeCopyButtons = () => {
      const texts = document.querySelector('.aeozdash-shell')?.dataset;
      if (!texts) return;
      document.querySelectorAll('.hljs-copy-button').forEach((button) => {
        const text = button.dataset.copied === 'true' ? texts.aeozdashCopied : texts.aeozdashCopy;
        if (text && button.textContent !== text) button.textContent = text;
      });
      document.querySelectorAll('.hljs-copy-alert').forEach((alert) => {
        const text = texts.aeozdashCopiedAlert;
        if (text && alert.textContent !== text) alert.textContent = text;
      });
    };
    new MutationObserver(localizeCopyButtons).observe(document.body, {
      childList: true, subtree: true, attributes: true, attributeFilter: ['data-copied'],
    });
    hljs.configure({ cssSelector: 'pre code', languages: ['python'], ignoreUnescapedHTML: true });
    const updateHighlightStyle = () => {
      const dark = document.documentElement.classList.contains('dark');
      document.getElementById('hljs-dark').disabled = !dark;
      document.getElementById('hljs-light').disabled = dark;
    };
    new MutationObserver(updateHighlightStyle)
      .observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });
    updateHighlightStyle();
    // The copy button plugin runs with highlightAll. A section can emit its toggle before then.
    let ready = false;
    hljs.highlightAll = () => {
      ready = true;
      highlightShown();
    };
    // A summary remains visible even when its own section is closed.
    function highlightShown() {
      if (!ready) return;
      for (const block of document.querySelectorAll('pre code:not(.nohighlight):not([data-highlighted])')) {
        let section = block.closest('details:not([open])');
        while (section && section.querySelector(':scope > summary')?.contains(block)) {
          section = section.parentElement?.closest('details:not([open])');
        }
        if (!section) hljs.highlightElement(block);
      }
    }
    htmx.onLoad(highlightShown);
    document.addEventListener('toggle', highlightShown, true);
    // htmx restores cached pages without their event handlers. Recreate copy buttons after Back.
    document.addEventListener('htmx-before-history-restore', event => {
      if (event.detail.cacheMiss) return;
      document.querySelectorAll('pre code[data-highlighted]').forEach(block => {
        block.parentElement.querySelectorAll('.hljs-copy-container, .hljs-copy-alert')
          .forEach(element => element.remove());
        block.textContent = block.textContent;
        block.removeAttribute('data-highlighted');
      });
      highlightShown();
    });
    // The highlighter may have missed its automatic DOM-ready call before this module loaded.
    hljs.highlightAll();
    """
    ),
    type="module",
    id="aeozdash-highlight",
)


def vendor_text(name: str) -> str:
    """Read a vendored frontend asset.

    Args:
        name (str): File name in ``assets/vendor``.

    Returns:
        str: The content of the file.
    """
    return (VENDOR_DIR / name).read_text(encoding="utf-8")


def inline_script(name: str, *, module: bool = False) -> Script:
    """Create an inline script element from a vendored JavaScript file.

    The assets are inlined instead of linked so that they load behind proxies that change the
    MIME type of static files, such as some Home Assistant ingress versions.

    Args:
        name (str): File name in ``assets/vendor``.
        module (bool): Whether the script is an ES module.

    Returns:
        Script: The script element with the file content.
    """
    source = vendor_text(name).replace("</script", r"<\/script")
    return Script(NotStr(source), type="module" if module else None, id=f"aeozdash-vendor-{name}")


def inline_style(name: str, *, element_id: str | None = None) -> Style:
    """Create an inline style element from a vendored CSS file.

    Args:
        name (str): File name in ``assets/vendor``.
        element_id (str | None): Id of the element; defaults to one derived from ``name``.

    Returns:
        Style: The style element with the file content.
    """
    source = vendor_text(name).replace("</style", r"<\/style")
    return Style(NotStr(source), id=element_id or f"aeozdash-vendor-{name}")


#: htmx configuration of AEOZdash: FastHTML's htmx 4 defaults (``-`` as meta character, e.g.
#: ``hx-target-inherited``, no request timeout, no swap of error responses as in htmx 2).
#: htmx 4 also names its events with the meta character: ``htmx-before-swap``, not
#: ``htmx:before:swap``. On **Back** htmx 4 keeps no copy of the page: it loads the URL of the
#: history again. ``reload`` loads it as a page. Swapped into the body, the whole page would run
#: its scripts a second time.
AEOZDASH_HTMX_CONFIG = Meta(
    name="htmx-config", content=json.dumps({**def_htmx_cfg, "history": "reload"})
)


def aeozdash_headers() -> tuple[Any, ...]:
    """Create the ``<head>`` elements for the AEOZdash theme with all frontend libraries inlined.

    Replaces MonsterUI's ``Theme.<color>.headers()``, which loads the libraries from CDNs and lets
    the user pick another color theme, and FastHTML's default htmx 4 and fasthtml-js headers
    (create the app with ``htmx=False, surreal=False``). AEOZdash makes no request to a CDN.
    htmx is configured like a FastHTML app with htmx 4 (see ``AEOZDASH_HTMX_CONFIG``).

    Returns:
        tuple[Any, ...]: The FastHTML elements to add to ``<head>``.
    """
    return (
        AEOZDASH_INIT_SCRIPT,
        AEOZDASH_HTMX_CONFIG,
        inline_script("htmx-4.0.2.min.js"),
        inline_script("fasthtml-1.0.13.js"),
        inline_style("franken-core-2.0.0.min.css"),
        inline_style("highlight-atom-one-light-11.9.0.min.css", element_id="hljs-light"),
        inline_style("highlight-atom-one-dark-11.9.0.min.css", element_id="hljs-dark"),
        inline_style("highlightjs-copy-1.0.6.min.css"),
        AEOZDASH_THEME_STYLES,
        scrollspy_style,
        AEOZDASH_STYLES,
        inline_script("franken-core-2.0.0.iife.js", module=True),
        inline_script("tailwind-3.4.17.js"),
        Script("tailwind.config = { darkMode: 'selector' };", id="aeozdash-tailwind-config"),
        inline_script("franken-icon-2.0.0.iife.js", module=True),
        inline_script("highlight-11.9.0.min.js"),
        inline_script("highlight-python-11.9.0.min.js"),
        inline_script("highlightjs-copy-1.0.6.min.js"),
        AEOZDASH_HIGHLIGHT_SCRIPT,
        AEOZDASH_SCRIPT,
    )
