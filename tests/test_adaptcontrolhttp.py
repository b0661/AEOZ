"""Tests of the web GET of controllers and device discovery (controlhttp.py)."""

import socket
import threading
from typing import Any, Optional

import pytest

from aeoz.adapter.controllers import controlhttp as ch
from aeoz.adapter.controllers.controlabc import MAX_HTTP_PROBE_BYTES


def test_http_get(monkeypatch: pytest.MonkeyPatch) -> None:
    """No redirect followed, the body capped, one retry, any charset."""
    import http.server

    class Page(http.server.BaseHTTPRequestHandler):
        calls = 0

        def do_GET(self) -> None:  # noqa: N802 - the http.server name
            Page.calls += 1
            if self.path == "/drop" and Page.calls == 1:
                self.close_connection = True
                self.connection.close()  # dropped without an answer
                return
            if self.path == "/broken":  # the connection drops in the middle of the answer
                self.send_response(200)
                self.send_header("Content-Length", "1000")
                self.end_headers()
                self.wfile.write(b"<title>cut")
                self.close_connection = True
                return
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", "http://198.51.100.1/")
                self.end_headers()
                return
            body = b"<title> Box </title>" + b"x" * (MAX_HTTP_PROBE_BYTES + 10)
            self.send_response(200)
            self.send_header("X-Box", "1")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: Any) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    paused: list[float] = []
    monkeypatch.setattr(ch, "_sleep", paused.append)
    try:
        port = server.server_address[1]
        answer = ch.http_get("127.0.0.1", port, "/")
        assert answer is not None
        assert (answer.status, answer.headers["x-box"], answer.title) == (200, "1", "Box")
        assert len(answer.text) == MAX_HTTP_PROBE_BYTES
        moved = ch.http_get("127.0.0.1", port, "/moved")
        assert moved is not None and moved.status == 302  # not followed
        Page.calls = 0
        dropped = ch.http_get("127.0.0.1", port, "/drop")
        assert dropped is not None and dropped.status == 200 and Page.calls == 2
        Page.calls = 0
        assert ch.http_get("127.0.0.1", port, "/broken") is None and Page.calls == 2
        Page.calls = 0

        class StopInPause(threading.Event):
            def wait(self, timeout: Optional[float] = None) -> bool:
                self.set()  # the thread stops during the pause before the retry
                return True

        stopped = StopInPause()
        assert ch.http_get("127.0.0.1", port, "/drop", stop=stopped) is None and Page.calls == 1
        stopped.set()  # a thread that stops: no retry, no new GET
        assert ch.http_get("127.0.0.1", port, "/drop", stop=stopped) is None and Page.calls == 1
        closed = socket.socket()
        closed.bind(("127.0.0.1", 0))
        refused_port = closed.getsockname()[1]
        closed.close()
        paused.clear()
        assert ch.http_get("127.0.0.1", refused_port, "/") is None and paused == []  # no retry
        assert ch._codec("unicode-1-1-utf-8") == "utf-8"
        assert ch._codec("latin-1") == "iso8859-1"
        assert ch._codec("hex") == ch._codec("idna") == ch._codec("nonsense") == "utf-8"
    finally:
        server.shutdown()
        server.server_close()
