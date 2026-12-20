"""python -m tests.d6_smoke — synthetic Huihui -> SenseVoice -> local Tasks.say.
Windows only. No output device, microphone, network, browser or real profile.
"""
from base64 import b64encode, b64decode
from io import BytesIO
from multiprocessing import active_children
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import wave

from adapters.voice import Listener, RATE, DEFAULT_ASR
from app.web.bridge import Bridge
from app.web.controller import Controller
from tools.camera_baseline import process_mib

# Test the negative while an actual callback exists. Cancel comes last and releases ASR.
CASES = (("再等五分钟", True, 300, 300), ("别取消提醒", False, 300, 300),
         ("我在思考", True, None, 300), ("取消", True, None, None))
SYNTH = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $s.SelectVoice('Microsoft Huihui Desktop')
    foreach ($line in '再等五分钟','别取消提醒','我在思考','取消') {
        $b = [IO.MemoryStream]::new()
        $s.SetOutputToWaveStream($b)
        $s.Speak($line)
        $s.SetOutputToNull()
        [Console]::Out.WriteLine([Convert]::ToBase64String($b.ToArray()))
        $b.Dispose()
    }
} finally { $s.Dispose() }
"""


def synthesize():
    import audioop  # Python 3.12 stdlib resampling of the native Huihui WAV.
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    data = subprocess.check_output([str(ps), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                                    b64encode(SYNTH.encode("utf-16-le")).decode("ascii")],
                                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=20)
    for line in data.splitlines():
        with wave.open(BytesIO(b64decode(line))) as wav:
            assert (wav.getnchannels(), wav.getsampwidth()) == (1, 2)
            pcm = wav.readframes(wav.getnframes())
            yield audioop.ratecv(pcm, 2, 1, wav.getframerate(), RATE, None)[0]


def smoke():
    assert os.environ.get("LIUBAI_ASR", DEFAULT_ASR) == "sensevoice"
    modules = {"sherpa_onnx", "vosk", "sounddevice"}
    assert not modules.intersection(sys.modules)
    clips = list(synthesize())
    assert len(clips) == len(CASES) and all(clips)
    listener = Listener()
    assert listener.process is None
    with TemporaryDirectory() as tmp:
        c = Controller(Bridge(), tmp, clock=lambda: 0.)
        c.start("合成语音离线校验", "报告", False)
        c.voice.worker = listener
        pid = None
        correct = []
        before = process_mib()["private_ws_mib"]
        try:
            for (phrase, ok, due, quiet), pcm in zip(CASES, clips):
                c.voice.listener = listener
                start = monotonic()
                listener.decode_pcm(pcm)
                proc = listener.process
                cold = pid is None
                pid = pid or proc.pid
                assert proc.pid == pid
                peak = 0
                while c.voice.listener:
                    row = process_mib(proc.sentinel)
                    peak = max(peak, row["private_ws_mib"])
                    assert peak <= 550, (phrase, peak)
                    c.voice._receive(c.say)
                    if c.voice.listener:
                        assert monotonic() - start < 20
                        sleep(.001)
                elapsed = monotonic() - start
                peak = max((peak, *listener.memory_mib))
                result = c.voice.result
                raw = result["text"]
                assert raw, result["message"]
                actual = result["ok"], c.session.due, c.session.quiet_until
                print(f"{pid} {phrase} -> {raw!r} {actual} {elapsed:.3f}s "
                      f"private_WS={listener.memory_mib} peak={peak:.2f} MiB "
                      f"process_peak_WS={row['peak_ws_mib']:.2f} MiB", flush=True)
                assert peak <= 550 and (cold or elapsed <= 2), (phrase, peak, elapsed)
                correct.append(raw.strip("。！!，, .").replace(" ", "").replace("5", "五") == phrase
                               and actual == (ok, due, quiet))
                c.voice.result = None
        finally:
            c.close_session()
            c.live.book.close()
        assert listener.process is None and pid not in {p.pid for p in active_children()}
        assert not modules.intersection(sys.modules)
        print(f"child exited, parent imports clean, private_WS={before} -> "
              f"{process_mib()['private_ws_mib']} MiB, synthetic matches={correct}")
        assert all(correct)


if __name__ == "__main__":
    smoke()
