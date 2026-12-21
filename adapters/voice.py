"""SenseVoice worker for the browser's 16 kHz mono PCM. No device access."""
from hashlib import file_digest
import multiprocessing as mp
from pathlib import Path
import re
from time import monotonic

RATE = 16000
MAX_SECONDS = 8
MAX_BYTES = RATE * 2 * MAX_SECONDS
IDLE_SECONDS = 60
SENSE_DIR = Path(__file__).resolve().parents[1] / "work/deps" / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSE_FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
}


def _load_model():
    for filename, digest in SENSE_FILES.items():
        with (SENSE_DIR / filename).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("SenseVoice 模型或词表校验失败。")
    import sherpa_onnx
    return sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(SENSE_DIR / "model.int8.onnx"), tokens=str(SENSE_DIR / "tokens.txt"),
        language="zh", use_itn=True, num_threads=2, provider="cpu", sample_rate=RATE)


def _decode(model, pcm):
    if not any(pcm):  # SenseVoice can invent a word for an all-zero device buffer.
        return ""
    stream = model.create_stream()
    stream.accept_waveform(RATE, [n / 32768.0 for n in memoryview(pcm).cast("h")])
    model.decode_stream(stream)
    return re.sub(r"<\|.*?\|>", "", stream.result.text).strip()


def _listen(pipe, idle_seconds):
    try:
        model = _load_model()
        while pipe.poll(idle_seconds):
            pcm = pipe.recv()
            text = _decode(model, pcm)
            del pcm
            pipe.send(("result", text, monotonic()+idle_seconds))
    except (EOFError, BrokenPipeError):
        pass
    except Exception:
        try:
            pipe.send(("error", "本地语音识别失败，请检查语音依赖和模型。", 0))
        except OSError:
            pass
    finally:
        pipe.close()


class Listener:
    """One worker per authorized call. Only the recognizer survives between turns."""
    def __init__(self):
        self.process = None
        self.busy = False

    def preload(self):
        if self.process and (not self.process.is_alive() or monotonic()+.1 >= self.idle_until):
            self.cancel()
        if self.process:
            return
        ctx = mp.get_context("spawn")
        self.out, child = ctx.Pipe()
        worker = ctx.Process(target=_listen, daemon=True, args=(child, IDLE_SECONDS))
        try:
            worker.start()
            self.process = worker
            self.idle_until = monotonic()+IDLE_SECONDS
        except Exception:
            self.out.close()
            raise
        finally:
            child.close()

    def decode_pcm(self, pcm):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or len(pcm) > MAX_BYTES:
            raise ValueError("需要不超过 8 秒的 16 kHz 单声道 16 位 PCM。")
        if self.busy:
            raise RuntimeError("当前语音尚未处理完。")
        self.preload()
        self.busy = True
        self.timeout = monotonic()+15
        try:
            self.out.send(pcm)
        except OSError:
            self.cancel()
            raise

    def poll(self):
        if not self.busy:
            return None
        try:
            if self.out.poll():
                state, value, self.idle_until = self.out.recv()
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
            self.process = self.out = None
        self.busy = False
