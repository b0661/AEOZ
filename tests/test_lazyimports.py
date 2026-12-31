"""Heavy optional dependencies must not be imported by a plain server start.

A GENETIC AEOZ application with external (import) providers and AEOZdash disabled should not
load the PDF report stack, the price fallback forecast, pvlib-based providers,
the HTML scraper, the GENETIC0 optimizer or the timezone polygon lookup. Each of
these costs several to tens of MB of resident memory on small devices.
"""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from aeoz.config.config import GeneralSettings

LAZY_MODULES = [
    "matplotlib",
    "statsmodels",
    "pvlib",
    "bs4",
    "lxml",
    "scipy",
    "tzfpy",
    "aeoz.optimization.genetic0.genetic0algorithm",
    "aeoz.optimization.genetic0.genetic0simulation",
    "aeoz.optimization.genetic0.genetic0visualize",
    "aeoz.optimization.genetic.geneticvisualize",
]

PROBE = """
import json
import sys

import aeoz.applications.aeoz.main  # noqa: F401
from aeoz.core.coreabc import get_config, get_prediction, singletons_init

config = get_config(init=True)
singletons_init()
get_prediction()
assert config.general.timezone == "Europe/Berlin", config.general.timezone
loaded = sorted(name for name in {modules} if name in sys.modules)

print("LOADED_MODULES=" + json.dumps(loaded))
print("LATITUDE=", config.general.latitude)
print("LONGITUDE=", config.general.longitude)
print("TIMEZONE_OVERRIDE=", config.general.timezone_override)
print("TIMEZONE=", config.general.timezone)
"""


def _loaded_modules(tmp_path: Path, extra_env: dict[str, str]) -> list[str]:
    # Prevent fallback to the user's configuration.
    (tmp_path / "EOS.config.json").write_text("{}", encoding="utf-8")

    env = {key: value for key, value in os.environ.items() if not key.startswith("AEOZ_")}
    env.update(
        {
            "AEOZ_DIR": str(tmp_path),
            "AEOZ_CONFIG_DIR": str(tmp_path),
            "AEOZ_GENERAL__DATA_FOLDER_PATH": str(tmp_path / "data"),
            "AEOZ_SERVER__AEOZ__STARTUP_AEOZDASH": "false",
            "AEOZ_OPTIMIZATION__ALGORITHM": "GENETIC",
            "AEOZ_LOGGING__CONSOLE_LEVEL": "ERROR",
        }
    )
    env.pop("AEOZ_GENERAL__TIMEZONE_OVERRIDE", None)
    env.update(extra_env)
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", PROBE.format(modules=LAZY_MODULES)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
    marker = "LOADED_MODULES="
    lines = [line for line in result.stdout.splitlines() if line.startswith(marker)]
    assert len(lines) == 1, result.stdout[-4000:]
    return json.loads(lines[0][len(marker) :])


def test_server_start_does_not_import_heavy_optional_modules(tmp_path: Path):
    loaded = _loaded_modules(tmp_path, {"AEOZ_GENERAL__TIMEZONE_OVERRIDE": "Europe/Berlin"})
    assert loaded == []


def test_timezone_lookup_still_used_without_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # Latitude/longitude are in Berlin, so the lookup gives the same name.
    monkeypatch.delenv("AEOZ_GENERAL__TIMEZONE_OVERRIDE", raising=False)
    loaded = _loaded_modules(tmp_path, {})
    assert loaded == ["tzfpy"]


def test_timezone_override_semantics():
    general = GeneralSettings()
    assert general.timezone_override is None
    assert general.timezone == "Europe/Berlin"

    general = GeneralSettings(latitude=40.7128, longitude=-74.0060)
    assert general.timezone == "America/New_York"

    general = GeneralSettings(
        latitude=40.7128, longitude=-74.0060, timezone_override="Europe/Berlin"
    )
    assert general.timezone == "Europe/Berlin"

    # Without coordinates the override still applies.
    general = GeneralSettings(latitude=None, longitude=None, timezone_override="Asia/Tokyo")
    assert general.timezone == "Asia/Tokyo"
    assert GeneralSettings(latitude=None, longitude=None).timezone is None

    assert GeneralSettings(timezone_override="Etc/UTC").timezone == "UTC"


def test_timezone_override_rejects_unknown_names():
    with pytest.raises(ValueError):
        GeneralSettings(timezone_override="Mars/Olympus_Mons")


class TestNumpyStartup:
    """Check diagnostics for NumPy failures during AEOZ application startup."""

    @staticmethod
    def _environment(tmp_path: Path) -> dict[str, str]:
        """Build an isolated child environment with a fake NumPy module."""
        src = Path(__file__).resolve().parents[1] / "src"
        env = {
            "AEOZ_DIR": str(tmp_path),
            "AEOZ_CONFIG_DIR": str(tmp_path),
            "PYTHONPATH": os.pathsep.join((str(tmp_path), str(src))),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
        for key in ("PATH", "SYSTEMROOT", "WINDIR"):
            if value := os.environ.get(key):
                env[key] = value
        return env

    @pytest.mark.parametrize("baseline_error", [True, False])
    def test_numpy_import_failure_is_reported(self, tmp_path: Path, baseline_error: bool) -> None:
        """Only a NumPy baseline failure gets CPU guidance; both errors remain visible."""
        error = (
            "NumPy was built with baseline optimizations: (X86_V2) "
            "but your machine doesn't support: (X86_V2)"
            if baseline_error
            else "unrelated NumPy failure"
        )
        (tmp_path / "numpy.py").write_text(f"raise RuntimeError({error!r})\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "aeoz.applications.aeoz.main"],
            cwd=tmp_path,
            env=self._environment(tmp_path),
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert result.returncode != 0
        assert error in result.stderr
        assert (
            "AEOZ cannot start: NumPy requires CPU instructions" in result.stderr
        ) is baseline_error
        if baseline_error:
            assert "x86-64-v2 in Proxmox" in result.stderr
            assert "CPU passthrough in QNAP" in result.stderr
            assert (
                "https://aeoz.readthedocs.io/en/latest/develop/install.html"
                "#numpy-x86-v2-startup-error"
            ) in result.stderr

    @pytest.mark.parametrize("stream_error", ["OSError", "ValueError"])
    def test_numpy_error_survives_unavailable_stderr(
        self, tmp_path: Path, stream_error: str
    ) -> None:
        """A broken diagnostic stream must not replace the NumPy failure."""
        (tmp_path / "numpy.py").write_text(
            "raise RuntimeError('NumPy was built with baseline optimizations: (X86_V2)')\n",
            encoding="utf-8",
        )
        script = f"""
    import sys
    class BrokenStderr:
        def write(self, text):
            raise {stream_error}('stderr unavailable')
        def flush(self):
            pass
    sys.stderr = BrokenStderr()
    try:
        import aeoz.applications.aeoz.main
    except Exception as exc:
        print(type(exc).__name__, str(exc))
    """
        result = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(script)],
            cwd=tmp_path,
            env=self._environment(tmp_path),
            capture_output=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0
        assert "RuntimeError NumPy was built with baseline optimizations" in result.stdout
