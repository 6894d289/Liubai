"""One-shot voice I/O. Only the Web controller thread touches the session."""
from __future__ import annotations

import sqlite3

from coach.session import uid
from .tasks import confirmed

ACTIONS = frozenset({"voice_on", "voice_off", "voice_test", "listen_start", "listen_stop", "listen_cancel"})
# Speak only fixed phrases. Task names, notes and model/ASR text never go to TTS.
PHRASES = {
    "phone_question": ("phone", "这次用手机和任务有关吗？"),
    "permit_expired": ("phone", "查资料的时间到了，还需要继续吗？"),
    "combined_signals": ("break", "要歇一会儿吗？可以先存个档。"),
    "callback_due": ("callback", "约定的时间到了，还需要继续吗？"),
}
COOLDOWN = 600
TTS_ERROR = "中文播报不可用，请检查语音包和输出设备。屏幕提示仍可用。"
MIC_ERROR = "麦克风不可用，可能未连接或被占用。请改用文字或按钮。"


def speaker():
    from adapters.voice import Speaker
    return Speaker()


def listener():
    from adapters.voice import Listener
    return Listener()


class Voice:
    def __init__(self, speaker_factory=None, listener_factory=None):
        self.make_speaker = speaker_factory or speaker
        self.make_listener = listener_factory or listener
        self.enabled = self.transcribing = self.starting = False
        self.speaker = self.listener = None
        self.worker = None  # Idle recognition can be reused without keeping a recording active.
        self.seen = self.playing = None
        self.last = {}
        self.error = ""
        self.owner = self.token = self.result = None

    def info(self):
        return dict(enabled=self.enabled, speaking=self.speaker is not None, error=self.error,
                    starting=self.starting,
                    recording=self.listener is not None and not self.transcribing,
                    transcribing=self.transcribing, owner=self.owner if self.listener else "",
                    hasResult=self.result is not None)

    def _started(self, s, now):
        if self.playing in s.prompts and self.playing not in s.spoken:
            reason = s.prompts[self.playing][1]
            self.last[PHRASES[reason][0]] = now
            s.mark_spoken(self.playing)

    def silence(self, s, now):
        if self.speaker:
            try:
                started = self.speaker.stop()
            except (OSError, RuntimeError):
                self.error = "播报仍在停止，请稍后重试。"
                return False
            if started:
                self._started(s, now)
            self.speaker = self.playing = None
        return True

    def release_worker(self):
        if self.worker:
            self.worker.cancel()
        self.worker = self.listener = None
        self.starting = self.transcribing = False

    def discard(self):
        self.release_worker()
        self.owner = self.token = self.result = None

    def reset(self, s, now):
        self.silence(s, now)
        self.discard()
        self.enabled = False
        self.seen = None
        self.error = ""
        # Keep only category cooldowns across tasks in this running controller.

    def _speak(self, text, prompt=None):
        self.error = ""
        try:
            self.speaker = self.make_speaker()
            self.speaker.speak(text)
            self.playing = prompt
        except (OSError, RuntimeError, ImportError, ValueError):
            self.error = TTS_ERROR
            self.speaker = self.playing = None

    @staticmethod
    def _allowed(s):
        return not s.simulated and not s.protected and s.reliable and not (s.phone_until and s.phone_left)

    def command(self, op, args, tab, s, now):
        if op == "voice_off":
            self.silence(s, now)
            self.enabled = False
            self.error = ""
            return
        if op == "listen_cancel":
            if tab == self.owner:
                self.discard()
            return
        if s.simulated or not s.running:
            raise ValueError("请先开始日常任务。")
        if op == "voice_on":
            confirmed(args)
            self.enabled = True
            self.error = ""
            self.seen = s.current_prompt
        elif op == "voice_test":
            if not self.enabled or not self._allowed(s) or self.listener or self.speaker:
                raise ValueError("请先开启播报，等待静默或语音操作结束。")
            self._speak("你好，我是留白。")
        elif op == "listen_start":
            if self.listener:
                raise ValueError("已有页面正在录音或转写。")
            if not self.silence(s, now):
                raise ValueError(self.error)
            self.owner, self.token, self.result = tab, uid(), None
            try:
                if self.worker is None:
                    self.worker = self.make_listener()
                self.listener = self.worker
                self.listener.start()
                self.starting = not self.listener.ready
            except (OSError, RuntimeError, ImportError, ValueError):
                self._failure(MIC_ERROR)
            return {"token": self.token}
        elif op == "listen_stop":
            if tab != self.owner:
                raise ValueError("请在开始说话的页面停止。")
            if self.listener and not self.transcribing:
                try:
                    self.listener.stop()
                    self.starting = False
                    self.transcribing = True
                except (OSError, RuntimeError, ValueError):
                    self._failure(MIC_ERROR)

    def _failure(self, message):
        self.release_worker()
        self.result = dict(text="", ok=False, message=message)

    def take(self, tab, token):
        if tab != self.owner or token != self.token or self.result is None:
            raise ValueError("本次语音结果已过期。")
        result = self.result
        self.owner = self.token = self.result = None
        return result

    def check_page(self, inputs, now):
        if self.owner and (not inputs.visible(self.owner, now)
                           or inputs.pages[self.owner].screen != "overview"):
            self.discard()
            inputs.changed = True

    def _receive(self, say):
        try:
            event = self.listener.poll()
            if self.starting and self.listener.ready:
                self.starting = False
        except (OSError, RuntimeError, ValueError, ImportError):
            self._failure("本地转写失败，请改用文字或按钮。")
            return
        if not event:
            return
        state, text = event
        self.starting = False
        if state == "transcribing":
            self.transcribing = True
            return
        if state != "result":
            self._failure(text or MIC_ERROR)
            return
        self.listener = None
        self.transcribing = False
        if not text.strip():
            self.result = dict(text="", ok=False, message="没有听清，请重试或改用文字与按钮。")
            return
        try:
            extra = say(text) or {}
        except (ValueError, OSError, sqlite3.Error):
            self.result = dict(text=text, ok=False, message="没有执行，请修改文字或使用按钮。")
        else:
            self.result = dict(text=text, ok=True, message="请确认。" if extra else "已执行。", **extra)

    def update(self, s, inputs, now, say, *, defer=False):
        self.check_page(inputs, now)
        if self.listener:
            self._receive(say)
        if not self.enabled:
            self.silence(s, now)
            return
        audible = (not defer and self._allowed(s) and not self.listener and
                   (inputs.background or any(inputs.visible(tab, now) for tab in inputs.pages)))
        prompt = s.current_prompt
        if self.speaker:
            if not audible or self.playing and self.playing != prompt:
                self.silence(s, now)
            else:
                try:
                    status = self.speaker.poll()
                except (OSError, RuntimeError):
                    self.silence(s, now)
                    self.error = TTS_ERROR
                    return
                if status == "started":
                    self._started(s, now)
                elif status in ("finished", "error"):
                    if status == "error":
                        self.error = TTS_ERROR
                    self.speaker = self.playing = None
        # Consider each screen prompt just once, including those suppressed at birth.
        if defer and not self.listener:
            return
        if not prompt or prompt == self.seen:
            return
        self.seen = prompt
        phrase = PHRASES.get(s.prompts[prompt][1])
        if not audible or self.speaker or not phrase or prompt in s.spoken:
            return
        category, text = phrase
        if category not in self.last or now - self.last[category] >= COOLDOWN:
            self._speak(text, prompt)
