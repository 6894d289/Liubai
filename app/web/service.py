"""Service lifecycle and per-user single instance. No global hooks or tray process."""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import threading
import time

from .bridge import Bridge
from .controller import Controller
from .http import LocalServer


class Service:
    def __init__(self, profile, mode="", **options):
        self.bridge = Bridge()
        self.server = LocalServer(self.bridge)
        self.port = self.server.server_port
        self.options = profile, mode, options
        self.owner = threading.Thread(target=self._run, name="liubai-policy")
        self.http = threading.Thread(target=self.server.serve_forever, args=(.1,), name="liubai-http")
        self.failed = False

    def _run(self):
        profile, mode, options = self.options
        try:
            Controller(self.bridge, profile, mode, **options).run()
        except Exception:
            self.failed = True
        finally:
            self.bridge.finish()
            if self.http.is_alive():
                self.server.shutdown()
                self.server.server_close()

    def __enter__(self):
        self.owner.start()
        if not self.bridge.ready.wait(8) or self.failed:
            self.close()
            raise RuntimeError("工作台未能就绪，请检查本地目录与 Python 环境。")
        self.http.start()
        return self

    def close(self):
        if self.owner.is_alive():
            # The local process owner can always close, independent of both HTTP queues.
            self.bridge.stopping.set()
            self.bridge.signal.set()
        if self.http.is_alive():
            self.server.shutdown()
            self.http.join(2)
        self.server.server_close()
        self.owner.join(6)
        if self.owner.is_alive() or self.failed:
            raise RuntimeError("工作台业务循环异常。")

    def __exit__(self, *_):
        self.close()


class Instance:
    """A byte-range lock is released by Windows even on process failure."""
    def __init__(self, directory):
        self.root = Path(directory)
        self.primary = False
        self.file = self.root / "running.json"

    def __enter__(self):
        import msvcrt

        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / "instance.lock").open("a+b")
        self.lock.seek(0)
        try:
            msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return self
        self.primary = True
        self.file.unlink(missing_ok=True)
        return self

    def announce(self, server):
        assert self.primary
        tmp = self.file.with_suffix(".new")
        tmp.write_text(json.dumps({"port": server.server_port, "key": server.key}), encoding="ascii")
        tmp.replace(self.file)

    def reopen(self):
        # Only this machine's launcher can request a fresh, short-lived invitation.
        for _ in range(40):
            try:
                data = json.loads(self.file.read_text(encoding="ascii"))
                conn = http.client.HTTPConnection("127.0.0.1", int(data["port"]), timeout=.5)
                try:
                    origin = f"http://127.0.0.1:{conn.port}"
                    conn.request("POST", "/open", "{}", {"Content-Type": "application/json",
                                 "Origin": origin, "X-Liubai": data["key"]})
                    result = conn.getresponse()
                    if result.status == 200:
                        url = json.loads(result.read(1024))["url"]
                        if url.startswith(origin + "/lb-"):
                            return url
                finally:
                    conn.close()
            except (OSError, ValueError, KeyError, http.client.HTTPException):
                pass
            time.sleep(.1)
        raise RuntimeError("检测到另一个实例，但没有收到响应。请检查原工作台。")

    def __exit__(self, *_):
        try:
            if self.primary:
                self.file.unlink(missing_ok=True)
        finally:
            self.lock.close()
