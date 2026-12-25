# Module taken from https://github.com/koaning/fh-altair
# MIT license
from typing import Callable, Optional, cast

from bokeh.embed import components
from bokeh.models import LayoutDOM, Plot
from bokeh.models.annotations import ColorBar, Title
from bokeh.plotting import figure
from bokeh.resources import INLINE

from aeoz.applications.aeozdash.components.html import H4, Card, Div, NotStr
from aeoz.applications.aeozdash.components.theme import AEOZDASH_PALETTE, hsl_to_hex

# Bokeh accepts FigureOptions as constructor keywords, but its generated
# constructor signature only lists model properties. Preserve the typed result.
create_figure = cast(Callable[..., figure], figure)

# Javascript for bokeh - to be included by the page
BokehJS = [NotStr(INLINE.render_css()), NotStr(INLINE.render_js())]

# Colors of the plots from the AEOZdash palette: background (the card the plot sits on), text and
# lines, grid lines and annotation borders. The colors of the data series are not themed.
DARK_BACKGROUND = hsl_to_hex(AEOZDASH_PALETTE["dark"]["card"])
DARK_TEXT = hsl_to_hex(AEOZDASH_PALETTE["dark"]["card-foreground"])
DARK_GRID = hsl_to_hex(AEOZDASH_PALETTE["dark"]["border"])
LIGHT_BACKGROUND = hsl_to_hex(AEOZDASH_PALETTE["light"]["card"])
LIGHT_TEXT = hsl_to_hex(AEOZDASH_PALETTE["light"]["card-foreground"])
LIGHT_GRID = hsl_to_hex(AEOZDASH_PALETTE["light"]["border"])


def bokey_apply_theme_to_plot(plot: Plot, dark: bool) -> None:
    """Apply a dark or light theme to a Bokeh plot.

    This function modifies the appearance of a Bokeh `Plot` object in-place,
    adjusting background, border, title, axis, grid, legend and color bar colors
    based on the `dark` parameter.

    Args:
        plot (Plot): The Bokeh plot to style.
        dark (bool): Whether to apply the dark theme (`True`) or light theme (`False`).

    Notes:
        - This only affects the plot passed in; it does not change other plots
          in the same document.
        - Apply it after the legend (``legend_label``) and color bars are added:
          annotations created later keep the light Bokeh defaults.
    """
    if dark:
        plot.background_fill_color = DARK_BACKGROUND
        plot.border_fill_color = DARK_BACKGROUND
        cast(Title, plot.title).text_color = DARK_TEXT
        for ax in plot.xaxis + plot.yaxis:
            ax.axis_line_color = DARK_TEXT
            ax.major_tick_line_color = DARK_TEXT
            ax.major_label_text_color = DARK_TEXT
            ax.axis_label_text_color = DARK_TEXT
        # Grid lines
        for grid in plot.renderers:
            if hasattr(grid, "grid_line_color"):
                grid.grid_line_color = DARK_GRID
        for grid in plot.xgrid + plot.ygrid:
            grid.grid_line_color = DARK_GRID
        _apply_theme_to_annotations(
            plot, background=DARK_BACKGROUND, text=DARK_TEXT, border=DARK_GRID
        )
    else:
        plot.background_fill_color = LIGHT_BACKGROUND
        plot.border_fill_color = LIGHT_BACKGROUND
        cast(Title, plot.title).text_color = LIGHT_TEXT
        for ax in plot.xaxis + plot.yaxis:
            ax.axis_line_color = LIGHT_TEXT
            ax.major_tick_line_color = LIGHT_TEXT
            ax.major_label_text_color = LIGHT_TEXT
            ax.axis_label_text_color = LIGHT_TEXT
        # Grid lines
        for grid in plot.renderers:
            if hasattr(grid, "grid_line_color"):
                grid.grid_line_color = LIGHT_GRID
        for grid in plot.xgrid + plot.ygrid:
            grid.grid_line_color = LIGHT_GRID
        # Legends and color bars keep their light Bokeh defaults.


def _apply_theme_to_annotations(plot: Plot, background: str, text: str, border: str) -> None:
    """Colors of the legends and color bars: the plot colors do not reach annotations."""
    for legend in plot.legend:
        legend.background_fill_color = background
        legend.label_text_color = text
        legend.title_text_color = text
        legend.border_line_color = border
    for color_bar in plot.select(type=ColorBar):
        if not isinstance(color_bar, ColorBar):  # select() is typed as returning any model
            continue
        color_bar.background_fill_color = background
        color_bar.background_fill_alpha = 1.0
        color_bar.major_label_text_color = text
        color_bar.title_text_color = text
        color_bar.major_tick_line_color = text


def Bokeh(plot: LayoutDOM, header: Optional[str] = None) -> Card:
    """Convert a Bokeh plot or layout (e.g. a column of plots) to a FastHTML FT component."""
    script, div = components(plot)
    if header:
        header = H4(header, cls="mt-2")
    # Reserve the plot height before BokehJS has rendered the plot, so the page
    # layout (and scroll position) does not jump when the content is replaced.
    height = getattr(plot, "height", None)
    return Card(
        Div(NotStr(div), style=f"min-height: {height}px") if height else NotStr(div),
        NotStr(script),
        header=header,
    )
