"""Real loopback transport and controller, synthetic PCM/pixels, scripted MAP replies."""
from array import array
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from adapters import map_api
from adapters.camera import Packet
from adapters.vision import Frame
from app.web import agent, tools
from app.web.partner import Call, Turn
from app.web.smoke import Client, Service, disabled


def ok(body):
    return "ok", body, ""


def reply(text=None, *calls):
    msg = dict(content=text)
    if calls:
        msg["tool_calls"] = [dict(id=str(i), type="function", function=dict(
            name=name, arguments=json.dumps(args))) for i, (name, args) in enumerate(calls)]
    return ok(dict(choices=[dict(message=msg)]))


MODELS = ok(dict(data=[dict(id=agent.MODEL, capabilities=dict(limited_free=True))]))
START = dict(task="读论文", scope="阅读", allow_phone=False)


class AgentTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.feed = Mock(mode="camera", slow=None)
        self.feed.poll.return_value = None, 0
        self.open_camera = Mock(return_value=self.feed)
        self.enterContext(patch("app.web.inputs.sample", return_value=(
            dict(available_mib=2048, commit_pct=50),)))
        self.enterContext(patch.object(agent, "credential", return_value="offline-secret"))
        self.request = self.enterContext(patch.object(agent, "request", return_value=MODELS))
        self.enterContext(patch.object(agent.tts, "_voxcpm", side_effect=AssertionError("offline")))
        self.hui = self.enterContext(patch.object(agent.tts, "_huihui", return_value=bytes(4800)))
        service = self.enterContext(Service(tmp, feed_factory=self.open_camera, probe_factory=disabled))
        self.client = client = Client(service.server.invite())
        state = client.login()
        client.connect()
        self.addCleanup(client.disconnect)
        client.view()
        client.command(state, "partner_start", enabled=True, access=state["accessVersion"])
        self.bridge = service.bridge
        self.call = self.bridge.call
        self.brain = agent.Brain(self.call, self.bridge)

    def tool(self, name, **args):
        return self.brain.tool(self.call.turn, name, args)

    def ask(self, text, *responses):
        if not self.brain.free_on:
            self.brain.connect()
        self.request.reset_mock()
        self.request.side_effect = responses
        return self.brain.answer(text, self.call.turn)

    def spoken(self, text, name, **args):
        self.assertEqual(self.ask(text, reply(None, (name, args)), reply("操作完成")), "操作完成")
        body = self.request.call_args.args[1]
        self.assertEqual(body["messages"][-1]["role"], "tool")
        self.assertIs(self.call, self.bridge.call)
        self.assertFalse(self.call.stop.is_set())
        return json.loads(body["messages"][-1]["content"])

    def test_conversation_tasks_checkpoint_and_resume(self):
        self.brain.connect()
        self.assertTrue(self.spoken("查下目前的状态", "get_status")["placeholder"])
        state = self.spoken("开始读论文，不允许用手机", "start_task", **START)
        self.assertEqual(state["task"], "读论文")
        step = "下一步不要归一化，不对就取消"
        self.spoken("帮我存个档，" + step, "save_checkpoint", step=step)
        self.assertIn("已存档：" + step, str(self.client.request("state")))
        self.ask("你好", reply("你好"))
        self.assertNotIn("pending", self.request.call_args.args[1]["messages"][0]["content"])
        self.assertEqual(self.tool("get_status")["pending"], step)
        self.assertEqual(self.spoken("查下存档", "list_checkpoints")["notes"][0]["step"], step)
        self.assertEqual(self.spoken("先暂停", "pause_task")["state"], "paused")
        self.assertEqual(self.spoken("继续任务", "resume_task")["state"], "active")
        self.assertEqual(self.spoken("结束这轮", "stop_task")["state"], "ended")
        self.spoken("重新开始读论文", "start_task", **START)
        self.assertFalse(self.tool("get_status")["pending"])
        self.spoken("这项任务已经完成了", "finish_task")
        self.assertIn("error", self.tool("start_task", **START))
        self.assertEqual(len(self.brain.history), 8)

    def test_desk_explicit_camera_first_stable_frame_then_close(self):
        import cv2
        import numpy as np

        self.assertEqual(self.tool("look_at_desk", question="我在干嘛"), {"status":"camera_off"})
        self.open_camera.assert_not_called()
        jpeg = cv2.imencode(".jpg", np.full((576, 1024, 3), 80, dtype=np.uint8))[1].tobytes()
        def poll():
            request = self.feed.request_desk
            if request.called and request.call_args.args[0]:
                return Packet(time.monotonic()-.001, Frame(), 10, 4, desk=jpeg), 0
            return None, 0
        self.feed.poll.side_effect = poll
        question = "帮我打开摄像头看看我现在在干嘛"
        result = self.ask(question, reply(None, ("set_camera", dict(enabled=True))),
                          reply(None, ("look_at_desk", dict(question=question))), reply("桌面上是灰色的。"))
        self.assertEqual(result, "桌面上是灰色的。")
        self.open_camera.assert_called_once_with("camera")
        body = self.request.call_args.args[1]
        self.assertNotIn("tools", body)
        url = body["messages"][-1]["content"][1]["image_url"]["url"]
        self.assertEqual(url, "data:image/jpeg;base64," + base64.b64encode(jpeg).decode())
        self.assertNotIn("image_url", repr(self.brain.history))
        self.assertFalse(self.spoken("把摄像头关掉", "set_camera", enabled=False)["camera"])
        self.feed.close.assert_called_once()
        self.assertNotIn("base64", str(self.request.call_args))

    def test_interrupt_while_waiting_for_camera_releases_one_shot_without_upload(self):
        pending, cleared = threading.Event(), threading.Event()
        self.feed.request_desk.side_effect = lambda enabled: (pending if enabled else cleared).set()
        self.assertTrue(self.tool("set_camera", enabled=True)["camera"])
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.ask, "看看我在做什么",
                              reply(None, ("look_at_desk", dict(question="我在做什么"))))
            self.assertTrue(pending.wait(2))
            self.call.cut()
            with self.assertRaises(InterruptedError):
                job.result(timeout=1)
            self.assertTrue(cleared.wait(1))
        self.assertEqual(self.request.call_count, 1)
        self.assertFalse(self.call.stop.is_set())

    def test_denied_commands_and_two_step_bound(self):
        for name, args in (("exit", {}), ("clear", {}), ("shell", {}), ("set_camera", {"enabled":1}),
                           ("start_task", START | {"scope":"随意"}), ("set_snooze", {"minutes":True}),
                           ("set_snooze", {"minutes":61}), ("set_snooze", {"minutes":0}),
                           ("save_checkpoint", {"step":" "}), ("set_persona", {"persona":"other"}),
                           ("get_status", {"unexpected":"x"}), ("pause_task", None)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                tools.validate(name, args)
            self.assertIn("没有执行", self.ask("试试", reply(None, (name, args))))
        self.assertIn("两步", self.ask("查询状态和进度，再打开摄像头",
            reply(None, ("get_status", {}), ("list_checkpoints", {}), ("set_camera", {"enabled":True}))))
        self.open_camera.assert_not_called()
        self.assertIs(self.call, self.bridge.call)

    def test_declines_and_model_prose_cannot_grant_actions(self):
        for text in ("摄像头打开了吗", "不要开相机", "我在干嘛", "摄像头开着吗"):
            self.ask(text, reply(None, ("set_camera", dict(enabled=True))))
        self.open_camera.assert_not_called()
        for text in ("不用存档", "请别记了", "帮我取消存档", "先不要记下来", "现在有存档吗"):
            self.ask(text, reply(None, ("save_checkpoint", dict(step="错误记录"))))
        self.ask("先不要记下来这次联调", reply(None, ("save_checkpoint", dict(step="这次联调"))))
        self.ask("今天怎么样", reply("已经存档：不可写入"))
        self.assertEqual(self.tool("list_checkpoints")["notes"], [])

    def test_grounded_allows_natural_phrasing_and_minor_asr_typo_fixes(self):
        self.assertTrue(agent.grounded("set_camera", {"enabled": True}, "帮我打开摄像头，看看我是不是在玩手机"))
        self.assertTrue(agent.grounded("set_camera", {"enabled": True}, "打开镜头吧，不然你看不到我"))
        self.assertTrue(agent.grounded("look_at_desk", {"question": "第几页"}, "帮我看看桌上那个本子，不用念出来"))
        self.assertFalse(agent.grounded("look_at_desk", {"question": "看我"}, "不要看桌面"))
        self.assertTrue(agent.grounded("save_checkpoint", {"step": "下一步做实验"}, "帮我存个档，不然等会儿忘了，下一步做实验"))
        self.assertTrue(agent.grounded("save_checkpoint", {"step": "下一步测去掉归一化"}, "帮我存个档，下一步测去掉规一化"))
        self.assertFalse(agent.grounded("save_checkpoint", {"step": "模型编造的内容"}, "帮我存个档，刚看完第三章"))

    def test_tool_protocol_fallback_persists_and_json_is_strict(self):
        result = self.ask("换活泼一点", ("HTTP_400", {}, ""), reply(
            '{"tool":"set_persona","args":{"persona":"lively"}}'), reply('{"reply":"换好啦"}'))
        self.assertEqual(result, "换好啦")
        self.assertEqual(self.call.persona, "lively")
        self.assertEqual(["tools" in c.args[1] for c in self.request.call_args_list], [True, False, False])
        self.assertEqual(self.ask("你好", reply('{"reply":"你好呀"}')), "你好呀")
        self.assertIn("15～28字", str(self.request.call_args.args[1]))
        self.assertNotIn("tools", self.request.call_args.args[1])
        for obj in ('{"tool":"exit","tool":"get_status","args":{}}', '{"reply":"x","args":{}}',
                    '命令 {"tool":"clear","args":{}}'):
            with self.assertRaises(ValueError):
                self.ask("不要执行", reply(obj))

    def test_empty_calls_fallback_and_proactive_no_permissions(self):
        plain_empty = ok(dict(choices=[dict(message=dict(content="你好。", tool_calls=[]))]))
        self.assertEqual(self.ask("你好", plain_empty), "你好。")
        self.assertTrue(self.brain.native)
        blank = ok(dict(choices=[dict(message=dict(content="", tool_calls=[]))]))
        self.assertEqual(self.ask("好", blank, reply('{"reply":"好的"}')), "好的")
        self.assertFalse(self.brain.native)
        self.request.side_effect = [reply("还需要用手机吗")]
        self.brain.answer("", self.call.turn, event="phone_question")
        body = self.request.call_args.args[1]
        self.assertNotIn("tools", body)
        self.assertEqual(json.loads(body["messages"][-1]["content"])["event"], "phone_question")

    def test_local_only_speech_overrides_cloud_offer(self):
        models = MODELS[1]["data"] + [dict(id="VoxCPM", capabilities=dict(limited_free=True))]
        self.request.return_value = ok(dict(data=models))
        with patch.dict(agent.os.environ, LIUBAI_CLOUD_TTS="0"):
            self.brain.connect()
        self.assertIsNone(self.brain.speech_model)
        self.request.return_value = reply("你好。")
        emit = Mock()
        self.brain.respond(self.call.turn, "你好", "", emit)
        self.hui.assert_called_once_with("你好。", self.call.turn)
        agent.tts._voxcpm.assert_not_called()
        self.assertEqual(self.call.requests, 2)
        self.assertEqual(emit.call_args.args, ("audio",))

    def test_legacy_40_rows_allow_verified_discovery_chat_and_speech(self):
        # An existing ledger survives the upgrade without resetting the count.
        with closing(sqlite3.connect(self.bridge.ledger)) as db:
            db.execute("CREATE TABLE probes (day TEXT, budget TEXT, until REAL, result TEXT)")
            db.executemany("INSERT INTO probes VALUES (?, '0', 0, 'partner-chat')",
                           [(map_api.today(),)] * 40)
            db.commit()
        models = MODELS[1]["data"] + [dict(id="VoxCPM", capabilities=dict(limited_free=True))]
        self.request.side_effect = [ok(dict(data=models)), reply("你好。")]
        agent.tts._voxcpm.side_effect = lambda *args: iter([bytes(4)])
        with patch.dict(agent.os.environ, LIUBAI_CLOUD_TTS="1"):
            self.brain.connect()
        self.assertEqual(self.call.requests, 41)
        self.brain.respond(self.call.turn, "你好", "", Mock())
        self.assertEqual(self.call.requests, 43)
        agent.tts._voxcpm.assert_called_once()
        self.hui.assert_not_called()
        with closing(sqlite3.connect(self.bridge.ledger)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM probes").fetchone()[0], 43)

    def test_permission_missing_paid_or_expired_never_sends_chat(self):
        real_35b = ok(dict(data=[dict(id=agent.MODEL, capabilities=dict(vision=True, input_text=True, function_call=True))]))
        self.request.side_effect = [("HTTP_403", {}, ""), real_35b,
                                    ok(dict(data=[dict(id="Other-Model")])),
                                    ok(dict(data=[dict(id=agent.MODEL, capabilities={"limited_free":False})]))]
        with self.assertRaisesRegex(agent.Unavailable, "HTTP_403"):
            self.brain.connect()
        self.brain.connect()
        with patch.object(agent, "today", return_value="2099-01-01"):
            with self.assertRaisesRegex(agent.Unavailable, "重新连接"):
                self.brain.complete([], self.call.turn)
        with self.assertRaisesRegex(agent.Unavailable, "没有 MiniCPM-V 35B 权限"):
            self.brain.connect()
        with self.assertRaisesRegex(agent.Unavailable, "重新连接"):
            self.brain.complete([], self.call.turn)
        with self.assertRaisesRegex(agent.Unavailable, "非限免"):
            self.brain.connect()
        with self.assertRaisesRegex(agent.Unavailable, "重新连接"):
            self.brain.complete([], self.call.turn)
        self.assertEqual(self.request.call_count, 4)
        self.assertTrue(all(c.args[1] is None for c in self.request.call_args_list))

    def test_retry_after_http_date_and_missing_header(self):
        with patch("adapters.map_api.time.time", return_value=100):
            self.assertEqual(map_api.RateLimited.from_header("Thu, 01 Jan 1970 00:03:00 GMT").until, 180)
            for header in ("", None, "malformed"):
                self.assertEqual(map_api.RateLimited.from_header(header).until, 160)

    def test_list_429_survives_restart_and_blocks_vision_without_double_counting(self):
        self.request.side_effect = [("429", {}, "120"), MODELS]
        now = int(time.time())
        with patch.object(map_api.time, "time", return_value=now):
            with self.assertRaisesRegex(agent.Unavailable, "官方限流"):
                self.brain.connect()
        self.assertEqual(self.call.retry_at, now+120)
        other = agent.Brain(Call("other", "阅读"), self.bridge)
        with self.assertRaisesRegex(agent.Unavailable, "官方限流"):
            other.connect()
        with closing(sqlite3.connect(self.bridge.ledger)) as db, self.assertRaises(map_api.RateLimited):
            map_api.reserve_request(db, map_api.today(), tag="vision-phone")
        self.assertEqual(self.request.call_count, 1)
        with patch.object(map_api.time, "time", return_value=now+121):
            other.connect()
        self.assertEqual(other.call.requests, 2)

    def test_chat_429_blocks_next_attempt_even_across_midnight(self):
        self.request.side_effect = [MODELS, ("429", {}, "33")]
        self.brain.connect()
        with self.assertRaisesRegex(agent.Unavailable, "北京时间"):
            self.brain.complete([], self.call.turn)
        with patch.object(agent, "today", return_value="2099-01-01"):
            with self.assertRaisesRegex(agent.Unavailable, "官方限流"):
                agent.Brain(self.call, self.bridge).connect()
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.call.requests, 2)

    def test_speaker_is_pinned_per_call_and_timeout_does_not_toggle_back(self):
        models = MODELS[1]["data"] + [dict(id="VoxCPM2", capabilities=dict(limited_free=True))]
        self.request.side_effect = [ok(dict(data=models)), reply("一。"), reply("二。"), reply("三。"),
                                    ok(dict(data=models))]
        agent.tts._voxcpm.side_effect = [[bytes(4)], TimeoutError(), [bytes(4)]]
        ref = ("synthetic-wav", "原文不进快照")
        with patch.dict(agent.os.environ, LIUBAI_CLOUD_TTS="1"), patch.object(
                agent.tts, "load_reference", return_value=ref) as load:
            self.brain.connect()
            self.assertEqual(self.call.voice_source, "VoxCPM2 固定音色")
            for _ in range(3):
                self.brain.respond(self.call.turn, "你好", "", Mock())
            load.assert_called_once_with(self.bridge.ledger.parent / "voice" / "liubai.wav")
            self.assertEqual(agent.tts._voxcpm.call_count, 2)
            self.assertTrue(all(c.args[-1] is ref for c in agent.tts._voxcpm.call_args_list))
            self.assertEqual(self.hui.call_count, 2)
            self.assertIn("慧慧", self.call.voice_source)
            self.assertIsNone(self.brain.speech_model)
            fresh = agent.Brain(Call("new", "任务"), self.bridge)
            fresh.connect()
            self.assertEqual(fresh.speech_model, "VoxCPM2")
            self.assertEqual(load.call_count, 2)

    def test_missing_transcript_never_uploads_audio_or_changes_to_random_voice(self):
        models = MODELS[1]["data"] + [dict(id="VoxCPM2", capabilities=dict(limited_free=True))]
        self.request.side_effect = [ok(dict(data=models)), reply("收到。")]
        with patch.dict(agent.os.environ, LIUBAI_CLOUD_TTS="1"), patch.object(
                agent.tts, "load_reference", side_effect=FileNotFoundError()):
            self.brain.connect()
        self.brain.respond(self.call.turn, "你好", "", Mock())
        self.assertIn("样本无效", self.call.voice_source)
        agent.tts._voxcpm.assert_not_called()
        self.hui.assert_called_once()

    def test_cloud_speech_429_records_backoff_before_huihui_fallback(self):
        models = MODELS[1]["data"] + [dict(id="VoxCPM", capabilities=dict(limited_free=True))]
        self.request.side_effect = [ok(dict(data=models)), reply("你好。")]
        agent.tts._voxcpm.side_effect = map_api.RateLimited.from_header("60")
        with patch.dict(agent.os.environ, LIUBAI_CLOUD_TTS="1"):
            self.brain.connect()
        self.brain.respond(self.call.turn, "你好", "", Mock())
        self.hui.assert_called_once()
        self.assertEqual(self.call.requests, 3)
        with self.assertRaisesRegex(agent.Unavailable, "官方限流"):
            self.brain.complete([], self.call.turn)
        self.assertEqual(self.request.call_count, 2)

    def test_snooze_cancel_think_and_late_tool_rejected(self):
        result = self.spoken("再等五分钟", "set_snooze", minutes=5)
        self.assertIn(result["snooze_seconds"], [299, 300])
        self.assertEqual(self.spoken("取消提醒", "cancel_reminder")["snooze_seconds"], 0)
        self.tool("set_thinking", enabled=True)
        self.assertTrue(self.call.stop.is_set())
        self.assertIn("error", self.tool("set_camera", enabled=True))
        self.open_camera.assert_not_called()

    def test_dnd_closes_call_without_followup(self):
        with self.assertRaises(InterruptedError):
            self.ask("开启勿扰", reply(None, ("set_dnd", dict(enabled=True))))
        self.assertTrue(self.call.stop.is_set())
        self.assertEqual(self.request.call_count, 1)

    def test_loopback_duplex_two_phrases_same_call_one_model_lookup(self):
        # Nothing opens a device. Only local /duplex sees these synthetic float frames.
        decoder = self.enterContext(patch("adapters.voice.Listener", spec=True)).return_value
        decoder.busy = False
        transcripts = iter(["查一下当前状态", "帮我存个档，下一步不要合并"])
        decoded = []
        decoder.decode_pcm.side_effect = lambda pcm: decoded.append(("result", next(transcripts)))
        decoder.poll.side_effect = lambda: decoded.pop() if decoded else None
        self.request.side_effect = [
            MODELS, reply(None, ("get_status", {})), reply("现在正在专注。"),
            reply(None, ("save_checkpoint", {"step":"下一步不要合并"})), reply("已存好。")]
        c = self.client

        def post(cmd, buf=b""):
            conn = http.client.HTTPConnection("127.0.0.1", c.port, timeout=3)
            headers = c.headers | {"X-Tab":c.tab, "X-Call":self.call.id, "X-Audio":cmd,
                                   "Content-Type":"application/octet-stream"}
            conn.request("POST", c.path + "duplex", buf, headers)
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            if cmd == "open":
                self.addCleanup(conn.close)
                self.addCleanup(response.close)
                return response
            response.read()
            conn.close()

        stream = post("open")
        def read(kind):
            line = stream.readline()
            self.assertNotIn(b"offline-secret", line)
            msg = json.loads(line)
            self.assertEqual(msg["type"], kind)
            return msg.get("value")

        for kind in ("opening", "created", "ready"):
            read(kind)
        for answer in ("现在正在专注。", "已存好。"):
            post("frame", array("f", [.1] * (agent.UNIT // 4)).tobytes())
            for _ in range(3):
                post("frame", bytes(agent.UNIT))
            read("thinking")
            self.assertEqual(read("text"), answer)
            self.assertEqual(len(base64.b64decode(read("audio"))), 9600)
            read("listen")
        self.assertEqual(self.tool("get_status")["pending"], "下一步不要合并")
        self.assertEqual(self.hui.call_count, 2)
        self.assertEqual(self.call.requests, 5)
        self.assertEqual(sum(c.args[1] is None for c in self.request.call_args_list), 1)
        self.assertIn("查一下当前状态", str(self.request.call_args.args[1]))
        post("close")
        self.assertEqual(stream.read(), b"")
        decoder.preload.assert_called_once()
        decoder.cancel.assert_called_once()


class InterruptTests(unittest.TestCase):
    def test_interrupt_cancels_inflight_and_next_turn_drops_late_audio(self):
        call = Call("test", "阅读")
        started, cancelled, resumed, finished = [threading.Event() for _ in range(4)]
        phrases = ["第一句"]
        output = []
        mic, brain = Mock(), Mock()
        mic.poll.side_effect = lambda: phrases.pop() if phrases else None

        def respond(turn, text, event, push):
            if text == "第一句":
                turn.bind(cancelled.set)
                started.set()
                cancelled.wait(2)
                push("audio", value="late")
            else:
                push("audio", value="new")

        def emit(kind, **attrs):
            if kind == "resumed":
                resumed.set()
                phrases.append("第二句")
            if kind == "audio":
                output.append(attrs["value"])
                finished.set()

        brain.respond.side_effect = respond
        with ThreadPoolExecutor(1) as pool:
            task = pool.submit(agent.converse, call, brain, mic, emit)
            try:
                self.assertTrue(started.wait(2))
                call.cut()
                self.assertTrue(cancelled.is_set())
                self.assertTrue(resumed.wait(1))
                self.assertTrue(finished.wait(1))
                self.assertEqual(output, ["new"])
            finally:
                call.stop.set()
            task.result(timeout=2)
        mic.close.assert_called_once()

    def test_actual_map_transport_abort_hook_unblocks_waiting_response(self):
        turn = Turn()
        pending, interrupted = threading.Event(), threading.Event()
        def waiting():
            pending.set()
            if interrupted.wait(2):
                raise ConnectionResetError()
            raise TimeoutError()
        with patch.object(map_api, "HTTPSConnection") as conn, ThreadPoolExecutor(1) as pool:
            conn.return_value.getresponse.side_effect = waiting
            conn.return_value.sock.shutdown.side_effect = lambda *_: interrupted.set()
            job = pool.submit(map_api.request, "offline", {"model":agent.MODEL}, stop=turn)
            self.assertTrue(pending.wait(1))
            turn.set()
            self.assertTrue(interrupted.is_set())
            with self.assertRaises(ConnectionResetError):
                job.result(timeout=1)
            conn.return_value.close.assert_called_once()
