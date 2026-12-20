"""Offline, isolated smoke test. Exercise the actual transport without a graphical session."""
import http.client
import json
import socket
import sys
from urllib.parse import urlsplit
from uuid import uuid4

from .bridge import encode
from .service import Service


def disabled(*_):
    raise AssertionError("physical input disabled")


class Client:
    def __init__(self, url):
        link = urlsplit(url)
        self.path = link.path
        self.ticket = link.fragment
        self.tab = uuid4().hex
        self.port = link.port
        self.headers = {"Origin": "http://" + link.netloc}

    def request(self, path, data=None, *, headers=None, expected=200):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            hdr = {**self.headers, **(headers or {})}
            if data is not None:
                hdr["Content-Type"] = "application/json"
            conn.request("GET" if data is None else "POST", self.path + path,
                         encode(data) if data is not None else None, hdr)
            response = conn.getresponse()
            raw = response.read()
            assert response.status == expected, (response.status, expected)
            assert "no-store" in response.getheader("Cache-Control", "")
            if c := response.getheader("Set-Cookie"):
                assert "HttpOnly" in c and "SameSite=Strict" in c
                self.headers["Cookie"] = c.split(";")[0]
            if token := response.getheader("X-Liubai"):
                self.headers["X-Liubai"] = token
            if raw and "json" in response.getheader("Content-Type"):
                return json.loads(raw)
            return raw
        finally:
            conn.close()

    def login(self):
        self.request("enter", {"ticket": self.ticket}, headers={"X-Liubai": self.ticket})
        return self.request("state")

    def connect(self):
        self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.conn.request("GET", self.path + "stream?tab=" + self.tab, headers=self.headers)
        self.stream = self.conn.getresponse()
        assert self.stream.status == 200

    def read(self, minimum=0):
        while line := self.stream.readline():
            if line.startswith(b"data: "):
                data = json.loads(line[6:])
                if data.get("seq", 0) >= minimum:
                    return data
        raise AssertionError("unexpected end of stream")

    def disconnect(self):
        self.stream.close()
        self.conn.close()

    def command(self, state, op, **args):
        return self.request("command", {"tab": self.tab, "op": op, "id": uuid4().hex,
                            "epoch": state["epoch"], "version": state["version"], "args": args})

    def view(self, order=1, *, screen="overview", visible=True, preview="", chart=False):
        return self.request("command", dict(tab=self.tab, op="view", order=order,
                            screen=screen, visible=visible, preview=preview, chart=chart))


def exercise(tmp):
    with Service(tmp, "demo", feed_factory=disabled, probe_factory=disabled) as service:
        client = Client(service.server.invite())
        s = client.login()
        assert s["demo"] and s["status"] == "active"
        client.connect()
        try:
            initial = client.read()
            client.view()
            new = client.command(initial, "say", text="五分钟后再问")
            after = client.read(new["seq"])
            assert after["due"] == 300
            client.command(after, "exit")
            assert not service.failed
        finally:
            client.disconnect()
    assert "tkinter" not in sys.modules
    assert not service.owner.is_alive() and not service.http.is_alive()
    with socket.socket() as sock:
        sock.settimeout(.5)
        assert sock.connect_ex(("127.0.0.1", client.port)) != 0
    assert not list(tmp.iterdir())
    print("通过 · 环回登录、模拟任务、预约、SSE、隔离存储、退出、端口释放。未访问真实设备。")
