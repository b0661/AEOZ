r"""Diagnostics tool of an Ebyte NA111-A: shows what the monitor checks.

Not used by EOS. It runs the check of the real monitor (``EbyteNa111aThread.check()``) against
the gateway: one TCP connection to the Modbus port, closed at once, and one GET of ``/3.json``
from the web interface. It prints the model, the firmware and, with ``--show-mac``, the MAC
address; nothing else of the page, which also holds the web password. It sends no Modbus request
and never logs in.

Checks are at least 60 s apart, like the monitor: the web interface may disturb the gateway when
asked often.

Usage::

    uv run python -m aeoz.adapter.controllers.ebyte.ebytena111adiagnostics --host 192.168.1.5

    uv run python -m ... --host 192.168.1.5 --port 8887 --web-port 80 --count 3 --interval 60

``main()`` returns the exit code (0: every check passed, 2: a check failed).
"""

import argparse
import sys
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

from aeoz.adapter.controllers.controlabc import (
    ControlDiagnosticLog,
    ControlSharedDataStore,
)
from aeoz.adapter.controllers.ebyte.ebytena111a import (
    MIN_POLL_INTERVAL_S,
    EbyteNa111aThread,
)


@dataclass(frozen=True, slots=True)
class DiagnosticsOptions:
    """Command line options of the diagnostics tool."""

    host: str
    port: int = 8887
    web_port: int = 80
    count: int = 1
    interval_s: float = MIN_POLL_INTERVAL_S
    show_mac: bool = False


def parse_args(argv: Optional[Sequence[str]] = None) -> DiagnosticsOptions:
    """The options of the command line.

    Raises:
        SystemExit: Invalid options (argparse), e.g. an interval below 60 s.
    """
    parser = argparse.ArgumentParser(
        description="Check an Ebyte NA111-A like the monitor of EOS does (read-only)."
    )
    parser.add_argument("--host", required=True, help="Host name or IPv4 address of the gateway.")
    parser.add_argument("--port", type=int, default=8887, help="Modbus TCP port (8887).")
    parser.add_argument("--web-port", type=int, default=80, help="Web interface port (80).")
    parser.add_argument("--count", type=int, default=1, help="Number of checks (1).")
    parser.add_argument(
        "--interval", type=float, default=MIN_POLL_INTERVAL_S, help="Seconds between checks (60)."
    )
    parser.add_argument("--show-mac", action="store_true", help="Print the MAC address too.")
    args = parser.parse_args(argv)
    if args.interval < MIN_POLL_INTERVAL_S:
        parser.error(f"--interval must be at least {MIN_POLL_INTERVAL_S:g} s")
    if args.count < 1:
        parser.error("--count must be at least 1")
    return DiagnosticsOptions(
        host=args.host,
        port=args.port,
        web_port=args.web_port,
        count=args.count,
        interval_s=args.interval,
        show_mac=args.show_mac,
    )


def run_diagnostics(
    options: DiagnosticsOptions,
    out: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Run the checks and print their results; the exit code."""
    thread = EbyteNa111aThread(
        "na111a-diagnostics",
        ControlSharedDataStore(),
        ControlDiagnosticLog(0),
        host=options.host,
        port=options.port,
        web_port=options.web_port,
        poll_interval=options.interval_s,
    )
    failed = False
    for index in range(options.count):
        if index:
            sleep(options.interval_s)
        try:
            info = thread.check()
        except (OSError, ValueError) as exc:  # ConnectionError is an OSError
            failed = True
            out(f"check {index + 1}: FAILED: {exc}")
            continue
        mac = f", MAC {info.mac}" if options.show_mac else ""
        out(
            f"check {index + 1}: Modbus port {options.port} reachable, web interface on port "
            f"{options.web_port}: model {info.model}, firmware {info.firmware}{mac}"
        )
    return 2 if failed else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point. Returns the exit code."""
    return run_diagnostics(parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
