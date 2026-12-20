"""Synthetic JPEGs, fake MAP responses and a disposable quota ledger only."""
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from adapters import map_api
from adapters.sources import REPLAY
from app.web.models import ModelChannel, ModelProvider
from tests.test_d5_vision import ITEM, KEY, response
from tools import d5, d5_decoupled as exp, d5_vision as vision
from tools.replay import simulated


def facts(hand=True, paper=False):
    detail = {True: "左下角的笔记本", False: "无", None: "不确定"}[paper]
    return dict(phone_in_hand=hand, paper_visible=paper, paper_detail=detail)


class DecoupledReview(TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        self.enterContext(patch("socket.socket", side_effect=AssertionError("network forbidden")))
        self.db = Path(self.enterContext(TemporaryDirectory())) / "quota.sqlite3"
        self.frame = cv2.imencode(".jpg", np.zeros((8, 12, 3), np.uint8))[1].tobytes()
        self.calls = []

    def client(self, content, model=exp.MODELS[0]):
        def send(key, body, *, stop):
            self.calls.append(body)
            status, data, retry = response(content)
            data["model"] = model
            return status, data, retry

        return exp.FactClient(KEY, self.db, self.frame, model, approved=True,
                              free_on=map_api.today(), transport=send)

    def test_nine_combinations(self):
        expected = {(True, True): "wait", (True, False): "ask"}
        for pair in product((True, False, None), repeat=2):
            with self.subTest(pair=pair):
                self.assertEqual(exp.local_action(facts(*pair)), expected.get(pair, "uncertain"))

    def test_missing_extra_wrong_types_and_contradictory_detail(self):
        missing = [{k: v for k, v in facts().items() if k != field} for field in facts()]
        for bad in [None, [], *missing, facts() | {"action": "wait"}, facts(1),
                    facts() | {"paper_visible": 0}, facts() | {"phone_in_hand": "true"},
                    facts() | {"paper_detail": "左下方有书"}, facts(None, None) | {"paper_detail": "无"}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exp.local_action(bad)
        for detail in (None, True, "", "无", "不确定", "本" * 97, "左下\n角"):
            with self.subTest(detail=detail), self.assertRaises(ValueError):
                exp.local_action(facts(True, True) | {"paper_detail": detail})

    def test_reject_duplicate_keys_and_model_selected_action(self):
        raw = json.dumps(facts())
        invalid_types = json.dumps(dict(phone_in_hand="有用", paper_visible="有用",
                                        paper_detail="螺旋笔记本，带有黑色笔"))
        for bad in (invalid_types, '{"paper_visible":true,' + raw[1:], '{"action":"wait",' + raw[1:]):
            reply = self.client(bad)(ITEM, Event())
            self.assertEqual(reply.report["status"], "invalid_response")
            self.assertIsNone(reply.payload)

    def test_same_facts_only_prompt_and_actual_session_outcome(self):
        for model in exp.MODELS:
            for paper, status, final, prompts in ((True, "valid", "wait", []),
                                                   (False, "valid", "ask", [10]),
                                                   (None, "uncertain", "silent", [])):
                client = self.client(json.dumps(facts(True, paper)), model)
                run = d5.experiment(vision.CONTEXT.agreement, provider=ModelProvider(
                    client, simulated=False, synthetic_only=True))
                row = run["review"]
                self.assertEqual((row["status"], row["final"], run["prompts"]), (status, final, prompts))
                self.assertEqual(self.calls[-1]["model"], model)
        self.assertEqual(len(self.calls), 6)
        messages = self.calls[0]["messages"]
        self.assertTrue(all(body["messages"] == messages for body in self.calls))
        prompt = messages[0]["content"][0]["text"]
        for forbidden in (vision.CONTEXT.agreement, vision.CONTEXT.task, "action", "ask", "wait", "提醒", "有用"):
            self.assertNotIn(forbidden, prompt)

    def test_queued_ask_discarded_on_revocation_or_at_eight_seconds(self):
        for status, now in (("cancelled", 11), ("timeout", 18)):
            with self.subTest(status=status):
                s = simulated()
                self.addCleanup(s.book.close)
                provider = ModelProvider(self.client(json.dumps(facts())), simulated=False, synthetic_only=True)
                channel = ModelChannel(provider, Event())
                self.assertTrue(channel.arm_phone(s, vision.CONTEXT, approved=True))
                s.advance(10)
                event = REPLAY.make(s, "phone_held", signals=("hand",), duration=10)
                s.observe(event)
                channel.update(s, "fixture", 10)
                channel.worker.join(2)
                self.assertFalse(channel.worker.is_alive())
                if status == "cancelled":
                    s.review.configure(authorized=False, connected=True)
                channel.poll(s, "fixture", now)
                row = channel.records[event.event_id]
                self.assertEqual((row["status"], row["final"]), (status, "silent"))
                s.advance(.25)
                s.observe(REPLAY.make(s, "phone_held", signals=("hand",), duration=10.25))
                self.assertFalse(s.prompts or s.review.pending)
                self.assertEqual(s.model_calls, 1)

    def test_pinned_run_order_failure_stop_and_no_overwrite(self):
        for mode, total in (("missing", 1), ("timeout", 2), ("complete", 5)):
            with self.subTest(mode=mode):
                self.calls.clear()
                path = self.db.with_name(mode + ".json")

                def send(key, body, *, stop=None):
                    self.calls.append(body)
                    if body is None:
                        ids = exp.MODELS[:1] if mode == "missing" else exp.MODELS
                        return "ok", {"data": [{"id": m} for m in ids]}, ""
                    if mode == "timeout":
                        raise TimeoutError
                    status, data, retry = response(json.dumps(facts()))
                    data["model"] = body["model"]
                    return status, data, retry

                def run():
                    return exp.run(KEY, approved=True, free_on=map_api.today(), ledger=self.db,
                                   output=path, transport=send)

                if mode == "complete":
                    report = run()
                    self.assertEqual(report["status"], "completed")
                    self.assertEqual([b["model"] for b in self.calls[1:]],
                                     [m for m in exp.MODELS for _ in "AB"])
                    self.assertEqual([b["messages"] for b in self.calls[1:3]],
                                     [b["messages"] for b in self.calls[3:]])
                    self.assertFalse(report["cases"]["A"]["decoupled"][exp.MODELS[1]]["matches_expected"])
                else:
                    with self.assertRaises(RuntimeError):
                        run()
                    self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "stopped")
                with self.assertRaises(FileExistsError):
                    run()
                self.assertEqual(len(self.calls), total)
                self.assertNotIn(KEY, path.read_text(encoding="utf-8"))
                self.assertNotIn("base64", path.read_text(encoding="utf-8"))
