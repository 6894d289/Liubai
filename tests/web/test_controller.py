"""Offline Web policy + subscription tests. No native device path is reachable."""
from __future__ import annotations

from collections import deque
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.camera import Packet
from adapters.replay import STORY, TASK
from adapters.vision import Box, Frame
from app.web.bridge import Bridge
from app.web.controller import Conflict, Controller
from app.web.models import ModelProvider
from coach.notebook import SCOPES
from coach.session import uid
from tests.test_d6 import FakeListener, FakeSpeaker
from tools.replay import candidate


class Feed:
    def __init__(self, mode):
        self.mode = mode
        self.calls, self.packets = [], deque()
        self.closed = False
        self.slow = threading.Event()

    def preview(self, enabled):
        assert not self.closed
        self.calls.append(enabled)

    def close(self):
        assert not self.closed
        self.closed = True

    def poll(self):
        assert not self.closed
        if not self.packets:
            return None, None
        item = self.packets.popleft()
        return (item, None) if item is not None else (None, 10)


class Activity:
    reads = 0

    def read(self):
        self.reads += 1
        return 70, "开发"


class ControllerTests(unittest.TestCase):
    tab = "first_subscription"
    other = "second_subscription"

    def setUp(self):
        path = tempfile.TemporaryDirectory()
        self.addCleanup(path.cleanup)
        self.root = Path(path.name)
        self.now = 100.
        self.order = 0
        self.feeds = []
        guard = patch("app.web.inputs.sample", return_value=({"available_mib": 2200, "commit_pct": 85},))
        guard.start()
        self.addCleanup(guard.stop)
        self.create()

    def create(self, mode=""):
        def feed(mode):
            self.feeds.append(Feed(mode))
            return self.feeds[-1]

        def read(_):
            return dict(at=self.now, parts={"backend": dict(seconds=0, pid=1,
                        private_ws_mib=32, private_mib=34)}, system=dict(available_mib=2048, commit_pct=70))

        self.b = Bridge()
        self.speaker, self.listener = FakeSpeaker(), FakeListener()
        self.c = Controller(self.b, self.root, mode, clock=lambda: self.now, read=read,
                            speaker_factory=lambda: self.speaker, listener_factory=lambda: self.listener,
                            feed_factory=feed, probe_factory=Activity, source_label="合成帧")
        self.addCleanup(self.c.close_session)
        self.c.tick(self.now)
        self.view()

    @property
    def state(self):
        return json.loads(self.b.latest.state)

    @property
    def dev(self):
        return self.state["devices"]

    def view(self, *, tab=None, visible=True, preview=False, screen="overview", chart=True):
        self.order += 1
        tab = tab or self.tab
        self.b.streams[tab] = self.order
        data = dict(op="view", tab=tab, order=self.order, visible=visible,
                    preview=self.dev["feed"] if preview else "", screen=screen, chart=chart)
        self.c.command(data)
        return data

    def data(self, op, **args):
        return dict(tab=self.tab, id=uid(), epoch=self.c.epoch, version=self.c.version, op=op, args=args)

    def do(self, op, **args):
        if op in ("camera_on", "windows_on", "background_on"):
            args.setdefault("confirmed", True)
        return self.c.command(self.data(op, **args))

    def test_every_permission_requires_its_own_confirmation(self):
        self.start()
        for op in ("camera_on", "windows_on", "background_on"):
            with self.assertRaisesRegex(ValueError, "确认"):
                self.c.command(self.data(op))
        self.assertFalse(self.feeds or self.dev["windows"] or self.dev["background"])

    def spoken(self, text):
        token = self.do("listen_start")["token"]
        self.assertTrue(self.state["voice"]["recording"])
        self.do("listen_stop")
        self.assertTrue(self.state["voice"]["transcribing"])
        self.listener.events.append(("result", text))
        self.elapse(.25)
        self.assertTrue(self.state["voice"]["hasResult"])
        return self.c.command(dict(op="listen_result", token=token, tab=self.tab, epoch=self.c.epoch))

    def test_voice_consent_and_demo_rejection(self):
        self.assertFalse(self.state["voice"]["enabled"])
        with self.assertRaises(ValueError):
            self.do("listen_start")
        self.start()
        with self.assertRaisesRegex(ValueError, "确认"):
            self.do("voice_on")
        old = self.state["accessVersion"]
        self.do("voice_on", confirmed=True, access=old)
        self.do("voice_off")
        with self.assertRaises(Conflict):
            self.do("voice_on", confirmed=True, access=old)
        self.demo()
        for op in ("voice_on", "voice_test", "listen_start"):
            with self.assertRaises(ValueError):
                self.do(op, confirmed=True)
        self.assertFalse(self.speaker.lines or self.listener.starts)

    def test_voice_uses_say_and_returns_raw_text_without_broadcast(self):
        self.start()
        raw = "再 等 五 分钟"
        with patch.object(self.c, "say", wraps=self.c.say) as say:
            result = self.spoken(raw)
            say.assert_called_once_with(raw)
        self.assertEqual(result["text"], raw)
        self.assertTrue(result["ok"])
        self.assertEqual(self.state["due"], self.c.session.now+300)
        self.assertTrue(self.spoken("我 在 思考")["ok"])
        self.assertIsNone(self.state["due"])
        self.assertEqual(self.state["quiet"], 300)
        self.assertTrue(self.spoken("取消")["ok"])
        self.assertIsNone(self.state["quiet"])
        self.assertFalse(self.state["voice"]["enabled"])
        self.assertFalse(self.speaker.lines)
        for text in ("", "听 写 错 了", "继续工作"):
            result = self.spoken(text)
            self.assertFalse(result["ok"])
            self.assertEqual(result["text"], text)
            self.assertTrue(result["message"])
        draft = self.spoken("下一步核对未保存的文字")
        self.assertEqual((draft["dialog"],draft["step"]), ("draft", "核对未保存的文字"))
        self.assertFalse(self.c.session.book.notes())
        for text in (raw, "听 写 错 了", draft["step"]):
            self.assertNotIn(text.encode(), self.b.latest.state+self.b.latest.history+self.b.latest.book)
            self.assertNotIn(text, str(self.c.cache))

    def test_voice_result_owner_only_and_autostop(self):
        self.start()
        self.view(tab=self.other)
        self.listener.ready = False
        token = self.do("listen_start")["token"]
        self.assertTrue(self.state["voice"]["starting"])
        self.listener.ready = True
        self.elapse(.25)
        self.assertFalse(self.state["voice"]["starting"])
        self.assertNotIn(token, str(self.c.cache))
        with self.assertRaises(ValueError):
            self.c.command(self.data("listen_stop") | {"tab":self.other})
        self.listener.events.extend([("transcribing", ""), ("result", "取消")])
        self.elapse(.25)
        self.assertTrue(self.state["voice"]["transcribing"])
        self.elapse(.25)
        data = dict(op="listen_result", tab=self.tab, epoch=self.c.epoch, token=token)
        for change in (dict(tab=self.other), dict(token="wrong")):
            with self.assertRaises(ValueError):
                self.c.command(data | change)
        self.assertTrue(self.c.command(data)["ok"])
        with self.assertRaises(ValueError):
            self.c.command(data)

    def test_voice_mic_and_recognizer_failure_leave_text_usable(self):
        self.start()
        with patch.object(self.listener, "start", side_effect=OSError("private detail")):
            token = self.do("listen_start")["token"]
        result = self.c.command(dict(op="listen_result", tab=self.tab, epoch=self.c.epoch, token=token))
        self.assertFalse(result["ok"])
        self.assertIn("麦克风", result["message"])
        self.assertNotIn("private detail", str(result))
        token = self.do("listen_start")["token"]
        with patch.object(self.listener, "poll", side_effect=RuntimeError()):
            self.elapse(.1)
        result = self.c.command(dict(op="listen_result", tab=self.tab, epoch=self.c.epoch, token=token))
        self.assertFalse(result["ok"] or self.listener.active)
        self.do("say", text="再等五分钟")
        self.assertIsNotNone(self.state["due"])
        self.do("cancel")
        self.assertIsNone(self.state["due"])

    def test_voice_stops_immediately_and_does_not_speak_during_protection(self):
        for command in ("pause", "rest", "dnd_on", "think", "later", "cancel",
                        "stop_inputs", "voice_off", "finish", "stop", "switch", "exit"):
            with self.subTest(command=command):
                self.create()
                self.start()
                self.do("voice_on", confirmed=True)
                self.do("voice_test")
                self.do(command, **(dict(demo=True, confirmed=True) if command=="switch" else {}))
                self.assertEqual(self.speaker.stops, 1)
                self.assertFalse(self.state["voice"]["speaking"])
                self.assertEqual(self.state["summary"]["voice_count"], 0)
                if command in ("pause","rest","dnd_on","think","later","voice_off"):
                    with self.assertRaises(ValueError):
                        self.do("voice_test")
                    self.elapse(1)
                    self.assertEqual(len(self.speaker.lines), 1)

    def test_voice_owner_loss_and_cancel_block_late_commands(self):
        for command in ("hidden", "expired", "detached", "navigate", "pause", "stop_inputs",
                        "listen_cancel", "stop", "switch", "exit"):
            with self.subTest(command=command):
                self.create()
                self.start()
                self.do("listen_start")
                self.do("listen_stop")
                self.listener.events.append(("result", "再等五分钟"))
                if command == "hidden":
                    self.view(visible=False)
                elif command == "expired":
                    self.elapse(7)
                elif command == "detached":
                    self.b.streams.clear()
                elif command == "navigate":
                    self.view(screen="devices")
                else:
                    self.do(command, **(dict(demo=True, confirmed=True) if command=="switch" else {}))
                self.elapse(.25)
                self.assertEqual(self.listener.cancels, 1)
                self.assertIsNone(self.c.session.due)
                self.assertFalse(self.c.voice.listener or self.c.voice.result)

    def test_voice_reuses_idle_worker_and_releases_it_on_session_controls(self):
        for command in ("pause", "rest", "cancel", "stop_inputs", "finish", "stop", "switch", "exit"):
            with self.subTest(command=command):
                self.create()
                self.start()
                self.assertIsNone(self.c.voice.worker)
                self.assertTrue(self.spoken("再给我五分钟吧")["ok"])
                self.assertFalse(self.spoken("别取消提醒")["ok"])
                self.assertIsNotNone(self.c.session.due)
                self.assertTrue(self.spoken("我我在思考")["ok"])
                self.assertEqual(self.listener.starts, 3)
                self.assertEqual(self.listener.cancels, 0)
                self.assertIs(self.c.voice.worker, self.listener)
                self.assertFalse(self.state["voice"]["recording"])
                self.do(command, **(dict(demo=True, confirmed=True) if command == "switch" else {}))
                self.assertEqual(self.listener.cancels, 1)
                self.assertIsNone(self.c.voice.worker)

    def test_voice_l3_ack_interrupt_and_task_reset(self):
        self.start()
        self.do("voice_on", confirmed=True)
        self.do("phone_start")
        self.elapse(5)
        self.view()
        self.elapse(5)
        self.assertEqual(self.state["level"], 2)
        self.view()
        self.elapse(5)
        self.assertEqual(self.speaker.lines, [])
        self.assertEqual(self.state["partner"]["phase"], "preview")
        self.view()
        self.elapse(1)
        self.assertEqual(len(self.speaker.lines), 1)
        self.speaker.events.append("started")
        self.elapse(.1)
        self.assertEqual(self.state["level"], 3)
        self.assertEqual(json.loads(self.b.latest.history)["rows"][0]["level"], 3)
        self.assertEqual(self.state["summary"]["voice_count"], 1)
        self.do("listen_start")
        self.assertEqual(self.speaker.stops, 1)
        self.do("stop")
        self.assertEqual(self.listener.cancels, 1)
        self.assertFalse(self.state["voice"]["enabled"])
        self.assertEqual(self.state["summary"]["voice_count"], 1)
        self.start()
        self.assertEqual(self.state["summary"]["voice_count"], 0)
        self.assertIsNone(self.c.voice.owner)
        self.assertFalse(self.c.voice.enabled or self.c.voice.speaker or self.c.voice.listener)

    def test_camera_preview_to_dock_and_fresh_hold_with_synthetic_frames(self):
        self.start()
        self.do("camera_on")
        self.do("partner_start", enabled=True, access=self.state["accessVersion"])
        self.b.call.stop.set()  # End the conversation, keep event wake authorized.
        self.elapse(.1)
        self.assertIsNone(self.b.call)
        self.c.inputs.sensors.tracker.cal.dock = Box(.30, .70, .45, .25)
        hold = dict(phone=Box(.3, .2, .12, .24), hands=1, contact=True, upright=True)
        for put_down in (True, False):
            for i in range(41):
                if not i % 8:
                    self.view()
                self.frame(**hold)
            self.assertEqual(self.state["partner"]["phase"], "preview")
            self.assertFalse(self.state["partner"]["id"])
            for i in range(24):
                if not i % 8:
                    self.view()
                self.frame(**(dict(phone=Box(.40, .78, .19, .09)) if put_down else hold))
                if put_down or i < 23:
                    self.assertIsNone(self.b.call)
            if put_down:
                self.assertEqual(self.state["partner"]["phase"], "quiet")
                self.assertEqual(self.state["summary"]["quiet_returns"], 1)
            else:
                self.assertEqual(self.b.call.reason, "phone_question")
                self.assertEqual(self.state["partner"]["id"], self.b.call.id)
            self.assertEqual(self.state["summary"]["voice_count"], 0)

    def test_one_grip_text_consent_with_software_feed_and_worker(self):
        seen, release = [], threading.Event()
        self.addCleanup(release.set)

        def review(req, stop):
            seen.append(req)
            release.wait(2)
            return dict(event_id=req.event_id, evidence=[req.event_id], action="wait",
                        message="不会展示模型原文", needs_confirmation=False)

        self.start()
        self.do("camera_on")
        args = dict(agreement="临时约定内容", scope="报告", feed=self.dev["feed"],
                    access=self.state["accessVersion"], confirmed=True)
        with self.assertRaises(Conflict):
            self.do("model_once", **args)
        self.c.models.provider = ModelProvider(review)
        for change in (dict(confirmed=False), dict(feed="old"), dict(scope="阅读"), dict(access=9),
                       dict(agreement="本次别打扰"), dict(agreement="我在查资料")):
            with self.assertRaises(ValueError):
                self.do("model_once", **(args | change))
        self.do("model_once", **args)
        self.assertTrue(self.state["model"]["phoneArmed"])
        self.assertFalse(seen)
        with self.assertRaises(Conflict):
            self.do("model_once", **args)
        hold = dict(phone=Box(.3, .2, .12, .24), hands=1, contact=True, upright=True)
        for i in range(45):
            if not i % 8:
                self.view()
            self.frame(**hold)
        self.assertTrue(self.state["model"]["pending"])
        self.assertIsNone(self.state["prompt"])
        version = self.state["version"]
        release.set()
        self.c.models.worker.join(1)
        self.c.tick(self.now)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(seen[0].crop)
        self.assertEqual(seen[0].context.task, "报告任务")
        self.assertEqual(seen[0].context.agreement, args["agreement"])
        self.assertFalse(self.state["model"]["phoneArmed"])
        self.assertGreater(self.state["version"], version)
        self.assertIsNone(self.state["prompt"])
        self.assertEqual(self.state["summary"]["model_calls"], 0)
        row = self.state["recent"][0]
        self.assertEqual(row["reason"], "phone_model_wait")
        self.assertEqual(row["review"]["final"], "wait")
        self.assertTrue(row["review"]["simulated"])
        for text in (args["agreement"], "不会展示模型原文"):
            self.assertNotIn(text.encode(), self.b.latest.state+self.b.latest.history+self.b.latest.book)
        for _ in range(6):
            self.frame(**hold)
        self.assertEqual(len(seen), 1)
        self.assertIsNone(self.state["prompt"])

    def test_grant_lost_on_stop_pause_and_explicit_revoke(self):
        self.c.models.provider = ModelProvider(lambda *_: self.fail("unexpected request"))
        self.start()
        self.do("camera_on")
        for command in ("model_off", "pause", "stop_inputs"):
            self.do("model_once", agreement="临时说明", confirmed=True, scope="报告",
                    feed=self.dev["feed"], access=self.state["accessVersion"])
            self.assertTrue(self.state["model"]["phoneArmed"])
            self.do(command)
            self.assertFalse(self.state["model"]["authorized"])
            self.assertFalse(self.state["model"]["phoneArmed"])
            if command == "pause":
                self.assertTrue(self.feeds[-1].closed)
                self.do("resume")
                self.do("camera_on")
        self.assertTrue(self.feeds[-1].closed)

    def test_first_missing_frame_or_queued_revocation_beats_returning_ask(self):
        def review(req, stop):
            return dict(event_id=req.event_id, evidence=[req.event_id], action="ask",
                        message="询问", needs_confirmation=True)
        self.c.models.provider = ModelProvider(review)
        for reason in ("missing", "revoke", "stale"):
            with self.subTest(reason=reason):
                self.start()
                self.do("camera_on")
                self.do("model_once", agreement="这次照常提醒", confirmed=True, scope="报告",
                        feed=self.dev["feed"], access=self.state["accessVersion"])
                for i in range(41):
                    if not i % 8:
                        self.view()
                    self.frame(phone=Box(.3, .2, .12, .24), hands=1, contact=True, upright=True)
                job = self.c.models.active
                self.assertIsNotNone(job)
                self.c.models.worker.join(1)
                if reason == "missing":
                    self.frame()
                elif reason == "stale":
                    self.elapse(1.5)
                else:
                    self.b.send(self.data("model_off"), wait=False)
                    self.c.tick(self.now)
                    self.c.handle(self.b.take())
                self.assertFalse(self.c.session.prompts)
                self.assertFalse(self.c.models.active)
                self.assertEqual(self.c.models.records[job.ticket.event]["status"],
                                 "cancelled" if reason == "revoke" else "evidence_changed")
                self.do("stop")

    def start(self, allow=False):
        self.do("start", task="虚构实验", scope="报告", allow=allow)

    def elapse(self, seconds):
        self.now += seconds
        self.c.tick(self.now)

    def demo(self):
        self.do("switch", confirmed=True, demo=True)

    def inject(self, index):
        self.do("inject", index=index)

    def frame(self, *, pts=None, delay=.25, age=0, **kwargs):
        feed = self.feeds[-1]
        facts = Frame(**(dict(faces=1, pose=(0, 5)) | kwargs))
        feed.packets.append(Packet(self.now+delay-age, facts, 7, 4., b"fixture", pts))
        self.elapse(delay)
        return self.dev["preview"]

    def test_t01_t02_free_event_menu_and_observations(self):
        self.demo()
        self.assertEqual(json.loads(self.b.latest.history)["menu"], [
            ["只有一种线索", ["低头 15 秒", "望窗 10 秒", "空闲 60 秒", "光线不足"]],
            ["使用手机", ["桌上静放", "持机 12 秒", "再持机 2 分钟", "放下手机"]],
            ["停顿与休息", ["较长闭眼", "点头及活动变化", "离座", "返回座位"]],
            ["观察中断", ["仅见手机", "镜头被挡", "模拟断连", "重新连接"]],
        ])
        # Bind each visible index to the observation actually received by Session.
        expected = [
            ("head_down", 15, (), "ok"), ("head_turn", 10, (), "ok"),
            ("idle", 60, (), "ok"), ("unknown", 0, (), "dark"),
            ("phone_on_desk", 12, (), "ok"), ("phone_held", 12, ("hand",), "ok"),
            ("phone_held", 120, ("hand",), "ok"), ("phone_down", 0, (), "ok"),
            ("eyes_closed", 3, (), "ok"), ("nod", 12, ("change", "pause"), "ok"),
            ("away", 5, (), "ok"), ("present", 1, (), "ok"),
            ("phone_held", 12, (), "ok"), ("unknown", 0, (), "covered"),
            ("disconnect", 0, (), "disconnected"), ("present", 0, (), "ok"),
        ]
        for i, event in enumerate(expected):
            self.do("reset", confirmed=True)
            self.inject(i)
            obs = self.c.session.entries[-1].observation
            self.assertEqual((obs.kind, obs.duration, obs.signals, obs.quality), event)
            # The 120 s event itself covers the whole permission, unlike fast-forward.
            self.assertEqual(self.state["summary"]["reminders"], 1 if i == 6 else 0)
            if i == 6:
                self.assertEqual(self.state["recent"][0]["reason"], "permit_expired")
            self.assertTrue(self.state["replay"]["free"])
        self.assertFalse(self.feeds)

    def test_t03_permit_expiry_and_feedback(self):
        self.demo()
        self.inject(5)
        self.assertEqual(self.state["permission"], 108)
        self.inject(6)
        self.assertEqual(self.state["recent"][0]["reason"], "permit_expired")
        self.do("phone_down")
        self.assertEqual(self.state["summary"]["recovered"], 0)
        self.do("helpful")
        self.do("recovered")
        self.assertEqual([self.state["summary"][k] for k in
                          ("reminders", "useful", "unconfirmed", "recovered")], [1, 1, 0, 1])

    def test_t03_fast_forward_is_not_evidence(self):
        self.demo()
        self.inject(5)
        self.do("skip", seconds=120)
        self.elapse(1.1)
        self.c.publish()
        self.assertEqual(self.state["summary"]["reminders"], 0)
        self.assertEqual(set(self.state["timeline"][0]), {-1})
        self.assertIsNone(self.state["held"])
        self.assertEqual(self.state["permission"], 0)

    def test_t04_think_and_error(self):
        self.demo()
        self.inject(8)
        self.inject(9)
        self.assertTrue(self.state["prompt"])
        self.do("say", text="误判了")
        self.assertEqual(self.state["summary"]["unwanted"], 1)
        self.do("say", text="我在想问题")
        self.inject(9)
        self.assertTrue(self.state["protected"])
        self.assertEqual(self.state["summary"]["reminders"], 1)

    def test_t05_due_once_cancel_and_sleep(self):
        self.start()
        self.do("say", text="五分钟后再问")
        self.elapse(300)
        self.elapse(301)
        self.assertEqual(self.state["summary"]["reminders"], 1)
        self.view()
        self.do("later", seconds=3)
        self.do("say", text="不要五分钟后再提醒")
        self.elapse(4)
        self.do("later", seconds=1)
        self.elapse(60)
        self.assertEqual(self.state["summary"]["reminders"], 1)
        self.assertEqual(self.state["recent"][0]["reason"], "callback_invalid")
        self.assertEqual(self.state["summary"]["active_s"], 665)

    def test_t06_draft_isolation_restart_and_unique_restore(self):
        self.start()
        draft = self.do("say", text="记一下，下一步核对示例结论")
        self.assertEqual(draft["step"], "核对示例结论")
        self.assertEqual(list(self.root.iterdir()), [])
        self.do("save", confirmed=True, step=draft["step"], rest=True)
        self.assertEqual(self.state["status"], "resting")
        self.assertNotIn("核对示例结论", self.b.latest.history.decode())
        self.assertNotIn("虚构实验", self.b.latest.history.decode())
        self.demo()
        self.do("load_book")
        self.assertEqual(json.loads(self.b.latest.book)["notes"], [])
        self.do("save", confirmed=True, step="只在模拟")
        self.c.close_session()
        self.create()
        self.do("load_book")
        self.assertEqual(json.loads(self.b.latest.book)["notes"], [["报告", "虚构实验", draft["step"], 0]])
        self.do("restore", confirmed=True, task="虚构实验", scope="报告")
        self.assertEqual(self.state["recent"][0]["reason"], "saved_step")
        self.assertFalse(self.state["allowance"])
        self.do("rest")
        self.do("return")
        self.assertEqual(self.state["recent"][0]["reason"], "work_active")

    def test_t07_confirm_revoke_all_scopes_and_clear(self):
        self.start()
        for scope in SCOPES:
            with self.assertRaises(ValueError):
                self.do("pref", scope=scope, enable=True)
            self.do("pref", scope=scope, enable=True, confirmed=True)
        self.assertTrue(all(json.loads(self.b.latest.book)["prefs"].values()))
        self.do("say", text="还差一点")
        self.assertEqual(self.state["card"]["kind"], "offer")
        self.do("say", text="还差一点，五分钟后再问")
        self.assertEqual(self.state["due"], 300)
        self.assertFalse(self.do("say", text="删掉这条偏好")["enable"])
        self.do("pref", scope="报告", enable=False, confirmed=True)
        self.assertIsNone(self.state["due"])
        self.do("say", text="还差一点")
        self.assertEqual(self.state["card"]["kind"], "duration")
        self.do("save", step="示例", confirmed=True)
        self.do("edit", scope="报告", task="虚构实验", step="已编辑", confirmed=True)
        self.assertEqual(json.loads(self.b.latest.book)["notes"][0][2], "已编辑")
        self.do("remove", scope="报告", task="虚构实验", confirmed=True)
        self.do("clear", confirmed=True)
        self.assertFalse(any(json.loads(self.b.latest.book)["prefs"].values()))
        self.assertFalse(json.loads(self.b.latest.book)["notes"])

    def test_preference_question_never_writes_without_confirmation(self):
        self.start()
        for text in ("以后写报告时先问我要不要存进度","以后我写报告时，先问我要不要存进度"):
            self.assertEqual(self.do("say",text=text)["dialog"], "pref")
        for text in ("不要存进度","以后我写报告时不要存进度","不要先问我要不要存进度"):
            with self.assertRaises(ValueError):
                self.do("say",text=text)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_t08_fake_ticket_invalidated_by_web_actions(self):
        self.demo()
        for op in ("pause", "cancel", "dnd_on", "switch", "rest", "auth", "offline", "reset"):
            if not self.c.demo:
                self.demo()
            self.c.session.book.close()
            s, ticket, payload = candidate()
            self.c.session = s
            if op in ("auth", "offline"):
                s.review.configure(authorized=op != "auth", connected=op != "offline")
            else:
                self.do(op, confirmed=True, demo=False)
            self.assertIsNone(s.finish_review(ticket, payload))
            self.assertIsNone(s.finish_review(ticket, payload))
            self.assertEqual(s.summary()["model_calls"], 0)

    def test_replay_story_auto_and_pause(self):
        self.demo()
        self.do("load_book")
        self.do("replay_play")
        self.elapse(4.9)
        self.do("replay_pause")
        self.elapse(8)
        self.assertEqual(self.state["replay"]["index"], 1)
        self.view()
        self.do("replay_play")
        for row in STORY[1:]:
            self.elapse(4.9)
            self.assertEqual(self.state["recent"][0]["reason"], row[-1])
        self.assertFalse(self.state["replay"]["auto"])
        self.assertEqual(self.state["summary"]["reminders"], 2)
        self.assertEqual(json.loads(self.b.latest.book)["notes"][0][-1], 1)
        self.assertEqual(self.state["summary"]["active_s"], self.state["now"]-180)

    def test_dedupe_stale_versions_cross_task(self):
        self.start()
        req = self.data("later", seconds=120)
        old = self.data("camera_on")
        self.assertEqual(self.c.command(req), self.c.command(req))
        self.assertEqual(len(self.c.session.entries), 2)
        with self.assertRaises(Conflict):
            self.c.command(old)
        old_stop = self.data("stop")
        self.do("finish")
        self.start()
        for item in (req, old_stop, old):
            with self.assertRaises(Conflict):
                self.c.command(item)
        self.assertFalse(self.feeds)

    def test_independent_book_revision_and_save_context(self):
        self.start()
        data = self.data("save", scope="报告", task="虚构实验", confirmed=True, step="下一步")
        initial = self.state["bookVersion"]
        self.do("load_book")
        self.do("later", seconds=10)
        self.assertEqual(self.state["bookVersion"], initial)
        with self.assertRaises(Conflict):
            self.c.command(data)
        with self.assertRaises(ValueError):
            self.do("save", confirmed=True, step="旧草稿", task="其他任务", scope="报告")
        self.c.command(data | {"version": self.c.version})
        self.assertGreater(self.state["bookVersion"], initial)
        self.assertEqual(json.loads(self.b.latest.book)["notes"][0][2], "下一步")

    def test_model_and_board_projection_require_actual_sources(self):
        self.start()
        self.assertFalse(self.state["model"]["configured"])
        self.assertFalse(self.state["boardConnected"])
        self.assertEqual(self.state["summary"]["model_calls"], 0)
        self.c.board_link = SimpleNamespace(connected=True)
        self.c.session.model_calls = 3
        self.c.publish()
        self.assertTrue(self.state["boardConnected"])
        self.assertEqual(self.state["summary"]["model_calls"], 3)
        self.demo()
        self.assertFalse(self.state["boardConnected"])
        self.assertEqual(self.state["summary"]["model_calls"], 0)

    def test_camera_reply_binds_only_the_confirming_page_to_new_feed(self):
        self.start()
        self.view(tab=self.other)
        initial = self.state["accessVersion"]
        reply = self.do("camera_on")
        self.assertEqual(reply["openedFeed"], self.dev["feed"])
        self.assertTrue(reply["openedFeed"])
        self.assertFalse(self.b.latest.readers)
        self.view(preview=True)
        self.assertEqual(self.b.latest.readers, {self.tab})
        self.do("stop_inputs")
        self.assertGreater(self.state["accessVersion"], initial)
        self.assertNotEqual(self.do("camera_on")["openedFeed"], reply["openedFeed"])
        self.assertFalse(self.b.latest.readers)

    def test_per_tab_subscription_detach_and_ordering(self):
        self.start()
        self.do("camera_on")
        f = self.feeds[-1]
        stale = self.view(preview=True)
        self.view(tab=self.other, preview=True)
        self.frame(phone=Box(.2, .3, .1, .2))
        self.assertEqual(self.dev["preview"]["phone"], [.2, .3, .1, .2])
        self.view(preview=False)
        self.assertEqual(self.b.latest.readers, {self.other})
        self.view(tab=self.other, visible=False)
        self.c.command(stale)
        self.assertFalse(self.b.latest.image)
        self.assertEqual(f.calls, [True, False])
        self.assertFalse(f.closed)
        self.view(visible=False)
        self.assertTrue(f.closed)
        self.view(preview=True)
        self.assertFalse(self.dev["mode"])
        self.assertTrue(self.state["running"])

    def test_background_lease_and_revoke(self):
        self.start()
        self.do("background_on")
        self.do("windows_on")
        self.do("camera_on")
        self.view(preview=True)
        f = self.feeds[-1]
        self.elapse(.25)
        self.assertIn("开发", self.dev["activity"])
        self.view(visible=False)
        self.assertEqual(f.calls[-1], False)
        self.assertFalse(f.closed)
        self.assertFalse(self.dev["charts"])
        self.assertTrue(self.dev["windows"])
        self.elapse(15)
        self.view()
        self.do("background_off")
        self.b.streams.clear()
        self.elapse(.2)
        self.assertFalse(f.closed)
        self.elapse(2.1)
        self.assertTrue(f.closed)
        self.assertFalse(self.dev["windows"])

    def test_heartbeat_timeout_and_no_reopen(self):
        self.start()
        self.do("camera_on")
        self.view(preview=True)
        self.elapse(6.01)
        self.assertTrue(self.feeds[-1].closed)
        self.view(preview=True)
        self.assertFalse(self.dev["mode"])

    def test_manual_priority_and_all_release_routes(self):
        with self.assertRaises(ValueError):
            self.do("windows_on")
        self.start()
        for op in ("stop_inputs", "pause", "rest", "finish", "stop", "switch"):
            self.do("camera_on")
            self.do("windows_on")
            self.do("background_on")
            self.view(preview=True)
            self.do("phone_start")
            for _ in range(6):
                self.frame(phone=Box(.4, .2, .1, .2), upright=True, hands=1, contact=True)
            self.assertTrue(self.state["manual"])
            self.assertEqual(self.state["recent"][0]["reason"], "manual_priority")
            self.do("phone_down")
            self.do(op, confirmed=True, demo=True)
            self.assertFalse(self.dev["mode"] or self.dev["windows"] or self.dev["background"])
            self.assertTrue(self.feeds[-1].closed)
            if op == "pause":
                self.do("resume")
            if op == "rest":
                self.do("return")
            if op in ("finish", "stop"):
                self.start()
            self.assertFalse(self.dev["mode"])
            self.assertFalse(any(self.dev["calibrated"]))

    def test_stale_frames_calibration_and_reset(self):
        self.do("camera_on")
        self.view(preview=True)
        self.assertIsNone(self.frame(age=2))
        for name, pitch in (("screen", 5), ("notebook", 30)):
            for _ in range(4):
                self.frame(pose=(0, pitch))
            self.do("calibrate", name=name)
        for x in (-1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                self.do("dock", x=x, y=.2, feed=self.dev["feed"])
        self.do("dock", x=.5, y=.7, feed=self.dev["feed"])
        self.assertTrue(all(self.dev["calibrated"]))
        self.assertAlmostEqual(self.frame()["dock"][0], .36)
        self.do("cal_reset")
        self.assertFalse(any(self.dev["calibrated"]))

    def test_sample_ack_order_timeout_and_no_daily_event(self):
        self.view(screen="sample")
        self.do("sample_start")
        frame = self.frame(pts=0.)
        self.assertTrue(frame)
        self.assertEqual(self.frame(pts=.25), frame)
        ack = dict(op="rendered", n=frame["n"], index=1, pts=0., key=self.b.latest.frame_key)
        with self.assertRaises(ValueError):
            self.c.command(dict(tab=self.other, **ack))
        self.c.command(dict(tab=self.tab, **ack))
        with self.assertRaises(ValueError):
            self.c.command(dict(tab=self.tab, **ack))
        self.elapse(.1)
        self.assertEqual(self.dev["preview"]["index"], 2)
        for _ in range(5):
            self.view(screen="sample")
            self.elapse(4.2)
        self.assertTrue(self.feeds[-1].closed)
        self.assertEqual(self.dev["sample"]["status"], "aborted")
        self.assertFalse(self.state["recent"])
        self.assertFalse(list(self.root.iterdir()))

    def test_first_eof_projection_does_not_report_stopped_vision_as_active(self):
        self.view(screen="sample", chart=False)
        self.do("sample_start")
        self.assertEqual(self.state["resources"]["requested"], "full")
        self.elapse(5)
        self.assertTrue(self.state["resources"]["same_source"])
        self.feeds[-1].packets.append(None)
        self.elapse(.1)
        self.assertFalse(self.dev["mode"])
        self.assertEqual(self.state["resources"]["requested"], "idle")
        self.assertFalse(self.state["resources"]["same_source"])
        self.assertIsNone(self.state["resources"]["fps"])
        self.elapse(5)
        self.assertTrue(self.state["resources"]["same_source"])

    def test_sample_owner_disconnect_and_shedding(self):
        with self.assertRaises(ValueError):
            self.do("sample_start")
        for how in ("hidden", "dropped", "early_eof", "limit"):
            self.view(screen="sample")
            self.do("sample_start")
            self.frame(pts=0.)
            if how == "hidden":
                self.view(visible=False)
            elif how == "dropped":
                self.b.streams.clear()
            elif how == "limit":
                self.c.meter.budget.transition(self.now, 1, "合成超限")
            else:
                self.c.command(dict(tab=self.tab, op="rendered", key=self.b.latest.frame_key,
                                    n=self.dev["preview"]["n"], index=1, pts=0.))
                self.feeds[-1].packets.append(None)
            self.elapse(.1)
            self.assertTrue(self.feeds[-1].closed)
            self.assertEqual(self.dev["sample"]["status"], "aborted")
            self.assertFalse(self.b.latest.image)
        with self.assertRaisesRegex(ValueError, "降载"):
            self.do("sample_start")
        self.assertEqual(len(self.feeds), 4)

    def test_slow_preview_advances_without_fabricating_observations(self):
        self.start()
        self.do("camera_on")
        self.view(preview=True)
        feed = self.feeds[-1]
        self.c.meter.budget.transition(self.now, 2, "合成降载")
        feed.packets.append(Packet(self.now, Frame(faces=1, pose=(0, 5)), 40, .5, interval=2))
        self.elapse(.05)
        for i in range(1, 12):
            feed.packets.append(Packet(self.now, None, 0, 0, preview=bytes([i])))
            self.elapse(1/6)
            self.assertEqual(self.b.latest.image, bytes([i]))
            self.assertEqual(self.dev["preview"]["n"], i)
            self.assertEqual(self.dev["frames"], 1)
            self.assertEqual(self.dev["pose"], "在座")
        self.assertTrue(feed.slow.is_set())
        self.view(preview=False)
        self.assertFalse(self.b.latest.image)

    def test_protective_stop_never_reopens(self):
        self.start()
        self.do("camera_on")
        self.view(preview=True)
        b = self.c.meter.budget
        f = self.feeds[-1]
        for level in (1, 2, 3):
            b.transition(self.now, level, "合成阈值")
            self.elapse(.05)
            self.assertEqual(self.dev["encoding"], level < 3)
            self.assertFalse(self.dev["charts"])
            if level == 2:
                self.assertTrue(f.slow.is_set())
        self.assertTrue(f.closed)
        self.view(preview=True)
        self.assertFalse(self.dev["mode"])
        self.do("cancel")
        self.do("stop_inputs")
        self.assertEqual(len(self.feeds), 1)

    def test_live_subscription_recovers_only_what_is_requested(self):
        self.start()
        self.do("camera_on")
        self.view(preview=True)
        feed = self.feeds[-1]
        original_read = self.c.meter.read
        def meter(source):
            raw = original_read(source)
            raw["parts"]["backend"]["private_ws_mib"] = 655 if self.now <= 175 else 30
            return raw
        self.c.meter.read = meter
        for step in range(1, 40):
            self.view(preview=step <= 15, chart=True)
            self.elapse(5)
            r = self.state["resources"]
            self.assertEqual(r["requested"], "full")
            self.assertEqual(r["level"], (0 if step < 3 else 1 if step < 15 else
                                           2 if step < 27 else 1 if step < 39 else 0))
            self.assertEqual(feed.slow.is_set(), r["level"] == 2)
            self.assertEqual(self.dev["charts"], not r["level"])
            self.assertEqual(self.dev["encoding"], step <= 15)
        self.assertFalse(feed.closed)
        self.assertEqual(feed.calls,[True,False])
        self.assertFalse(self.b.latest.image)
        self.view(preview=True)
        self.assertTrue(self.dev["encoding"])

    def test_bad_media_timing_fails_closed(self):
        self.view(screen="sample")
        self.do("sample_start")
        self.frame(pts=.75)
        self.assertEqual(self.dev["sample"]["status"], "aborted")
        self.assertTrue(self.feeds[-1].closed)
        self.assertFalse(self.b.latest.image)
        self.assertFalse(self.state["events"])
        self.assertFalse(list(self.root.iterdir()))

    def test_preflight_refusal_before_open(self):
        self.view(screen="sample")
        with patch("app.web.inputs.sample", return_value=({"available_mib": 1900, "commit_pct": 97.1},)):
            self.do("sample_start")
        self.assertFalse(self.feeds)
        self.assertEqual(self.state["resources"]["level"],3)
        self.assertEqual(self.dev["sample"]["status"],"aborted")
        self.assertIn("内存", self.dev["sample"]["message"])
        self.view(screen="sample")
        self.assertFalse(self.feeds)
        self.do("sample_start")
        self.assertEqual(len(self.feeds),1)
        self.assertEqual(self.dev["sample"]["status"],"playing")

    def test_tail_limit_and_event_sanitization(self):
        self.start()
        for _ in range(810):
            self.c.session.command("cancel")
        self.c.publish()
        rows = json.loads(self.b.latest.history)["rows"]
        self.assertEqual(len(rows), 800)
        self.assertNotIn("虚构实验", self.b.latest.history.decode())
