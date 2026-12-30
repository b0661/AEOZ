"""Tests for the script that renders an AEOZdash component to a screenshot."""

from pathlib import Path

import pytest
from conftest import load_script

screenshot_script = load_script("aeozdash_screenshot")


class TestAeozdashScreenshot:
    @pytest.mark.parametrize(
        ("spec", "error"),
        [
            ("{file}:card", ""),
            ("{file}:gone", "has no function gone"),
            ("{file}.py:card", "Cannot load"),  # a mistyped file name
            ("{file}", "is not <module>:<function>"),
            # Windows: the colon of the drive is no function separator.
            (r"C:\cards\card.py", "is not <module>:<function>"),
            ("aeoz.applications.aeozdash.components.tree:Tree", ""),
        ],
        ids=["file", "missing-function", "missing-file", "no-function", "windows-drive", "module"],
    )
    def test_load_function(self, tmp_path: Path, spec: str, error: str) -> None:
        source = tmp_path / "card.py"
        # A dataclass with string annotations needs its module in sys.modules.
        source.write_text(
            "from __future__ import annotations\nfrom dataclasses import dataclass\n\n"
            "@dataclass\nclass Row:\n    name: str\n\n"
            "def card():\n    return Row('x').name\n",
            encoding="utf-8",
        )
        spec = spec.format(file=source)
        if error:
            with pytest.raises((ValueError, ImportError), match=error):
                screenshot_script.load_function(spec)
        else:
            assert callable(screenshot_script.load_function(spec))

    def test_page_has_the_head_and_theme_of_aeozdash(self) -> None:
        """Without the theme class on <html> the theme colours are not defined."""
        from aeoz.applications.aeozdash.components.html import P

        html = screenshot_script.page_html(P("hello", id="probe"), dark=True)
        assert '<html class="uk-theme-aeoz dark">' in html
        assert 'id="aeozdash-theme"' in html  # the theme styles of aeozdash_headers
        assert '<p id="probe">hello</p>' in html
