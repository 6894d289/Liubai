"""Behavior checks against the two-week plan and the examples in section 11."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from adapters.maix import Detection, decode, encode
from adapters.sources import BOARD_SIM, CAMERA, REPLAY, WINDOWS, Board
from adapters.replay import TASK, STEP, dispatch, STORY
from coach.intents import parse
from coach.notebook import Notebook
from coach.session import Session
from tests.reference.maix_pure import encode_objs, decode_objs
from tools.replay import candidate, simulated, run_cases
import struct


class SessionPolicy(TestCase):
    def test_replay_twice(self):
        with patch("socket.socket",side_effect=AssertionError("no network")):
            def snapshot():
                return [(c["id"],c["summary"],[(row["decision"]["reason"],row["execution"]["at"])
                        for row in c["trace"]]) for c in run_cases()]
            first,second=snapshot(),snapshot()
        self.assertEqual(first,second)
        self.assertGreaterEqual(len(first),38)

    def test_default_input_and_sentinel(self):
        s=Session(Notebook(),simulated=False)
        s.start("irrelevant")
        self.assertFalse(s.sources_enabled)
        self.assertIsNone(s.observe(CAMERA.make(s,"reading")))
        with self.assertRaises(PermissionError): Board().make(s,"reading")
        with self.assertRaises(ValueError): REPLAY.make(s,"reading")
        with self.assertRaises(PermissionError): dispatch(s,STORY[0][1:])
        s.enable_source("windows",True)
        self.assertEqual(s.observe(WINDOWS.make(s,"activity")).decision.action,"silent")
        s.command("pause")
        self.assertFalse(s.sources_enabled)
        s.command("resume")
        self.assertFalse(s.sources_enabled)

    def test_reject_old_future_duplicate_and_unknown(self):
        s=simulated()
        r=REPLAY.make(s,"head_down",event_id="ev")
        self.assertIsNotNone(s.observe(r))
        self.assertIsNone(s.observe(r))
        for bad in (replace(r,at=1),replace(r,source="camera"),replace(r,kind="later"),
                    replace(r,source="other"),replace(r,task_version=20),
                    replace(r,duration=float("nan")),replace(r,signals=("url",))):
            self.assertIsNone(s.observe(bad))
        s.advance(5)
        self.assertIsNone(s.observe(r))
        s.start("新任务")
        self.assertIsNone(s.observe(r))
        self.assertEqual(s.summary()["reminders"],0)

    def test_missing_hand_not_a_hold(self):
        s=simulated()
        s.advance(30)
        entry=s.observe(REPLAY.make(s,"phone_held",duration=30,signals=("down","moved")))
        self.assertEqual(entry.decision.reason,"uncertain_hold")
        self.assertEqual(s.card.kind,"unknown")
        self.assertFalse(s.prompts)

    def test_missing_samples_do_not_count_as_a_hold(self):
        s=simulated()
        s.advance(3)
        s.observe(REPLAY.make(s,"phone_held",duration=3,signals=("hand",)))
        s.advance(120)
        s.observe(REPLAY.make(s,"phone_held",duration=2,signals=("hand",)))
        self.assertFalse(s.prompts)
        s.advance(8)
        s.observe(REPLAY.make(s,"phone_held",duration=10,signals=("hand",)))
        self.assertEqual(len(s.prompts),1)

    def test_manual_phone_timer(self):
        for allowed,seconds in [(False,10),(True,120)]:
            s=Session(Notebook(),simulated=False)
            s.start(TASK, allow_once=allowed)
            s.manual_phone_start()
            s.advance(seconds-1)
            self.assertFalse(s.prompts)
            s.advance(1)
            self.assertEqual(len(s.prompts),1)
            self.assertEqual(s.card.kind,"phone")
            s.advance(300)
            self.assertEqual(len(s.prompts),1)
            s.manual_phone_down()
            self.assertEqual(s.summary()["recovered"],0)
            s.command("recovered")
            self.assertEqual(s.summary()["recovered"],1)

    def test_pause_rest_and_revoke(self):
        for action in ("pause","rest","stop","finish","dnd_on","cancel","preference_off","forget"):
            with self.subTest(action=action):
                s=simulated()
                s.command("later")
                s.advance(240)
                s.command(action)
                s.advance(700)
                self.assertIsNone(s.due)
                self.assertFalse(s.prompts)

    def test_expired_during_suspend(self):
        s=Session(Notebook(),simulated=False)
        s.start("测试")
        s.command("later")
        s.advance(309)
        self.assertFalse(s.prompts)
        self.assertIsNone(s.due)
        s.manual_phone_start()
        s.advance(600)
        self.assertFalse(s.prompts)

    def test_adjusting_phone_does_not_change_unrelated_deadlines(self):
        for cmd in ("allow", "disallow"):
            for protection in ("later", "think"):
                with self.subTest(cmd=cmd, protection=protection):
                    s=simulated(cmd=="disallow")
                    s.command(protection)
                    s.advance(60)
                    s.command(cmd)
                    self.assertEqual(s.quiet_until,300)
                    self.assertEqual(s.phone_left,120 if cmd=="allow" else 0)
                    s.advance(240)
                    self.assertEqual(len(s.prompts),int(protection=="later"))
                    self.assertIsNone(s.due)

    def test_decline_pending_callback(self):
        s=simulated()
        s.command("preference_on")
        s.command("later")
        s.advance(240)
        s.command(parse("这次不用").name)
        self.assertIsNone(s.due)
        s.advance(460)
        self.assertFalse(s.prompts)
        self.assertEqual(s.command("almost").decision.action,"offer_bookmark")
        s.book.close()

    def test_single_or_misaligned_break_signals_are_silent(self):
        for interval,flags in [(30,("change",)),(30,("pause",)),(121,("change","pause")),(0,("change","pause"))]:
            s=simulated()
            s.observe(REPLAY.make(s,"nod",duration=2))
            s.advance(interval)
            s.observe(REPLAY.make(s,"eyes_closed",duration=2,signals=flags))
            self.assertFalse(s.prompts)
        s.command("reported_tired")
        self.assertEqual(s.card.kind,"question")
        s.command("rest")
        self.assertEqual(s.state,"resting")

    def test_refusal_and_clear(self):
        for command in ("decline","preference_off"):
            s=simulated()
            s.command("preference_on")
            s.command("almost",event_id="intent-1")
            self.assertEqual(s.card.kind,"offer")
            s.command(command)
            self.assertIsNone(s.command("almost",event_id="intent-1"))
            self.assertFalse(s.book.notes())
            s.start("另一份报告")
            self.assertEqual(s.command("almost").decision.action,
                             "offer_bookmark" if command=="decline" else "confirm_delay")
            s.book.close()

    def test_deleted_preference_not_replayed_after_restart(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"disk.sqlite3"
            n=Notebook(path)
            s=Session(n,simulated=False)
            s.start(TASK)
            s.command("preference_on")
            s.command("save",step=STEP)
            s.command("later")
            s.command("preference_off")
            self.assertIsNone(s.due)
            self.assertFalse(s.review_context()["preference_codes"])
            n.close()
            n=Notebook(path)
            s=Session(n,simulated=False)
            self.assertEqual(s.start(TASK).decision.action,"show_bookmark")
            self.assertFalse(s.review_context()["preference_codes"])
            self.assertEqual(s.command("almost").decision.action,"confirm_delay")
            self.assertIsNone(s.due)
            s.command("forget")
            n.close()

    def test_dnd_and_late_decline(self):
        for cmd in ("cancel","dnd_on","decline","preference_off","stop","forget","rest"):
            s,t,payload=candidate()
            s.command(cmd)
            self.assertIsNone(s.finish_review(t,payload),cmd)
            self.assertFalse(s.prompts)
            self.assertIsNone(s.review.pending)

    def test_privacy_and_category(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"disk.sqlite3"
            n=Notebook(path)
            s=Session(n,simulated=False)
            s.start("private_task")
            s.command("later")
            self.assertFalse(path.exists())
            s.command("preference_on")
            s.command("save",step="private_note")
            trail=json.dumps([e.export(False) for e in s.entries])
            self.assertNotIn("private_task",trail)
            self.assertNotIn("private_note",trail)
            s.start("private_task","编程",False)
            self.assertFalse(s.review_context()["preference_codes"])
            self.assertEqual(s.command("almost").decision.action,"confirm_delay")
            s.command("forget")
            self.assertFalse(n.notes())
            n.close()

    def test_memory_scope_and_no_auto_promotion(self):
        for task in ("报告","阅读","编程","其他"):
            s=simulated()
            for i in range(5):
                s.start("第"+str(i)+"轮",task,False)
                self.assertEqual(s.command("almost").decision.action,"confirm_delay")
                s.command("later")
                s.command("stop")
            self.assertFalse(s.book.exists)

    def test_timer_not_implicitly_a_bookmark(self):
        s=simulated()
        s.command("later")
        s.advance(300)
        self.assertEqual(len(s.prompts),1)
        self.assertFalse(s.book.notes())
        s.command("error")
        s.advance(600)
        self.assertEqual(s.summary()["unwanted"],1)
        self.assertEqual(s.summary()["unconfirmed"],0)
        self.assertFalse(s.book.notes())


class ProtocolAndCommands(TestCase):
    def test_wire_compatibility(self):
        pair=(Detection(11,22,33,44,67,.875),Detection(-9,4,51,43,0,.75))
        payload=encode_objs(pair)
        self.assertEqual(encode(pair),payload)
        self.assertEqual(len(payload),28)
        self.assertEqual(decode(payload),pair)
        with self.assertRaises(struct.error): decode_objs(payload)
        with self.assertRaises(ValueError): decode(payload[:-1])
        with self.assertRaises(ValueError): decode(payload+b"\x00")

    def test_commands(self):
        for phrase,action in {
            "还差一点":"almost","我在想问题":"think","让我写完这段":"think",
            "我还差一点，五分钟后再问":"later","再等五分钟":"later","五分钟后提醒":"later",
            "我怕回来忘了，帮我记一下，下一步核对表 2 的单位。":"draft",
            "我有点累了":"reported_tired","不要五分钟后再提醒":"cancel","这次不用":"decline",
            "以后也别再问了，删掉这条偏好":"request_delete_pref","今天别提醒":"dnd_on",
            "以后我写报告时，先帮我存进度":"request_pref"
        }.items():
            self.assertEqual(parse(phrase).name,action,phrase)
        for phrase in ("","等一下","不要休息","留白","下次再说","不要存进度","给我七十分钟","我在看书"):
            self.assertIsNone(parse(phrase),phrase)
        self.assertEqual(parse("再给我二十五分钟").seconds,1500)
        self.assertEqual(parse("帮我记一下，下一步核对表 2 的单位。").step,STEP)
