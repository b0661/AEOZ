# AEOZdash plots follow a request-scoped color mode

AEOZdash renders its plots on the server with Bokeh, so the server has to know the color mode the
browser shows: `auto` (the system's), `light` or `dark`. The browser sent it with every request as
`dark` in the htmx values of the controls, read by four different helpers, and every plot builder
took a `dark` argument and called the theme function itself. The theme only knew figures: Plan
colored its legends and backgrounds by hand (`"#1e1e1e" if dark else "white"`), only Plan styled its
tooltips for the dark mode, and a legend or color bar added after the theme call kept Bokeh's
light defaults. The revamp of AEOZdash ([#118](https://github.com/b0661/AEOZ/issues/118)) gives the
color mode and the plots one home each.

- **The browser keeps the resolved color mode in a cookie**, `aeozdash_color_mode` (`light` or
  `dark`; `auto` resolved to the system's). The script in the page head writes it before the first
  request of the page content, the theme script again whenever the mode changes, before the
  content reloads in the new mode, and when a tab becomes visible again or is restored from the
  browser's page cache, so the tab the visitor turns to renders in its own mode (tabs share the
  cookie). The choice of the visitor (`auto`, `light`, `dark`) stays in the browser's local
  storage.
- **The color mode reaches the rendering code through a request-scoped `ContextVar`**, like the
  display language (ADR 0021): `ColorModeMiddleware` in `context.py` reads the cookie, a component
  asks `dark_mode()`. Without the cookie the page renders in light mode. `dark` leaves the htmx
  values, the routes and the signatures of the plot builders.
- **`components/plot.py` is the only AEOZdash module that imports Bokeh** (architecture rule
  `aeozdash-bokeh-import`, `tests/test_architecture.py`), like `components/html.py` for the HTML
  tags (ADR 0025). It re-exports the Bokeh models the pages need and `Figure` for annotations.
- **The theme is applied when a plot is embedded**: `Plot(layout, header)` colors every figure of
  the layout from the palette of the AEOZdash theme (`PlotColors`): background, text, axes, grid,
  legends, color bars, and tooltips through a hover callback with the popover colors (Bokeh draws
  tooltips in a shadow DOM). A color the page set itself, e.g. the color of the only series on an
  axis or a removed border, stays: the theme sets only the colors left at Bokeh's defaults. A page
  asks `dark_mode()` only for the colors of its data, and `plot_colors()` for a glyph drawn in a
  theme color, e.g. bar outlines in the background color.

## Considered Options

- **Keep `dark` in the htmx values**: rejected. Every control of every page has to send it, a
  link or a request built elsewhere renders light, and the routes had to pass it on.
- **The color mode in the visitor view state (ADR 0020)**: rejected. The first request of a page
  must already know it, and the visitor store is bounded; a cookie of a few bytes without secrets
  is a lasting preference like the display language.
- **Reload the page content when the cookie was missing**: not needed. Only the start page is
  rendered with the page itself, and it shows no plot; its logo follows the mode by CSS like the
  logo of the page header. Every other page loads its content after the head script wrote the
  cookie.
- **Pages call the theme function themselves** (the old way): rejected. Annotations added after
  the call stayed unthemed, and each page colored what the theme missed by hand.
- **Theme figures when they are created**: rejected. Legends, color bars and tooltips are added
  later.
- **Bokeh's global style sheets**: rejected. `GlobalInlineStyleSheet` goes into the document head
  and does not reach the shadow DOM of the tooltips.

## Consequences

- Plots on a full page load follow the color mode, and all tooltips follow it, not only Plan's.
- The colors of the data series stay the pages' own; a chart palette in the theme is the next step
  of the revamp.
- A response varies by the cookie (`Vary: Cookie`).
- A port of a parent EOSdash change maps the parent's `bokeh.py` to `components/plot.py`
  (`scripts/port_parent_patch.py`), and drops the `dark` arguments and values it adds.
