"""D5 tests use synthetic events, a temporary ledger and an injected transport."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from adapters.map_api import FreeTextClient, phone_body, today
from adapters.minicpm import MODEL, PhoneContext, REVIEW_SECONDS
from adapters.sources import CAMERA, REPLAY
from app.web.models import ModelChannel, ModelInput, ModelProvider
from coach.notebook import Notebook
from coach.session import FRESHNESS, Session
from tools import d5
from tools.replay import simulated


def answer(event, action="ask"):
    return dict(event_id=event, action=action, evidence=[event],
                needs_confirmation=action != "wait", message="此处文本不可执行")


class D5Tests(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("no network")))
        self.path = Path(self.enterContext(TemporaryDirectory()))/"test.sqlite3"
        self.ctx = PhoneContext(d5.TASK, "这次查单位，给我两分钟")
        self.calls = []

    def transport(self, key, body, *, stop=None):
        self.calls.append(body)
        if body is None:
            return "ok", {"data": [{"id": MODEL}]}, ""
        action = "wait" if len(self.calls) < 4 else "ask"
        return "ok", {"choices": [{"message": {"content": json.dumps(answer("t40c0", action))}}],
                      "usage": {"prompt_tokens": 200, "completion_tokens": 30}}, ""

    def client(self, **options):
        args = dict(consent=True, free_on=today(), limit=3, transport=self.transport)
        return FreeTextClient("fake-credential", self.path, **(args | options))

    def test_same_grip_authorization_and_early_return(self):
        rows = d5.offline()
        self.assertEqual(len(rows["rules"]), 12)
        self.assertEqual(rows["checks"]["T03_allowed"]["prompts"], [])
        self.assertEqual(rows["checks"]["T03_expired"]["prompts"], [120])
        self.assertEqual(rows["checks"]["T03_return"]["permit_left"], 0)
        self.assertEqual(rows["checks"]["T03_no"]["prompts"], [10])
        self.assertEqual(rows["checks"]["T02_desk"]["visibility"]["5s"], [5])
        self.assertEqual(rows["model_calls"], 0)
        self.assertFalse(self.path.exists())

    def test_shadow_then_two_actions_and_quota(self):
        result, client = d5.offline(), self.client()
        self.assertTrue(d5.online(result, client, lambda: None))
        self.assertEqual((result["model_list_calls"], result["model_calls"]), (1, 3))
        first, wait, ask = result["reviews"]
        self.assertIsNone(first["review"]["final"])
        self.assertFalse(first["prompts"])
        self.assertEqual(wait["review"]["final"], "wait")
        self.assertTrue(wait["review"]["changed"])
        self.assertEqual(wait["prompts"], [])
        self.assertEqual(ask["prompts"], [10])
        self.assertEqual(ask["decisions"][-1]["basis"], "minicpm")
        self.assertEqual(ask["decisions"][-1]["evidence"], ("t40c0",))
        self.assertEqual(ask["review"]["usage"]["prompt_tokens"], 200)
        self.assertFalse(ask["review"]["changed"])
        self.assertEqual(len(self.calls), 4)
        self.assertNotIn("此处文本", json.dumps(result, ensure_ascii=False))
        for (case, _), body in zip(d5.ONLINE, self.calls[1:]):
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(len(body["messages"]), 1)
            text = body["messages"][0]["content"]
            self.assertIn(d5.CASES[case][0], text)
            for forbidden in ("expected", "image_url", "phone_down", "fake-credential"):
                self.assertNotIn(forbidden, text)
        for secret in ("fake-credential", self.ctx.agreement, d5.TASK, "此处文本"):
            self.assertNotIn(secret.encode(), self.path.read_bytes())
        with self.assertRaises(ValueError):
            client.check_model()
        self.assertEqual(client(self.input(), Event()).report["status"], "blocked")
        self.assertEqual(len(self.calls), 4)

    def input(self):
        return ModelInput(MODEL, "t40c0", "phone_held", ("hand",), 10, None, context=self.ctx)

    def test_never_infer_consent_or_price_and_never_send_media(self):
        for option in (dict(consent=False), dict(free_on=""), dict(free_on="2001-01-01"),
                       dict(limit=11), dict(limit=0)):
            with self.assertRaises(ValueError):
                self.client(**option)
        client = self.client()
        req = self.input()
        self.assertNotIn(self.ctx.agreement, repr(req))
        self.assertEqual(client(req, Event()).report["status"], "blocked")
        client.check_model()
        for other in (replace(req, crop=b"image"), replace(req, signals=()),
                      replace(req, kind="nod"), replace(req, model="another")):
            self.assertEqual(client(other, Event()).report["status"], "blocked")
        stop = Event()
        stop.set()
        self.assertEqual(client(req, stop).report["status"], "blocked")
        with patch("adapters.map_api.today", return_value="2001-01-01"):
            self.assertEqual(client(req, Event()).report["status"], "blocked")
        self.assertEqual(self.calls, [None])
        self.assertRaises(ValueError, phone_body, "e1", 9, self.ctx)

    def test_fail_closed_on_missing_model_and_bad_reply(self):
        for response, count in (({"data": []}, 1), ({"data": [{"id": MODEL}]}, 2)):
            self.calls.clear()
            def invalid(key, body, **kw):
                self.calls.append(body)
                return "ok", response, ""
            self.assertFalse(d5.online(d5.offline(), self.client(transport=invalid), lambda: None))
            self.assertEqual(len(self.calls), count)

    def test_revoke_pause_return_timeout_lost_and_replayed_event(self):
        for reason in ("pause", "stop", "revoke", "offline", "return", "lost", "timeout",
                       "dnd_on", "allow", "cancel", "wrong_epoch", "task", "covered", "gap"):
            with self.subTest(reason=reason):
                s = simulated()
                self.addCleanup(s.book.close)
                def invoke(req, stop):
                    return answer(req.event_id)
                ch = ModelChannel(ModelProvider(invoke), Event())
                self.assertFalse(ch.arm_phone(s, self.ctx))
                self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
                s.advance(10)
                ev = REPLAY.make(s, "phone_held", signals=("hand",), duration=10)
                row = s.observe(ev)
                self.assertEqual(row.decision.reason, "phone_review_pending")
                ch.update(s, "epoch", 100)
                ch.worker.join(1)
                self.assertIsNone(s.observe(ev))
                self.assertEqual(s.ignored["duplicate"], 1)
                self.assertFalse(ch.start(s, "epoch", 100, MODEL, ev.event_id))
                ticket = ch.active.ticket
                if reason in ("revoke", "offline"):
                    s.review.configure(authorized=reason != "revoke", connected=reason != "offline")
                elif reason in ("return", "lost", "covered"):
                    kind = {"return": "phone_down", "lost": "phone_lost", "covered": "unknown"}[reason]
                    s.observe(REPLAY.make(s, kind))
                elif reason == "gap":
                    s.advance(FRESHNESS + 1)
                    s.observe(REPLAY.make(s, "phone_held", signals=("hand",), duration=1))
                elif reason == "task":
                    s.start("新任务")
                elif reason not in ("timeout", "wrong_epoch"):
                    s.command(reason)
                ch.poll(s, "other" if reason == "wrong_epoch" else "epoch",
                        100 + (REVIEW_SECONDS if reason == "timeout" else 1))
                self.assertIsNone(s.finish_phone_review(ticket, answer(ev.event_id), 101, simulated=True))
                self.assertFalse(s.prompts)
                self.assertFalse(s.review.pending)
                self.assertFalse(ch.active)
                if reason in ("lost", "covered", "gap"):
                    self.assertIsNone(s.phone_review_event)
                    self.assertNotEqual(s.card.kind, "reviewing")
                self.assertEqual(ch.records[ev.event_id]["status"],
                                 "timeout" if reason == "timeout" else "cancelled")
                self.assertFalse(ch.records[ev.event_id]["changed"])

    def test_same_hold_refresh_is_not_a_new_request(self):
        s = simulated()
        self.addCleanup(s.book.close)
        ch = ModelChannel(ModelProvider(lambda r, _: answer(r.event_id)), Event())
        self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
        s.advance(10)
        s.observe(REPLAY.make(s, "phone_held", signals=("hand",), duration=10))
        ch.update(s, "one", 10)
        ch.worker.join(1)
        s.advance(.5)
        s.observe(REPLAY.make(s, "phone_held", signals=("hand",), duration=10.5))
        ch.poll(s, "one", 10.5)
        self.assertEqual(len(ch.records), 1)
        self.assertEqual(len(s.prompts), 1)
        self.assertNotIn("此处文本", s.card.detail)

    def _review_grip(self, s, source, *, cancel=False):
        self.addCleanup(s.book.close)
        ch = ModelChannel(ModelProvider(lambda r, _: answer(r.event_id, "ask" if cancel else "wait")), Event())
        self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
        s.advance(10)
        event = source.make(s, "phone_held", signals=("hand",), duration=10)
        self.assertEqual(s.observe(event).decision.reason, "phone_review_pending")
        ch.update(s, "one", s.now)
        ch.worker.join(1)
        if cancel:
            ch.cancel(s)  # Revoke before the queued answer can be applied.
        ch.poll(s, "one", s.now)
        if cancel:
            self.assertEqual(ch.records[event.event_id]["status"], "cancelled")
        else:
            self.assertEqual(s.entries[-1].decision.reason, "phone_model_wait")
        s.advance(1)
        self.assertIsNone(s.observe(source.make(s, "phone_held", signals=("hand",), duration=11)))
        self.assertFalse(s.prompts)
        self.assertFalse(ch.arm_phone(s, self.ctx, approved=True))
        return ch

    def _check_next_grip(self, s, ch, source, delay, rearm):
        s.advance(delay)
        if rearm:
            self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
        s.advance(9)
        s.observe(source.make(s, "phone_held", signals=("hand",), duration=9))
        self.assertFalse(s.prompts)
        s.advance(1)
        row = s.observe(source.make(s, "phone_held", signals=("hand",), duration=10))
        self.assertIsNotNone(row)
        self.assertEqual(row.decision.reason, "phone_review_pending" if rearm else "phone_question")
        self.assertEqual(len(s.prompts), 0 if rearm else 1)

    def test_model_wait_then_phone_lost_allows_new_grip(self):
        for rearm in (False, True):
            with self.subTest(rearm=rearm):
                s = simulated()
                ch = self._review_grip(s, REPLAY)
                s.observe(REPLAY.make(s, "phone_lost"))
                self._check_next_grip(s, ch, REPLAY, 60, rearm)

    def test_cancelled_review_then_camera_restart_allows_new_grip(self):
        for rearm in (False, True):
            with self.subTest(rearm=rearm):
                s = Session(Notebook(), simulated=False)
                s.start(d5.TASK, allow_once=False)
                s.enable_source("camera", True)  # Session flags only, no camera backend.
                ch = self._review_grip(s, CAMERA, cancel=True)
                s.enable_source("camera", False)
                s.enable_source("camera", True)
                self._check_next_grip(s, ch, CAMERA, 30, rearm)

    def test_valid_permit_and_regular_demo_never_dispatch_live(self):
        real = ModelChannel(ModelProvider(self.transport, simulated=False), Event())
        s = simulated()
        self.addCleanup(s.book.close)
        self.assertFalse(real.arm_phone(s, self.ctx, approved=True))
        s.command("allow")
        ch = ModelChannel(ModelProvider(self.transport), Event())
        self.assertFalse(ch.arm_phone(s, self.ctx, approved=True))
        self.assertEqual(self.calls, [])

    def test_429_blocks_all_clients_then_free_discovery_and_text_continue_after_40(self):
        def busy(key, body, **kw):
            self.calls.append(body)
            return "429", {}, "120"
        self.assertEqual(self.client(transport=busy).check_model()["status"], "429")
        with self.assertRaises(ValueError):
            self.client().check_model()
        self.assertEqual(self.calls, [None])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 1)
            db.execute("UPDATE probes SET until=0")
            db.executemany("INSERT INTO probes VALUES (?, '0', 0, '{}')", [(today(),)]*39)
            db.commit()
            client = self.client(limit=1)
            self.assertTrue(client.check_model()["available"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 41)
            self.assertEqual(client(self.input(), Event()).report["status"], "ok")
            self.assertFalse(client(self.input(), Event()).report["sent"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 42)
        self.assertEqual(len(self.calls), 3)

    def test_invalid_or_unavailable_is_not_a_model_wait(self):
        for reply in (dict(action="suggest_break"), dict(evidence=["other"]), dict(extra=True),
                      dict(needs_confirmation=False), dict(event_id="stale")):
            def invalid(req, stop):
                return answer(req.event_id) | reply
            result = d5.experiment(self.ctx.agreement, provider=ModelProvider(invalid))
            record = result["review"]
            self.assertEqual(record["status"], "invalid_response")
            self.assertIsNone(record["proposal"])
            self.assertEqual(record["final"], "silent")
            self.assertFalse(record["changed"] or result["prompts"])

    def test_live_verified_free_review_after_ten_still_needs_one_event_grant(self):
        s = Session(Notebook(), simulated=False)
        self.addCleanup(s.book.close)
        s.start(d5.TASK, allow_once=False)
        s.enable_source("camera", True)  # Synthetic observation only.
        client = self.client(limit=None)
        ch = ModelChannel(ModelProvider(client, simulated=False), Event())
        s.model_calls = 10
        self.assertFalse(ch.arm_phone(s, self.ctx, approved=True))
        self.assertTrue(client.check_model()["available"])
        self.assertFalse(ch.arm_phone(s, self.ctx))
        self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
        s.advance(10)
        ev = CAMERA.make(s, "phone_held", signals=("hand",), duration=10, event_id="t40c0")
        self.assertEqual(s.observe(ev).decision.reason, "phone_review_pending")
        ch.update(s, "free", s.now)
        ch.worker.join(2)
        ch.poll(s, "free", s.now)
        self.assertEqual(s.model_calls, 11)
        self.assertEqual(ch.records[ev.event_id]["status"], "valid")
        self.assertFalse(ch.arm_phone(s, self.ctx, approved=True))
        self.assertEqual(len(self.calls), 2)
        with patch("adapters.map_api.today", return_value="2099-01-01"):
            self.assertFalse(ch.ready)

    def test_session_cap_and_new_session_reset(self):
        s = simulated()
        self.addCleanup(s.book.close)
        ch = ModelChannel(ModelProvider(self.transport), Event())
        s.model_calls = 10
        self.assertFalse(ch.arm_phone(s, self.ctx, approved=True))
        s.start(d5.TASK, allow_once=False)
        self.assertTrue(ch.arm_phone(s, self.ctx, approved=True))
        self.assertFalse(self.calls)
