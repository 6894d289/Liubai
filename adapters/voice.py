"""Offline Windows speech. A short-lived ASR worker never keeps the mic open."""
from __future__ import annotations

from base64 import b64encode
from hashlib import file_digest
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
import subprocess
from threading import Event, Thread
from time import monotonic

RATE = 16000
MAX_SECONDS = 8
MAX_BYTES = RATE * 2 * MAX_SECONDS
IDLE_SECONDS = 60
DEFAULT_ASR = "sensevoice"
MODEL_DIR = Path(__file__).resolve().parents[1] / "work/deps/vosk-model-small-cn-0.22"
MODEL_SHA256 = "3af8b0e7e0f835ae9d414ce5df580237a3cfb08d586c9fbbb0f7ff29ad5b14ba"
SENSE_DIR = MODEL_DIR.parent / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSE_FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}

# Only this fixed script is passed on the command line. SpeakProgress confirms
# that output actually began, even when the owner interrupts before completion.
_TTS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $voice.SelectVoice('Microsoft Huihui Desktop')
    if ($voice.Voice.Culture.Name -ne 'zh-CN') { exit 1 }
    $voice.SetOutputToDefaultAudioDevice()
    $null = Register-ObjectEvent $voice SpeakProgress -SourceIdentifier first
    $null = Register-ObjectEvent $voice SpeakCompleted -SourceIdentifier done
    $null = $voice.SpeakAsync($text)
    if (-not (Wait-Event -SourceIdentifier first -Timeout 5)) { exit 1 }
    [Console]::Out.WriteLine('started')
    [Console]::Out.Flush()
    $done = Wait-Event -SourceIdentifier done -Timeout 10
    if (!$done -or $done.SourceEventArgs.Cancelled -or $done.SourceEventArgs.Error) { exit 1 }
} finally {
    # Detach before disposal so late progress callbacks cannot delay host exit.
    foreach ($id in 'first','done') {
        Unregister-Event -SourceIdentifier $id -ErrorAction SilentlyContinue
        Remove-Event -SourceIdentifier $id -ErrorAction SilentlyContinue
    }
    $voice.Dispose()
}
"""


def _acknowledge(pipe, started):
    with pipe:
        if pipe.readline().strip() == b"started":
            started.set()


class Speaker:
    """One short utterance per process. No synthesizer remains between phrases."""
    def __init__(self):
        self.process = None

    def speak(self, text):
        if self.process or not text.strip() or len(text) > 80:
            raise RuntimeError("请稍后再试短句播报。")
        exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        self.process = subprocess.Popen(
            [str(exe), "-NoProfile", "-NonInteractive", "-EncodedCommand",
             b64encode(_TTS.encode("utf-16-le")).decode("ascii")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.started = Event()
        self.reported = False
        self.deadline = monotonic() + 16
        self.reader = Thread(target=_acknowledge, args=(self.process.stdout, self.started), daemon=True)
        self.reader.start()
        try:
            with self.process.stdin as pipe:
                pipe.write(b64encode(text.encode("utf-8")) + b"\n")
        except OSError:
            self.stop()
            raise

    def _take_start(self):
        if not self.reported and self.started.is_set():
            self.reported = True
            return True
        return False

    def poll(self):
        if not self.process:
            return None
        if self._take_start():
            return "started"
        code = self.process.poll()
        if code is not None and not self.reader.is_alive():
            if self._take_start():  # The acknowledgment may have raced process exit.
                return "started"
            self.process = self.reader = None
            return "finished" if code == 0 and self.reported else "error"
        if monotonic() >= self.deadline:
            self.stop()
            return "error"
        return None

    def stop(self):
        """Immediately cut off output. Report any start not yet consumed by poll."""
        if not self.process:
            return False
        try:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=.2)
        except (OSError, subprocess.TimeoutExpired):
            if self.process.poll() is None:
                raise RuntimeError("播报仍在停止，请稍后再试。") from None
        self.reader.join(.1)
        self.process = self.reader = None
        return self._take_start()


def check_model():
    """Check the user's local archive. Never invoke Vosk's model downloader."""
    with Path(str(MODEL_DIR) + ".zip").open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("中文语音模型校验失败。")
    if not (MODEL_DIR / "am/final.mdl").is_file():
        raise FileNotFoundError("请先解压中文语音模型。")
    return MODEL_DIR


def _load_model(backend):
    if backend == "vosk":
        directory = check_model()
        import vosk
        vosk.SetLogLevel(-1)
        return vosk.Model(str(directory))

    for filename, digest in SENSE_FILES.items():
        with (SENSE_DIR / filename).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("SenseVoice 模型或词表校验失败。")
    import sherpa_onnx
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(SENSE_DIR / "model.int8.onnx"), tokens=str(SENSE_DIR / "tokens.txt"),
        language="zh", use_itn=True, num_threads=2, provider="cpu", sample_rate=RATE)


def _decode(backend, model, pcm):
    # Only the model is shared across clicks. Each utterance has its own state.
    if backend == "vosk":
        import vosk
        recognizer = vosk.KaldiRecognizer(model, RATE)
        parts = []
        for offset in range(0, len(pcm), 8000):
            if recognizer.AcceptWaveform(pcm[offset:offset+8000]):
                parts.append(json.loads(recognizer.Result())["text"])
        parts.append(json.loads(recognizer.FinalResult())["text"])
        return " ".join(part for part in parts if part)

    if not any(pcm):  # SenseVoice can invent a word for an all-zero device buffer.
        return ""
    stream = model.create_stream()
    stream.accept_waveform(RATE, [n / 32768.0 for n in memoryview(pcm).cast("h")])
    model.decode_stream(stream)
    return re.sub(r"<\|.*?\|>", "", stream.result.text).strip()


def _record(stop, ready, on_ready=None):
    import sounddevice as sd

    parent = mp.parent_process()
    pcm = bytearray()
    interrupted = False
    deadline = None

    def receive(data, frames, timing, status):
        nonlocal interrupted
        if status and status.input_overflow:
            status.input_overflow = False  # A dropped block need not discard the utterance.
        if status:
            interrupted = True
        if interrupted or stop.is_set() or (deadline is not None and monotonic() >= deadline):
            raise sd.CallbackAbort
        pcm.extend(data[:MAX_BYTES - len(pcm)])
        if len(pcm) >= MAX_BYTES:
            raise sd.CallbackAbort

    def stopped():
        return stop.is_set() or (parent and not parent.is_alive())

    if stopped():
        return b""
    stream = sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16",
                               callback=receive, finished_callback=stop.set)
    try:
        if not stopped():
            stream.start()
            ready.set()
            deadline = monotonic() + MAX_SECONDS
            if on_ready and not stopped():
                on_ready()
            while not stopped() and (seconds := deadline - monotonic()) > 0:
                stop.wait(min(.05, seconds))
            stream.abort()
    finally:
        stream.close()
    if interrupted:
        raise OSError("录音中断")
    return bytes(pcm)


def _listen(pipe, stop, ready, decoding, backend, idle_seconds, warm=False):
    model = loading = None

    def preload():
        # Overlap cold model verification/loading with the first recording.
        # Never wait for it until the input stream has actually closed.
        nonlocal loading
        from concurrent.futures import ThreadPoolExecutor
        pool = ThreadPoolExecutor(max_workers=1)
        loading = pool.submit(_load_model, backend)
        pool.shutdown(wait=False)

    try:
        if warm:
            preload()  # An authorized browser call supplies PCM, never a capture request.
        while pipe.poll(idle_seconds):
            pcm = pipe.recv()
            samples = []
            problem = "麦克风不可用或被占用，请检查权限，或改用文字和按钮。"
            try:
                if pcm is None:
                    pcm = _record(stop, ready, preload if model is None else None)
                    if not mp.parent_process().is_alive():
                        return
                elif os.name == "nt":  # Only injected PCM requests collect diagnostics.
                    from tools.camera_baseline import process_mib
                    samples.append(process_mib()["private_ws_mib"])
                decoding.set()
                problem = "本地语音识别失败，请检查语音依赖和模型，或改用文字和按钮。"
                if model is None and (loading or pcm):
                    model = loading.result() if loading else _load_model(backend)
                    loading = None
                if samples:
                    samples.append(process_mib()["private_ws_mib"])
                text = _decode(backend, model, pcm) if pcm else ""
                del pcm
                if samples:
                    samples.append(process_mib()["private_ws_mib"])
            except Exception:
                pipe.send(("error", problem, (), 0))
                return
            pipe.send(("result", text, tuple(samples), monotonic() + idle_seconds))
            del text
    except (EOFError, OSError):
        pass  # The owner closed the pipe.
    finally:
        pipe.close()


class Listener:
    """One capture at a time. Only an explicit new request can reopen the mic."""
    def __init__(self):
        self.process = None
        self.memory_mib = ()
        self.busy = False

    @property
    def ready(self):
        return bool(self.busy and self.opened.is_set() and not self.decoding.is_set())

    def start(self):
        self._start(None)

    def decode_pcm(self, pcm):
        """Decode supplied PCM through the same worker without touching PortAudio."""
        if not isinstance(pcm, bytes) or len(pcm) % 2 or len(pcm) > MAX_BYTES:
            raise ValueError("需要不超过 8 秒的 16 kHz 单声道 16 位 PCM。")
        self._start(pcm)

    def preload(self):
        """Overlap model loading with the first phrase of an authorized browser call."""
        if self.process is None:
            self._spawn(warm=True)
            self.idle_until = monotonic() + IDLE_SECONDS

    def _spawn(self, *, warm=False):
        backend = os.environ.get("LIUBAI_ASR", DEFAULT_ASR)
        if backend not in ("sensevoice", "vosk"):
            raise ValueError("请检查 LIUBAI_ASR。")
        ctx = mp.get_context("spawn")
        self.halt, self.opened, self.decoding = ctx.Event(), ctx.Event(), ctx.Event()
        self.out, child = ctx.Pipe()
        worker = ctx.Process(target=_listen, daemon=True,
                             args=(child, self.halt, self.opened, self.decoding, backend, IDLE_SECONDS, warm))
        try:
            worker.start()
            self.process = worker
        except Exception:
            self.out.close()
            raise
        finally:
            child.close()

    def _start(self, pcm):
        if self.busy:
            raise RuntimeError("当前语音尚未处理完。")
        if self.process and (not self.process.is_alive() or monotonic() + .1 >= self.idle_until):
            self.cancel()
        if not self.process:
            self._spawn()
        else:
            self.halt.clear()
            self.opened.clear()
            self.decoding.clear()
        self.memory_mib = ()
        self.notified = False
        self.busy = True
        self.opening = pcm is None
        self.timeout = monotonic() + (5 if self.opening else 15)
        try:
            self.out.send(pcm)
        except OSError:
            self.cancel()
            raise

    def stop(self):
        if self.busy:
            self.halt.set()
            if not self.decoding.is_set():
                self.opening = False
                self.timeout = monotonic() + .5

    def poll(self):
        if not self.busy:
            return None
        if not self.notified and self.decoding.is_set():
            self.notified = True
            self.timeout = monotonic() + 15
            return "transcribing", ""
        if self.opening and self.ready:
            self.opening = False
            self.timeout = monotonic() + MAX_SECONDS + .5  # Driver watchdog, not the PCM clock.
        try:
            if self.out.poll():
                state, value, self.memory_mib, self.idle_until = self.out.recv()
                self.busy = False
                if state == "error":
                    self.cancel()
                return state, value
            if self.process.is_alive():
                if monotonic() < self.timeout:
                    return None
                self.cancel()
                return "error", "语音处理超时，请改用文字或按钮。"
        except (EOFError, OSError):
            pass
        self.cancel()
        return "error", "语音进程已退出，请改用文字或按钮。"

    def cancel(self):
        if self.process:
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(1)
            self.process.close()
            self.out.close()
            self.process = self.halt = self.opened = self.decoding = self.out = None
        self.busy = False
