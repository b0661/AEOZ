#!/usr/bin/env python3
"""Generate an artificial EOS installation for the OHMRAKEL42 capture (snapshot e9f39ad5).

Builds an EOS directory that looks like a live installation to
``capture_ohmrakel42_golden.py``: a configuration with a battery, its inverter, an electric
vehicle, a dishwasher, a heat pump heating one thermal zone with a presence area, variable
electricity prices and PV; a measurement history up to now; and forecast files the import
providers read. Nothing is fetched from the network.

The history is simulated, not measured:

- outdoor temperature: a daily wave around a slowly changing mean;
- room temperature: a two-node (air, building mass) model heated by the heat pump, which a
  thermostat runs at full power below the set point (lower while nobody is home and at night);
- heat pump electric power from the COP at the outdoor temperature, the delivered heat;
- presence: motion detections while somebody is home and awake (weekday working hours away),
  one past day away, a reported absence starting within the next hours;
- the state of charge of the battery and the vehicle.

The history ends at the moment the script runs; the capture expects fresh measurements
(presence within 90 s, temperatures and power within 300 s), so run it right before the
capture::

    python scripts/generate_ohmrakel42_environment.py --eos-dir /tmp/eos-artificial
    TZ=Europe/Berlin python scripts/capture_ohmrakel42_golden.py --eos-dir /tmp/eos-artificial \\
        --name artificial_house --out tests/testdata/ohmrakel42 \\
        --description "Captured on an artificial installation (generate_ohmrakel42_environment.py)"
"""

import argparse
import asyncio
import json
import math
import os
import random
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from akkudoktoreos.utils.datetimeutil import DateTime

TIMEZONE = "Europe/Berlin"
STEP_MINUTES = 5
FINE_HOURS = 72
ROOM = "living-temp"
OUTDOOR = "outdoor-temp"
HP_POWER = "hp-power"
HP_HEAT = "hp-heat"
PRESENCE = "living-presence"

# COP of the heat pump by outdoor temperature [degC] (air to air, delivery at 20 degC).
COP_POINTS = ((-20.0, 2.0), (-7.0, 2.6), (2.0, 3.3), (7.0, 4.0), (20.0, 5.0))

# The heat pump of the golden scenario cases (air to air, 1.2 to 7 kW heat).
HEAT_PUMP_PROFILE: dict[str, Any] = {
    "profile_id": "artificial_air_to_air",
    "heat_pump_type": "air_to_air",
    "cop_points": [
        {"outdoor_temperature_c": t, "delivery_temperature_c": 20.0, "cop": cop}
        for t, cop in COP_POINTS
    ],
    "thermal_max_points": [
        {"outdoor_temperature_c": t, "delivery_temperature_c": 20.0, "thermal_power_w": w}
        for t, w in ((-20.0, 4000.0), (-7.0, 5000.0), (2.0, 5800.0), (7.0, 6300.0), (20.0, 7000.0))
    ],
    "thermal_min_points": [
        {"outdoor_temperature_c": t, "delivery_temperature_c": 20.0, "thermal_power_w": 1200.0}
        for t in (-20.0, 20.0)
    ],
    "provenance": {
        "source": "scenario",
        "quality": "user_supplied",
        "electric_power_basis": "total_system",
        "assumptions": [],
    },
}


def iso(moment: "DateTime") -> str:
    """Render a date-time in the installation's time zone (ISO 8601)."""
    from akkudoktoreos.utils.datetimeutil import to_datetime

    return str(to_datetime(moment, as_string=True, in_timezone=TIMEZONE))


def cop(outdoor_c: float) -> float:
    """COP of the heat pump at an outdoor temperature (linear between the profile points)."""
    points = COP_POINTS
    if outdoor_c <= points[0][0]:
        return points[0][1]
    for (t0, c0), (t1, c1) in zip(points, points[1:]):
        if outdoor_c <= t1:
            return c0 + (c1 - c0) * (outdoor_c - t0) / (t1 - t0)
    return points[-1][1]


def settings(eos_dir: Path, now: "DateTime") -> dict[str, Any]:
    """The configuration of the artificial installation, in the snapshot's layout.

    It carries the snapshot's version: EOS migrates a file without it and keeps only the
    fields its migration knows.
    """
    from akkudoktoreos.core.version import __version__

    imports = eos_dir / "import"
    # A reported absence that starts within the next hours, so every planning horizon of the
    # capture covers it.
    absence_start = now.add(hours=3).set(minute=0, second=0, microsecond=0)
    return {
        "general": {
            "version": __version__,
            "timezone": TIMEZONE,
            "latitude": 50.0,
            "longitude": 10.0,
            "data_folder_path": str(eos_dir / "data"),
        },
        "prediction": {"hours": 48},
        "optimization": {
            "interval_sec": 900,
            "horizon_hours": 24,
            "tail_horizon_hours": 24,
            "terminal_value_mode": "AUTO",
        },
        "pvforecast": {
            "provider": "PVForecastImport",
            "pvforecastimport": {"import_file_path": str(imports / "pvforecast.json")},
        },
        "load": {
            "provider": "LoadImport",
            "loadimport": {"import_file_path": str(imports / "load.json")},
        },
        "elecprice": {
            "provider": "ElecPriceImport",
            "elecpriceimport": {"import_file_path": str(imports / "elecprice.json")},
        },
        # FeedInTariffImport of the snapshot cannot read a file (it reads
        # config.feedintariffimport): a fixed tariff instead.
        "feedintariff": {
            "provider": "FeedInTariffFixed",
            "feedintarifffixed": {
                "feed_in_tariff_amt_kwh": {
                    "windows": [{"start_time": "00:00", "duration": "24 hours", "value": 0.079}]
                }
            },
        },
        "weather": {
            "provider": "WeatherImport",
            "weatherimport": {"import_file_path": str(imports / "weather.json")},
        },
        "measurement": {
            "channels": {
                ROOM: {"quantity": "temperature", "unit": "degC"},
                OUTDOOR: {"quantity": "temperature", "unit": "degC"},
                HP_POWER: {
                    "quantity": "power",
                    "unit": "W",
                    "integration_method": "hold",
                    "max_gap_seconds": 900,
                },
                HP_HEAT: {
                    "quantity": "power",
                    "unit": "W",
                    "integration_method": "hold",
                    "max_gap_seconds": 900,
                },
                PRESENCE: {"quantity": "presence", "unit": "1"},
            }
        },
        "devices": {
            "batteries": {
                "bat1": {
                    "profile_adjustment": {
                        "nominal_capacity_wh": 10000,
                        "max_charge_power_w": 5000,
                    },
                    "charge_rates": [0.0, 0.25, 0.5, 0.75, 1.0],
                    "discharge_rates": [0.5, 1.0],
                    "adapter_supports_discharge_limit": True,
                    "min_soc_percentage": 10,
                    "levelized_cost_of_storage_amt_kwh": 0.02,
                }
            },
            "inverters": {
                "inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}}
            },
            "electric_vehicles": {
                "ev1": {
                    "profile_adjustment": {
                        "nominal_capacity_wh": 60000,
                        "max_charge_power_w": 11000,
                    },
                    "charge_rates": [0.0, 0.5, 1.0],
                    "min_soc_percentage": 70,
                    "min_soc_deadline_datetime": iso(
                        now.add(days=1).set(hour=7, minute=0, second=0, microsecond=0)
                    ),
                }
            },
            "home_appliances": {
                "dishwasher": {
                    "consumption_wh": 1200,
                    "duration_h": 2,
                    "time_windows": {
                        "windows": [{"start_time": "10:00", "duration": "8 hours"}]
                    },
                }
            },
            "heat_sources": {
                "hp1": {
                    "device_id": "hp1",
                    "kind": "heat_pump",
                    "enabled": True,
                    "max_electric_power_w": 3000,
                    "min_electric_power_w": 400,
                    "zone_ids": ["living"],
                    "electric_power_measurement_key": HP_POWER,
                    "thermal_power_measurement_key": HP_HEAT,
                    "heat_pump": {
                        "custom_profile": HEAT_PUMP_PROFILE,
                        "delivery_temperature_c": 20.0,
                        "electrical": {
                            "standby_power_w": 5.0,
                            "running_auxiliary_power_w": 20.0,
                            "startup_energy_wh": 30.0,
                            "extras_are_outside_cop": True,
                        },
                    },
                }
            },
            "grid_connection": {"import_limit_w": 17000, "export_limit_w": 8000},
        },
        "thermal": {
            "zones": {
                "living": {
                    "enabled": True,
                    "room_temperature_measurement_key": ROOM,
                    "outdoor_temperature_measurement_key": OUTDOOR,
                    "model_reference": "calibrated",
                    "model_parameters": {
                        "room_loss_per_hour": 0.12,
                        "room_mass_exchange_per_hour": 0.6,
                        "mass_capacity_ratio": 4.0,
                        "heat_gain_kelvin_per_kwh": 1.8,
                    },
                    "comfort": {
                        "min_temperature_c": 20.0,
                        "target_temperature_c": 21.0,
                        "max_temperature_c": 23.0,
                    },
                    "unoccupied_comfort": {
                        "min_temperature_c": 17.0,
                        "target_temperature_c": 17.5,
                        "max_temperature_c": 23.0,
                    },
                    "presence_area_id": "living",
                }
            }
        },
        "presence": {
            "provider": "PresenceHistory",
            "history_days": 21,
            "zones": {"living": {"measurement_key": PRESENCE}},
            "absences": [
                {
                    "start": iso(absence_start),
                    "end": iso(absence_start.add(hours=8)),
                    "label": "Day trip",
                }
            ],
        },
    }


def forecasts(midnight: "DateTime", hours: int, rng: random.Random) -> dict[str, dict[str, Any]]:
    """Hourly forecast series from local midnight: PV, load, dynamic prices, weather."""
    pv, load, price, temp, humidity = [], [], [], [], []
    for hour in range(hours):
        moment = midnight.add(hours=hour)
        h = moment.hour + moment.minute / 60
        day = hour // 24
        sun = max(0.0, math.sin(math.pi * (h - 8) / 9)) if 8 <= h <= 17 else 0.0
        clouds = [0.9, 0.5, 0.75, 0.3][day % 4]
        pv.append(round(6500 * sun * clouds, 1))
        base = 350 + 250 * math.exp(-((h - 7.5) ** 2) / 2) + 600 * math.exp(-((h - 19) ** 2) / 4)
        load.append(round(base * (1 + 0.1 * rng.uniform(-1, 1)), 1))
        # A dynamic tariff: cheap at night and at noon, expensive in the morning and evening.
        eur_kwh = (
            0.22
            + 0.10 * math.exp(-((h - 8) ** 2) / 3)
            + 0.14 * math.exp(-((h - 19) ** 2) / 3)
            - 0.08 * sun * clouds
            + 0.02 * day
        )
        price.append(round(eur_kwh / 1000, 7))
        temp.append(round(2.0 + 4.0 * math.sin(2 * math.pi * (h - 9) / 24) - 0.5 * day, 2))
        humidity.append(round(80 - 15 * sun, 1))
    start = {"start_datetime": iso(midnight), "interval": "1 hour"}
    return {
        "pvforecast": {**start, "pvforecast_ac_power": pv},
        "load": {**start, "loadforecast_power_w": load},
        "elecprice": {**start, "elecprice_marketprice_wh": price},
        "weather": {
            **start,
            "weather_temp_air": temp,
            "weather_relative_humidity": humidity,
        },
    }


def history(now: "DateTime", days: int, rng: random.Random) -> list[tuple["DateTime", str, float]]:
    """Simulate the measured history: (time, key, value) every few minutes up to ``now``."""
    samples: list[tuple["DateTime", str, float]] = []
    start = now.subtract(days=days).set(second=0, microsecond=0)
    start = start.subtract(minutes=start.minute % STEP_MINUTES)
    # Like a sensor that reports often: every minute in the last days the thermal state
    # estimation reads (it needs a sample every few minutes), every few minutes before.
    fine_from = now.subtract(hours=FINE_HOURS)
    moments = []
    moment = start
    while moment < now:
        moments.append(moment)
        moment = moment.add(minutes=1 if moment >= fine_from else STEP_MINUTES)
    moments.append(now.subtract(seconds=20))  # the freshest values the capture needs
    away_day = now.subtract(days=4).date()  # one past day nobody came home
    room, mass = 20.5, 20.0
    # Two-node model [1/h]: air loses to outside and exchanges with the building mass. Its
    # values differ on purpose from the configured zone model: like a real house, the history
    # is not the planning model, so the state estimation has something to correct.
    loss, exchange, mass_ratio = 0.08, 0.6, 4.0
    gain_k_per_kwh = 1.6
    running = False
    mean = 3.0
    previous = moments[0]
    day = None
    for moment in moments:
        step_h = (moment - previous).total_seconds() / 3600
        previous = moment
        h = moment.hour + moment.minute / 60
        if moment.date() != day:
            day = moment.date()
            mean += rng.uniform(-1.5, 1.5)
            mean = min(max(mean, -4.0), 9.0)
        outdoor = mean + 4.0 * math.sin(2 * math.pi * (h - 9) / 24) + rng.gauss(0, 0.2)
        weekday = moment.day_of_week < 5  # pendulum: Monday 0 ... Sunday 6
        awake = 6.5 <= h < 22.5
        at_work = weekday and 7.5 <= h < 16.5
        home = moment.date() != away_day and not at_work
        setpoint = 21.0 if home and awake else 18.5
        if running and room > setpoint + 0.4:
            running = False
        elif not running and room < setpoint - 0.4:
            running = True
        heat_w = 5500.0 if running else 0.0
        electric_w = heat_w / cop(outdoor) + (20.0 if running else 5.0)
        # Euler step of the two-node model.
        heat_k = heat_w / 1000 * step_h * gain_k_per_kwh
        room_next = room + step_h * (
            -loss * (room - outdoor) - exchange * (room - mass)
        ) + heat_k
        mass += step_h * exchange / mass_ratio * (room - mass)
        room = room_next
        samples.append((moment, ROOM, round(room, 2)))
        samples.append((moment, OUTDOOR, round(outdoor, 2)))
        samples.append((moment, HP_POWER, round(electric_w, 1)))
        samples.append((moment, HP_HEAT, round(heat_w, 1)))
        # A motion sensor reports while somebody moves: a detection most minutes.
        detected = home and awake and rng.random() < (0.7 if step_h > 1 / 30 else 0.35)
        samples.append((moment, PRESENCE, 1.0 if detected else 0.0))
    return samples


# Battery and vehicle: their latest state of charge (device keys, not typed channels).
STATES_OF_CHARGE = {"bat1-soc-factor": 0.45, "ev1-soc-factor": 0.35}


async def build(eos_dir: Path, days: int, seed: int) -> int:
    """Write the configuration, the forecast files and the measurement history."""
    from akkudoktoreos.utils.datetimeutil import to_datetime

    rng = random.Random(seed)
    now = to_datetime(in_timezone=TIMEZONE)
    midnight = now.start_of("day")
    (eos_dir / "import").mkdir(parents=True, exist_ok=True)
    (eos_dir / "data").mkdir(parents=True, exist_ok=True)
    for name, data in forecasts(midnight, 4 * 24, rng).items():
        (eos_dir / "import" / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    (eos_dir / "EOS.config.json").write_text(
        json.dumps(settings(eos_dir, now), indent=2), encoding="utf-8"
    )

    os.environ["EOS_DIR"] = str(eos_dir)
    os.environ.pop("EOS_CONFIG_DIR", None)
    os.environ.pop("EOS_DATA_DIR", None)
    from akkudoktoreos.core.coreabc import get_measurement, singletons_init
    from akkudoktoreos.measurement.quality import MeasurementSample

    singletons_init()
    measurement = get_measurement()
    samples = [
        MeasurementSample(date_time=moment, key=key, value=float(value))
        for moment, key, value in history(now, days, rng)
    ]
    await measurement.import_samples(samples)
    for key, value in STATES_OF_CHARGE.items():
        await measurement.update_value(now.subtract(seconds=30), key, value)
    if not await measurement.save():
        raise SystemExit("The measurements could not be saved.")
    print(f"Wrote {eos_dir} ({len(samples)} samples, history of {days} days up to {now}).")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Generate the installation."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--eos-dir", required=True, type=Path, help="Directory to create.")
    parser.add_argument("--days", type=int, default=21, help="Days of history (7 ... 60).")
    parser.add_argument("--seed", type=int, default=42, help="Seed of the simulation.")
    args = parser.parse_args(argv)
    if args.eos_dir.exists() and any(args.eos_dir.iterdir()):
        parser.error(f"{args.eos_dir} exists and is not empty.")
    if not 7 <= args.days <= 60:
        parser.error("--days must be within 7 ... 60.")
    return asyncio.run(build(args.eos_dir.resolve(), args.days, args.seed))


if __name__ == "__main__":
    sys.exit(main())
