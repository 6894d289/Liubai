"""Synthetic pixels and model outputs only. No camera or model initialization."""
from importlib.util import find_spec
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock

from adapters.vision import Box, Vision
from coach.sensing import Tracker


@skipUnless(find_spec("numpy") and find_spec("cv2"), "requires the local vision environment")
class LiveVisionTests(TestCase):
    def setUp(self):
        import cv2
        import numpy as np

        self.pixels = np.zeros((72, 96, 3), dtype=np.uint8)
        self.pixels[:, ::2] = 180
        model = self.model = Vision.__new__(Vision)
        model.cv, model.mp, model.face, model.hands = cv2, Mock(), Mock(), Mock()
        model.mp.Image.return_value = SimpleNamespace(width=96, height=72)
        model.face.detect.return_value = SimpleNamespace(
            face_landmarks=[[]], facial_transformation_matrixes=[np.eye(4)], face_blendshapes=[])
        model._detections = Mock(return_value=[])
        hand = [SimpleNamespace(x=.5, y=.5) for _ in range(21)]
        hand[0].x = .38
        model.hands.detect.return_value.hand_landmarks = [hand]
        model._near_hands = Mock(return_value=[Box(.375, .25, .25, .5, .81)])

    def test_live_idle_keeps_face_and_objects_but_skips_hands_and_crop(self):
        m = self.model
        m._detections.return_value = [("person", .9, 0, 0, 96, 72), ("book", .8, 20, 30, 15, 12)]
        for _ in range(20):
            frame = m.analyze(self.pixels, live=True)
            self.assertEqual((frame.faces, frame.people, frame.book), (1, 1, True))
            self.assertEqual((frame.hands, frame.phone, frame.contact, frame.local_check), (0, None, False, False))
        self.assertEqual((m.face.detect.call_count, m._detections.call_count), (20, 20))
        m.hands.detect.assert_not_called()
        m._near_hands.assert_not_called()

    def test_live_candidate_confirms_contact_and_refines_only_weak_box(self):
        m = self.model
        for score in (.44, .9):
            m._detections.return_value = [("cell phone", score, 36, 18, 24, 36)]
            frame = m.analyze(self.pixels, live=True)
            self.assertTrue(frame.contact and frame.upright)
            self.assertEqual(frame.phone.score, max(score, .81))
            self.assertEqual(frame.local_check, score == .44)
        self.assertEqual(m.hands.detect.call_count, 2)
        m._near_hands.assert_called_once()

    def test_tracking_miss_and_public_default_keep_original_crop_path(self):
        m = self.model
        tracked = m.analyze(self.pixels, live=True, tracking=True)
        replay = m.analyze(self.pixels)
        self.assertTrue(tracked.contact and tracked.local_check)
        self.assertEqual(tracked, replay)
        self.assertFalse(m.analyze(self.pixels, local_check=False).local_check)
        self.assertEqual((m.hands.detect.call_count, m._near_hands.call_count), (3, 2))

    def test_no_face_with_person_is_still_covered_and_cannot_report_grip(self):
        m = self.model
        m.face.detect.return_value.face_landmarks = []
        m._detections.return_value = [("person", .8, 0, 0, 96, 72)]
        tracker = Tracker()
        for second in range(6):
            tracker.process(m.analyze(self.pixels, live=True), second)
            self.assertEqual((tracker.pose, tracker.phone), ("covered", "unknown"))
        m.hands.detect.assert_not_called()
