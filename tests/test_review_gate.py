"""D1 response review contract. There is no transport in this suite."""
import unittest
from adapters.minicpm import ReviewGate


class ReviewGateTest(unittest.TestCase):
    def setUp(self):
        self.payload = dict(event_id="f1", action="ask", evidence=["f1"],
                            message="需要继续吗？", needs_confirmation=True)
        self.gate = ReviewGate()
        self.gate.configure(authorized=True, connected=True)
        self.req = self.gate.begin("s1", 1, "f1", 2)

    def test_accept_once(self):
        self.assertIsNone(self.gate.begin("s1", 1, "f2", 2.01))
        self.assertEqual(self.gate.finish(self.req, self.payload, "s1", 1, 9.99).action, "ask")
        self.assertIsNone(self.gate.finish(self.req, self.payload, "s1", 1, 9.991))

    def test_stale_answer_does_not_cancel_new_request(self):
        second = self.gate.begin("s1", 1, "f1", 10.5)
        self.assertIsNotNone(second)
        self.assertIsNone(self.gate.finish(self.req, self.payload, "s1", 1, 11))
        self.assertEqual(self.gate.finish(second, self.payload, "s1", 1, 11).action, "ask")

    def test_revision_session_and_deadline(self):
        for session, version, now in [("s1",2,3),("s2",1,2.1),("s1",1,10),
                                      ("s1",1,1),("s1",1,float("nan"))]:
            with self.subTest(session=session, version=version, now=now):
                gate=ReviewGate()
                gate.configure(authorized=True,connected=True)
                req=gate.begin("s1", 1, "f1", 2)
                self.assertIsNone(gate.finish(req, self.payload, session, version, now))
                self.assertIsNone(gate.pending)

    def test_mismatched_and_malformed(self):
        for change in ({"event_id":"f2"}, {"evidence":["f2"]}, {"needs_confirmation":0},
                       {"action":"save"}, {"message":" "}, {"message":"bad\nreply"}):
            gate=ReviewGate()
            gate.configure(authorized=True,connected=True)
            req=gate.begin("s1", 1, "f1", 2)
            self.assertIsNone(gate.finish(req, self.payload | change, "s1", 1, 3))
