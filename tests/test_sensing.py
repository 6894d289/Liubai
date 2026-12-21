"""Fixtures only. No real sensor, screenshot, window lookup, audio, account or network."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from queue import Full
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Fake
from unittest import TestCase
from unittest.mock import Mock, patch

from adapters.activity import Activity, WindowsProbe, category, elapsed_ticks
from adapters.camera import CameraFeed, MemoryGuard, Packet, capture, _sample_put
from adapters.sources import CAMERA, WINDOWS
from adapters.vision import Box, Frame, touches
from app.sensors import Sensors
from coach.notebook import Notebook
from coach.sensing import Tracker
from coach.session import Session


FACE = Frame(faces=1, people=1, pose=(1, 5))
HOLD = replace(FACE, hands=1, phone=Box(.3, .2, .12, .24), contact=True, upright=True)
DESK = replace(FACE, phone=Box(.40, .78, .19, .09))


class ActivityTests(TestCase):
    def test_idle_wrap_and_unknown(self):
        self.assertEqual(elapsed_ticks(6300, 300), 6)
        self.assertEqual(elapsed_ticks(1500, 2**32-500), 2)
        self.assertIsNone(elapsed_ticks(12, 40))

    def test_only_category_survives(self):
        self.assertEqual(category(r"C:\fake\office\WINWORD.EXE"), "文档")
        self.assertEqual(category("chrome.exe"), "网页")
        self.assertEqual(category("zotero.exe"), "文献")
        self.assertEqual(category("unclassified-script.exe"), "其他")
        a = Activity()
        for t, name in enumerate(["chrome.exe", "msedge.exe", "code.exe", "unknown.exe"]):
            a.update(t*5, 1, category(name))
        self.assertEqual(a.changes, 2)
        self.assertNotIn(".exe", str(a))
        self.assertFalse(a.break_signals(15))
        for t in (20, 25, 30):
            a.update(t, t-15, "开发")
        self.assertEqual(a.break_signals(31), ("change", "pause"))
        self.assertFalse(a.break_signals(38))
        a.update(75, 60, "文档")
        self.assertFalse(a.break_signals(75))

    def test_process_handle_always_released_and_missing_data(self):
        # Bypass __init__ so even the Win32 libraries are never bound here.
        p = object.__new__(WindowsProbe)
        p.foreground = Mock(return_value=None)
        p.last_input = Mock(return_value=False)
        self.assertEqual(p.read(), (None, None))
        p.foreground.return_value = 111
        def pid(hwnd, ref):
            ref._obj.value = 29
            return 1
        p.thread_pid = pid
        p.open_process = Mock(return_value=500)
        p.close_handle = Mock()
        p.image_name = Mock(return_value=False)
        self.assertIsNone(p._category())
        p.close_handle.assert_called_once_with(500)
        def name(_, flags, buf, size):
            buf.value = r"C:\fixture\firefox.exe"
            return 1
        p.image_name = name
        self.assertEqual(p._category(), "网页")
        self.assertEqual(p.close_handle.call_count, 2)
        p.open_process.return_value = 0
        self.assertIsNone(p._category())
        self.assertEqual(p.close_handle.call_count, 2)


class TrackerTests(TestCase):
    def test_calibration_session_only_and_stability(self):
        t = Tracker()
        with self.assertRaises(ValueError):
            t.calibrate("screen", 1)
        for i in range(5):
            t.process(FACE, i/4)
        t.calibrate("screen", 1)
        self.assertEqual(t.cal.screen, FACE.pose)
        self.assertEqual(t.cal.direction((1, 28)), "down")
        for i in range(5,10):
            t.process(replace(FACE, pose=(1, 28)), i/4)
        t.calibrate("notebook", 2.3)
        self.assertEqual(t.cal.direction((1, 26)), "writing")
        self.assertEqual(t.cal.direction((29, 9)), "turned")
        self.assertIsNone(Tracker().cal.notebook)
        with self.assertRaises(ValueError):
            t.calibrate("screen", 90)

    def test_prolonged_closure_not_blink(self):
        t = Tracker()
        closed = replace(FACE, closed=True)
        obs = [e.kind for i in range(12) for e in t.process(closed, i*.25)]
        self.assertEqual(obs.count("eyes_closed"), 1)
        self.assertEqual(t.process(FACE, 3), [])
        self.assertEqual(t.process(closed, 3.25), [])
        self.assertEqual(t.process(FACE, 3.5), [])
        t.process(closed, 3.75)
        t.process(Frame("dark"), 4)
        self.assertEqual([e.kind for e in t.process(closed, 5.6)], ["present"])

    def test_nod_needs_return_and_cannot_be_a_long_writing_pose(self):
        t = Tracker()
        low = replace(FACE, pose=(2, 22))
        rows = [FACE, FACE, low, low, low, FACE, FACE]+[low]*15+[FACE]
        events = [e for i, f in enumerate(rows) for e in t.process(f, i/4, ("pause", "change"))]
        self.assertEqual(sum(e.kind=="nod" for e in events), 1)
        self.assertTrue(any(e.kind=="head_down" for e in events))
        t = Tracker()
        t.cal.notebook = (2, 22)
        events = [e for i, f in enumerate(rows) for e in t.process(f, i/4)]
        self.assertFalse(any(e.kind=="nod" for e in events))
        self.assertTrue(any(e.kind=="note_taking" for e in events))

    def test_missing_unseen_and_ambiguous(self):
        for f in (Frame("dark"), Frame("covered"), Frame("multiple"), Frame(people=1), Frame(hands=1),
                  replace(HOLD, faces=2), replace(HOLD, people=2)):
            t=Tracker()
            events=[e for i in range(30) for e in t.process(f, i*.25)]
            self.assertEqual([e.kind for e in events], ["unknown"])
        t=Tracker()
        events = [e.kind for i in range(25) for e in t.process(Frame(), i*.25)]
        self.assertEqual(events, ["unknown", "away"])
        self.assertEqual(t.process(FACE, 7)[0].kind, "present")

    def test_contact_requires_multiple_fingers(self):
        hand = [Fake(x=.9, y=.9) for _ in range(21)]
        hand[0] = Fake(x=.75, y=.85)
        hand[4] = Fake(x=.35,y=.32)
        self.assertFalse(touches(HOLD.phone, hand))
        hand[8] = hand[7] = hand[4]
        self.assertTrue(touches(HOLD.phone, hand))

    def test_static_books_weak_contact_and_two_phones_are_not_holds(self):
        for f in (DESK, replace(FACE, book=True), replace(HOLD,contact=False),
                  replace(HOLD,ambiguous=True), replace(DESK,contact=True)):
            t=Tracker()
            events=[e.kind for i in range(60) for e in t.process(f,i*.25)]
            self.assertNotIn("phone_held",events)
            self.assertNotIn("phone_down",events)

    def test_dock_and_loss_are_different(self):
        t = Tracker()
        t.cal.set_dock(.5,.82)
        events = [e.kind for i in range(8) for e in t.process(DESK, i*.25)]
        self.assertIn("phone_on_desk",events)
        self.assertNotIn("phone_held", events)
        for i in range(8,18):
            t.process(HOLD,i*.25)
        events=[e.kind for i in range(18,26) for e in t.process(FACE,i*.25)]
        self.assertIn("phone_lost",events)
        self.assertNotIn("phone_down",events)
        events=[e.kind for i in range(26,40) for e in t.process(DESK,i*.25)]
        self.assertEqual(events.count("phone_down"), 1)
        self.assertEqual(t.process(HOLD,6), [])

    def test_gap_restarts_continuity(self):
        t=Tracker()
        for i in range(24):
            t.process(HOLD, i/4)
        self.assertEqual([e.kind for e in t.process(HOLD, 14)],["phone_lost"])
        self.assertIsNone(t.last_emit)
        t.process(HOLD,14.25)
        self.assertEqual(t.process(HOLD,14.5)[0].duration,.5)

    def test_upright_with_hidden_hand_is_not_a_confirmed_return(self):
        t=Tracker()
        t.cal.set_dock(.5,.82)
        for i in range(12):
            t.process(HOLD,i/4)
        cues=[cue.kind for i in range(12,28)
              for cue in t.process(replace(DESK,upright=True),i/4)]
        self.assertNotIn("phone_down",cues)
        self.assertEqual(t.phone,"unclear")
        cues=[cue.kind for i in range(28,36) for cue in t.process(DESK,i/4)]
        self.assertEqual(cues.count("phone_down"),1)

    def test_recent_book_prevents_a_weak_cropped_detection_from_becoming_a_grip(self):
        t=Tracker()
        t.process(replace(FACE,book=True),0)
        weak=replace(HOLD,local_check=True,phone=replace(HOLD.phone,score=.43))
        events=[e.kind for i in range(1,10) for e in t.process(weak,i/4)]
        self.assertNotIn("phone_held",events)
        self.assertEqual(t.phone,"unclear")
        events=[e.kind for i in range(10,15) for e in t.process(HOLD,i/4)]
        self.assertIn("phone_held",events)


class PublicProtocolTests(TestCase):
    def test_calibration_readout_separates_contact_duration_and_missing_frames(self):
        from app.presentation import phone_readout
        t=Tracker()
        visible=replace(HOLD,hands=0,contact=False)
        t.process(visible,0)
        self.assertIn("未看到手部",phone_readout(t,visible))
        for i in range(5):
            t.process(HOLD,1+i/4)
        self.assertIn("连续 1.0 秒",phone_readout(t,HOLD))
        missing=Frame("disconnected")
        t.process(missing,2.25)
        self.assertNotIn("连续",phone_readout(t,missing))
        t.cal.set_dock(*DESK.phone.center)
        t.process(DESK,2.5)
        self.assertIn("核对静放",phone_readout(t,DESK))

    def test_daily_controller_uses_same_frames_for_both_permissions(self):
        from tools.vision_actions import compare
        with patch("app.sensors.CameraFeed", side_effect=AssertionError()), \
             patch("app.sensors.WindowsProbe", side_effect=AssertionError()):
            row=compare((i/4, HOLD) for i in range(500))
            self.assertEqual(row["no_permit_s"], [10.])
            self.assertEqual(row["permitted_s"], [120.])
            self.assertEqual(row["visibility"]["5s"], [5.])
            self.assertEqual(row["visibility"]["10s"], [10.])
            self.assertEqual(row["frames"], row["boxes"])
            self.assertEqual(row["held_frames"], 498)

    def test_iou_in_source_pixels(self):
        from tools.vision_eval import overlap
        box=Box(.2,.4,.2,.2)
        self.assertAlmostEqual(overlap(box,(100,200),[40,40,40,20]),1)
        self.assertEqual(overlap(box,(100,200),[80,40,40,20]),0)
        self.assertEqual(overlap(None,(100,200),[80,40,40,20]),0)

    def test_visible_time_rearms_after_one_miss_without_counting_gaps(self):
        from tools.vision_eval import VisibleTime
        baseline=VisibleTime()
        for i in range(76):
            baseline.add(i*.25,FACE if i==16 else DESK)
        self.assertEqual(baseline.result["5s"],[9.25])
        self.assertEqual(baseline.result["10s"],[14.25])
        baseline.add(81,DESK)
        baseline.add(81.2,None)
        baseline.add(81.4,Frame("disconnected"))
        self.assertEqual(baseline.result["gaps"],1)
        self.assertEqual(baseline.result["unknown_frames"],2)
        with self.assertRaises(ValueError):
            baseline.add(70,HOLD)


class SensorGateTests(TestCase):
    def setUp(self):
        self.s=Session(Notebook(),simulated=False)
        self.s.start("虚构的报告",allow_once=False)
        self.sensors=Sensors(self.s)
        self.addCleanup(self.sensors.close)
        self.addCleanup(self.s.book.close)

    def attach(self, mode="camera"):
        # Fake queue only. Never construct a camera backend or use a device index.
        self.sensors.feed=Mock(mode=mode)
        if mode=="camera":
            self.s.enable_source("camera",True)

    def drive(self,f,count):
        for _ in range(count):
            self.s.advance(.25)
            packet=Packet(self.s.now,f,40,4,media_time=self.s.now)
            self.sensors.consume(packet,self.s.now)

    def test_no_automatic_access_or_fallback(self):
        with patch("app.sensors.CameraFeed",side_effect=AssertionError()), \
             patch("app.sensors.WindowsProbe",side_effect=AssertionError()):
            self.sensors.begin(0)
            self.sensors.poll(30)
            self.assertFalse(self.sensors.active)
            with self.assertRaises(ValueError):
                self.sensors.start_camera("sample",0)
            self.s.command("pause")
            with self.assertRaises(ValueError):
                self.sensors.start_windows()
        fake=Mock()
        with patch("adapters.camera.SAMPLE",Path("work/missing-public-test.mp4")):
            with self.assertRaises(FileNotFoundError):
                with capture(fake,"sample"):
                    self.fail()
        fake.VideoCapture.assert_not_called()
        with self.assertRaises(ValueError):
            CameraFeed("url")

    def test_sample_file_choice_and_integrity_before_open(self):
        with TemporaryDirectory() as directory:
            original = Path(directory)/"sample.mp4"
            small = Path(directory)/"sample.avi"
            fake = Mock()
            original.write_bytes(b"original")
            with patch.multiple("adapters.camera", SAMPLE=original, SMALL_SAMPLE=small,
                                SAMPLE_SHA=sha256(b"original").hexdigest(),
                                SMALL_SHA=sha256(b"proxy").hexdigest()):
                with capture(fake,"sample"):
                    self.assertEqual(fake.VideoCapture.call_args.args[0],str(original))
                small.write_bytes(b"proxy")
                with capture(fake,"sample"):
                    self.assertEqual(fake.VideoCapture.call_args.args[0],str(small))
                self.assertEqual(fake.VideoCapture.return_value.release.call_count,2)
                fake.VideoCapture.reset_mock()
                for file in (small, original):
                    file.write_bytes(b"changed")
                    with self.assertRaises(ValueError):
                        with capture(fake,"sample"):
                            self.fail()
                    small.write_bytes(b"proxy")
                fake.VideoCapture.assert_not_called()

    def test_sample_backpressure_preserves_order_and_honors_stop(self):
        out, halt = Mock(), Mock()
        halt.is_set.return_value=False
        out.put.side_effect=[Full(), None, None]
        self.assertTrue(_sample_put(out,"frame",halt,None))
        self.assertTrue(_sample_put(out,None,halt,None))
        self.assertEqual([call.args[0] for call in out.put.call_args_list],["frame","frame",None])
        out.put.side_effect=Full()
        halt.is_set.side_effect=[False,True]
        self.assertFalse(_sample_put(out,"next",halt,None))
        out.get_nowait.assert_not_called()

    def test_slow_public_file_keeps_its_timestamp_but_live_packet_expires(self):
        packet=Packet(1.,HOLD,175,4,media_time=.25)
        self.attach()
        self.assertFalse(self.sensors.consume(packet,3.))
        self.attach("sample")
        self.assertTrue(self.sensors.consume(packet,3.))
        self.assertEqual(self.sensors.tracker.at,.25)
        self.assertIsNone(self.s.last_camera_at)

    def test_public_replay_never_enters_session(self):
        self.attach("sample")
        self.drive(HOLD,60)
        self.assertGreater(self.sensors.grip_frames,0)
        self.assertEqual(len(self.s.entries),1)
        self.assertFalse(self.s.prompts)
        self.assertFalse(self.s.book.exists)

    def test_core_phone_lifecycle(self):
        self.attach()
        self.sensors.tracker.cal.set_dock(.5,.82)
        self.drive(HOLD,40)
        self.assertFalse(self.s.prompts)
        self.drive(HOLD,8)
        self.assertEqual(len(self.s.prompts),1)
        self.drive(HOLD,30)
        self.assertEqual(len(self.s.prompts),1)
        self.assertEqual([e.decision.reason for e in self.s.entries
                          if e.observation.kind=="phone_held"],
                         ["brief_hold","phone_question","pending_response"])
        self.drive(DESK,10)
        self.assertFalse(self.s.current_prompt)
        self.assertIsNone(self.s.phone_since)
        self.assertFalse(self.s.recovered)

    def test_permission_and_missing_frames(self):
        self.s.command("allow")
        self.attach()
        self.drive(HOLD,60)
        self.assertFalse(self.s.prompts)
        self.drive(Frame("covered"),500)
        self.assertFalse(self.s.prompts)
        self.drive(HOLD,32)
        self.assertFalse(self.s.prompts)
        self.drive(HOLD,20)
        self.assertEqual(len(self.s.prompts),1)
        self.assertEqual(self.s.card.kind,"phone")

    def test_pause_stops_and_resume_does_not_reenable(self):
        self.attach()
        client=self.sensors.feed
        self.s.command("pause")
        self.sensors.poll(5)
        client.close.assert_called_once()
        self.s.command("resume")
        self.assertFalse(self.sensors.active)
        self.assertFalse(self.s.sources_enabled)

    def test_no_cross_task_late_results(self):
        self.attach()
        self.s.start("换任务")
        self.sensors.begin(30)
        self.sensors.consume(Packet(29.8,HOLD,80,4),30.2)
        self.assertEqual(self.sensors.frames,0)
        self.sensors.consume(Packet(31,HOLD,80,4),34.5)
        self.assertEqual(self.sensors.frames,0)
        self.assertFalse(self.s.prompts)

    def test_stale_camera_drops_scheduled_question(self):
        self.attach()
        self.s.command("later")
        self.drive(FACE,4)
        self.s.advance(299)
        self.assertFalse(self.s.prompts)
        self.assertIsNone(self.s.due)

    def test_independent_windows_switch(self):
        with patch("app.sensors.WindowsProbe") as reader:
            reader.return_value.read.return_value=(43,"文档")
            self.sensors.start_windows()
            for t in [0,1,4.9,5]:
                self.sensors.poll(t)
            self.assertEqual(reader.return_value.read.call_count,2)
            self.assertNotIn("文档",str([row.export(False) for row in self.s.entries]))
            self.sensors.stop_windows()
            self.sensors.poll(40)
            self.assertEqual(reader.return_value.read.call_count,2)
            self.assertFalse(self.s.sources_enabled)

    def test_memory_guard(self):
        g=MemoryGuard()
        high={"available_mib":1200,"commit_pct":98}
        for t in range(0, 26, 5):
            self.assertFalse(g.blocked(t,high))
        self.assertFalse(g.blocked(29,high))
        self.assertTrue(g.blocked(30,high))
        self.assertFalse(g.blocked(31,dict(high,commit_pct=89)))
        # A single low runtime sample is a warning. A second one confirms it.
        low = dict(high, available_mib=449)
        self.assertFalse(g.blocked(32,low))
        self.assertFalse(g.blocked(32,low))
        self.assertTrue(g.blocked(37,low))
        self.assertFalse(g.blocked(42,dict(high,available_mib=450,commit_pct=97)))
        self.assertFalse(g.blocked(47,low))
        self.assertFalse(g.can_start(high))
        self.assertFalse(g.can_start(dict(high,commit_pct=90,available_mib=449)))
        self.assertTrue(g.can_start(dict(high,commit_pct=97,available_mib=450)))
        self.assertTrue(g.warning(dict(high,commit_pct=95)))
        self.assertFalse(g.warning(dict(high,commit_pct=90)))

    def test_dismissed_grip_cannot_rearm_itself(self):
        self.attach()
        self.drive(HOLD,48)
        self.assertEqual(len(self.s.prompts),1)
        self.s.manual_phone_down()
        self.drive(HOLD,64)
        self.assertIsNone(self.s.phone_since)
        self.assertEqual(len(self.s.prompts),1)
        self.drive(FACE,8)
        self.drive(HOLD,48)
        self.assertEqual(len(self.s.prompts),2)
        self.s.command("helpful")
        self.drive(HOLD,60)
        self.assertEqual(len(self.s.prompts),2)

    def test_grip_during_quiet_time_is_not_backdated(self):
        self.attach()
        self.s.command("dnd_on")
        self.drive(HOLD,80)
        self.s.command("dnd_off")
        self.drive(HOLD,60)
        self.assertFalse(self.s.prompts)
        self.assertIsNone(self.s.phone_since)
        self.drive(FACE,8)
        self.drive(HOLD,46)
        self.assertEqual(len(self.s.prompts),1)

    def test_unknown_and_activity_dont_override_quiet_or_repair_camera(self):
        self.attach()
        self.s.enable_source("windows",True)
        self.s.command("later",seconds=8)
        self.drive(Frame("covered"),10)
        self.s.observe(WINDOWS.make(self.s,"idle"))
        self.assertFalse(self.s.reliable)
        self.assertEqual(self.s.card.kind,"protected")
        self.s.observe(WINDOWS.make(self.s,"phone_held",duration=30,signals=("hand",)))
        self.assertEqual(self.s.ignored["untrusted"],1)
        self.drive(Frame("covered"),28)
        self.assertFalse(self.s.prompts)

    def test_only_captured_evidence_after_expiry_counts(self):
        self.attach()
        self.s.command("allow")
        self.s.advance(2)
        self.s.observe(CAMERA.make(self.s,"phone_held",duration=2,signals=("hand",)))
        self.s.advance(118.25)
        self.s.observe(CAMERA.make(self.s,"phone_held",at=119.9,duration=119.9,signals=("hand",)))
        self.assertFalse(self.s.prompts)
        self.s.observe(CAMERA.make(self.s,"phone_held",duration=120.25,signals=("hand",)))
        self.assertEqual(len(self.s.prompts),1)

    def test_registered_permission_prevents_a_competing_break_prompt(self):
        self.attach()
        self.s.command("allow")
        self.drive(HOLD,8)
        for kind in ("eyes_closed","nod"):
            self.s.advance(4)
            self.s.observe(CAMERA.make(self.s,kind,duration=2,signals=("change","pause")))
        self.assertFalse(self.s.prompts)
        self.assertEqual(self.s.card.kind,"allowed")
        self.assertFalse(self.s.signals)

    def test_manual_overrides_camera_and_confirmed_return(self):
        self.attach()
        self.sensors.tracker.cal.set_dock(.5,.82)
        self.s.manual_phone_start()
        self.drive(HOLD,8)
        self.drive(DESK,36)
        self.assertTrue(self.s.manual_phone)
        self.assertEqual(len(self.s.prompts),1)
        self.s.manual_phone_down()
        self.assertFalse(self.s.manual_phone)
        self.assertIsNone(self.s.current_prompt)

    def test_closed_camera_is_no_longer_a_source(self):
        self.attach()
        self.s.command("allow")
        self.drive(HOLD,12)
        self.sensors.stop_camera()
        self.assertIsNone(self.s.phone_since)
        self.assertIsNotNone(self.s.phone_until)  # an outage is not a confirmed return
        self.assertFalse(self.sensors.consume(Packet(3.1,HOLD,60,4),3.2))
        self.s.advance(160)
        self.assertFalse(self.s.prompts)
        self.assertNotIn("camera",self.s.sources_enabled)

    def test_stale_packet_does_not_reach_preview(self):
        self.attach()
        self.sensors.after=4
        self.sensors.feed.poll.return_value=(Packet(3.99,FACE,10,4,preview=b"unused"),0)
        self.assertIsNone(self.sensors.poll(4.1))
        self.assertEqual(self.sensors.frames,0)

    def test_mock_capture_always_releases_and_separates_sources(self):
        fake=Mock()
        cap=fake.VideoCapture.return_value
        cap.isOpened.return_value=True
        with self.assertRaises(OSError):
            with capture(fake,"camera") as stream:
                self.assertIs(stream,cap)
                raise OSError("fixture")
        cap.release.assert_called_once()
        fake.VideoCapture.assert_called_once_with(0,fake.CAP_DSHOW)
        cap.isOpened.return_value=False
        with self.assertRaises(OSError):
            with capture(fake,"camera"):
                self.fail()
        self.assertEqual(cap.release.call_count,2)

    def test_combined_break_signals_require_independent_windows_opt_in(self):
        self.attach()
        closed=replace(FACE,closed=True)
        self.drive(closed,10)
        self.drive(FACE,5)
        self.drive(closed,10)
        self.assertFalse(self.s.prompts)
        self.drive(FACE,50)
        # Only synthetic categories and idle durations. No Windows calls.
        with patch("app.sensors.WindowsProbe") as probe:
            self.sensors.start_windows()
            probe.return_value.read.return_value=(1,"文献")
            self.sensors._windows_tick(self.s.now)
            for n in range(1,4):
                self.drive(FACE,20)
                probe.return_value.read.return_value=(5*n,"文献")
                self.sensors._windows_tick(self.s.now)
            self.drive(closed,10)
        self.assertEqual(len(self.s.prompts),1)
        self.assertEqual(next(iter(self.s.prompts.values()))[1],"combined_signals")
