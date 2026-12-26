"""Tests for the plots of AEOZdash (components.plot)."""

import math
from typing import Any

import pytest
from bokeh.models import HoverTool, LinearColorMapper
from bokeh.models.annotations import ColorBar
from bokeh.plotting import figure
from fasthtml.common import to_xml

from aeoz.applications.aeozdash.components import plot
from aeoz.applications.aeozdash.components.plot import DARK, LIGHT, PlotColors
from aeoz.applications.aeozdash.context import using_color_mode


def _color_bar(figure_: Any) -> ColorBar:
    (color_bar,) = figure_.select(type=ColorBar)
    assert isinstance(color_bar, ColorBar)
    return color_bar


def _figure() -> Any:
    figure_ = figure(title="Power")
    renderer = figure_.line([1, 2], [3, 4], legend_label="power_w")
    figure_.add_layout(ColorBar(color_mapper=LinearColorMapper(palette="Viridis256")), "right")
    figure_.add_tools(HoverTool(renderers=[renderer], tooltips=[("power", "@y")]))
    return figure_


class TestPlot:
    """Plot embeds a figure in the colors of the request's color mode."""

    @pytest.mark.parametrize(("dark", "colors"), [(True, DARK), (False, LIGHT)])
    def test_figure_has_the_colors_of_the_color_mode(self, dark: bool, colors: PlotColors) -> None:
        figure_ = _figure()

        with using_color_mode(dark):
            plot.Plot(figure_)

        assert figure_.background_fill_color == figure_.border_fill_color == colors.background
        assert figure_.title.text_color == colors.text
        for axis in figure_.xaxis + figure_.yaxis:
            assert axis.major_tick_line_color == axis.major_label_text_color == colors.text
        assert {grid.grid_line_color for grid in figure_.xgrid + figure_.ygrid} == {colors.border}
        (legend,) = figure_.legend
        assert legend.background_fill_color == colors.background
        assert legend.border_line_color == colors.border
        assert legend.label_text_color == legend.title_text_color == colors.text
        color_bar = _color_bar(figure_)
        assert color_bar.background_fill_color == colors.background
        assert color_bar.background_fill_alpha == 1.0
        assert color_bar.major_label_text_color == color_bar.title_text_color == colors.text
        (hover,) = figure_.select(type=HoverTool)
        # Tooltips sit in a shadow DOM: a hover callback gives them the popover colors
        assert colors.tooltip in hover.callback.code and colors.tooltip_text in hover.callback.code

    def test_colors_the_page_chose_stay(self) -> None:
        figure_ = _figure()
        figure_.yaxis.axis_label_text_color = "#ff0000"  # the color of the axis' only series
        figure_.legend.border_line_color = None

        with using_color_mode(True):
            plot.Plot(figure_)

        assert figure_.yaxis[0].axis_label_text_color == "#ff0000"
        assert figure_.legend[0].border_line_color is None
        assert figure_.xaxis[0].axis_label_text_color == DARK.text

    def test_every_figure_of_a_layout_is_colored(self) -> None:
        figures = [_figure(), _figure()]

        with using_color_mode(True):
            html = to_xml(plot.Plot(plot.column(*figures), header="Diagnostics"))

        assert [f.background_fill_color for f in figures] == [DARK.background] * 2
        assert "Diagnostics" in html and "Bokeh" in html

    def test_outside_of_a_request_the_plot_is_light(self) -> None:
        figure_ = _figure()

        plot.Plot(figure_)

        assert figure_.background_fill_color == LIGHT.background


# Simulation of protanopia and deuteranopia on linear RGB (Machado, Oliveira, Fernandes 2009,
# severity 1), as the chart palette was checked with
CVD_SIMULATIONS = {
    "protan": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deutan": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
}
# OKLCH lightness band of chart colors per color mode, and the chroma below which a hue reads grey
LIGHTNESS_BANDS = {False: (0.43, 0.78), True: (0.48, 0.70)}
CHROMA_MIN = 0.10


def _oklab(color: str, simulation: str = "") -> tuple[float, float, float]:
    """OKLab coordinates of a ``#rrggbb`` color, as seen with a color vision deficiency."""
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    rgb = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    if simulation:
        matrix = CVD_SIMULATIONS[simulation]
        rgb = [min(1.0, max(0.0, sum(m * c for m, c in zip(row, rgb)))) for row in matrix]
    r, g, b = rgb
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
        1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
        0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_,
    )


def _distance(color: str, other: str, simulation: str = "") -> float:
    """OKLab distance x 100 of two colors."""
    return math.dist(_oklab(color, simulation), _oklab(other, simulation)) * 100


class TestChartColors:
    """The chart colors of the request's color mode, from the palette of the theme."""

    @pytest.mark.parametrize(
        ("dark", "colors", "card", "contrast_min"),
        [
            (True, plot.CHART_DARK, DARK.background, 3.0),
            # The light yellow (PV) stays below 3:1: every chart with it has a legend (ADR 0027)
            (False, plot.CHART_LIGHT, LIGHT.background, 2.3),
        ],
    )
    def test_series_colors_stay_apart_and_readable(
        self, dark: bool, colors: plot.ChartColors, card: str, contrast_min: float
    ) -> None:
        with using_color_mode(dark):
            assert plot.chart_colors() is colors

        assert len(set(colors.series)) == plot.CHART_SERIES_COLOR_COUNT
        low, high = LIGHTNESS_BANDS[dark]
        for color in colors.series:
            lightness, a, b = _oklab(color)
            assert low <= lightness <= high and math.hypot(a, b) >= CHROMA_MIN
            assert plot.contrast_ratio(color, card) >= contrast_min
        for color, neighbour in zip(colors.series, colors.series[1:]):
            # Neighbours are told apart at a glance, and also with a red-green deficiency
            assert _distance(color, neighbour) >= 15
            assert min(_distance(color, neighbour, cvd) for cvd in CVD_SIMULATIONS) >= 8

    def test_a_role_names_a_series_color_or_a_neutral_or_critical_one(self) -> None:
        colors = plot.CHART_LIGHT

        assert colors.color(plot.ChartMeaning.PV) == colors.series[5]
        assert colors.series_color(9) == colors.series[1]  # more series than colors repeat them
        assert (colors.color("neutral"), colors.color("critical")) == (
            colors.neutral,
            colors.critical,
        )

    @pytest.mark.parametrize(
        ("dark", "fill", "expected"),
        [
            (False, "#d6a20a", LIGHT.text),  # dark text on the yellow
            (False, "#4c6cd1", LIGHT.background),  # white text on the blue
            (True, "#6d8ff1", DARK.background),  # dark text on the light blue
        ],
    )
    def test_label_takes_the_theme_color_of_more_contrast(
        self, dark: bool, fill: str, expected: str
    ) -> None:
        with using_color_mode(dark):
            assert plot.label_color(fill) == expected
