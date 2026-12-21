"""Local PCM only. No microphone or playback device."""
import sys
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import Mock, patch

from adapters import voice


class OfflineAudioTests(TestCase):
    def test_sensevoice_tags_silence_and_model_hash_protection(self):
        model = Mock()
        model.create_stream.return_value.result.text = "<|zh|><|NEUTRAL|>取消。<|Speech|>"
        self.assertEqual(voice._decode(model, bytes(32)), "")
        model.create_stream.assert_not_called()
        self.assertEqual(voice._decode(model, b"\x00\x40"), "取消。")
        model.create_stream.return_value.accept_waveform.assert_called_once_with(16000, [.5])
        for name in voice.SENSE_FILES:
            with patch.object(voice, "SENSE_FILES", {name: "0"*64}), self.assertRaises(ValueError):
                voice._load_model()
        self.assertNotIn("sherpa_onnx", sys.modules)

    def test_preload_pcm_reuse_and_release(self):
        listener = voice.Listener()
        self.addCleanup(listener.cancel)
        self.assertIsNone(listener.process)
        for bad in (b"x", bytes(voice.MAX_BYTES+2), None):
            with self.assertRaises(ValueError):
                listener.decode_pcm(bad)
        listener.preload()
        child = listener.process
        for _ in range(2):
            listener.decode_pcm(bytes(voice.RATE*2))
            with self.assertRaises(RuntimeError):
                listener.decode_pcm(bytes(32))
            end = monotonic()+16
            while (reply := listener.poll()) is None and monotonic() < end:
                sleep(.02)
            self.assertEqual(reply, ("result", ""))
            self.assertIs(listener.process, child)
        listener.cancel()
        self.assertIsNone(listener.process)
        self.assertNotIn("sherpa_onnx", sys.modules)
