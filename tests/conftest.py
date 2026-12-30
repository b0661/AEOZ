import functools
import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from types import ModuleType
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Generator,
    Iterator,
    Optional,
    TextIO,
    Union,
    cast,
)
from unittest.mock import PropertyMock, patch

import pandas as pd
import pendulum
import psutil
import pytest
import requests
from _pytest.logging import LogCaptureFixture
from loguru import logger
from xprocess import ProcessStarter, XProcess

from aeoz.config.config import ConfigEOS
from aeoz.core import coreabc
from aeoz.core.coreabc import get_config, get_prediction, singletons_init
from aeoz.core.version import _version_date_hash, version
from aeoz.measurement.quality import MeasurementSample
from aeoz.server.server import get_default_host
from aeoz.thermal.thermallearning import estimate_thermal_state
from aeoz.thermal.thermalmodels import ThermalRC2Parameters
from aeoz.utils.datetimeutil import Duration, to_datetime

DIR_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load_script(name: str) -> ModuleType:
    """Load a script of ``scripts/`` as a module, for its tests.

    The module is registered in ``sys.modules`` under its name before it runs, as an import
    would do: ``dataclasses`` and ``typing`` look up the module of a class there, e.g. for a
    dataclass with ``from __future__ import annotations``.

    Args:
        name: The file name of the script without ``.py``, e.g. ``"changelog_collect"``.

    Returns:
        The loaded module.

    Raises:
        ImportError: If the script cannot be loaded.
    """
    script_path = DIR_SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load the script from {script_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if TYPE_CHECKING:
    from playwright.sync_api import Browser

    from aeoz.applications.aeozdash.aeozclient import AeozClient
    from aeoz.optimization.genetic.geneticalgorithm import GeneticOptimization


@pytest.fixture
def symlink_or_skip() -> Callable[[Path, Path], None]:
    """Create a symlink, skipping when Windows denies the required privilege."""

    def create(link: Path, target: Path) -> None:
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError as error:
            if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                pytest.skip("This Windows process lacks permission to create symbolic links")
            raise

    return create


# -----------------------------------------------
# Adapt pytest logging handling to Loguru logging
# -----------------------------------------------


@pytest.fixture
def caplog(caplog: LogCaptureFixture):
    """Propagate Loguru logs to the pytest caplog handler."""
    handler_id = logger.add(
        caplog.handler,
        format="{message}",
        level=0,
        filter=lambda record: record["level"].no >= caplog.handler.level,
        enqueue=False,  # Set to 'True' if your test is spawning child processes.
    )
    yield caplog
    try:
        logger.remove(handler_id)
    except ValueError:
        # May already be deleted
        pass


@pytest.fixture
def reportlog(pytestconfig):
    """Propagate Loguru logs to the pytest terminal reporter."""
    logging_plugin = pytestconfig.pluginmanager.getplugin("logging-plugin")
    handler_id = logger.add(logging_plugin.report_handler, format="{message}")
    yield
    try:
        logger.remove(handler_id)
    except ValueError:
        # May already be deleted
        pass


@pytest.fixture(autouse=True)
def propagate_logs():
    """Deal with the pytest --log-cli-level command-line flag.

    This option controls the standard logging logs, not loguru ones.
    For this reason, we first install a PropagateHandler for compatibility.
    """

    class PropagateHandler(logging.Handler):
        def emit(self, record):
            if logging.getLogger(record.name).isEnabledFor(record.levelno):
                logging.getLogger(record.name).handle(record)

    logger.remove()
    logger.add(PropagateHandler(), format="{message}")
    yield


@pytest.fixture()
def disable_debug_logging(scope="session", autouse=True):
    """Automatically disable debug logging for all tests."""
    logger.remove()  # Remove all loggers
    logger.add(sys.stderr, level="INFO")  # Only show INFO and above


@pytest.fixture(autouse=True)
def disable_loguru_colors(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable colored Loguru output during tests.

    This keeps pytest output and captured Loguru messages free of
    ANSI color escape sequences without changing Loguru's global
    configuration.

    A special test can explicitly remove it using monkeypatch.delenv("NO_COLOR", raising=False).
    """
    monkeypatch.setenv("NO_COLOR", "1")


# -----------------------------------------------
# Provide pytest options for specific test setups
# -----------------------------------------------


def pytest_addoption(parser):
    parser.addoption("--finalize", action="store_true", default=False, help="Run with all tests.")
    parser.addoption(
        "--check-config-side-effect",
        action="store_true",
        default=False,
        help="Verify that user config file is non-existent (will also fail if user config file exists before test run).",
    )
    parser.addoption(
        "--system-test",
        action="store_true",
        default=False,
        help="System test mode. Tests may access real resources, like prediction providers!",
    )
    parser.addoption(
        "--aeozdash-snapshot",
        default="",
        metavar="DIR",
        help=(
            "Write a snapshot of the rendered AEOZdash pages to DIR "
            "(tests/test_aeozdashsnapshot.py, see scripts/aeozdash_snapshot.py)."
        ),
    )
    parser.addoption(
        "--browser-test",
        action="store_true",
        default=False,
        help=(
            "Run the AEOZdash browser tests (marker 'browser') in headless Chromium. "
            "Needs the browser: uv run playwright install chromium"
        ),
    )


SERVER_MARKER = "eos_server"


def mark_server_tests(items: Sequence[pytest.Item]) -> None:
    """Mark the tests that start a real AEOZ application or AEOZdash server.

    The servers listen on fixed ports, so these tests must not run next to each other. A test
    belongs to them if it uses the ``xprocess`` fixture, directly or through the server fixtures,
    or if it already carries the ``eos_server`` marker (a test that binds the ports without a
    fixture). Each of them gets the marker, which ``-m eos_server`` selects, and the same
    ``xdist_group``, which keeps them on one worker under ``pytest -n ...`` (``--dist loadgroup``
    is set in ``addopts``).

    Args:
        items: The collected test items.
    """
    for item in items:
        uses_server = "xprocess" in getattr(item, "fixturenames", ())
        if uses_server and item.get_closest_marker(SERVER_MARKER) is None:
            item.add_marker(SERVER_MARKER)
        if item.get_closest_marker(SERVER_MARKER) is not None:
            item.add_marker(pytest.mark.xdist_group(SERVER_MARKER))


SERVER_TESTS_NEED_CACHE = (
    "Tests that start the AEOZ application or AEOZdash need the pytest cache (pytest-xprocess "
    "keeps its processes there). Run without '-p no:cacheprovider', or deselect them with "
    "'-m \"not eos_server\"'."
)


def _uses_server_without_cache(config: pytest.Config, item: pytest.Item) -> bool:
    """Whether the item starts a server while the pytest cache is disabled."""
    return getattr(config, "cache", None) is None and "xprocess" in getattr(
        item, "fixturenames", ()
    )


def require_cache_for_server_tests(config: pytest.Config, items: Sequence[pytest.Item]) -> None:
    """Stop the run if server tests are collected while the pytest cache is disabled.

    pytest-xprocess keeps the server processes in the pytest cache. With ``-p no:cacheprovider``
    every test using the ``xprocess`` fixture errors with ``'Config' object has no attribute
    'cache'``, which reads like an environment problem. A single usage error names the cause
    instead. A pytest-xdist worker cannot report a usage error (it ends as an internal error
    without the message); there ``fail_server_test_without_cache()`` fails each server test.

    Args:
        config: The pytest configuration.
        items: The test items left after deselection.

    Raises:
        pytest.UsageError: A test uses ``xprocess`` and the cache is disabled.
    """
    if hasattr(config, "workerinput"):
        return
    if any(_uses_server_without_cache(config, item) for item in items):
        raise pytest.UsageError(SERVER_TESTS_NEED_CACHE)


def fail_server_test_without_cache(config: pytest.Config, item: pytest.Item) -> None:
    """Fail a server test at setup while the pytest cache is disabled (pytest-xdist workers).

    Args:
        config: The pytest configuration.
        item: The test item about to run.
    """
    if _uses_server_without_cache(config, item):
        pytest.fail(SERVER_TESTS_NEED_CACHE, pytrace=False)


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Fail server tests that cannot run, with the cause (see ``require_cache_for_server_tests``)."""
    fail_server_test_without_cache(item.config, item)


def pytest_collection_finish(session: pytest.Session) -> None:
    """Check that the server tests left after deselection can run."""
    require_cache_for_server_tests(session.config, session.items)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark the server tests, and skip the browser tests unless --browser-test is given.

    Runs first: pytest-xdist reads the ``xdist_group`` marker in its own hook of this name. That
    plugin is registered after this file, so without ``tryfirst`` its hook runs before the marker
    is set here and the group has no effect.
    """
    mark_server_tests(items)
    if config.getoption("--browser-test"):
        return
    skip_browser = pytest.mark.skip(reason="browser test: enable with --browser-test")
    for item in items:
        if item.get_closest_marker("browser") is not None:
            item.add_marker(skip_browser)


def chromium_start_failure(error: str) -> str:
    """The message of a browser test when headless Chromium cannot be started.

    Args:
        error: The error of Playwright.

    Returns:
        The error and how to fix it: install the browser, or the system libraries it lacks.
    """
    if "Host system is missing dependencies" in error or "shared libraries" in error:
        fix = (
            "Chromium lacks system libraries. Install them as root with: "
            "uv run --extra dev playwright install-deps chromium. "
            "The AI sandbox has no root: its image (ai/Dockerfile) must install them."
        )
    else:
        fix = "Install it with: uv run --extra dev playwright install chromium"
    return f"Headless Chromium cannot be started: {error}\n{fix}"


@pytest.fixture(scope="class")
def chromium() -> Iterator["Browser"]:
    """Headless Chromium for the AEOZdash browser tests, shared by a test class.

    Class scope stops Playwright, and its event loop, right after the browser
    tests, before other (e.g. asyncio) tests of the session run.

    Fails (does not skip) if the browser cannot be started: browser tests only
    run when requested by --browser-test, so a missing browser is an error.
    """
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except PlaywrightError as exc:
            pytest.fail(chromium_start_failure(str(exc)), pytrace=False)
        yield browser
        browser.close()


@pytest.fixture
def is_finalize(request):
    yield bool(request.config.getoption("--finalize"))


@pytest.fixture(autouse=True)
def aeozdash_user_data_directory(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """Keep the user data of AEOZdash out of the real one.

    The user translation catalogues and the AEOZdash configuration live there. The directory is
    a fresh path per test; it is created only by the code that writes to it.
    """
    from aeoz.applications.aeozdash import context
    from aeoz.applications.aeozdash.aeozdashconfig import AEOZDASH_CONFIG
    from aeoz.applications.aeozdash.translation import CATALOGUES

    directory = tmp_path_factory.getbasetemp() / "aeozdash-user" / uuid.uuid4().hex
    monkeypatch.setattr(context, "user_data_directory", directory)
    CATALOGUES.changed()
    AEOZDASH_CONFIG.changed()
    yield directory
    CATALOGUES.changed()
    AEOZDASH_CONFIG.changed()


@pytest.fixture(autouse=True)
def config_mixin(config_eos):
    with patch(
        "aeoz.core.coreabc.ConfigMixin.config", new_callable=PropertyMock
    ) as config_mixin_patch:
        config_mixin_patch.return_value = config_eos
        yield config_mixin_patch


@pytest.fixture
def is_system_test(request):
    yield bool(request.config.getoption("--system-test"))


@pytest.fixture
def is_ci() -> bool:
    """Returns True if running on GitHub Actions CI, False otherwise."""
    return os.getenv("CI") == "true"


@pytest.fixture
def prediction_eos():
    return get_prediction()


@pytest.fixture
def fixed_elecfee(config_eos: ConfigEOS) -> Callable[..., Awaitable[None]]:
    """Return a coroutine that sets whole-day ElecFeeFixed fees for the EMS window."""
    from aeoz.prediction.elecfeefixed import ElecFeeFixed

    async def configure(**fees: float) -> None:
        config_eos.merge_settings_from_dict(
            {
                "elecfee": {
                    "provider": "ElecFeeFixed",
                    "elecfeefixed": {
                        name: {
                            "windows": [
                                {"start_time": "00:00", "duration": "24 hours", "value": value}
                            ]
                        }
                        for name, value in fees.items()
                    },
                }
            }
        )
        await ElecFeeFixed()._update_data(force_update=True)

    return configure


def side_effect_config_files() -> tuple[Path, Path]:
    """Return the config files no test may write: the user's and the one in the working directory.

    Returns:
        tuple[Path, Path]: The user config file (the directory ``ConfigEOS`` uses, e.g.
        ``~/.config/AEOZ/EOS.config.json``) and the config file in the working directory.
    """
    from platformdirs import user_config_dir

    user_dir = user_config_dir(ConfigEOS.APP_PACKAGE, False)
    return (
        Path(user_dir).joinpath(ConfigEOS.CONFIG_FILE_NAME),
        Path.cwd().joinpath(ConfigEOS.CONFIG_FILE_NAME),
    )


def pytest_sessionstart(session: pytest.Session) -> None:
    """Stop a run with --check-config-side-effect at once if a config file is already there.

    Without this check every test errors in ``cfg_non_existent``; the run stops instead with the
    file and the command that removes it. Such a file is usually left by a script run outside
    pytest that created the AEOZ configuration without ``AEOZ_CONFIG_DIR``.
    """
    if not session.config.getoption("--check-config-side-effect"):
        return
    stray = [path for path in side_effect_config_files() if path.exists()]
    if stray:
        names = " ".join(str(path) for path in stray)
        pytest.exit(
            f"Config file exists before the test run, remove it if you did not write it on "
            f"purpose: rm {names}",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )


# Test if test has side effect of writing to system (user) config file
# Before activating, make sure that no user config file exists (e.g. ~/.config/AEOZ/EOS.config.json)
@pytest.fixture(autouse=True)
def cfg_non_existent(request):
    if not bool(request.config.getoption("--check-config-side-effect")):
        yield
        return

    # Before test
    user_config_file, cwd_config_file = side_effect_config_files()
    assert not user_config_file.exists(), (
        f"Config file {user_config_file} exists, please delete before test!"
    )
    assert not cwd_config_file.exists(), (
        f"Config file {cwd_config_file} exists, please delete before test!"
    )

    # Yield to test
    yield

    # After test
    assert not user_config_file.exists(), (
        f"Config file {user_config_file} created, please check test!"
    )
    assert not cwd_config_file.exists(), (
        f"Config file {cwd_config_file} created, please check test!"
    )


# ------------------------------------
# Provide pytest EOS config management
# ------------------------------------


@pytest.fixture(scope="session")
def cec_databases_build(
    tmp_path_factory: pytest.TempPathFactory,
) -> Callable[[], tuple[pd.DataFrame, pd.DataFrame, Path]]:
    """Provide a function that returns the CEC module and inverter databases and their folder.

    The first call builds them from the CSV files in about 2 s, later calls return the same ones.
    Most tests need no database and do not have to wait for the build.
    """
    from aeoz.prediction import pvforecastpvlib

    # The fixture cec_databases replaces these functions during the tests
    update_cec_database = pvforecastpvlib._update_cec_database
    load_cec_database = pvforecastpvlib._load_cec_database

    @functools.cache
    def build() -> tuple[pd.DataFrame, pd.DataFrame, Path]:
        folder = tmp_path_factory.mktemp("cec")
        modules_path = folder / "cec_modules.pbz2"
        inverters_path = folder / "cec_inverters.pbz2"
        with (
            patch.object(pvforecastpvlib, "_cec_modules_path", return_value=modules_path),
            patch.object(pvforecastpvlib, "_cec_inverters_path", return_value=inverters_path),
        ):
            update_cec_database()
            return load_cec_database(modules_path), load_cec_database(inverters_path), folder

    lock = threading.Lock()

    def build_once() -> tuple[pd.DataFrame, pd.DataFrame, Path]:
        # Two threads that ask first must not build at the same time
        with lock:
            return build()

    return build_once


@pytest.fixture(autouse=True)
def cec_databases(
    monkeypatch: pytest.MonkeyPatch,
    cec_databases_build: Callable[[], tuple[pd.DataFrame, pd.DataFrame, Path]],
) -> None:
    """Let every test share the CEC databases, built when the first test asks for them.

    To undo this fixture in a specific class do:
        @pytest.fixture(autouse=True)
        def cec_databases(self):
            yield None
    """

    def fake_update_cec_database() -> None:
        pass

    def fake_load_cec_database(path: Path) -> pd.DataFrame:
        if "inverter" in path.name:
            return fake_cec_inverters()
        if "module" in path.name:
            return fake_cec_modules()
        raise ValueError(f"Unexpected CEC database path in test: {path}")

    def fake_cec_modules() -> pd.DataFrame:
        return cec_databases_build()[0]

    def fake_cec_inverters() -> pd.DataFrame:
        return cec_databases_build()[1]

    module = "aeoz.prediction.pvforecastpvlib."
    monkeypatch.setattr(module + "_update_cec_database", fake_update_cec_database)
    monkeypatch.setattr(module + "_load_cec_database", fake_load_cec_database)
    monkeypatch.setattr(module + "_cec_modules", fake_cec_modules)
    monkeypatch.setattr(module + "_cec_inverters", fake_cec_inverters)


@pytest.fixture
def config_default_dirs(tmpdir):
    """Fixture that provides a list of directories to be used as config dir."""
    tmp_user_home_dir = Path(tmpdir)

    # Default config directory from platform user config directory
    config_default_dir_user = tmp_user_home_dir / "config"

    # Default config directory from current working directory
    config_default_dir_cwd = tmp_user_home_dir / "cwd"
    config_default_dir_cwd.mkdir()

    # Default config directory from default config file
    config_default_dir_default = Path(__file__).parent.parent.joinpath("src/aeoz/data")

    # Default data directory from platform user data directory
    data_default_dir_user = tmp_user_home_dir

    return (
        config_default_dir_user,
        config_default_dir_cwd,
        config_default_dir_default,
        data_default_dir_user,
    )


@pytest.fixture(autouse=True)
def user_cwd(config_default_dirs):
    """Patch cwd provided by module pathlib.Path.cwd."""
    with patch(
        "pathlib.Path.cwd",
        return_value=config_default_dirs[1],
    ) as user_cwd_patch:
        yield user_cwd_patch


@pytest.fixture(autouse=True)
def user_config_dir(config_default_dirs):
    """Patch user_config_dir provided by module platformdirs."""
    with patch(
        "aeoz.config.config.user_config_dir",
        return_value=str(config_default_dirs[0]),
    ) as user_dir_patch:
        yield user_dir_patch


@pytest.fixture(autouse=True)
def user_data_dir(config_default_dirs):
    """Patch user_data_dir provided by module platformdirs."""
    with patch(
        "aeoz.config.config.user_data_dir",
        return_value=str(config_default_dirs[-1] / "data"),
    ) as user_dir_patch:
        yield user_dir_patch


@pytest.fixture
def config_eos_factory(
    cec_databases,
    disable_debug_logging,
    user_config_dir,
    user_data_dir,
    user_cwd,
    config_default_dirs,
    monkeypatch,
):
    """Factory fixture for creating a fully initialized ``ConfigEOS`` instance.

    Returns a callable that creates a ``ConfigEOS`` singleton with a controlled
    filesystem layout and environment variables. Allows tests to customize which
    pydantic-settings sources are enabled (init, env, dotenv, file, secrets).

    The factory ensures:
    - Required directories exist
    - No pre-existing config files are present
    - Settings are reloaded to respect test-specific configuration
    - Dependent singletons are initialized

    The singleton instance is reset during fixture teardown.
    """

    def _create(init: dict[str, bool] | None = None) -> ConfigEOS:
        init = init or {
            "with_init_settings": True,
            "with_env_settings": True,
            "with_dotenv_settings": False,
            "with_file_settings": False,
            "with_file_secret_settings": False,
        }

        # reset singleton before touching env or config
        ConfigEOS.reset_instance()
        ConfigEOS._init_config_eos = {
            "with_init_settings": True,
            "with_env_settings": True,
            "with_dotenv_settings": True,
            "with_file_settings": True,
            "with_file_secret_settings": True,
        }
        ConfigEOS._config_file_path = None
        ConfigEOS._force_documentation_mode = False

        data_folder_path = config_default_dirs[-1] / "data"
        data_folder_path.mkdir(exist_ok=True)

        config_dir = config_default_dirs[0]
        config_dir.mkdir(exist_ok=True)

        cwd = config_default_dirs[1]
        cwd.mkdir(exist_ok=True)

        monkeypatch.setenv("AEOZ_CONFIG_DIR", str(config_dir))
        monkeypatch.setenv("AEOZ_GENERAL__DATA_FOLDER_PATH", str(data_folder_path))
        monkeypatch.setenv("AEOZ_GENERAL__DATA_CACHE_SUBPATH", "cache")
        monkeypatch.setenv("AEOZ_GENERAL__DATA_OUTPUT_SUBPATH", "output")

        # Ensure no config files exist
        config_file = config_dir / ConfigEOS.CONFIG_FILE_NAME
        config_file_cwd = cwd / ConfigEOS.CONFIG_FILE_NAME
        assert not config_file.exists()
        assert not config_file_cwd.exists()

        config_eos = get_config(init=init)
        # Ensure newly created configurations are respected and runtime settings of
        # previous tests are dropped
        config_eos.reset_settings()

        # Check user data directory pathes (config_default_dirs[-1] == data_default_dir_user)
        assert config_eos.general.data_folder_path == data_folder_path
        assert config_eos.general.data_output_subpath == Path("output")
        assert config_eos.cache.subpath == Path("cache")
        assert config_eos.cache.path() == config_default_dirs[-1] / "data/cache"
        assert config_eos.logging.file_path == config_default_dirs[-1] / "data/output/eos.log"

        # Check config file path
        assert str(config_eos.general.config_file_path) == str(config_file)
        assert config_file.exists()
        assert not config_file_cwd.exists()

        # Initialize all other singletons (if not already initialized)
        singletons_init()

        return config_eos

    yield _create

    # teardown - final safety net
    # A database that a test opened stays open for the next tests of the same worker otherwise
    database = coreabc._database_eos
    if database is not None and database.is_open:
        database._db.close()
    ConfigEOS.reset_instance()


@pytest.fixture
def config_eos(config_eos_factory) -> ConfigEOS:
    """Fixture to reset EOS config to default values."""
    config_eos = config_eos_factory()
    return config_eos


@pytest.fixture
def uncreated_config(config_eos: ConfigEOS, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Drop the created configuration, so get_config(init=True) creates a new one from the file.

    Write the configuration to the returned config file path, then call
    ``get_config(init=True)``. The new configuration reads the config file, as
    the server does. monkeypatch puts the fixture's configuration back into
    both ``coreabc._config_eos`` and the ``ConfigEOS`` singleton registry, so
    the two stay in sync after the test.

    Returns:
        Path of the config file the new configuration reads.
    """
    from aeoz.core import coreabc

    config_file_path = config_eos.general.config_file_path
    if config_file_path is None:
        raise RuntimeError("The test configuration has no config file path.")
    singleton_instances: dict[type, object] = ConfigEOS._instances
    monkeypatch.setattr(coreabc, "_config_eos", None)
    monkeypatch.setattr(ConfigEOS, "_init_config_eos", {"with_file_settings": True})
    monkeypatch.delitem(singleton_instances, ConfigEOS, raising=False)
    return config_file_path


# ------------------------------------
# Provide pytest AEOZ application management
# ------------------------------------


def _test_server_process(pid: int, module: str, config_dir: str) -> Optional[psutil.Process]:
    """Verify that a fallback PID belongs to this test's EOS configuration."""
    if pid <= 0 or pid == os.getpid():
        return None
    try:
        process = psutil.Process(pid)
        cmdline = process.cmdline()
        script = Path(__file__).parent.parent / "src" / Path(*module.split("."))
        is_module = cmdline[1:3] == ["-m", module]
        is_script = len(cmdline) > 1 and Path(cmdline[1]).resolve() == script.with_suffix(".py")
        if not (is_module or is_script):
            return None
        process_config_dir = process.environ().get("AEOZ_CONFIG_DIR")
        if process_config_dir and Path(process_config_dir).resolve() == Path(config_dir).resolve():
            return process
    except (psutil.Error, OSError):
        # Protected or exited processes cannot be verified and must be left alone.
        pass
    return None


def is_owned_pid(owned: psutil.Process, pid: object) -> bool:
    """Check whether a reported PID is the owned process (on Windows also a descendant).

    On Windows the virtual environment's ``python.exe`` is a launcher that runs the
    real interpreter as a child process, so a server reports the child's PID. On
    other platforms only the owned process itself matches, so a server that
    reports the PID of a child (e.g. AEOZdash started by the AEOZ application) is detected.

    Args:
        owned: Process handle captured by the test that started the process.
        pid: PID reported by the server, e.g. by its health endpoint.

    Returns:
        True if ``pid`` is ``owned``, or on Windows one of its descendants.
    """
    if type(pid) is not int:
        return False
    if pid == owned.pid:
        return True
    if os.name != "nt":
        return False
    try:
        return pid in {child.pid for child in owned.children(recursive=True)}
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


#: The AEOZ application that the server fixtures start, and AEOZdash, which it starts.
SERVER_MODULE = "aeoz.applications.aeoz.main"
DASH_MODULE = "aeoz.applications.aeozdash.main"
DASH_HEALTH_PATH = "/aeozdash/health"
DASH_HOST_ENV = "AEOZ_SERVER__AEOZDASH__HOST"
DASH_PORT_ENV = "AEOZ_SERVER__AEOZDASH__PORT"


def cleanup_aeoz_aeozdash(
    host: str,
    port: int,
    aeozdash_host: str,
    aeozdash_port: int,
    server_timeout: float = 10.0,
    *,
    owned_processes: Sequence[psutil.Process] = (),
    config_dir: Optional[str] = None,
) -> None:
    """Stop owned test processes and verified servers using the test configuration.

    Process objects retain process identity across PID reuse. Health endpoints and
    connection inspection are only fallbacks for restarted or orphaned servers;
    neither a port match nor a reported PID alone authorizes termination.

    Args:
        host: AEOZ application host.
        port: AEOZ application port.
        aeozdash_host: AEOZdash host.
        aeozdash_port: AEOZdash port.
        server_timeout: Maximum time allowed for HTTP probes and termination waits.
        owned_processes: Process handles captured by the test that started them.
        config_dir: Unique test configuration directory required for fallback cleanup.
    """
    deadline = time.monotonic() + server_timeout
    processes = list(owned_processes)
    servers = (
        (f"http://{host}:{port}/v1/health", port, SERVER_MODULE),
        (
            f"http://{aeozdash_host}:{aeozdash_port}{DASH_HEALTH_PATH}",
            aeozdash_port,
            DASH_MODULE,
        ),
    )

    if config_dir is not None:
        for url, _, module in servers:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                response = requests.get(url, timeout=min(2.0, remaining))
                if response.status_code == HTTPStatus.OK:
                    pid = response.json()["pid"]
                    if type(pid) is int:
                        process = _test_server_process(pid, module, config_dir)
                        if process is not None:
                            processes.append(process)
            except (requests.RequestException, ValueError, KeyError, TypeError):
                pass

        # macOS may deny the entire enumeration because of an unrelated process.
        # Inspect once; owned handles and verified health PIDs work without it.
        try:
            connections = psutil.net_connections(kind="inet")
        except (psutil.AccessDenied, OSError):
            connections = []
        for conn in connections:
            if not conn.laddr or conn.pid is None:
                continue
            for _, server_port, module in servers:
                if conn.laddr.port == server_port:
                    process = _test_server_process(conn.pid, module, config_dir)
                    if process is not None:
                        processes.append(process)

    # Capture descendants before stopping parents, which may otherwise orphan them.
    roots = list(dict.fromkeys(processes))
    for process in roots:
        try:
            processes.extend(process.children(recursive=True))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    processes = list(dict.fromkeys(processes))
    for process in processes:
        try:
            # Stop supervisors first so they cannot respawn their children.
            if os.name == "nt":
                process.terminate()
            else:
                process.kill()
        except psutil.NoSuchProcess:
            pass

    _, alive = psutil.wait_procs(processes, timeout=max(0.0, deadline - time.monotonic()))
    running = []
    for process in alive:
        try:
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                running.append(process.pid)
        except psutil.NoSuchProcess:
            pass
    assert not running, f"Test server cleanup timed out for PIDs {running}"


@pytest.fixture
def is_in_test_dir() -> Callable[[Path, str], bool]:
    """Check containment after resolving temporary-directory aliases."""

    def contains(path: Path, eos_dir: str) -> bool:
        return path.resolve().is_relative_to(Path(eos_dir).resolve())

    return contains


@contextmanager
def server_base(
    xprocess: XProcess,
    extra_env: Optional[dict[str, str]] = None,
) -> Generator[dict[str, Union[str, int]], None, None]:
    """Start the AEOZ application with a temporary AEOZ_DIR and the default configuration.

    Args:
        xprocess (XProcess): The pytest-xprocess fixture to manage the server process.
        extra_env (Optional[dict[str, str]]): Environment variables to set before server startup.

    Yields:
        dict[str, str]: A dictionary containing:
            - "server" (str): URL of the server.
            - "port": port
            - "aeozdash_server": URL of AEOZdash.
            - "aeozdash_port": port of AEOZdash.
            - "eos_dir" (str): Path to the temporary AEOZ_DIR.
            - "timeout": server_timeout
    """
    host = get_default_host()
    port = 8603
    server = f"http://{host}:{port}"

    # Port of server may be still blocked by a server usage despite the other server already
    # shut down. CLOSE_WAIT, TIME_WAIT may typically take up to 120 seconds.
    server_timeout = 120

    if extra_env and extra_env.get(DASH_HOST_ENV, None):
        aeozdash_host = extra_env[DASH_HOST_ENV]
    else:
        aeozdash_host = host
    if extra_env and extra_env.get(DASH_PORT_ENV, None):
        aeozdash_port: int = int(extra_env[DASH_PORT_ENV])
    else:
        aeozdash_port = 8604
    aeozdash_server = f"http://{aeozdash_host}:{aeozdash_port}"

    eos_tmp_dir = tempfile.TemporaryDirectory()
    eos_dir = str(Path(eos_tmp_dir.name).resolve())
    eos_general_data_folder_path = str(Path(eos_dir) / "data")
    process_name = f"eos-{Path(eos_dir).name}"
    owned_processes: list[psutil.Process] = []

    class Starter(ProcessStarter):
        # Set environment for server run
        env = os.environ.copy()
        env["AEOZ_DIR"] = eos_dir
        env["AEOZ_CONFIG_DIR"] = eos_dir
        env["AEOZ_GENERAL__DATA_FOLDER_PATH"] = eos_general_data_folder_path
        # Windows consoles default to a legacy code page that cannot encode the log output.
        env["PYTHONIOENCODING"] = "utf-8"
        if extra_env:
            env.update(extra_env)

        project_dir = Path(__file__).parent.parent

        @staticmethod
        def _ensure_package(env: dict, project_dir: Path) -> None:
            """Ensure 'aeoz' is importable in this Python environment."""
            try:
                subprocess.run(
                    [sys.executable, "-c", f"import {SERVER_MODULE}"],
                    check=True,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=project_dir,
                )
            except subprocess.CalledProcessError:
                # If inside a normal venv or uv-managed environment, install in place
                uv_root = os.getenv("UV_VENV_ROOT")  # set by uv if active
                venv_active = hasattr(sys, "real_prefix") or sys.prefix != sys.base_prefix
                if uv_root or venv_active:
                    print("Package not found, installing in current environment...")
                    subprocess.run(
                        [sys.executable, "-m", "pip", "install", "-e", str(project_dir)],
                        check=True,
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        cwd=project_dir,
                    )
                else:
                    raise RuntimeError(
                        f"Cannot import '{SERVER_MODULE}' in the system Python. "
                        "Activate a virtual environment first."
                    )

        _ensure_package(env, project_dir)

        # Set command to start server process
        args = [
            sys.executable,
            "-m",
            SERVER_MODULE,
            "--host",
            host,
            "--port",
            str(port),
        ]

        # Will wait for 'server_timeout' seconds before timing out
        timeout = server_timeout

        # xprocess will now attempt to clean up upon interruptions
        terminate_on_interrupt = True

        def wait(self, log_file: TextIO) -> bool:
            """Capture the process identity even if the startup check fails."""
            pid = self.process.getinfo(process_name).pid
            owned_processes.append(psutil.Process(pid))
            return super().wait(log_file)

        # checks if our server is ready
        def startup_check(self):
            try:
                response = requests.get(f"{server}/v1/health", timeout=10)
                logger.debug(f"[xprocess] Health check: {response.status_code}")
                if response.status_code == 200 and is_owned_pid(
                    owned_processes[0], response.json().get("pid")
                ):
                    return True
                logger.debug(f"[xprocess] Health check: {response}")
            except Exception as e:
                logger.debug(f"[xprocess] Exception during health check: {e}")
            return False

        def wait_callback(self):
            """Assert that the process answers queries, checked with the provided callback function.

            Raises TimeoutError if self.callback does not return True before self.timeout
            seconds.
            """
            from datetime import datetime

            while True:
                time.sleep(1.0)
                if self.startup_check():
                    return True
                if datetime.now() > self._max_time:
                    info = self.process.getinfo(process_name)
                    error_msg = (
                        f"The provided startup check could not assert process responsiveness\n"
                        f"within the specified time interval of {self.timeout} seconds.\n"
                        f"Server log is in '{info.logpath}'.\n"
                    )
                    raise TimeoutError(error_msg)

    # Ensure there is an empty config file in the temporary EOS directory
    config_file_path = Path(eos_dir).joinpath(ConfigEOS.CONFIG_FILE_NAME)
    with config_file_path.open(mode="w", encoding="utf-8", newline="\n") as fd:
        json.dump({}, fd)
    logger.info(f"Created empty config file in {config_file_path}.")

    try:
        # A unique name prevents xprocess from reusing a different test's server.
        pid, logfile = xprocess.ensure(process_name, Starter)
        logger.info(
            f"Started the AEOZ application ({pid}). This may take up to {server_timeout} seconds."
        )
        logger.info(f"AEOZ_DIR: {eos_dir}, AEOZ_CONFIG_DIR: {eos_dir}")
        logger.info(f"View xprocess logfile at: {logfile}")

        yield {
            "server": server,
            "port": port,
            "aeozdash_server": aeozdash_server,
            "aeozdash_port": aeozdash_port,
            "eos_dir": eos_dir,
            "timeout": server_timeout,
        }
    finally:
        try:
            cleanup_aeoz_aeozdash(
                host,
                port,
                aeozdash_host,
                aeozdash_port,
                server_timeout,
                owned_processes=owned_processes,
                config_dir=eos_dir,
            )
        finally:
            eos_tmp_dir.cleanup()


@pytest.fixture(scope="class")
def server_setup_for_class(request, xprocess) -> Generator[dict[str, Union[str, int]], None, None]:
    """A fixture to start the server for a test class.

    Get env vars from the test class attribute `eos_env`, if defined.
    """
    extra_env = getattr(request.cls, "eos_env", None)

    with server_base(xprocess, extra_env=extra_env) as result:
        yield result


@pytest.fixture(scope="function")
def server_setup_for_function(
    request, xprocess
) -> Generator[dict[str, Union[str, int]], None, None]:
    """A fixture to start the server for a test function."""
    with server_base(xprocess) as result:
        yield result


# --------------------------------------
# Provide version and hash check support
# --------------------------------------


@pytest.fixture(scope="session")
def version_and_hash() -> Generator[dict[str, Optional[str]], None, None]:
    """Return version info as in in version.py and calculate current hash.

    Runs once per test session.
    """
    info = version()
    _, info["hash_current"] = _version_date_hash()

    yield info

    # After all tests


# ------------------------------
# Provide pytest timezone change
# ------------------------------


@pytest.fixture
def set_other_timezone():
    """Temporarily sets a timezone for Pendulum during a test.

    Resets to the original timezone after the test completes.
    """
    original_timezone = pendulum.local_timezone()

    default_other_timezone = "Atlantic/Canary"
    if default_other_timezone == original_timezone:
        default_other_timezone = "Asia/Singapore"

    def _set_timezone(other_timezone: Optional[str] = None) -> str:
        if other_timezone is None:
            other_timezone = default_other_timezone
        pendulum.set_local_timezone(other_timezone)
        assert pendulum.local_timezone() == other_timezone
        return other_timezone

    yield _set_timezone

    # Restore the original timezone
    cast(Callable[[pendulum.Timezone | pendulum.FixedTimezone], None], pendulum.set_local_timezone)(
        original_timezone
    )
    assert pendulum.local_timezone() == original_timezone


def genetic_optimization(seed: Optional[int] = None) -> "GeneticOptimization":
    """GENETIC algorithm with the run settings of the configuration and EMS run start.

    Before migration step 3 the algorithm read the configuration and the run start of the
    energy management itself; tests that build it directly get the same settings here.

    Args:
        seed: Random seed of the run; ``None`` gives a random seed.

    Returns:
        A ``GeneticOptimization`` for the current configuration and run start.
    """
    from dataclasses import replace

    from aeoz.core.coreabc import get_ems
    from aeoz.optimization.genetic.geneticalgorithm import GeneticOptimization
    from aeoz.optimization.genetic.geneticprepare import run_settings

    ems = get_ems()
    settings = run_settings(ems.start_datetime, ems.observation_datetime)
    return GeneticOptimization(replace(settings, seed=seed, verbose=False))


def genetic_run_parameters(request: Any, optimization: Any = None) -> Any:
    """GENETIC optimization parameters for the conversion and visualization tests.

    Args:
        request: The forecast and device parameters (``GeneticOptimizationParameters``), e.g. the
            ones a result echoes.
        optimization: The ``GeneticOptimization`` of the run, whose settings are used; without it,
            the settings of the configuration and EMS run start.

    Returns:
        A ``GeneticParameters``.
    """
    from aeoz.core.coreabc import get_ems
    from aeoz.optimization.genetic.geneticparameters import GeneticParameters
    from aeoz.optimization.genetic.geneticprepare import run_settings

    if optimization is not None:
        settings = optimization.settings
    else:
        ems = get_ems()
        settings = run_settings(ems.start_datetime, ems.observation_datetime)
    return GeneticParameters(
        request=request, start_hour=settings.start_datetime.hour, settings=settings
    )


def genetic_result_of(solution: Any) -> Any:
    """The GENETIC result a public solution was built from.

    Tests keep stored solutions (``GeneticSolution`` JSON); the conversion and the visualization
    take the result of a run (``GeneticResult``).

    Args:
        solution: A ``GeneticSolution`` response.

    Returns:
        A ``GeneticResult`` with the solution's values; its request is the echoed ``parameters``.
    """
    import dataclasses

    from aeoz.optimization.genetic import geneticterminalvalue
    from aeoz.optimization.genetic.geneticresult import (
        GeneticElectricVehicleState,
        GeneticResult,
        GeneticSimulationOutput,
    )

    def curve(value: Any) -> Any:
        if value is None:
            return None
        return geneticterminalvalue.TerminalValueCurve(**value.model_dump())

    terminal_value = None
    if solution.terminal_value is not None:
        tv = solution.terminal_value
        terminal_value = geneticterminalvalue.TerminalValueResult(
            **{
                name: getattr(tv, name)
                for name in type(tv).model_fields
                if name not in ("curve", "continuation_curve", "tail_diagnostics", "tail_plan")
            },
            curve=curve(tv.curve),
            continuation_curve=curve(tv.continuation_curve),
            tail_diagnostics=None
            if tv.tail_diagnostics is None
            else geneticterminalvalue.TailDiagnostics(**tv.tail_diagnostics.model_dump()),
            tail_plan=[
                geneticterminalvalue.TailPlanSlot(**slot.model_dump()) for slot in tv.tail_plan
            ],
        )
    simulation = GeneticSimulationOutput(
        **{
            field.name: getattr(solution.result, field.name)
            for field in dataclasses.fields(GeneticSimulationOutput)
        }
    )
    ev = None
    if solution.ev_obj is not None:
        ev = GeneticElectricVehicleState(
            **{
                field.name: getattr(solution.ev_obj, field.name)
                for field in dataclasses.fields(GeneticElectricVehicleState)
            }
        )
    return GeneticResult(
        **{
            field.name: getattr(solution, field.name)
            for field in dataclasses.fields(GeneticResult)
            if field.name not in ("request", "result", "ev_obj", "terminal_value")
        },
        request=solution.parameters,
        result=simulation,
        ev_obj=ev,
        terminal_value=terminal_value,
    )


# --- Shared thermal learning test helpers (used by test_thermallearning) -----------------

LEARNING_NOW = to_datetime("2026-01-03T12:00:00Z", in_timezone="UTC")


def learning_sample(
    key: str, when: datetime, value: float | None, status: str = "measured"
) -> MeasurementSample:
    return MeasurementSample.model_validate(
        {"key": key, "date_time": when, "value": value, "quality": {"status": status}}
    )


def learning_model() -> ThermalRC2Parameters:
    return ThermalRC2Parameters(
        room_loss_per_hour=0.1,
        room_mass_exchange_per_hour=0.3,
        mass_capacity_ratio=4.0,
        electric_gain_kelvin_per_kwh=1.0,
    )


def learning_history() -> tuple[
    list[MeasurementSample], list[MeasurementSample], list[MeasurementSample]
]:
    room = [
        learning_sample("room", LEARNING_NOW - Duration(minutes=240 - k), 20.0) for k in range(241)
    ]
    return (
        room,
        [learning_sample("outdoor", LEARNING_NOW, 5.0)],
        [learning_sample("power", LEARNING_NOW, 1500.0)],
    )


def learning_observer(**updates: Any):
    room, outside, power = learning_history()
    inputs = {
        "model": learning_model(),
        "room": room,
        "outdoor": outside,
        "power": power,
        "now": LEARNING_NOW,
        "start": LEARNING_NOW + Duration(minutes=15),
        "max_age_seconds": 180,
        "minimum_history_hours": 2,
    }
    return estimate_thermal_state(**{**inputs, **updates})


def ohmrakel42_resolver(**request: Any):
    """Return the OHMRAKEL42 planning resolver of a request at the energy management's start.

    Args:
        request: Fields of the ``Ohmrakel42Request``.

    Returns:
        The ``PlanningResolver``; ``await ....resolve()`` gives the planning task.
    """
    from aeoz.core.coreabc import get_ems
    from aeoz.optimization.ohmrakel42.ohmrakel42prepare import PlanningResolver
    from aeoz.optimization.ohmrakel42.ohmrakel42request import (
        Ohmrakel42Request,
    )

    ems = get_ems()
    return PlanningResolver(
        Ohmrakel42Request(**request), ems.start_datetime, ems.observation_datetime
    )


def ohmrakel42_views(outcome: Any, plan_ttl_seconds: int = 1800) -> Any:
    """Return what an OHMRAKEL42 planning outcome looks like to its consumers.

    Args:
        outcome: A ``PlanningOutcome``.
        plan_ttl_seconds: Lease of the thermal plans [s].

    Returns:
        A namespace with ``solution`` (native solution of the API), ``optimization_solution``
        and ``energy_management_plan`` (of the conversion) and ``thermal_plans``.
    """
    from types import SimpleNamespace

    from aeoz.optimization.ohmrakel42 import ohmrakel42api
    from aeoz.optimization.ohmrakel42.ohmrakel42algorithm import warm_start_of
    from aeoz.optimization.ohmrakel42.ohmrakel42convert import (
        energy_management_plan_of,
        optimization_solution_of,
    )
    from aeoz.optimization.ohmrakel42.ohmrakel42parameters import (
        Ohmrakel42Parameters,
    )
    from aeoz.optimization.ohmrakel42.ohmrakel42result import Ohmrakel42Result

    parameters = Ohmrakel42Parameters(task=outcome.task, plan_ttl_seconds=plan_ttl_seconds)
    result = Ohmrakel42Result(outcome, warm_start_of(outcome.task, outcome.plan))
    return SimpleNamespace(
        solution=ohmrakel42api.solution_of(result),
        optimization_solution=optimization_solution_of(
            outcome.task, outcome.plan, outcome.result, outcome.breakdown, outcome.generated_at
        ),
        energy_management_plan=energy_management_plan_of(
            outcome.task, outcome.plan, outcome.generated_at, outcome.result
        ),
        thermal_plans=ohmrakel42api.thermal_plans(parameters, result),
    )


# ------------------------------------------------------
# AEOZ application client of AEOZdash against a TestClient
# ------------------------------------------------------


class AeozTestTransport:
    """Transport of the AEOZ application client that sends to a ``TestClient``.

    The client of AEOZdash then talks to the real REST routes of the AEOZ application in this
    process. The calls are recorded as ``(method, path)``, method in lower case.
    """

    def __init__(self, http: Any) -> None:
        self.http = http
        self.calls: list[tuple[str, str]] = []

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        from urllib.parse import urlsplit

        path = urlsplit(url).path
        self.calls.append((method.lower(), path))
        kwargs.pop("timeout", None)
        return self.http.request(method, path, **kwargs)


@pytest.fixture
def aeoz_client_for() -> Iterator[Callable[[Any], tuple["AeozClient", list[tuple[str, str]]]]]:
    """Make an AEOZ application client that talks to a FastAPI app in this process.

    Returns:
        A function of the app that gives the client and its recorded calls.
    """
    from contextlib import ExitStack

    from fastapi.testclient import TestClient

    from aeoz.applications.aeozdash.aeozclient import AeozClient

    with ExitStack() as stack:

        def make(app: Any) -> tuple[AeozClient, list[tuple[str, str]]]:
            transport = AeozTestTransport(stack.enter_context(TestClient(app)))
            return AeozClient("localhost", 8603, transport), transport.calls

        yield make


class AeozOfflineTransport:
    """Transport of an AEOZ application that can not be reached."""

    def request(self, method: str, url: str, **kwargs: Any) -> Any:
        raise requests.exceptions.ConnectionError("The AEOZ application is not reachable")


@pytest.fixture
def aeoz_offline() -> "AeozClient":
    """AEOZ application client of an AEOZ application that can not be reached."""
    from aeoz.applications.aeozdash.aeozclient import AeozClient

    return AeozClient("localhost", 8603, AeozOfflineTransport())
