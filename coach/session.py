"""A single-threaded, timestamp-driven policy. It knows nothing about the UI or the network."""
from __future__ import annotations

from collections import deque, Counter
from dataclasses import replace
from math import isfinite
from uuid import uuid4

from adapters.minicpm import PhoneContext, ReviewGate
from adapters.proactive import intervention_allowed
from .contracts import Card, Decision, Entry, Execution, Feedback, Observation, SENSORS, COMMANDS, SAFE_ID
from .notebook import Notebook, SCOPES, clean

PHONE_WAIT = 10
PHONE_ALLOWANCE = 120
THINK_TIME = 300
FRESHNESS = 3
RETURN_GRACE = 8
PREVIEW_SECONDS = {"phone_question": 6, "phone_screen": 6, "permit_expired": 6, "combined_signals": 15}

LABELS = {
    "head_down":"低头书写", "head_turn":"转头望窗", "reading":"阅读长文", "idle":"键鼠空闲",
    "phone_on_desk":"手机静放", "book":"拿起书本", "phone_held":"持续持机", "phone_down":"放下手机",
    "eyes_closed":"较长闭眼", "nod":"点头线索", "present":"回到座位", "away":"离开座位",
    "activity":"电脑活动", "unknown":"无法判断", "disconnect":"连接中断",
    "start":"开始任务", "later":"稍后再问", "almost":"还差一点", "think":"在思考",
    "pause":"暂停", "resume":"继续", "stop":"结束本轮", "finish":"完成任务", "rest":"开始休息",
    "return":"回来继续", "dnd_on":"开启勿扰", "dnd_off":"关闭勿扰", "cancel":"取消提醒",
    "error":"反馈误判", "helpful":"反馈有用", "recovered":"已回到任务", "save":"保存进度",
    "progress_removed":"删除进度", "preference_on":"确认偏好", "preference_off":"撤销偏好",
    "allow":"允许查资料", "disallow":"取消许可", "review":"到点复查", "reported_tired":"自报想休息",
    "forget":"清除记忆", "decline":"这次不用", "phone_visible":"只见手机",
    "phone_lost":"持机证据中断", "note_taking":"写字姿势", "facing_screen":"面向屏幕"
}

QUIET = Card("按你的节奏来", "只有约定到期或出现足够线索时，我才会询问。")


def span(seconds):
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return (f"{h:02}:" if h else "") + f"{m:02}:{s:02}"


def uid():
    return uuid4().hex[:16]


class Session:
    """Each start creates a new id and task version. Users opt in to every persistent write."""
    def __init__(self, notebook: Notebook, *, simulated: bool):
        if simulated and notebook.path:
            raise ValueError("模拟回放须使用独立的内存笔记")
        self.book = notebook
        self.simulated = simulated
        self.review = ReviewGate()
        self.vision_enabled = False
        self.model_calls = 0
        self.state = "idle"
        self.now = self.active_seconds = 0
        self.session_id = ""
        self.task_version = 0
        self.task = ""
        self.scope = "报告"
        self.allowance = 0
        self.entries = deque(maxlen=800)
        self.card = QUIET
        self.dnd = False
        self.present = True
        self.reliable = True
        self.quiet_until = self.due = None
        self.current_prompt = None
        self.prompts = {}
        self.spoken = set()
        self.appropriate = {}
        self.recovered = set()
        self.responded = set()
        self.seen = set()
        self.ignored = Counter()
        self.signals = deque(maxlen=20)
        self.hint_cooldown = self.quiet_returns = 0
        self.notice = None
        self.sources_enabled = {"replay", "board_sim"} if simulated else set()
        self._reset_phone()
        self.last_review = None
        self.last_camera_at = None
        self.camera_ttl = FRESHNESS
        self.dismissed_hold_at = None

    @property
    def running(self):
        return self.state == "active"

    @property
    def open(self):
        return self.state in ("active", "paused", "resting")

    @property
    def protected(self):
        return self.dnd or not self.running or not self.present or (
            self.quiet_until is not None and self.now < self.quiet_until)

    @property
    def preview_due(self):
        if self.current_prompt and not self.simulated:
            when, reason = self.prompts[self.current_prompt]
            if reason in PREVIEW_SECONDS:
                return when + PREVIEW_SECONDS[reason]

    @property
    def previewing(self):
        due = self.preview_due
        return due is not None and self.now < due and not self.protected and self.reliable

    @property
    def vision_prompt(self):
        return bool(self.vision_enabled and self.phone_review_event and self.current_prompt
                    and self.card.kind == "phone")

    def withdraw_preview(self):
        """End the screen prompt without marking voice playback or scheduling a retry."""
        if self.card.kind == "phone" and not self.manual_phone:
            self.dismissed_hold_at = self.now
            self._break_observation()
        if self.current_prompt and self.prompts[self.current_prompt][1] == "combined_signals":
            self.hint_cooldown = max(self.hint_cooldown, self.now + 1200)
            self.signals.clear()
        self.current_prompt = None
        self.card = QUIET

    def bookmark_notice(self, prefix, step):
        text = prefix + step
        self.notice = (self.now + 4.2, text if len(text) <= 24 else text[:23] + "…")

    @property
    def phone_left(self):
        if self.phone_until is not None:
            return max(0, self.phone_until - self.now)
        return self.allowance

    def _reset_phone(self):
        self.phone_since = self.phone_last = self.phone_until = None
        self.phone_asked = False
        self.phone_review_event = None
        self.lost_preview_until = None
        self.manual_phone = False

    def _break_observation(self):
        # A sensor outage ends *evidence continuity*, not the person's permission.
        # Time can expire during an outage, but no missing frame proves a return.
        if not self.manual_phone:
            if self.preview_due is not None and self.card.kind == "phone":
                self.phone_asked = False  # A lost preview cannot veto a later, independent grip.
            self.phone_since = self.phone_last = None
            if self.phone_review_event and self.card.kind == "reviewing":
                self.card = QUIET
            self.phone_review_event = None

    def review_context(self):
        """Local projection for contract tests. Does not include task or bookmark text."""
        prefs = ["offer_bookmark_first"] if self.book.prefers_save(self.scope) else []
        return {"scope": self.scope, "preference_codes": prefs, "permit_left": self.phone_left,
                "task_version": self.task_version}

    def _cancel(self, *, clear_license=False):
        self.notice = None
        self.due = self.quiet_until = None
        self.review.invalidate()
        self.signals.clear()
        # Clearing an agreement cannot turn an already reviewed grip into a new one.
        if self.vision_enabled and self.phone_review_event:
            self.dismissed_hold_at = self.now
        self._reset_phone()
        self.current_prompt = None
        if clear_license:
            self.allowance = 0

    def enable_source(self, source, enabled):
        """Called by the controller only after a real device is explicitly opened."""
        if self.simulated or source not in {"windows","camera","board"}:
            raise ValueError("无效设备")
        if enabled and self.running:
            self.sources_enabled.add(source)
        else:
            self.sources_enabled.discard(source)
            self.review.invalidate()
            self.signals.clear()
            if source != "windows" and not self.manual_phone:
                self._break_observation()
            if source == "camera":
                self.vision_enabled = False
                self.last_camera_at = None
                self.camera_ttl = FRESHNESS
                self.dismissed_hold_at = None
                self.reliable = self.present = True
                if not self.manual_phone and (self.card.kind in {"allowed", "phone", "unknown"}
                                              or self.card.title in {"已离座", "先等一会儿"}):
                    self.card = QUIET
                    self.current_prompt = None

    def _user(self, kind, duration=0, source="user"):
        return Observation(uid(), self.session_id, self.task_version, self.now,
                           source, kind, duration)

    def _log(self, event, action, reason, card=None, *, prompt=False, feedback=None,
             evidence=None, basis="local_rule", explicit=False):
        if card is not None:
            self.card = card
            if not prompt:
                self.current_prompt = None
        p = None
        if prompt:
            self.notice = None
            p = uid()
            self.current_prompt = p
            self.prompts[p] = (self.now, reason)
        level = 4 if explicit else (2 if prompt else 0)
        entry = Entry(event, Decision(event.event_id, action, reason,
                          evidence or (event.event_id,), prompt, basis),
                      Execution(uid(), event.event_id, self.now, action,
                                "screen" if level else "status", level, p), feedback)
        # A continuous grip may update twice a second. Keep phase changes in the
        # human-readable history while still checking time and evidence on every cue.
        if (self.entries and not prompt and event.source == "camera" and event.kind == "phone_held"
                and self.entries[-1].observation.source == "camera"
                and self.entries[-1].observation.kind == event.kind
                and self.entries[-1].decision.reason == reason):
            return entry
        self.entries.append(entry)
        return entry

    def start(self, task, scope="报告", allow_once=True):
        task = clean(task)
        if scope not in SCOPES:
            raise ValueError("请选择任务类型")
        if self.open:
            self.command("stop")
        self.review.configure(authorized=False, connected=False)
        self.vision_enabled = False
        self.model_calls = 0
        self.last_review = None
        if not self.simulated:
            self.sources_enabled.clear()
        self._cancel(clear_license=True)
        self.entries.clear()
        self.seen.clear()
        self.ignored.clear()
        self.prompts.clear()
        self.spoken.clear()
        self.appropriate.clear()
        self.responded.clear()
        self.recovered.clear()
        self.session_id = uid()
        self.task_version += 1
        self.last_camera_at = None
        self.camera_ttl = FRESHNESS
        self.dismissed_hold_at = None
        self.task, self.scope = task, scope
        self.now = self.active_seconds = self.hint_cooldown = self.quiet_returns = 0
        self.allowance = PHONE_ALLOWANCE if allow_once else 0
        self.state, self.present, self.reliable, self.dnd = "active", True, True, False
        return self._restore(self._user("start"))

    def _restore(self, event):
        step = None if self.protected else self.book.take_once(self.scope, self.task)
        if step:
            if not self.simulated:
                self.bookmark_notice("上次存的档：", step)
            return self._log(event, "show_bookmark", "saved_step",
                             Card("接着上次的进度", step, "saved", "只提示这一次"))
        return self._log(event, "silent", "returned" if event.kind == "present" else "work_active", QUIET)

    def advance(self, seconds):
        """Advance the manual clock or apply the actual monotonic delta. No timer thread."""
        if not isinstance(seconds, (int,float)) or not isfinite(seconds) or seconds < 0:
            raise ValueError("时钟不能倒退")
        if not self.open:
            return
        target = self.now + seconds
        if self.running:
            self.active_seconds += seconds
        if self.due is not None and target >= self.due:
            deadline = self.due
            self.due = self.quiet_until = None
            self.now = deadline if self.simulated else target
            ev = self._user("review", source="clock")
            stale_camera = "camera" in self.sources_enabled and (
                self.last_camera_at is None or target-self.last_camera_at > self.camera_ttl)
            if self.protected or not self.reliable or stale_camera or (not self.simulated and target-deadline > RETURN_GRACE):
                self._log(ev, "silent", "callback_invalid", Card("已取消回访", "当前不适合打扰，这次预约不再补发。"))
            else:
                self._log(ev, "ask", "callback_due",
                          Card("约定的时间到了", "还要继续收尾，还是先记下下一步？", "question", "预约回访"), prompt=True)
        self.now = target
        # A screen-only preview never becomes an audible prompt, even with local TTS on.
        if (self.current_prompt and self.prompts[self.current_prompt][1] == "phone_screen"
                and self.now >= self.preview_due):
            self.current_prompt = None
            self.card = QUIET
        if self.notice and self.now >= self.notice[0]:
            self.notice = None
        if self.quiet_until is not None and self.now >= self.quiet_until:
            self.quiet_until = None
            if self.card.kind == "protected":
                self.card = QUIET
        # Self-report is a timer chosen by the user, not a claim of visual recognition.
        if self.manual_phone and not self.phone_asked and not self.protected and self.reliable:
            due = self.phone_until if self.phone_until is not None else self.phone_since + PHONE_WAIT
            if self.now >= due:
                if not self.simulated and self.now-due > RETURN_GRACE:
                    self._reset_phone()
                    self.card = Card("本次计时已过期", "时间跨度过大，不补发提醒。")
                else:
                    self._phone(self._user("phone_held", self.now-self.phone_since), manual=True)

    def _reject(self, reason):
        self.ignored[reason] += 1
        return None

    def observe(self, event: Observation):
        if not isinstance(event, Observation) or not event.valid():
            return self._reject("invalid")
        if not self.running:
            return self._reject("inactive")
        if event.source not in self.sources_enabled or event.kind not in SENSORS:
            return self._reject("untrusted")
        if (event.session_id,event.task_version) != (self.session_id,self.task_version):
            return self._reject("wrong_task")
        ttl = self.camera_ttl if event.source == "camera" else FRESHNESS
        if not 0 <= self.now - event.at <= ttl:
            return self._reject("stale")
        if event.event_id in self.seen:
            return self._reject("duplicate")
        self.seen.add(event.event_id)
        k = event.kind
        if event.source == "windows":
            if k not in {"activity", "idle"}:
                return self._reject("untrusted")
            return self._log(event, "silent", "activity_only")
        if event.source == "camera":
            if self.last_camera_at is not None and event.at < self.last_camera_at:
                return self._reject("out_of_order")
            self.last_camera_at = event.at
            if self.manual_phone and k.startswith("phone_"):
                return self._log(event, "silent", "manual_priority")
            if k == "phone_held":
                # A continuing grip cannot undo a user's explicit dismissal or quiet period.
                if self.protected:
                    self.dismissed_hold_at = self.now
                if (self.dismissed_hold_at is not None
                        and event.at-event.duration <= self.dismissed_hold_at+1e-6):
                    return self._log(event, "silent", "protected")
        if k == "away":
            # Leaving cancels callbacks, but returning must not shorten thinking protection.
            thinking = self.quiet_until if self.due is None else None
            self._cancel()
            self.quiet_until = thinking
            self.present = False
            return self._log(event, "silent", "away", None if thinking else
                             Card("已离座", "待提醒已取消，回来后不补发。"))
        if event.quality != "ok" or k in ("unknown", "disconnect"):
            self.reliable = False
            self.review.invalidate()
            self._break_observation()
            self.signals.clear()
            card = Card("无法判断", "遮挡、光线、多人或连接状态影响判断，不发提醒。", "unknown", "线索不足")
            if event.source == "camera" and (self.protected or self.manual_phone):
                card = None
            return self._log(event, "silent", "insufficient_quality", card)
        if k == "present":
            returning = not self.present
            self.present = True
            self.reliable = True
            if returning and not self.simulated and not self.protected:
                return self._restore(event)
            return self._log(event, "silent", "returned", QUIET if not self.protected
                             and (self.card.kind=="unknown" or self.card.title=="已离座") else None)
        if k != "activity":
            self.reliable = True
        if k in ("phone_lost","phone_visible"):
            if k == "phone_lost":
                # The tracker can lose hand contact before confirming a stationary dock.
                if self.previewing and self.card.kind == "phone":
                    self.lost_preview_until = self.preview_due
                self._break_observation()
                self.review.invalidate()
            elif self.phone_review_event and self.review.phone:
                self.review.invalidate()
            clear = self.card.kind in {"allowed","phone"} and k == "phone_lost"
            return self._log(event, "silent", "lost_hold" if k=="phone_lost" else "uncertain_hold",
                             Card("暂时看不清手机", "没有新的手持证据，不推断你已放下或回到任务。") if clear else None)
        if event.source == "camera" and k in ("head_down","head_turn","facing_screen","note_taking","book"):
            return self._log(event, "silent", "single_cue")
        if k in ("phone_down", "phone_on_desk"):
            was_held = k == "phone_down" or self.phone_since is not None or self.phone_until is not None
            if (self.previewing and self.card.kind == "phone" or
                    k == "phone_down" and self.now < (self.lost_preview_until or 0)):
                self.quiet_returns += 1
            self.review.invalidate()
            self._reset_phone()
            return self._log(event, "silent", "phone_returned" if was_held else "stationary_phone",
                             Card("手机已放下" if was_held else "手机在桌上",
                                  "本次计时已清除，是否回到任务由你确认。" if was_held else "静放手机没有持机证据。")
                             if not self.protected and (not self.current_prompt or self.card.kind=="phone") else None)
        if self.protected or not self.reliable:
            return self._log(event, "silent", "protected")
        if self.current_prompt:
            return self._log(event, "silent", "pending_response")
        if k == "phone_held":
            return self._phone(event)
        if k in ("eyes_closed", "nod"):
            if self.vision_enabled and self.review.phone:
                return self._log(event, "silent", "single_cue")
            if self.phone_until is not None and event.at < self.phone_until:
                return self._log(event, "silent", "phone_allowed")
            self.signals.append((event.at,event.event_id))
            while self.signals and event.at - self.signals[0][0] > 120:
                self.signals.popleft()
            if (len(self.signals) >= 2 and self.signals[-1][0]-self.signals[0][0] >= 2
                    and {"change","pause"}.issubset(event.signals) and self.now >= self.hint_cooldown):
                if self.simulated and self.review.connected and self.review.authorized:
                    return self._log(event, "wait", "review_pending",
                                     Card("等待模拟复核", "未发送真实请求。", "quiet", "模拟"))
                self.hint_cooldown = self.now + 600
                return self._log(event, "suggest_break", "combined_signals",
                       Card("想继续想一会儿吗？", "也可以把进度留一下，回来再接着做。", "question", "屏幕询问"),
                       prompt=True, evidence=(self.signals[0][1], event.event_id))
            return self._log(event, "silent", "single_cue", Card("先不打扰", "单条迹象不足以判断你是否需要休息。"))
        if k == "activity":
            return self._log(event, "silent", "activity_only")
        return self._log(event, "silent", "single_cue",
                         Card("留出思考的时间", f"观察到{LABELS[k]}。单一线索不足以判断分心。"))

    def _phone(self, event, manual=False):
        if not manual and "hand" not in event.signals:
            self._break_observation()
            self.review.invalidate()
            return self._log(event, "silent", "uncertain_hold", Card("无法判断", "没有看到手持证据，不推断手机用途。","unknown","线索不足"))
        if self.phone_last is not None and not manual:
            gap = event.at - self.phone_last
            if gap < 0:
                return self._reject("out_of_order")
            # A new sample must cover the gap. Never infer prolonged use from silence.
            if gap > FRESHNESS and event.duration < gap:
                if self.review.phone:
                    self.review.invalidate()
                self._break_observation()
        if self.phone_since is None:
            self.lost_preview_until = None
            self.phone_since = max(0, event.at-event.duration)
            if self.allowance:
                self.phone_until = self.phone_since+self.allowance
                self.allowance = 0
        self.phone_last = event.at
        self.manual_phone = manual
        if self.phone_review_event:
            # Suppress repeats for this grip even after a wait, cancellation or timeout.
            return None
        if self.phone_asked:
            return self._log(event, "silent", "already_asked")
        if self.phone_until is not None and event.at < self.phone_until:
            return self._log(event, "wait", "phone_allowed",
                   Card("安心查资料", "两分钟内保持安静，提前放下手机会结束这次许可。", "allowed", "许可生效"))
        if event.at-self.phone_since < PHONE_WAIT:
            return self._log(event, "wait", "brief_hold", Card("先等一会儿", "持机时间还短，不猜测用途。"))
        expired = self.phone_until is not None
        if not expired and self.vision_enabled and not manual and event.source == "camera":
            # Bind a fresh ticket to this grip only. Do not include the task title or notes.
            self.review.configure(authorized=True, connected=True)
            self.review.phone = PhoneContext(self.scope + "任务", "持机满十秒，无用机许可。对照纸质资料时保持安静。")
            self.notice = None
        if (not expired and not manual and self.review.phone is not None
                and self.review.authorized and self.review.connected and not self.review.pending):
            self.phone_review_event = event.event_id
            return self._log(event, "wait", "phone_review_pending",
                             QUIET if self.vision_enabled else
                             Card("正在复核本次约定", "先保持安静，放下手机或取消即可终止复核。", "reviewing"))
        return self._ask_phone(event, expired)

    def _ask_phone(self, event, expired, *, evidence=None, basis="local_rule"):
        self.phone_asked = True
        title = "还需要继续查资料吗？" if expired else "这次用手机和任务有关吗？"
        detail = ("查资料的约定已到时。" if expired else "持机已满 10 秒。") + "我不知道手机里的内容。"
        return self._log(event, "ask", "permit_expired" if expired else "phone_question",
                         Card(title, detail, "phone", "确认一下"), prompt=True,
                         evidence=evidence, basis=basis)

    def phone_review_current(self, event_id):
        return (self.phone_review_event == event_id and not self.phone_asked
                and not self.protected and self.reliable and not self.current_prompt
                and not self.phone_left and not self.manual_phone
                and self.phone_since is not None and self.phone_last is not None
                and self.phone_last-self.phone_since >= PHONE_WAIT
                and 0 <= self.now-self.phone_last <= self.camera_ttl)

    def apply_phone_vision(self, event_id, action, bubble):
        """Only a consumed, current ticket can reach this local action mapping."""
        if not self.vision_enabled or not self.phone_review_current(event_id):
            return
        event = self._user("review", source="clock")
        if action == "voice_ask":
            self._ask_phone(event, False, evidence=(event_id,), basis="minicpm")
        elif action == "screen_only":
            self._log(event, "screen_only", "phone_screen",
                      Card(bubble or "要回到手头的任务吗？", "只提示一次，不会开口询问。", "phone", "仅屏幕提示"),
                      prompt=True, evidence=(event_id,), basis="minicpm")
        else:
            self._log(event, "wait", "phone_model_wait", QUIET, evidence=(event_id,), basis="minicpm")

    def finish_phone_review(self, ticket, payload, now, *, simulated):
        """Consume a live ticket once. No model-generated message is executed or displayed."""
        gate = self.review
        if not ticket or ticket != gate.pending or gate.phone is None:
            return None
        shadow = gate.phone.shadow
        proposal = gate.finish(ticket, payload, self.session_id, self.task_version, now)
        if not proposal or proposal.action not in {"ask", "wait"}:
            if proposal:
                gate.status = "invalid_response"
            return None
        if not self.phone_review_current(ticket.event):
            gate.status = "evidence_changed"
            return None
        if shadow:
            self.card = Card("已记录复核建议", "本次只做对照，不触发询问。")
            return proposal
        basis = "simulated_response" if simulated else "minicpm"
        event = self._user("review", source="clock")
        if proposal.action == "ask":
            self._ask_phone(event, False, evidence=(ticket.event,), basis=basis)
        else:
            self._log(event, "wait", "phone_model_wait",
                      Card("先不打扰", "这次按约定等待，没有新增长期许可。"),
                      evidence=(ticket.event,), basis=basis)
        return proposal

    def manual_phone_start(self):
        if self.protected or self.current_prompt or not self.reliable or self.manual_phone:
            return None
        if self.review.phone is not None or self.phone_review_event:
            self.review.invalidate()
            self._reset_phone()
        return self._phone(self._user("phone_held"), manual=True)

    def manual_phone_down(self):
        if not self.running:
            return None
        ev = self._user("phone_down")
        if self.previewing and self.card.kind == "phone":
            self.quiet_returns += 1
        if "camera" in self.sources_enabled:
            self.dismissed_hold_at = self.now
        self._reset_phone()
        self.review.invalidate()
        return self._log(ev, "silent", "phone_returned",
                         Card("已停止用手机计时", "是否回到任务由你确认。") if not self.protected
                         and (not self.current_prompt or self.card.kind=="phone") else None)

    def command(self, kind, *, seconds=300, step="", event_id=None):
        if kind not in COMMANDS-{"start","demo_reset"} or not self.open:
            return None
        if event_id is not None:
            if not isinstance(event_id,str) or not SAFE_ID.fullmatch(event_id):
                return self._reject("invalid")
            if event_id in self.seen:
                return self._reject("duplicate")
        if not self.running and kind not in {"stop","finish","resume","return","progress_removed","forget",
                                              "save","preference_on","preference_off","cancel","dnd_off"}:
            return None
        if (kind=="resume" and self.state!="paused") or (kind=="return" and self.state!="resting"):
            return None
        if kind=="later" and (type(seconds) is not int or not 1 <= seconds <= 3600):
            raise ValueError("请设置 1 秒到 60 分钟之间的时长")
        if kind=="save":
            step = clean(step, 140)
        if kind == "finish":
            self.book.finish(self.scope, self.task)
        if kind in ("later", "allow") and (self.dnd or not self.present):
            raise ValueError("请先关闭勿扰或重新入座")
        ev = self._user(kind, seconds if kind=="later" else 0)
        if event_id is not None:
            ev = Observation(event_id,self.session_id,self.task_version,self.now,"user",kind,ev.duration)
            self.seen.add(event_id)
        responded_to = self.current_prompt
        if responded_to and kind in ("cancel", "decline", "think", "error"):
            if self.previewing and self.card.kind == "phone":
                self.quiet_returns += 1
            if self.prompts[responded_to][1] == "combined_signals":
                self.withdraw_preview()
        if kind in {"helpful", "error", "recovered"}:
            responded_to = responded_to or next(reversed(self.prompts), None)
            if not responded_to:
                return None
        self.review.invalidate()
        action, reason, card, explicit = kind, kind, None, False
        if kind == "almost":
            if self.book.prefers_save(self.scope):
                action,reason = "offer_bookmark","confirmed_preference"
                card = Card("先留一下进度吗？", "按你为「"+self.scope+"」确认的偏好，先问要不要存进度。", "offer", "你的偏好")
            else:
                action,reason = "confirm_delay","duration_needed"
                card = Card("还需要多久？", "选一个收尾时间，也可以先记下下一步。", "duration", "你说还差一点")
        elif kind == "later":
            # One deadline. Replacing an appointment first revokes the old one.
            self._cancel()
            self.due = self.quiet_until = self.now + seconds
            card = Card("安心收尾", "时间到了只问一次。休息、暂停、离座或结束都会撤销预约。", "protected", "已约好")
            explicit = True
        elif kind in ("think","error"):
            self._cancel()
            self.quiet_until = self.now + THINK_TIME
            card = Card("继续想，我不追问" if kind=="think" else "收到，先不打扰",
                        "接下来五分钟保持安静，到时不主动追问。", "protected", "思考保护")
        elif kind == "decline":
            self.signals.clear()
            if self.due is not None:
                self.due = self.quiet_until = None
            card = Card("这次先不用", "不另存进度，也不追问。已确认的长期偏好保持不变。")
            action = "silent"
        elif kind == "disallow":
            self._reset_phone()
            self.allowance = 0
            card = Card("已取消许可", "下次持续持机时，将按普通约定处理。")
        elif kind in ("cancel","dnd_on","dnd_off","pause","rest","stop","finish"):
            self._cancel(clear_license=kind in {"stop","finish"})
            if kind in {"pause","rest","stop","finish"} and not self.simulated:
                self.sources_enabled.clear()
            if kind == "cancel":
                card = Card("已取消提醒", "本次预约和待处理提示都已撤销。")
            elif kind in ("dnd_on","dnd_off"):
                self.dnd = kind=="dnd_on"
                card = Card("本次不打扰", "已清除预约，只回应你的主动操作。", "dnd", "勿扰") if self.dnd else QUIET
            elif kind in ("pause","rest"):
                self.state = "paused" if kind=="pause" else "resting"
                card = Card("已暂停" if kind=="pause" else "休息一下", "已停止观察和提醒，回来后不补发。", "rest", "暂停中" if kind=="pause" else "休息中")
                explicit = True
            else:
                self.state = "ended"
                self.dnd = False
                card = Card("这一轮结束了", "临时约定已清除。已保存的下一步仍在本机。" if not self.simulated else "临时约定已清除。模拟记录没有写入日常数据。", "ended", "本轮小结")
                explicit = True
        elif kind in ("resume","return"):
            self.state, self.present, self.reliable = "active", True, True
            return self._restore(ev)
        elif kind=="save":
            self.book.save(self.scope, self.task, step)
            self.notice = None
            card = Card("下一步已记下", step, "saved", "已保存" if not self.simulated else "模拟保存")
            explicit = True
        elif kind in ("preference_on","preference_off"):
            yes = kind=="preference_on"
            self.book.set_preference(self.scope, yes)
            if not yes:
                self._cancel()
            card = Card("偏好已确认" if yes else "已撤销偏好",
                        f"「{self.scope}」任务中说“还差一点”时，" +
                        ("先问是否保存进度。" if yes else "恢复先询问时长。"), "saved", "偏好设置")
            explicit = True
        elif kind in ("progress_removed","forget"):
            if kind=="forget":
                self.book.clear()
            else:
                self.book.remove(self.scope, self.task)
            self._cancel()
            card = Card("已清除", "相关预约也已撤销。")
            explicit = True
        elif kind=="allow":
            was_held = self.phone_since is not None
            manual = self.manual_phone
            # A phone exception is independent of a callback or thinking time.
            self._reset_phone()
            if was_held:
                self.phone_since = self.phone_last = self.now
                self.phone_until, self.manual_phone = self.now + PHONE_ALLOWANCE, manual
                card=Card("可以继续查资料", "从现在起两分钟内保持安静。", "allowed", "许可生效")
            else:
                self.allowance = PHONE_ALLOWANCE
                card=Card("已允许查一次资料", "下次开始用手机时，自动计时两分钟。")
        elif kind=="reported_tired":
            card = Card("先歇一会儿吗？", "想休息时可以直接开始，或先把下一步留下。", "question", "主动请求")
            action = "suggest_break"
        elif kind in ("helpful","recovered"):
            self._reset_phone()
            card = Card("已记下反馈" if kind=="helpful" else "欢迎回来", "继续当前任务，不再重复这条提醒。")
        else:
            return None
        if responded_to and kind in {"later","think","error","helpful","recovered","rest","save","allow","cancel","dnd_on","decline"}:
            self.responded.add(responded_to)
        if responded_to and kind in {"error", "helpful"}:
            self.appropriate[responded_to] = kind == "helpful"
        if responded_to and kind=="recovered":
            self.recovered.add(responded_to)
        if "camera" in self.sources_enabled:
            if kind in {"cancel", "error", "think", "later", "dnd_on", "dnd_off",
                        "decline", "helpful", "recovered", "disallow", "forget", "progress_removed"}:
                self.dismissed_hold_at = self.now
            elif kind == "allow":
                self.dismissed_hold_at = None
        feedback = Feedback(ev.event_id, responded_to, kind, self.appropriate.get(responded_to),
                            self.due, True if kind=="recovered" else None,
                            "user_confirmed" if kind=="recovered" else "unverified")
        return self._log(ev, action, reason, card, feedback=feedback, explicit=explicit)

    def begin_review(self, event_id):
        """Simulated requests only. The Web controller owns live reviews."""
        if (not self.simulated or self.protected or not self.reliable or
                (self.phone_until is not None and self.phone_left) or
                self.current_prompt or not self.entries):
            return None
        if self.entries[-1].decision.reason != "review_pending":
            return None
        e = self.entries[-1].observation
        if e.event_id != event_id or event_id not in self.seen or self.now-e.at > FRESHNESS:
            return None
        return self.review.begin(self.session_id, self.task_version, event_id, self.now)

    def finish_review(self, ticket, payload):
        if not self.simulated or not ticket:
            return None
        suggestion = self.review.finish(ticket, payload, self.session_id, self.task_version, self.now)
        e = self.entries[-1].observation if self.entries else None
        blocked=None
        if self.protected or not self.reliable or self.current_prompt:
            blocked="protected"
        elif self.phone_until is not None and self.phone_left:
            blocked="phone_allowed"
        elif not (e and e.event_id==ticket.event and e.kind in ("nod","eyes_closed")
                  and {"pause","change"}.issubset(e.signals)
                  and len(self.signals)>=2 and self.signals[-1][0]-self.signals[0][0]>=2
                  and self.now>=self.hint_cooldown):
            blocked="evidence_changed"
        elif suggestion and suggestion.action not in {"wait","offer_bookmark"}:
            blocked="inapplicable_action"
        self.last_review = intervention_allowed(ticket.event, suggestion,
                                                status=self.review.status, denied_by=blocked)
        if not suggestion or blocked:
            return None
        if suggestion.action=="wait":
            return self._log(self._user("review",source="clock"),"silent","model_wait",
                             Card("保持安静","模拟复核选择等待。"),evidence=(ticket.event,),
                             basis="simulated_response")
        self.hint_cooldown = self.now+600
        return self._log(self._user("review",source="clock"), "offer_bookmark", "mock_review",
                         Card("要留个进度吗？","只在你确认后保存。","offer","模拟建议"), prompt=True,
                         evidence=(ticket.event,),basis="simulated_response")

    def mark_spoken(self, reminder):
        """Record playback only after the speaker signals a real start."""
        if reminder not in self.prompts or reminder in self.spoken:
            return
        self.spoken.add(reminder)
        for i in reversed(range(len(self.entries))):
            row = self.entries[i]
            if row.execution.reminder_id == reminder:
                self.entries[i] = replace(row, execution=replace(row.execution, level=3, channel="voice"))
                break

    def summary(self):
        return dict(reminders=len(self.prompts), responded=len(self.responded),
                    useful=sum(x is True for x in self.appropriate.values()),
                    unwanted=sum(x is False for x in self.appropriate.values()),
                    unconfirmed=len(self.prompts)-len(self.appropriate),
                    recovered=len(self.recovered), quiet_returns=self.quiet_returns, active_s=int(self.active_seconds),
                    model_calls=self.model_calls, voice_count=len(self.spoken))
