"""Synthetic D5 vision replay. No HTTP, credentials, devices or production ledger."""
from base64 import b64decode, b64encode
from contextlib import closing, redirect_stdout
from dataclasses import replace
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from adapters import map_api
from adapters.minicpm import MODEL
from adapters.review_frame import MAX_BYTES, image_size, prepare_jpeg, validate_jpeg
from adapters.sources import REPLAY
from app.web.models import ModelChannel, ModelInput, ModelProvider
from tools import d5, d5_vision as vision
from tools.replay import simulated

KEY = "test-only-not-a-key"
ITEM = ModelInput(MODEL, "t40c0", "phone_held", ("hand",), 10., None, context=vision.CONTEXT)


def response(content):
    return "ok", {"model": MODEL, "choices": [{"message": {"content": content}}],
                  "usage": {"prompt_tokens": 350, "completion_tokens": 8}}, ""


class VisionContrast(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.db = self.root / "quota.sqlite3"
        self.output = self.root / "report.json"
        self.report, self.frames = vision.prepare()
        self.calls = []
        self.actions = iter(("wait", "ask", "uncertain"))

    def send(self, key, body, *, stop):
        self.calls.append(body)
        return response(json.dumps({"action": next(self.actions)}))

    def client(self, **options):
        args = dict(key=KEY, path=self.db, context=vision.CONTEXT, jpeg=self.frames["A"],
                    approved=True, free_on=map_api.today(), transport=self.send)
        return map_api.VisionClient(**(args | options))

    def pair(self, **options):
        args = dict(send_pair=True, include_text=False, free_on=map_api.today(),
                    verified_billing=False, env={"MAP_API_KEY": KEY}, transport=self.send,
                    ledger=self.db, output=self.output)
        return vision.run_pair(self.report, self.frames, **(args | options))

    def test_default_offline_checks_identity_and_redacts_both_previews(self):
        out = StringIO()
        with patch.object(vision, "run_pair", side_effect=AssertionError), redirect_stdout(out):
            self.assertEqual(vision.main([]), 0)
        self.assertNotIn("base64", out.getvalue())
        preview = json.loads(out.getvalue())
        self.assertEqual((preview["model_calls"], preview["network_requests"]), (0, 0))
        for key in ("A", "B"):
            self.assertEqual(preview["cases"][key]["local"], {"final": "ask", "at": 10})
            self.assertEqual(preview["cases"][key]["vision"]["status"], "not_requested")
            self.assertEqual(preview["preview"]["images"][key]["messages"][0]["content"][:1],
                             preview["preview"]["text"]["messages"][0]["content"])
        manifest = json.loads(vision.FIXTURE.read_text(encoding="utf-8"))
        manifest[1]["sha256"] = "0"*64
        bad = self.root / "bad.json"
        bad.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            vision.prepare(bad)

    def test_single_jpeg_only_and_valid_crop(self):
        import cv2
        import numpy as np
        raw = (vision.PUBLIC / "A.jpg").read_bytes()
        cropped = prepare_jpeg(raw, crop=(0, 50, 500, 300))
        validate_jpeg(cropped)
        self.assertEqual(image_size(cropped), (500, 300))
        with self.assertRaises(ValueError):
            prepare_jpeg(raw, crop=(0, 50, 2000, 300))
        pixels = np.zeros((8, 641, 3), np.uint8)
        oversized = cv2.imencode(".jpg", pixels)[1].tobytes()
        self.assertLess(len(oversized), MAX_BYTES)
        for frame in (b"", None, bytearray(cropped), b"bad", b"\xff\xd8\xffjunk\xff\xd9",
                      cv2.imencode(".png", pixels[:, :32])[1].tobytes(), cropped*2, oversized,
                      cropped[:-2] + bytes(MAX_BYTES) + cropped[-2:]):
            with self.assertRaises(ValueError):
                self.client(jpeg=frame)
        with self.assertRaises(ValueError):
            self.client(text_only=True)
        self.assertFalse(self.calls or self.db.exists())

    def test_pair_only_two_posts_identical_text_and_no_raw_report(self):
        self.assertTrue(self.pair())
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.report["text_control"], {"status": "not_requested"})
        self.assertEqual(self.report["model_list_calls"], 0)
        content = [body["messages"][0]["content"] for body in self.calls]
        self.assertEqual(content[0][0], content[1][0])
        self.assertIn(vision.CONTEXT.agreement, content[0][0]["text"])
        self.assertNotIn("expected", content[0][0]["text"])
        for name, body, parts in zip("AB", self.calls, content):
            self.assertEqual((body["model"], body["stream"]), (MODEL, False))
            self.assertEqual([part["type"] for part in parts], ["text", "image_url"])
            header, blob = parts[1]["image_url"]["url"].split(",")
            self.assertEqual(header, "data:image/jpeg;base64")
            jpeg = b64decode(blob, validate=True)
            self.assertEqual(jpeg, self.frames[name])
            self.assertLessEqual(max(image_size(jpeg)), 640)
            self.assertLessEqual(len(jpeg), 120*1024)
            self.assertNotIn(name + ".jpg", parts[0]["text"])
            row = self.report["cases"][name]["vision"]
            self.assertEqual(row["final"], vision.EXPECTED[name])
            self.assertEqual(row["proposal"], row["final"])
            self.assertEqual(row["changed"], name == "A")
            self.assertEqual(row["prompts"], [] if name == "A" else [10])
            self.assertEqual(row["usage"]["prompt_tokens"], 350)
            self.assertIsNotNone(row["latency_ms"])
        for data in (self.output.read_bytes(), self.db.read_bytes()):
            for secret in (KEY.encode(), b"data:image", b64encode(self.frames["A"])[:50]):
                self.assertNotIn(secret, data)
        with self.assertRaises(FileExistsError):
            self.pair()
        self.assertEqual(len(self.calls), 2)

    def test_extra_grant_only_one_shared_text_control_uncertain_is_silent(self):
        self.assertTrue(self.pair(include_text=True))
        self.assertEqual((self.report["model_calls"], len(self.calls)), (3, 3))
        self.assertEqual(self.calls[2], vision.preview_body())
        row = self.report["text_control"]
        self.assertEqual((row["proposal"], row["final"], row["changed"], row["prompts"]),
                         ("uncertain", "silent", None, []))
        self.actions = iter(("uncertain",))
        run = d5.experiment(vision.CONTEXT.agreement, provider=ModelProvider(
            self.client(), simulated=False, synthetic_only=True))
        self.assertEqual(run["review"]["status"], "uncertain")
        self.assertFalse(run["prompts"])

    def test_reject_invalid_json_extra_fields_and_unsupported_actions(self):
        for bad in ('{"action":"wait","action":"ask"}', '{"action":"ask","extra":1}',
                    '{"action":"suggest_break"}', '["ask"]', 'ask', '```{"action":"ask"}```'):
            client = self.client(transport=lambda *_a, **_kw: response(bad))
            reply = client(ITEM, Event())
            self.assertEqual(reply.report["status"], "invalid_response")
            self.assertIsNone(reply.payload)

    def test_authorization_model_expiry_and_duplicate_replay(self):
        for options in (dict(approved=False), dict(approved=1), dict(free_on=None),
                        dict(free_on="2000-01-01"), dict(key=""), dict(free_on=None, prices=())):
            with self.assertRaises(ValueError):
                self.client(**options)
        for item in (replace(ITEM, model="wrong"), replace(ITEM, duration=9),
                     replace(ITEM, crop=b"unapproved"), replace(ITEM, context=None)):
            self.assertEqual(self.client()(item, Event()).report["status"], "blocked")
        grant = self.client()
        with patch.object(map_api, "today", return_value="2099-12-31"):
            self.assertFalse(grant(ITEM, Event()).report["sent"])
        self.assertFalse(self.calls or self.db.exists())
        grant = self.client()
        self.assertEqual(grant(ITEM, Event()).report["action"], "wait")
        self.assertFalse(grant(ITEM, Event()).report["sent"])
        self.assertEqual(len(self.calls), 1)

    def test_timeout_and_revoke_cannot_fall_back_to_an_ask_or_retry(self):
        stop = Event()
        stop.set()
        self.assertFalse(self.client()(ITEM, stop).report["sent"])
        self.assertFalse(self.db.exists())
        for code in ("timeout", "cancelled"):
            calls = []
            def interrupt(key, body, *, stop):
                calls.append(1)
                if code == "timeout":
                    raise TimeoutError()
                return "cancelled", {}, ""
            with self.subTest(code=code):
                self.assertFalse(self.pair(transport=interrupt, output=self.root/(code+".json")))
                row = self.report["cases"]["A"]["vision"]
                self.assertEqual((row["status"], row["proposal"], row["final"], row["prompts"]),
                                 (code, None, "silent", []))
                self.assertEqual(calls, [1])

    def test_live_ticket_revoked_before_ask_returns_and_duplicate_event(self):
        s = simulated()
        self.addCleanup(s.book.close)
        entered, release = Event(), Event()
        def slow(key, body, *, stop):
            entered.set()
            release.wait(2)
            return response('{"action":"ask"}')
        channel = ModelChannel(ModelProvider(self.client(transport=slow), simulated=False,
                                             synthetic_only=True), Event())
        self.assertTrue(channel.arm_phone(s, vision.CONTEXT, approved=True))
        s.advance(10)
        event = REPLAY.make(s, "phone_held", signals=("hand",), duration=10)
        s.observe(event)
        channel.update(s, "fixture", 10)
        try:
            self.assertTrue(entered.wait(1))
            self.assertIsNone(s.observe(event))
            self.assertEqual(s.ignored["duplicate"], 1)
            self.assertFalse(channel.start(s, "fixture", 10, MODEL, event.event_id))
            s.review.configure(authorized=False, connected=True)
        finally:
            release.set()
            channel.worker.join(2)
        channel.poll(s, "fixture", 11)
        row = channel.records[event.event_id]
        self.assertEqual((row["status"], row["final"]), ("cancelled", "silent"))
        self.assertFalse(s.prompts or s.review.pending)
        with closing(sqlite3.connect(self.db)) as db:
            saved = json.loads(db.execute("SELECT result FROM probes").fetchone()[0])
            self.assertEqual((saved["status"], saved["action"]), ("cancelled", None))

    def test_paid_requires_explicit_rates_and_budget(self):
        rates = dict(MAP_API_KEY=KEY, FOCUS_MAP_MODEL=MODEL, FOCUS_DAILY_CNY="1",
                     FOCUS_MAP_INPUT_CNY_PER_M="1", FOCUS_MAP_OUTPUT_CNY_PER_M="2")
        for bad in (dict(send_pair=False), dict(verified_billing=True), dict(free_on=None),
                    dict(free_on=None, verified_billing=True, env=rates | {"FOCUS_DAILY_CNY": ".01"}),
                    dict(free_on=None, verified_billing=True, env=rates | {"FOCUS_MAP_INPUT_CNY_PER_M": "0"}),
                    dict(free_on=None, verified_billing=True, env=rates | {"FOCUS_MAP_OUTPUT_CNY_PER_M": ""})):
            with self.assertRaises(ValueError):
                self.pair(**bad)
        self.assertFalse(self.calls or self.db.exists() or self.output.exists())
        self.assertTrue(self.pair(free_on=None, verified_billing=True, env=rates))
        a = self.report["cases"]["A"]["vision"]
        self.assertEqual(Decimal(a["usage"]["estimate_cny"]), Decimal(".000366"))

    def test_free_vision_after_paid_usage_shares_stats_and_inflight_lock(self):
        def during_text(key, body, *, stop=None):
            self.assertFalse(self.client()(ITEM, Event()).report["sent"])
            return "ok", {"data": [{"id": MODEL}]}, ""
        text = map_api.FreeTextClient(KEY, self.db, free_on=map_api.today(), consent=True,
                                      limit=1, transport=during_text)
        self.assertTrue(text.check_model()["available"])
        with closing(sqlite3.connect(self.db)) as db:
            db.executemany("INSERT INTO probes VALUES (?, '0', 0, '{}')", [(map_api.today(),)]*38)
            db.commit()
            paid = self.client(free_on=None, prices=(Decimal(1), Decimal(1), Decimal(2)))
            self.assertEqual(paid(ITEM, Event()).report["status"], "ok")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 40)
            free = self.client()
            self.assertEqual(free(ITEM, Event()).report["status"], "ok")
            self.assertFalse(free(ITEM, Event()).report["sent"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 41)
        self.assertEqual(len(self.calls), 2)
