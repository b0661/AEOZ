"""Files in the user data directory of AEOZdash.

AEOZdash keeps the data of its users itself, e.g. the user translation catalogues and the
AEOZdash configuration (ADR 0021, ADR 0022), in ``context.user_data_directory``.
"""

import os
import tempfile
from pathlib import Path


def write_atomic(path: Path, content: bytes) -> None:
    """Write a file so that a reader sees the old or the new content, never a part.

    Creates the directory of the file if needed.

    Args:
        path: The file.
        content: Its new content.

    Raises:
        OSError: The file can not be written; it keeps its old content.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
