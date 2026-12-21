"""Five-second telemetry for our own processes. Chrome is measured separately in QA."""
from __future__ import annotations

from collections import deque
import ctypes as ct
import os
from statistics import fmean
import time

from adapters.camera import MemoryGuard
from tools.baseline import sample
from tools.camera_baseline import process_mib

# Soft limits include both the Web backend and the vision worker.
LIMITS = {"idle": (1, 100), "background": (8, 550), "full": (12, 650)}
EFFECTS = ("正常", "暂停图表", "暂停图表，实时视觉分析降至 0.5 FPS", "保护停采，须手动重开")


def process_seconds(handle):
    """Return total kernel and user CPU time in seconds."""
    creation, end, kernel, user = (ct.c_uint64() for _ in range(4))
    if not ct.windll.kernel32.GetProcessTimes(ct.c_void_p(handle), ct.byref(creation),
            ct.byref(end), ct.byref(kernel), ct.byref(user)):
        raise ct.WinError()
    return (kernel.value + user.value) / 10_000_000.


def measure(feed):
    parts = [("backend", -1, os.getpid())]
    process = getattr(feed, "process", None)
    if process is not None and process.is_alive():
        parts.append(("vision", process.sentinel, process.pid))
    system, idle, total = sample()
    out = {}
    for key, handle, pid in parts:
        out[key] = dict(pid=pid, seconds=process_seconds(handle), **process_mib(handle))
    return dict(at=time.monotonic(), system=system, idle=idle, total=total, parts=out)


def delta(current, previous):
    """A newly spawned vision process has zero accumulated CPU at the prior sample."""
    dt = current["at"] - previous["at"] if previous else 0.
    rows = {}
    for key, values in current["parts"].items():
        last = previous["parts"].get(key) if previous else None
        initial = last["seconds"] if last and last["pid"] == values["pid"] else 0.
        cpu = 100 * max(0, values["seconds"] - initial) / dt / (os.cpu_count() or 1) if dt > 0 else None
        rows[key] = dict(cpu=cpu, ws=values["private_ws_mib"], private=values["private_mib"])
    return dict(cpu=sum(p["cpu"] for p in rows.values()) if dt > 0 else None,
                ws=round(sum(p["ws"] for p in rows.values()), 2), parts=rows, **current["system"])


class Budget:
    """Keep the requested tier fixed while we shed work. A protection stop is latched."""
    def __init__(self, now):
        self.guard = MemoryGuard()
        self.requested = "idle"
        self.level = 0
        self.since = now
        self.reason = ""
        self.events = deque(maxlen=40)
        self.values = deque(maxlen=24)
        self.warning = False
        self.reset_window(now)

    def reset_window(self, now):
        self.window = self.stable = self.observe_since = now
        self.peak = self.high = 0
        self.values.clear()
        self.avg = None

    def transition(self, now, level, reason):
        self.events.append(dict(at=round(now, 2), before=self.level, level=level, reason=reason,
                                duration=round(now-self.since, 2), request=self.requested,
                                peak=self.peak, effect=EFFECTS[level]))
        self.since, self.level, self.reason = now, level, reason
        self.stable = self.observe_since = now

    def request(self, mode, now, *, restart=False):
        if mode not in LIMITS:
            raise ValueError("无效资源档位")
        if not restart and (self.requested == mode or self.level == 3):
            return
        if restart:
            self.guard.reset()
        if self.level:
            self.transition(now, 0, "手动切换负载")
        self.requested = mode
        # The first interval in the new tier begins at the explicit mode change.
        self.since = now
        self.reason = ""
        self.reset_window(now)

    def protect(self, now, reason):
        if self.level < 3:
            self.transition(now, 3, reason)

    def update(self, now, row, visual):
        self.warning = MemoryGuard.warning(row)
        # Worker has its own independent guard, including during model startup.
        if visual and self.guard.blocked(now, row):
            self.protect(now, "系统余量不足")
            return
        if not visual:
            self.guard.reset()
        if self.level == 3:
            return
        cpu, mem = LIMITS[self.requested]
        self.peak = max(self.peak, row["ws"])
        self.high = self.high + 1 if row["ws"] > mem else 0
        value = row["cpu"]
        if self.values and now - self.values[-1][0] > MemoryGuard.MAX_SAMPLE_GAP:
            # Suspend and delayed samples never count as one minute of safe operation.
            self.values.clear()
            self.high = int(row["ws"] > mem)
            self.stable = self.window = self.observe_since = now
        self.values.append((now, value))
        while self.values and self.values[0][0] <= now - 60:
            self.values.popleft()
        cpus = [v for _, v in self.values if v is not None]
        self.avg = fmean(cpus) if now - self.window >= 60 and len(cpus) >= 11 else None
        hot = self.high >= 3 or (self.avg is not None and self.avg > cpu)
        # Only the system memory guard can shut off a user-authorized camera.
        if hot and self.level < 2 and (not self.level or now - self.observe_since >= 60):
            self.transition(now, self.level + 1,
                            "私有工作集连续 3 次超限" if self.high >= 3 else "近 60 秒 CPU 超限")
            return
        if self.warning or value is None or value > cpu or row["ws"] > mem:
            self.stable = now
        if self.level and not hot and now-self.stable >= 60:
            self.transition(now, self.level - 1, "连续 60 秒恢复安全")

    def info(self, now):
        return dict(requested=self.requested, level=self.level, reason=self.reason,
                    effect=EFFECTS[self.level], warning=self.warning, peak=self.peak,
                    average=self.avg, stable=int(now-self.stable), duration=int(now-self.since),
                    events=list(self.events)[-6:])


class Meter:
    def __init__(self, now, read=measure):
        self.budget = Budget(now)
        self.read = read
        self.previous = self.row = None
        self.next_at = now
        self.history = deque(maxlen=60)
        self.last_count = self.last_feed = self.last_at = self.fps = None

    def poll(self, now, sensors, trend):
        if now < self.next_at:
            return False
        self.next_at = now + 5
        if sensors.feed is not self.last_feed:
            self.budget.guard.reset()
        try:
            raw = self.read(sensors.feed)
            self.row = delta(raw, self.previous)
            self.previous = raw
        except (OSError, ValueError):
            self.row = self.previous = None
            self.budget.guard.reset()
            self.budget.stable = now
            return True
        # CPU is an interval, memory a point. Do not charge the previous tier's work
        # to a newly requested tier, even if it changed between two meter ticks.
        sample_row = self.row
        if self.last_at is not None and self.last_at < self.budget.window:
            sample_row = self.row | {"cpu": None}
        self.budget.update(now, sample_row, sensors.feed is not None)
        if sensors.feed is not None and self.last_feed is sensors.feed and now > self.last_at:
            self.fps = round((sensors.frames-self.last_count)/(now-self.last_at), 2)
        else:
            self.fps = None
        self.last_count, self.last_feed, self.last_at = sensors.frames, sensors.feed, now
        if trend and not self.budget.level:
            self.history.append((self.row["cpu"], self.row["ws"]))
        return True

    def info(self, now, sensors, trend):
        fps = self.fps if sensors.feed is self.last_feed else None
        if fps is None and sensors.feed and sensors.frames > 1:
            fps = sensors.rate
        return dict(**self.budget.info(now), sample=self.row, same_source=sensors.feed is self.last_feed,
                    fps=fps if sensors.feed else None,
                    trend=list(self.history) if trend and not self.budget.level else [])
