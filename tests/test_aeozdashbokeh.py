"""Tests for the Bokeh helpers of AEOZdash."""

from bokeh.models import LinearColorMapper
from bokeh.models.annotations import ColorBar
from bokeh.plotting import figure

from aeoz.applications.aeozdash.components.bokeh import (
    DARK_BACKGROUND,
    DARK_GRID,
    DARK_TEXT,
    bokey_apply_theme_to_plot,
)


def _color_bar(plot: figure) -> ColorBar:
    (color_bar,) = plot.select(type=ColorBar)
    assert isinstance(color_bar, ColorBar)
    return color_bar


def _plot_with_legend_and_color_bar() -> figure:
    plot = figure()
    plot.line([1, 2], [3, 4], legend_label="power_w")
    plot.add_layout(ColorBar(color_mapper=LinearColorMapper(palette="Viridis256")), "right")
    return plot


class TestBokeyApplyThemeToPlot:
    def test_legend_and_color_bar_are_dark_in_dark_mode(self) -> None:
        plot = _plot_with_legend_and_color_bar()

        bokey_apply_theme_to_plot(plot, dark=True)

        (legend,) = plot.legend
        assert legend.background_fill_color == DARK_BACKGROUND
        assert legend.border_line_color == DARK_GRID
        assert legend.label_text_color == legend.title_text_color == DARK_TEXT
        color_bar = _color_bar(plot)
        assert color_bar.background_fill_color == DARK_BACKGROUND
        assert color_bar.background_fill_alpha == 1.0
        for color in ("major_label_text_color", "title_text_color", "major_tick_line_color"):
            assert getattr(color_bar, color) == DARK_TEXT

    def test_axes_and_grid_are_dark_in_dark_mode(self) -> None:
        plot = _plot_with_legend_and_color_bar()

        bokey_apply_theme_to_plot(plot, dark=True)

        assert plot.background_fill_color == plot.border_fill_color == DARK_BACKGROUND
        for axis in plot.xaxis + plot.yaxis:
            assert axis.major_tick_line_color == DARK_TEXT
            assert axis.major_label_text_color == DARK_TEXT
        assert {grid.grid_line_color for grid in plot.xgrid + plot.ygrid} == {DARK_GRID}

    def test_legend_and_color_bar_keep_the_light_defaults_in_light_mode(self) -> None:
        plot = _plot_with_legend_and_color_bar()
        defaults = _plot_with_legend_and_color_bar()

        bokey_apply_theme_to_plot(plot, dark=False)

        (legend,), (default_legend,) = plot.legend, defaults.legend
        assert legend.background_fill_color == default_legend.background_fill_color
        assert legend.label_text_color == default_legend.label_text_color
        color_bar = _color_bar(plot)
        assert color_bar.background_fill_color == "#ffffff"
