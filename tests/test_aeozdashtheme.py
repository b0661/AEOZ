"""Tests of the AEOZdash theme: palette, theme CSS, script and inlined frontend libraries."""

import json
import re
from pathlib import Path

import pytest
from fasthtml.common import to_xml
from fasthtml.core import def_htmx_cfg

from aeoz.applications.aeozdash.components import theme
from aeoz.applications.aeozdash.components.page import Page

REPO_ROOT = Path(__file__).parent.parent

# Color variables every Franken UI theme defines (see uk-theme-green in franken-core).
FRANKEN_THEME_VARIABLES = {
    "background",
    "foreground",
    "muted",
    "muted-foreground",
    "popover",
    "popover-foreground",
    "card",
    "card-foreground",
    "border",
    "input",
    "primary",
    "primary-foreground",
    "secondary",
    "secondary-foreground",
    "accent",
    "accent-foreground",
    "destructive",
    "destructive-foreground",
    "ring",
}


def contrast_ratio(color_a: str, color_b: str) -> float:
    """WCAG 2 contrast ratio of two Franken UI HSL colors."""

    def luminance(hex_color: str) -> float:
        channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    lum_a = luminance(theme.hsl_to_hex(color_a))
    lum_b = luminance(theme.hsl_to_hex(color_b))
    return (max(lum_a, lum_b) + 0.05) / (min(lum_a, lum_b) + 0.05)


def page_html() -> str:
    """Render the AEOZdash page shell."""
    return to_xml(
        Page(
            "About",
            {"Plan": "/aeozdash/plan", "About": "/aeozdash/about"},
            "content",
            "footer",
            "/aeozdash/footer",
        )
    )


class TestHslToHex:
    @pytest.mark.parametrize(
        ("hsl", "expected"),
        [
            ("0 0% 100%", "#ffffff"),
            ("0 0% 0%", "#000000"),
            ("90 65% 30%", "#4d7e1b"),
            ("54.6 89.4% 58.8%", "#f4e338"),  # logo yellow
        ],
    )
    def test_converts(self, hsl, expected):
        assert theme.hsl_to_hex(hsl) == expected

    @pytest.mark.parametrize("hsl", ["", "90 65%", "red", "1 2% 3% 4%"])
    def test_invalid_value_raises(self, hsl):
        with pytest.raises(ValueError):
            theme.hsl_to_hex(hsl)


class TestPalette:
    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_defines_all_franken_variables_and_the_chart_colors(self, mode):
        chart_colors = {f"chart-{number}" for number in range(1, 9)}
        assert set(theme.AEOZDASH_PALETTE[mode]) == FRANKEN_THEME_VARIABLES | chart_colors

    def test_dark_ring_is_logo_yellow(self):
        assert theme.hsl_to_hex(theme.AEOZDASH_PALETTE["dark"]["ring"]) == "#f4e338"

    @pytest.mark.parametrize("mode", ["light", "dark"])
    @pytest.mark.parametrize(
        ("text", "background", "minimum"),
        [
            ("foreground", "background", 4.5),
            ("muted-foreground", "background", 4.5),
            ("muted-foreground", "muted", 4.5),
            ("primary-foreground", "primary", 4.5),
            ("primary", "background", 4.5),
            ("primary", "card", 3.0),
            ("accent-foreground", "accent", 4.5),
            ("ring", "background", 3.0),
            ("destructive-foreground", "destructive", 4.5),
        ],
    )
    def test_contrast_meets_wcag(self, mode, text, background, minimum):
        """Text and focus colors stay readable (WCAG 2: 4.5 for text, 3 for UI elements)."""
        palette = theme.AEOZDASH_PALETTE[mode]
        assert contrast_ratio(palette[text], palette[background]) >= minimum


class TestThemeCss:
    def test_light_and_dark_rules(self):
        css = theme._theme_css()
        assert f".{theme.AEOZDASH_THEME_CLASS} {{" in css
        assert f".dark.{theme.AEOZDASH_THEME_CLASS} {{" in css

    @pytest.mark.parametrize("mode", ["light", "dark"])
    def test_checkbox_in_primary_color(self, mode):
        """Franken UI's checkbox image has fixed colors per theme, the AEOZ theme brings its own."""
        css = theme._theme_css()
        rule = css.splitlines()[0 if mode == "light" else 1]
        primary = theme.hsl_to_hex(theme.AEOZDASH_PALETTE[mode]["primary"])
        assert "--uk-form-checkbox-image" in rule
        assert primary.replace("#", "%23") in rule

    def test_no_fixed_colors_in_shell_styles(self):
        """Shell colors come from the palette, so they follow the theme and the color mode."""
        assert re.findall(r"#[0-9a-fA-F]{6}\b", to_xml(theme.AEOZDASH_STYLES)) == []

    def test_button_labels_wrap_at_words_on_narrow_screens(self):
        styles = to_xml(theme.AEOZDASH_STYLES)

        assert ".uk-btn" in styles
        assert "white-space: normal" in styles
        assert "overflow-wrap: normal" in styles

    def test_admin_action_row_starts_after_the_summary_chevron(self) -> None:
        styles = to_xml(theme.AEOZDASH_STYLES)

        assert "grid-template-columns: .45rem minmax(0, 1fr)" in styles
        assert ".aeozdash-admin-action-row" in styles
        assert "grid-column: 2" in styles

    def test_native_disclosures_have_rotating_css_chevrons(self) -> None:
        styles = to_xml(theme.AEOZDASH_STYLES)

        assert "summary::before" in styles
        assert "rotate(-45deg)" in styles
        assert "[open] > summary::before" in styles
        assert "rotate(45deg)" in styles


class TestThemeScript:
    """The script and the markup it works on must agree on class and attribute names."""

    def test_script_classes_exist_in_styles(self):
        script = to_xml(theme.AEOZDASH_SCRIPT)
        styles = to_xml(theme.AEOZDASH_STYLES)
        classes = set(re.findall(r"classList\.(?:add|remove|toggle)\('([\w-]+)'", script))
        classes |= set(re.findall(r"querySelector(?:All)?\('\.([\w-]+)'", script))
        classes -= {"dark", "uk-active"}  # Tailwind dark mode, Franken UI active state
        assert classes, "no classes found in the script"
        missing = {cls for cls in classes if f".{cls}" not in styles}
        assert missing == set()

    def test_script_data_attributes_exist_in_page(self):
        script = to_xml(theme.AEOZDASH_SCRIPT)
        html = page_html()
        attributes = set(re.findall(r"\[(data-aeozdash-[\w-]+)\]", script))
        # The upload form and the setup wizard are not part of the page shell.
        attributes -= {"data-aeozdash-upload-form", "data-aeozdash-wizard-step"}
        assert attributes, "no data attributes found in the script"
        missing = {attr for attr in attributes if attr not in html}
        assert missing == set()

    def test_mode_storage_key_is_filled_in(self):
        script = to_xml(theme.AEOZDASH_SCRIPT)
        init = to_xml(theme.AEOZDASH_INIT_SCRIPT)
        assert theme.AEOZDASH_MODE_STORAGE_KEY in script
        assert theme.AEOZDASH_MODE_STORAGE_KEY in init
        assert "__AEOZDASH_" not in script
        assert "__AEOZDASH_" not in init

    def test_init_script_fixes_the_palette(self):
        init = to_xml(theme.AEOZDASH_INIT_SCRIPT)
        assert theme.AEOZDASH_THEME_CLASS in init
        assert "uk-theme-" in init  # removes other Franken UI themes


class TestHeaders:
    @pytest.fixture(scope="class")
    def head_html(self) -> str:
        return "\n".join(to_xml(element) for element in theme.aeozdash_headers())

    def test_no_external_resources(self, head_html):
        """AEOZdash makes no CDN request: nothing in the head is loaded from elsewhere."""
        assert (
            re.findall(r'<(?:script|link)\b[^>]*\b(?:src|href)="(?:https?:)?//[^\"]+"', head_html)
            == []
        )

    def test_inlines_all_vendored_libraries(self, head_html):
        for name in (
            "htmx-4.0.2.min.js",
            "fasthtml-1.0.13.js",
            "franken-core-2.0.0.iife.js",
            "franken-icon-2.0.0.iife.js",
            "tailwind-3.4.17.js",
            "highlight-11.9.0.min.js",
            "highlightjs-copy-1.0.6.min.js",
        ):
            assert f'id="aeozdash-vendor-{name}"' in head_html

    def test_inlined_scripts_cannot_end_early(self, head_html):
        """Every inlined script ends at its own closing tag, not at one inside its code."""
        scripts = [element for element in theme.aeozdash_headers() if element.tag == "script"]
        assert head_html.lower().count("</script") == len(scripts)

    def test_reopening_location_map_resets_pin_to_new_result(self):
        """Reopening a map must replace its pin with the coordinates shown in its center."""
        assert "state.map.setView(initial, zoom);\n          setPoint(initial);" in str(
            theme.AEOZDASH_SCRIPT
        )

    def test_phone_reading_uses_absolute_heading_and_cancels_stale_sessions(self):
        """Only the current plane's completed absolute sensor reading can update fields."""
        script = str(theme.AEOZDASH_SCRIPT)
        assert "reading.absolute === true" in script
        assert "Math.acos(Math.min(1, vertical))" in script
        assert "activeOrientationRead !== session" in script
        assert "cancelOrientationRead(true)" in script

    def test_init_script_runs_first(self):
        assert theme.aeozdash_headers()[0] is theme.AEOZDASH_INIT_SCRIPT

    def test_htmx_is_configured_before_it_loads(self):
        """Htmx reads its configuration once, when it loads; FastHTML's htmx 4 defaults apply.

        **Back** loads the page of the history again, so the scripts of the page run once.
        """
        headers = list(theme.aeozdash_headers())
        config = headers.index(theme.AEOZDASH_HTMX_CONFIG)
        script = next(i for i, e in enumerate(headers) if "htmx-4" in str(e.attrs.get("id", "")))
        assert config < script
        config_values = json.loads(theme.AEOZDASH_HTMX_CONFIG.attrs["content"])
        assert config_values == {**def_htmx_cfg, "history": "reload"}

    def test_script_uses_htmx_4_events(self):
        """The script listens to the htmx 4 event names, spelled with the meta character.

        htmx 4 renamed its events (htmx:beforeSwap is htmx:before:swap) and replaces ``:`` in
        them by the configured meta character: with ``-`` it fires ``htmx-before-swap``.
        """
        script = to_xml(theme.AEOZDASH_SCRIPT)
        events = re.findall(r"addEventListener\(\s*['\"](htmx[^'\"]*)['\"]", script)
        assert events
        meta = def_htmx_cfg["metaCharacter"]
        assert [e for e in events if not re.fullmatch(rf"htmx(?:{meta}[a-z]+)+", e)] == []

    def test_highlight_styles_follow_the_mode(self, head_html):
        assert 'id="hljs-light"' in head_html
        assert 'id="hljs-dark"' in head_html


class TestVendoredLicenses:
    @pytest.mark.parametrize(
        ("license_file", "notice_name"),
        [
            ("LICENSE.htmx", "htmx"),
            ("LICENSE.fasthtml-js", "fasthtml-js"),
            ("LICENSE.franken-ui", "Franken UI"),
            ("LICENSE.tailwindcss", "Tailwind CSS"),
            ("LICENSE.highlightjs", "highlight.js"),
            ("LICENSE.highlightjs-copy", "highlightjs-copy"),
        ],
    )
    def test_license_and_notice(self, license_file, notice_name):
        assert (theme.VENDOR_DIR / license_file).is_file()
        notice = (REPO_ROOT / "NOTICE").read_text(encoding="utf-8")
        assert f"- {notice_name}," in notice
