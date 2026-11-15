"""Local web server of `tokenometer start` (Pflichtenheft P4.6, R-DS-4, E-08).

Standard library only (http.server). Safety rules:
- binds to 127.0.0.1 only; there is no option for another address,
- every URL starts with a random key (/<key>/...); requests without it or with a wrong key get 403,
- the Host header must name this server (127.0.0.1 or localhost with our port) - protects against
  DNS rebinding; a POST must send JSON and, if the browser sends an Origin, come from this server,
- answers are never cached, send no Referer onwards and may not be framed (CSP).
Every connection gets its own thread (reading the request line, headers and body), but the work itself -
building a page, saving settings, an export - runs one request at a time under `LocalServer.work_lock`.
Before session 11 the whole server was single-threaded: one idle connection (browsers open spare sockets
ahead of time) stalled every other request until its timeout.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Protocol
from urllib.parse import parse_qsl

HOST = "127.0.0.1"
MAX_BODY = 2_000_000
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class Pages(Protocol):
    def page(self, name: str) -> str | None: ...                      # HTML of "report" / "settings"
    def save_settings(self, payload: Any) -> tuple[int, dict]: ...     # HTTP status, JSON answer
    def download(self, name: str, query: dict[str, str]) -> tuple[bytes, str, str] | None: ...  # body, type, file name


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True  # a hanging connection never keeps the program alive

    def __init__(self, pages: Pages, port: int = 0, key: str | None = None):
        self.pages = pages
        self.key = key or secrets.token_urlsafe(24)
        self.work_lock = threading.Lock()  # pages/settings/exports one at a time (SQLite, config.json)
        super().__init__((HOST, port), _Handler)

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.server_port}/{self.key}/"

    def handle_error(self, request, client_address) -> None:
        # a browser that closes a tab mid-answer is normal, not worth a traceback on the console
        import sys

        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)

    def allowed_hosts(self) -> set[str]:
        return {f"{HOST}:{self.server_port}", f"localhost:{self.server_port}"}


class _Handler(BaseHTTPRequestHandler):
    server: LocalServer
    protocol_version = "HTTP/1.0"
    server_version = "tokenometer"
    sys_version = ""
    # socket timeout: a connection that sends nothing (or less body than announced) ends after this; it only
    # ever blocks its own thread, never other requests
    timeout = 15
    _body_done = False

    # quiet: the request line contains the key and must not land in a log
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - signature of the base class
        pass

    def _drain_body(self) -> None:
        """Read and drop a request body nobody has read yet, before answering.

        Closing a socket with unread data makes Windows send a reset instead of a normal close, and the client
        then loses the answer (403/404/415 ...) that was already sent. Bodies above MAX_BODY are not read.
        """
        if self._body_done:
            return
        self._body_done = True
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < length <= MAX_BODY:
            try:
                self.rfile.read(length)
            except OSError:  # timeout or client gone: nothing left to protect
                pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self._drain_body()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _text(self, code: int, text: str) -> None:
        self._send(code, text.encode("utf-8"), "text/plain; charset=utf-8")

    def _json(self, code: int, data: Any) -> None:
        self._send(code, json.dumps(data, ensure_ascii=True).encode("ascii"), "application/json")

    def _route(self) -> tuple[str, dict[str, str]] | None:
        """Path after the key, or None (403 already sent) if key or host are wrong."""
        if (self.headers.get("Host") or "").lower() not in self.server.allowed_hosts():
            self._text(403, "forbidden")
            return None
        raw, _, query = self.path.partition("?")
        parts = raw.split("/", 2)  # "", key, rest
        key = parts[1] if len(parts) > 1 else ""
        if not hmac.compare_digest(key.encode("utf-8", "replace"), self.server.key.encode("ascii")):
            self._text(403, "forbidden")
            return None
        if len(parts) == 2:  # "/<key>" -> "/<key>/" so relative links keep the key
            self._send(301, b"", "text/plain", {"Location": f"/{self.server.key}/"})
            return None
        return parts[2], dict(parse_qsl(query))

    def do_GET(self) -> None:  # noqa: N802 - name given by http.server
        route = self._route()
        if route is None:
            return
        path, query = route
        name = {"": "report", "settings": "settings"}.get(path)
        try:
            if name:
                with self.server.work_lock:
                    html = self.server.pages.page(name)
                if html is not None:
                    self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
                    return
            elif path.startswith("export/"):
                with self.server.work_lock:
                    got = self.server.pages.download(path[len("export/"):], query)
                if got is not None:
                    body, ctype, filename = got
                    self._send(200, body, ctype, {"Content-Disposition": f'attachment; filename="{filename}"'})
                    return
        except Exception as exc:  # the page shows a short reason, the server keeps running
            self._text(500, f"tokenometer: {type(exc).__name__}: {exc}")
            return
        self._text(404, "not found")

    do_HEAD = do_GET

    def do_POST(self) -> None:  # noqa: N802
        route = self._route()
        if route is None:
            return
        path, _ = route
        if path != "api/settings":
            self._text(404, "not found")
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower().removeprefix("http://") not in self.server.allowed_hosts():
            self._text(403, "forbidden")
            return
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            self._text(415, "JSON expected")
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._text(413, "too large")
            return
        self._body_done = True
        try:
            raw = self.rfile.read(length)
        except OSError:  # timeout or client gone
            self.close_connection = True
            return
        if len(raw) < length:  # the client closed before sending the announced body: nobody to answer
            self.close_connection = True
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._text(400, "bad JSON")
            return
        try:
            with self.server.work_lock:
                code, answer = self.server.pages.save_settings(payload)
        except Exception as exc:
            self._json(500, {"ok": False, "message": f"{type(exc).__name__}: {exc}", "errors": {}})
            return
        self._json(code, answer)

    def do_PUT(self) -> None:  # noqa: N802
        self._text(405, "method not allowed")

    do_DELETE = do_PATCH = do_OPTIONS = do_PUT


def serve(pages: Pages, port: int = 0, on_ready: Callable[[LocalServer], None] | None = None) -> None:
    """Run until Ctrl+C."""
    with LocalServer(pages, port) as httpd:
        if on_ready:
            on_ready(httpd)
        try:
            httpd.serve_forever(poll_interval=0.3)
        except KeyboardInterrupt:
            pass
