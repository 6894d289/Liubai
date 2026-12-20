"""Own the two independent opt-in sources and translate results to the existing session."""
from __future__ import annotations

from adapters.activity import Activity, WindowsProbe
from adapters.camera import CameraFeed, MESSAGES
from adapters.sources import CAMERA, WINDOWS
from coach.sensing import Tracker, PHONE_TEXT, POSE_TEXT


class Sensors:
    def __init__(self, session, *, feed_factory=None, probe_factory=None):
        if session.simulated:
            raise ValueError("回放不能访问设备")
        self.s = session
        self.feed_factory = feed_factory
        self.probe_factory = probe_factory
        self.feed = self.windows = None
        self.activity = Activity()
        self.tracker = Tracker()
        self.note = ""
        self.after = self.next_windows = 0.
        self.sightings = self.frames = self.grip_frames = 0
        self.longest_grip = 0.
        self.last_status = None
        self.rate = self.ms = 0
        self.last_packet = None
        self._logged_activity = None

    @property
    def active(self):
        return bool(self.feed or self.windows)

    @property
    def mode(self):
        return self.feed.mode if self.feed else ""

    @property
    def allowed(self):
        return not self.s.open or self.s.running

    def begin(self, at):
        """A new task may keep an explicitly opened camera, never a previous observation."""
        if self.mode == "sample":
            self.stop_camera()
        self.after = at
        self.tracker = Tracker(self.tracker.cal)
        self.activity = Activity()
        self._logged_activity = None
        if self.mode == "camera":
            self.s.enable_source("camera", True)
        if self.windows:
            self.s.enable_source("windows", True)

    def start_camera(self, mode, at):
        if not self.allowed or self.feed or mode not in {"camera", "sample"}:
            raise ValueError("请先停止当前输入，或恢复会话。")
        if mode == "sample" and (self.windows or self.s.open):
            raise ValueError("请先结束本轮并关闭活动统计，再进入公开样片。")
        self.note = ""
        self.after = at
        self.tracker = Tracker()
        self.sightings = self.frames = self.grip_frames = 0
        self.longest_grip = 0.
        self.last_status = None
        self.last_packet = self.rate = self.ms = None
        try:
            self.feed = (self.feed_factory or CameraFeed)(mode)
        except (OSError, RuntimeError):
            self.note = MESSAGES[5]
            self.last_status = 5
            return
        if self.s.running and mode == "camera":
            self.s.enable_source("camera", True)

    def start_windows(self):
        if not self.s.running or self.mode == "sample" or self.windows:
            raise ValueError("开始日常专注后，才能单独开启活动统计。")
        self.windows = (self.probe_factory or WindowsProbe)()
        self.activity = Activity()
        self.next_windows = 0.
        self.note = ""
        self._logged_activity = None
        self.s.enable_source("windows", True)

    def stop_windows(self):
        if self.windows:
            self.windows = None
            self.activity = Activity()
            self.s.enable_source("windows", False)
        self.note = ""

    def stop_camera(self):
        if self.feed:
            feed, self.feed = self.feed, None
            if feed.mode == "camera":
                self.s.enable_source("camera", False)
            self.tracker = Tracker()
            self.last_packet = None
            feed.close()
        self.note = ""

    def close(self):
        self.stop_windows()
        self.stop_camera()

    def _windows_tick(self, now):
        if not self.windows or now < self.next_windows:
            return
        if not self.s.running or "windows" not in self.s.sources_enabled:
            self.stop_windows()
            return
        self.next_windows = now+5
        try:
            idle, group = self.windows.read()
        except OSError:
            self.stop_windows()
            self.note = "无法读取活动统计，该项已关闭。"
            return
        self.activity.update(now, idle, group)
        idle_now = idle is not None and idle >= 60
        # The raw group, idle duration and executable path never enter the event log.
        key = (self.activity.group, idle_now)
        if key != self._logged_activity:
            self.s.observe(WINDOWS.make(self.s, "idle" if idle_now else "activity",
                                       signals=("foreground",)))
            self._logged_activity = key

    def consume(self, packet, now):
        if not self.feed or packet.at < self.after or now < packet.at:
            return False
        if self.mode != "sample" and now-packet.at > 1.25:
            return False
        if self.last_packet is not None and packet.at <= self.last_packet:
            return False
        self.last_packet = packet.at
        self.rate, self.ms = packet.fps, packet.ms
        self.frames += 1
        self.sightings += int(bool(packet.facts.phone))
        t = packet.media_time if self.mode == "sample" else packet.at
        cues = self.tracker.process(packet.facts, t, self.activity.break_signals(now))
        self.grip_frames += int(self.tracker.phone == "held")
        if self.tracker.phone == "held":
            self.longest_grip = max(self.longest_grip, t-self.tracker.held_since)
        if self.mode != "camera" or not self.s.running or "camera" not in self.s.sources_enabled:
            return True
        elapsed = max(0., self.s.now - (now-packet.at))
        self.s.last_camera_at = elapsed
        for cue in cues:
            self.s.observe(CAMERA.make(self.s, cue.kind, at=elapsed,
                           duration=min(elapsed, cue.duration), quality=cue.quality, signals=cue.signals))
        return True

    def poll(self, now):
        """Return at most one live preview to the requesting panel. Never cache it here."""
        if not self.allowed:
            self.close()
            return None
        self._windows_tick(now)
        if self.feed is None:
            return None
        if self.s.running and "camera" not in self.s.sources_enabled:
            self.stop_camera()
            return None
        packet, status = self.feed.poll()
        if status:
            self.stop_camera()
            self.last_status = status
            if status == 10:
                self.note = (f"公开样片已结束。共 {self.frames} 帧，检出手机 {self.sightings} 帧，"
                             f"手持候选 {self.grip_frames} 帧。未接入日常会话。")
            else:
                self.note = MESSAGES.get(status, MESSAGES[8])
            return None
        if packet and self.consume(packet, now):
            return packet
        return None

    def description(self):
        if not self.feed:
            return "摄像头关闭"
        if not self.frames:
            return "正在加载本地模型"
        return f"{POSE_TEXT[self.tracker.pose]}  ·  {PHONE_TEXT[self.tracker.phone]}"
