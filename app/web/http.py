"""Loopback-only HTTP transport. No file traversal, access logging or cloud traffic."""
from __future__ import annotations

from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

from .bridge import encode

STATIC = {
    "": ("index.html", "text/html; charset=utf-8"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
    "main.js": ("main.js", "text/javascript; charset=utf-8"),
    "ui.js": ("ui.js", "text/javascript; charset=utf-8"),
    "dialogs.js": ("dialogs.js", "text/javascript; charset=utf-8"),
    "media.js": ("media.js", "text/javascript; charset=utf-8"),
    "icons.js": ("icons.js", "text/javascript; charset=utf-8"),
    "logo.svg": ("logo.svg", "image/svg+xml"),
}
TAB = re.compile("[a-zA-Z0-9_-]{12,64}")


def match(value, key):
    return (isinstance(value, str) and isinstance(key, str) and value.isascii()
            and key.isascii() and secrets.compare_digest(value, key))


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 32

    def __init__(self, bridge):
        self.bridge = bridge
        self.path = "/lb-" + secrets.token_hex(12) + "/"
        self.cookie_name = "lb_" + secrets.token_hex(8)
        self.cookie = secrets.token_urlsafe()
        self.csrf = secrets.token_urlsafe()
        self.key = secrets.token_urlsafe()
        self.tickets = OrderedDict()
        self.guard = threading.Lock()
        self.limit = threading.BoundedSemaphore(40)
        self.assets = {}
        root = Path(__file__).with_name("static")
        for url, (name, mime) in STATIC.items():
            file = root / name
            if file.is_file():
                self.assets[self.path + url] = (file.read_bytes(), mime)
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.host

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def invite(self):
        with self.guard:
            token = secrets.token_urlsafe()
            self.tickets[token] = time.monotonic() + 90
            if len(self.tickets) > 12:
                self.tickets.popitem(last=False)
        return self.origin + self.path + "#" + token

    def consume(self, token):
        with self.guard:
            return isinstance(token, str) and self.tickets.pop(token, 0) > time.monotonic()

    def process_request(self, request, address):
        if not self.limit.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.limit.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.limit.release()

    def handle_error(self, request, client_address):
        # Never print a request line, headers, personal fields or raw exceptions.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Liubai"
    sys_version = ""
    timeout = 4

    def log_message(self, *args):
        pass

    def send_error(self, code, *args):
        self.close_connection = True
        self.answer(code, b"")

    def headers_only(self, status, mime, size=None, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store, private")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), display-capture=()")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if size is not None:
            self.send_header("Content-Length", str(size))
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def answer(self, status, value, mime="application/json; charset=utf-8", extra=None):
        data = value if isinstance(value, bytes) else encode(value)
        self.headers_only(status, mime, len(data), extra)
        self.wfile.write(data)

    def one(self, key):
        items = self.headers.get_all(key, [])
        return items[0] if len(items) == 1 else ""

    def trusted(self, *, write=False):
        s = self.server
        if (self.client_address[0] != "127.0.0.1" or self.one("Host") != s.host
                or not self.path.startswith("/") or self.path.startswith("//")):
            return False
        site = self.one("Sec-Fetch-Site")
        if site not in ("", "none", "same-origin"):
            return False
        if write or "Origin" in self.headers:
            return self.one("Origin") == s.origin
        return True

    def authorized(self):
        s = self.server
        return any(match(pair.strip(), s.cookie_name + "=" + s.cookie)
                   for pair in self.one("Cookie").split(";"))

    def do_GET(self):
        if not self.trusted() or "Transfer-Encoding" in self.headers or "Content-Length" in self.headers:
            return self.send_error(403)
        s = self.server
        if self.path in s.assets:
            return self.answer(200, *s.assets[self.path])
        if not self.path.startswith(s.path) or not self.authorized():
            return self.send_error(403)
        if self.one("Origin") != s.origin and self.one("Sec-Fetch-Site") != "same-origin":
            return self.send_error(403)
        url = urlsplit(self.path[len(s.path):])
        snap = s.bridge.latest
        if not url.query and url.path in ("state", "history", "book"):
            return self.answer(200, getattr(snap, url.path), extra={"X-Liubai": s.csrf})
        try:
            q = parse_qs(url.query, strict_parsing=True, max_num_fields=2)
        except ValueError:
            return self.send_error(400)
        tab = q.get("tab", [""])[0]
        if not TAB.fullmatch(tab):
            return self.send_error(400)
        if url.path == "stream":
            return self.stream(tab)
        if url.path == "frame":
            if (not snap.image or tab not in snap.readers or q.get("n") != [str(snap.number)]
                    or time.monotonic() > snap.expires or not s.bridge.attached(tab)):
                return self.answer(410, b"")
            return self.answer(200, snap.image, "image/png", {"X-Frame-Key": snap.frame_key})
        self.send_error(404)

    def do_POST(self):
        s = self.server
        if not self.trusted(write=True):
            return self.send_error(403)
        size = self.one("Content-Length")
        if ("Transfer-Encoding" in self.headers or self.one("Content-Type") != "application/json"
                or not re.fullmatch("[0-9]{1,5}", size) or int(size) > 8192):
            return self.send_error(400)
        try:
            data = json.loads(self.rfile.read(int(size)).decode("utf-8"))
            if type(data) is not dict:
                raise ValueError()
        except (UnicodeError, ValueError, RecursionError):
            return self.send_error(400)
        if self.path == "/open" and match(self.one("X-Liubai"), s.key):
            return self.answer(200, {"url": s.invite()})
        if self.path == s.path + "enter" and match(self.one("X-Liubai"), data.get("ticket") or ""):
            if not s.consume(data.get("ticket")):
                return self.send_error(403)
            cookie = f"{s.cookie_name}={s.cookie}; HttpOnly; SameSite=Strict; Path={s.path}"
            return self.answer(200, {}, extra={"Set-Cookie": cookie})
        if not self.authorized() or not match(self.one("X-Liubai"), s.csrf):
            return self.send_error(403)
        if self.path != s.path + "command":
            return self.send_error(404)
        tab, op = data.get("tab"), data.get("op")
        if (not isinstance(tab, str) or not TAB.fullmatch(tab) or not isinstance(op, str)
                or not re.fullmatch("[a-z_]{1,32}", op) or op.startswith("_")):
            return self.send_error(400)
        self.answer(*s.bridge.send(data))

    def stream(self, tab):
        b = self.server.bridge
        claim = object()
        with b.changed:
            full = len(b.streams) >= 12 and tab not in b.streams
            if not full:
                b.streams[tab] = claim
                b.changed.notify_all()
        if full:
            return self.send_error(429)
        seq = -1
        self.close_connection = True
        self.connection.settimeout(2)
        try:
            self.headers_only(200, "text/event-stream; charset=utf-8")
            while True:
                with b.changed:
                    b.changed.wait_for(lambda: b.closed or b.latest.seq != seq
                                       or b.streams.get(tab) is not claim, 1.5)
                    if b.streams.get(tab) is not claim:
                        return
                    snap, closed = b.latest, b.closed
                if closed:
                    self.wfile.write(b"event: closing\ndata: {}\n\n")
                    return
                if snap.seq == seq:
                    self.wfile.write(b": ok\n\n")
                else:
                    seq = snap.seq
                    self.wfile.write(b"data: " + snap.state + b"\n\n")
                self.wfile.flush()
        finally:
            with b.changed:
                if b.streams.get(tab) is claim:
                    del b.streams[tab]
                    b.signal.set()
