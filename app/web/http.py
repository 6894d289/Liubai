"""Loopback-only HTTP transport, including the authorized realtime relay. No access logging."""
from __future__ import annotations

from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

from .bridge import encode
from .desktop_pet import DesktopPet

STATIC = {
    "": ("index.html", "text/html; charset=utf-8"),
    "style.css": ("style.css", "text/css; charset=utf-8"),
    "main.js": ("main.js", "text/javascript; charset=utf-8"),
    "pet.html": ("pet.html", "text/html; charset=utf-8"),
    "pet.css": ("pet.css", "text/css; charset=utf-8"),
    "companion.css": ("companion.css", "text/css; charset=utf-8"),
    **{name: (name, "text/javascript; charset=utf-8")
       for name in ("partner.js", "companion.js", "pet.js", "pet-face.js", "audio.js", "audio-worklet.js")},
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


def pet_state(snapshot):
    """Only the partner's brief notice, never the full task, notebook or image."""
    state = json.loads(snapshot.state)
    return encode({k: state[k] for k in ("epoch", "version", "seq", "accessVersion", "closed",
                                         "open", "running", "demo", "dnd", "protected", "partner")}
                  | {"devices": {"mode": state["devices"]["mode"]}})


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 32

    def __init__(self, bridge):
        self.bridge = bridge
        self.pet = DesktopPet()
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

    def server_close(self):
        self.pet.close(final=True)
        super().server_close()

    def invite(self, *, pet=False):
        with self.guard:
            token = secrets.token_urlsafe()
            self.tickets[token] = time.monotonic() + 90
            if len(self.tickets) > 12:
                self.tickets.popitem(last=False)
        return self.origin + self.path + ("pet.html" if pet else "") + "#" + token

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
        self.send_header("Permissions-Policy", "camera=(), microphone=(self), geolocation=(), display-capture=()")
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
        if not url.query and url.path == "pet-state" and snap.seq:
            return self.answer(200, pet_state(snap), extra={"X-Liubai": s.csrf})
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
            return self.stream(tab, pet=q.get("pet") == ["1"])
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
        if self.path == s.path + "duplex":
            return self.duplex()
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
        if self.path == s.path + "desktop":
            return self.desktop(data)
        if self.path != s.path + "command":
            return self.send_error(404)
        tab, op = data.get("tab"), data.get("op")
        if (not isinstance(tab, str) or not TAB.fullmatch(tab) or not isinstance(op, str)
                or not re.fullmatch("[a-z_]{1,32}", op) or op.startswith("_")):
            return self.send_error(400)
        self.answer(*s.bridge.send(data))

    def desktop(self, data):
        s = self.server
        b = s.bridge
        action = data.get("action")
        tab = data.get("tab")
        if not isinstance(tab, str) or not b.attached(tab) or b.closed:
            return self.send_error(409)
        if action == "console" and b.pet_tab == tab:
            try:
                os.startfile(s.invite())
            except (AttributeError, OSError):
                return self.send_error(503)
        elif action == "open":
            if b.pet_tab is None and not s.pet.open(s.invite(pet=True)):
                # The child may have redeemed its ticket already. Never reuse it.
                return self.answer(200, {"popup": s.invite(pet=True)})
        elif action == "close":
            with b.changed:
                b.pet_tab = None
                b.changed.notify_all()
            s.pet.close()
        else:
            return self.send_error(400)
        self.answer(200, {})

    def duplex(self):
        # Reuse the current origin, cookie, CSRF token and controller lease. The
        # browser has no MAP URL or credential. No separate listening socket.
        import queue
        from .agent import UNIT
        s = self.server
        if not self.authorized() or not match(self.one("X-Liubai"), s.csrf):
            return self.send_error(403)
        call = s.bridge.call
        if (not call or call.stop.is_set() or not match(self.one("X-Call"), call.id)
                or not match(self.one("X-Tab"), call.tab)):
            return self.send_error(409)
        cmd = self.one("X-Audio")
        if ("Transfer-Encoding" in self.headers or self.one("Content-Type") != "application/octet-stream"
                or self.one("Content-Length") != (str(UNIT) if cmd == "frame" else "0")):
            return self.send_error(400)
        if cmd == "open" and call.claim.acquire(False):
            return self.relay(call)
        if cmd == "frame":
            data = self.rfile.read(UNIT)
            if len(data) != UNIT:
                return self.send_error(400)
            try:
                call.frames.put_nowait(data)
            except queue.Full:
                return self.send_error(429)
        elif cmd == "interrupt":
            call.cut()
        elif cmd == "played":
            call.played.set()
        elif cmd == "drained":
            call.playing = False
        elif cmd == "close":
            call.stop.set()
            call.turn.set()
        elif cmd != "voice":
            return self.send_error(400)
        if cmd in ("voice", "interrupt"):
            call.last_voice = call.activity = time.monotonic()
        self.answer(200, b"")

    def relay(self, call):
        from .agent import relay, Unavailable
        bridge = self.server.bridge
        self.close_connection = True

        def emit(kind, **fields):
            if not call.stop.is_set():
                self.wfile.write(encode(dict(type=kind, **fields)) + b"\n")

        try:
            self.headers_only(200, "application/x-ndjson")
            emit("opening")
            relay(call, emit, bridge)
        except Unavailable as e:
            call.error = str(e)
        except Exception:
            # Never send upstream bodies, credentials or exception strings.
            call.error = "实时连接未完成，请检查网络或语音依赖，仍可使用本机文字指令。"
        finally:
            call.stop.set()
            call.turn.set()
            bridge.signal.set()

    def stream(self, tab, *, pet=False):
        b = self.server.bridge
        claim = object()
        with b.changed:
            full = len(b.streams) >= 12 and tab not in b.streams
            if pet and b.pet_tab not in (None, tab):
                return self.send_error(409)
            if not full:
                if pet:
                    b.pet_tab = tab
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
                                       or b.streams.get(tab) is not claim or (pet and b.pet_tab != tab), 1.5)
                    if b.streams.get(tab) is not claim:
                        return
                    snap, closed = b.latest, b.closed or (pet and b.pet_tab != tab)
                if closed:
                    self.wfile.write(b"event: closing\ndata: {}\n\n")
                    return
                if snap.seq == seq:
                    self.wfile.write(b": ok\n\n")
                else:
                    seq = snap.seq
                    payload = pet_state(snap) if pet else snap.state
                    self.wfile.write(b"data: " + payload + b"\n\n")
                self.wfile.flush()
        finally:
            with b.changed:
                if b.streams.get(tab) is claim:
                    del b.streams[tab]
                    if pet and b.pet_tab == tab:
                        b.pet_tab = None
                    b.signal.set()
