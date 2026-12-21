"""Camera requests with synthetic pixels and a fake feed. No native devices."""
from contextlib import nullcontext
import os
from queue import Queue
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from adapters import camera
from adapters.vision import Frame
from app.web.bridge import Bridge
from app.web.inputs import Inputs
from app.web.resources import Budget
from coach.notebook import Notebook
from coach.session import Session


class DeskFrameTests(unittest.TestCase):
    def setUp(self):
        self.session = Session(Notebook(), simulated=False)
        self.addCleanup(self.session.book.close)
        self.bridge = Bridge()
        self.factory = Mock(side_effect=lambda mode: Mock(mode=mode, slow=None))
        self.inputs = Inputs(self.bridge, self.session, feed_factory=self.factory)
        self.sensors = self.inputs.sensors
        self.addCleanup(self.sensors.close)

    def test_off_and_sample_cannot_capture(self):
        self.assertEqual(self.inputs.desk_frame(1), ("camera_off", None))
        self.factory.assert_not_called()
        self.sensors.start_camera("sample", 1)
        self.assertEqual(self.inputs.desk_frame(2), ("camera_off", None))
        self.sensors.feed.request_desk.assert_not_called()

    def test_fresh_once_never_shared_with_hidden_preview(self):
        self.sensors.start_camera("camera", 1)
        feed = self.sensors.feed
        self.assertEqual(self.inputs.desk_frame(2), ("waiting", None))
        for at, jpeg in ((1.95, b"prior"), (2.1, None), (2.2, b"private")):
            packet = camera.Packet(at, Frame(), 10, 4, b"thumbnail", desk=jpeg)
            feed.poll.return_value = packet, 0
            self.inputs.poll(2.25, Budget(1))
            self.assertIsNone(self.inputs.png)
            if at < 2.2:
                self.assertEqual(self.inputs.desk_frame(2.25), ("waiting", None))
        # A later detector-only frame may arrive before the tool polls again.
        self.sensors.consume(camera.Packet(2.24, Frame(), 10, 4), 2.25)
        self.assertNotIn("private", repr(packet))
        self.assertNotIn("private", repr(self.inputs.info(2.25)))
        self.assertEqual(self.inputs.desk_frame(2.25), ("ok", b"private"))
        self.assertEqual(feed.request_desk.call_args_list, [call(True), call(False)])
        feed.preview.assert_not_called()
        self.assertEqual(self.inputs.desk_frame(2.3), ("waiting", None))

    def test_same_clock_tick_only_accepts_current_desk_request(self):
        feed = object.__new__(camera.CameraFeed)
        feed.mode, feed.out, feed.process = "camera", Queue(), Mock()
        feed.live = SimpleNamespace(desk=SimpleNamespace(value=0), wake=Event(), photos=Queue(), previews=Queue())
        feed.created, feed.last, feed.status, feed.desk_id = 1., None, SimpleNamespace(value=1), 0
        feed.close = Mock()
        self.sensors.feed = feed
        with patch.object(camera, "time") as clock:
            clock.monotonic.return_value = 2.
            self.inputs.desk_frame(2.)
            self.inputs.cancel_desk_frame()
            self.inputs.desk_frame(2.)
            for number in (1, 2):
                feed.live.photos.put(camera.Packet(2., None, 0, 0, desk=bytes([number]), desk_id=number))
                self.inputs.poll(2., Budget(1))
                self.assertEqual(self.inputs.desk_frame(2.), ("waiting", None) if number == 1 else ("ok", bytes([2])))
        self.assertEqual(self.sensors.frames, 0)

    def test_cancel_staleness_and_task_change_drop_pending_pixels(self):
        self.sensors.start_camera("camera", 1)
        for t, cancel in ((2, self.inputs.cancel_desk_frame), (3, lambda: self.sensors.begin(3.25))):
            self.inputs.desk_frame(t)
            self.sensors.consume(camera.Packet(t+.1, Frame(), 10, 4, desk=b"discard"), t+.15)
            cancel()
            self.assertEqual(self.inputs.desk_frame(t+.3), ("waiting", None))
        self.sensors.consume(camera.Packet(4, Frame(), 10, 4, desk=b"expired"), 4)
        self.sensors.consume(camera.Packet(5.2, Frame(), 10, 4), 5.2)
        self.assertEqual(self.inputs.desk_frame(5.26), ("waiting", None))
        self.sensors.stop_camera()
        self.assertEqual(self.inputs.desk_frame(6), ("camera_off", None))
        self.assertIsNone(self.sensors._desk_jpeg)

    def test_only_current_voice_camera_can_use_pet_visibility(self):
        tab = self.bridge.pet_tab = "desktop_subscription"
        self.bridge.streams[tab] = object()
        self.bridge.call = SimpleNamespace(tab=tab, stop=Event())
        self.inputs.view(tab, dict(order=1, screen="pet", visible=True, preview="", chart=False), 1)
        budget = Budget(1)
        self.sensors.start_camera("camera", 1)
        self.inputs.settle(1, budget)
        self.assertFalse(self.sensors.active)
        self.sensors.start_camera("camera", 2)
        self.sensors.windows = Mock()
        self.inputs.camera_tab = tab
        self.inputs.settle(2, budget)
        self.assertEqual(self.sensors.mode, "camera")
        self.assertIsNone(self.sensors.windows)
        self.bridge.call.stop.set()
        self.inputs.settle(3, budget)
        self.assertFalse(self.sensors.active)
        self.assertIsNone(self.inputs.camera_tab)
        self.bridge.call.stop.clear()
        self.sensors.start_camera("camera", 4)
        self.inputs.camera_tab = tab
        self.inputs.desk_frame(4)
        self.bridge.streams.clear()
        self.inputs.settle(4.1, budget)
        self.assertFalse(self.sensors.active)
        self.assertIsNone(self.inputs.camera_tab)

    def test_worker_uses_one_source_frame_before_inference_resize(self):
        import cv2
        import numpy as np

        raw = np.full((720, 1280, 3), 90, dtype=np.uint8)
        model = SimpleNamespace(cv=cv2, analyze=Mock(return_value=Frame()))
        cap = Mock()
        cap.read.return_value = True, raw
        request, halt, packets = SimpleNamespace(value=0), Event(), []

        def collect(packet):
            packets.append(packet)
            if len(packets) == 1:
                request.value = 1
            elif len(packets) == 3:
                halt.set()

        out = Mock(put_nowait=collect)
        live = SimpleNamespace(desk=request, photos=out, previews=Mock(), wake=Event())
        perf = dict(available_mib=2048, commit_pct=50)
        with (patch.dict(os.environ), patch.object(camera, "system_sample", return_value=(perf,)),
              patch.object(camera, "Vision", return_value=nullcontext(model)),
              patch.object(camera, "capture", return_value=nullcontext(cap)),
              patch.object(cv2, "VideoCapture", side_effect=AssertionError("real capture"))):
            camera._worker("camera", out, halt, (Event(), live), SimpleNamespace(value=0))
        self.assertEqual([bool(p.desk) for p in packets], [False, True, False])
        self.assertFalse(any(p.preview for p in packets))
        live.previews.put_nowait.assert_not_called()
        self.assertIsNone(packets[1].facts)
        self.assertEqual(model.analyze.call_count, 2)
        self.assertEqual(model.analyze.call_args.args[0].shape[:2], (432, 768))
        jpeg = packets[1].desk
        self.assertTrue(jpeg.startswith(b"\xff\xd8\xff") and jpeg.endswith(b"\xff\xd9"))
        decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape[:2], (576, 1024))
