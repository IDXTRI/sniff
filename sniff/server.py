"""The page, served to this computer only.

Files are read in a separate process with a time limit, so a file that means
harm can cost a minute at most and never takes the page down with it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import demos
from .page import WEB
from .readers import Limits

FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/app.js": ("app.js", "text/javascript; charset=utf-8")}
FILES |= {f"/fonts/{name}.woff2": (f"fonts/{name}.woff2", "font/woff2") for name in ("bricolage", "atkinson", "atkinson-mono")}
POLICY = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
SECONDS = 60


class Page(BaseHTTPRequestHandler):
    server_version, sys_version = "SNIFF", ""
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *_):
        pass

    def _allowed(self) -> bool:
        """Another website must not reach this page through a borrowed name or a hidden request."""
        port = self.server.server_address[1]
        homes = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        site = self.headers.get("Sec-Fetch-Site", "same-origin")
        fine = self.headers.get("Host", "") in homes and (origin is None or origin in {f"http://{h}" for h in homes})
        return fine and (self.command == "GET" or site == "same-origin")

    def _send(self, status: int, body: bytes, kind: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": len(body), "Content-Security-Policy": POLICY, "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin"}.items():
            self.send_header(name, str(value))
        if status >= 400:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _problem(self, status: int, text: str) -> None:
        self._send(status, json.dumps(dict(problem=text)).encode())

    def do_GET(self) -> None:
        if not self._allowed():
            return self._problem(403, "This page only answers on this computer.")
        path = urlsplit(self.path).path
        if path in FILES:
            name, kind = FILES[path]
            return self._send(200, (WEB / name).read_bytes(), kind)
        if path == "/api/demos":
            return self._send(200, json.dumps([dict(id=d.id, title=d.title, about=d.about) for d in demos.DEMOS]).encode())
        if path.startswith("/api/demo/") and path[10:] in {d.id for d in demos.DEMOS}:
            return self._work(["--demo", path[10:]], b"")
        if path == "/api/opened":
            return self._send(200 if self.server.opened else 204, self.server.opened)
        self._problem(404, "There is nothing here.")

    def do_POST(self) -> None:
        if not self._allowed():
            return self._problem(403, "This page only answers on this computer.")
        parts = urlsplit(self.path)
        size = self.headers.get("Content-Length", "")
        if parts.path != "/api/read":
            return self._problem(404, "There is nothing here.")
        if not (size.isascii() and size.isdigit() and len(size) < 12):
            return self._problem(411, "The size of the file is missing.")
        if int(size) > Limits().file_bytes:
            return self._problem(413, f"This file is larger than {Limits().file_bytes // 2**20} MB. Please cut out a shorter piece.")
        query = parse_qs(parts.query)
        extra = ["--title", query.get("name", ["Your recording"])[0][:80]]
        if "rate" in query:
            try:
                extra += ["--rate", repr(float(query["rate"][0]))]
            except ValueError:
                return self._problem(400, "The sample rate must be a number.")
        self._work(extra, self.rfile.read(int(size)))

    def _work(self, extra: list[str], data: bytes) -> None:
        with self.server.one_at_a_time:
            try:
                # Options with "=" so that a title starting with a dash stays a title.
                pairs = [f"{a}={b}" for a, b in zip(extra[::2], extra[1::2])]
                done = subprocess.run([sys.executable, "-m", "sniff.worker", *pairs], input=data, capture_output=True, timeout=SECONDS)
            except subprocess.TimeoutExpired:
                return self._problem(422, f"This recording takes longer than {SECONDS} seconds, so SNIFF stopped. Please cut out a shorter piece.")
        if done.returncode == 0:
            return self._send(200, done.stdout)
        if done.returncode == 3:
            return self._send(422, done.stdout)
        self._problem(500, "SNIFF could not read this recording. That is a fault in SNIFF, not in what you did.")


def serve(port: int = 0, opened: bytes = b"") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Page)
    server.daemon_threads = True
    server.one_at_a_time = threading.Lock()
    server.opened = opened
    return server
