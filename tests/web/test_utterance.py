"""Synthetic PCM and fake decoder only. No device access."""
from array import array
from threading import Event
import unittest
from unittest.mock import Mock

from app.web.agent import UNIT, Transcriber


QUIET = bytes(32000)  # 500 ms at 16 kHz, float32 mono
LOUD = (array("f", [.15, -.15]) * 4000).tobytes()


def feed(asr, pcm=LOUD + QUIET):
    """Split synthetic mono Float32 into the same 200 ms packets as the worklet."""
    for i in range(0, len(pcm), UNIT):
        asr.feed(pcm[i:i+UNIT])


class TranscriberTests(unittest.TestCase):
    def setUp(self):
        self.decoder = Mock(busy=False)
        self.asr = Transcriber(self.decoder)
        self.addCleanup(self.asr.close)

    def test_preserve_phrase_crossing_unit_boundary(self):
        feed(self.asr, QUIET + LOUD)
        self.decoder.decode_pcm.assert_not_called()
        feed(self.asr)
        self.decoder.decode_pcm.assert_called_once()
        clip, = self.decoder.decode_pcm.call_args.args
        samples = memoryview(clip).cast("h")
        self.assertEqual(len(samples), (8 + 50 + 23) * 320)  # pre-roll, voice, silence
        self.assertEqual(sum(bool(x) for x in samples), 16000)
        self.assertEqual((samples[0], samples[-1]), (0, 0))
        self.decoder.start.assert_not_called()
        self.decoder.poll.side_effect = [("transcribing", ""), ("result", "再等5分钟。")]
        self.assertIsNone(self.asr.poll())
        self.assertEqual(self.asr.poll(), "再等5分钟。")

    def test_exact_silence_boundary_across_packets(self):
        self.assertEqual(UNIT, 12800)
        frame = 320 * 4
        feed(self.asr, LOUD[:8*frame] + QUIET[:22*frame])  # 440 ms pause
        self.decoder.decode_pcm.assert_not_called()
        feed(self.asr, bytes(UNIT))
        self.decoder.decode_pcm.assert_called_once()
        clip, = self.decoder.decode_pcm.call_args.args
        self.assertEqual(len(clip), (8 + 23) * 320 * 2)  # 460 ms endpoint, PCM16

    def test_half_second_comma_rejoins_audio_before_tool_decision(self):
        # Test both packet alignments: resumed speech inside the same 200 ms
        # packet as the endpoint, and in the next packet while ASR is pending.
        for first in (37, 60):
            with self.subTest(frames=first):
                decoder = Mock(busy=False)
                asr = Transcriber(decoder)
                self.addCleanup(asr.close)
                sound = LOUD[:320*4]
                pcm = sound*first + bytes(25*320*4) + sound*45 + bytes(40*320*4)
                pcm += bytes(-len(pcm) % UNIT)
                emitted = []
                for i in range(0, len(pcm), UNIT):
                    asr.feed(pcm[i:i+UNIT])
                    if not asr.settled or not decoder.decode_pcm.called:
                        continue
                    clip, = decoder.decode_pcm.call_args.args
                    samples = sum(bool(x) for x in memoryview(clip).cast("h"))
                    decoder.poll.return_value = ("result", str(samples))
                    if result := asr.poll():
                        emitted.append(result)
                        decoder.decode_pcm.reset_mock()
                self.assertEqual(emitted, [str((first+45)*320)])

    def assert_transcripts(self, *phrases):
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.decoder.decode_pcm.reset_mock()
                feed(self.asr)
                self.decoder.decode_pcm.assert_called_once()
                self.decoder.poll.return_value = ("result", phrase)
                self.assertEqual(self.asr.poll(), phrase.strip() or None)
        self.decoder.start.assert_not_called()

    def test_natural_dialogue_and_corrections_reach_the_agent_verbatim(self):
        self.assert_transcripts(
            "你好呀，今天想聊点什么？", "帮我打开摄像头看看我现在在干嘛", "我专注多久了？",
            "我在思考", "取消", "再等五分钟", "别取消提醒", "记一下明天开会",
            "以后写报告时先问我要不要存进度", "请你帮我取消之前那个", "再等五分钟，不，十分钟",
            "还在查", "我还在查", "我不在查", "我还在查，不用了", "", "   ")

    def test_save_content_and_refusals_are_never_filtered_by_asr(self):
        self.assert_transcripts(
            "帮我存个档：刚看完第三章推导", "记一下我现在做到接口联调", "存个进度，下一步测去掉归一化",
            "帮我存个档，下一步测一下不要归一化", "存档：结果不对，取消旧方案，改用 A/B 测试。",
            "不用存档", "别记了", "不要记下来", "存个档，嗯", "保存进度", "下一步核对单位",
            "已存档：刚看完第三章推导", "要不要语音存个档？")

    def test_invalid_packets_and_nonfinite_samples_cancel_without_decoding(self):
        for pcm in (bytes(64000), bytes(UNIT-4), array("f", [float("nan")]).tobytes() + bytes(UNIT-4)):
            with self.subTest(length=len(pcm)):
                decoder = Mock(busy=False)
                asr = Transcriber(decoder)
                asr.feed(pcm)
                feed(asr)
                self.assertIsNone(asr.poll())
                decoder.decode_pcm.assert_not_called()
                decoder.cancel.assert_called_once()

    def test_no_silence_or_clipped_tail_and_decoder_failure_is_local(self):
        feed(self.asr, QUIET * 2)
        for _ in range(8):
            feed(self.asr, LOUD * 2)
        feed(self.asr, QUIET * 2)
        self.decoder.decode_pcm.assert_not_called()
        self.decoder.decode_pcm.side_effect = FileNotFoundError()
        feed(self.asr)
        feed(self.asr)
        self.assertIsNone(self.asr.poll())
        self.decoder.cancel.assert_called_once()

    def test_new_speech_invalidates_slow_transcript_and_close_drops_results(self):
        feed(self.asr)
        self.decoder.busy = True
        feed(self.asr)
        self.decoder.decode_pcm.assert_called_once()
        self.decoder.busy = False
        self.decoder.poll.return_value = ("result", "取消")
        self.assertIsNone(self.asr.poll())
        self.assertEqual(self.decoder.decode_pcm.call_count, 2)
        self.asr.close()
        self.assertIsNone(self.asr.poll())

    def test_blocked_pipe_keeps_relay_free_and_only_newest_transcript_survives(self):
        entered, release = Event(), Event()
        decoder = Mock(busy=False)
        asr = Transcriber(decoder, background=True)
        self.addCleanup(asr.close)
        self.addCleanup(release.set)

        def slow_send(pcm):
            entered.set()
            self.assertTrue(release.wait(2))

        decoder.decode_pcm.side_effect = slow_send
        decoder.poll.side_effect = [("result", "取消"), ("result", "我在思考")]
        feed(asr)
        self.assertTrue(entered.wait(1))
        feed(asr)
        feed(asr)
        self.assertIsNone(asr.poll())
        decoder.poll.assert_not_called()
        decoder.decode_pcm.assert_called_once()
        release.set()
        asr.submitting.result(timeout=1)
        self.assertIsNone(asr.poll())
        asr.submitting.result(timeout=1)
        self.assertEqual(asr.poll(), "我在思考")
        self.assertEqual(decoder.decode_pcm.call_count, 2)

    def test_background_submit_error_disables_only_local_asr(self):
        decoder = Mock(busy=False)
        decoder.decode_pcm.side_effect = OSError()
        asr = Transcriber(decoder, background=True)
        self.addCleanup(asr.close)
        feed(asr)
        self.assertIsInstance(asr.submitting.exception(timeout=1), OSError)
        self.assertIsNone(asr.poll())
        feed(asr)
        asr.close()
        decoder.cancel.assert_called_once()
        decoder.poll.assert_not_called()
