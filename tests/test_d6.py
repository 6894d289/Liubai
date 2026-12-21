"""Offline D6. The sole native inference uses generated silence in an isolated child."""
from collections import deque
from hashlib import file_digest
from multiprocessing import active_children
import os
import sys
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from adapters import voice
from app.web.voice import Voice
from coach.notebook import Notebook
from coach.session import Session


class FakeSpeaker:
    def __init__(self):
        self.lines = []
        self.events = deque()
        self.stops = 0

    def speak(self, text):
        self.lines.append(text)

    def poll(self):
        return self.events.popleft() if self.events else None

    def stop(self):
        self.stops += 1
        started = "started" in self.events
        self.events.clear()
        return started


class FakeListener:
    def __init__(self):
        self.events = deque()
        self.ready = True
        self.active = False
        self.starts = self.stops = self.cancels = 0

    def start(self):
        self.starts += 1
        self.active = True

    def stop(self):
        self.stops += 1

    def cancel(self):
        self.cancels += 1
        self.active = False
        self.events.clear()

    def poll(self):
        if self.events:
            result = self.events.popleft()
            if result[0] != "transcribing":
                self.active = False
            return result


class VoicePolicyTests(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket", side_effect=AssertionError("offline only")))
        self.s = Session(Notebook(), simulated=False)
        self.addCleanup(self.s.book.close)
        self.s.start("虚构的报告", allow_once=False)
        self.out = FakeSpeaker()
        self.mic = FakeListener()
        self.v = Voice(lambda: self.out, lambda: self.mic)
        self.inputs = SimpleNamespace(background=False, visible=lambda *_: True,
                                      pages={"tab": SimpleNamespace(screen="overview")})

    def cmd(self, op):
        return self.v.command(op, {"confirmed": True}, "tab", self.s, self.s.now)

    def tick(self, dt=0):
        self.s.advance(dt)
        self.v.update(self.s, self.inputs, self.s.now, self.fail)

    def phone(self):
        self.s.manual_phone_start()
        self.tick(10)
        self.assertIsNotNone(self.s.current_prompt)

    def test_default_off_confirmation_and_no_escalation(self):
        self.assertFalse(self.v.info()["enabled"])
        with self.assertRaises(ValueError):
            self.v.command("voice_on", {}, "tab", self.s, 0)
        with self.assertRaises(ValueError):
            self.cmd("voice_test")
        self.phone()
        self.cmd("voice_on")
        self.tick(610)
        self.assertEqual(self.out.lines, [])
        self.assertEqual(self.mic.starts, 0)
        self.assertEqual(self.s.summary()["voice_count"], 0)

    def test_start_ack_level_and_no_repeat_or_upgrade_after_silence(self):
        self.cmd("voice_on")
        self.phone()
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.assertNotIn(self.s.task, self.out.lines[0])
        self.out.events.extend(["started", "started", "finished"])
        self.tick()
        self.assertEqual(self.s.entries[-1].execution.level, 3)
        self.assertEqual(self.s.entries[-1].execution.channel, "voice")
        self.tick()
        self.tick()
        self.tick(700)
        self.assertEqual(len(self.out.lines), 1)
        self.assertEqual(self.s.summary()["voice_count"], 1)

    def test_same_category_cooldown_cannot_be_bypassed_by_toggle(self):
        self.cmd("voice_on")
        self.phone()
        self.out.events.append("started")
        self.tick()
        self.cmd("voice_off")
        self.cmd("voice_on")
        self.s.manual_phone_down()
        self.tick(579)
        self.phone()  # 589 s since the first voice
        self.assertEqual(len(self.out.lines), 1)
        self.tick(1)
        self.s.manual_phone_down()
        self.phone()  # exactly 600 s
        self.assertEqual(len(self.out.lines), 2)
        self.out.events.append("started")
        self.tick()
        self.assertEqual(self.s.summary()["voice_count"], 2)

    def test_permit_expiry_and_unlicensed_phone_are_one_category(self):
        self.cmd("voice_on")
        self.phone()
        self.out.events.extend(["started", "finished"])
        self.tick()
        self.tick()
        self.s.manual_phone_down()
        self.s.command("allow")
        self.s.manual_phone_start()
        self.tick(120)
        self.assertEqual(self.s.entries[-1].decision.reason, "permit_expired")
        self.assertEqual(len(self.out.lines), 1)
        self.s.manual_phone_down()
        self.s.command("later", seconds=10)
        self.tick(10)
        self.assertEqual(self.s.entries[-1].decision.reason, "callback_due")
        self.assertEqual(len(self.out.lines), 2)

    def test_failed_tts_no_false_count_and_no_retry(self):
        self.cmd("voice_on")
        self.phone()
        self.out.events.append("error")
        self.tick()
        self.tick(620)
        self.assertTrue(self.v.info()["error"])
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.assertEqual(len(self.out.lines), 1)
        self.assertEqual(self.s.entries[-1].execution.level, 2)

    def test_interrupt_counts_only_output_that_already_started(self):
        self.cmd("voice_on")
        self.phone()
        self.cmd("voice_off")
        self.assertEqual(self.s.summary()["voice_count"], 0)
        self.s.manual_phone_down()
        self.cmd("voice_on")
        self.phone()
        self.out.events.append("started")  # The next controller poll hasn't run yet.
        self.cmd("listen_start")
        self.cmd("listen_cancel")
        self.tick()
        self.assertEqual(self.s.summary()["voice_count"], 1)
        self.assertEqual(self.s.entries[-1].execution.level, 3)

    def test_audition_and_mic_never_overlap(self):
        self.cmd("voice_on")
        self.cmd("voice_test")
        self.out.events.append("started")
        self.tick()
        self.assertEqual(self.mic.starts, 0)
        self.cmd("listen_start")
        self.assertEqual(self.out.stops, 1)
        self.assertTrue(self.mic.active)
        with self.assertRaises(ValueError):
            self.cmd("voice_test")
        self.phone()
        self.cmd("listen_cancel")
        self.tick()
        self.assertEqual(len(self.out.lines), 1)
        self.assertEqual(self.s.summary()["voice_count"], 0)

    def test_unconfirmed_speech_stop_blocks_mic(self):
        self.cmd("voice_on")
        self.cmd("voice_test")
        with patch.object(self.out, "stop", side_effect=RuntimeError()):
            with self.assertRaises(ValueError):
                self.cmd("listen_start")
        self.assertEqual(self.mic.starts, 0)


class OfflineAudioTests(TestCase):
    def test_cold_load_overlaps_capture_but_never_delays_stream_close(self):
        stop, ready, decoding = Event(), Event(), Event()
        loading, closed = Event(), Event()
        pipe, stream, model = Mock(), Mock(), object()
        pipe.poll.side_effect = [True, True, False]
        audio = SimpleNamespace(CallbackAbort=RuntimeError, RawInputStream=Mock(return_value=stream))

        def request():
            for event in (stop, ready, decoding):
                event.clear()
            return None  # A button press, never injected PCM.

        def load(backend):
            self.assertTrue(ready.is_set())
            loading.set()
            self.assertTrue(closed.wait(2))
            return model

        def capture(_):
            self.assertTrue(loading.wait(2))
            callback = audio.RawInputStream.call_args.kwargs["callback"]
            callback(b"AB", 1, None, False)
            stop.set()
            with self.assertRaises(audio.CallbackAbort):
                callback(b"CD", 1, None, False)

        pipe.recv.side_effect = request
        stream.close.side_effect = closed.set
        with patch.dict(sys.modules, sounddevice=audio), patch.object(voice.mp, "parent_process"), \
                patch.object(stop, "wait", capture), patch.object(voice, "_load_model", side_effect=load) as warm, \
                patch.object(voice, "_decode", return_value="取消") as decode:
            voice._listen(pipe, stop, ready, decoding, "sensevoice", 60)
        warm.assert_called_once_with("sensevoice")
        self.assertEqual(stream.close.call_count, 2)
        self.assertEqual([call.args for call in decode.call_args_list], [("sensevoice", model, b"AB")] * 2)

    def test_pcm_clamp_deadline_and_portaudio_options_with_fake_stream(self):
        stop, ready = Event(), Event()
        audio = SimpleNamespace(CallbackAbort=RuntimeError)
        stream = Mock()
        def open_stream(**kw):
            self.assertEqual((kw["samplerate"], kw["channels"], kw["dtype"]), (16000, 1, "int16"))
            def start():
                with self.assertRaises(audio.CallbackAbort):
                    kw["callback"](bytes(256002), 128001, None, False)
                kw["finished_callback"]()
            stream.start.side_effect = start
            return stream
        audio.RawInputStream = Mock(side_effect=open_stream)
        with patch.dict(sys.modules, sounddevice=audio):
            self.assertEqual(voice.MAX_SECONDS, 8)
            stop.set()
            self.assertEqual(voice._record(stop, ready), b"")
            audio.RawInputStream.assert_not_called()
            stop.clear()
            pcm = voice._record(stop, ready)
            self.assertEqual(len(pcm), 256000)
            stream.close.assert_called_once()
        with self.assertRaises(ValueError):
            voice.Listener().decode_pcm(bytes(256002))

    def test_delayed_stream_and_input_overflow_preserve_all_eight_seconds(self):
        class Flags:
            input_overflow = True
            def __bool__(self):
                return self.input_overflow

        clock, ready, stop = [0.], Event(), Event()
        stream = Mock()
        stream.start.side_effect = lambda: clock.__setitem__(0, 3.)
        audio = SimpleNamespace(CallbackAbort=RuntimeError, RawInputStream=Mock(return_value=stream))

        def during_capture(_):
            self.assertTrue(ready.is_set())
            callback = audio.RawInputStream.call_args.kwargs["callback"]
            callback(b"AB", 1, None, Flags())
            clock[0] = 10.99
            callback(b"CD", 1, None, False)
            clock[0] = 11.
            with self.assertRaises(audio.CallbackAbort):
                callback(b"EF", 1, None, False)

        with patch.dict(sys.modules, sounddevice=audio), patch.object(stop, "wait", during_capture), \
                patch.object(voice, "monotonic", lambda: clock[0]):
            self.assertEqual(voice._record(stop, ready), b"ABCD")
        stream.close.assert_called_once()

    def test_sensevoice_tags_silence_and_model_hash_protection(self):
        model = Mock()
        model.create_stream.return_value.result.text = "<|zh|><|NEUTRAL|>取消。<|Speech|>"
        self.assertEqual(voice._decode("sensevoice", model, bytes(32)), "")
        model.create_stream.assert_not_called()
        self.assertEqual(voice._decode("sensevoice", model, b"\x00\x40"), "取消。")
        model.create_stream.return_value.accept_waveform.assert_called_once_with(16000, [.5])
        for name in voice.SENSE_FILES:
            with patch.object(voice, "SENSE_FILES", {name: "0"*64}), self.assertRaises(ValueError):
                voice._load_model("sensevoice")
        self.assertNotIn("sherpa_onnx", sys.modules)

    @patch.dict(os.environ, LIUBAI_ASR="vosk")
    @patch.object(voice, "IDLE_SECONDS", .5)
    def test_silent_pcm_loads_vosk_only_in_child_then_releases_it(self):
        self.assertNotIn("vosk", sys.modules)
        directory = voice.check_model()
        # The hash protects the archive, also check files in the extracted tree.
        with ZipFile(str(directory)+".zip") as archive:
            for name in archive.namelist():
                if not name.endswith("/"):
                    with (directory.parent/name).open("rb") as local, archive.open(name) as original:
                        self.assertEqual(file_digest(local, "sha256").digest(),
                                         file_digest(original, "sha256").digest(), name)
        with patch.object(voice, "MODEL_SHA256", "0"*64):
            with self.assertRaises(ValueError):
                voice.check_model()
        listener = voice.Listener()
        self.addCleanup(listener.cancel)
        self.assertIsNone(listener.process)
        if os.name == "nt":
            from tools.camera_baseline import process_mib
            before = process_mib()["private_ws_mib"]
        listener.decode_pcm(bytes(16000*2))
        pid = listener.process.pid
        limit = monotonic()+20
        while monotonic() < limit:
            event = listener.poll()
            if event and event[0] != "transcribing":
                break
            sleep(.02)
        self.assertEqual(event, ("result", ""))
        listener.process.join(3)
        self.assertEqual(listener.process.exitcode, 0)
        listener.cancel()
        self.assertIsNone(listener.process)
        self.assertNotIn(pid, [p.pid for p in active_children()])
        self.assertNotIn("vosk", sys.modules)
        if os.name == "nt":
            after = process_mib()["private_ws_mib"]
            self.assertEqual(len(listener.memory_mib), 3)
            print(f"D6 private WS MiB child (before/model/decode) {listener.memory_mib}, "
                  f"child exited, parent {before} -> {after}")
