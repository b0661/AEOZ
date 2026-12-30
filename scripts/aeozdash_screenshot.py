#!/usr/bin/env python3
"""Render an AEOZdash component in headless Chromium and save a screenshot, to look at a change.

The component comes from a function without arguments that returns FastHTML tags, named as
``<module>:<function>`` or ``<file.py>:<function>``. The page has the ``<head>`` of AEOZdash
(``aeozdash_headers``: styles, Tailwind, htmx) and the theme class on ``<html>``, without which
the theme colours (``--border``, ``--muted-foreground`` ...) are not defined. Actions of the
component do not work: no AEOZdash server answers them. The browser is Playwright's Chromium
(``make test-browser`` installs it).

The AEOZ configuration goes to a new temporary folder unless ``AEOZ_CONFIG_DIR`` is set, so that
importing AEOZ does not write the user's configuration.

Usage::

    uv run --frozen python scripts/aeozdash_screenshot.py my_card.py:card card.png [--dark]
"""

import argparse
import importlib
import importlib.util
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any


def load_function(spec: str) -> Callable[[], Any]:
    """The function that ``<module>:<function>`` or ``<file.py>:<function>`` names.

    Args:
        spec: The module or file and the function, separated by the last colon.

    Returns:
        The function.

    Raises:
        ValueError: The spec names no function.
        ImportError: The module or file cannot be loaded.
    """
    module_name, _, function_name = spec.rpartition(":")
    # A path without a function (C:\cards\card.py on Windows) has no identifier after its colon.
    if not module_name or not function_name.isidentifier():
        raise ValueError(f"'{spec}' is not <module>:<function> or <file.py>:<function>")
    if module_name.endswith(".py"):
        path = Path(module_name).resolve()
        # A name of its own: a file json.py must not replace the json module.
        name = f"aeozdash_screenshot_{path.stem}"
        loader_spec = importlib.util.spec_from_file_location(name, path)
        if not path.is_file() or loader_spec is None or loader_spec.loader is None:
            raise ImportError(f"Cannot load {path}")
        module = importlib.util.module_from_spec(loader_spec)
        # Registered before it runs, as an import would: dataclasses look the module up there.
        sys.modules[name] = module
        loader_spec.loader.exec_module(module)
    else:
        module = importlib.import_module(module_name)
    function = getattr(module, function_name, None)
    if not callable(function):
        raise ValueError(f"{module_name} has no function {function_name}")
    return function


def page_html(component: Any, dark: bool = False) -> str:
    """A page with the ``<head>`` and theme of AEOZdash around the component.

    Args:
        component: FastHTML tags.
        dark: Whether to show the dark mode.

    Returns:
        The HTML of the page.
    """
    from aeoz.applications.aeozdash.components.html import to_xml
    from aeoz.applications.aeozdash.components.theme import (
        AEOZDASH_THEME_CLASS,
        aeozdash_headers,
    )

    head = "".join(to_xml(tag) for tag in aeozdash_headers())
    classes = f"{AEOZDASH_THEME_CLASS} dark" if dark else AEOZDASH_THEME_CLASS
    return (
        f'<!DOCTYPE html><html class="{classes}"><head>{head}</head>'
        '<body class="bg-background text-foreground">'
        f'<div style="max-width: 60rem; padding: 1rem">{to_xml(component)}</div></body></html>'
    )


def screenshot(html: str, output: Path, width: int = 1000) -> None:
    """Show the page in headless Chromium and save a screenshot of all of it.

    Args:
        html: The page.
        output: The PNG file.
        width: Width of the window in pixels.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": width, "height": 800})
            page.set_content(html, wait_until="load")
            page.wait_for_timeout(500)  # Tailwind's script styles the page after load
            page.screenshot(path=str(output), full_page=True)
        finally:
            browser.close()


def main(argv: list[str] | None = None) -> int:
    """Render the component and save the screenshot.

    Args:
        argv: Command line arguments; defaults to ``sys.argv[1:]``.

    Returns:
        The exit code: 0 when saved, 1 when the component could not be loaded.
    """
    parser = argparse.ArgumentParser(description="Screenshot an AEOZdash component.")
    parser.add_argument("component", help="<module>:<function> or <file.py>:<function>")
    parser.add_argument("output", type=Path, help="the PNG file")
    parser.add_argument("--dark", action="store_true", help="show the dark mode")
    parser.add_argument("--width", type=int, default=1000, help="window width in pixels")
    args = parser.parse_args(argv)
    os.environ.setdefault("AEOZ_CONFIG_DIR", tempfile.mkdtemp(prefix="aeozdash-screenshot-"))
    try:
        function = load_function(args.component)
    except (ValueError, ImportError) as error:
        print(f"aeozdash_screenshot: {error}", file=sys.stderr)
        return 1
    screenshot(page_html(function(), dark=args.dark), args.output, args.width)
    print(args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
