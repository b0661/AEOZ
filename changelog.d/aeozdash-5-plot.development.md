AEOZdash builds its plots with `figure()` and embeds them with `Plot()` from `components/plot.py`,
the only module that imports Bokeh (architecture rule `aeozdash-bokeh-import`); `Plot()` applies the
theme. The color mode reaches the rendering code through `context.dark_mode()` instead of `dark`
values and arguments ([ADR 0026](docs/adr/0026-aeozdash-plots-follow-a-request-scoped-color-mode.md),
[#118](https://github.com/b0661/AEOZ/issues/118)).
