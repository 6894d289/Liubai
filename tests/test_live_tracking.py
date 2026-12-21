"""Synthetic observations only. No camera, model, system activity or saved notebook."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

from adapters.camera import Packet
from adapters.sources import WINDOWS
from adapters.vision import Frame
from app.sensors import Sensors
from coach.notebook import Notebook
from coach.sensing import Tracker, analysis_ttl
from coach.session import FRESHNESS, Session
from tests.test_sensing import DESK, FACE, HOLD


class LiveTrackingTests(TestCase):
    def test_analysis_ttl(self):
        self.assertEqual([analysis_ttl(dt) for dt in (.25, .5, 1, 2)], [1.25, 1.5, 2.5, 4.5])

    def test_calibration_requires_three_stable_fresh_analyses(self):
        for dt in (.5, 1, 2):
            with self.subTest(interval=dt):
                tracker = Tracker()
                for i in range(2):
                    tracker.process(FACE, i*dt, interval=dt)
                with self.assertRaises(ValueError):
                    tracker.calibrate("screen", 1.5*dt)
                tracker.process(FACE, 2*dt, interval=dt)
                tracker.calibrate("screen", 2.95*dt)
                self.assertEqual(tracker.cal.screen, FACE.pose)
                for i in range(3, 6):
                    tracker.process(replace(FACE, pose=(1, 27)), i*dt, interval=dt)
                with self.assertRaises(ValueError):
                    tracker.calibrate("notebook", 5*dt + analysis_ttl(dt) + .1)
                tracker.process(FACE, 6*dt, interval=dt)
                with self.assertRaises(ValueError):
                    tracker.calibrate("notebook", 6*dt)

    def test_mixed_schedule_preserves_real_time_without_backdating_a_gap(self):
        tracker = Tracker()
        schedule = [(0, .5), (.5, .5), (1, 2), (3, 2), (5, .5), (5.5, .5), (6, 1), (7, 1), (8, 2), (10, .5)]
        cues = [c for now, dt in schedule for c in tracker.process(HOLD, now, interval=dt)]
        self.assertNotIn("phone_lost", [c.kind for c in cues])
        self.assertEqual((cues[-1].kind, cues[-1].duration), ("phone_held", 10))
        # The 10.5 s analysis was missed. Switching to a two-second period at
        # 11 s cannot count that unobserved time toward the previous grip.
        cues = tracker.process(HOLD, 11, interval=2)
        self.assertEqual([c.kind for c in cues], ["phone_lost"])
        self.assertEqual(tracker.process(HOLD, 13, interval=2)[-1].duration, 2)
        self.assertEqual([c.kind for c in tracker.process(HOLD, 17, interval=2)], ["phone_lost"])

    def test_slow_analysis_does_not_bridge_negative_evidence(self):
        for negative in (FACE, replace(HOLD, contact=False), replace(HOLD, ambiguous=True), Frame("dark")):
            with self.subTest(frame=negative):
                tracker = Tracker()
                tracker.process(HOLD, 0, interval=2)
                tracker.process(HOLD, 2, interval=2)
                cues = tracker.process(negative, 4, interval=2)
                self.assertTrue(any(c.kind in {"phone_lost", "unknown"} for c in cues))
                self.assertIsNone(tracker.held_since)
                self.assertFalse(any(c.kind == "phone_down" for c in cues))
                tracker.process(HOLD, 6, interval=2)
                self.assertEqual(tracker.process(HOLD, 8, interval=2)[-1].duration, 2)

    def test_low_rate_dock_confirms_return_once(self):
        tracker = Tracker()
        tracker.cal.set_dock(*DESK.phone.center)
        frames = [HOLD, HOLD, DESK, DESK, DESK]
        events = [c.kind for i, frame in enumerate(frames) for c in tracker.process(frame, 2*i, interval=2)]
        self.assertEqual(events.count("phone_down"), 1)
        self.assertEqual(tracker.phone, "dock")
        self.assertIsNone(tracker.held_since)

    def test_ten_seconds_triggers_one_candidate_and_age_is_bounded(self):
        for dt in (.5, 1, 2):
            with self.subTest(interval=dt):
                s = Session(Notebook(), simulated=False)
                self.addCleanup(s.book.close)
                s.start("合成阅读任务", allow_once=False)
                s.enable_source("camera", True)
                s.enable_source("windows", True)
                s.vision_enabled = True
                sensors = Sensors(s)
                sensors.feed = SimpleNamespace(mode="camera")
                for i in range(int(10/dt)+1):
                    s.advance(dt if i else 0)
                    self.assertTrue(sensors.consume(Packet(s.now, HOLD, 1, 1/dt, interval=dt), s.now))
                    if s.now < 10:
                        self.assertIsNone(s.phone_review_event)
                event = s.phone_review_event
                self.assertTrue(event)
                self.assertEqual(s.entries[-1].decision.reason, "phone_review_pending")
                self.assertEqual(s.camera_ttl, analysis_ttl(dt))
                s.advance(s.camera_ttl)
                self.assertTrue(sensors.fresh(s.now))
                self.assertTrue(s.phone_review_current(event))
                self.assertIsNone(s.observe(WINDOWS.make(s, "idle", at=s.now-FRESHNESS-.01)))
                self.assertEqual(s.ignored["stale"], 1)
                s.advance(.01)
                self.assertFalse(sensors.fresh(s.now))
                self.assertFalse(s.phone_review_current(event))
                s.enable_source("camera", False)
                self.assertEqual(s.camera_ttl, FRESHNESS)
