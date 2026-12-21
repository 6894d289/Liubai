"""Shared MAP transport and quota ledger. No client or request at import time."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPSConnection
import json
import socket
import time


REVIEW_SECONDS = 8
TZ = timezone(timedelta(hours=8))
OUT_TOKENS = 160


def today():
    return str(datetime.now(TZ).date())


def _object(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate JSON key")
    return obj


def request(key, body, *, stop=None):
    """Two fixed routes. Do not redirect a bearer token, log an error body or retry."""
    connection = HTTPSConnection("api.modelbest.cn", 443, timeout=REVIEW_SECONDS)
    deadline = time.monotonic() + REVIEW_SECONDS
    try:
        headers = {"Authorization": "Bearer " + key}
        encoded = None
        if body is not None:
            encoded = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.connect()
        if hasattr(stop, "bind"):
            # Voice turns can be interrupted during a blocking HTTPS read.
            sock = connection.sock
            def abort():
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            stop.bind(abort)
        if stop is not None and stop.is_set():
            return "cancelled", {}, ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        connection.sock.settimeout(remaining)
        if body is None:
            connection.request("GET", "/v1/models", headers=headers)
        else:
            connection.request("POST", "/v1/chat/completions", body=encoded, headers=headers)
        response = connection.getresponse()
        if response.status == 429:
            return "429", {}, response.getheader("Retry-After", "")
        if response.status != 200:
            return "HTTP_" + str(response.status), {}, ""
        raw = response.read(65537)
        if len(raw) > 65536:
            return "too_large", {}, ""
        return "ok", json.loads(raw, object_pairs_hook=_object), ""
    finally:
        if hasattr(stop, "bind"):
            stop.bind(None)
        connection.close()


def retry_message(until):
    when = datetime.fromtimestamp(until, TZ).strftime("%m-%d %H:%M:%S")
    return f"MAP 官方限流，请在北京时间 {when} 后重试。"


class RateLimited(ValueError):
    def __init__(self, until):
        self.until = until
        super().__init__(retry_message(until))

    @classmethod
    def from_header(cls, value):
        now = time.time()
        value = (value or "").strip()
        try:
            if value.isdecimal() and len(value) < 10:
                until = now + int(value)
            else:
                until = parsedate_to_datetime(value).timestamp()
        except (ValueError, TypeError, OverflowError, OSError):
            until = now + 60
        return cls(max(now, until))


def reserve_request(db, day, *, tag):
    """Count the attempt and respect the shared provider cooldown."""
    db.execute("CREATE TABLE IF NOT EXISTS probes (day TEXT, budget TEXT, until REAL, result TEXT)")
    db.execute("BEGIN IMMEDIATE")
    now = time.time()
    # Provider cooldowns may cross midnight.
    blocked = db.execute("SELECT MAX(until) FROM probes WHERE until>?", (now,)).fetchone()[0]
    if blocked is not None:
        raise RateLimited(blocked)
    # Retain the existing ledger schema. Neither active channel authorizes paid models.
    row = db.execute("INSERT INTO probes VALUES (?, '0', 0, ?)", (day, tag)).lastrowid
    count = db.execute("SELECT COUNT(*) FROM probes WHERE day=?", (day,)).fetchone()[0]
    db.commit()
    return row, count


@dataclass(frozen=True)
class Reply:
    report: dict
    payload: dict | None = field(default=None, repr=False)
