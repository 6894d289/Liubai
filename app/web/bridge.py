"""Bounded command mailbox and latest-only, immutable HTTP projections."""
from __future__ import annotations

import json
import queue
import threading
import time
from dataclasses import dataclass, field

URGENT = frozenset({"exit", "cancel", "think", "stop_inputs", "model_off", "stop", "finish", "pause", "rest",
                    "partner_off", "voice_off", "listen_stop", "listen_cancel",
                    "camera_off", "windows_off", "background_off", "sample_abort", "dnd_on"})


def urgent(op, data):
    args = data.get("args")
    return op in URGENT or (op == "phone_vision" and isinstance(args, dict) and args.get("enabled") is False)


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


@dataclass
class Request:
    data: dict
    created: float = field(default_factory=time.monotonic)
    done: threading.Event = field(default_factory=threading.Event)
    result: tuple = (503, {"error": "助手已关闭。"})

    def reply(self, status, value):
        self.result = status, value
        self.done.set()


@dataclass(frozen=True)
class Snapshot:
    seq: int = 0
    state: bytes = b"{}"
    history: bytes = b"{}"
    book: bytes = b"{}"
    image: bytes | None = None
    number: int = 0
    readers: frozenset = frozenset()
    expires: float = 0
    frame_key: str = ""


class Bridge:
    """Only the owner thread touches policy, devices, or SQLite. Never wait for a client."""
    def __init__(self):
        self.call = None
        self.pet_tab = None
        self.priority = queue.Queue(32)
        self.normal = queue.Queue(64)
        self.signal = threading.Event()
        self.changed = threading.Condition()
        self.latest = Snapshot()
        self.closed = False
        self.stopping = threading.Event()
        self.ready = threading.Event()
        self.streams = {}

    def send(self, data, *, wait=True):
        req = Request(data)
        op = data.get("op")
        priority = urgent(op, data) or (op == "view" and not data.get("visible"))
        try:
            with self.changed:
                if self.closed:
                    return req.result
                (self.priority if priority else self.normal).put_nowait(req)
                self.signal.set()
        except queue.Full:
            return 429, {"error": "请求较多，请稍后重试。"}
        if not wait:
            return
        if not req.done.wait(5):
            return 503, {"error": "操作超时，请核对当前状态。"}
        return req.result

    def take(self):
        for box in (self.priority, self.normal):
            try:
                return box.get_nowait()
            except queue.Empty:
                continue

    def publish(self, snapshot):
        with self.changed:
            self.latest = snapshot
            self.ready.set()
            self.changed.notify_all()

    def finish(self):
        with self.changed:
            self.closed = True
            self.latest = Snapshot()
            self.ready.set()
            self.changed.notify_all()
            while req := self.take():
                req.done.set()

    def attached(self, tab):
        with self.changed:
            return tab in self.streams
