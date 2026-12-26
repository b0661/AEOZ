# AEOZdash chart colors come from the theme

The colors of the data in AEOZdash plots had no common source: Prediction used Bokeh color names
(`lightblue`, `red`, `green`, `blue`), Control Bokeh's Category10, Profile fixed hex colors, and
Plan the openWB colors of Home Assistant, a 16-color Tailwind list for the other columns and its
own operation mode colors. None changed with the color mode (ADR 0026), and PV was green on one
page and light blue on another. The revamp of AEOZdash ([#118](https://github.com/b0661/AEOZ/issues/118))
gives them one source.

- **The theme holds eight chart colors**, `chart-1` to `chart-8` of `AEOZDASH_PALETTE`, light and
  dark: hues 45 degrees apart in OKLCH starting at the primary green, in a fixed order in which
  neighbours stay apart, also for color-blind readers (OKLab distance of neighbours at least 15,
  under simulated protanopia and deuteranopia at least 8). The dark steps are lighter for the dark
  card. They are green, violet, teal, orange, cyan, yellow, blue and rose.
- **Pages take them** from `plot.chart_colors()` (`ChartColors` of the request's color mode):
  `color(ChartMeaning.PV)` for data with a meaning, `series_color(i)` for the i-th of arbitrary
  series (Control diagnostics), the same color for a line and its points. Heat maps keep Viridis
  (`sequential`), readable in both modes and for color-blind readers; a cell without a value takes
  `missing`. `neutral` and `critical` are for data without a color of its own and for faults. A
  label on a colored glyph takes `label_color(fill)`, the theme's text or background color,
  whichever contrasts more.
- **A color carries the same meaning on every page** (`ChartMeaning` in `plot.py`): PV yellow
  (also the global irradiance), storage green, grid consumption rose, feed-in cyan, prices blue, EVs
  orange. Data without such a meaning takes violet or teal (`OTHER_1`, `OTHER_2`), the house load
  is neutral. Plan maps its columns by meaning; an operation mode takes the meaning of the energy
  it moves where one fits (self-consumption PV, forced charge grid, forced discharge and reserve
  backup storage, grid support export feed-in), else violet or teal, idle, off and waiting modes
  neutral, a fault critical. Modes without a meaning share violet and teal; their bars are
  labelled. A color a user
  chose for a Plan column stays theirs; white on the light card and black on the dark one are
  shown in the text color.

## Considered Options

- **Bokeh's or Tailwind's palettes**: rejected. Neither is stepped per color mode, and Category10
  is not checked for color-blind readers.
- **A validated general-purpose palette** (blue, orange, aqua, yellow, ...): rejected for one built
  from the theme, so the charts match the AEOZdash green; built and checked by the same rules.
- **Plot assigns the colors** to glyphs left at Bokeh's default: rejected. A line and its points
  would get two colors, and a series would change its color when another one is hidden.
- **Named roles in the theme** (pv, price, ...): rejected. The meanings are AEOZdash's, not the
  theme's: they name an index in `plot.py`, which fits Control's arbitrary diagnostic series too.
- **Keep the openWB defaults of Plan**: rejected (user). They are not stepped per color mode and
  PV would stay green while Prediction shows it yellow.

## Consequences

- The light yellow (PV) stays below 3:1 against the white card (2.3:1), a yellow that reaches it
  reads as olive; every chart with it has a legend.
- In Plan, the default columns PV and battery SoC are close colors; they differ by style (bars,
  dashed line).
- Control's diagnostic series take the colors by position, without a meaning; more than eight
  repeat them.
- Plan columns without a meaning are all neutral; a user who wants them apart chooses colors.
