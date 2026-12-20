"""Offline, isolated controller tests. The worker only sees synthetic inputs."""
import json
from pathlib import Path
import tempfile
import threading
import unittest

from adapters.minicpm import MODEL, PAPER_MODELS, REVIEW_SECONDS
from app.web.bridge import Bridge
from app.web.controller import Controller
from app.web.models import ModelProvider
from coach.session import uid


def disabled(*_):
    raise AssertionError("native input unavailable in this fixture")


def suggestion(request):
    return dict(event_id=request.event_id, action="wait", evidence=[request.event_id],
                message="仅供单测的替身回复", needs_confirmation=False)


class ChannelTests(unittest.TestCase):
    tab = "offline_fixture_tab"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = 100.
        self.b = Bridge()
        self.calls = []
        self.answer = suggestion
        self.c = Controller(self.b, self.root, "demo", model_provider=ModelProvider(self.invoke),
                            clock=lambda: self.now, read=self.meter,
                            feed_factory=disabled, probe_factory=disabled)
        self.addCleanup(self.c.close_session)
        self.c.tick(self.now)
        self.b.streams[self.tab] = 1
        self.c.command(dict(op="view", tab=self.tab, order=1, visible=True, screen="overview",
                            chart=False, preview=""))

    def meter(self, _):
        return dict(at=self.now, system=dict(available_mib=2500, commit_pct=60),
                    parts={"backend": dict(seconds=0, pid=1, private_ws_mib=20, private_mib=22)})

    def invoke(self, request, stop):
        self.calls.append((request, stop, threading.get_ident()))
        return self.answer(request)

    def do(self, op, **args):
        return self.c.command(dict(tab=self.tab, op=op, args=args, id=uid(),
                                   epoch=self.c.epoch, version=self.c.version))

    @property
    def state(self):
        return json.loads(self.b.latest.state)

    @property
    def row(self):
        return self.state["recent"][0]

    def phone(self):
        self.do("disallow")
        self.do("inject", index=5)
        self.assertEqual(self.row["reason"], "phone_question")
        return self.row["id"]

    def authorize(self):
        self.c.session.review.configure(authorized=True, connected=True)

    def complete(self):
        # Only the test waits, never the owner. No real-time delays for clock boundaries.
        worker = self.c.models.worker
        self.assertIsNotNone(worker)
        worker.join(1)
        self.assertFalse(worker.is_alive())

    def test_automatic_offline_triage_publishes_only_after_gate_and_owner_poll(self):
        self.authorize()
        event = self.phone()
        before = self.state
        self.assertTrue(before["model"]["pending"])
        self.assertTrue(before["model"]["simulated"])
        self.assertFalse(self.c.request_model(self.c.epoch, event, MODEL))
        self.complete()
        request, _, tid = self.calls[0]
        self.assertNotEqual(tid, threading.get_ident())
        self.assertEqual(request.model, MODEL)
        self.assertIsNone(request.crop)
        self.assertNotIn(before["task"], repr(request))
        self.assertEqual(self.row["review"]["status"], "pending")
        self.c.tick(self.now)
        after = self.state
        info = self.row["review"]
        self.assertEqual(info["status"], "valid")
        self.assertEqual((info["rule"], info["proposal"], info["comparison"]), ("ask", "wait", "different"))
        self.assertGreaterEqual(info["latencyMs"], 0)
        self.assertEqual(after["prompt"], before["prompt"])
        self.assertEqual(after["card"], before["card"])
        self.assertEqual(after["summary"]["model_calls"], 0)
        self.assertFalse(after["model"]["pending"])
        self.assertNotEqual(after["historyKey"], before["historyKey"])
        self.assertEqual(json.loads(self.b.latest.history)["rows"][0]["review"], info)
        self.assertNotIn("仅供单测", (self.b.latest.history+self.b.latest.state).decode())
        self.assertFalse(self.c.request_model(self.c.epoch, event, MODEL))
        self.assertEqual(len(self.calls), 1)

    def test_owner_handles_pause_and_reset_while_worker_is_blocked(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delayed(req):
            entered.set()
            release.wait(2)
            return suggestion(req)

        self.answer = delayed
        self.authorize()
        event = self.phone()
        self.assertTrue(entered.wait(1))
        self.c.tick(self.now)
        self.do("pause")
        self.assertEqual(self.state["status"], "paused")
        self.assertTrue(self.calls[0][1].is_set())
        self.assertTrue(self.c.models.worker.is_alive())
        self.assertFalse(self.state["model"]["pending"])
        self.do("reset", confirmed=True)
        self.assertTrue(self.c.models.worker.is_alive())
        release.set()
        self.complete()
        self.c.tick(self.now)
        self.assertNotIn(event, self.b.latest.history.decode())
        self.assertIsNone(self.row["review"])
        self.assertEqual(self.state["summary"]["model_calls"], 0)
        self.assertFalse(list(self.root.iterdir()))

    def test_expired_revoked_and_replaced_tickets_cannot_publish(self):
        for reason in ("timeout", "authorization", "revision", "ticket", "epoch", "stop_inputs"):
            with self.subTest(reason=reason):
                self.do("reset", confirmed=True)
                event = self.phone()
                self.authorize()
                self.assertTrue(self.c.request_model(self.c.epoch, event, MODEL))
                self.complete()
                s = self.c.session
                if reason == "timeout":
                    self.now += REVIEW_SECONDS
                elif reason == "authorization":
                    s.review.configure(authorized=False, connected=True)
                elif reason == "revision":
                    s.task_version += 1
                elif reason == "ticket":
                    s.review.invalidate()
                    replacement = s.review.begin(s.session_id, s.task_version, event, self.now)
                elif reason == "epoch":
                    self.c.epoch = uid()
                else:
                    self.do("stop_inputs")
                self.c.tick(self.now)
                self.assertEqual(self.row["review"]["status"], "timeout" if reason == "timeout" else "cancelled")
                self.assertIsNone(self.row["review"]["proposal"])
                if reason == "ticket":
                    self.assertEqual(s.review.pending, replacement)
                if reason == "timeout":
                    self.c.command(dict(op="view", tab=self.tab, order=2, visible=True,
                                        screen="overview", chart=False, preview=""))

    def test_denied_unreliable_and_unapproved_inputs_stay_local(self):
        self.do("inject", index=5)  # allowed phone use
        self.authorize()
        self.assertFalse(self.c.request_model(self.c.epoch, self.row["id"], MODEL))
        self.do("inject", index=12)  # no hand
        self.assertFalse(self.c.request_model(self.c.epoch, self.row["id"], MODEL))
        self.do("reset", confirmed=True)
        event = self.phone()
        self.assertFalse(self.c.request_model(self.c.epoch, event, MODEL))
        self.authorize()
        self.assertFalse(self.c.request_model("stale", event, MODEL))
        self.assertFalse(self.c.request_model(self.c.epoch, "other", MODEL))
        self.assertFalse(self.c.request_model(self.c.epoch, event, "other"))
        self.assertFalse(self.c.request_model(self.c.epoch, event, MODEL, crop=b"not-approved"))
        self.do("skip", seconds=10)
        self.assertFalse(self.c.request_model(self.c.epoch, event, MODEL))
        self.assertFalse(self.calls)

    def test_failures_only_report_safe_status(self):
        def fail(_):
            raise RuntimeError("private error details")

        for fn, status in [(fail, "error"), (lambda r: suggestion(r) | {"event_id": "foreign"}, "invalid_response"),
                           (lambda r: suggestion(r) | {"extra": 1}, "invalid_response")]:
            self.do("reset", confirmed=True)
            self.answer = fn
            self.authorize()
            self.phone()
            self.complete()
            self.c.tick(self.now)
            self.assertEqual(self.row["review"]["status"], status)
            self.assertIsNone(self.row["review"]["proposal"])
            self.assertNotIn(b"private error", self.b.latest.state+self.b.latest.history)
            self.assertFalse(self.c.session.review.pending)

    def test_paper_reading_is_approved_single_use_and_never_broadcast(self):
        self.answer = lambda r: dict(event_id=r.event_id, table="PRIVATE-TABLE", column="压降", unit="kPa")
        for model in PAPER_MODELS:
            self.do("reset", confirmed=True)
            self.authorize()
            event, epoch = self.row["id"], self.c.epoch
            for crop, approved in [(None, True), (b"", True), ([b"a", b"b"], True), (b"crop", False)]:
                self.assertFalse(self.c.request_model(epoch, event, model, crop=crop, approved=approved))
            self.assertTrue(self.c.request_model(epoch, event, model, crop=b"synthetic-crop", approved=True))
            self.complete()
            self.c.tick(self.now)
            request = self.calls[-1][0]
            self.assertEqual(request.crop, b"synthetic-crop")
            self.assertNotIn("synthetic-crop", repr(request))
            self.assertEqual(self.row["review"]["model"], model)
            self.assertEqual(self.row["review"]["status"], "valid")
            self.assertIsNone(self.row["review"]["comparison"])
            self.do("load_book")
            data = self.b.latest.state+self.b.latest.book+self.b.latest.history
            self.assertNotIn(b"PRIVATE-TABLE", data)
            self.assertNotIn(b"synthetic-crop", data)
            self.assertIsNone(self.c.models.take_reading(self.c.session, "other", event))
            value = self.c.models.take_reading(self.c.session, epoch, event)
            self.assertEqual((value.table, value.column, value.unit), ("PRIVATE-TABLE", "压降", "kPa"))
            self.assertIsNone(self.c.models.take_reading(self.c.session, epoch, event))
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(list(self.root.iterdir()))

    def test_paper_schema_and_cancel_invalidate_drafts(self):
        for extra in ({"column": "x"*97}, {"action": "save"}, {}):
            self.do("reset", confirmed=True)
            self.authorize()
            event, epoch = self.row["id"], self.c.epoch
            self.answer = lambda r: dict(event_id=r.event_id, table="表格", column="", unit="") | extra
            self.assertTrue(self.c.request_model(epoch, event, PAPER_MODELS[0], crop=b"fixture", approved=True))
            self.complete()
            self.c.tick(self.now)
            self.assertEqual(self.row["review"]["status"], "invalid_response" if extra else "valid")
            self.do("cancel")
            self.assertIsNone(self.c.models.take_reading(self.c.session, epoch, event))
