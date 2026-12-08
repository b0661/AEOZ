import os
import re
from io import StringIO

from loguru import logger


def test_loguru_respects_no_color_environment() -> None:
    """Verify that NO_COLOR disables ANSI colors in Loguru output."""
    assert os.environ.get("NO_COLOR") == "1"

    output = StringIO()

    sink_id = logger.add(
        output,
        format="<green>{message}</green>",
    )

    try:
        logger.info("Uncolored test message")
    finally:
        logger.remove(sink_id)

    log_output = output.getvalue()

    assert "Uncolored test message" in log_output
    assert re.search(r"\x1b\[[0-9;]*m", log_output) is None
