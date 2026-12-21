"""Translate explicit UI requests into existing Session and Notebook calls."""
from __future__ import annotations

from adapters.replay import TASK
from coach.intents import parse
from coach.notebook import SCOPES, clean
from coach.session import uid
from .decisions import Replay, Timeline

DIRECT = frozenset({"pause", "resume", "rest", "return", "finish", "stop", "disallow",
                    "allow", "think", "almost", "later", "cancel", "dnd_on", "dnd_off",
                    "helpful", "error", "recovered", "decline", "reported_tired"})
MEMORY = frozenset({"pref", "save", "edit", "remove", "clear", "restore"})


def confirmed(args):
    if args.get("confirmed") is not True:
        raise ValueError("请先确认本次操作。")


def boolean(value):
    if type(value) is not bool:
        raise ValueError("请选择开关状态。")
    return value


def scope_of(args):
    if args["scope"] not in SCOPES:
        raise ValueError("请选择任务类型。")
    return args["scope"]


class Tasks:
    """These methods execute on the controller thread, including draft parsing."""
    def start(self, task, scope, allow, *, restore=False, speaking=False):
        s = self.session
        if restore and s.book.completed(scope, task):
            raise ValueError("这项任务已完成，存档仅供查阅。")
        if s.open and not restore and not (speaking and self.partner.placeholder):
            raise ValueError("请先结束本轮，再开始新任务。")
        if not speaking:
            self.partner.sleep(off=True)
            self.partner.calls = 0
        self.partner.placeholder = False
        self.voice.reset(s, self.clock())
        if restore:
            self.inputs.stop()
            if s.open:
                s.command("stop")
        now = self.clock()
        self.models.reset(s)
        s.start(task, scope, allow_once=allow)
        self.last, self.epoch = now, uid()
        self.timeline = Timeline()
        self.replay = Replay(now, free=restore or (task, scope, allow) != (TASK, "报告", True))
        self.inputs.result = None
        self.sample_boot = False
        if not self.demo:
            self.inputs.sensors.begin(now)
            self.inputs.sensors.last_packet = None
            self.inputs.phone = ""
            self.inputs.clear_frame()
            self.inputs.preview_since = now
        self.refresh_book()

    def act(self, name, *, seconds=300, step="", speaking=False):
        if name in ("stop", "finish"):
            self.voice.reset(self.session, self.clock())
        elif name in ("pause", "rest", "cancel", "dnd_on", "later", "think", "error"):
            self.voice.silence(self.session, self.clock())
            if self.voice.listener:
                self.voice.discard()
            elif name in ("pause", "rest", "cancel", "dnd_on"):
                self.voice.release_worker()
        if name in ("pause", "rest", "stop", "finish"):
            self.access_version += 1
            self.inputs.stop()
        s = self.session
        if not s.command(name, seconds=seconds, step=step):
            raise ValueError("操作暂不可用，请检查当前任务或提醒。")
        if self.partner.owner and not speaking and name in ("pause", "rest", "stop", "finish", "dnd_on", "cancel", "save",
                                            "later", "think", "decline", "error", "allow", "disallow"):
            self.partner.sleep(s.card.title, off=name in ("pause", "rest", "stop", "finish", "dnd_on"))
        if self.demo:
            if name in ("pause", "resume"):
                self.replay.auto = False
            else:
                self.replay.interrupt()
        if name in ("return", "resume", "save", "finish", "progress_removed", "forget",
                    "preference_off", "preference_on"):
            self.refresh_book()

    def say(self, text):
        s = self.session
        if not s.open:
            raise ValueError("请先开始任务。")
        intent = parse(clean(text, 240))
        if not intent:
            raise ValueError("没有执行。可试「五分钟后再问」「我在思考」「取消」或「保存进度」。")
        name = intent.name
        if name in ("request_save", "draft"):
            old = None if s.book.completed(s.scope, s.task) else s.book.get(s.scope, s.task)
            return dict(dialog="draft", step=intent.step or old or "")
        if name in ("request_delete_pref", "request_pref"):
            if name == "request_pref" and s.scope != "报告":
                raise ValueError("当前不是报告任务。请到「记忆与偏好」单独设置。")
            if name == "request_delete_pref" and not s.book.prefers_save(s.scope):
                raise ValueError("当前类型没有已确认的偏好。")
            return dict(dialog="pref", scope=s.scope, enable=name == "request_pref")
        if name == "resume" and s.state == "resting":
            name = "return"
        if name not in DIRECT:
            raise ValueError("请使用明确的任务指令。")
        self.act(name, seconds=intent.seconds)

    def memory(self, op, args):
        s, book = self.session, self.session.book
        confirmed(args)
        if op == "pref":
            scope, enabled = scope_of(args), boolean(args["enable"])
            if s.open and scope == s.scope:
                self.act("preference_on" if enabled else "preference_off")
            else:
                book.set_preference(scope, enabled)
        elif op == "clear":
            if s.open:
                self.act("forget")
            else:
                book.clear()
        elif op == "save":
            rest = boolean(args.get("rest", False))
            if (not s.open or rest and not s.running
                    or args.get("task", s.task) != s.task or args.get("scope", s.scope) != s.scope):
                raise ValueError("请核对当前会话。")
            self.act("save", step=clean(args["step"], 140))
            if rest:
                self.act("rest")
        else:
            scope, task = scope_of(args), clean(args["task"])
            if book.get(scope, task) is None:
                raise ValueError("这项进度已不存在。")
            same = s.open and (s.scope, s.task) == (scope, task)
            if op == "restore":
                self.start(task, scope, False, restore=True)
            elif op == "edit":
                step = clean(args["step"], 140)
                if same and not book.completed(scope, task):
                    self.act("save", step=step)
                else:
                    book.edit(scope, task, step)
            elif op == "remove":
                if same:
                    self.act("progress_removed")
                else:
                    book.remove(scope, task)
        self.refresh_book()
