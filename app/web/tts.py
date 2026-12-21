"""One interruptible 24 kHz mono Float32 stream for the browser's audio queue."""
from array import array
from base64 import b64decode, b64encode
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import socket
import struct
import subprocess

from adapters.map_api import RateLimited

RATE = 24000
STYLE = {"calm": "(克制、温和、语速平缓)", "lively": "(轻快、温暖)"}


class SpeechRejected(Exception):
    """Only the upstream HTTP status, never the payload or account information."""


def discover(rows):
    """Discover a VoxCPM speech synthesis model without enabling explicitly paid tiers."""
    candidates = []
    for row in rows.get("data", ()):
        if not isinstance(row, dict):
            continue
        model, caps = row.get("id"), row.get("capabilities")
        if (isinstance(model, str) and "voxcpm" in model.casefold()
                and isinstance(caps, dict) and caps.get("limited_free") is True
                and caps.get("speech_synthesis", caps.get("tts", True)) is True):
            candidates.append(model)
    return min(candidates, key=lambda m: (m != "VoxCPM2", m), default=None)


def load_reference(path):
    """Read the designated WAV and its exact transcript once per conversation."""
    transcript = path.with_suffix(".txt")
    if not path.exists() and not transcript.exists():
        return None
    with path.open("rb") as f:
        raw = f.read((5 << 20) + 1)
    if len(raw) > 5 << 20:
        raise ValueError("音色样本超过 5 MiB")
    _, pcm = _parse_wav_header(raw)
    text = transcript.read_text(encoding="utf-8-sig").strip()
    if not pcm or len(pcm) % 2 or not text:
        raise ValueError("音色样本或原文不完整")
    return "data:audio/wav;base64," + b64encode(raw).decode("ascii"), text


def _float32(pcm):
    return array("f", (x / 32768 for x in memoryview(pcm).cast("h"))).tobytes()


def _parse_wav_header(raw):
    """Parse either a standalone WAV or a 44-byte streaming RIFF/0xFFFFFFFF header."""
    if len(raw) < 44 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("不支持的合成音频格式")
    pos = 12
    rate = None
    while pos + 8 <= len(raw):
        chunk_id = raw[pos:pos + 4]
        chunk_size = int.from_bytes(raw[pos + 4:pos + 8], "little")
        pos += 8
        if chunk_id == b"fmt ":
            if chunk_size < 16 or pos + chunk_size > len(raw):
                raise ValueError("不支持的合成音频格式")
            fmt_tag, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", raw, pos)
            if fmt_tag != 1 or channels != 1 or bits != 16 or not 8000 <= rate <= 96000:
                raise ValueError("不支持的合成音频格式")
            pos += chunk_size + (chunk_size & 1)
        elif chunk_id == b"data":
            if rate is None:
                raise ValueError("不支持的合成音频格式")
            pcm = raw[pos:] if chunk_size == 0xFFFFFFFF else raw[pos:pos + chunk_size]
            if chunk_size != 0xFFFFFFFF and len(pcm) != chunk_size:
                raise ValueError("语音块不完整")
            return rate, pcm
        else:
            if chunk_size == 0xFFFFFFFF or pos + chunk_size > len(raw):
                raise ValueError("不支持的合成音频格式")
            pos += chunk_size + (chunk_size & 1)
    raise ValueError("不支持的合成音频格式")


class _WavStream:
    """Decode both streaming WAV (header chunk + raw PCM deltas) and per-delta WAV blocks."""
    def __init__(self):
        self.rate = None
        self.cv_state = None
        self.tail = b""
        self.total_bytes = 0

    def feed(self, raw):
        if raw.startswith(b"RIFF"):
            rate, pcm = _parse_wav_header(raw)
            if rate != self.rate:
                self.rate = rate
                self.cv_state = None
                self.tail = b""
        elif self.rate is not None:
            pcm = raw
        else:
            raise ValueError("缺少音频格式头")
        if self.tail:
            pcm = self.tail + pcm
            self.tail = b""
        if len(pcm) & 1:
            self.tail = pcm[-1:]
            pcm = pcm[:-1]
        if not pcm:
            return b""
        self.total_bytes += len(pcm)
        if self.total_bytes > self.rate * 2 * 60:
            raise ValueError("合成音频过长")
        if self.rate != RATE:
            import audioop  # The Windows runtime is CPython 3.12.
            pcm, self.cv_state = audioop.ratecv(pcm, 2, 1, self.rate, RATE, self.cv_state)
        return _float32(pcm)


def _wav(raw):
    stream = _WavStream()
    out = stream.feed(raw)
    if not out:
        raise ValueError("语音块不完整")
    return out


def _deltas(response, stop):
    # MAP VoxCPM2 sends a 44-byte streaming WAV header delta followed by raw PCM
    # deltas (or standalone WAV blocks). Keep resample state across chunks.
    decoder = _WavStream()
    event = ""
    while not stop.is_set():
        line = response.readline(4 << 20)
        if not line or not line.endswith(b"\n"):
            return
        line = line.strip()
        if not line:
            event = ""
        elif line.startswith(b"event:"):
            event = line[6:].strip().decode()
        elif line.startswith(b"data:"):
            data = line[5:].strip()
            if data == b"[DONE]":
                return
            obj = json.loads(data)
            kind = obj.get("type", event)
            if kind in ("error", "speech.audio.done", "speech.audio.completed"):
                return
            if kind == "speech.audio.delta":
                audio = obj.get("delta") or obj.get("audio") or obj.get("data")
                chunk = decoder.feed(b64decode(audio, validate=True))
                if chunk:
                    yield chunk


def _voxcpm(key, model, text, stop, reference=None):
    conn = HTTPSConnection("api.modelbest.cn", timeout=8)
    sock = None

    def interrupt():
        target = sock or conn.sock
        if target is not None:
            try:
                target.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    try:
        stop.bind(interrupt)
        if stop.is_set():
            return
        conn.connect()
        sock = conn.sock  # Retain the socket even on a Connection: close response.
        if stop.is_set():
            return
        payload = dict(model=model, input=text, voice="default", response_format="wav", stream=True)
        if reference and model == "VoxCPM2":
            payload["ref_audio"], payload["ref_text"] = reference
        conn.request("POST", "/v1/audio/speech", json.dumps(payload, ensure_ascii=False).encode(),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json",
                      "Accept": "text/event-stream"})
        with conn.getresponse() as response:
            if response.status == 429:
                raise RateLimited.from_header(response.getheader("Retry-After", ""))
            if response.status != 200:
                raise SpeechRejected(f"HTTP {response.status}")
            if response.getheader("Content-Type", "").startswith("audio/"):
                yield _wav(response.read(4 << 20))
            else:
                yield from _deltas(response, stop)
    finally:
        stop.bind(None)
        conn.close()


# A fixed script only. The utterance is data on stdin, never a shell argument.
_HUIHUI = r"""
$ErrorActionPreference='Stop'
$text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine()))
Add-Type -AssemblyName System.Speech
$s=[System.Speech.Synthesis.SpeechSynthesizer]::new()
$b=[IO.MemoryStream]::new()
try {
    $s.SelectVoice('Microsoft Huihui Desktop')
    $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(24000,16,1)
    $s.SetOutputToAudioStream($b,$format)
    $s.Speak($text)
    [Console]::OpenStandardOutput().Write($b.ToArray(),0,$b.Length)
} finally { $s.Dispose(); $b.Dispose() }
"""


def _huihui(text, stop):
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    with subprocess.Popen([str(exe), "-NoProfile", "-NonInteractive", "-EncodedCommand",
                           b64encode(_HUIHUI.encode("utf-16-le")).decode()],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        stop.bind(proc.kill)
        try:
            pcm, _ = proc.communicate(b64encode(text.encode()) + b"\n", timeout=8)
            if not stop.is_set() and (proc.returncode or not pcm or len(pcm) % 2):
                raise OSError("本机慧慧语音不可用")
            return pcm
        finally:
            stop.bind(None)
            if proc.poll() is None:
                proc.kill()


def stream(text, persona, *, key, model, stop, reserve, reference=None, on_fallback=None):
    """Only retry locally before first playback, never echo an interrupted answer."""
    if stop.is_set() or not text:
        return
    played = False
    reason = "云端不可用"
    if model and key:
        try:
            with reserve():
                if stop.is_set():
                    return
                # A transcript puts VoxCPM2 into continuation mode. Prefixes can lose words.
                spoken = text if reference else STYLE[persona] + text
                for chunk in _voxcpm(key, model, spoken, stop, reference):
                    if stop.is_set():
                        return
                    played = True
                    yield chunk
        except SpeechRejected as exc:
            reason = str(exc)
        except Exception:
            # Account, quota, transport and codec failures all leave Huihui available.
            pass
    if not played and not stop.is_set():
        if model and key and on_fallback:
            on_fallback(reason)
        pcm = _huihui(text, stop)
        size = RATE * 2 // 10  # 100 ms of mono int16.
        for start in range(0, len(pcm), size):
            if stop.is_set():
                return
            yield _float32(pcm[start:start + size])
