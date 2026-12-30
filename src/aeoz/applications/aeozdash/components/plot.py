"""Plots of AEOZdash: Bokeh figures in the colors of the AEOZdash theme, embedded in a card.

AEOZdash builds every plot with this module, the only one that imports Bokeh (architecture rule
``aeozdash-bokeh-import``, ADR 0026). A page creates a figure with ``figure(...)``, adds its
glyphs and embeds it with ``Plot(layout, header)``. ``Plot`` applies the color mode of the request
(``context.dark_mode()``) to every figure of the layout: background, text, axes, grid, legends,
color bars and tooltips take their colors from the palette of the theme. A page takes the colors
of its data from ``chart_colors()`` (ADR 0027): ``color(ChartMeaning.PV)`` for data with a meaning
on every page, ``series_color(i)`` for its i-th series otherwise, the same for a line and its
points; and ``plot_colors()`` for a glyph drawn in a theme color,
e.g. bar outlines in the background color.

The Bokeh models the pages need are re-exported here; add one when a page needs it.
``Figure`` is Bokeh's figure class, for type annotations.
"""

# Plot embedding taken from https://github.com/koaning/fh-altair
# MIT license
from enum import IntEnum
from pathlib import Path
from typing import Callable, Literal, Optional, Union, cast

from bokeh import __version__ as bokeh_version
from bokeh.core.properties import value as bokeh_value
from bokeh.embed import components
from bokeh.layouts import column
from bokeh.models import (
    ColumnDataSource,
    CustomJS,
    CustomJSTickFormatter,
    FactorRange,
    FixedTicker,
    HoverTool,
    LayoutDOM,
    LinearAxis,
    LinearColorMapper,
    Model,
)
from bokeh.models import Plot as BokehPlot
from bokeh.models import (
    Range1d,
)
from bokeh.models.annotations import ColorBar, Span, Title
from bokeh.models.glyphs import Image as ImageGlyph
from bokeh.models.renderers import DataRenderer, GlyphRenderer
from bokeh.palettes import Viridis256

# Bokeh's figure class, for annotations: ``Figure``; the typed constructor below keeps its usual name
from bokeh.plotting import figure as Figure
from bokeh.settings import settings as bokeh_settings

from aeoz.applications.aeozdash.components.html import FT, H4, Card, Div, NotStr, Script
from aeoz.applications.aeozdash.components.theme import AEOZDASH_PALETTE, hsl_to_hex
from aeoz.applications.aeozdash.context import dark_mode, request_url_for

__all__ = [
    "BOKEHJS_FILENAME",
    "BOKEHJS_FILEPATH",
    "BokehJS",
    "ChartColorRole",
    "ChartColors",
    "ChartMeaning",
    "ColorBar",
    "ColumnDataSource",
    "CustomJS",
    "CustomJSTickFormatter",
    "DataRenderer",
    "FactorRange",
    "Figure",
    "FixedTicker",
    "GlyphRenderer",
    "HoverTool",
    "ImageGlyph",
    "LinearAxis",
    "LinearColorMapper",
    "Plot",
    "PlotColors",
    "Range1d",
    "Span",
    "bokeh_value",
    "chart_colors",
    "column",
    "contrast_ratio",
    "figure",
    "finish_figure",
    "label_color",
    "plot_colors",
]

# Bokeh accepts FigureOptions as constructor keywords, but its generated
# constructor signature only lists model properties. Preserve the typed result.
figure = cast(Callable[..., Figure], Figure)

# The version in the URL invalidates the browser cache when Bokeh changes.
BOKEHJS_FILENAME = f"bokeh-{bokeh_version}.min.js"
BOKEHJS_FILEPATH = Path(bokeh_settings.bokehjs_path()) / "js" / "bokeh.min.js"


class BokehJS:
    """Load the local Bokeh core bundle under the current request's ingress path."""

    def __ft__(self) -> FT:
        """Render the script after the request prefix is known."""
        return Script(src=request_url_for(f"assets/{BOKEHJS_FILENAME}"))


class PlotColors:
    """The colors of a plot in one color mode, from the palette of the AEOZdash theme.

    The colors of the data are the chart colors, see ``ChartColors``.

    Attributes:
        background: The card the plot sits on, also of legends and color bars.
        text: Text, axes and ticks.
        border: Grid lines, the borders of legends and the border and arrow of tooltips.
        tooltip: Background of the tooltips.
        tooltip_text: Text of the tooltips.
    """

    def __init__(self, mode: Literal["light", "dark"]) -> None:
        """Take the colors of a color mode from the palette.

        Args:
            mode: ``light`` or ``dark``.
        """
        palette = AEOZDASH_PALETTE[mode]
        self.background = hsl_to_hex(palette["card"])
        self.text = hsl_to_hex(palette["card-foreground"])
        self.border = hsl_to_hex(palette["border"])
        self.tooltip = hsl_to_hex(palette["popover"])
        self.tooltip_text = hsl_to_hex(palette["popover-foreground"])


LIGHT = PlotColors("light")
DARK = PlotColors("dark")


def plot_colors() -> PlotColors:
    """Return the plot colors of the color mode of the current request.

    Returns:
        PlotColors: The dark colors in dark mode, else the light ones.
    """
    return DARK if dark_mode() else LIGHT


#: Number of chart colors, ``chart-1`` to ``chart-8`` of the palette.
CHART_SERIES_COLOR_COUNT = 8


class ChartMeaning(IntEnum):
    """Index of the chart color of a meaning, the same on every page (ADR 0027).

    ``OTHER_1`` and ``OTHER_2`` carry no meaning of their own: for data that has none.
    """

    STORAGE = 0  # green
    OTHER_1 = 1  # violet
    OTHER_2 = 2  # teal
    EV = 3  # orange
    FEED_IN = 4  # cyan
    PV = 5  # yellow
    PRICE = 6  # blue
    GRID = 7  # rose: grid consumption


#: A chart color by role: a meaning or the index of a series color, or ``neutral`` or
#: ``critical``.
ChartColorRole = Union[int, Literal["neutral", "critical"]]


class ChartColors:
    """The colors of the data of a plot in one color mode, from the palette of the AEOZdash theme.

    Attributes:
        series: The colors of the data series, in their fixed order (``chart-1`` to ``chart-8``):
            take them by index, a series keeps its index when others are hidden. More series than
            colors repeat them.
        sequential: The colors of a heat map, low to high (Viridis: readable in both modes and
            for color-blind readers).
        missing: A heat map cell without a value.
        neutral: Data without a color of its own, e.g. the house load or an idle mode.
        critical: A fault.
    """

    def __init__(self, mode: Literal["light", "dark"]) -> None:
        """Take the colors of a color mode from the palette.

        Args:
            mode: ``light`` or ``dark``.
        """
        palette = AEOZDASH_PALETTE[mode]
        self.series: tuple[str, ...] = tuple(
            hsl_to_hex(palette[f"chart-{number}"])
            for number in range(1, CHART_SERIES_COLOR_COUNT + 1)
        )
        self.sequential: tuple[str, ...] = tuple(Viridis256)
        self.missing: str = hsl_to_hex(palette["border"])
        self.neutral: str = hsl_to_hex(palette["muted-foreground"])
        self.critical: str = hsl_to_hex(palette["destructive"])

    def series_color(self, index: int) -> str:
        """Return the color of a series, repeating the colors for more series than colors.

        Args:
            index: Index of the series, from 0.

        Returns:
            str: The color as ``"#rrggbb"``.
        """
        return self.series[index % len(self.series)]

    def color(self, role: ChartColorRole) -> str:
        """Return the color of a role.

        Args:
            role: A ``ChartMeaning`` or the index of a series color, or ``neutral`` or
                ``critical``.

        Returns:
            str: The color as ``"#rrggbb"``.
        """
        if isinstance(role, int):
            return self.series_color(role)
        return self.neutral if role == "neutral" else self.critical


CHART_LIGHT = ChartColors("light")
CHART_DARK = ChartColors("dark")


def _luminance(color: str) -> float:
    """Relative luminance (WCAG) of a ``#rrggbb`` color."""
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(color: str, other: str) -> float:
    """Return the contrast ratio (WCAG) of two colors.

    Args:
        color: A color as ``#rrggbb``.
        other: Another color as ``#rrggbb``.

    Returns:
        float: The ratio, from 1 (equal) to 21 (black on white).
    """
    lighter, darker = sorted((_luminance(color), _luminance(other)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def label_color(fill: str) -> str:
    """Return the color for a label on a glyph, readable on its fill.

    The label takes the theme's text or background color, whichever contrasts more with the fill.

    Args:
        fill: The fill color of the glyph as ``#rrggbb``, e.g. a chart color.

    Returns:
        str: The color of the label as ``#rrggbb``.
    """
    colors = plot_colors()
    return max((colors.text, colors.background), key=lambda color: contrast_ratio(color, fill))


def chart_colors() -> ChartColors:
    """Return the chart colors of the color mode of the current request.

    Returns:
        ChartColors: The dark colors in dark mode, else the light ones.
    """
    return CHART_DARK if dark_mode() else CHART_LIGHT


# Bokeh renders tooltips in a shadow DOM that neither the page theme nor the plot colors reach.
# This hover callback adds a style sheet in the colors of the theme to the tooltips of the page.
TOOLTIP_JS = """
const now = Date.now();
if (window.aeozdashTooltip && now - window.aeozdashTooltip < 100) return;
window.aeozdashTooltip = now;
const css = ":host { --tooltip-color: __BACKGROUND__; --tooltip-text: __TEXT__; "
    + "--tooltip-border: __BORDER__; --tooltip-arrow-color: __BORDER__; }";
function walk(root) {
    root.querySelectorAll("*").forEach((e) => {
        if (!e.shadowRoot) return;
        if (e.classList.contains("bk-Tooltip") && !e.shadowRoot.aeozdashThemed) {
            const sheet = new CSSStyleSheet();
            sheet.replaceSync(css);
            e.shadowRoot.adoptedStyleSheets = [...e.shadowRoot.adoptedStyleSheets, sheet];
            e.shadowRoot.aeozdashThemed = true;
        }
        walk(e.shadowRoot);
    });
}
walk(document);
"""


def _tooltip_callback(colors: PlotColors) -> CustomJS:
    """Return the hover callback that styles the tooltips in the colors of the theme."""
    code = (
        TOOLTIP_JS.replace("__BACKGROUND__", colors.tooltip)
        .replace("__TEXT__", colors.tooltip_text)
        .replace("__BORDER__", colors.border)
    )
    return CustomJS(code=code)


def _themed(model: Model, **colors: str) -> None:
    """Give a model the colors of the theme, except those the page set itself.

    A page sets a color to show what its data means, e.g. the color of the only series on an axis;
    every color it left at the Bokeh default takes the theme's.

    Args:
        model: The Bokeh model to color.
        **colors: The colors by property name.
    """
    chosen = model.properties_with_values(include_defaults=False)
    for name, color in colors.items():
        if name not in chosen:
            setattr(model, name, color)


def _apply_theme(plot: BokehPlot, colors: PlotColors) -> None:
    """Color a plot, its axes, grid, legends, color bars and tooltips in place.

    Args:
        plot: The plot to color.
        colors: The colors of the color mode.
    """
    _themed(plot, background_fill_color=colors.background, border_fill_color=colors.background)
    _themed(cast(Title, plot.title), text_color=colors.text)
    for axis in plot.xaxis + plot.yaxis:
        _themed(
            axis,
            axis_line_color=colors.text,
            major_tick_line_color=colors.text,
            minor_tick_line_color=colors.text,
            major_label_text_color=colors.text,
            axis_label_text_color=colors.text,
        )
    for grid in plot.xgrid + plot.ygrid:
        _themed(grid, grid_line_color=colors.border)
    for legend in plot.legend:
        _themed(
            legend,
            background_fill_color=colors.background,
            label_text_color=colors.text,
            title_text_color=colors.text,
            border_line_color=colors.border,
        )
    # select() is typed as returning any model
    for color_bar in plot.select(type=ColorBar):
        if isinstance(color_bar, ColorBar):
            _themed(
                color_bar,
                background_fill_color=colors.background,
                major_label_text_color=colors.text,
                title_text_color=colors.text,
                major_tick_line_color=colors.text,
            )
            color_bar.background_fill_alpha = 1.0
    for hover in plot.select(type=HoverTool):
        if isinstance(hover, HoverTool) and hover.callback is None:
            hover.callback = _tooltip_callback(colors)


def finish_figure(
    figure_: Figure, legend_location: Optional[Literal["top_left", "bottom_left"]] = None
) -> Figure:
    """Show the toolbar of a figure on hover only, and place its legend if it has one.

    A click on a legend entry hides its line.

    Args:
        figure_: The figure, with its legend entries added.
        legend_location: Where the legend goes, e.g. ``top_left``; None for a figure without one.

    Returns:
        Figure: The figure.
    """
    figure_.toolbar.autohide = True
    if legend_location is not None:
        figure_.legend.location = legend_location
        figure_.legend.click_policy = "hide"
    return figure_


def Plot(layout: LayoutDOM, header: Optional[str] = None) -> FT:
    """Embed a figure, or a layout of figures (e.g. a column), in a card, in the theme's colors.

    The figures take the colors of the color mode of the current request, so build the whole
    plot (legends, color bars, tooltips) before embedding it.

    Args:
        layout: The figure or layout to show.
        header: Optional heading of the card.

    Returns:
        FT: The card with the plot and the script that renders it.
    """
    colors = plot_colors()
    # select() finds the layout itself too, when it is a figure
    for plot in layout.select({"type": BokehPlot}):
        if isinstance(plot, BokehPlot):
            _apply_theme(plot, colors)
    script, div = components(layout)
    # Reserve the plot height before BokehJS has rendered the plot, so the page
    # layout (and scroll position) does not jump when the content is replaced.
    height = getattr(layout, "height", None)
    return Card(
        Div(NotStr(div), style=f"min-height: {height}px") if height else NotStr(div),
        NotStr(script),
        header=H4(header, cls="mt-2") if header else None,
    )
