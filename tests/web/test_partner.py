"""Offline partner leases, proactive events and controller tools. No real devices or MAP."""
import tempfile
import unittest
from unittest.mock import Mock, patch

from adapters.sources import CAMERA
from app.web.bridge import Bridge
from app.web.controller import Controller
from app.web.partner import EVENTS
from app.web.smoke import Client, Service, disabled
from app.web.tools import execute
from coach.session import uid


class PartnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = Bridge()
        self.c = Controller(self.b, tmp.name, clock=lambda: 10., feed_factory=disabled, probe_factory=disabled)
        self.addCleanup(self.c.close_session)
        self.tab = uid()
        self.b.streams[self.tab] = object()
        self.c.command(dict(op="view", tab=self.tab, visible=True, order=1,
                            screen="overview", chart=False, preview=""))
        self.s = self.c.session

    def do(self, op, **args):
        self.c.command(dict(id=uid(), op=op, tab=self.tab, epoch=self.c.epoch,
                            version=self.c.version, args=args))

    def connect(self, op="partner_start"):
        self.do(op, enabled=True, access=self.c.access_version)
        return self.b.call

    def tick(self):
        self.c.partner.update(self.c, 10.)

    def arm(self):
        """Let the short call end, retaining authorization for future events."""
        call = self.connect()
        call.stop.set()
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.c.partner.owner, self.tab)

    def test_explicit_consent_only_and_protection(self):
        self.assertIsNone(self.b.call)
        with self.assertRaises(ValueError):
            self.do("partner_start")
        call = self.connect("partner_simulate")
        self.assertEqual(call.events.get_nowait(), (None, "simulate"))
        self.assertIn("演示事件", EVENTS[call.reason])
        self.assertIn("10～20字", call.context())
        self.assertFalse(self.s.prompts)
        self.do("think")
        self.assertTrue(call.stop.is_set())
        with self.assertRaises(ValueError):
            self.connect("partner_simulate")
        self.s.advance(300)
        self.tick()
        self.assertIsNone(self.b.call)

    def test_camera_event_rechecked_before_playback_and_revoked(self):
        self.arm()
        self.s.enable_source("camera", True)
        self.s.advance(10)
        self.s.observe(CAMERA.make(self.s, "phone_held", signals=("hand",), duration=10))
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.c.project(10)["partner"]["phase"], "preview")
        self.s.advance(6)
        self.c.inputs.sensors.last_packet = 10
        self.c.inputs.sensors.tracker.phone = "held"
        self.tick()
        call = self.b.call
        self.assertEqual(call.reason, "phone_question")
        sensors = self.c.inputs.sensors
        sensors.last_packet = 10
        sensors.tracker.phone = "held"
        self.s.advance(4)
        self.tick()
        self.assertIs(call, self.b.call)
        self.assertEqual(self.s.summary()["voice_count"], 0)
        sensors.tracker.phone = "unknown"
        self.tick()
        self.assertTrue(call.stop.is_set())
        self.assertIsNone(self.b.call)
        self.tick()
        self.assertIsNone(self.b.call)

    def test_permission_expiry_playback_and_one_callback(self):
        self.c.start("读论文", "阅读", True)
        self.arm()
        self.do("phone_start")
        self.s.advance(119)
        self.tick()
        self.assertIsNone(self.b.call)
        self.s.advance(1)
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.snapshot()["previewLeft"], 6)
        self.s.advance(6)
        self.tick()
        call = self.b.call
        self.assertEqual(call.events.get_nowait(), (self.s.current_prompt, "permit_expired"))
        self.assertEqual(execute(self.c, call, "get_status", {})["task"], "读论文")
        call.played.set()
        self.tick()
        self.tick()
        self.assertEqual(self.s.summary()["voice_count"], 1)
        execute(self.c, call, "set_snooze", {"minutes": 5})
        self.tick()
        self.assertEqual(self.s.due-self.s.now, 300)
        self.assertIs(self.b.call, call)
        call.stop.set()  # The idle mic closes well before a five-minute appointment.
        self.tick()
        self.assertIsNone(self.b.call)
        self.s.advance(300)
        self.tick()
        callback = self.b.call
        self.assertEqual(callback.events.get_nowait(), (self.s.current_prompt, "callback_due"))
        self.tick()
        self.assertTrue(callback.events.empty())
        execute(self.c, callback, "cancel_reminder", {})
        self.tick()
        self.assertIs(self.b.call, callback)
        self.assertIsNone(self.s.due)

    def test_background_preview_keeps_live_call_and_delivers_one_event(self):
        call = self.connect()
        call.ready = True
        self.do("phone_start")
        self.s.advance(10)
        self.tick()
        self.assertEqual(self.snapshot()["previewLeft"], 6)
        self.assertEqual(self.snapshot()["id"], call.id)
        self.assertTrue(call.events.empty())
        self.assertFalse(call.stop.is_set())
        self.s.advance(6)
        self.tick()
        self.assertIs(self.b.call, call)
        self.assertFalse(call.stop.is_set())
        self.assertEqual(call.events.get_nowait(), (self.s.current_prompt, "phone_question"))
        self.tick()
        self.assertTrue(call.events.empty())
        self.assertEqual(self.s.summary()["voice_count"], 0)

        self.do("phone_down")
        self.tick()
        self.assertIs(self.b.call, call)
        self.assertTrue(call.interrupt.is_set())
        self.assertFalse(call.stop.is_set())

    def test_queued_audio_does_not_get_replaced_by_background_prompt(self):
        call = self.connect()
        call.playing = True
        self.do("phone_start")
        for seconds in (10, 6):
            self.s.advance(seconds)
            self.tick()
        self.assertIs(self.b.call, call)
        self.assertTrue(call.events.empty())

    def test_pending_speech_does_not_get_replaced_by_a_background_prompt(self):
        call = self.connect()
        call.busy = True
        self.do("phone_start")
        for seconds in (10, 6):
            self.s.advance(seconds)
            self.tick()
            self.assertIs(self.b.call, call)
            self.assertFalse(call.stop.is_set())
            self.assertTrue(call.events.empty())
        call.busy = False
        self.tick()
        self.assertTrue(call.events.empty())

    def test_revoke_and_stale_results(self):
        for op in ("partner_off", "stop_inputs", "dnd_on", "pause", "rest", "stop"):
            with self.subTest(op=op):
                call = self.connect()
                self.do(op)
                self.assertTrue(call.stop.is_set())
                with self.assertRaises(ValueError):
                    execute(self.c, call, "set_snooze", {"minutes": 5})
                self.tick()
                self.assertIsNone(self.b.call)
                self.assertIsNone(self.c.partner.owner)
                self.assertIsNone(self.s.due)
                if op in ("dnd_on", "pause", "rest"):
                    self.do({"pause":"resume","rest":"return","dnd_on":"dnd_off"}[op])

    def test_usage_display_and_temporary_backoff_clear(self):
        from adapters.map_api import today
        call = self.connect()
        call.requests, call.request_day = 86, today()
        call.retry_at = 200
        call.error = "限流"
        with patch("app.web.partner.time", return_value=100):
            self.tick()
            info = self.snapshot()
            self.assertNotIn("limit", info)
            self.assertEqual(info["requests"], 86)
            self.assertIn("官方限流", info["backoff"])
            self.assertFalse(info["error"])
            with self.assertRaisesRegex(ValueError, "官方限流"):
                self.connect()
        with patch("app.web.partner.time", return_value=201):
            self.assertFalse(self.snapshot()["backoff"])
            self.assertFalse(self.snapshot()["message"])
            self.assertIsNotNone(self.connect())
        with patch("app.web.partner.today", return_value="2099-01-01"):
            self.assertIsNone(self.snapshot()["requests"])

    def test_deadlines_and_tab_loss(self):
        call = self.connect()
        t = call.started
        self.assertFalse(call.expired(t+89))
        self.assertTrue(call.expired(t+90))
        call.activity = t + 295
        self.assertFalse(call.expired(t+299))
        self.assertTrue(call.expired(t+300))
        self.b.streams.clear()
        self.tick()
        self.assertTrue(call.stop.is_set())
        self.assertIsNone(self.c.partner.owner)

    def snapshot(self):
        return self.c.project(10)["partner"]

    def phone_preview(self):
        self.arm()
        self.do("phone_start")
        self.s.advance(10)
        self.tick()
        self.assertIsNone(self.b.call)
        state = self.snapshot()
        self.assertEqual((state["phase"], state["previewLeft"], state["id"]), ("preview", 6, ""))
        self.assertTrue(state["bubble"])

    def break_preview(self):
        self.arm()
        sensors = self.c.inputs.sensors
        self.s.enable_source("camera", True)
        self.s.enable_source("windows", True)
        sensors.windows = Mock()
        sensors.last_packet = 10
        self.s.observe(CAMERA.make(self.s, "eyes_closed"))
        self.s.advance(3)
        self.s.observe(CAMERA.make(self.s, "nod", signals=("change", "pause")))
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.snapshot()["previewLeft"], 15)
        self.assertIn("存个档", self.snapshot()["bubble"])
        return sensors.windows

    def test_put_down_before_six_seconds_retracts_without_voice(self):
        self.phone_preview()
        self.s.advance(5.99)
        self.tick()
        self.assertIsNone(self.b.call)
        self.do("phone_down")
        self.assertEqual(self.snapshot()["phase"], "quiet")
        self.assertFalse(self.snapshot()["bubble"])
        self.s.advance(10)
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.s.summary()["quiet_returns"], 1)
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.assertFalse(self.c.partner.last_spoken)

    def test_phone_cooldown_at_ten_minutes(self):
        self.phone_preview()
        self.s.advance(6)
        self.c.partner.last_spoken["phone"] = 10. - 599
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.do("phone_down")
        self.do("phone_start")
        self.s.advance(10)
        self.tick()
        self.s.advance(6)
        self.c.partner.last_spoken["phone"] = 10. - 600
        self.tick()
        self.assertEqual(self.b.call.reason, "phone_question")
        self.b.call.played.set()
        self.tick()
        self.assertEqual(self.c.partner.last_spoken["phone"], 10.)
        self.assertEqual(self.s.summary()["voice_count"], 1)

    def test_phone_after_six_seconds_and_local_extension(self):
        self.phone_preview()
        self.s.advance(6)
        self.tick()
        call = self.b.call
        self.assertEqual(call.reason, "phone_question")
        self.assertTrue(self.snapshot()["id"])
        call.played.set()
        self.tick()
        execute(self.c, call, "extend_phone_permit", {})
        self.tick()
        self.assertIs(self.b.call, call)
        self.assertFalse(call.stop.is_set())
        self.assertEqual(self.s.phone_left, 120)
        self.assertEqual(self.s.summary()["voice_count"], 1)

    def test_stale_camera_cannot_escalate(self):
        self.arm()
        self.s.enable_source("camera", True)
        self.s.advance(10)
        self.s.observe(CAMERA.make(self.s, "phone_held", signals=("hand",), duration=10))
        self.tick()
        self.c.inputs.sensors.last_packet = 8
        self.c.inputs.sensors.tracker.phone = "held"
        self.s.advance(6)
        self.tick()
        self.assertIsNone(self.b.call)
        self.assertIsNone(self.s.current_prompt)
        self.assertEqual(self.snapshot()["phase"], "quiet")

    def test_new_hold_after_lost_preview_can_start_a_fresh_timer(self):
        self.arm()
        self.s.enable_source("camera", True)
        for _ in range(2):
            self.s.advance(10)
            self.s.observe(CAMERA.make(self.s, "phone_held", signals=("hand",), duration=10))
            self.tick()
            self.assertEqual(self.snapshot()["phase"], "preview")
            self.s.observe(CAMERA.make(self.s, "phone_lost"))
            self.tick()
            self.assertIsNone(self.b.call)
            self.assertEqual(self.snapshot()["phase"], "quiet")
            self.s.advance(30)
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.assertEqual(self.s.summary()["quiet_returns"], 0)

    def test_busy_or_unknown_input_withdraws_and_extends_cooldown(self):
        for idle in (0, 2, None, OSError()):
            with self.subTest(idle=idle):
                self.s.advance(1250)
                probe = self.break_preview()
                probe.idle_seconds.side_effect = [idle]
                self.c.inputs.sensors.activity.update(10, 22, "文档")
                previous = self.s.hint_cooldown
                self.s.advance(15)
                self.tick()
                self.assertIsNone(self.b.call)
                self.assertEqual(self.snapshot()["phase"], "quiet")
                self.assertIsNone(self.s.current_prompt)
                self.assertGreater(self.s.hint_cooldown, previous)
                self.assertEqual(self.s.summary()["voice_count"], 0)
                self.s.advance(4)
                self.tick()
                self.assertIsNone(self.b.call)

    def test_break_waits_then_rechecks_until_playback(self):
        probe = self.break_preview()
        probe.idle_seconds.return_value = 3
        self.s.advance(14.99)
        self.tick()
        self.assertIsNone(self.b.call)
        self.s.advance(.01)
        self.tick()
        call = self.b.call
        self.assertEqual(call.reason, "combined_signals")
        self.assertEqual(call.events.get_nowait(), (self.s.current_prompt, "combined_signals"))
        self.assertIn("语音存个档", EVENTS[call.reason])
        probe.idle_seconds.return_value = 0
        self.tick()
        self.assertTrue(call.stop.is_set())
        self.assertIsNone(self.b.call)
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.assertGreater(self.s.hint_cooldown, self.s.now+600)

    def test_ignore_break_and_cancel_phone_never_rearm(self):
        self.phone_preview()
        self.do("cancel")
        self.assertEqual(self.snapshot()["phase"], "quiet")
        self.s.advance(6)
        self.tick()
        self.assertIsNone(self.b.call)
        self.break_preview()
        old = self.s.hint_cooldown
        self.do("decline")
        self.assertGreater(self.s.hint_cooldown, old)
        self.s.advance(15)
        self.tick()
        self.assertEqual(self.snapshot()["phase"], "quiet")
        self.assertIsNone(self.b.call)

    def test_thinking_cuts_off_preview_and_active_call_before_any_write(self):
        self.phone_preview()
        self.do("think")
        self.s.advance(16)
        self.tick()
        self.assertEqual(self.snapshot()["phase"], "protected")
        self.assertEqual(self.snapshot()["bubble"], "")
        self.assertIsNone(self.b.call)
        self.s.advance(284)
        call = self.connect()
        execute(self.c, call, "set_thinking", {"enabled": True})
        with self.assertRaises(ValueError):
            execute(self.c, call, "save_checkpoint", {"step": "刚看完第三章推导"})
        self.tick()
        self.assertTrue(call.stop.is_set())
        self.assertIsNone(self.b.call)
        self.assertFalse(self.s.book.exists)
        self.assertEqual(self.snapshot()["phase"], "protected")
        self.s.enable_source("camera", True)
        self.s.observe(CAMERA.make(self.s, "away"))
        self.s.advance(10)
        self.s.observe(CAMERA.make(self.s, "present"))
        self.tick()
        self.assertEqual(self.snapshot()["phase"], "protected")
        self.assertEqual(self.s.quiet_until-self.s.now, 290)

    def test_duplex_save_and_resume_once_then_finish(self):
        self.c.start("接口测试", "编程", False)
        call = self.connect()
        step = "下一步测不要归一化，不对就取消配置"
        execute(self.c, call, "save_checkpoint", {"step": step})
        self.tick()
        self.assertIs(self.b.call, call)
        self.assertFalse(call.stop.is_set())
        self.assertEqual(self.snapshot()["bubble"], "已存档：" + step)
        self.assertEqual(self.s.book.get("编程", "接口测试"), step)
        self.assertNotIn(step, self.c.history.decode())
        self.assertNotIn(step, call.context())
        self.do("rest")
        self.do("return")
        self.assertEqual(self.snapshot()["bubble"], "上次存的档：" + step)
        self.s.advance(5)
        self.tick()
        self.assertFalse(self.snapshot()["bubble"])
        self.do("pause")
        self.do("resume")
        self.assertFalse(self.snapshot()["bubble"])
        execute(self.c, self.connect(), "save_checkpoint", {"step": "下一步测去掉归一化"})
        self.tick()
        self.do("finish")
        args = dict(scope="编程", task="接口测试", confirmed=True)
        self.do("edit", step="修改已完成记录", **args)
        with self.assertRaisesRegex(ValueError, "已完成"):
            self.do("restore", **args)
        self.assertFalse(self.s.open)
        self.c.start("接口测试", "编程", False)
        self.assertFalse(self.snapshot()["bubble"])
        self.assertEqual(self.s.card.kind, "quiet")
        self.assertEqual(self.c.say("保存进度")["step"], "")

    def test_physical_return_and_reopen_consume_once(self):
        self.c.start("看论文", "阅读", False)
        self.s.enable_source("camera", True)
        for away in (True, False):
            execute(self.c, self.connect(), "save_checkpoint", {"step": "刚看完第三章推导"})
            self.tick()
            if away:
                self.s.observe(CAMERA.make(self.s, "away"))
                self.tick()
                self.assertFalse(self.snapshot()["bubble"])
                self.s.observe(CAMERA.make(self.s, "present"))
            else:
                self.do("stop")
                self.c.start("看论文", "阅读", False)
            self.assertEqual(self.snapshot()["bubble"], "上次存的档：刚看完第三章推导")
            self.assertIsNone(self.s.book.take_once("阅读", "看论文"))
            self.do("stop")
            self.c.start("看论文", "阅读", False)
            self.assertFalse(self.snapshot()["bubble"])

    def test_text_is_not_a_tool_and_revoked_voice_cannot_write(self):
        call = self.connect()
        for line in ("不用存档", "别记了", "不要记下来"):
            with self.assertRaises(ValueError):
                self.c.say(line)
        self.do("say", text="记一下我现在做到接口联调", voice=True)
        self.do("partner_off")
        with self.assertRaises(ValueError):
            execute(self.c, call, "save_checkpoint", {"step": "下一步测去掉归一化"})
        self.tick()
        self.assertFalse(self.s.book.exists)


class ProtocolTests(unittest.TestCase):
    def test_real_model_id_and_no_paid_fallback(self):
        from app.web.agent import MODEL, Unavailable, check_offer

        self.assertEqual(MODEL, "MiniCPM-V-4.7-35B-A3B")
        with self.assertRaises(Unavailable):
            check_offer({"data": []})
        for caps in ({"limited_free": "true"}, {"limited_free": False}, {"input_text": False}):
            with self.assertRaises(Unavailable):
                check_offer({"data": [{"id": MODEL, "capabilities": caps}]})
        check_offer({"data": [{"id": MODEL, "capabilities": {"vision": True, "input_text": True, "function_call": True}}]})
        check_offer({"data": [{"id": MODEL, "capabilities": {"limited_free": True}}]})

    def test_no_credentials_in_web_projection_and_duplex_auth(self):
        with tempfile.TemporaryDirectory() as td, Service(td, feed_factory=disabled, probe_factory=disabled) as service:
            c = Client(service.server.invite())
            s = c.login()
            c.connect()
            try:
                c.view()
                c.command(s,"partner_start",enabled=True,access=s["accessVersion"])
                s = c.request("state")
                self.assertNotIn("key",s["partner"])
                c.request("duplex",{},headers={"X-Liubai":""},expected=403)
                c.request("duplex",{},headers={"X-Tab":c.tab,"X-Call":"old"},expected=409)
            finally:
                c.disconnect()
