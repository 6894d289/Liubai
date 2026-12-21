"""Interpret transient, normalized MediaPipe results. No storage and no identity model."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
from math import dist
from statistics import median

from adapters.vision import Box, Frame


def analysis_ttl(interval):
    """Time to receive two scheduled analyses plus inference and delivery jitter."""
    return max(1.25, 2 * interval + .5)


@dataclass(frozen=True)
class Cue:
    kind: str
    duration: float = 0
    signals: tuple[str, ...] = ()
    quality: str = "ok"


@dataclass
class Calibration:
    """Valid only for this camera position and open session."""
    screen: tuple[float, float] | None = None
    notebook: tuple[float, float] | None = None
    dock: Box | None = None

    def direction(self, pose):
        centers = [(self.screen or (0., 5.), "front")]
        if self.notebook:
            centers.append((self.notebook, "writing"))
        center, tag = min(centers, key=lambda item: dist(item[0], pose))
        if dist(center, pose) <= 12:
            return tag
        yaw, pitch = centers[0][0]
        if abs(pose[0]-yaw) >= 23:
            return "turned"
        if pose[1]-pitch >= 13:
            return "down"
        return "front"

    def set_dock(self, x, y):
        if not (0 <= x <= 1 and 0 <= y <= 1):
            raise ValueError("请在画面内点选位置")
        self.dock = Box(max(0, min(.72, x-.14)), max(0, min(.76, y-.12)), .28, .24)


POSE_TEXT = {"waiting":"等待画面", "front":"在座", "writing":"写字姿势", "turned":"转头",
             "down":"低头", "away":"未见人在座", "covered":"人脸不清", "dark":"光线过暗",
             "multiple":"多人入镜", "unknown":"无法判断", "disconnected":"连接中断"}
PHONE_TEXT = {"none":"未见手机", "unclear":"手持未确认", "checking":"核对手持",
              "held":"手持候选", "dock":"已在放置区", "book":"看到书本", "unknown":"手机状态未知"}


class Tracker:
    """Emit transitions, not a log of every frame. Delays use capture time, never frame count."""

    def __init__(self, calibration=None):
        self.cal = calibration or Calibration()
        self.history = deque(maxlen=12)
        self.interval = .25
        self.at = self.empty_at = None
        self.pose = "waiting"
        self.pose_candidate = None
        self.pose_since = 0.
        self.phone = "none"
        self.hands = 0
        self.last_grip = False
        self.last_book = None
        self._clear_motion()
        self._clear_phone()

    def _clear_motion(self):
        self.closing = self.nodding = None
        self.blink_sent = False
        self.was_level = False

    def _clear_phone(self):
        self.held_since = self.last_contact = self.last_emit = None
        self.previous = self.anchor = self.stationary_at = None
        self.moved_at = None

    def calibrate(self, name, now):
        if name not in ("screen", "notebook"):
            raise ValueError("未知姿势")
        # The moving window must still contain three real measurements between ticks.
        window = max(1.6, 3 * self.interval + .5)
        points = [pt for ts, pt in self.history if 0 <= now-ts <= window]
        if len(points) < 3 or self.at is None or not 0 <= now-self.at <= max(.9, self.interval + .5):
            raise ValueError("请保持单人入镜、面部清晰，等待连续 3 次姿势采样后再试。")
        center = tuple(round(median(vals), 1) for vals in zip(*points))
        if max(dist(center, pt) for pt in points) > 7:
            raise ValueError("姿势变化较大，请保持稳定后再试。")
        other = self.cal.screen if name == "notebook" else self.cal.notebook
        if other and dist(center, other) < 6:
            raise ValueError("与另一姿势太接近，请调整角度再试。")
        setattr(self.cal, name, center)
        self._clear_motion()
        self.history.clear()

    def _unknown(self, key, now):
        self.history.clear()
        self._clear_motion()
        self._clear_phone()
        self.phone = "unknown"
        self.pose_candidate = None
        if self.pose == key:
            return []
        self.pose = key
        if key == "away":
            return [Cue("away", max(0, now-self.empty_at))]
        return [Cue("unknown", quality=key)]

    def _pose_events(self, frame, now, signals):
        pose = self.cal.direction(frame.pose)
        cues = []
        if self.pose not in ("front", "writing", "turned", "down"):
            self.pose = "front"
            cues.append(Cue("present"))
        if self.pose_candidate != pose:
            self.pose_candidate, self.pose_since = pose, now
        if pose != self.pose and now-self.pose_since >= .50:
            self.pose = pose
            cues.append(Cue(dict(turned="head_turn", down="head_down",
                                 writing="note_taking", front="facing_screen")[pose],
                            now-self.pose_since))
        # A single downward glance is never a nod. Require an observed return.
        pitch = frame.pose[1] - (self.cal.screen or (0, 5))[1]
        if pose in ("writing", "turned"):
            self._clear_motion()
            return cues
        if pitch < 6:
            if self.nodding is not None and .45 <= now-self.nodding <= 1.8:
                cues.append(Cue("nod", now-self.nodding, signals))
            self.nodding = None
            self.was_level = True
        elif pitch >= 16 and self.was_level:
            self.nodding = now
            self.was_level = False
        if not frame.closed or pose == "down":
            self.closing, self.blink_sent = None, False
        elif self.closing is None:
            self.closing = now
        elif not self.blink_sent and now-self.closing >= 1.5:
            cues.append(Cue("eyes_closed", now-self.closing, signals))
            self.blink_sent = True
        return cues

    def _phone_events(self, frame, now, max_gap):
        box = frame.phone
        old = self.phone
        events = []
        if frame.book and not box:
            self.last_book = now
        # A book closing near the hands can yield a weak phone box in the zoomed
        # view. Let that conflict clear, unless a confident phone is visible.
        conflict = (box and frame.local_check and box.score < .58
                    and self.last_book is not None and now-self.last_book <= 2.5)
        # Occlusion breaks continuity. The absence of a box does not prove a return.
        # A longer scheduled wait is valid only if this frame confirms contact.
        contact = box and frame.contact and not frame.ambiguous and not conflict
        if self.last_contact is not None and now-self.last_contact > (max_gap if contact else .8):
            if self.last_emit is not None:
                events.append(Cue("phone_lost"))
            self.held_since = self.last_contact = self.last_emit = None
        if not box or frame.ambiguous or conflict:
            self.anchor = self.stationary_at = self.previous = None
            self.phone = "unclear" if box else ("book" if frame.book else "none")
            if self.phone == "book" and old != self.phone:
                events.append(Cue("book"))
            if box and old != "unclear":
                events.append(Cue("phone_visible"))
            return events
        pos = box.center
        if self.previous is not None and dist(self.previous, pos) > .24:
            if self.last_emit is not None:
                events.append(Cue("phone_lost"))
            self._clear_phone()
        if self.anchor is None or dist(self.anchor, pos) > .038:
            if self.anchor is not None:
                self.moved_at = now
            self.anchor, self.stationary_at = pos, now
        self.previous = pos
        dock = self.cal.dock
        if dock and dock.contains(*pos):
            # A vertical phone with a hidden hand may still be held inside the zone.
            uncertain = frame.contact or (frame.upright and not frame.hands)
            if uncertain:
                self.stationary_at = now
            if not uncertain and now-self.stationary_at >= 1:
                self.phone = "dock"
                if old != "dock":
                    events.append(Cue("phone_down" if self.last_grip else "phone_on_desk"))
                    self.last_grip = False
                self.held_since = self.last_contact = self.last_emit = None
            else:
                self.phone = "unclear"
            return events
        raised = bool(dock and pos[1] < dock.y)
        moved = self.moved_at is not None and now-self.moved_at <= 1.4
        # A phone on a desk or a visible phone alone is insufficient.
        supported = (raised or moved or (frame.upright and pos[1] <= .80)
                     or self.held_since is not None)
        if not frame.contact or not supported:
            self.phone = "unclear"
            if old != "unclear":
                events.append(Cue("phone_visible"))
            return events
        if self.held_since is None:
            self.held_since = now
        self.last_contact = now
        duration = now-self.held_since
        self.phone = "checking" if duration < .5 else "held"
        if self.phone == "held" and (self.last_emit is None or now-self.last_emit >= .45):
            self.last_emit = now
            self.last_grip = True
            flags = ["hand"]
            if moved or raised:
                flags.append("moved")
            if self.pose in ("down", "writing"):
                flags.append("down")
            events.append(Cue("phone_held", duration, tuple(flags)))
        return events

    def process(self, frame: Frame, now, signals=(), *, interval=.25):
        if self.at is not None and now <= self.at:
            return []
        gaps = []
        # The previous frame scheduled this one. A slower next interval cannot
        # retroactively cover a dropped frame or a loss of hand contact.
        max_gap = max(.8, self.interval + .4)
        contact_gap = max_gap if self.last_contact == self.at else .8
        self.interval = interval
        if self.at is not None and now-self.at > max_gap:
            if self.last_emit is not None:
                gaps.append(Cue("phone_lost"))
            self._clear_motion()
            self._clear_phone()
            self.history.clear()
            self.pose_candidate = self.empty_at = None
        self.at = now
        self.hands = frame.hands
        if frame.quality != "ok" or frame.faces > 1 or frame.people > 1:
            self.empty_at = None
            return gaps+self._unknown("multiple" if max(frame.faces, frame.people)>1
                                      else frame.quality, now)
        if frame.faces != 1 or frame.pose is None:
            if frame.people or frame.hands or frame.phone:
                self.empty_at = None
            elif self.empty_at is None:
                self.empty_at = now
            if self.empty_at is not None and now-self.empty_at >= 4:
                return gaps+self._unknown("away", now)
            return gaps+self._unknown("covered", now)
        self.empty_at = None
        self.history.append((now, frame.pose))
        events = self._pose_events(frame, now, signals)
        return gaps+events+self._phone_events(frame, now, contact_gap)
