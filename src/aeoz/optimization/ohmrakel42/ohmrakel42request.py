"""The optimization request of OHMRAKEL42: runtime values of a run.

Hardware, tariffs and scheduling stay in the configuration; a request only supplies
observations (state of charge, forecast series, vehicle availability), blocks of heat
sources, reported absences and the devices an event concerns. The parameter preparation
completes it into the optimization parameters.
"""

from datetime import datetime
from typing import Annotated, Optional, Self

from aeoz.core.pydantic import (
    ConfigDict,
    Field,
    PydanticBaseModel,
    model_validator,
)


class Ohmrakel42ForecastsRequest(PydanticBaseModel):
    """External series from local midnight on the optimization grid, in slot Wh and EUR per Wh.

    The grid interval is configured in the optimization settings. Omitted series are read from
    the configured providers, preserving their raw coverage.
    """

    model_config = ConfigDict(extra="forbid")

    pv_forecast_wh: Optional[list[float]] = None
    total_load: Optional[list[float]] = None
    electricity_price_per_wh: Optional[list[float]] = None
    feed_in_tariff_per_wh: Optional[list[float]] = None


class Ohmrakel42BlockedIntervalRequest(PydanticBaseModel):
    """A period in which a heat source must not run (a block by the user or the grid operator).

    A time without timezone is local time of the configured location (``general.timezone``).
    """

    model_config = ConfigDict(extra="forbid")

    start: datetime
    end: datetime


class Ohmrakel42AbsenceRequest(PydanticBaseModel):
    """A reported absence of this run (away from ... until ...).

    Same fields and checks as ``presence.absences`` of the configuration: ``start``/``end`` are
    ISO date-times; a value with an offset is exact, one without is read in the installation's
    time zone. ``end=None`` means "until revoked". ``zone_ids`` limits the entry to some presence
    areas (empty = all areas).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    start: datetime = Field(examples=["2026-12-24T08:00:00+01:00"])
    end: datetime | None = Field(default=None, examples=["2026-12-28T18:00:00+01:00"])
    zone_ids: list[str] = Field(default_factory=list, max_length=16)
    label: str | None = Field(default=None, max_length=80, examples=["Holiday"])

    @model_validator(mode="after")
    def validate_period(self) -> Self:
        """Require a positive period with consistently aware or naive bounds."""
        if self.end is not None:
            if (self.start.tzinfo is None) != (self.end.tzinfo is None):
                raise ValueError("Absence start and end must both carry an offset or both not")
            if self.end <= self.start:
                raise ValueError("Absence end must be after its start")
        return self


class Ohmrakel42Request(PydanticBaseModel):
    """Supply observations while hardware, tariffs and scheduling remain in the configuration.

    An explicit SoC takes precedence over a fresh measurement. Without a usable measurement a
    storage starts at 0 % and a warning says so.
    """

    model_config = ConfigDict(extra="forbid")

    soc: dict[str, Annotated[float, Field(ge=0, le=100)]] = Field(default_factory=dict)
    forecasts: Ohmrakel42ForecastsRequest = Field(default_factory=Ohmrakel42ForecastsRequest)
    vehicle_available: dict[str, list[bool]] = Field(
        default_factory=dict,
        description=(
            "Per vehicle id whether it is plugged in, one value per slot from the run on. "
            "A vehicle without an entry is plugged in all the time."
        ),
    )

    heat_source_blocks: dict[str, list[Ohmrakel42BlockedIntervalRequest]] = Field(
        default_factory=dict,
        description=(
            "Per heat source id the periods in which it must not run. A slot that overlaps "
            "a period is blocked."
        ),
    )
    absences: list[Ohmrakel42AbsenceRequest] = Field(
        default_factory=list,
        description=(
            "Reported absences of this run, added to presence.absences of the configuration "
            "for the presence forecast of the thermal zones."
        ),
    )

    changed_devices: list[str] = Field(
        default_factory=list,
        description=(
            "Ids of devices an event concerns (a vehicle that leaves earlier, a battery that "
            "fails, a block of the heat pump). They are planned first, starting from the plan "
            "of the last run. An unknown id is ignored and logged as an error."
        ),
    )
