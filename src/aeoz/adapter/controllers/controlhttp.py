"""One GET of a device's web interface, without credentials (DC9).

Used by the web probes of device discovery ``modbus:tcp`` and by controllers that check a web
interface, e.g. the Ebyte NA111-A. A GET sends no credentials (also none from the environment:
no proxies, no ``.netrc``), follows no redirect and reads at most ``MAX_HTTP_PROBE_BYTES``. The
caller keeps only the fields it names of the answer: device pages may send secrets under opaque
names.
"""

import codecs
import re
import threading
import time
from typing import Optional

import requests
from urllib3.exceptions import NewConnectionError

from aeoz.adapter.controllers.controlabc import MAX_HTTP_PROBE_BYTES, HttpAnswer

#: Timeout of a GET, and the pause before its one retry.
HTTP_TIMEOUT_S = 5.0
HTTP_RETRY_AFTER_S = 2.0

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _sleep(seconds: float) -> None:
    """Wait; tests replace it."""
    time.sleep(seconds)


def _codec(name: Optional[str]) -> str:
    """The codec of a charset a page names; utf-8 if it names no text encoding Python knows."""
    try:
        if name:
            b"a".decode(name, errors="replace")  # refuses no text encoding, e.g. "hex"
            return codecs.lookup(name).name
    except (LookupError, UnicodeError):
        pass
    return "utf-8"


def _connect_failed(exc: requests.RequestException) -> bool:
    """Whether no connection was made: refused, unresolved or timed out while connecting."""
    if isinstance(exc, requests.ConnectTimeout):
        return True
    reason = getattr(exc.args[0], "reason", None) if exc.args else None
    return isinstance(reason, NewConnectionError)


def http_get(
    host: str,
    port: int,
    path: str,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    stop: Optional[threading.Event] = None,
) -> Optional[HttpAnswer]:
    """One GET without credentials and redirects, the body capped; None: no answer.

    A connection dropped or silent after it was made is asked once more after
    ``HTTP_RETRY_AFTER_S``: some devices drop every second connection. A connection that could
    not be made (refused, timed out) is not asked again: most hosts have no web interface.

    Args:
        host: Host name or IPv4 address.
        port: TCP port of the web interface.
        path: Path to GET, starting with "/".
        timeout_s: Timeout of the connect and of each read.
        stop: Set: no GET, or no retry and the pause before it ends at once (a stop).

    Returns:
        The answer, or None if the host gave none, also after the retry.
    """
    if stop is not None and stop.is_set():
        return None
    url = f"http://{host}:{port}{path}"
    with requests.Session() as session:
        session.trust_env = False
        for attempt in range(2):
            if attempt:
                if stop is None:
                    _sleep(HTTP_RETRY_AFTER_S)
                elif stop.wait(HTTP_RETRY_AFTER_S):
                    return None
            try:
                with session.get(
                    url, timeout=timeout_s, allow_redirects=False, stream=True
                ) as response:
                    chunks: list[bytes] = []
                    size = 0
                    for chunk in response.iter_content(chunk_size=8192):  # errors wrapped
                        chunks.append(chunk)
                        size += len(chunk)
                        if size >= MAX_HTTP_PROBE_BYTES:
                            break
                    body = b"".join(chunks)[:MAX_HTTP_PROBE_BYTES]
                    headers = {name.lower(): value for name, value in response.headers.items()}
                    status = response.status_code
                    encoding = _codec(response.encoding)
            except (
                requests.ConnectionError,
                requests.Timeout,
                requests.exceptions.ChunkedEncodingError,
            ) as exc:
                if _connect_failed(exc):
                    return None  # nothing listens, or the host is silent: no retry
                continue  # dropped, also in the middle of the answer: once more
            except (requests.RequestException, OSError, ValueError):  # e.g. a broken answer
                return None
            text = body.decode(encoding, errors="replace")
            title = _TITLE.search(text)
            return HttpAnswer(status, headers, title.group(1).strip() if title else None, text)
    return None
