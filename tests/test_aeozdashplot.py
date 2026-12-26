"""Tests for the plots of AEOZdash (components.plot)."""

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
