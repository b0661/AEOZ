#!/usr/bin/env python3
"""Start the installed EOS and AEOZ applications once, plan, check their dashboards and stop.

The cross-platform check (``.github/workflows/cross-platform.yml``) installs the wheel into a
fresh virtual environment on Linux, macOS and Windows and runs this script with that
interpreter::

    python scripts/smoke_install.py --python <venv>/bin/python

The script uses only the standard library. It starts each application in turn, the EOS
server (``aeoz.server.eos`` with EOSdash, ports 18603 and 18604) and the AEOZ application
(``aeoz.applications.aeoz.main`` with AEOZdash, ports 18613 and 18614), each with an empty
data directory, so a running EOS on the default ports is not touched. ``--app`` selects one
of them. The steps, for each application:

1. The application answers ``GET /v1/health``.
2. ``GET /v1/config`` and ``PUT /v1/config`` with a battery, an inverter, an electric
   vehicle and a home appliance.
3. ``POST /v1/energy-management/optimization/run/OHMRAKEL42`` with given forecasts; the plan
   has instructions and the OHMRAKEL42 solution can be read.
4. The dashboard answers its health check and serves its main pages.
5. ``POST /v1/admin/cache/save`` and ``POST /v1/admin/database/save``.
6. ``POST /v1/admin/server/shutdown`` ends the process within 60 seconds.
7. The server log has no error and no traceback, neither while running nor on shutdown.

The exit status is 0 if every step passed, otherwise 1. The last lines of each server log are
printed after its steps.
"""

import argparse
import json
import os
import subprocess  # noqa: S404
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Application:
    """An application to smoke test: how to start it and where it and its dashboard answer."""

    name: str
    module: str
    port: int
    dashboard: str
    dashboard_port: int
    # Environment variables of the host and port, of the application and of its dashboard
    host_env: tuple[str, str, str, str]

    @property
    def url(self) -> str:
        """Base URL of the application."""
        return f"http://127.0.0.1:{self.port}"

    @property
    def dashboard_url(self) -> str:
        """Base URL of the dashboard."""
        return f"http://127.0.0.1:{self.dashboard_port}"

    @property
    def dashboard_path(self) -> str:
        """Path prefix of the dashboard pages, e.g. ``/eosdash``."""
        return f"/{self.dashboard.lower()}"


APPLICATIONS = {
    "eos": Application(
        name="EOS",
        module="aeoz.server.eos",
        port=18603,
        dashboard="EOSdash",
        dashboard_port=18604,
        host_env=(
            "AEOZ_SERVER__HOST",
            "AEOZ_SERVER__PORT",
            "AEOZ_SERVER__EOSDASH_HOST",
            "AEOZ_SERVER__EOSDASH_PORT",
        ),
    ),
    "aeoz": Application(
        name="AEOZ application",
        module="aeoz.applications.aeoz.main",
        port=18613,
        dashboard="AEOZdash",
        dashboard_port=18614,
        host_env=(
            "AEOZ_SERVER__AEOZ__HOST",
            "AEOZ_SERVER__AEOZ__PORT",
            "AEOZ_SERVER__AEOZDASH__HOST",
            "AEOZ_SERVER__AEOZDASH__PORT",
        ),
    ),
}

START_TIMEOUT_S = 240
EOSDASH_TIMEOUT_S = 120
SHUTDOWN_TIMEOUT_S = 60
LOG_TAIL_LINES = 80

DEVICES = {
    "batteries": {
        "bat1": {
            "profile_adjustment": {"nominal_capacity_wh": 8000, "max_charge_power_w": 5000},
            "charge_rates": [0.0, 0.25, 0.5, 0.75, 1.0],
            "min_soc_percentage": 10,
        }
    },
    "electric_vehicles": {
        "ev1": {
            "profile_adjustment": {"nominal_capacity_wh": 60000, "max_charge_power_w": 7000},
            "charge_rates": [0.0, 0.375, 0.5, 0.75, 1.0],
            "min_soc_percentage": 80,
        }
    },
    "inverters": {"inv1": {"battery_id": "bat1", "profile_adjustment": {"nominal_power_w": 8000}}},
    "home_appliances": {"dishwasher": {"consumption_wh": 1500, "duration_h": 2}},
}
SOC = {"bat1": 55, "ev1": 10}
SETTINGS = {
    "general": {"latitude": 52.52, "longitude": 13.405},
    "prediction": {"hours": 48},
    "optimization": {
        "algorithm": "OHMRAKEL42",
        "ohmrakel42": {
            "horizon_hours": 24,
            "tail_horizon_hours": 0,
            "terminal_value_mode": "FIXED",
            "interval_sec": 3600,
        },
    },
    "devices": DEVICES,
}
# Main pages of the dashboard, below its path prefix; "" is the start page "/"
DASHBOARD_PAGES = ("", "/plan", "/prediction", "/admin", "/configuration")


def pv_day() -> list[float]:
    """Return a clear-sky like PV forecast of one day in Wh per hour."""
    rise = [500.0, 1500.0, 3000.0, 4500.0, 5500.0, 6000.0]
    fall = [5500.0, 4500.0, 3000.0, 1500.0, 500.0]
    return [0.0] * 6 + rise + fall + [0.0] * 7


def optimize_body() -> dict[str, object]:
    """Return the body of the OHMRAKEL42 run: 48 hourly values from local midnight."""
    evening = range(17, 21)
    return {
        "soc": SOC,
        "forecasts": {
            "pv_forecast_wh": pv_day() * 2,
            "total_load": [600.0] * 48,
            "electricity_price_per_wh": [
                0.0003 if hour % 24 in evening else 0.00025 for hour in range(48)
            ],
            "feed_in_tariff_per_wh": [0.00008] * 48,
        },
    }


def http(
    method: str, url: str, body: Optional[object] = None, timeout: float = 120
) -> tuple[int, str]:
    """Send a request and return its status and text; HTTP errors are returned, not raised."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)  # noqa: S310
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def wait_for(url: str, seconds: float) -> tuple[bool, str]:
    """Poll ``url`` until it answers 200; return whether it did and its last answer."""
    end = time.monotonic() + seconds
    last = ""
    while time.monotonic() < end:
        try:
            status, text = http("GET", url, timeout=5)
            if status == 200:
                return True, text
            last = f"HTTP {status}"
        except OSError as error:
            last = f"{type(error).__name__}: {error}"
        time.sleep(2)
    return False, last


def log_errors(lines: Iterable[str]) -> list[str]:
    """Return the log lines that report an error or start a traceback."""
    return [
        line for line in lines if "Traceback" in line or "| ERROR" in line or "CRITICAL" in line
    ]


class Steps:
    """The results of the steps, printed as they come."""

    def __init__(self) -> None:
        """Start without results."""
        self.results: list[tuple[str, bool]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        """Record and print one step; return whether it passed."""
        self.results.append((name, ok))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail[:400]}", flush=True)
        return ok

    def failed(self) -> int:
        """Return the number of failed steps."""
        return sum(1 for _, ok in self.results if not ok)


def read_lines(path: str) -> list[str]:
    """Return the lines of a text file written by the server."""
    with open(path, encoding="utf-8", errors="replace") as file:
        return file.read().splitlines()


def run_steps(app: Application, steps: Steps) -> None:
    """Run the steps against the started application, up to the shutdown call."""
    started = time.monotonic()
    ok, text = wait_for(f"{app.url}/v1/health", START_TIMEOUT_S)
    if not steps.check(
        f"{app.name} answers GET /v1/health",
        ok,
        f"after {time.monotonic() - started:.0f} s {text[:200]}",
    ):
        return

    status, _ = http("GET", f"{app.url}/v1/config")
    steps.check("GET /v1/config", status == 200, f"HTTP {status}")
    status, text = http("PUT", f"{app.url}/v1/config", SETTINGS)
    steps.check(
        "PUT /v1/config with devices",
        status == 200,
        f"HTTP {status} {text if status != 200 else ''}",
    )

    begin = time.monotonic()
    run = "/v1/energy-management/optimization/run/OHMRAKEL42"
    status, text = http("POST", f"{app.url}{run}", optimize_body(), timeout=600)
    steps.check(
        f"POST {run}",
        status == 200,
        f"HTTP {status} in {time.monotonic() - begin:.1f} s {text if status != 200 else ''}",
    )
    status, text = http("GET", f"{app.url}/v1/energy-management/plan")
    instructions = 0
    if status == 200:
        try:
            instructions = len(json.loads(text).get("instructions", []))
        except ValueError:
            pass
    steps.check(
        "GET /v1/energy-management/plan has instructions",
        status == 200 and instructions > 0,
        f"HTTP {status}, {instructions} instructions",
    )
    status, _ = http("GET", f"{app.url}/v1/energy-management/optimization/solution/OHMRAKEL42")
    steps.check("GET the OHMRAKEL42 solution", status == 200, f"HTTP {status}")

    health = f"{app.dashboard_path}/health"
    ok, text = wait_for(f"{app.dashboard_url}{health}", EOSDASH_TIMEOUT_S)
    steps.check(f"{app.dashboard} answers {health}", ok, text[:200])
    for page in DASHBOARD_PAGES:
        page = f"{app.dashboard_path}{page}" if page else "/"
        try:
            status, text = http("GET", f"{app.dashboard_url}{page}", timeout=60)
        except OSError as error:
            status, text = 0, str(error)
        steps.check(
            f"{app.dashboard} page {page}",
            status == 200 and "Traceback" not in text,
            f"HTTP {status}",
        )

    for path in ("/v1/admin/cache/save", "/v1/admin/database/save"):
        status, text = http("POST", f"{app.url}{path}")
        steps.check(
            f"POST {path}", status == 200, f"HTTP {status} {text[:200] if status != 200 else ''}"
        )


def smoke(app: Application, python: str) -> int:
    """Start the application, run the steps, stop it and return the number of failed steps."""
    print(f"==== {app.name} ({app.module}) ====", flush=True)
    data_dir = tempfile.mkdtemp(prefix=f"aeoz-smoke-{app.dashboard.lower()}-")
    host, port, dashboard_host, dashboard_port = app.host_env
    env = {
        **os.environ,
        "AEOZ_DIR": data_dir,
        "AEOZ_CONFIG_DIR": data_dir,
        host: "127.0.0.1",
        port: str(app.port),
        dashboard_host: "127.0.0.1",
        dashboard_port: str(app.dashboard_port),
        "PYTHONUTF8": "1",
    }
    log_path = os.path.join(data_dir, "server.log")
    steps = Steps()
    lines_before_shutdown: Optional[int] = None
    with open(log_path, "w", encoding="utf-8") as log:
        # A new process group on Windows, so the stop signal of the server stays in its own
        # process.
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        process = subprocess.Popen(  # noqa: S603
            [python, "-m", app.module],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        try:
            run_steps(app, steps)
            if process.poll() is not None:
                steps.check(
                    f"{app.name} is still running", False, f"exit status {process.returncode}"
                )
            else:
                log.flush()
                lines_before_shutdown = len(read_lines(log_path))
                try:
                    http("POST", f"{app.url}/v1/admin/server/shutdown", timeout=30)
                except OSError:
                    pass
                try:
                    process.wait(timeout=SHUTDOWN_TIMEOUT_S)
                    steps.check(
                        "POST /v1/admin/server/shutdown ends the process",
                        True,
                        f"exit status {process.returncode}",
                    )
                except subprocess.TimeoutExpired:
                    steps.check(
                        "POST /v1/admin/server/shutdown ends the process",
                        False,
                        f"still running after {SHUTDOWN_TIMEOUT_S} s",
                    )
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=30)

    lines = read_lines(log_path)
    split = len(lines) if lines_before_shutdown is None else lines_before_shutdown
    errors = log_errors(lines[:split])
    steps.check("Server log has no error while running", not errors, "; ".join(errors[:5]))
    errors = log_errors(lines[split:])
    steps.check("Server log has no error on shutdown", not errors, "; ".join(errors[:5]))
    print(f"---- last {LOG_TAIL_LINES} lines of the {app.name} log ----")
    print("\n".join(lines[-LOG_TAIL_LINES:]))

    failed = steps.failed()
    print(f"\n{app.name}: {len(steps.results) - failed} passed, {failed} failed\n", flush=True)
    return failed


def main(argv: Optional[list[str]] = None) -> int:
    """Run the smoke test of the selected applications and return its exit status."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the log holds emoji
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--python", default=sys.executable, help="Interpreter that has aeoz installed."
    )
    parser.add_argument(
        "--app",
        nargs="+",
        choices=sorted(APPLICATIONS),
        default=list(APPLICATIONS),
        help="Applications to test, in this order (default: all).",
    )
    args = parser.parse_args(argv)

    failed = {name: smoke(APPLICATIONS[name], args.python) for name in args.app}
    summary = ", ".join(f"{APPLICATIONS[name].name} {count} failed" for name, count in failed.items())
    print(f"SUMMARY: {summary}")
    return 1 if any(failed.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
