"""Private pipe fixture for Web QA. There is no real device factory in this process."""
from __future__ import annotations

from contextlib import contextmanager
from functools import partial
import json
import multiprocessing as mp
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
import zlib

from adapters import camera
from adapters.vision import Frame, Box
from app.sensors import Sensors
from app.web.__main__ import options
from app.web.service import Service
from app.web.smoke import disabled
from tools.vision_check import SCENES, image, verified


def synthetic_png():
    def part(kind, data):
        return struct.pack(">I", len(data))+kind+data+struct.pack(">I", zlib.crc32(kind+data))
    rows = b"".join(b"\0"+bytes([43, 66, 98] if n%30 else [69, 89, 121])*320 for n in range(180))
    return (b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">2I5B", 320, 180, 8, 2, 0, 0, 0))
            + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b""))


class SyntheticFeed:
    mode = "camera"

    def __init__(self, stats):
        self.stats, self.next, self.show = stats, time.monotonic(), False
        self.png = synthetic_png()
        self.stats["starts"] += 1
        self.stats["pitch"] = 5

    def poll(self):
        now = time.monotonic()
        if now < self.next:
            return None, 0
        self.next += .25
        self.stats["encoded"] += int(self.show)
        facts = Frame(faces=1, pose=(0., self.stats["pitch"]), phone=Box(.2,.22,.16,.44))
        return camera.Packet(now-.005, facts, 5, 4., self.png if self.show else None), 0

    def preview(self, enabled):
        self.show = enabled
        self.stats["switches"].append(enabled)

    def close(self):
        self.stats["closes"] += 1


@contextmanager
def stills(counts, cv, mode):
    """Replay verified stills on the 60-second SCENES timeline."""
    assert mode == "camera"
    start, last, pixels = time.monotonic(), None, None

    def read():
        nonlocal last, pixels
        tick = (time.monotonic()-start) % 60
        name = next(name for t, name in SCENES if tick < t)
        if name != last:
            pixels = image(cv, name)
            last = name
        counts[0] += 1
        return True, pixels
    yield SimpleNamespace(read=read)


def safe_worker(source, counts, trace, mode, out, halt, show, status, slow=None):
    # This must also hold in the Windows spawned interpreter.
    counts[7]=time.perf_counter()
    import cv2
    counts[8]=time.perf_counter()
    if mode == "sample":
        original_put, original_capture = camera._sample_put, cv2.VideoCapture

        def restrict(path, *args):
            if not isinstance(path, str) or Path(path) != camera.public_sample():
                disabled()
            counts[9]=time.perf_counter()
            return original_capture(path, *args)

        def record(out, packet, halt, parent):
            if packet is not None:
                k = int(trace[0])+1
                assert 0 < k <= 45
                if k==1:
                    counts[10]=time.perf_counter()
                trace[k] = packet.media_time
                trace[0] = k
            return original_put(out, packet, halt, parent)

        with patch.object(cv2, "VideoCapture", restrict), patch.object(camera, "_sample_put", record):
            camera._worker("sample", out, halt, show, status)
        return

    assert source == "stills" and mode == "camera"
    encode, target = camera.preview_png, camera.analysis_interval
    system_sample = camera.system_sample

    def observe_system():
        # Preserve the worker's own last sample. The 5 s external poll may miss
        # a short excursion. Never add reads, modify inputs or intercept blocked().
        actual = system_sample()
        available, commit = actual[0]["available_mib"], actual[0]["commit_pct"]
        counts[12:14] = [available, commit]
        counts[14] = min(counts[14], available) if counts[11] else available
        counts[15] = max(counts[15], commit)
        counts[11] += 1
        return actual

    def monitor(cv, pixels):
        counts[5] += 1
        return encode(cv, pixels)

    def rate(facts, previous_phone, slow):
        interval, now = target(facts, previous_phone, slow), time.monotonic()
        if slow and not counts[2]:
            counts[1] += 1
            counts[2] = now
        if not slow and counts[2]:
            counts[3] += now-counts[2]
            counts[2] = 0
        counts[4] = 1 / interval
        return interval

    with (patch.object(cv2, "VideoCapture", disabled), patch.object(camera, "capture", partial(stills, counts)),
          patch.object(camera, "system_sample", observe_system),
          patch.object(camera, "analysis_interval", rate),
          patch.object(camera, "preview_png", monitor)):
        camera._worker("camera", out, halt, show, status, slow)


class Fixture:
    def __init__(self, source):
        self.source = source
        self.stats = dict(starts=0, closes=0, switches=[], pitch=5, encoded=0, reads=0,
                          probe_opens=0, active_pid=None, camera=False, activity=False, consumed=0)
        ctx = mp.get_context("spawn")
        self.counts = ctx.Array("d", 16, lock=False)
        self.trace = ctx.Array("d", 46, lock=False)
        self.received = []
        if source == "stills":
            for _, name in SCENES:
                verified(name)

    def probe(self):
        if self.source != "synthetic":
            disabled()
        self.stats["probe_opens"] += 1

        def read():
            self.stats["reads"] += 1
            return 88, "开发"
        return SimpleNamespace(read=read)

    def feed(self, mode):
        if mode == "camera" and self.source == "synthetic":
            return SyntheticFeed(self.stats)
        if mode != "sample" and self.source != "stills":
            disabled()
        if mode == "sample":
            self.trace[0] = 0
            self.received.clear()
            self.counts[6:11]=[time.perf_counter(),0.,0.,0.,0.]
        self.stats["starts"] += 1
        with patch.object(camera, "_worker", partial(safe_worker, self.source, self.counts, self.trace)):
            feed = camera.CameraFeed(mode, adaptive=mode=="camera")
        self.stats["active_pid"] = feed.process.pid
        close, preview = feed.close, feed.preview

        def release():
            close()
            self.stats["active_pid"] = None
            self.stats["closes"] += 1
            if self.counts[2]:
                self.counts[3] += time.monotonic()-self.counts[2]
                self.counts[2] = 0

        def switch(value):
            self.stats["switches"].append(value)
            preview(value)

        feed.close, feed.preview = release, switch
        return feed

    def report(self):
        a = self.counts
        times={key:round(a[i]-a[6],4) if a[i] else None for i,key in
               enumerate(("worker","opencv","video","first_packet"),7)} if a[6] else {}
        return dict(**self.stats, source=self.source, children=len(mp.active_children()),
                    sample_startup_s=times,
                    worker_system=(dict(samples=int(a[11]), last_available_mib=a[12], last_commit_pct=a[13],
                                        minimum_available_mib=a[14], peak_commit_pct=a[15]) if a[11] else None),
                    inferred=[[j, self.trace[j]] for j in range(1,int(self.trace[0])+1)],
                    received=self.received, source_reads=int(a[0]), reductions=int(a[1]), target_hz=a[4],
                    reduced_s=round(a[3]+(time.monotonic()-a[2] if a[2] else 0),3), preview_encodes=int(a[5]))


def reply(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"))+"\n")
    sys.stdout.flush()


def run(config, commands):
    mode = options(config["flags"])
    assert mode != "smoke"
    fx = Fixture(config["source"])
    consume = Sensors.consume
    start_camera = Sensors.start_camera

    def begin(sensors, mode, at):
        start_camera(sensors, mode, at)
        if fx.source=="stills" and mode=="camera" and sensors.feed:
            # Fixed phone placement for the public stills.
            sensors.tracker.cal.set_dock(.51, .81)

    def recorder(sensors, packet, now):
        accepted = consume(sensors, packet, now)
        if accepted and sensors.mode == "sample":
            fx.received.append([sensors.frames, packet.media_time])
        elif accepted and packet.facts is not None:
            fx.stats["consumed"] += 1
        return accepted

    label = {"synthetic":"合成测试帧", "stills":"已校验公开图片", "blocked":"本机摄像头"}[fx.source]
    # Temporary folder is made here, never selected by a URL or a caller-supplied path.
    with (tempfile.TemporaryDirectory(prefix="lb-isolated-") as tmp,
          patch("app.sensors.WindowsProbe", disabled), patch("app.sensors.CameraFeed", disabled),
          patch.object(Sensors, "consume", recorder), patch.object(Sensors, "start_camera", begin)):
        def start():
            return Service(tmp, mode, feed_factory=fx.feed, probe_factory=fx.probe, source_label=label)
        app = start().__enter__()
        try:
            reply(dict(url=app.server.invite(), pid=os.getpid(), port=app.port))
            for command in commands:
                op=command.strip()
                if op == "finish":
                    break
                if op == "state":
                    reply(json.loads(app.bridge.latest.state))
                elif op == "restart":
                    app.close()
                    app=start().__enter__()
                    reply(dict(url=app.server.invite(), port=app.port))
                elif op == "invite":
                    reply(dict(url=app.server.invite()))
                elif op in ("screen","writing"):
                    fx.stats["pitch"] = 5 if op=="screen" else 32
                    reply({})
                elif op == "stats":
                    reply(dict(**fx.report(), owner=app.owner.is_alive(), tk="tkinter" in sys.modules,
                               files=sum(1 for _ in Path(tmp).iterdir())))
                else:
                    raise ValueError("invalid QA operation")
        finally:
            app.close()
        assert not app.owner.is_alive() and not app.http.is_alive() and not mp.active_children()
        reply(dict(**fx.report(), owner=False, http=False, tk="tkinter" in sys.modules,
                   files=sum(1 for _ in Path(tmp).iterdir())))


if __name__ == "__main__":
    mp.freeze_support()
    if sys.stdin.isatty() or sys.stdout.isatty():
        raise SystemExit("仅供隔离 QA 驱动通过管道调用。")
    # On Windows the spawned interpreter and native libraries inspect their standard
    # handles before vision starts. A blocking ReadFile on the same inherited pipe
    # can stall them until the QA driver asks for another status. Give descendants
    # a null standard input. Only this test driver keeps the private command channel.
    import ctypes
    import msvcrt
    with os.fdopen(os.dup(sys.stdin.fileno()),"r",encoding="utf8") as commands:
        with open(os.devnull,"rb") as empty:
            os.dup2(empty.fileno(),sys.stdin.fileno())
            handle=msvcrt.get_osfhandle(sys.stdin.fileno())
            if not ctypes.windll.kernel32.SetStdHandle(-10,ctypes.c_void_p(handle)):
                raise ctypes.WinError()
        run(json.loads(commands.readline()),commands)
