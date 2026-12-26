"""Device profile editor for AEOZdash.

Lists the battery and inverter profiles of the EOS profile store and lets the
user view, edit, save, copy and delete them. The profile kind is selected at the
top of the page. All access goes through the REST API of EOS
(``/v1/profile/<kind>``); EOS validates every document before it is saved.

Packaged profiles (shipped with EOS) are read only. Saving one stores a user
profile of the same name that overrides it; deleting that user profile reverts
to the packaged one. Saved profiles take effect at once in EOS, also for
running device controllers.

The document is edited as JSON. The summary and the Bokeh plots show the
stored profile, after a save the saved one. *Preview* draws them from the
editor text instead, without saving, so changes can be checked before they
reach EOS and the device controllers. The plots show:

- heat maps of the charge and discharge limit maps (SoC versus temperature),
  drawn from the limit maps compiled by EOS (``compile_battery_profile``), i.e.
  the dense lookup table EOS uses at runtime: the interpolation of the profile
  (bilinear, nearest, none), the hard temperature cutoffs (inhibited cells) and
  the C-rate unit are all as EOS applies them. The breakpoints of the document
  are marked; their values are also listed in a table,
- the charge and discharge efficiency curves.

The efficiency plot draws each curve the way EOS evaluates it
(``PrecomputedEfficiencyCurve.lookup``), by mapping the interpolation of the
profile to a Bokeh glyph:

- ``linear``: a line through the breakpoints,
- ``nearest``: a step that changes at the midpoints between breakpoints
  (``step(mode="center")``),
- ``none``: only the breakpoints (other C-rates have no efficiency),

and the out-of-range behavior to the parts left and right of the curve:
``clamp_to_nearest`` as dashed lines at the end values, ``reject`` as nothing.

For an inverter profile the page shows the DC→AC and AC→DC efficiency curves
over the load fraction and the power derating over the ambient temperature,
with the default temperature of 45 degC marked. These curves are read linearly
and clamped at their ends, which the dashed parts show.
"""

import json
from typing import Any, Callable, Optional
from urllib.parse import urlencode

import numpy as np
from loguru import logger
from starlette.requests import Request

from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import (
    action_attrs,
    client_error,
    dispatch,
)
from aeoz.applications.aeozdash.components.html import (
    H4,
    A,
    ButtonT,
    Details,
    Div,
    DivHStacked,
    FastHTML,
    Form,
    Grid,
    HiddenInput,
    Input,
    Option,
    P,
    Select,
    Summary,
    Table,
    Tbody,
    Td,
    TextArea,
    Th,
    Thead,
    Tr,
)
from aeoz.applications.aeozdash.components.plot import (
    ChartMeaning,
    ColorBar,
    ColumnDataSource,
    DataRenderer,
    HoverTool,
    ImageGlyph,
    LinearColorMapper,
    Plot,
    Span,
    chart_colors,
    figure,
    finish_figure,
    plot_colors,
)
from aeoz.applications.aeozdash.components.widgets import (
    ConfigButton,
    ConfigSection,
    Error,
    Info,
    JsonView,
    Success,
)
from aeoz.applications.aeozdash.context import display_parameters
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import N_, tr
from aeoz.devices.profile.batteryprofile import (
    BatteryProfile,
    BatteryProfileSettings,
    EfficiencyCurve,
    EfficiencyInterpolation,
    OutOfRangeBehavior,
)
from aeoz.devices.profile.inverterprofile import (
    InverterEfficiencyCurve,
    InverterProfileSettings,
    PowerDeratingCurve,
)
from aeoz.devices.profile.profilestore import (
    PROFILE_NAME_PATTERN,
    RESERVED_PROFILE_NAMES,
    ProfileDocument,
)
from aeoz.devices.settings.inverterresolution import (
    INVERTER_DEFAULT_TEMPERATURE_DEGC,
)

PAGE_PATH = "/aeozdash/profile"
PROFILE_SELECT_ID = "profile-select"
EDITOR_FORM_ID = "profile-editor"

# Profile kinds of the page: kind -> (label, default profile, document type).
PROFILE_KINDS: dict[str, tuple[str, str, type[ProfileDocument[Any]]]] = {
    "battery": (N_("Battery"), "generic-lfp", BatteryProfileSettings),
    "inverter": (N_("Inverter"), "generic-hybrid", InverterProfileSettings),
}
# Names of the profile kinds within a sentence, e.g. "No battery profiles available."
KIND_NAMES: dict[str, str] = {"battery": N_("battery"), "inverter": N_("inverter")}
DEFAULT_KIND = "battery"

# Plot heights [px], kept low for a condensed page.
LIMIT_MAP_HEIGHT_PX = 320
CURVE_PLOT_HEIGHT_PX = 280

# Explanatory text: the muted text color of the theme, readable in light and dark mode.
HINT_CLS = "text-sm text-muted-foreground"

# Collapsible sections of the profile page: (id, open on the first load).
SECTION_EDITOR = "editor"
SECTION_LIMITS = "limits"
SECTION_EFFICIENCY = "efficiency"
SECTION_JSON = "json"
SECTION_DERATING = "derating"
SECTION_DEFAULT_OPEN: dict[str, bool] = {
    SECTION_EDITOR: False,
    SECTION_DERATING: True,
    SECTION_LIMITS: True,
    SECTION_EFFICIENCY: True,
    SECTION_JSON: False,
}

# Sharing a profile: a new issue with the battery profile form of the EOS repository,
# filled in through URL parameters (one per form field id).
SHARE_ISSUE_URL = "https://github.com/b0661/AEOZ/issues/new"
# Issue form per profile kind: .github/ISSUE_TEMPLATE/<kind>-profile.yml, with the
# fields "<kind>_model", "profile_name" and "profile".
SHARE_ISSUE_TEMPLATE = "{kind}-profile.yml"
# Longer URLs are not reliably accepted by GitHub; the profile is then pasted by hand.
SHARE_URL_MAX_LENGTH = 8000

# Efficiency curves of a profile document: (document key, label, chart color).
EFFICIENCY_CURVES: tuple[tuple[str, str, ChartMeaning], ...] = (
    ("charge_efficiency", N_("Charge"), ChartMeaning.OTHER_1),
    ("discharge_efficiency", N_("Discharge"), ChartMeaning.OTHER_2),
)
# Names of the efficiency curves within a sentence, e.g. "No charge efficiency curve".
CURVE_NAMES = {"charge_efficiency": N_("charge"), "discharge_efficiency": N_("discharge")}
# The plot extends this much beyond the last breakpoint, to show the out-of-range behavior.
EFFICIENCY_PLOT_MARGIN = 0.25

# Fields shown in the summary: (document key, label, unit).
SUMMARY_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("battery_model", N_("Model"), ""),
    ("scale_efficiency_curves", N_("Scale losses from one efficiency"), ""),
    ("chemistry", N_("Chemistry"), ""),
    ("nominal_capacity_wh", N_("Nominal capacity"), "Wh"),
    ("efficiency_reference_capacity_wh", N_("Reference capacity for efficiency"), "Wh"),
    ("nominal_voltage_v", N_("Nominal voltage"), "V"),
    ("max_charge_power_w", N_("Max. charge power"), "W"),
    ("max_discharge_power_w", N_("Max. discharge power"), "W"),
    ("technical_min_soc_percent", N_("Technical min. SoC"), "%"),
    ("technical_max_soc_percent", N_("Technical max. SoC"), "%"),
    ("full_charge_interval_days", N_("Full charge interval"), "d"),
    ("full_charge_detect_percentage", N_("Full charge detected from"), "%"),
)

# Fields shown in the summary of an inverter profile: (document key, label, unit).
INVERTER_SUMMARY_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("inverter_model", N_("Model"), ""),
    ("scale_efficiency_curves", N_("Scale losses from one efficiency"), ""),
    ("nominal_power_w", N_("Nominal power"), "W"),
    ("standby_power_w", N_("Standby power"), "W"),
    ("max_ac_charge_power_w", N_("Max. AC charge power"), "W"),
    ("ac_charge_limits_total_charge", N_("AC charge limit also limits PV charging"), ""),
)
# Efficiency curves of an inverter profile document: (document key, label, chart color), the
# same colors as charge and discharge of a battery.
INVERTER_EFFICIENCY_CURVES: tuple[tuple[str, str, ChartMeaning], ...] = (
    ("dc_to_ac_efficiency", N_("DC→AC (discharge)"), ChartMeaning.OTHER_2),
    ("ac_to_dc_efficiency", N_("AC→DC (grid charge)"), ChartMeaning.OTHER_1),
)


def _entry_label(entry: dict[str, Any]) -> str:
    """Label of a profile in the selection."""
    if entry["source"] == "package":
        return tr("{name} (packaged)", name=entry["name"])
    if entry["packaged"]:
        return tr("{name} (user, overrides packaged)", name=entry["name"])
    return tr("{name} (user)", name=entry["name"])


def _format_value(value: Any, unit: str) -> str:
    if value is None:
        return "-"
    return f"{value} {unit}".strip()


def ProfileSection(
    title: str, *content: Any, open: bool = False, data_profile_section: str
) -> Details:
    """Compact collapsible section of the profile page (``ConfigSection``, compact).

    The section id is reported with every page action, so the page keeps the
    section open or closed when it is replaced.

    Args:
        title: Title shown in the summary.
        *content: Content of the section.
        open: Whether the section is open.
        data_profile_section: Section id, e.g. ``SECTION_LIMITS``.
    """
    return ConfigSection(
        title, *content, open=open, compact=True, data_profile_section=data_profile_section
    )


def _summary_item(label: str, value: Any) -> Div:
    """One compact label/value pair in the profile summary."""
    return Div(
        P(tr(label), cls="text-xs text-muted-foreground leading-tight"),
        P(str(value), cls="text-sm font-medium leading-tight"),
        cls="min-w-0 px-3 py-2 border -mt-px -ml-px",
    )


def _summary_strip(items: list[tuple[str, Any]]) -> Div:
    """Render profile metadata as a compact, wrapping information grid.

    Every cell has a full border; the negative margins (and the grid padding
    that compensates them) let neighbouring borders overlap into single lines,
    also between wrapped rows and around a last row that is not full.
    ``auto-fit`` leaves no empty columns. Neither the grid nor the cells have a
    background of their own: the tab background shows.
    """
    return Div(
        *(_summary_item(label, value) for label, value in items),
        cls="grid grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] pt-px pl-px",
    )


def ProfileSummary(document: dict[str, Any]) -> Div:
    """Compact key data of a battery profile document."""
    cutoffs = document.get("hard_cutoffs") or {}
    items = [(label, _format_value(document.get(key), unit)) for key, label, unit in SUMMARY_FIELDS]
    items.extend(
        [
            (
                tr("Charge temperature"),
                f"{_format_value(cutoffs.get('charge_allowed_below_degC'), 'degC')} – "
                f"{_format_value(cutoffs.get('charge_allowed_above_degC'), 'degC')}",
            ),
            (
                tr("Discharge temperature"),
                f"{_format_value(cutoffs.get('discharge_allowed_below_degC'), 'degC')} – "
                f"{_format_value(cutoffs.get('discharge_allowed_above_degC'), 'degC')}",
            ),
        ]
    )
    return _summary_strip(items)


def LimitMapTable(title: str, document: dict[str, Any], key: str) -> Div:
    """Read-only table of a limit map: temperature rows, SoC columns."""
    axes = document.get("axes") or {}
    temperatures = axes.get("temperature_degC") or []
    socs = axes.get("soc_percent") or []
    values = (document.get(key) or {}).get("values") or []
    unit = (document.get("units") or {}).get("limit", "")
    if not temperatures or not socs or len(values) != len(temperatures):
        return Div(H4(title), P(tr("No limit map to show.")))
    return Div(
        H4(f"{title} [{unit}]"),
        Div(
            Table(
                Thead(Tr(Th("degC \\ SoC %"), *(Th(str(soc)) for soc in socs))),
                Tbody(
                    *(
                        Tr(Th(str(temperature)), *(Td(str(value)) for value in row))
                        for temperature, row in zip(temperatures, values)
                    )
                ),
                cls="text-xs",
            ),
            cls="overflow-x-auto",
        ),
    )


# Limit maps of a profile: (attribute of BatteryProfile, document key, label).
# Temperature resolution of the drawn heat maps at the hard cutoffs [degC].
HEATMAP_TEMPERATURE_RESOLUTION_DEGC: float = 0.1

LIMIT_MAPS: tuple[tuple[str, str, str], ...] = (
    ("charge_map", "charge_limit_crate", N_("Charge limit")),
    ("discharge_map", "discharge_limit_crate", N_("Discharge limit")),
)


def limit_heatmap_image(profile: BatteryProfile, attribute: str) -> dict[str, Any]:
    """Map a compiled limit map to the parameters of a Bokeh ``image`` glyph.

    The compiled map is the lookup table EOS uses: a query is rounded to the
    nearest cell (``PrecomputedChargeDischargeLimitMap.lookup``). Each cell is
    therefore drawn centered on its grid point, ``t_step`` x ``s_step`` wide.
    The hard cutoffs are checked on the exact temperature, so every cell row is
    drawn as rows of ``HEATMAP_TEMPERATURE_RESOLUTION_DEGC``; rows outside the
    cutoffs are blank.

    Args:
        profile: Compiled battery profile.
        attribute: ``"charge_map"`` or ``"discharge_map"``.

    Returns:
        ``image`` (rows: temperature, columns: SoC; NaN where EOS inhibits the
        direction), ``x``/``y`` (lower left corner, SoC % / degC), ``dw``/``dh``
        (width / height).
    """
    limit_map = getattr(profile, attribute)
    grid = np.asarray(limit_map.grid, dtype=float)
    rows_per_cell = max(1, round(limit_map.t_step / HEATMAP_TEMPERATURE_RESOLUTION_DEGC))
    grid = np.repeat(grid, rows_per_cell, axis=0)
    row_height = limit_map.t_step / rows_per_cell
    bottom = limit_map.t_min - limit_map.t_step / 2.0
    row_centers = bottom + (np.arange(grid.shape[0]) + 0.5) * row_height
    inhibited = np.zeros(grid.shape[0], dtype=bool)
    if limit_map.allowed_min_degC is not None:
        inhibited |= row_centers < limit_map.allowed_min_degC
    if limit_map.allowed_max_degC is not None:
        inhibited |= row_centers > limit_map.allowed_max_degC
    grid[inhibited, :] = np.nan
    return {
        "image": grid,
        "x": limit_map.s_min - limit_map.s_step / 2.0,
        "y": limit_map.t_min - limit_map.t_step / 2.0,
        "dw": limit_map.n_soc * limit_map.s_step,
        "dh": limit_map.n_temp * limit_map.t_step,
    }


def LimitHeatMap(
    profile: BatteryProfile,
    document: dict[str, Any],
    attribute: str,
    key: str,
    title: str,
    high: float,
) -> Any:
    """Bokeh heat map of one limit map, with the breakpoints of the document."""
    unit = profile.limit_unit
    image = limit_heatmap_image(profile, attribute)
    colors = chart_colors()
    mapper = LinearColorMapper(
        palette=colors.sequential, low=0.0, high=high, nan_color=colors.missing
    )
    plot = figure(
        title=tr("{title} [{unit}] (as evaluated by EOS)", title=title, unit=unit),
        x_axis_label="SoC [%]",
        y_axis_label=tr("Temperature [degC]"),
        x_range=(image["x"], image["x"] + image["dw"]),
        y_range=(image["y"], image["y"] + image["dh"]),
        sizing_mode="stretch_width",
        height=LIMIT_MAP_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    image_renderer = plot.add_glyph(
        ColumnDataSource({"image": [image["image"]]}),
        ImageGlyph(
            image="image",
            x=image["x"],
            y=image["y"],
            dw=image["dw"],
            dh=image["dh"],
            color_mapper=mapper,
        ),
    )
    plot.add_tools(
        HoverTool(
            renderers=[image_renderer],
            tooltips=[
                ("SoC", "$x{0} %"),
                (tr("temperature"), "$y{0.0} degC"),
                (tr("limit [{unit}]", unit=unit), "@image{0.00}"),
            ],
        )
    )

    axes = document.get("axes") or {}
    temperatures = axes.get("temperature_degC") or []
    socs = axes.get("soc_percent") or []
    values = (document.get(key) or {}).get("values") or []
    if temperatures and socs and len(values) == len(temperatures):
        points = ColumnDataSource(
            {
                "soc": [soc for _ in temperatures for soc in socs],
                "temperature": [t for t in temperatures for _ in socs],
                "value": [v for row in values for v in row],
            }
        )
        point_renderer = plot.scatter(
            "soc",
            "temperature",
            source=points,
            size=6,
            fill_color=plot_colors().background,
            line_color=plot_colors().text,
        )
        plot.add_tools(
            HoverTool(
                renderers=[point_renderer],
                tooltips=[
                    (tr("breakpoint"), "@soc %, @temperature degC"),
                    (tr("limit [{unit}]", unit=unit), "@value"),
                ],
            )
        )
    plot.add_layout(ColorBar(color_mapper=mapper, title=unit), "right")
    plot.toolbar.autohide = True
    return Plot(plot)


def LimitMaps(document: dict[str, Any], open: bool = True) -> Any:
    """Heat maps of the charge and discharge limit maps, and their breakpoint values.

    The document is compiled like EOS compiles it; a document that does not
    compile (e.g. while editing) is reported instead of drawn.
    """
    tables = Details(
        Summary(tr("Breakpoint values"), cls="cursor-pointer"),
        Grid(
            *(LimitMapTable(tr(label), document, key) for _, key, label in LIMIT_MAPS),
            cols_max=2,
        ),
    )
    try:
        profile = BatteryProfileSettings.model_validate(document).to_limits()
    except ValueError as exc:
        return ProfileSection(
            tr("Charge and discharge limits"),
            Error(tr("The limit maps can not be compiled: {exc}", exc=exc)),
            tables,
            open=open,
            data_profile_section=SECTION_LIMITS,
        )
    grids = [
        np.asarray(getattr(profile, attribute).grid, dtype=float) for attribute, _, _ in LIMIT_MAPS
    ]
    finite = [grid[np.isfinite(grid)] for grid in grids]
    high = max((float(values.max()) for values in finite if values.size), default=1.0) or 1.0
    return ProfileSection(
        tr("Charge and discharge limits"),
        Grid(
            *(
                LimitHeatMap(profile, document, attribute, key, tr(label), high)
                for attribute, key, label in LIMIT_MAPS
            ),
            cols_max=2,
        ),
        P(
            tr(
                "Colors: the limit EOS uses at each SoC and temperature (both maps share the color "
                "scale). Gray: the direction is inhibited (hard temperature cutoff). Circles: the "
                "breakpoints of the profile document."
            ),
            cls=HINT_CLS,
        ),
        tables,
        open=open,
        data_profile_section=SECTION_LIMITS,
    )


def efficiency_glyphs(curve: EfficiencyCurve, c_rate_max: float) -> dict[str, Any]:
    """Map an efficiency curve to the Bokeh glyphs that draw it as EOS evaluates it.

    Args:
        curve: Validated efficiency curve.
        c_rate_max: Right end of the plot [C-rate]; the left end is 0.

    Returns:
        A dict with:

        - ``points``: ``(c_rates, efficiencies)`` of the breakpoints, always drawn
          as markers.
        - ``inside``: ``(glyph, c_rates, efficiencies)`` between the first and last
          breakpoint: ``glyph`` is ``"line"`` (linear), ``"step"`` (nearest, step
          at the midpoints) or None (none: breakpoints only).
        - ``outside``: list of ``(c_rates, efficiencies)`` dashed segments left of
          the first and right of the last breakpoint (clamp to nearest); empty if
          out-of-range C-rates are rejected.
    """
    c_rates = list(curve.c_rate)
    efficiencies = list(curve.efficiency)
    glyph: Optional[str] = {
        EfficiencyInterpolation.LINEAR: "line",
        EfficiencyInterpolation.NEAREST: "step",
        EfficiencyInterpolation.NONE: None,
    }[curve.interpolation]
    outside: list[tuple[list[float], list[float]]] = []
    if curve.out_of_range_behavior == OutOfRangeBehavior.CLAMP_TO_NEAREST:
        if c_rates[0] > 0.0:
            outside.append(([0.0, c_rates[0]], [efficiencies[0]] * 2))
        if c_rate_max > c_rates[-1]:
            outside.append(([c_rates[-1], c_rate_max], [efficiencies[-1]] * 2))
    return {
        "points": (c_rates, efficiencies),
        "inside": (glyph, c_rates, efficiencies),
        "outside": outside,
    }


def _interpolation_label(curve: EfficiencyCurve) -> str:
    mode = {
        EfficiencyInterpolation.LINEAR: N_("linear"),
        EfficiencyInterpolation.NEAREST: N_("nearest"),
        EfficiencyInterpolation.NONE: N_("breakpoints only"),
    }[curve.interpolation]
    if curve.out_of_range_behavior == OutOfRangeBehavior.CLAMP_TO_NEAREST:
        return tr("{mode}, out of range clamped", mode=tr(mode))
    return tr("{mode}, out of range rejected", mode=tr(mode))


def EfficiencyPlot(document: dict[str, Any], open: bool = True) -> Any:
    """Bokeh plot of the charge and discharge efficiency curves of a profile document.

    Curves the document does not have (e.g. while editing) are reported as an
    error below the plot, as the profile requires both; invalid curves are
    reported instead of drawn.
    """
    curves: list[tuple[str, str, EfficiencyCurve]] = []
    notes: list[Any] = []
    for key, label, meaning in EFFICIENCY_CURVES:
        color = chart_colors().color(meaning)
        raw = document.get(key)
        if raw is None:
            notes.append(
                Error(
                    tr(
                        "No {curve} efficiency curve: the profile requires '{key}' and cannot be "
                        "saved without it.",
                        curve=tr(CURVE_NAMES[key]),
                        key=key,
                    )
                )
            )
            continue
        try:
            curves.append((label, color, EfficiencyCurve.model_validate(raw)))
        except ValueError as exc:
            notes.append(
                Error(
                    tr(
                        "Invalid {curve} efficiency curve: {error}",
                        curve=tr(CURVE_NAMES[key]),
                        error=exc,
                    )
                )
            )
    if not curves:
        return ProfileSection(
            tr("Efficiency"), *notes, open=open, data_profile_section=SECTION_EFFICIENCY
        )

    c_rate_max = max(curve.c_rate[-1] for _, _, curve in curves) * (1.0 + EFFICIENCY_PLOT_MARGIN)
    capacity_wh = document.get("efficiency_reference_capacity_wh") or document.get(
        "nominal_capacity_wh"
    )
    tooltips = [
        ("", "@label"),
        ("C-rate", "@c_rate{0.00} C"),
        (tr("efficiency"), "@efficiency_pct{0.0} %"),
    ]
    if capacity_wh:
        tooltips.insert(2, (tr("power"), "@power_w{0} W"))

    plot = figure(
        title=tr("Battery efficiency versus C-rate (as evaluated by EOS)"),
        x_axis_label="C-rate [1/h]",
        y_axis_label=tr("Efficiency [%]"),
        x_range=(0.0, c_rate_max),
        sizing_mode="stretch_width",
        height=CURVE_PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    point_renderers: list[DataRenderer] = []
    for label, color, curve in curves:
        glyphs = efficiency_glyphs(curve, c_rate_max)
        legend = f"{tr(label)} ({_interpolation_label(curve)})"
        glyph, xs, ys = glyphs["inside"]
        ys_pct = [100.0 * y for y in ys]
        if glyph == "line":
            plot.line(xs, ys_pct, color=color, line_width=2, legend_label=legend)
        elif glyph == "step":
            plot.step(xs, ys_pct, mode="center", color=color, line_width=2, legend_label=legend)
        for seg_x, seg_y in glyphs["outside"]:
            plot.line(
                seg_x,
                [100.0 * y for y in seg_y],
                color=color,
                line_width=2,
                line_dash="dashed",
                line_alpha=0.6,
                legend_label=legend,
            )
        pxs, pys = glyphs["points"]
        source = ColumnDataSource(
            {
                "c_rate": pxs,
                "efficiency_pct": [100.0 * y for y in pys],
                "power_w": [c * capacity_wh for c in pxs] if capacity_wh else [None] * len(pxs),
                "label": [tr(label)] * len(pxs),
            }
        )
        point_renderers.append(
            plot.scatter(
                "c_rate", "efficiency_pct", source=source, size=8, color=color, legend_label=legend
            )
        )
    plot.add_tools(HoverTool(renderers=point_renderers, tooltips=tooltips))
    plot.legend.location = "bottom_left"
    plot.legend.click_policy = "hide"
    plot.toolbar.autohide = True
    return ProfileSection(
        tr("Efficiency"),
        Plot(plot),
        P(
            tr(
                "Dashed: C-rates outside the curve, clamped to its end value. Hover over a "
                "breakpoint for its values (power for {capacity} Wh).",
                capacity=capacity_wh,
            )
            if capacity_wh
            else tr(
                "Dashed: C-rates outside the curve, clamped to its end value. Hover over a "
                "breakpoint for its values."
            ),
            cls=HINT_CLS,
        ),
        *notes,
        open=open,
        data_profile_section=SECTION_EFFICIENCY,
    )


def _clamped_segments(
    xs: list[float], ys: list[float], x_min: float, x_max: float
) -> list[tuple[list[float], list[float]]]:
    """Dashed extensions of a clamped curve to the left and right plot edges."""
    segments: list[tuple[list[float], list[float]]] = []
    if x_min < xs[0]:
        segments.append(([x_min, xs[0]], [ys[0], ys[0]]))
    if x_max > xs[-1]:
        segments.append(([xs[-1], x_max], [ys[-1], ys[-1]]))
    return segments


def _derating_fraction(document: dict[str, Any], temperature_degC: float) -> Optional[float]:
    """Allowed power fraction of an inverter document at a temperature, None if invalid."""
    raw = document.get("power_derating")
    if raw is None:
        return 1.0
    try:
        return PowerDeratingCurve.model_validate(raw).to_curve().lookup(temperature_degC)
    except ValueError:
        return None


def InverterSummary(document: dict[str, Any]) -> Div:
    """Compact key data of an inverter profile document."""
    items: list[tuple[str, Any]] = []
    for key, label, unit in INVERTER_SUMMARY_FIELDS:
        value = document.get(key)
        text = (
            (tr("yes") if value else tr("no"))
            if isinstance(value, bool)
            else _format_value(value, unit)
        )
        items.append((label, text))
    fraction = _derating_fraction(document, INVERTER_DEFAULT_TEMPERATURE_DEGC)
    items.append(
        (
            tr(
                "Power at {temperature} degC",
                temperature=format(INVERTER_DEFAULT_TEMPERATURE_DEGC, "g"),
            ),
            "-" if fraction is None else f"{100.0 * fraction:.0f} %",
        )
    )
    return _summary_strip(items)


def InverterEfficiencyPlot(document: dict[str, Any], open: bool = True) -> Any:
    """Bokeh plot of the DC→AC and AC→DC efficiency curves of an inverter profile.

    Invalid curves (e.g. while editing) are reported instead of drawn.
    """
    curves: list[tuple[str, str, InverterEfficiencyCurve]] = []
    notes: list[Any] = []
    for key, label, meaning in INVERTER_EFFICIENCY_CURVES:
        color = chart_colors().color(meaning)
        raw = document.get(key)
        if raw is None:
            notes.append(Error(tr("The {curve} efficiency curve is missing.", curve=tr(label))))
            continue
        try:
            curves.append((label, color, InverterEfficiencyCurve.model_validate(raw)))
        except ValueError as exc:
            notes.append(
                Error(tr("Invalid {curve} efficiency curve: {error}", curve=tr(label), error=exc))
            )
    if not curves:
        return ProfileSection(
            tr("Efficiency"), *notes, open=open, data_profile_section=SECTION_EFFICIENCY
        )

    x_max = max(1.0, max(curve.load_fraction[-1] for _, _, curve in curves)) * (
        1.0 + EFFICIENCY_PLOT_MARGIN
    )
    nominal_power_w = document.get("nominal_power_w")
    tooltips = [
        ("", "@label"),
        (tr("load fraction"), "@load_fraction{0.00}"),
        (tr("efficiency"), "@efficiency_pct{0.0} %"),
    ]
    if nominal_power_w:
        tooltips.insert(2, (tr("AC power"), "@power_w{0} W"))
    plot = figure(
        title=tr("Inverter efficiency versus load fraction (as evaluated by EOS)"),
        x_axis_label=tr("Load fraction (AC power / nominal power)"),
        y_axis_label=tr("Efficiency [%]"),
        x_range=(0.0, x_max),
        sizing_mode="stretch_width",
        height=CURVE_PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    point_renderers: list[DataRenderer] = []
    for label, color, curve in curves:
        xs = list(curve.load_fraction)
        ys = [100.0 * y for y in curve.efficiency]
        plot.line(xs, ys, color=color, line_width=2, legend_label=tr(label))
        for seg_x, seg_y in _clamped_segments(xs, ys, 0.0, x_max):
            plot.line(
                seg_x,
                seg_y,
                color=color,
                line_width=2,
                line_dash="dashed",
                line_alpha=0.6,
                legend_label=tr(label),
            )
        source = ColumnDataSource(
            {
                "load_fraction": xs,
                "efficiency_pct": ys,
                "power_w": [x * nominal_power_w for x in xs]
                if nominal_power_w
                else [None] * len(xs),
                "label": [tr(label)] * len(xs),
            }
        )
        point_renderers.append(
            plot.scatter(
                "load_fraction",
                "efficiency_pct",
                source=source,
                size=8,
                color=color,
                legend_label=tr(label),
            )
        )
    plot.add_tools(HoverTool(renderers=point_renderers, tooltips=tooltips))
    finish_figure(plot, "bottom_left")
    return ProfileSection(
        tr("Efficiency"),
        Plot(plot),
        P(
            tr(
                "Linear between the breakpoints. Dashed: load fractions outside the curve, "
                "clamped to its end value."
            ),
            cls=HINT_CLS,
        ),
        *notes,
        open=open,
        data_profile_section=SECTION_EFFICIENCY,
    )


def DeratingPlot(document: dict[str, Any], open: bool = True) -> Any:
    """Bokeh plot of the power derating of an inverter profile over the temperature."""
    raw = document.get("power_derating")
    if raw is None:
        return ProfileSection(
            tr("Power derating"),
            P(tr("No power derating: the full nominal power applies at every temperature.")),
            open=open,
            data_profile_section=SECTION_DERATING,
        )
    try:
        derating = PowerDeratingCurve.model_validate(raw)
    except ValueError as exc:
        return ProfileSection(
            tr("Power derating"),
            Error(tr("Invalid power derating: {exc}", exc=exc)),
            open=open,
            data_profile_section=SECTION_DERATING,
        )

    xs = list(derating.temperature_degC)
    ys = [100.0 * y for y in derating.power_fraction]
    x_min = min(xs[0], INVERTER_DEFAULT_TEMPERATURE_DEGC) - 10.0
    x_max = max(xs[-1], INVERTER_DEFAULT_TEMPERATURE_DEGC) + 10.0
    plot = figure(
        title=tr("Allowed power versus ambient temperature (as evaluated by EOS)"),
        x_axis_label=tr("Ambient temperature [degC]"),
        y_axis_label=tr("Allowed power [% of nominal]"),
        x_range=(x_min, x_max),
        y_range=(0.0, 105.0),
        sizing_mode="stretch_width",
        height=CURVE_PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    color = chart_colors().color(ChartMeaning.OTHER_1)
    plot.line(xs, ys, color=color, line_width=2, legend_label=tr("Derating"))
    for seg_x, seg_y in _clamped_segments(xs, ys, x_min, x_max):
        plot.line(
            seg_x,
            seg_y,
            color=color,
            line_width=2,
            line_dash="dashed",
            line_alpha=0.6,
            legend_label=tr("Derating"),
        )
    source = ColumnDataSource({"temperature": xs, "power_pct": ys})
    points = plot.scatter("temperature", "power_pct", source=source, size=8, color=color)
    plot.add_tools(
        HoverTool(
            renderers=[points],
            tooltips=[
                (tr("temperature"), "@temperature{0.0} degC"),
                (tr("power"), "@power_pct{0} %"),
            ],
        )
    )
    plot.add_layout(
        Span(
            location=INVERTER_DEFAULT_TEMPERATURE_DEGC,
            dimension="height",
            line_color=chart_colors().neutral,
            line_dash="dotted",
            line_width=2,
        )
    )
    finish_figure(plot, "bottom_left")
    return ProfileSection(
        tr("Power derating"),
        Plot(plot),
        P(
            tr(
                "Dotted: {temperature} degC, the temperature EOS assumes without a measurement "
                "of '<device_id>-temperature-degc'. Dashed: temperatures outside the curve, "
                "clamped to its end value.",
                temperature=format(INVERTER_DEFAULT_TEMPERATURE_DEGC, "g"),
            ),
            cls=HINT_CLS,
        ),
        open=open,
        data_profile_section=SECTION_DERATING,
    )


# Values every action of the page sends, read in the browser: the sections that are open now, so the page keeps them open or closed when it is replaced. A section that is
# no ``details`` element (the editor) counts as open while it is on the page.
PAGE_JS = {
    "open_sections": 'Array.from(document.querySelectorAll("#page-content [data-profile-section]"))'
    '.filter(d => d.tagName !== "DETAILS" || d.open)'
    '.map(d => d.dataset.profileSection).join(",")',
}


# Actions that use the editor: it stays open after them.
EDITOR_ACTIONS = ("edit", "preview", "save", "save_as")


def editor_open(data: dict[str, Any]) -> bool:
    """Return whether the page shows the editor (edit mode).

    Edit mode starts with the Edit button and ends with Close; it is kept across
    the other actions, e.g. a profile change, through the reported open
    sections.

    Args:
        data: Values of the page request.
    """
    action = data.get("action")
    if action == "close":
        return False
    return action in EDITOR_ACTIONS or section_open(data, SECTION_EDITOR)


def EditButton(kind: str, editing: bool) -> Any:
    """Toolbar button that opens or closes the editor of the selected profile."""
    return ConfigButton(
        tr("Close editor") if editing else tr("Edit"),
        hx_swap="innerHTML",
        hx_include=f"#{PROFILE_SELECT_ID}",
        **action_attrs(PAGE_PATH, "close" if editing else "edit", js=PAGE_JS, kind=kind),
    )


def section_open(data: dict[str, Any], section: str) -> bool:
    """Return whether a section of the page is open.

    As the user left it if the request reports the open sections, otherwise
    the default of the first load.

    Args:
        data: Values of the page request.
        section: Section id, e.g. ``SECTION_LIMITS``.
    """
    if "open_sections" not in data:
        return SECTION_DEFAULT_OPEN[section]
    return section in str(data["open_sections"]).split(",")


def ProfileEditor(
    kind: str,
    name: str,
    entry: Optional[dict[str, Any]],
    document_text: str,
) -> Div:
    """JSON editor with a compact action bar, shown in edit mode only.

    The text area takes 40 % of the window height, so a plot below stays
    visible while editing; it can be resized. Without edit mode the page has
    no editor at all, not even a collapsed line.

    Args:
        kind: Profile kind, e.g. ``"battery"``.
        name: Profile name.
        entry: List entry of the profile, None if it is not stored.
        document_text: Text of the editor.
    """
    is_user = entry is not None and entry["source"] == "user"
    overrides_packaged = entry is not None and entry["packaged"]
    if entry is None or is_user:
        save_hint = tr("Save to the user profile '{name}'.", name=name)
    else:
        save_hint = tr(
            "'{name}' is packaged with EOS and read only: saving stores a user profile of the "
            "same name that overrides it.",
            name=name,
        )
    delete_label = tr("Revert to packaged") if overrides_packaged else tr("Delete")

    def action_button(label: str, action: str, **kwargs: Any) -> Any:
        return ConfigButton(
            label,
            hx_swap="innerHTML",
            hx_include=f"#{EDITOR_FORM_ID}",
            **action_attrs(PAGE_PATH, action, js=PAGE_JS, kind=kind),
            **kwargs,
        )

    buttons: list[Any] = [
        action_button(tr("Preview"), "preview"),
        action_button(tr("Save"), "save"),
    ]
    if is_user:
        buttons.append(
            action_button(
                delete_label,
                "delete",
                hx_confirm=(
                    tr("Revert '{name}' to the packaged profile?", name=name)
                    if overrides_packaged
                    else tr(
                        "Delete the {kind_label} profile '{name}'?",
                        kind_label=tr(KIND_NAMES[kind]),
                        name=name,
                    )
                ),
            )
        )
    return Div(
        H4(tr("Edit '{name}'", name=name), cls="text-base"),
        P(
            save_hint,
            " ",
            tr(
                "Preview updates the summary and plots without saving; saved "
                "profiles apply at once, also to running device controllers."
            ),
            cls=HINT_CLS,
        ),
        Form(
            HiddenInput(name="profile_name", value=name),
            TextArea(
                document_text,
                name="document",
                spellcheck="false",
                cls="font-mono text-xs w-full",
                style="height: 40vh; min-height: 12rem; resize: vertical; tab-size: 2;",
            ),
            DivHStacked(
                *buttons,
                Input(
                    name="new_name",
                    placeholder=tr("new profile name"),
                    cls="w-64",
                ),
                action_button(tr("Save as"), "save_as"),
                action_button(tr("Close"), "close"),
                cls="flex flex-wrap items-center gap-2",
            ),
            id=EDITOR_FORM_ID,
            cls="space-y-2",
        ),
        cls="border rounded-md px-3 py-2 space-y-2",
        data_profile_section=SECTION_EDITOR,
    )


def share_issue_url(kind: str, name: str, document: dict[str, Any]) -> tuple[str, bool]:
    """Return the URL of a new GitHub issue that shares a profile.

    The issue uses the profile form of the kind in the EOS repository (see
    ``SHARE_ISSUE_TEMPLATE``); the URL fills in its fields. The profile document is indented for the reviewers, compact
    if that is too long, and left out if the URL would still get longer than
    ``SHARE_URL_MAX_LENGTH``.

    Args:
        kind: Profile kind, e.g. ``"battery"``.
        name: Profile name.
        document: Profile document.

    Returns:
        ``(url, includes_document)``.
    """
    model_key = f"{kind}_model"
    model = str(document.get(model_key) or name)
    params = {
        "template": SHARE_ISSUE_TEMPLATE.format(kind=kind),
        "title": f"[PROFILE]: {model}",
        model_key: model,
        "profile_name": name,
    }
    for text in (
        json.dumps(document, indent=1, ensure_ascii=False),
        json.dumps(document, separators=(",", ":"), ensure_ascii=False),
    ):
        url = f"{SHARE_ISSUE_URL}?{urlencode({**params, 'profile': text})}"
        if len(url) <= SHARE_URL_MAX_LENGTH:
            return url, True
    return f"{SHARE_ISSUE_URL}?{urlencode(params)}", False


def ProfileJson(name: str, document: dict[str, Any], preview: bool, open: bool = False) -> Details:
    """The profile document as highlighted JSON, in a collapsible section.

    Shows the same document as the summary and the plots: the stored profile,
    or the edited text during a preview. The copy button comes with the
    highlight.js setup of AEOZdash, as for the JSON values of the configuration.
    """
    title = (
        tr("Preview of '{name}' as JSON (not saved)", name=name)
        if preview
        else tr("Stored profile '{name}' as JSON", name=name)
    )
    return ProfileSection(title, JsonView(document), open=open, data_profile_section=SECTION_JSON)


def ShareButton(kind: str, name: str, document: dict[str, Any], preview: bool) -> Div:
    """Link that shares the shown profile as a GitHub issue.

    Opens a new issue with the profile form of the kind in the browser, filled
    in with the document; nothing is sent by EOS. The hint is the tooltip of
    the link; if the profile is too large for the URL, it is also shown as
    text, because the user has to paste the profile by hand.

    Returns:
        The link, followed by the visible hint if the profile has to be pasted.
    """
    url, includes_document = share_issue_url(kind, name, document)
    if not includes_document:
        hint = tr(
            "The profile is too large to include automatically. Copy it from the JSON view "
            "and paste it into the GitHub issue."
        )
    elif preview:
        hint = tr("Opens a GitHub issue containing the previewed, unsaved profile.")
    else:
        hint = tr("Opens a GitHub issue containing this profile.")
    link = A(
        tr("Share"),
        href=url,
        target="_blank",
        rel="noopener noreferrer",
        title=hint,
        aria_label=tr("Share on GitHub. {hint}", hint=hint),
        # Same size as the Edit button next to it (ConfigButton).
        cls=f"px-4 py-2 rounded {ButtonT.primary}",
    )
    if includes_document:
        return Div(link, cls="flex items-center")
    return Div(link, P(hint, cls=HINT_CLS), cls="flex flex-wrap items-center gap-2")


def profile_name_error(name: str) -> Optional[str]:
    """Return why a profile name is invalid, None if it is valid.

    Checks the rule of the profile store before a request is sent, so a name
    like 'vendor/model' gets a clear message instead of a path EOS does not route.
    """
    if name in RESERVED_PROFILE_NAMES:
        return tr("The profile name '{name}' is reserved.", name=name)
    if not PROFILE_NAME_PATTERN.fullmatch(name):
        return tr(
            "Invalid profile name '{name}': use letters, digits, '.', '_' and '-', "
            "starting with a letter or digit (at most 100 characters).",
            name=name,
        )
    return None


def _apply_action(
    aeoz: AeozClient, kind: str, data: dict[str, Any]
) -> tuple[Optional[Any], Optional[str], Optional[str]]:
    """Run the requested action against EOS.

    Returns:
        ``(status, selected, document_text)``: the status alert (or None), the
        profile to select (or None for the default) and the editor text to show
        instead of the stored document (kept after a failed save, so edits are
        not lost).
    """
    name = str(data.get("profile_name") or "").strip()
    text = str(data.get("document") or "")
    _, _, document_type = PROFILE_KINDS[kind]
    label = tr(KIND_NAMES[kind])
    # The selected profile stays, the editor shows the stored document
    keep: tuple[Optional[Any], Optional[str], Optional[str]] = (None, name or None, None)

    def preview(data: dict[str, Any]) -> tuple[Optional[Any], Optional[str], Optional[str]]:
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            return Error(tr("The document is not valid JSON: {exc}", exc=exc)), name or None, text
        if not isinstance(document, dict):
            return Error(tr("The document must be a JSON object.")), name or None, text
        try:
            document_type.model_validate(document)
        except ValueError as exc:
            return (
                Error(
                    tr(
                        "Preview of unsaved changes to '{name}', the document is invalid: {exc}",
                        name=name,
                        exc=exc,
                    )
                ),
                name or None,
                text,
            )
        return (
            Info(tr("Preview of unsaved changes to '{name}'. Save to apply them.", name=name)),
            name or None,
            text,
        )

    def save(data: dict[str, Any]) -> tuple[Optional[Any], Optional[str], Optional[str]]:
        save_as = data.get("action") == "save_as"
        target = str(data.get("new_name") or "").strip() if save_as else name
        if not target:
            return Error(tr("Enter a name for the new profile.")), name or None, text
        name_error = profile_name_error(target)
        if name_error:
            return Error(name_error), name or None, text
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            return Error(tr("The document is not valid JSON: {exc}", exc=exc)), name or None, text
        try:
            if save_as and any(entry["name"] == target for entry in aeoz.profiles(kind)):
                return (
                    Error(
                        tr(
                            "A profile '{target}' already exists. Choose another name, or edit that "
                            "profile.",
                            target=target,
                        )
                    ),
                    name or None,
                    text,
                )
            aeoz.save_profile(kind, target, document)
        except AeozClientError as exc:
            return (
                client_error(
                    tr("Can not save {label} profile '{target}'", label=label, target=target), exc
                ),
                name or None,
                text,
            )
        return (
            Success(tr("Saved {label} profile '{target}'.", label=label, target=target)),
            target,
            None,
        )

    def delete(data: dict[str, Any]) -> tuple[Optional[Any], Optional[str], Optional[str]]:
        try:
            restored = aeoz.delete_profile(kind, name)
        except AeozClientError as exc:
            return (
                client_error(
                    tr("Can not delete {label} profile '{name}'", label=label, name=name), exc
                ),
                name or None,
                None,
            )
        if restored:
            return Success(tr("Reverted '{name}' to the packaged profile.", name=name)), name, None
        return Success(tr("Deleted {label} profile '{name}'.", label=label, name=name)), None, None

    result = dispatch(
        data,
        {
            # A new kind shows its default profile
            "kind": lambda data: (None, None, None),
            "select": lambda data: keep,
            # Edit mode, see editor_open()
            "edit": lambda data: keep,
            "close": lambda data: keep,
            "preview": preview,
            "save": save,
            "save_as": save,
            "delete": delete,
        },
    )
    if result is None:
        return keep
    if isinstance(result, tuple):
        return result
    return result, name or None, None


def _document_view(
    view: Callable[..., Any], document: dict[str, Any], *args: Any, **kwargs: Any
) -> Any:
    """Render a part of the page from a document that may be an invalid preview.

    The views report what is missing or wrong in a curve or map. A value of a wrong type is
    reported here, it must not prevent the page with the editor and the edited text.

    Args:
        view: The view of the document.
        document: The profile document.
        *args: Further arguments of the view.
        **kwargs: Further arguments of the view.

    Returns:
        The rendered view, or an error.
    """
    try:
        return view(document, *args, **kwargs)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        logger.debug(f"Can not render {view.__name__}: {exc}")
        return Error(tr("This part of the profile can not be shown, the document is invalid."))


def Profile(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Generate the device profile page.

    Args:
        aeoz: Client of the AEOZ application.
        data: Action of the page: ``kind`` (``battery``, ``inverter``),
            ``action`` (``kind``, ``select``, ``preview``, ``save``, ``save_as``,
            ``delete``), ``profile_name``, ``new_name``, and ``document`` (JSON).

    Returns:
        The page content.
    """
    data = data or {}
    kind = str(data.get("kind") or DEFAULT_KIND)
    if kind not in PROFILE_KINDS:
        kind = DEFAULT_KIND
    label, default_profile, _ = PROFILE_KINDS[kind]
    status, selected, document_text = _apply_action(aeoz, kind, data)

    kind_selection = Div(
        Select(
            *(
                Option(
                    tr("{kind_label} profiles", kind_label=tr(kind_label)),
                    value=key,
                    selected=key == kind,
                )
                for key, (kind_label, _, _) in PROFILE_KINDS.items()
            ),
            name="kind",
            hx_swap="innerHTML",
            hx_trigger="change",
            **action_attrs(PAGE_PATH, "kind", js=PAGE_JS),
            title=tr("Select profile kind"),
            aria_label=tr("Profile kind"),
            cls="w-auto",
        ),
        cls="flex items-center",
    )

    try:
        entries = aeoz.profiles(kind)
    except AeozClientError as exc:
        logger.warning(f"Can not retrieve {kind} profiles from {aeoz.base_url}: {exc}")
        return Div(
            Div(
                kind_selection,
                Div(status, cls="min-w-0 flex-1") if status is not None else None,
                cls="flex flex-wrap items-center gap-2",
            ),
            client_error(
                tr(
                    "Can not retrieve {label} profiles from {server}",
                    label=tr(KIND_NAMES[kind]),
                    server=aeoz.base_url,
                ),
                exc,
            ),
            cls="space-y-3",
        )

    names = [entry["name"] for entry in entries]
    if selected not in names:
        if document_text is None or not selected:
            selected = default_profile if default_profile in names else (names or [None])[0]
    entry = next((e for e in entries if e["name"] == selected), None)

    document: dict[str, Any] = {}
    load_error = None
    if selected is not None and entry is not None:
        try:
            document = aeoz.profile(kind, selected)
        except AeozClientError as exc:
            load_error = client_error(
                tr(
                    "Can not load {label} profile '{selected}'",
                    label=tr(KIND_NAMES[kind]),
                    selected=selected,
                ),
                exc,
            )
    preview = False
    if document_text is None:
        document_text = json.dumps(document, indent=2) if document else ""
    else:
        # Show the preview of the edited text if it is a JSON object.
        try:
            edited = json.loads(document_text)
        except json.JSONDecodeError:
            edited = None
        if isinstance(edited, dict):
            document = edited
            preview = True

    editing = selected is not None and editor_open(data)
    selection = Div(
        Select(
            *(
                Option(_entry_label(e), value=e["name"], selected=e["name"] == selected)
                for e in entries
            ),
            name="profile_name",
            id=PROFILE_SELECT_ID,
            hx_swap="innerHTML",
            hx_trigger="change",
            **action_attrs(PAGE_PATH, "select", js=PAGE_JS, kind=kind),
            cls="w-auto min-w-64",
            title=tr("Select profile"),
            aria_label=tr("{label} profile", label=tr(label)),
        ),
        EditButton(kind, editing) if selected else None,
        ShareButton(kind, selected, document, preview) if selected and document else None,
        cls="flex flex-wrap items-center gap-2",
    )

    # One toolbar: the selections name the profile kind, the status of the last
    # action follows the share button and takes the rest of the row.
    content: list[Any] = [
        Div(
            kind_selection,
            selection,
            Div(status, cls="min-w-0 flex-1") if status is not None else None,
            cls="flex flex-wrap items-center gap-2",
        ),
        load_error,
    ]
    if selected is None:
        content.append(P(tr("No {label} profiles available.", label=tr(KIND_NAMES[kind]))))
    else:
        summary = InverterSummary if kind == "inverter" else ProfileSummary
        content.append(_document_view(summary, document) if document else None)
        if editing:
            content.append(ProfileEditor(kind, selected, entry, document_text))
        if document:
            efficiency_open = section_open(data, SECTION_EFFICIENCY)
            if kind == "inverter":
                plots = [
                    (InverterEfficiencyPlot, efficiency_open),
                    (DeratingPlot, section_open(data, SECTION_DERATING)),
                ]
            else:
                plots = [
                    (LimitMaps, section_open(data, SECTION_LIMITS)),
                    (EfficiencyPlot, efficiency_open),
                ]
            content.extend(_document_view(plot, document, open=open_) for plot, open_ in plots)
            content.append(
                ProfileJson(selected, document, preview, open=section_open(data, SECTION_JSON))
            )
    return Div(*(c for c in content if c is not None), cls="space-y-3")


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the Profile page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/profile")
    def get_aeozdash_profile(request: Request, data: dict) -> Div:
        """Serve the AEOZdash battery profile page.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Optional query data (kind, profile name). Actions are left out.

        Returns:
            Div: The battery profile page component.
        """
        return Profile(services.aeoz, display_parameters(data, "kind", "profile_name"))

    @app.post("/aeozdash/profile")
    def post_aeozdash_profile(request: Request, data: dict) -> Div:
        """Run an action of the battery profile page (select, save, save as, delete).

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): User-submitted data from the battery profile page.

        Returns:
            Div: The battery profile page component.
        """
        return Profile(services.aeoz, data)
