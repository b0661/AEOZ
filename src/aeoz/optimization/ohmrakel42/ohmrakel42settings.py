"""Settings of the OHMRAKEL42 optimizer (``optimization.ohmrakel42``).

Kept in a module of its own, free of the compiled optimizer code, so that reading the
configuration does not import the numerical packages.
"""

import math
from enum import StrEnum
from typing import Literal, Optional, Union

from aeoz.config.configabc import (
    ConfigScope,
    SettingsBaseModel,
)
from aeoz.core.pydantic import Field, computed_field, field_validator

# Prices of the objective, with their default (see ``Ohmrakel42Settings.penalties``).
DEFAULT_PENALTIES: dict[str, float | int | str] = {
    "ev_soc_miss": 10,
    "ac_charge_break_even": 1.0,
    "battery_full_charge_miss": 10,
    "battery_reserve_miss": 10,
}


class SearchEffort(StrEnum):
    """How much work the search puts into one planning.

    - LOW: coarse state grid and few passes; fastest.
    - NORMAL: the measured default.
    - HIGH: finer state grid and more passes; slower, rarely better by more than a percent.
    """

    LOW = "LOW"
    NORMAL = "NORMAL"
    HIGH = "HIGH"


class Ohmrakel42SearchSettings(SettingsBaseModel):
    """Effort limits of the device by device search."""

    time_budget_seconds: Optional[float] = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "Time after which the optimizer stops starting new search moves [s]. A move in "
                "progress finishes, and the planner may still try a bounded heat fallback for "
                "sources with no heat scheduled. The result is never worse than the start plan. "
                "None means no time limit."
            ),
            "examples": [None, 30.0],
        },
    )
    effort: SearchEffort = Field(
        default=SearchEffort.NORMAL,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                f"Search effort [{' | '.join(level.value for level in SearchEffort)}]. "
                "Sets the resolution of the state grid and the number of passes over the devices."
            ),
            "examples": ["NORMAL", "LOW"],
        },
    )


class TerminalValueMode(StrEnum):
    """How the energy left in the battery at the end of the horizon is valued.

    Modes
    -----
    - AUTO:
        Solve the deterministic forecast tail and apply a conservative
        continuation proxy at its end. Tail values may decrease with SOC when
        empty capacity is valuable. With a zero tail, use the proxy directly.

    - FIXED:
        Credit every stored kWh with the configured
        ``terminal_value_euro_per_kwh``. A value of 0 makes the optimizer
        empty the battery towards the end of the horizon.
    """

    AUTO = "AUTO"
    FIXED = "FIXED"


class Ohmrakel42Settings(SettingsBaseModel):
    """OHMRAKEL42 Optimization Algorithm Configuration."""

    interval_sec: Literal[900, 3600] = Field(
        default=3600,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": "The optimization interval [sec]. Defaults to 3600 seconds (1 hour)",
            "examples": [60 * 60, 15 * 60],
        },
    )

    horizon_hours: int = Field(
        default=24,
        ge=0,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "The control horizon: the time window the plan issues commands for [h]. "
                "Defaults to 24 hours."
            ),
            "examples": [24],
        },
    )

    measurement_max_age_seconds: int = Field(
        default=900,
        gt=0,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "Maximum age of SoC measurements used for configuration-based optimization [s]. "
                "Set it to more than twice ems.interval, so that the last SoC still counts if a "
                "single run cannot read a new one. "
                "Without an explicit SoC or usable measurement, the initial SoC defaults to 0%."
            ),
            "examples": [900],
        },
    )

    tail_horizon_hours: int = Field(
        default=48,
        ge=0,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "Forecast lookahead after the control horizon [h]. No tail commands are issued. "
                "Set 0 to disable."
            ),
            "examples": [48, 0],
        },
    )

    terminal_value_mode: TerminalValueMode = Field(
        default=TerminalValueMode.AUTO,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "How to value the energy left in the battery at the end of the "
                "control horizon. AUTO solves the forecast tail with an AUTO "
                "continuation proxy at its end (or only the proxy if tail is zero); FIXED "
                "uses 'terminal_value_euro_per_kwh'. Defaults to AUTO."
            ),
            "examples": ["AUTO", "FIXED"],
        },
    )

    terminal_value_euro_per_kwh: float = Field(
        default=0.0,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "Value assigned to usable battery energy remaining at the end of the "
                "optimization horizon [EUR/kWh]. This terminal value is independent "
                "of the battery LCOS. Only used with terminal_value_mode = FIXED. "
                "Defaults to 0 EUR/kWh."
            ),
            "examples": [0.0, 0.20],
        },
    )

    terminal_value_window_hours: int = Field(
        default=24,
        ge=1,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": (
                "Length of the trailing window at the effective tail end the AUTO continuation "
                "curve is derived from [h]. One day covers a full load and PV "
                "cycle. Defaults to 24 hours."
            ),
            "examples": [24],
        },
    )

    penalties: dict[str, Union[float, int, str]] = Field(
        default_factory=lambda: dict(DEFAULT_PENALTIES),
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": "Penalty parameters of the objective.",
            "examples": [{"ev_soc_miss": 10}],
        },
    )

    @field_validator("penalties", mode="after")
    @classmethod
    def validate_penalties(
        cls, value: dict[str, Union[float, int, str]]
    ) -> dict[str, Union[float, int, str]]:
        """Require finite prices of at least 0; a negative one would reward missing the target.

        A number given as text is converted. A name the optimizer does not know, for example one
        of an earlier version, is kept without effect; the preparation of a run reports it.

        Args:
            value: The penalty prices by name.

        Returns:
            The prices, with numbers given as text converted.

        Raises:
            ValueError: A known price is not a finite number of at least 0.
        """
        prices: dict[str, Union[float, int, str]] = {}
        for name, price in value.items():
            if name not in DEFAULT_PENALTIES:
                prices[name] = price
                continue
            try:
                number = float(price)
            except (ValueError, OverflowError) as exc:
                raise ValueError(
                    f"penalties.{name} must be a finite number, got {price!r}."
                ) from exc
            if not math.isfinite(number) or number < 0:
                raise ValueError(f"penalties.{name} must be finite and at least 0, got {price!r}.")
            prices[name] = number if isinstance(price, str) else price
        return prices

    search: Ohmrakel42SearchSettings = Field(
        default_factory=Ohmrakel42SearchSettings,
        json_schema_extra={
            "x-scope": [str(ConfigScope.OHMRAKEL42)],
            "description": "Effort limits of the device by device search.",
            "examples": [{"time_budget_seconds": 30.0, "effort": "NORMAL"}],
        },
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def horizon(self) -> int:
        """Number of optimization steps."""
        return int(float(self.horizon_hours * 3600) / self.interval_sec)
