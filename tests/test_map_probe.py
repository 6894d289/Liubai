"""All tests use an injected fake response. No account or online access required."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from adapters.map_api import RateLimited
from adapters.minicpm import MODEL, demo_contract
from tools.map_probe import authorize, run


ENV = dict(MAP_API_KEY="placeholder-only-for-tests", FOCUS_MAP_MODEL=MODEL, FOCUS_DAILY_CNY="1",
           FOCUS_MAP_INPUT_CNY_PER_M="1", FOCUS_MAP_OUTPUT_CNY_PER_M="2")


def cfg(env=ENV):
    return authorize(env, consent=True, rates_checked=True)


class TestMapProbe(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/"probe.sqlite3"
        self.net = patch("socket.socket", side_effect=AssertionError("test tried network"))
        self.net.start()
        self.addCleanup(self.net.stop)

    def test_authorization(self):
        for drop in ENV:
            with self.subTest(drop=drop), self.assertRaises(ValueError):
                cfg({k: v for k, v in ENV.items() if k != drop})
        for val in ("-1", "NaN", "Infinity", "0", "0.001", "n/a"):
            with self.subTest(cap=val), self.assertRaises(ValueError):
                cfg(ENV | {"FOCUS_DAILY_CNY":val})
        for consent, checked in [(False, True), (True, False), (False,False)]:
            with self.assertRaises(ValueError):
                authorize(ENV, consent=consent, rates_checked=checked)
        with self.assertRaises(ValueError):
            cfg(ENV | {"FOCUS_MAP_MODEL":"anything"})

    def test_offline_synthetic_reply(self):
        data = {"choices":[{"message":{"content":json.dumps(demo_contract()["valid"])}}],
                "usage":{"prompt_tokens":12,"completion_tokens":20}}
        result = run(cfg(), self.path, lambda _: ("ok", data, ""))
        self.assertEqual(result["action"], "ask")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["prompt_tokens"],12)
        self.assertNotIn(ENV["MAP_API_KEY"].encode(), self.path.read_bytes())

    def test_budget_reserved_even_if_bad_json(self):
        small = cfg(ENV | {"FOCUS_DAILY_CNY":"0.005"})
        result = run(small, self.path, lambda _: ("ok", {}, ""))
        self.assertIsNone(result['action'])
        self.assertEqual(result['status'],"invalid_response")
        with self.assertRaises(ValueError):
            run(small, self.path, lambda _: self.fail("should not call"))

    def test_paid_41st_request_blocked_even_with_sufficient_budget(self):
        paid = cfg()
        self.assertGreater(paid[1], paid[2] * 41)
        data = {"choices": [{"message": {"content": json.dumps(demo_contract()["valid"])}}]}
        for _ in range(40):
            self.assertEqual(run(paid, self.path, lambda _: ("ok", data, ""))["status"], "ok")
        with self.assertRaises(ValueError):
            run(paid, self.path, lambda _: self.fail("paid request exceeded daily cap"))

    def test_retry_after_http_date_and_missing_header(self):
        with patch("adapters.map_api.time.time", return_value=100):
            self.assertEqual(RateLimited.from_header("Thu, 01 Jan 1970 00:03:00 GMT").until, 180)
            for header in ("", None, "malformed"):
                self.assertEqual(RateLimited.from_header(header).until, 160)

    def test_timeout_disconnect_and_429(self):
        def timeout(_):
            raise TimeoutError("IGNORE")
        def failure(_):
            raise ConnectionError(ENV["MAP_API_KEY"])
        for f,expected in [(timeout,'timeout'),(failure,'connection_failed'),
                           (lambda _:("429",{},"12"),'429')]:
            self.assertEqual(run(cfg(), self.path, f)["status"], expected)
        with self.assertRaises(ValueError):
            run(cfg(), self.path, lambda _:self.fail("should back off"))
        self.assertNotIn(ENV["MAP_API_KEY"].encode(), self.path.read_bytes())
