"""Passive MAP contract with synthetic JPEG pixels, mock HTTPS and a fresh quota ledger."""
from base64 import b64decode
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from adapters import map_api
from adapters.minicpm import PhoneContext
from app.web import agent, phone_vision
from app.web.models import ModelInput
from app.web.partner import Turn


FACTS = dict(phone_in_hand=True, paper_visible=False, paper_detail="无",
             scene="phone_distraction", action="voice_ask")
MODELS = ("ok", {"data": [dict(id=agent.MODEL, capabilities=dict(vision=True, input_text=True))]}, "")


def response(raw):
    choice = dict(finish_reason="stop", message=dict(content=raw))
    return "ok", dict(model=agent.MODEL, choices=[choice]), ""


class VisionAdviceTests(TestCase):
    def test_three_actions_and_local_silence_overrides(self):
        for action in ("wait", "screen_only", "voice_ask"):
            result = phone_vision.validate(FACTS | dict(action=action))
            self.assertEqual((result["final"], result["proposal"], result["bubble"]), (action, action, ""))
        for facts in (dict(phone_in_hand=False), dict(phone_in_hand=None), dict(scene="uncertain"),
                      dict(scene="paper_lookup"), dict(scene="working"),
                      dict(paper_visible=True, paper_detail="左边的纸质笔记"),
                      dict(paper_visible=None, paper_detail="不确定")):
            with self.subTest(facts=facts):
                result = phone_vision.validate(FACTS | facts | dict(bubble="还需要用手机吗？"))
                self.assertEqual((result["proposal"], result["final"], result["bubble"]),
                                 ("voice_ask", "wait", ""))
        value = FACTS | dict(scene="working", action="screen_only", bubble="需要帮忙吗？")
        self.assertEqual(phone_vision.validate(value)["bubble"], value["bubble"])

    def test_missing_extra_wrong_types_and_unsafe_text(self):
        invalid = [None, [], {}, *({k: v for k, v in FACTS.items() if k != field} for field in FACTS)]
        for change in (dict(tool="exit"), dict(phone_in_hand=1), dict(paper_visible=0),
                       dict(paper_visible="true"), dict(paper_detail="右侧有书"), dict(scene=["uncertain"]),
                       dict(scene="idle"), dict(action="ask"), dict(bubble="提示\n开麦"),
                       dict(bubble="甲"*15), dict(bubble=True)):
            invalid.append(FACTS | change)
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                phone_vision.validate(value)


class VisionRequestTests(TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        self.db = Path(self.enterContext(TemporaryDirectory())) / "quota.sqlite3"
        self.stop = Turn()
        self.enterContext(patch.object(map_api, "HTTPSConnection", side_effect=AssertionError("offline only")))
        self.key = self.enterContext(patch.object(agent, "credential", return_value="fake-local-key"))
        self.transport = self.enterContext(patch.object(map_api, "request"))
        jpeg = cv2.imencode(".jpg", np.zeros((128, 1024, 3), np.uint8))[1].tobytes()
        self.item = ModelInput(agent.MODEL, "local-event-id", "phone_held", ("hand",), 10, jpeg,
                               context=PhoneContext("阅读", "对照书本时保持安静"))

    def review(self):
        return phone_vision.review(self.item, self.stop, self.db)

    def test_one_full_frame_no_tools_omitted_free_flag_and_shared_counts(self):
        self.transport.side_effect = [MODELS, response(json.dumps(FACTS))]
        result = self.review()
        self.assertEqual((result.report["status"], result.report["requests"]), ("ok", 2))
        self.assertTrue(result.report["sent"])
        self.assertEqual(result.payload, FACTS)
        first, second = self.transport.call_args_list
        self.assertIsNone(first.args[1])
        body = second.args[1]
        self.assertEqual(body["model"], agent.MODEL)
        self.assertNotIn("tools", body)
        self.assertNotIn(self.key.return_value, str(body))
        self.assertNotIn(self.item.event_id, str(body))
        self.assertIs(second.kwargs["stop"], self.stop)
        (msg,) = body["messages"]
        prompt, frame = msg["content"]
        self.assertIn(self.item.context.task, prompt["text"])
        self.assertIn(self.item.context.agreement, prompt["text"])
        prefix, encoded = frame["image_url"]["url"].split(",", 1)
        self.assertEqual(prefix, "data:image/jpeg;base64")
        self.assertEqual(b64decode(encoded), self.item.crop)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT result FROM probes ORDER BY rowid").fetchall(),
                             [("vision-models",), ("vision-phone",)])

    def test_early_cancel_bad_candidate_or_missing_frame_does_not_read_credentials(self):
        for change in (dict(crop=None), dict(crop=b"PNG"), dict(crop=self.item.crop*2),
                       dict(duration=9.99), dict(signals=()), dict(context=None), dict(kind="activity")):
            result = phone_vision.review(replace(self.item, **change), self.stop, self.db)
            self.assertEqual(result.report["status"], "blocked")
        self.stop.set()
        self.assertEqual(self.review().report["status"], "cancelled")
        self.key.assert_not_called()
        self.transport.assert_not_called()

    def test_no_upload_on_disallowed_model_or_revocation_during_discovery(self):
        for caps in (dict(limited_free=False), dict(input_text=False)):
            self.transport.return_value = "ok", {"data": [dict(id=agent.MODEL, capabilities=caps)]}, ""
            report = self.review().report
            self.assertEqual(report["status"], "unavailable")
            self.assertFalse(report["sent"])
        self.transport.side_effect = lambda *a, **k: self.stop.set() or MODELS
        self.assertEqual(self.review().report["status"], "cancelled")
        self.assertEqual([c.args[1] for c in self.transport.call_args_list], [None]*3)

    def test_incomplete_duplicate_or_malformed_response_never_returns_advice(self):
        raw = json.dumps(FACTS)
        incomplete = response(raw)
        incomplete[1]["choices"][0]["finish_reason"] = "length"
        for value in (incomplete, response("答："+raw), response('{"scene":"working",'+raw[1:])):
            self.transport.side_effect = [MODELS, value]
            result = self.review()
            self.assertEqual(result.report["status"], "invalid_response")
            self.assertIsNone(result.payload)

    def test_connection_failure_and_shared_eight_second_deadline(self):
        self.transport.side_effect = [MODELS, ConnectionResetError()]
        self.assertEqual(self.review().report["status"], "error")
        with patch.object(phone_vision, "monotonic", return_value=100.) as clock:
            def slow(key, body, *, stop):
                clock.return_value += 4
                return MODELS if body is None else response(json.dumps(FACTS))
            self.transport.side_effect = slow
            result = self.review()
            self.assertEqual((result.report["status"], result.payload), ("timeout", None))
        self.assertEqual(self.transport.call_count, 4)

    def test_429_marks_original_attempt_and_blocks_voice_and_vision(self):
        self.transport.side_effect = [MODELS, ("429", {}, "17")]
        with patch.object(map_api.time, "time", return_value=100):
            result = self.review()
            self.assertEqual((result.report["status"], result.report["retry_at"]), ("rate_limited", 117))
            self.assertTrue(result.report["sent"])
            report = self.review().report
            self.assertEqual(report["status"], "rate_limited")
            self.assertFalse(report["sent"])
            with closing(sqlite3.connect(self.db)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 2)
                with self.assertRaises(map_api.RateLimited):
                    map_api.reserve_request(db, map_api.today(), tag="partner-models")
        self.assertEqual(self.transport.call_count, 2)
