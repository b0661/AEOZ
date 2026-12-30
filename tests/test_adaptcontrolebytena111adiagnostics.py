"""Tests of the diagnostics tool of the Ebyte NA111-A."""

import pytest

from aeoz.adapter.controllers.ebyte import ebytena111a as na
from aeoz.adapter.controllers.ebyte import ebytena111adiagnostics as diag


def test_options_and_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tool runs the monitor's check; the MAC only on request; a failure gives exit code 2."""
    assert diag.parse_args(["--host", "192.0.2.5"]) == diag.DiagnosticsOptions(host="192.0.2.5")
    for invalid in (["--interval", "10"], ["--count", "0"]):
        with pytest.raises(SystemExit):
            diag.parse_args(["--host", "192.0.2.5", *invalid])

    results: list[object] = [
        na.Na111Info("NA111", "9013-2-12", "02-00-00-00-00-01"),
        ConnectionRefusedError("refused"),
    ]

    def check(self: na.EbyteNa111aThread) -> na.Na111Info:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        assert isinstance(result, na.Na111Info)
        return result

    monkeypatch.setattr(na.EbyteNa111aThread, "check", check)
    lines: list[str] = []
    paused: list[float] = []
    options = diag.parse_args(["--host", "192.0.2.5", "--count", "2"])
    assert diag.run_diagnostics(options, lines.append, paused.append) == 2
    assert lines == [
        "check 1: Modbus port 8887 reachable, web interface on port 80: model NA111, "
        "firmware 9013-2-12",
        "check 2: FAILED: refused",
    ]
    assert paused == [60.0]
    results.append(na.Na111Info("NA111", "9013-2-12", "02-00-00-00-00-01"))
    lines.clear()
    options = diag.parse_args(["--host", "192.0.2.5", "--show-mac"])
    assert diag.run_diagnostics(options, lines.append, paused.append) == 0
    assert lines[0].endswith("firmware 9013-2-12, MAC 02-00-00-00-00-01")
