"""Control page of AEOZdash: the status of one device controller.

The page shows one device controller at a time, selected from the configured controllers.
Everything comes from the REST API ``/v1/control`` of EOS:

- the state of the controller (running, start failed, stopped), its connection and error,
- the command it executes and its readings, reloaded every 5 s,
- its diagnostic graphs, reloaded every 30 s,
- the last raw events of its diagnostic log (collapsed, fetched while open, every 30 s),
- its settings (collapsed, read only).

The diagnostic graphs and events need the diagnostic log of the controller
(``diagnostic_log_capacity`` > 0); without it the page tells how to switch it on.

The reloaded parts are the contents of their sections: a section the user opened or closed
stays that way. Polling ends when another tab is opened, as the tab replaces the page content.
"""

import json
import math
from typing import Any, Literal, Optional, cast
from urllib.parse import urlencode

import numpy as np
import pandas as pd
from loguru import logger
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)

from aeoz.adapter.controllers.controldiagnostics import (
    DiagnosticGraph,
    DiagnosticVectorSeries,
    DiagnosticView,
)
from aeoz.applications.aeozdash.aeozclient import AeozClient, AeozClientError
from aeoz.applications.aeozdash.components.action import client_error
from aeoz.applications.aeozdash.components.devicediscovery import (
    unvalidated_controller_types,
)
from aeoz.applications.aeozdash.components.html import (
    Button,
    ButtonT,
    Code,
    Div,
    FastHTML,
    Option,
    P,
    Select,
    Span,
    Table,
    Tbody,
    Td,
    Th,
    Thead,
    Tr,
    to_xml,
)
from aeoz.applications.aeozdash.components.plot import (
    ColorBar,
    ColumnDataSource,
    DataRenderer,
    Figure,
    FixedTicker,
    HoverTool,
    ImageGlyph,
    LinearColorMapper,
    Plot,
    Range1d,
    chart_colors,
    column,
    figure,
    finish_figure,
    label_color,
)
from aeoz.applications.aeozdash.components.widgets import (
    Badge,
    ConfigSection,
    DeviceType,
    Error,
    Info,
    JsonView,
    NotValidatedBadge,
)
from aeoz.applications.aeozdash.context import request_url_for
from aeoz.applications.aeozdash.pageservices import PageServices
from aeoz.applications.aeozdash.translation import N_, tr, trn
from aeoz.utils.datetimeutil import to_datetime, to_duration

PAGE_PATH = "/aeozdash/control"
STATUS_PATH = "/aeozdash/control/status"
DIAGNOSTICS_PATH = "/aeozdash/control/diagnostics"
EVENTS_PATH = "/aeozdash/control/events"
TYPES_PATH = "/aeozdash/control/types"

# Media types of device pictures passed on to the browser; never SVG, which may carry scripts.
PICTURE_MEDIA_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})

STATUS_POLL = "every 5s"
DIAGNOSTICS_POLL = "every 30s"
# The events are fetched when their section is opened and polled only while it is open.
EVENTS_TRIGGER = (
    "toggle[this.closest('details').open] from:closest details, "
    "every 30s[this.closest('details').open]"
)

DIAGNOSTICS_MAX_POINTS = 500
EVENTS_LIMIT = 100
EVENT_DATA_MAX_CHARS = 120
PLOT_HEIGHT_PX = 240
LANE_HEIGHT_PX = 36
# A heatmap column covers the time up to the next reading, but not more than this many typical
# reading intervals: a longer pause (AEOZ application stopped, device offline) stays a visible gap.
HEATMAP_MAX_GAP_INTERVALS = 2.0
HEATMAP_SINGLE_COLUMN_MS = 60_000.0  # width of the column of the only reading
DEFAULT_TIMEZONE = "UTC"

HINT_CLS = "text-xs text-muted-foreground"

# Badge of a controller state: (icon, label, tone).
STATE_BADGES: dict[str, tuple[str, str, str]] = {
    "running": ("play", N_("running"), "accent"),
    "start_failed": ("triangle-alert", N_("start failed"), "warn"),
    "stopped": ("square", N_("stopped"), "muted"),
}


def _state_label(state: str) -> str:
    """Label of a controller state in the display language; an unknown state as it is."""
    badge = STATE_BADGES.get(state)
    return tr(badge[1]) if badge else state


# Units of reading keys by suffix; longer suffixes first ("_kwh" before "_wh" before "_w").
READING_UNITS: tuple[tuple[str, str], ...] = (
    ("_kwh", "kWh"),
    ("_wh", "Wh"),
    ("_ms", "ms"),
    ("_percent", "%"),
    ("_degc", "°C"),
    ("_hz", "Hz"),
    ("_w", "W"),
    ("_s", "s"),
    ("_c", "°C"),
    ("_v", "V"),
    ("_a", "A"),
)


def _timezone(aeoz: AeozClient) -> str:
    """Timezone of EOS for the time axes, UTC if it is not available."""
    try:
        timezone = aeoz.config_value("general.timezone")
    except AeozClientError:
        return DEFAULT_TIMEZONE
    return timezone if isinstance(timezone, str) and timezone else DEFAULT_TIMEZONE


def device_picture(aeoz: AeozClient, controller_type: str) -> Optional[tuple[bytes, str]]:
    """Picture of the device of a controller type, as cached by the AEOZ application.

    AEOZdash relays the picture, so the browser needs no access to the AEOZ application.

    Args:
        aeoz: Client of the AEOZ application.
        controller_type: The controller type, e.g. ``"sma:energy-meter"``.

    Returns:
        The picture and its media type, or None if the AEOZ application has no picture of a
        known image type.
    """
    picture = aeoz.controller_type_picture(controller_type)
    if picture is None or picture[1] not in PICTURE_MEDIA_TYPES:
        return None
    return picture


DeviceLink = Literal["doc", "product"]


def device_link_url(aeoz: AeozClient, controller_type: str, link: DeviceLink) -> Optional[str]:
    """Device page in the documentation or vendor product page of a controller type.

    Args:
        aeoz: Client of the AEOZ application.
        controller_type: The controller type, e.g. ``"sma:energy-meter"``.
        link: ``"doc"`` for the device page, ``"product"`` for the vendor product page.

    Returns:
        The URL, or None if the type or the page is not known.
    """
    try:
        types = aeoz.controller_types()
    except AeozClientError as exc:
        logger.debug(f"Pages of '{controller_type}' not available: {exc}")
        return None
    for view in types:
        if view.get("controller_type") == controller_type:
            url = view.get(f"{link}_url")
            if isinstance(url, str) and url.startswith(("https://", "http://")):
                return url
    return None


def _partial_url(path: str, device_id: str) -> str:
    return f"{request_url_for(path)}?{urlencode({'device_id': device_id})}"


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def reading_unit(key: str) -> str:
    """Unit of a reading from its key suffix, "" if the key carries none."""
    name = key.rsplit(":", 1)[-1].lower()
    for suffix, unit in READING_UNITS:
        if name.endswith(suffix):
            return unit
    return ""


def format_value(value: Any, unit: str = "") -> str:
    """Display text of a reading or command value."""
    if value is None:
        return "–"
    if isinstance(value, bool):
        text = tr("yes") if value else tr("no")
    elif isinstance(value, float):
        text = f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) < 1e6 else f"{value:.4g}"
    elif isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False)
    else:
        text = str(value)
    return f"{text} {unit}" if unit else text


def format_time(value: Optional[str], timezone: str) -> str:
    """Local time of an ISO date time, "–" if there is none."""
    if not value:
        return "–"
    try:
        return to_datetime(value, in_timezone=timezone).format("YYYY-MM-DD HH:mm:ss")
    except Exception:
        return str(value)


def format_age(value: Optional[str]) -> Optional[str]:
    """Age of an ISO date time, e.g. "3 s ago", None if there is none."""
    if not value:
        return None
    try:
        seconds = max(0.0, (to_datetime() - to_datetime(value)).total_seconds())
    except Exception:
        return None
    if seconds < 120:
        return tr("{age} s ago", age=format(seconds, ".0f"))
    if seconds < 7200:
        return tr("{age} min ago", age=format(seconds / 60, ".0f"))
    return tr("{age} h ago", age=format(seconds / 3600, ".1f"))


def format_event_data(data: dict[str, Any]) -> str:
    """Compact ``key=value`` text of event data, shortened to EVENT_DATA_MAX_CHARS."""
    text = ", ".join(f"{key}={format_value(value)}" for key, value in data.items())
    if len(text) > EVENT_DATA_MAX_CHARS:
        text = text[: EVENT_DATA_MAX_CHARS - 1] + "…"
    return text


def _item(label: str, value: Any) -> Div:
    """One compact label/value cell."""
    return Div(
        P(label, cls="text-xs text-muted-foreground leading-tight"),
        P(str(value), cls="text-sm font-medium leading-tight break-words"),
        cls="min-w-0 px-3 py-2 border -mt-px -ml-px",
    )


def _grid(items: list[tuple[str, Any]]) -> Div:
    """Wrapping grid of label/value cells with collapsed borders."""
    return Div(
        *(_item(label, value) for label, value in items),
        cls="grid grid-cols-[repeat(auto-fit,minmax(11rem,1fr))] pt-px pl-px",
    )


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------
def StatusContent(status: dict[str, Any], timezone: str = DEFAULT_TIMEZONE) -> Div:
    """State, error, active command and readings of a controller."""
    state = str(status.get("state", "stopped"))
    icon, label, tone = STATE_BADGES.get(state, STATE_BADGES["stopped"])
    badges = [Badge(icon, tr(label), tone)]
    if state == "running":
        badges.append(
            Badge("link", tr("connected"), "accent")
            if status.get("connected")
            else Badge("unlink", tr("disconnected"), "warn")
        )
    badges.append(Badge("cpu", str(status.get("controller_type", "")), "muted"))
    # SMA STP-SE: grid connection point meter in the inverter (see its device page)
    inverter_meter = (status.get("data") or {}).get("inverter_grid_meter")
    if inverter_meter == "present":
        badges.append(Badge("gauge", tr("inverter meter"), "muted"))
    elif inverter_meter == "absent":
        badges.append(Badge("gauge", tr("no inverter meter: grid power controller"), "accent"))
    age = format_age(status.get("status_time"))
    header = Div(
        *badges,
        Span(tr("updated {age}", age=age), cls=HINT_CLS) if age else None,
        cls="flex flex-wrap items-center gap-2",
    )

    parts: list[Any] = [header]
    if status.get("settings_pending"):
        parts.append(
            Info(
                tr(
                    "The configured settings differ from the ones this controller runs with. "
                    "While the Control adapter is enabled, they are applied when the controller "
                    "restarts: right after a setting is changed, otherwise at the next energy "
                    "management run."
                )
            )
        )
    if status.get("error"):
        title = tr("Start failed") if state == "start_failed" else tr("Error")
        parts.append(Error(f"{title}: {status['error']}"))

    command = status.get("active_command")
    if command:
        items: list[tuple[str, Any]] = [(tr("Command"), command.get("label") or "–")]
        items.extend(
            (key.replace("_", " ").capitalize(), format_value(value, reading_unit(key)))
            for key, value in (command.get("payload") or {}).items()
        )
        items.append((tr("Since"), format_time(command.get("date_time"), timezone)))
        items.append((tr("Until"), format_time(command.get("valid_until"), timezone)))
        parts.append(_grid(items))
    elif state == "running":
        parts.append(Info(tr("No command: the device is in its safe state.")))

    data: dict[str, Any] = status.get("data") or {}
    if data:
        parts.append(
            Div(
                Table(
                    Thead(Tr(Th(tr("Reading")), Th(tr("Value")))),
                    Tbody(
                        *(
                            Tr(Td(Code(key)), Td(format_value(value, reading_unit(key))))
                            for key, value in sorted(data.items())
                        )
                    ),
                    cls="text-sm",
                ),
                cls="overflow-x-auto",
            )
        )
    elif state == "running":
        parts.append(P(tr("No readings yet."), cls=HINT_CLS))
    return Div(*parts, cls="space-y-3")


def StatusPartial(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Status content of one controller (polling target)."""
    device_id = str((data or {}).get("device_id", ""))
    try:
        status = aeoz.controller_status(device_id)
    except AeozClientError as exc:
        return client_error(
            tr(
                "Can not retrieve the status of controller '{device_id}'",
                device_id=device_id,
            ),
            exc,
        )
    return StatusContent(status, _timezone(aeoz))


# ---------------------------------------------------------------------------
# Diagnostic graphs
# ---------------------------------------------------------------------------
def _local_index(series: pd.Series, timezone: str) -> pd.Series:
    """Series with a naive index in local time (Bokeh shows datetimes as given)."""
    index = pd.to_datetime(series.index, utc=True).tz_convert(timezone).tz_localize(None)
    return pd.Series(series.to_numpy(), index=index, name=series.name)


def _series_label(key: str) -> str:
    """Legend label of a series key ``"<event>.<field>"``: the field."""
    return key.split(".", 1)[-1]


def _series_labels(keys: list[str]) -> dict[str, str]:
    """Legend labels of the series of one graph: the field, the whole key if fields repeat.

    E.g. the same field of two towers (``bms1_info.cell_voltages_mv``,
    ``bms2_info.cell_voltages_mv``) in one graph keeps the event to tell them apart.
    """
    fields = [_series_label(key) for key in keys]
    return {key: field if fields.count(field) == 1 else key for key, field in zip(keys, fields)}


def _local_ms(index: pd.DatetimeIndex, timezone: str) -> np.ndarray:
    """Milliseconds of a timezone aware index in naive local time (the Bokeh datetime axis)."""
    local = index.tz_convert(timezone).tz_localize(None)
    return np.asarray((local - pd.Timestamp(0)) / pd.Timedelta(milliseconds=1), dtype=float)


def _finish_plot(plot: Figure, legend: bool = False) -> Figure:
    """Finish a graph: legend top left (a click hides a line), toolbar on hover."""
    return finish_figure(plot, "top_left" if legend else None)


def _index_label(graph: DiagnosticGraph) -> str:
    """Label of the element number axis of a vector graph."""
    return graph.index_label or tr("Number")


def NumericGraph(view: DiagnosticView, graph: Any, timezone: str, x_range: Range1d) -> Figure:
    """Line plot of the numeric series of one graph, on the shared time axis ``x_range``."""
    plot = figure(
        title=_graph_label(graph),
        x_range=x_range,
        x_axis_type="datetime",
        x_axis_label=tr("Time [{timezone}]", timezone=timezone),
        y_axis_label=graph.unit or None,
        sizing_mode="stretch_width",
        height=PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    renderers: list[DataRenderer] = []
    labels = _series_labels([key for key in graph.series if key in view.series])
    for index, key in enumerate(graph.series):
        if key not in view.series:
            continue
        series = _local_index(view.get_series(key), timezone)
        source = ColumnDataSource(
            {
                "date_time": series.index,
                "value": series.to_numpy(dtype=float),
                "label": [labels[key]] * len(series),
            }
        )
        color = chart_colors().series_color(index)
        renderers.append(
            plot.line(
                "date_time",
                "value",
                source=source,
                color=color,
                line_width=2,
                legend_label=labels[key],
            )
        )
    plot.add_tools(
        HoverTool(
            renderers=renderers,
            tooltips=[
                ("", "@label"),
                (tr("time"), "@date_time{%H:%M:%S}"),
                (tr("value"), "@value"),
            ],
            formatters={"@date_time": "datetime"},
        )
    )
    return _finish_plot(plot, legend=bool(renderers))


def StateGraph(view: DiagnosticView, graph: Any, timezone: str, x_range: Range1d) -> Figure:
    """Lanes of the state series of one graph, on the shared time axis ``x_range``.

    A value holds until the next change; the last one until the end of ``x_range`` (now).
    """
    keys = [key for key in graph.series if key in view.series]
    labels = _series_labels(keys)
    plot = figure(
        title=graph.title,
        x_range=x_range,
        x_axis_type="datetime",
        x_axis_label=tr("Time [{timezone}]", timezone=timezone),
        sizing_mode="stretch_width",
        height=max(PLOT_HEIGHT_PX // 2, LANE_HEIGHT_PX * (len(keys) + 2)),
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    end = x_range.end
    colors: dict[str, str] = {}
    lanes: dict[str, Any] = {
        name: [] for name in ("lane", "left", "right", "value", "color", "text_color", "label")
    }
    for lane, key in enumerate(keys):
        series = _local_index(view.get_series(key), timezone)
        times = list(series.index)
        for position, (start, value) in enumerate(zip(times, series.to_numpy())):
            text = format_value(value.item() if hasattr(value, "item") else value)
            stop = times[position + 1] if position + 1 < len(times) else max(end, start)
            color = colors.setdefault(text, chart_colors().series_color(len(colors)))
            lanes["lane"].append(lane)
            lanes["left"].append(start)
            lanes["right"].append(stop)
            lanes["value"].append(text)
            lanes["color"].append(color)
            lanes["text_color"].append(label_color(color))
            lanes["label"].append(labels[key])
    source = ColumnDataSource(lanes)
    renderer = plot.hbar(
        y="lane", left="left", right="right", height=0.7, color="color", source=source
    )
    plot.text(
        x="left",
        y="lane",
        text="value",
        source=source,
        text_baseline="middle",
        text_font_size="10px",
        x_offset=3,
        text_color="text_color",
    )
    plot.y_range = Range1d(start=-0.6, end=max(len(keys), 1) - 0.4)
    plot.yaxis.ticker = FixedTicker(ticks=list(range(len(keys))))
    plot.yaxis.major_label_overrides = {lane: labels[key] for lane, key in enumerate(keys)}
    plot.add_tools(
        HoverTool(
            renderers=[renderer],
            tooltips=[("", "@label"), (tr("value"), "@value"), (tr("since"), "@left{%H:%M:%S}")],
            formatters={"@left": "datetime"},
        )
    )
    return _finish_plot(plot)


def _graph_label(graph: DiagnosticGraph) -> str:
    return f"{graph.title} [{graph.unit}]" if graph.unit else graph.title


def ProfileGraph(view: DiagnosticView, graph: DiagnosticGraph, timezone: str) -> Figure:
    """The latest values of vector series over the element number, one line per series."""
    index_label = _index_label(graph)
    plot = figure(
        title=_graph_label(graph),
        x_axis_label=index_label,
        y_axis_label=graph.unit or None,
        sizing_mode="stretch_width",
        height=PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    keys = [key for key in graph.series if key in view.vectors]
    labels = _series_labels(keys)
    renderers: list[DataRenderer] = []
    for position, key in enumerate(keys):
        vector = view.vectors[key]
        values = vector.latest()
        if not values:
            continue
        read_at = format_time(vector.date_time[-1].isoformat(), timezone)
        source = ColumnDataSource(
            {
                "number": list(range(1, len(values) + 1)),
                "value": [math.nan if value is None else value for value in values],
                "label": [labels[key]] * len(values),
                "read_at": [read_at] * len(values),
            }
        )
        color = chart_colors().series_color(position)
        renderers.append(
            plot.line("number", "value", source=source, color=color, legend_label=labels[key])
        )
        plot.scatter("number", "value", source=source, color=color, size=4)
    plot.add_tools(
        HoverTool(
            renderers=renderers,
            tooltips=[
                ("", "@label"),
                (index_label.lower(), "@number"),
                (tr("value"), "@value"),
                (tr("read"), "@read_at"),
            ],
        )
    )
    return _finish_plot(plot, legend=bool(renderers))


def _heatmap_columns(
    vector: DiagnosticVectorSeries, timezone: str
) -> tuple[list[np.ndarray], np.ndarray, np.ndarray]:
    """One image column per reading: the values, the local start time and the width (ms).

    A column reaches to the next reading, at most ``HEATMAP_MAX_GAP_INTERVALS`` typical
    (median) reading intervals.
    """
    frame = vector.to_dataframe()
    starts = _local_ms(pd.DatetimeIndex(frame.index), timezone)
    if len(starts) > 1:
        steps = np.diff(starts)
        widths = np.minimum(
            np.append(steps, np.median(steps)), HEATMAP_MAX_GAP_INTERVALS * np.median(steps)
        )
    else:
        widths = np.full(len(starts), HEATMAP_SINGLE_COLUMN_MS)
    images = [row.reshape(-1, 1) for row in frame.to_numpy(dtype=float)]
    return images, starts, widths


def HeatmapGraph(
    view: DiagnosticView, graph: DiagnosticGraph, timezone: str, x_range: Range1d
) -> Optional[Figure]:
    """A vector series over time on the shared time axis, colour for the value.

    Shows the first series of the graph that has points, None if none has.
    """
    key = next((k for k in graph.series if k in view.vectors and view.vectors[k].values), None)
    if key is None:
        return None
    images, starts, widths = _heatmap_columns(view.vectors[key], timezone)
    count = max(len(image) for image in images)
    values = np.concatenate([image.ravel() for image in images])
    low = float(np.nanmin(values)) if np.isfinite(values).any() else 0.0
    high = float(np.nanmax(values)) if np.isfinite(values).any() else 1.0
    if high <= low:  # one value only: give the colour scale some width
        low, high = low - 0.5, high + 0.5
    colors = chart_colors()
    mapper = LinearColorMapper(
        palette=colors.sequential, low=low, high=high, nan_color=colors.missing
    )
    index_label = _index_label(graph)
    plot = figure(
        title=_graph_label(graph),
        x_range=x_range,
        y_range=Range1d(start=0.5, end=count + 0.5),
        x_axis_type="datetime",
        x_axis_label=tr("Time [{timezone}]", timezone=timezone),
        y_axis_label=index_label,
        sizing_mode="stretch_width",
        height=PLOT_HEIGHT_PX,
        tools="pan,wheel_zoom,box_zoom,reset,save",
    )
    source = ColumnDataSource(
        {
            "image": images,
            "x": starts,
            "dw": widths,
            "y": [0.5] * len(images),
            "dh": [float(len(image)) for image in images],
        }
    )
    renderer = plot.add_glyph(
        source, ImageGlyph(image="image", x="x", y="y", dw="dw", dh="dh", color_mapper=mapper)
    )
    plot.add_layout(ColorBar(color_mapper=mapper, title=graph.unit or None), "right")
    plot.add_tools(
        HoverTool(
            renderers=[renderer],
            tooltips=[
                (tr("time"), "$x{%F %H:%M:%S}"),
                (index_label.lower(), "$y{0}"),
                (tr("value"), "@image"),
            ],
            formatters={"$x": "datetime"},
        )
    )
    return _finish_plot(plot)


def _time_range(view: DiagnosticView, keys: list[str], timezone: str) -> Range1d:
    """Shared time axis of the graphs: from the first sample of ``keys`` up to now (local)."""
    # Converted to pandas at the boundary: the graphs use a pandas time index.
    now = pd.Timestamp(to_datetime(in_timezone="UTC"))
    end = _local_index(pd.Series([0], index=[now]), timezone).index[0]
    starts = [
        _local_index(series, timezone).index.min()
        for series in (view.get_series(key) for key in keys if key in view.series)
        if len(series)
    ] + [
        _local_index(pd.Series([0], index=[pd.Timestamp(vector.date_time[0])]), timezone).index[0]
        for vector in (view.vectors[key] for key in keys if key in view.vectors)
        if vector.date_time
    ]
    start = min(starts) if starts else end
    if start >= end:
        start = end - pd.Timedelta(to_duration("1 minute"))
    return Range1d(start=start, end=end)


def DiagnosticsContent(view: DiagnosticView, timezone: str = DEFAULT_TIMEZONE) -> Div:
    """Diagnostic graphs of a controller."""
    graphs = [graph for graph in view.graphs if any(view.has_series(k) for k in graph.series)]
    if not graphs:
        return Div(P(tr("No diagnostic data collected yet."), cls=HINT_CLS))
    # One time axis for all graphs over time: lanes, lines and heatmaps line up, pan and zoom
    # move all of them. Profiles are over the element number.
    keys = [
        key
        for graph in graphs
        if graph.kind != "profile"
        for key in graph.series
        if view.has_series(key)
    ]
    x_range = _time_range(view, keys, timezone)
    plots: list[Figure] = []
    for graph in graphs:
        if graph.kind == "state":
            plots.append(StateGraph(view, graph, timezone, x_range))
        elif graph.kind == "profile":
            plots.append(ProfileGraph(view, graph, timezone))
        elif graph.kind == "heatmap":
            heatmap = HeatmapGraph(view, graph, timezone, x_range)
            if heatmap is not None:
                plots.append(heatmap)
        else:
            plots.append(NumericGraph(view, graph, timezone, x_range))
    layout = column(
        *plots,
        sizing_mode="stretch_width",
        height=sum(plot.height or 0 for plot in plots),
    )
    return Div(Plot(layout))


def DiagnosticsPartial(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Diagnostic graphs of one controller (polling target)."""
    device_id = str((data or {}).get("device_id", ""))
    try:
        view = aeoz.controller_diagnostics(device_id, max_points=DIAGNOSTICS_MAX_POINTS)
    except AeozClientError as exc:
        return client_error(
            tr(
                "Can not retrieve the diagnostics of controller '{device_id}'",
                device_id=device_id,
            ),
            exc,
        )
    return DiagnosticsContent(view, _timezone(aeoz))


# ---------------------------------------------------------------------------
# Diagnostic events
# ---------------------------------------------------------------------------
def EventsContent(events: list[dict[str, Any]], timezone: str = DEFAULT_TIMEZONE) -> Div:
    """Table of the raw diagnostic events, newest first."""
    if not events:
        return Div(P(tr("No diagnostic events recorded yet."), cls=HINT_CLS))
    rows = []
    for event in events:
        event_data = event.get("data") or {}
        rows.append(
            Tr(
                Td(format_time(event.get("date_time"), timezone), cls="whitespace-nowrap"),
                Td(str(event.get("seq", ""))),
                Td(Code(str(event.get("event", "")))),
                Td(
                    format_event_data(event_data),
                    title=json.dumps(event_data, ensure_ascii=False, indent=1),
                    cls="font-mono break-all",
                ),
            )
        )
    return Div(
        P(
            trn(
                "Last event, newest first. Hover for the full data.",
                "Last {n} events, newest first. Hover for the full data.",
                len(events),
            ),
            cls=HINT_CLS,
        ),
        Div(
            Table(
                Thead(Tr(Th(tr("Time")), Th(tr("Seq")), Th(tr("Event")), Th(tr("Data")))),
                Tbody(*rows),
                cls="text-xs",
            ),
            cls="overflow-x-auto max-h-[60vh] overflow-y-auto",
        ),
        cls="space-y-2",
    )


def EventsPartial(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Raw diagnostic events of one controller (polling target)."""
    device_id = str((data or {}).get("device_id", ""))
    try:
        events = aeoz.controller_events(device_id, limit=EVENTS_LIMIT)
    except AeozClientError as exc:
        return client_error(
            tr(
                "Can not retrieve the events of controller '{device_id}'",
                device_id=device_id,
            ),
            exc,
        )
    return EventsContent(events, _timezone(aeoz))


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
CONTROLLERS_CONFIG_NAME = "adapter.control.controllers"


def config_url(device_id: str) -> str:
    """URL of the Config page with the settings of one controller expanded.

    Args:
        device_id: Device id of the controller.

    Returns:
        The Config page URL, filtered to the controllers, with the card of the controller open.
    """
    query = urlencode(
        {"search": CONTROLLERS_CONFIG_NAME, "open": f"{CONTROLLERS_CONFIG_NAME}.{device_id}"}
    )
    return f"{request_url_for('/aeozdash/configuration')}?{query}"


def ConfigLink(device_id: str) -> Button:
    """Link that opens the settings of a controller in the Config tab.

    Args:
        device_id: Device id of the controller.

    Returns:
        A link-styled button that loads the Config page into the page content.
    """
    return Button(
        tr("Open in Config tab"),
        type="button",
        hx_get=config_url(device_id),
        hx_target="#page-content",
        hx_swap="innerHTML",
        cls=ButtonT.link,
    )


def _diagnostics_off(device_id: str) -> Div:
    return Info(
        tr(
            "Diagnostics are off. Set 'diagnostic_log_capacity' (e.g. 1000) of "
            "'adapter/control/controllers/{device_id}' in the Config tab to collect them.",
            device_id=device_id,
        )
        + " ",
        ConfigLink(device_id),
    )


def Control(aeoz: AeozClient, data: Optional[dict] = None) -> Div:
    """Generate the control page: the status of the selected device controller.

    Args:
        aeoz: Client of the AEOZ application.
        data: ``device_id`` of the selected controller.

    Returns:
        The page content.
    """
    data = data or {}
    try:
        controllers = aeoz.controllers()
    except AeozClientError as exc:
        logger.warning(f"Can not retrieve the device controllers from {aeoz.base_url}: {exc}")
        return Div(
            client_error(
                tr("Can not retrieve the device controllers from {url}", url=aeoz.base_url), exc
            ),
            cls="space-y-3",
        )
    if not controllers:
        return Div(
            Info(
                tr(
                    "No device controller is configured. Add one in the Config tab under "
                    "'adapter/control/controllers'."
                )
            ),
            cls="space-y-3",
        )

    ids = [str(controller["device_id"]) for controller in controllers]
    requested = str(data.get("device_id") or "")
    notice = None
    if requested and requested not in ids:
        notice = Info(tr("Controller '{device_id}' is no longer configured.", device_id=requested))
    device_id = requested if requested in ids else ids[0]
    timezone = _timezone(aeoz)

    selector = Select(
        *(
            Option(
                f"{controller['device_id']} — {_state_label(str(controller.get('state', '')))}",
                value=controller["device_id"],
                selected=controller["device_id"] == device_id,
            )
            for controller in controllers
        ),
        name="device_id",
        hx_post=request_url_for(PAGE_PATH),
        hx_target="#page-content",
        hx_swap="innerHTML",
        hx_trigger="change",
        title=tr("Select device controller"),
        aria_label=tr("Device controller"),
        cls="w-auto",
    )

    try:
        status = aeoz.controller_status(device_id)
        status_content: Any = StatusContent(status, timezone)
    except AeozClientError as exc:
        status = {}
        status_content = client_error(
            tr(
                "Can not retrieve the status of controller '{device_id}'",
                device_id=device_id,
            ),
            exc,
        )
    diagnostics_enabled = bool(
        next(c for c in controllers if c["device_id"] == device_id).get("diagnostics_enabled")
    )

    status_card = Div(
        status_content,
        id="control-status",
        hx_get=_partial_url(STATUS_PATH, device_id),
        hx_trigger=STATUS_POLL,
        hx_swap="innerHTML",
        cls="border rounded-md px-3 py-3",
    )

    if diagnostics_enabled:
        diagnostics_body: Any = Div(
            DiagnosticsPartial(aeoz, {"device_id": device_id}),
            id="control-diagnostics",
            hx_get=_partial_url(DIAGNOSTICS_PATH, device_id),
            hx_trigger=DIAGNOSTICS_POLL,
            hx_swap="innerHTML",
        )
        events_body: Any = Div(
            P(tr("Loading…"), cls=HINT_CLS),
            id="control-events",
            hx_get=_partial_url(EVENTS_PATH, device_id),
            hx_trigger=EVENTS_TRIGGER,
            hx_swap="innerHTML",
        )
    else:
        diagnostics_body = _diagnostics_off(device_id)
        events_body = _diagnostics_off(device_id)

    settings = status.get("settings") or {}
    controller_type = str(status.get("controller_type") or "")
    device = (
        Div(DeviceType(TYPES_PATH, controller_type), cls="ml-auto") if controller_type else None
    )
    return Div(
        Div(selector, notice, device, cls="flex flex-wrap items-center gap-2"),
        status_card,
        ConfigSection(tr("Diagnostic graphs"), diagnostics_body, open=True, compact=True),
        ConfigSection(tr("Diagnostic events"), events_body, open=False, compact=True),
        ConfigSection(
            tr("Settings"),
            JsonView(settings),
            P(
                tr(
                    "Change them in the Config tab under "
                    "'adapter/control/controllers/{device_id}'.",
                    device_id=device_id,
                )
                + " ",
                ConfigLink(device_id),
                cls=HINT_CLS,
            ),
            open=False,
            compact=True,
        ),
        cls="space-y-3",
    )


def register_routes(app: FastHTML, services: PageServices) -> None:
    """Add the routes of the Control page to the AEOZdash application.

    Args:
        app: The AEOZdash application.
        services: What the routes of all pages share.
    """

    @app.get("/aeozdash/control")
    def get_aeozdash_control(request: Request, data: dict) -> Div:
        """Serve the AEOZdash Control page.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Optional query data (selected ``device_id``).

        Returns:
            Div: The Control page component.
        """
        return Control(services.aeoz, data)

    @app.post("/aeozdash/control")
    def post_aeozdash_control(request: Request, data: dict) -> Div:
        """Serve the AEOZdash Control page for the selected device controller.

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): User-submitted data (selected ``device_id``).

        Returns:
            Div: The Control page component.
        """
        return Control(services.aeoz, data)

    @app.get("/aeozdash/control/status")
    def get_aeozdash_control_status(request: Request, data: dict) -> Div:
        """Serve the status of one device controller (polled by the Control page).

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Query data with the ``device_id``.

        Returns:
            Div: The status content.
        """
        return StatusPartial(services.aeoz, data)

    @app.get("/aeozdash/control/diagnostics")
    def get_aeozdash_control_diagnostics(request: Request, data: dict) -> Div:
        """Serve the diagnostic graphs of one device controller (polled by the Control page).

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Query data with the ``device_id``.

        Returns:
            Div: The diagnostic graphs.
        """
        return DiagnosticsPartial(services.aeoz, data)

    @app.get("/aeozdash/control/events")
    def get_aeozdash_control_events(request: Request, data: dict) -> Div:
        """Serve the raw diagnostic events of one device controller (polled by the Control page).

        Args:
            request (Request): The incoming FastHTML request.
            data (dict): Query data with the ``device_id``.

        Returns:
            Div: The events table.
        """
        return EventsPartial(services.aeoz, data)

    @app.get("/aeozdash/control/types/{controller_type}/image")
    def get_aeozdash_control_type_image(request: Request, controller_type: str) -> Response:
        """Serve the device picture of a controller type, relayed from the AEOZ application.

        Args:
            request (Request): The incoming FastHTML request.
            controller_type (str): The controller type, e.g. ``sma:energy-meter``.

        Returns:
            Response: The picture, or 404 if the AEOZ application has none.
        """
        picture = device_picture(services.aeoz, controller_type)
        if picture is None:
            return JSONResponse({"error": "Device picture not available"}, status_code=404)
        content, media_type = picture
        return Response(content, media_type=media_type, headers={"Cache-Control": "max-age=86400"})

    @app.get("/aeozdash/control/types/{controller_type}/{link}")
    def get_aeozdash_control_type_link(
        request: Request, controller_type: str, link: str
    ) -> Response:
        """Redirect to the device page (``doc``) or the vendor product page (``product``).

        ``validation`` answers the "not validated" badge of a type not validated on a real
        device, else an empty element.

        Args:
            request (Request): The incoming FastHTML request.
            controller_type (str): The controller type, e.g. ``sma:energy-meter``.
            link (str): ``doc``, ``product`` or ``validation``.

        Returns:
            Response: A redirect to the page, the badge, or 404 if the page is not known.
        """
        if link == "validation":
            if controller_type in unvalidated_controller_types(services.aeoz):
                return HTMLResponse(to_xml(NotValidatedBadge(controller_type)))
            return HTMLResponse("<span></span>")
        if link not in ("doc", "product"):
            return JSONResponse({"error": "Not found"}, status_code=404)
        url = device_link_url(services.aeoz, controller_type, cast(DeviceLink, link))
        if url is None:
            return JSONResponse({"error": "Page not available"}, status_code=404)
        return RedirectResponse(url, status_code=307)
