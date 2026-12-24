import asyncio
import os
import re
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, MutableMapping, Optional

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record


from aeoz.core.coreabc import get_config
from aeoz.core.logging import effective_console_level
from aeoz.server.server import (
    validate_ip_or_hostname,
    wait_for_port_free,
)

# Loguru to HA stdout
logger.add(sys.stdout, format="{time} | {level} | {message}", enqueue=True)


# Maximum bytes per line to log
AEOZDASH_LOG_MAX_LINE_BYTES = 128 * 1024  # 128 kB safety cap

LOG_PATTERN = re.compile(
    r"""
    (?:(?P<timestamp>^\S+\s+\S+)\s*\|\s*)?                     # Optional timestamp
    (?P<level>TRACE|DEBUG|INFO|WARNING|ERROR|CRITICAL)\s*\|\s* # Log level
    (?:
        (?P<file_path>[A-Za-z0-9_\-./]+)                      # Full file path or filename
        :
        (?P<line>\d+)                                         # Line number
        \s*\|\s*
    )?
    (?:(?P<function>[A-Za-z0-9_<>-]+)\s*\|\s*)?               # Optional function name
    (?P<msg>.*)                                               # Message
    """,
    re.VERBOSE,
)

# Drop-on-overload settings
AEOZDASH_LOG_QUEUE_SIZE = 50
AEOZDASH_DROP_WARNING_INTERVAL = 5.0  # seconds

# Seconds to wait for AEOZdash to exit on request, before the process is killed
AEOZDASH_STOP_TIMEOUT = 5.0

# The queue to handle dropping of AEOZdash logs on overload
aeozdash_log_queue: asyncio.Queue | None = None
aeozdash_last_drop_warning: float = 0.0
aeozdash_proc: Optional[asyncio.subprocess.Process] = None
aeozdash_path = Path(__file__).parent.parent.resolve().joinpath("aeozdash/main.py")


async def _aeozdash_log_worker() -> None:
    """Consumes queued log calls and emits them via Loguru."""
    if aeozdash_log_queue is None:
        error_msg = "AEOZdash log queue not initialized"
        logger.error(error_msg)
        raise RuntimeError(error_msg)

    while True:
        item = await aeozdash_log_queue.get()

        if item is None:
            return  # clean shutdown

        # Process current
        try:
            log_fn, args = item
            log_fn(*args)
        except Exception:
            logger.exception("Error while emitting AEOZdash log")

        # Drain burst, avoid repetitive yield overhead by get()
        for _ in range(100):
            try:
                item = aeozdash_log_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

            if item is None:
                return  # clean shutdown

            try:
                log_fn, args = item
                log_fn(*args)
            except Exception:
                logger.exception("Error while emitting AEOZdash log")
                break


def _emit_drop_warning() -> None:
    global aeozdash_last_drop_warning

    now = time.monotonic()
    if now - aeozdash_last_drop_warning >= AEOZDASH_DROP_WARNING_INTERVAL:
        aeozdash_last_drop_warning = now
        logger.warning("AEOZdash log queue full — dropping subprocess log lines")


# Loguru log message patching


def patch_loguru_record(
    record: "Record | MutableMapping[str, Any]",
    *,
    file_name: str,
    file_path: str,
    line_no: int,
    function: str,
    logger_name: str = "AEOZdash",
) -> None:
    """Patch a Loguru log record with subprocess-origin metadata.

    This helper mutates an existing Loguru record in-place to update selected
    metadata fields (file, line, function, and logger name) while preserving
    Loguru's internal record structure. It must be used with ``logger.patch()``
    and **must not** replace structured fields (such as ``record["file"]``)
    with plain dictionaries.

    The function is intended for forwarding log messages originating from
    subprocess stdout/stderr streams into Loguru while retaining meaningful
    source information (e.g., file path and line number).

    Args:
        record:
            The Loguru record dictionary provided to ``logger.patch()``.
        file_name:
            The source file name to assign (e.g. ``"main.py"``).
        file_path:
            The full source file path to assign
            (e.g. ``"/app/server/main.py"``).
        line_no:
            The source line number associated with the log entry.
        function:
            The function name associated with the log entry.
        logger_name:
            The logical logger name to assign to the record. Defaults to
            ``"AEOZdash"``.

    Notes:
        - This function mutates the record in-place and returns ``None``.
        - Only attributes of existing structured objects are modified;
          no structured Loguru fields are replaced.
        - Replacing ``record["file"]`` or similar structured fields with a
          dictionary will cause Loguru sinks to fail.

    """
    record["file"].name = file_name
    record["file"].path = file_path
    record["line"] = line_no
    record["function"] = function
    record["name"] = logger_name


async def forward_stream(stream: asyncio.StreamReader, prefix: str = "") -> None:
    """Continuously read log lines from a subprocess and re-log them via Loguru.

    The function reads lines from an ``asyncio.StreamReader`` originating from a
    subprocess (typically the subprocess's stdout or stderr), parses the log
    metadata if present (log level, file path, line number, function), and
    forwards the log entry to Loguru. If the line cannot be parsed, it is logged
    as an ``INFO`` message with generic metadata.

    Args:
        stream (asyncio.StreamReader):
            An asynchronous stream to read from, usually ``proc.stdout`` or
            ``proc.stderr`` from ``asyncio.create_subprocess_exec``.
        prefix (str, optional):
            A string prefix added to each forwarded log line. Useful for
            distinguishing between multiple subprocess sources.
            Defaults to an empty string.

    Notes:
        - If the subprocess log line includes a file path (e.g.,
          ``/app/server/main.py:42``), both ``file.name`` and ``file.path`` will
          be set accordingly in the forwarded Loguru log entry.
        - If metadata cannot be extracted, fallback values
          (``subprocess.py`` and ``/subprocess/subprocess.py``) are used.
        - The function runs until ``stream`` reaches EOF.

    """
    buffer = bytearray()
    eof = False

    while not eof:
        try:
            chunk = await stream.readuntil(b"\n")
            buffer.extend(chunk)
            complete = True

        except asyncio.LimitOverrunError as e:
            # Read buffered data without delimiter
            chunk = await stream.readexactly(e.consumed)
            buffer.extend(chunk)
            complete = False

        except asyncio.IncompleteReadError as e:
            # The process ended, maybe without a newline after its last line.
            buffer.extend(e.partial)
            complete = True
            eof = True

        if not buffer:
            break

        # Enforce memory bound
        truncated = False
        if len(buffer) > AEOZDASH_LOG_MAX_LINE_BYTES:
            buffer = buffer[:AEOZDASH_LOG_MAX_LINE_BYTES]
            truncated = True

            # Drain the rest of the line
            while not complete:
                try:
                    await stream.readuntil(b"\n")
                    complete = True
                except asyncio.LimitOverrunError as e:
                    await stream.readexactly(e.consumed)
                except asyncio.IncompleteReadError:
                    complete = True
                    eof = True

        # If we don't yet have a full line, continue accumulating
        if not complete and not truncated:
            continue

        raw = buffer.decode(errors="replace").rstrip()
        if truncated:
            raw += " [TRUNCATED]"

        buffer.clear()

        match = LOG_PATTERN.search(raw)

        if match:
            data = match.groupdict()

            level = data["level"] or "INFO"
            message = data["msg"]

            # ---- Extract file path and name ----
            file_path = data["file_path"]
            if file_path:
                if "/" in file_path:
                    file_name = file_path.rsplit("/", 1)[1]
                else:
                    file_name = file_path
            else:
                file_name = "subprocess.py"
                file_path = f"/subprocess/{file_name}"

            # ---- Extract function and line ----
            func_name = data["function"] or "<subprocess>"
            line_no = int(data["line"]) if data["line"] else 1

            # ---- Patch logger with realistic metadata ----
            patched = logger.patch(
                lambda r: patch_loguru_record(
                    r,
                    file_name=file_name,
                    file_path=file_path,
                    line_no=line_no,
                    function=func_name,
                )
            )
            if aeozdash_log_queue is None:
                patched.log(level, f"{prefix}{message}")
            else:
                try:
                    aeozdash_log_queue.put_nowait(
                        (
                            patched.log,
                            (level, f"{prefix}{message}"),
                        )
                    )
                except asyncio.QueueFull:
                    _emit_drop_warning()

        else:
            # Fallback: unstructured log line
            file_name = "subprocess.py"
            file_path = f"/subprocess/{file_name}"

            patched = logger.patch(
                lambda r: patch_loguru_record(
                    r,
                    file_name=file_name,
                    file_path=file_path,
                    line_no=1,
                    function="<subprocess>",
                    logger_name="AEOZdash",
                )
            )
            if aeozdash_log_queue is None:
                patched.info(f"{prefix}{raw}")
            else:
                try:
                    aeozdash_log_queue.put_nowait(
                        (
                            patched.info,
                            (f"{prefix}{raw}",),
                        )
                    )
                except asyncio.QueueFull:
                    _emit_drop_warning()


async def supervise_aeozdash() -> None:
    """Supervise AEOZdash.

    Tracks internal AEOZdash state and ensures only one instance is started.
    On each tick, the task checks if AEOZdash should be started, monitored, or restarted.

    Safe to run repeatedly under RetentionManager.
    """
    global aeozdash_proc, aeozdash_log_queue, aeozdash_path

    config_eos = get_config()

    # Skip if AEOZdash not configured to start
    startup_aeozdash = config_eos.server.aeoz.startup_aeozdash
    if not startup_aeozdash:
        logger.debug(
            f"AEOZdash subprocess not monitored - startup_aeozdash not set: '{startup_aeozdash}'"
        )
        return
    else:
        logger.debug(f"AEOZdash subprocess monitored - startup_aeozdash set: '{startup_aeozdash}'")

    host = config_eos.server.aeozdash.host
    port = config_eos.server.aeozdash.port
    aeoz_host = config_eos.server.aeoz.host
    aeoz_port = config_eos.server.aeoz.port

    if host is None or port is None or aeoz_host is None or aeoz_port is None:
        logger.error("AEOZdash supervisor skipped: invalid configuration")
        return

    # Check host validity
    try:
        validate_ip_or_hostname(host)
        validate_ip_or_hostname(aeoz_host)
    except Exception as ex:
        logger.error(f"AEOZdash supervisor: invalid host configuration: {ex}")
        return

    # Only start AEOZdash if not already running
    if aeozdash_proc is not None:
        # Check if process is alive
        if aeozdash_proc.returncode is None:
            # Still running — monitoring mode
            return
        else:
            logger.warning("AEOZdash subprocess exited — restarting...")
            aeozdash_proc = None

    # Ensure port is free
    wait_for_port_free(port, timeout=0, waiting_app_name="AEOZdash")

    cmd = [
        sys.executable,
        "-m",
        "aeoz.applications.aeozdash.main",
        "--host",
        str(host),
        "--port",
        str(port),
        "--aeoz-host",
        str(aeoz_host),
        "--aeoz-port",
        str(aeoz_port),
        "--log_level",
        effective_console_level(config_eos),
        "--access_log",
        "True",
        "--reload",
        "False",
    ]

    env = os.environ.copy()
    env.update(
        {
            "AEOZ_DIR": str(config_eos.package_root_path),
            "AEOZ_DATA_DIR": str(config_eos.general.data_folder_path),
            "AEOZ_CONFIG_DIR": str(config_eos.general.config_folder_path),
        }
    )

    logger.info("Starting AEOZdash subprocess...")

    try:
        aeozdash_proc = await asyncio.create_subprocess_exec(
            *cmd,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except asyncio.CancelledError:
        logger.warning("AEOZdash supervisor cancelled before start")
        return
    except Exception as e:
        logger.exception(f"Failed to start AEOZdash subprocess: {e}")
        aeozdash_proc = None
        return

    # Initialize log queue once
    if aeozdash_log_queue is None:
        aeozdash_log_queue = asyncio.Queue(maxsize=AEOZDASH_LOG_QUEUE_SIZE)
        asyncio.create_task(_aeozdash_log_worker())  # existing worker

    # Forward stdout/stderr
    if aeozdash_proc.stdout:
        asyncio.create_task(forward_stream(aeozdash_proc.stdout, prefix="[AEOZdash] "))
    if aeozdash_proc.stderr:
        asyncio.create_task(forward_stream(aeozdash_proc.stderr, prefix="[AEOZdash] "))

    logger.info("AEOZdash subprocess started successfully.")


async def stop_aeozdash() -> None:
    """Stop the AEOZdash process that the AEOZ application started.

    The AEOZ application asks AEOZdash to exit. It kills the process only when AEOZdash does not
    exit within ``AEOZDASH_STOP_TIMEOUT`` seconds, as a page in progress can delay the exit of
    AEOZdash.
    """
    global aeozdash_proc

    process = aeozdash_proc
    if process is None or process.returncode is not None:
        aeozdash_proc = None
        return

    logger.info("Stopping AEOZdash subprocess...")
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), timeout=AEOZDASH_STOP_TIMEOUT)
    except asyncio.TimeoutError:
        logger.warning(
            f"AEOZdash subprocess did not exit within {AEOZDASH_STOP_TIMEOUT} seconds, killing it"
        )
        process.kill()
        await process.wait()
    aeozdash_proc = None
