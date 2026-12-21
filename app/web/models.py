"""One asynchronous 35B decision per continuous phone grip."""
from collections import OrderedDict
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Thread
from time import perf_counter

from adapters.map_api import REVIEW_SECONDS, Reply
from adapters.minicpm import PhoneContext
from . import agent, phone_vision
from .partner import Turn


@dataclass(frozen=True)
class ModelInput:
    """One authorized camera frame and a minimal task summary."""
    model: str
    event_id: str
    kind: str
    signals: tuple[str, ...]
    duration: float
    crop: bytes | None = field(repr=False)
    timeout_s: float = REVIEW_SECONDS
    context: PhoneContext | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Job:
    epoch: str
    session: str
    revision: int
    event: str
    sent: float
    stop: Turn = field(default_factory=Turn)
    started: float = field(default_factory=perf_counter)


class ModelChannel:
    """The controller owns authorization, deadlines and applying results."""
    def __init__(self, inputs, partner):
        self.inputs, self.partner = inputs, partner
        self.results = Queue(maxsize=1)
        self.active = self.worker = None
        self.capturing = False
        self.records = OrderedDict()
        self.revision = 0

    def status(self, session):
        return dict(visionEnabled=session.vision_enabled, visionPending=self.active is not None)

    def _invoke(self, item, job):
        reply = None
        try:
            if not job.stop.is_set():
                reply = phone_vision.review(item, job.stop, ledger=self.inputs.bridge.ledger)
        except TimeoutError:
            reply = Reply({"status": "timeout"})
        except Exception:
            reply = Reply({"status": "error"})
        if reply and job.stop.is_set():
            reply = Reply(reply.report)  # Keep accounting only after revocation.
        self.results.put_nowait((job, reply))
        self.inputs.bridge.signal.set()

    def cancel(self, session, status="cancelled"):
        session.vision_pending = False
        job = self.active
        if not job:
            return
        self.active = None
        job.stop.set()
        if self.capturing:
            self.inputs.cancel_desk_frame()
            self.capturing = False
        record = self.records[job.event]
        if record["latencyMs"] is None:
            record["latencyMs"] = round((perf_counter()-job.started)*1000, 1)
        record.update(status=status, final="wait", changed=True)
        self.revision += 1

    def reset(self, session):
        self.cancel(session)
        self.records.clear()
        self.revision = 0

    def update(self, s, epoch, now, *, desk_busy=False):
        job = self.active
        if job:
            if (job.epoch != epoch or job.session != s.session_id or job.revision != s.task_version
                    or not s.running or not s.vision_enabled or not s.vision_pending
                    or not s.phone_review_current(job.event)
                    or not self.partner.evidence(s, self.inputs.sensors, "phone_question", now)):
                self.cancel(s)
            elif not 0 <= now-job.sent < REVIEW_SECONDS:
                self.records[job.event]["latencyMs"] = round(max(0, now-job.sent)*1000, 1)
                self.cancel(s, "timeout")
        if self.worker:
            self._poll(s, now)
        if not s.vision_pending or not s.vision_enabled:
            return
        if not self.active:
            event = s.phone_review_event
            if not event or event in self.records or not s.phone_review_current(event) or s.simulated:
                s.vision_pending = False
                return
            self.active = Job(epoch, s.session_id, s.task_version, event, now)
            self.records[event] = dict(model=agent.MODEL, phase="vision", rule="ask", status="pending",
                                       latencyMs=None, proposal=None, final=None, changed=False)
            if len(self.records) > 800:
                self.records.popitem(last=False)
            self.revision += 1
            if self.worker or desk_busy:
                self.cancel(s, "busy")
                return
            if not self.partner.evidence(s, self.inputs.sensors, "phone_question", now):
                self.cancel(s, "evidence_changed")
                return
        elif not self.capturing:
            return
        job = self.active
        status, jpeg = self.inputs.desk_frame(now)
        self.capturing = status == "waiting"
        if self.capturing:
            return
        if status != "ok" or not jpeg:
            self.cancel(s, "camera_off")
            return
        context = PhoneContext(s.scope+"任务", "持机满十秒，无用机许可。对照纸质资料时保持安静。")
        item = ModelInput(agent.MODEL, job.event, "phone_held", ("hand",), s.phone_last-s.phone_since,
                          jpeg, REVIEW_SECONDS-(now-job.sent), context)
        self.worker = Thread(target=self._invoke, args=(item, job), daemon=True, name="liubai-vision")
        try:
            self.worker.start()
        except RuntimeError:
            self.worker = None
            self.cancel(s, "error")

    def _poll(self, s, now):
        try:
            job, reply = self.results.get_nowait()
        except Empty:
            return
        self.worker = None
        if reply:
            self.partner.record_usage(reply.report)
            if reply.report.get("sent") and job.session == s.session_id:
                s.model_calls += 1
        if job is not self.active:
            return
        record = self.records[job.event]
        record["latencyMs"] = round(max(perf_counter()-job.started, now-job.sent)*1000, 1)
        if not reply or reply.report["status"] != "ok":
            self.cancel(s, reply.report["status"] if reply else "cancelled")
            return
        try:
            facts = phone_vision.validate(reply.payload)
        except (TypeError, ValueError):
            self.cancel(s, "invalid_response")
            return
        bubble = facts.pop("bubble")
        record.update(facts, status="valid", changed=facts["final"] != "voice_ask")
        self.active = None
        self.revision += 1
        s.vision_pending = False
        s.apply_phone_vision(job.event, facts["final"], bubble)
