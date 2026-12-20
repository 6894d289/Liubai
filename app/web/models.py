"""Single-flight, owner-controlled model exchange. No transport is installed by default."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Event, Thread
from time import perf_counter
from typing import Callable

from adapters.map_api import Reply
from adapters.minicpm import MODEL, PAPER_MODELS, REVIEW_SECONDS, PhoneContext, Ticket
from coach.session import FRESHNESS, QUIET


@dataclass(frozen=True)
class ModelInput:
    """Only a trusted local caller can supply an already approved, single cropped image."""
    model: str
    event_id: str
    kind: str
    signals: tuple[str, ...]
    duration: float
    crop: bytes | None = field(repr=False)
    timeout_s: int = REVIEW_SECONDS
    context: PhoneContext | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ModelProvider:
    # The adapter must respect the cancellation event and enforce its own I/O timeout.
    # It returns a normalized dict. No key, Session, notebook or device is passed in.
    invoke: Callable[[ModelInput, Event], dict | Reply]
    simulated: bool = True
    synthetic_only: bool = False


@dataclass(frozen=True)
class Job:
    epoch: str
    ticket: Ticket
    model: str
    stop: Event = field(default_factory=Event)


def _invoke(provider, request, job, results, wake):
    start = perf_counter()
    payload, error = None, None
    try:
        if not job.stop.is_set():
            payload = provider.invoke(request, job.stop)
    except TimeoutError:
        error = "timeout"
    except Exception:
        error = "error"  # Do not expose raw exceptions or provider diagnostics.
    elapsed = round((perf_counter()-start)*1000, 1)
    results.put_nowait((job, None if job.stop.is_set() else payload, error, elapsed))
    wake.set()


class ModelChannel:
    """Only the business loop can authorize, submit, cancel, consume or publish."""
    def __init__(self, provider, wake):
        self.provider, self.wake = provider, wake
        self.results = Queue(maxsize=1)
        self.active = self.worker = None
        self.records = OrderedDict()
        self.revision = 0
        self.reading = None
        self.last_event = None

    def status(self, session):
        gate = session.review
        live = bool(self.provider and not self.provider.synthetic_only and not session.simulated)
        return dict(configured=self.provider is not None,
                    simulated=bool(self.provider and self.provider.simulated),
                    connected=bool(self.provider and (self.ready if live else gate.connected)),
                    authorized=bool(self.provider and gate.authorized),
                    pending=self.active is not None,
                    phoneArmed=gate.phone is not None, phoneEnabled=live and self.ready,
                    phoneProcessed=bool(session.phone_review_event or session.phone_asked))

    @property
    def ready(self):
        return bool(self.provider and getattr(self.provider.invoke, "ready", True))

    def arm_phone(self, session, context, *, approved=False):
        """An owner grants just the next eligible grip, before it can produce a prompt."""
        if (approved is not True or not isinstance(context, PhoneContext) or not self.ready
                or self.worker or self.active or session.review.pending or session.review.phone
                or session.protected or not session.reliable or session.current_prompt
                or session.phone_left or session.phone_until is not None or session.manual_phone
                or session.phone_review_event or session.phone_asked or session.model_calls >= 10
                or not self.provider.simulated and session.simulated != self.provider.synthetic_only):
            return False
        session.review.configure(authorized=True, connected=True)
        session.review.phone = context
        self.revision += 1
        return True

    def start(self, session, epoch, now, model, event_id, *, crop=None, approved=False):
        if (not self.provider or self.active or self.worker or session.review.pending or not session.running
                or not session.entries or model not in (MODEL, *PAPER_MODELS)
                or session.model_calls >= 10):
            return False
        row = session.entries[-1]
        e = row.observation
        context = session.review.phone
        if context and (model != MODEL or crop is not None or e.kind != "phone_held"
                        or row.decision.reason != "phone_review_pending"
                        or not session.phone_review_current(event_id)):
            return False
        if not self.provider.simulated:
            if (session.simulated != self.provider.synthetic_only
                    or session.simulated and (not context or e.source != "replay")):
                return False
        if e.event_id != event_id or event_id in self.records:
            return False
        if crop is not None and (approved is not True or type(crop) is not bytes or not crop):
            return False
        if model in PAPER_MODELS:
            if crop is None:
                return False
        elif (session.protected or not session.reliable or e.quality != "ok"
              or not 0 <= session.now - e.at <= FRESHNESS
              or e.kind not in {"phone_held", "nod", "eyes_closed"}
              or e.kind == "phone_held" and "hand" not in e.signals
              or session.phone_until is not None and session.phone_left):
            return False
        ticket = session.review.begin(session.session_id, session.task_version, event_id, now)
        if not ticket:
            return False
        request = ModelInput(model, event_id, e.kind, tuple(e.signals), e.duration, crop, context=context)
        self.reading = None
        self.active = Job(epoch, ticket, model)
        session.review.stop = self.active.stop
        self.records[event_id] = dict(model=model, simulated=self.provider.simulated,
                                      rule=row.decision.action, status="pending", latencyMs=None,
                                      proposal=None, comparison=None)
        if context:
            self.records[event_id].update(rule="ask", phase="shadow" if context.shadow else "decision",
                                          final=None, changed=False, usage=None)
        if len(self.records) > 800:
            self.records.popitem(last=False)
        self.revision += 1
        self.worker = Thread(target=_invoke, daemon=True, name="liubai-model",
                             args=(self.provider, request, self.active, self.results, self.wake))
        try:
            self.worker.start()
        except RuntimeError:
            self.worker = None
            self.cancel(session, "error")
            return False
        if not self.provider.simulated:
            session.model_calls += 1
        return True

    def cancel(self, session, status="cancelled"):
        self.reading = None
        job = self.active
        if job:
            job.stop.set()
            if session.review.pending == job.ticket:
                session.review.invalidate()
            record = self.records[job.ticket.event]
            record["status"] = status
            if "phase" in record:
                self._quiet(session, job.ticket, record)
            self.active = None
            self.revision += 1
        elif session.review.phone is not None:
            session.review.invalidate()
            self.revision += 1

    @staticmethod
    def _quiet(session, ticket, record):
        if record["phase"] == "decision":
            record["final"] = "silent"
        if (ticket.session == session.session_id and ticket.revision == session.task_version
                and session.phone_review_event == ticket.event and session.running
                and not session.current_prompt and session.card.kind == "reviewing"):
            session.card = QUIET

    def reset(self, session):
        self.cancel(session)
        self.records.clear()
        self.revision = 0
        self.last_event = None

    def update(self, session, epoch, now):
        self.poll(session, epoch, now)
        if session.review.phone and not self.active and session.entries:
            row = session.entries[-1]
            if row.decision.reason == "phone_review_pending":
                if not self.start(session, epoch, now, MODEL, row.observation.event_id):
                    self.cancel(session)
            return
        # Legacy observation-only comparisons are confined to offline providers.
        if not (session.simulated and self.provider and self.provider.simulated and session.entries):
            return
        row = session.entries[-1]
        event_id = row.observation.event_id
        if event_id == self.last_event:
            return
        self.last_event = event_id
        if row.decision.reason in {"review_pending", "phone_question", "permit_expired"}:
            self.start(session, epoch, now, MODEL, event_id)

    def poll(self, session, epoch, now):
        """Reject stale work before looking at any payload, including after a suspend."""
        gate = session.review
        job = self.active
        if job:
            t = job.ticket
            phone = "phase" in self.records[t.event]
            if (job.epoch != epoch or t != gate.pending or not gate.authorized or not gate.connected
                    or t.session != session.session_id or t.revision != session.task_version
                    or not session.running or not session.entries
                    or phone and not session.phone_review_current(t.event)
                    or job.model == MODEL and (session.protected or not session.reliable
                                               or not phone and session.entries[-1].observation.event_id != t.event)):
                self.cancel(session)
            elif not 0 <= now - t.sent < REVIEW_SECONDS:
                self.records[t.event]["latencyMs"] = round(max(0, now-t.sent)*1000, 1)
                self.cancel(session, "timeout")
        if self.reading and not self._reading_current(session, epoch):
            self.reading = None
        if self.worker is None:
            return
        try:
            finished, payload, error, ms = self.results.get_nowait()
        except Empty:
            return
        self.worker = None
        if finished is not self.active:
            return
        paper = finished.model in PAPER_MODELS
        ticket = finished.ticket
        record = self.records[ticket.event]
        record["latencyMs"] = ms
        if isinstance(payload, Reply):
            meta, payload = payload.report, payload.payload
            record["usage"] = {k: meta[k] for k in ("prompt_tokens", "completion_tokens",
                                                    "estimate_cny") if k in meta}
            if meta.get("sent") is False and not self.provider.simulated:
                session.model_calls -= 1
            if meta["status"] != "ok":
                error = meta["status"]
        if error:
            self.cancel(session, error)
            return
        if "phase" in record:
            result = session.finish_phone_review(ticket, payload, now, simulated=self.provider.simulated)
            if result and record["phase"] == "decision":
                record["final"] = session.entries[-1].decision.action
                record["changed"] = record["rule"] != record["final"]
            elif not result:
                self._quiet(session, ticket, record)
        else:
            result = gate.finish(ticket, payload, session.session_id, session.task_version, now, paper=paper)
        self.active = None
        self.revision += 1
        record["status"] = gate.status
        if result is None:
            return
        if paper:
            # No OCR text in state/SSE/history or SQLite. The owner can take the draft once.
            self.reading = (epoch, gate.epoch, ticket, result)
        elif result.action in {"wait", "ask"}:
            record["proposal"] = result.action
            if record["rule"] in {"wait", "ask"}:
                record["comparison"] = "same" if record["rule"] == result.action else "different"
        else:
            record["status"] = "invalid_response"

    def _reading_current(self, session, epoch):
        owner, gate_epoch, ticket, _ = self.reading
        return (session.running and session.review.authorized and session.review.connected
                and owner == epoch and gate_epoch == session.review.epoch
                and ticket.session == session.session_id and ticket.revision == session.task_version)

    def take_reading(self, session, epoch, event_id):
        if self.reading and self._reading_current(session, epoch) and self.reading[2].event == event_id:
            value, self.reading = self.reading[-1], None
            return value
