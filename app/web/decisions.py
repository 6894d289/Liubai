"""Project existing Session decisions, retaining only de-identified evidence in history."""
from __future__ import annotations

from dataclasses import asdict
from math import ceil

from adapters.replay import STORY, dispatch
from app.presentation import countdown, entry_display, phone_label
from coach.session import FRESHNESS, span

# Keep the Tk entry unchanged. An AST test compares this UI data with Window.event_page.
GROUPS = [
    ("只有一种线索",[("低头 15 秒","head_down",15),("望窗 10 秒","head_turn",10),
                   ("空闲 60 秒","idle",60),("光线不足","unknown",0,(),"dark")]),
    ("使用手机",[("桌上静放","phone_on_desk",12),("持机 12 秒","phone_held",12,("hand",)),
                 ("再持机 2 分钟","phone_held",120,("hand",)),("放下手机","phone_down",0)]),
    ("停顿与休息",[("较长闭眼","eyes_closed",3),("点头及活动变化","nod",12,("change","pause")),
                 ("离座","away",5),("返回座位","present",1)]),
    ("观察中断",[("仅见手机","phone_held",12,()),("镜头被挡","unknown",0,(),"covered"),
                ("模拟断连","disconnect",0,(),"disconnected"),("重新连接","present",0)]),
]

FREE = tuple(row for _, group in GROUPS for row in group)
MENU = [(name, [row[0] for row in events]) for name, events in GROUPS]


class Replay:
    def __init__(self, now, *, auto=False, free=False):
        self.index = 0
        self.auto = auto
        self.free = free
        self.next_at = now + 4.8

    def interrupt(self):
        self.auto = False
        self.free = True

    def advance(self, session, now, *, automatic=False):
        if self.free or self.index == len(STORY) or not session.open:
            raise ValueError("请重置演示后继续。")
        if session.state == "paused":
            session.command("resume")
        row = STORY[self.index]
        result = dispatch(session, row[1:])
        if result is None:
            self.interrupt()
            return
        self.index += 1
        self.auto = automatic and self.index < len(STORY)
        self.next_at = now + 4.8
        return row[1:]

    def act(self, session, now, op, args):
        if not session.simulated or not session.open:
            raise ValueError("请先开启模拟任务。")
        if op == "replay_next":
            return self.advance(session, now)
        if op == "replay_play":
            if self.free or self.index == len(STORY):
                raise ValueError("请重置后开始演示。")
            self.auto = True
            self.next_at = now + 4.8
        elif op == "replay_pause":
            self.auto = False
        elif op == "skip":
            n = args["seconds"]
            if type(n) is not int or n not in (10, 120, 300):
                raise ValueError("请选择快进时长。")
            self.interrupt()
            session.advance(n)
        elif op == "inject":
            i = args["index"]
            if not session.running or type(i) is not int or not 0 <= i < len(FREE):
                raise ValueError("请恢复模拟任务后选择事件。")
            self.interrupt()
            _, kind, seconds, *extra = FREE[i]
            row = (seconds, kind, seconds, *extra, *[(), "ok"][len(extra):])
            dispatch(session, row)
            return row
        else:
            raise ValueError("无效回放操作。")

    def info(self):
        return dict(index=self.index, auto=self.auto, free=self.free, count=len(STORY),
                    next=STORY[self.index][0] if self.index < len(STORY) and not self.free else "")


def history_row(row, review=None):
    e, d = row.observation, row.decision
    at, title, reason, prompt = entry_display(row)
    return dict(id=e.event_id, time=at, title=title, text=reason, prompt=prompt,
                source=e.source, duration=round(e.duration, 2), signals=e.signals,
                quality=e.quality, reason=d.reason, action=d.action, basis=d.basis,
                evidence=d.evidence, level=row.execution.level, review=review)


def decision(s):
    last = next(reversed(s.prompts), None)
    fresh = s.manual_phone or s.phone_last is not None and s.now - s.phone_last <= FRESHNESS
    held = int(s.now-s.phone_since) if s.phone_since is not None and fresh else None
    if held is not None and not s.manual_phone:
        held = int(s.phone_last-s.phone_since)
    due = s.due if s.due is not None else s.quiet_until
    remaining = max(0, ceil(due-s.now)) if due is not None else None
    permit = ceil(s.phone_left) if s.phone_until is not None else None
    last_row = s.entries[-1] if s.entries else None
    level = 2 if s.current_prompt else 4 if last_row and last_row.execution.level == 4 else 0
    if s.current_prompt in s.spoken:
        level = 3
    phone = phone_label(s) if s.phone_since is None or fresh or permit is not None else "未收到新的持机证据"
    return dict(status=s.state, running=s.running, open=s.open, task=s.task, scope=s.scope,
                now=int(s.now), active=span(s.active_seconds), card=asdict(s.card),
                prompt=s.current_prompt, lastPrompt=last, rated=last in s.appropriate,
                recovered=last in s.recovered, summary=s.summary(), level=level,
                manual=s.manual_phone, held=held, allowance=bool(s.allowance),
                permission=permit, phoneLabel=phone, countdown=countdown(s, s.simulated),
                quiet=remaining, due=s.due, dnd=s.dnd, reliable=s.reliable,
                present=s.present, protected=s.protected)


class Timeline:
    """At most 60 one-second buckets. -1 = unobserved, never infer grip from a tick."""
    def __init__(self):
        self.hold, self.permission = {}, {}
        self.previous = 0
        self.license = self.quiet = None
        self.muted = self.manual = False
        self.chart = None
        self.refresh_at = 0.

    def record(self, s, *, replay=None, camera=None):
        end = int(s.now)
        # Paint only the interval covered by a known agreement or manual timer.
        if end != self.previous or replay is not None:
            for t in range(max(end-59, self.previous), end+1):
                self.permission[t] = (2 if self.muted or self.quiet is not None and t < self.quiet
                                      else int(self.license is not None and t < self.license))
                if self.manual:
                    self.hold[t] = 2
        if replay is not None:
            _, kind, duration, flags, quality, *_ = replay
            if quality == "ok" and kind in ("phone_held", "phone_on_desk", "phone_down"):
                val = 1 if kind == "phone_held" and "hand" in flags else -1 if kind == "phone_held" else 0
                for t in range(max(end-59, end-int(duration), 0), end+1):
                    self.hold[t] = val
                    if s.phone_until is not None and t < s.phone_until and not self.permission.get(t):
                        self.permission[t] = 1
            elif quality != "ok":
                self.hold[end] = -1
        if camera is not None and not s.manual_phone:
            t, label = camera
            self.hold[max(0, int(t))] = label
        if s.manual_phone:
            self.hold[end] = 2
        self.license = s.phone_until
        self.quiet, self.muted, self.manual = s.quiet_until, s.dnd, s.manual_phone
        self.permission[end] = 2 if self.muted or self.quiet else int(bool(self.license and s.now < self.license))
        if self.previous != end:
            for track in (self.hold, self.permission):
                for key in tuple(track):
                    if key < end-59:
                        del track[key]
        self.previous = end

    def read(self, now, visible):
        if not visible:
            return None
        if now >= self.refresh_at:
            self.refresh_at = now + 1
            self.chart = [[track.get(t, -1) for t in range(self.previous-59, self.previous+1)]
                          for track in (self.hold, self.permission)]
        return self.chart
