"""Exercise the live loop without a device, model weights or wall-clock sleeps."""
from concurrent.futures import Future
from contextlib import nullcontext
from queue import Queue
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from adapters import camera
from tests.test_sensing import DESK, FACE, HOLD


class CameraCadenceTests(TestCase):
    def simulate(self, facts, *, visible=True, slow=False, photo=False):
        clock = SimpleNamespace(now=0.)
        clock.monotonic = lambda: clock.now
        halt, show, reduced = Event(), Event(), Event()
        if visible:
            show.set()
        if slow:
            reduced.set()
        live = SimpleNamespace(wake=Mock(), desk=SimpleNamespace(value=0), photos=Mock(), previews=Mock())
        out, cap, model = Mock(), Mock(), Mock()
        model.analyze.return_value = facts
        cap.read.return_value = True, object()

        def advance(delay):
            self.assertLess(live.wake.wait.call_count, 80)
            self.assertGreater(delay, 0)
            if photo and clock.now < .3 <= clock.now+delay:
                live.desk.value = 1
                clock.now = .3
            else:
                clock.now += delay
            if clock.now >= 3.99:
                halt.set()

        def submit(fn, *args):
            result = Future()
            result.set_result(fn(*args))
            return result

        live.wake.wait.side_effect = advance
        with (patch.object(camera, "time", clock),
              patch.object(camera, "ThreadPoolExecutor", return_value=nullcontext(SimpleNamespace(submit=submit))),
              patch.object(camera, "fit_bgr", return_value="small"),
              patch.object(camera, "preview_png", return_value=b"png"),
              patch.object(camera, "desk_jpeg", return_value=b"jpeg")):
            code = camera._live_camera(model, cap, out, halt, None, show, live, reduced, Mock())
        self.assertEqual(code, 0)
        self.assertEqual(out.put_nowait.call_count, model.analyze.call_count)
        return model.analyze, cap.read.call_count, live

    def test_visible_preview_independent_of_analysis_and_shedding(self):
        for facts, slow, count in [(FACE, False, 4), (HOLD, False, 8), (HOLD, True, 2)]:
            with self.subTest(phone=bool(facts.phone), slow=slow):
                analyze, _, live = self.simulate(facts, slow=slow)
                self.assertEqual(live.previews.put_nowait.call_count, 24)
                self.assertIsNone(live.previews.put_nowait.call_args.args[0].facts)
                self.assertEqual(analyze.call_count, count)
                analyze.assert_called_with("small", live=True, tracking=bool(facts.contact))
        self.assertEqual(camera.analysis_interval(DESK, False, False), .5)
        self.assertEqual(camera.analysis_interval(DESK, True, False), 1)
        self.assertEqual(camera.analysis_interval(FACE, True, False), 1)

    def test_blocked_analysis_does_not_block_preview_or_stack_inference(self):
        halt, show, release, started = Event(), Event(), Event(), Event()
        show.set()
        cap, model = Mock(), Mock()
        cap.read.return_value = True, object()
        live = SimpleNamespace(wake=Event(), desk=SimpleNamespace(value=0), previews=Mock())

        def blocked(*args, **kwargs):
            started.set()
            return FACE if release.wait(2) else None

        def draw(packet):
            if live.previews.put_nowait.call_count == 3:
                halt.set()
                release.set()

        model.analyze.side_effect = blocked
        live.previews.put_nowait.side_effect = draw
        with (patch.object(camera, "fit_bgr", return_value="small"),
              patch.object(camera, "preview_png", return_value=b"png")):
            self.assertEqual(camera._live_camera(model, cap, Mock(), halt, None, show, live, None, Mock()), 0)
        self.assertTrue(started.is_set())
        model.analyze.assert_called_once()
        self.assertEqual(live.previews.put_nowait.call_count, 3)

    def test_hidden_reader_sleeps_until_analysis_or_one_shot_photo(self):
        for slow, count in [(False, 4), (True, 2)]:
            analyze, reads, live = self.simulate(FACE, visible=False, slow=slow, photo=True)
            live.previews.put_nowait.assert_not_called()
            self.assertEqual((reads, analyze.call_count), (count+1, count))
            live.photos.put_nowait.assert_called_once_with(camera.Packet(.3, None, 0, 0., desk=b"jpeg", desk_id=1))

    def test_preview_cannot_keep_stalled_detector_alive(self):
        feed = object.__new__(camera.CameraFeed)
        feed.mode, feed.out, feed.process, feed.status = "camera", Queue(), Mock(), SimpleNamespace(value=1)
        feed.live = SimpleNamespace(photos=Queue(), previews=Queue())
        feed.out.put(camera.Packet(10, HOLD, 100, .5, interval=2))
        with patch.object(camera, "time") as clock:
            clock.monotonic.return_value = 12
            self.assertEqual(feed.poll()[0].facts, HOLD)
            for at in (14, 16):
                clock.monotonic.return_value = at
                feed.live.previews.put(camera.Packet(at, None, 0, 0, preview=b"p"))
                self.assertEqual(feed.poll()[0].preview, b"p")
            clock.monotonic.return_value = 18
            self.assertEqual(feed.poll(), (None, 9))
