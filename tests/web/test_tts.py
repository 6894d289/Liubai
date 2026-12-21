"""Synthetic WAV and fake HTTPS / PowerShell only. No audio devices or credentials."""
from array import array
from contextlib import nullcontext
from base64 import b64decode, b64encode
from io import BytesIO
import json
from pathlib import Path
import socket
import tempfile
from threading import Event
import unittest
from unittest.mock import MagicMock, Mock, patch
import wave

from app.web import tts


class Stop(Event):
    def bind(self, fn):
        self.cancel = fn

    def set(self):
        super().set()
        if self.cancel:
            self.cancel()


def wav_block(rate=24000):
    blob = BytesIO()
    with wave.open(blob, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(array("h", [0, 16384, -16384, -32768]).tobytes())
    return b64encode(blob.getvalue()).decode()


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.stop = Stop()
        self.stop.bind(None)
        self.reserve = Mock(return_value=nullcontext())
        self.http = self.enterContext(patch.object(tts, "HTTPSConnection"))
        self.conn = self.http.return_value
        self.child = self.enterContext(patch.object(tts.subprocess, "Popen"))
        self.proc = self.child.return_value.__enter__.return_value
        self.proc.poll.return_value = self.proc.returncode = 0
        self.proc.communicate.return_value = (array("h", [16384] * 4800).tobytes(), None)

    def synth(self, model="VoxCPM-test", persona="calm"):
        return tts.stream("继续吗？", persona, key="test", model=model, stop=self.stop, reserve=self.reserve)

    def respond(self, *deltas):
        response = MagicMock(status=200)
        self.conn.getresponse.return_value.__enter__.return_value = response
        response.getheader.return_value = "text/event-stream"
        response.readline.side_effect = [*deltas, b"data: [DONE]\n"]
        return response

    def test_discover_only_explicit_free_models_and_never_reserve_for_local(self):
        rows = {"data": [{"id": "VoxCPM-paid", "capabilities": {"limited_free": False}},
                         {"id": "VoxCPM-unknown", "capabilities": {"limited_free": "true"}},
                         {"id": "MiniCPM-V", "capabilities": {"limited_free": True}}]}
        self.assertIsNone(tts.discover(rows))
        rows["data"].append({"id": "VoxCPM2", "capabilities": {"limited_free": True, "speech_synthesis": True}})
        self.assertEqual(tts.discover(rows), "VoxCPM2")
        chunks = list(self.synth(None))
        self.assertEqual([len(c) for c in chunks], [9600, 9600])
        self.assertEqual(array("f", chunks[0])[0], .5)
        self.assertEqual(b64decode(self.proc.communicate.call_args.args[0]).decode(), "继续吗？")
        self.assertNotIn("继续吗？", str(self.child.call_args))
        self.assertNotIn("SetOutputToDefaultAudioDevice", tts._HUIHUI)
        self.assertIn("SetOutputToAudioStream", tts._HUIHUI)
        self.http.assert_not_called()
        self.reserve.assert_not_called()

    def test_voxcpm2_preferred_regardless_of_listing_order_and_only_if_free(self):
        other = dict(id="VoxCPM", capabilities=dict(limited_free=True))
        chosen = dict(id="VoxCPM2", capabilities=dict(limited_free=True))
        for rows in ([other, chosen], [chosen, other]):
            self.assertEqual(tts.discover(dict(data=rows)), "VoxCPM2")
        chosen["capabilities"]["limited_free"] = False
        self.assertEqual(tts.discover(dict(data=[chosen, other])), "VoxCPM")

    def test_reference_and_transcript_shared_across_personas_without_style_prefix(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "liubai.wav"
        self.assertIsNone(tts.load_reference(path))
        path.write_bytes(b64decode(wav_block(48000)))
        path.with_suffix(".txt").write_text("  早上好。\n", encoding="utf-8-sig")
        reference = tts.load_reference(path)
        for persona in ("calm", "lively"):
            self.respond(b'data: {"type":"speech.audio.delta","delta":"' + wav_block().encode() + b'"}\n')
            result = list(tts.stream("继续吗？", persona, key="test", model="VoxCPM2", stop=self.stop,
                                     reserve=self.reserve, reference=reference))
            self.assertEqual(len(result), 1)
            payload = json.loads(self.conn.request.call_args.args[2])
            self.assertEqual(payload, dict(model="VoxCPM2", stream=True, response_format="wav",
                             voice="default", input="继续吗？", ref_text="早上好。",
                             ref_audio="data:audio/wav;base64," + wav_block(48000)))
        self.child.assert_not_called()

    def test_invalid_reference_rejected_before_upload(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "liubai.wav"
        path.with_suffix(".txt").write_text("测试", encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            tts.load_reference(path)
        for raw in (b"bad", b64decode(wav_block())[:-1], bytes((5 << 20) + 1)):
            path.write_bytes(raw)
            with self.assertRaises(ValueError):
                tts.load_reference(path)
        path.write_bytes(b64decode(wav_block()))
        path.with_suffix(".txt").write_text(" ", encoding="utf-8")
        with self.assertRaises(ValueError):
            tts.load_reference(path)
        self.http.assert_not_called()

    def test_http_400_reports_reason_before_local_playback(self):
        self.respond().status = 400
        heard = []
        self.assertTrue(list(tts.stream("你好", "calm", key="test", model="VoxCPM2", stop=self.stop,
                                        reserve=self.reserve, on_fallback=heard.append)))
        self.assertEqual(heard, ["HTTP 400"])
        self.conn.request.assert_called_once()
        self.child.assert_called_once()

    def test_streaming_style_two_wav_chunks_before_done(self):
        response = self.respond(
            b"event: speech.audio.delta\n",
            b'data: {"delta":"' + wav_block().encode() + b'"}\n', b"\n",
            b'data: {"type":"speech.audio.delta","audio":"' + wav_block(48000).encode() + b'"}\n')
        audio = self.synth(persona="lively")
        self.assertEqual(list(array("f", next(audio))), [0, .5, -.5, -1])
        self.assertEqual(response.readline.call_count, 2)
        self.assertEqual(len(next(audio)), 2 * 4)
        self.assertEqual(list(audio), [])
        self.reserve.assert_called_once_with()
        route, endpoint, payload, _ = self.conn.request.call_args.args
        self.assertEqual((route, endpoint), ("POST", "/v1/audio/speech"))
        self.assertEqual(json.loads(payload)["input"], "(轻快、温暖)继续吗？")
        self.assertEqual(json.loads(payload)["stream"], True)
        self.assertEqual(json.loads(payload)["voice"], "default")
        self.child.assert_not_called()
        self.assertIsNone(self.stop.cancel)

    def test_streaming_riff_header_followed_by_raw_pcm_deltas(self):
        # Exact MAP VoxCPM2 format: 44-byte RIFF/0xFFFFFFFF 48 kHz header delta, then raw int16 PCM deltas.
        header = b"RIFF\xff\xff\xff\xffWAVEfmt " + (16).to_bytes(4, "little") + (
            (1).to_bytes(2, "little") + (1).to_bytes(2, "little") + (48000).to_bytes(4, "little")
            + (96000).to_bytes(4, "little") + (2).to_bytes(2, "little") + (16).to_bytes(2, "little")
        ) + b"data\xff\xff\xff\xff"
        pcm1 = array("h", [0, 16384, 16384, 0, -16384, -16384]).tobytes()
        pcm2 = array("h", [8192, 8192, -8192, -8192]).tobytes()
        self.respond(
            b"event: speech.audio.delta\n",
            b'data: {"type":"speech.audio.delta","audio":"' + b64encode(header) + b'"}\n', b"\n",
            b'data: {"type":"speech.audio.delta","audio":"' + b64encode(pcm1) + b'"}\n',
            b'data: {"type":"speech.audio.delta","audio":"' + b64encode(pcm2) + b'"}\n',
            b'data: {"type":"speech.audio.done"}\n')
        chunks = list(self.synth(model="VoxCPM2"))
        self.assertEqual(len(chunks), 2)
        self.assertTrue(all(len(c) > 0 and len(c) % 4 == 0 for c in chunks))
        self.child.assert_not_called()

    def test_quota_network_and_invalid_audio_use_local_fallback(self):
        self.reserve.side_effect = [ValueError(), nullcontext(), nullcontext()]
        self.assertTrue(list(self.synth()))
        self.http.assert_not_called()
        self.conn.connect.side_effect = [TimeoutError(), None]
        self.assertTrue(list(self.synth()))
        self.respond(b'data: {"type":"speech.audio.delta","delta":"AAAA"}\n')
        self.assertTrue(list(self.synth()))
        self.assertEqual(self.child.call_count, 3)
        self.assertEqual(json.loads(self.conn.request.call_args.args[2])["input"], "(克制、温和、语速平缓)继续吗？")

    def test_remote_429_keeps_the_retry_after_header(self):
        response = self.respond()
        response.status = 429
        response.getheader.return_value = "17"
        with patch("adapters.map_api.time.time", return_value=100):
            with self.assertRaises(tts.RateLimited) as error:
                list(tts._voxcpm("offline", "VoxCPM", "你好", self.stop))
        self.assertEqual(error.exception.until, 117)
        response.getheader.assert_called_once_with("Retry-After", "")
        self.conn.request.assert_called_once()

    def test_no_echo_on_interruption_or_partial_cloud_failure(self):
        self.respond(b'data: {"type":"speech.audio.delta","delta":"' + wav_block().encode() + b'"}\n',
                     ConnectionResetError())
        self.assertEqual(len(list(self.synth())), 1)
        self.respond(b'data: {"type":"speech.audio.delta","delta":"' + wav_block().encode() + b'"}\n')
        audio = self.synth()
        self.assertTrue(next(audio))
        self.stop.set()
        self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        self.assertEqual(list(audio), [])
        self.assertIsNone(self.stop.cancel)
        self.child.assert_not_called()

    def test_stop_aborts_pending_huihui_and_emits_no_old_audio(self):
        def cancel(*args, **kwargs):
            self.stop.set()
            return b"\x00\x00", None

        self.proc.communicate.side_effect = cancel
        self.assertEqual(list(self.synth(None)), [])
        self.proc.kill.assert_called_once()
        self.assertIsNone(self.stop.cancel)
        self.assertEqual(list(self.synth()), [])
        self.http.assert_not_called()

    def test_stop_while_waiting_for_first_cloud_audio_never_starts_huihui(self):
        def cancel():
            self.stop.set()
            raise ConnectionResetError()

        self.conn.getresponse.side_effect = cancel
        self.assertEqual(list(self.synth()), [])
        self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        self.conn.close.assert_called_once()
        self.assertIsNone(self.stop.cancel)
        self.child.assert_not_called()
