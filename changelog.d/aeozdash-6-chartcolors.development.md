AEOZdash pages take the colors of their data from `plot.chart_colors()` by index (`chart-1` to
`chart-8` of the theme palette) and label colored glyphs with `plot.label_color()`, instead of
Bokeh palettes, color names and hex values
([ADR 0027](docs/adr/0027-aeozdash-chart-colors-come-from-the-theme.md),
[#118](https://github.com/b0661/AEOZ/issues/118)).
