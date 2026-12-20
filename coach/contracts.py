"""Typed, privacy-limited records. Times are monotonic seconds within a session."""
from dataclasses import dataclass, asdict
from math import isfinite
import re


SOURCES = {"replay", "clock", "user", "windows", "camera", "board", "board_sim"}
QUALITIES = {"ok", "covered", "dark", "multiple", "unknown", "disconnected"}
SENSORS = {"head_down", "head_turn", "idle", "reading", "phone_on_desk", "book",
           "phone_held", "phone_down", "eyes_closed", "nod", "away", "present",
           "unknown", "activity", "disconnect", "phone_visible", "phone_lost",
           "note_taking", "facing_screen"}
COMMANDS = {"start", "almost", "think", "later", "cancel", "pause", "resume",
            "rest", "return", "stop", "dnd_on", "dnd_off", "error", "helpful",
            "save", "forget", "preference_on", "preference_off", "allow", "disallow",
            "recovered", "reported_tired", "progress_removed", "finish", "demo_reset", "decline"}
FLAGS = {"hand", "moved", "down", "change", "pause", "self_reported", "stated",
         "foreground", "idle_change", "hold", "refresh"}
SAFE_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")


@dataclass(frozen=True)
class Observation:
    event_id: str
    session_id: str
    task_version: int
    at: float
    source: str
    kind: str
    duration: float = 0
    quality: str = "ok"
    signals: tuple[str, ...] = ()

    def valid(self):
        return (all(type(x) is str and SAFE_ID.fullmatch(x) for x in (self.event_id, self.session_id))
                and type(self.task_version) is int and self.task_version > 0
                and all(type(x) in (int, float) and 0 <= x <= 1e9 and isfinite(x)
                        for x in (self.at, self.duration))
                and type(self.source) is str and self.source in SOURCES
                and type(self.kind) is str and self.kind in SENSORS | COMMANDS | {"review"}
                and type(self.quality) is str and self.quality in QUALITIES
                and type(self.signals) is tuple and len(self.signals) <= len(FLAGS)
                and all(type(s) is str and s in FLAGS for s in self.signals))


@dataclass(frozen=True)
class Decision:
    event_id: str
    action: str
    reason: str
    evidence: tuple[str, ...]
    requires_consent: bool = False
    basis: str = "local_rule"


@dataclass(frozen=True)
class Execution:
    execution_id: str
    event_id: str
    at: float
    action: str
    channel: str
    level: int
    reminder_id: str | None


@dataclass(frozen=True)
class Feedback:
    event_id: str
    reminder_id: str | None
    response: str
    appropriate: bool | None
    next_at: float | None
    recovered: bool | None
    verification: str


@dataclass(frozen=True)
class Entry:
    observation: Observation
    decision: Decision
    execution: Execution
    feedback: Feedback | None = None

    def export(self, simulated):
        # All free-form task, bookmark and user text stays outside the record.
        return {"simulated": simulated, **asdict(self)}


@dataclass(frozen=True)
class Card:
    title: str
    detail: str
    kind: str = "quiet"
    tag: str = "保持安静"
