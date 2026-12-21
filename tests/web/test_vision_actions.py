"""Passive camera review through the real tracker, controller and voice gates. No devices or MAP."""
from base64 import b64encode
import json
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from unittest import TestCase
from unittest.mock import Mock, call, patch

from adapters.camera import Packet, desk_jpeg
from adapters.map_api import Reply, today
from adapters.vision import Frame
from app.web.bridge import Bridge
from app.web.controller import Conflict, Controller
from app.web.models import ModelProvider
from app.web.partner import PREVIEWS
from app.web.phone_vision import review as review_frame
from app.web.smoke import disabled
from coach.session import uid
from tests.test_d6 import FakeListener, FakeSpeaker
from tests.test_sensing import DESK, HOLD
from tests.web.test_controller import Feed


class VisionActionsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        import cv2
        import numpy as np
        cls.jpeg = desk_jpeg(cv2, np.full((576, 1024, 3), 87, dtype=np.uint8))
        cls.active_jpeg = desk_jpeg(cv2, np.full((576, 1024, 3), 152, dtype=np.uint8))

    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("offline only")))
        self.enterContext(patch("app.web.agent.credential", side_effect=AssertionError("no credentials")))
        self.enterContext(patch("app.web.inputs.sample", return_value=(dict(available_mib=2048, commit_pct=50),)))
        self.review = self.enterContext(patch("app.web.phone_vision.review", side_effect=self.respond))
        self.started, self.release = Event(), Event()
        self.result = dict(phone_in_hand=True, paper_visible=False, paper_detail="无",
                           scene="phone_distraction", action="voice_ask", bubble="手机还需要用吗？")
        self.now = 100.
        self.b = Bridge()
        self.tab = uid()
        self.b.streams[self.tab] = object()
        self.feed, self.speaker = Feed("camera"), FakeSpeaker()
        self.feed.request_desk = Mock()
        self.open_feed = Mock(return_value=self.feed)
        self.c = Controller(self.b, self.enterContext(TemporaryDirectory()), clock=lambda: self.now,
                            feed_factory=self.open_feed, probe_factory=disabled,
                            speaker_factory=lambda: self.speaker, listener_factory=FakeListener,
                            read=lambda _: dict(at=self.now, parts={}, system=dict(available_mib=2048, commit_pct=50)))
        self.addCleanup(self.c.close_session)
        self.addCleanup(self.release.set)
        self.view()
        self.do("start", task="私人任务标题", scope="阅读", allow=False)
        self.do("camera_on", confirmed=True)
        self.c.inputs.sensors.tracker.cal.set_dock(*DESK.phone.center)

    def respond(self, item, stop, ledger):
        self.worker_id = get_ident()
        self.started.set()
        self.release.wait(3)  # Return even after cancellation, as a late upstream might do.
        return Reply(dict(status="ok", day=today(), requests=2, retry_at=0, sent=True), self.result)

    def view(self):
        self.c.command(dict(op="view", tab=self.tab, order=int(2*self.now), visible=True,
                            screen="overview", chart=False, preview=""))

    def do(self, op, **args):
        self.c.command(dict(op=op, tab=self.tab, id=uid(), args=args, version=self.c.version, epoch=self.c.epoch))

    def enable(self, enabled=True):
        self.do("phone_vision", enabled=enabled, access=self.c.access_version, feed=self.c.inputs.feed_id)

    def arm(self):
        # End the manual call, keeping the existing permission to wake on reminders.
        self.do("partner_start", enabled=True, access=self.c.access_version)
        self.b.call.stop.set()
        self.c.tick(self.now)
        self.assertIsNone(self.b.call)
        self.assertEqual(self.c.partner.owner, self.tab)

    def look(self):
        active = self.b.call
        return self.c.handle_tool(dict(call=active, turn=active.turn, name="look_at_desk",
                                       args=dict(question="帮我看一下桌面")))

    def assert_active_frame(self):
        result = self.look()
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["jpeg"], self.active_jpeg)

    def frames(self, n, facts=HOLD, *, jpeg=None):
        for _ in range(n):
            self.now += .5
            if self.now % 2 == 0:
                self.view()
            self.feed.packets.append(Packet(self.now, facts, 10, 2, desk=jpeg))
            self.c.tick(self.now)

    @property
    def state(self):
        return json.loads(self.b.latest.state)

    def record(self):
        return next(r["review"] for r in json.loads(self.b.latest.history)["rows"]
                    if r["review"] and r["review"].get("phase") == "vision")

    def silent(self):
        self.assertIsNone(self.b.call)
        self.assertFalse(self.speaker.lines)
        self.assertEqual(self.c.session.summary()["voice_count"], 0)

    def submit(self):
        self.enable()
        self.frames(20)  # 9.5 seconds since first contact.
        self.feed.request_desk.assert_not_called()
        self.frames(1)
        self.feed.request_desk.assert_called_once_with(True)
        self.review.assert_not_called()
        self.frames(1, jpeg=self.jpeg)
        self.assertTrue(self.started.wait(1))
        self.assertNotEqual(self.worker_id, get_ident())
        self.worker = self.c.models.worker
        self.assertTrue(self.state["model"]["visionPending"])
        self.assertFalse(self.state["partner"]["bubble"])
        self.assertIsNone(self.c.session.current_prompt)
        self.silent()

    def deliver(self):
        self.release.set()
        self.worker.join(1)
        self.assertFalse(self.worker.is_alive())
        self.c.tick(self.now)
        self.assertFalse(self.state["model"]["visionPending"])

    def test_default_no_frame_request_local_rule_unchanged(self):
        self.assertFalse(self.state["model"]["visionEnabled"])
        self.frames(21)
        self.assertEqual(self.c.session.entries[-1].decision.reason, "phone_question")
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.feed.request_desk.assert_not_called()
        self.review.assert_not_called()

    def test_review_with_only_remote_transport_and_credentials_replaced(self):
        self.review.side_effect = review_frame
        self.do("voice_on", confirmed=True)
        self.enable()
        self.frames(21)
        offer = dict(id="MiniCPM-V-4.7-35B-A3B", capabilities=dict(vision=True, input_text=True))
        reply = dict(message=dict(content=json.dumps(self.result)))
        with patch("app.web.agent.credential", return_value="offline"), patch("adapters.map_api.request",
                side_effect=[("ok", {"data": [offer]}, ""), ("ok", {"choices": [reply]}, "")]) as mock:
            self.frames(1, jpeg=self.jpeg)
            self.worker = self.c.models.worker
            self.deliver()
            self.assertEqual(mock.call_count, 2)
            self.assertNotIn(self.c.session.task, str(mock.call_args))
        self.assertEqual(self.state["partner"]["requests"], 2)
        self.assertEqual(self.state["summary"]["model_calls"], 1)
        self.assertEqual(self.record()["final"], "voice_ask")
        self.frames(14)
        self.silent()  # The offline speaker is not permission to start a conversation.

    def test_preference_revocation_cannot_resubmit_same_grip(self):
        self.do("pref", scope="阅读", enable=True, confirmed=True)
        self.result.update(action="wait")
        self.submit()
        self.deliver()
        self.do("pref", scope="阅读", enable=False, confirmed=True)
        self.frames(4, jpeg=self.jpeg)
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.review.assert_called_once()

    def test_text_and_image_grants_cannot_override_each_other(self):
        self.c.models.provider = ModelProvider(disabled, simulated=False)

        def authorize_text():
            self.do("model_once", confirmed=True, agreement="核对纸质资料",
                    access=self.c.access_version, feed=self.c.inputs.feed_id, scope="阅读")

        authorize_text()
        with self.assertRaises(Conflict):
            self.enable()
        self.assertTrue(self.state["model"]["phoneArmed"])
        self.do("model_off")
        self.enable()
        with self.assertRaises(ValueError):
            authorize_text()
        self.assertTrue(self.state["model"]["visionEnabled"])
        self.assertIsNone(self.c.session.review.phone)
        self.feed.request_desk.assert_not_called()

    def test_allowed_grip_and_thinking_do_not_request_frames(self):
        self.enable()
        self.do("allow")
        self.frames(25)
        self.assertGreater(self.c.session.phone_left, 0)
        self.frames(3, DESK)
        self.do("think")
        self.frames(25)
        self.feed.request_desk.assert_not_called()
        self.review.assert_not_called()
        self.silent()

    def test_paper_overrides_voice_once_per_grip_and_new_grip_can_submit(self):
        self.arm()
        self.result.update(paper_visible=True, paper_detail="桌边有一本笔记", scene="paper_lookup")
        self.submit()
        self.deliver()
        item, _ = self.review.call_args.args
        self.assertEqual((item.model, item.kind, item.crop), ("MiniCPM-V-4.7-35B-A3B", "phone_held", self.jpeg))
        self.assertNotIn(self.c.session.task, item.context.task + item.context.agreement)
        self.assertIn("阅读", item.context.task)
        self.assertEqual(self.review.call_args.kwargs["ledger"], self.b.ledger)
        self.assertEqual(self.state["partner"]["requests"], 2)
        self.assertEqual(self.state["summary"]["model_calls"], 1)
        rows = json.loads(self.b.latest.history)["rows"]
        self.assertEqual(sum(bool(r["review"]) for r in rows), 1)
        self.assertNotIn(b64encode(self.jpeg), self.b.latest.history + self.b.latest.state)
        info = self.record()
        self.assertEqual((info["status"], info["rule"], info["proposal"], info["final"], info["changed"]),
                         ("valid", "ask", "voice_ask", "wait", True))
        self.assertEqual((info["scene"], info["paper_detail"]), ("paper_lookup", "桌边有一本笔记"))
        self.assertGreaterEqual(info["latencyMs"], 0)
        self.frames(24)
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.assertEqual(self.state["partner"]["bubble"], "")
        self.silent()
        self.review.assert_called_once()
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.open_feed.assert_called_once_with("camera")
        self.frames(3, DESK)
        self.frames(21)
        self.assertEqual(self.feed.request_desk.call_args_list.count(call(True)), 2)
        self.frames(1, jpeg=self.jpeg)
        self.worker = self.c.models.worker
        self.deliver()
        self.assertEqual(self.review.call_count, 2)

    def test_screen_only_expires_at_six_without_waking(self):
        self.arm()
        self.result.update(action="screen_only", bubble="先放一放？")
        self.submit()
        self.deliver()
        self.assertEqual(self.record()["final"], "screen_only")
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.assertEqual(self.state["partner"]["bubble"], "先放一放？")
        self.frames(11)
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.frames(1)
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.assertFalse(self.state["partner"]["bubble"])
        self.frames(25)
        self.silent()
        self.review.assert_called_once()
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])

    def test_dock_ends_screen_only_immediately(self):
        self.arm()
        self.result.update(action="screen_only")
        self.submit()
        self.deliver()
        self.frames(3, DESK)
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.assertFalse(self.state["partner"]["bubble"])
        self.frames(12, DESK)
        self.silent()

    def test_screen_only_never_uses_independently_enabled_local_speaker(self):
        self.do("voice_on", confirmed=True)
        self.result.update(action="screen_only")
        self.submit()
        self.deliver()
        self.frames(16)
        self.assertTrue(self.c.voice.enabled)
        self.silent()

    def test_half_hz_review_and_voice_use_analysis_time_not_image_packets(self):
        self.arm()
        self.enable()

        def tick(t, facts=None, **images):
            self.now = 100+t
            self.view()
            self.feed.packets.append(Packet(self.now, facts, 100, .5, interval=2., **images))
            self.c.tick(self.now)

        for t in range(0, 11, 2):
            tick(t, HOLD)
        self.feed.request_desk.assert_called_once_with(True)
        tick(10.1, desk=self.jpeg)
        self.assertTrue(self.started.wait(1))
        self.worker = self.c.models.worker
        tick(11.9, preview=b"preview")
        sensors = self.c.inputs.sensors
        self.assertEqual((sensors.frames, sensors.last_packet), (6, 110))
        self.assertTrue(self.state["model"]["visionPending"])
        self.deliver()
        self.assertEqual(self.state["partner"]["previewLeft"], 6)
        for t in (12, 14, 16):
            tick(t, HOLD)
        self.silent()
        tick(17.91, preview=b"preview")
        self.assertEqual(self.b.call.events.get_nowait(), (self.c.session.current_prompt, "phone_question"))
        self.review.assert_called_once()

    def test_voice_ask_waits_six_then_wakes_once_on_fresh_evidence(self):
        self.arm()
        self.submit()
        self.deliver()
        self.assertEqual(self.record()["final"], "voice_ask")
        self.assertEqual(self.state["partner"]["previewLeft"], 6)
        self.frames(11)
        self.silent()
        self.frames(1)
        call = self.b.call
        self.assertEqual(call.events.get_nowait(), (self.c.session.current_prompt, "phone_question"))
        self.assertEqual(self.c.session.summary()["voice_count"], 0)
        call.played.set()
        self.frames(2)
        self.assertEqual(self.c.session.summary()["voice_count"], 1)
        self.assertTrue(call.events.empty())
        self.review.assert_called_once()

    def test_dock_during_voice_preview_counts_one_quiet_return(self):
        self.arm()
        self.submit()
        self.deliver()
        self.frames(3, DESK)
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.assertEqual(self.c.session.summary()["quiet_returns"], 1)
        self.frames(12, DESK)
        self.silent()

    def test_voice_ask_joins_existing_conversation_without_replacing_it(self):
        self.submit()
        self.do("partner_start", enabled=True, access=self.c.access_version)
        active = self.b.call
        active.ready = True
        self.deliver()
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.assertEqual(self.state["partner"]["previewLeft"], 6)
        self.frames(11)
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.assertEqual(self.state["partner"]["bubble"], PREVIEWS["phone_question"])
        self.assertTrue(active.events.empty())
        self.frames(1)
        self.assertEqual(self.state["partner"]["phase"], "listening")
        self.assertFalse(self.state["partner"]["bubble"])
        self.assertIs(self.b.call, active)
        self.assertFalse(active.stop.is_set())
        self.assertEqual(active.events.get_nowait(), (self.c.session.current_prompt, "phone_question"))

    def test_busy_desk_preserves_user_requested_frame(self):
        self.enable()
        self.frames(20)
        self.do("partner_start", enabled=True, access=self.c.access_version)
        self.assertEqual(self.look(), dict(status="waiting"))
        self.frames(1, jpeg=self.active_jpeg)  # Phone threshold and the user's frame coincide.
        self.assert_active_frame()
        self.assertEqual((self.record()["status"], self.record()["final"]), ("busy", "wait"))
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.review.assert_not_called()

    def test_failed_review_cannot_discard_subsequent_user_frame(self):
        self.result.update(phone_in_hand=1)
        self.submit()
        self.do("partner_start", enabled=True, access=self.c.access_version)
        self.assertEqual(self.look(), dict(status="waiting"))
        self.frames(1, jpeg=self.active_jpeg)
        self.deliver()
        self.assertEqual(self.record()["status"], "invalid_response")
        self.assert_active_frame()
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)] * 2)
        self.review.assert_called_once()

    def test_uncertain_scene_cannot_wake(self):
        self.arm()
        self.result.update(scene="uncertain")
        self.submit()
        self.deliver()
        self.assertEqual(self.record()["final"], "wait")
        self.frames(14)
        self.silent()

    def test_provider_backoff_does_not_create_bubble_or_phantom_inference(self):
        self.review.side_effect = None
        self.review.return_value = Reply(dict(status="rate_limited", day=today(), requests=7,
                                              retry_at=4102444800, sent=False), None)
        self.enable()
        self.frames(21)
        self.frames(1, jpeg=self.jpeg)
        self.worker = self.c.models.worker
        self.deliver()
        self.assertEqual(self.state["summary"]["model_calls"], 0)
        self.assertEqual(self.state["partner"]["requests"], 7)
        self.assertTrue(self.state["partner"]["quietBackoff"])
        self.assertIn("限流", self.state["partner"]["backoff"])
        self.assertEqual((self.record()["status"], self.record()["final"]), ("rate_limited", "wait"))
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.silent()

    def test_bad_shape_is_silent_even_if_action_is_voice(self):
        self.arm()
        self.result.update(phone_in_hand=1)
        self.submit()
        self.deliver()
        self.assertEqual((self.record()["status"], self.record()["final"]), ("invalid_response", "wait"))
        self.frames(14)
        self.silent()

    def test_timeout_while_still_held_does_not_ask_or_retry(self):
        self.arm()
        self.submit()
        self.frames(14)  # 7.5 s since the candidate, including 0.5 s to acquire the frame.
        self.assertTrue(self.state["model"]["visionPending"])
        self.frames(1)
        self.assertEqual((self.record()["status"], self.record()["final"]), ("timeout", "wait"))
        self.assertEqual(self.record()["latencyMs"], 8000)
        self.assertTrue(self.review.call_args.args[1].is_set())
        self.deliver()
        self.frames(14)
        self.silent()
        self.review.assert_called_once()

    def cancelled(self, interrupt):
        self.arm()
        self.submit()
        interrupt()
        self.assertTrue(self.review.call_args.args[1].is_set())
        self.deliver()
        self.assertFalse(self.state["partner"]["bubble"])
        self.assertIsNone(self.c.session.current_prompt)
        self.silent()

    def test_thinking_revokes_in_flight(self):
        self.cancelled(lambda: self.do("think"))

    def test_put_down_revokes_in_flight(self):
        self.cancelled(lambda: self.frames(3, DESK))

    def test_bad_frame_revokes_in_flight(self):
        self.cancelled(lambda: self.frames(1, Frame("dark")))

    def test_disable_revokes_in_flight(self):
        self.cancelled(lambda: self.enable(False))
        self.assertFalse(self.state["model"]["visionEnabled"])
        self.frames(21)
        self.assertIsNone(self.c.session.current_prompt)
        self.frames(3, DESK)
        self.frames(21)
        self.assertEqual(self.c.session.entries[-1].decision.reason, "phone_question")
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.review.assert_called_once()

    def test_disable_while_awaiting_first_frame_never_dispatches(self):
        self.enable()
        self.frames(21)
        self.feed.request_desk.assert_called_once_with(True)
        self.enable(False)
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.frames(8, jpeg=self.jpeg)
        self.review.assert_not_called()
        self.assertFalse(self.state["model"]["visionPending"])
        self.silent()

    def test_queued_revocation_precedes_frame_dispatch_even_after_partner_off(self):
        self.arm()
        self.enable()
        self.frames(21)
        self.feed.request_desk.assert_called_once_with(True)
        for op, args in (("partner_off", {}), ("phone_vision", dict(enabled=False))):
            self.b.send(dict(op=op, args=args, id=uid(), tab=self.tab,
                             version=self.c.version, epoch=self.c.epoch), wait=False)
        self.assertEqual(self.b.priority.qsize(), 2)
        self.frames(1, jpeg=self.jpeg)
        for op in ("partner_off", "phone_vision"):
            self.assertIsNone(self.c.models.worker)
            request = self.b.take()
            self.assertEqual(request.data["op"], op)
            self.c.handle(request)
            self.assertEqual(request.result[0], 200)
            self.c.tick(self.now)
        self.review.assert_not_called()
        self.assertEqual(self.feed.request_desk.call_args_list, [call(True), call(False)])
        self.assertFalse(self.state["model"]["visionEnabled"])
        self.assertFalse(self.state["model"]["visionPending"])
        self.assertEqual(self.state["partner"]["phase"], "quiet")
        self.silent()

    def test_camera_shutdown_revokes_in_flight(self):
        self.cancelled(lambda: self.do("camera_off"))
        self.assertFalse(self.state["model"]["visionEnabled"])

    def test_pause_revokes_in_flight(self):
        self.cancelled(lambda: self.do("pause"))

    def test_end_revokes_in_flight(self):
        self.cancelled(lambda: self.do("stop"))

    def test_do_not_disturb_revokes_in_flight(self):
        self.cancelled(lambda: self.do("dnd_on"))
