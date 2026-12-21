"""MiniCPM review contract. No credentials in requests, fixtures or application logs.

A result is data, never executable text. A local owner must explicitly grant
each phone review. The default desktop and ordinary replays stay offline.
"""
from dataclasses import dataclass, field
import json
import math
import os
import re
from typing import Mapping


MODEL = "MiniCPM-V-4.7-1B"
PAPER_MODELS = ("MiniCPM-OCR", "MiniCPM-V-4.7-35B-A3B")
REVIEW_SECONDS = 8
ACTIONS = frozenset({"ask", "wait", "offer_bookmark", "suggest_break"})
CODE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
FIELDS = {"event_id", "action", "evidence", "message", "needs_confirmation"}


def key_available():
    # Only return a bit. Never enumerate, print or prefix a credential.
    return any(bool(os.environ.get(k, "").strip()) for k in
               ("MAP_API_KEY", "MODELBEST_API_KEY", "MINICPM_API_KEY"))


@dataclass(frozen=True)
class Suggestion:
    event_id: str
    action: str
    evidence: tuple[str, ...]
    message: str
    needs_confirmation: bool

    @classmethod
    def parse(cls, payload, event_id, allowed_evidence):
        if type(payload) is not dict or set(payload) != FIELDS:
            raise ValueError("invalid_schema")
        action, evidence = payload["action"], payload["evidence"]
        message, confirm = payload["message"], payload["needs_confirmation"]
        if not CODE.fullmatch(event_id) or payload["event_id"] != event_id:
            raise ValueError("wrong_event")
        if type(action) is not str or action not in ACTIONS:
            raise ValueError("unrecognized_action")
        if (type(evidence) is not list or not 1 <= len(evidence) <= 4 or
                not all(type(x) is str and x in allowed_evidence for x in evidence)
                or event_id not in evidence or len(set(evidence)) != len(evidence)):
            raise ValueError("unknown_evidence")
        if (type(message) is not str or not 0 < len(message.strip()) <= 80
                or len(message) > 80 or not message.isprintable()):
            raise ValueError("invalid_message")
        if type(confirm) is not bool or confirm != (action != "wait"):
            raise ValueError("invalid_confirmation")
        return cls(event_id, action, tuple(evidence), message, confirm)


@dataclass(frozen=True)
class PaperReading:
    """An unconfirmed reading. Missing fields stay empty, never infer an action."""
    table: str
    column: str
    unit: str

    @classmethod
    def parse(cls, payload, event_id):
        if (type(payload) is not dict or set(payload) != {"event_id", "table", "column", "unit"}
                or payload["event_id"] != event_id):
            raise ValueError("invalid_paper")
        fields = [payload[key] for key in ("table", "column", "unit")]
        if any(type(v) is not str or len(v) > 96 or not v.isprintable() for v in fields):
            raise ValueError("invalid_field")
        return cls(*(v.strip() for v in fields))


@dataclass(frozen=True)
class Ticket:
    session: str
    revision: int
    event: str
    epoch: int
    sent: float


@dataclass(frozen=True)
class PhoneContext:
    """The two fields explicitly approved for a single text-only review."""
    task: str = field(repr=False)
    agreement: str = field(repr=False)
    shadow: bool = False

    def __post_init__(self):
        if type(self.shadow) is not bool or any(
                type(v) is not str or not v.strip() or len(v) > 120 or not v.isprintable()
                for v in (self.task, self.agreement)):
            raise ValueError("复核摘要或约定无效")


def paper_facts(facts):
    """Validate the same three observations in the D5 experiment and live reviews."""
    if type(facts) is not dict or set(facts) != {"phone_in_hand", "paper_visible", "paper_detail"}:
        raise ValueError("invalid fact fields")
    hand, paper, detail = (facts[k] for k in ("phone_in_hand", "paper_visible", "paper_detail"))
    if (any(v is not None and type(v) is not bool for v in (hand, paper))
            or type(detail) is not str or not 1 <= len(detail) <= 96 or not detail.isprintable()
            or not re.search(r"[\u4e00-\u9fff]", detail)
            or (paper is False) != (detail.strip() == "无")
            or (paper is None) != (detail.strip() == "不确定")):
        raise ValueError("invalid fact values")
    return hand, paper


def contrast_result(value, event_id):
    """Only a decision crosses the wire. Bind it to the local ticket, never to model text."""
    if (type(value) is not dict or set(value) != {"action"}
            or value["action"] not in ("ask", "wait", "uncertain")):
        raise ValueError("invalid_contrast")
    action = value["action"]
    if action == "uncertain":
        return action, None
    payload = dict(event_id=event_id, action=action, evidence=[event_id],
                   needs_confirmation=action == "ask",
                   message="这次需要继续吗？" if action == "ask" else "先等待。")
    return action, payload


class ReviewGate:
    """One outstanding review, max. 8 s. Local policy still has final say."""
    def __init__(self):
        self.authorized = False
        self.connected = False
        self.pending = None
        self.phone = None
        self.stop = None
        self.epoch = 0
        self.status = "not_requested"

    def invalidate(self):
        if self.stop is not None:
            self.stop.set()
            self.stop = None
        if self.phone is not None:
            self.phone = None
            self.authorized = False
        if self.pending:
            self.status = "invalidated"
        self.epoch += 1
        self.pending = None

    def configure(self, *, authorized, connected):
        self.invalidate()
        self.authorized = authorized is True
        self.connected = connected is True

    def begin(self, session, revision, event, now):
        if not (self.authorized and self.connected and math.isfinite(now)):
            return None
        if self.pending:
            if now < self.pending.sent + REVIEW_SECONDS:
                return None
            self.invalidate()
            if not self.authorized:
                return None
        self.epoch += 1
        self.pending = Ticket(session, revision, event, self.epoch, now)
        self.status = "in_flight"
        return self.pending

    def consume(self, ticket, session, revision, now) -> bool:
        if (not ticket or ticket != self.pending or not self.connected or not self.authorized):
            self.status = "stale_or_revoked"
            return False
        self.invalidate()
        if (session, revision) != (ticket.session, ticket.revision):
            self.status = "wrong_task"
            return False
        if not 0 <= now - ticket.sent < REVIEW_SECONDS:
            self.status = "timeout"
            return False
        return True

    def finish(self, ticket, payload, session, revision, now, *, paper=False):
        if not self.consume(ticket, session, revision, now):
            return None
        try:
            value = (PaperReading.parse(payload, ticket.event) if paper
                     else Suggestion.parse(payload, ticket.event, {ticket.event}))
            self.status = "valid"
            return value
        except (ValueError, TypeError):
            self.status = "invalid_response"
            return None


def demo_contract():
    """Only synthetic evidence. No transport and no user-supplied goal text."""
    case = dict(task="核对示例报告的表格", event_id="demo-001", kind="phone_held",
                duration=12, quality="ok", permit_seconds_left=0)
    payload = dict(event_id=case["event_id"], action="ask", evidence=[case["event_id"]],
                   message="资料查完了吗？", needs_confirmation=True)
    valid = Suggestion.parse(payload, case["event_id"], {case["event_id"]})
    rejected = []
    for invalid in ({"event_id": "other"}, {"evidence": ["missing"]},
                    {"action": "run_command"}, {"needs_confirmation": False},
                    {"unexpected": False}, {"message": ""}):
        try:
            Suggestion.parse(payload | invalid, case["event_id"], {case["event_id"]})
        except ValueError as err:
            rejected.append(str(err))
    if len(rejected) != 6:
        raise RuntimeError("invalid synthetic payload accepted")
    return {"mode": "模拟 · 手写响应的格式校验", "network_calls": 0, "model_calls": 0,
            "input": case, "valid": valid.__dict__, "rejections": rejected}


if __name__ == "__main__":
    print(json.dumps(demo_contract(), ensure_ascii=False, indent=2))
