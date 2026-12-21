"""The sole owner of the policy clock, notebooks, leases and sensors."""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import sqlite3
import time

from adapters.minicpm import PhoneContext
from adapters.replay import TASK
from coach.intents import parse
from coach.notebook import Notebook, SCOPES, clean
from coach.session import Session, uid
from . import tools
from .bridge import Snapshot, encode, urgent
from .decisions import MENU, Replay, Timeline, decision, history_row
from .http import TAB
from .inputs import Inputs
from .models import ModelChannel
from .partner import Partner
from .resources import Meter, measure
from .tasks import DIRECT, MEMORY, Tasks, boolean, confirmed, scope_of
from .voice import ACTIONS as VOICE, Voice

DEVICES = frozenset({"stop_inputs", "camera_on", "camera_off", "windows_on", "windows_off",
                     "background_on", "background_off", "calibrate", "cal_reset", "dock",
                     "sample_start", "sample_abort"})
REPLAY = frozenset({"replay_next", "replay_pause", "replay_play", "inject", "skip"})


class Conflict(ValueError):
    pass


class Controller(Tasks):
    def __init__(self, bridge, profile, mode="", *, clock=time.monotonic, read=measure,
                 feed_factory=None, probe_factory=None, source_label="本机摄像头",
                 model_provider=None, board_link=None, speaker_factory=None, listener_factory=None):
        self.bridge, self.clock = bridge, clock
        self.path = Path(profile) / "progress.sqlite3"
        self.seq = self.version = self.book_version = self.access_version = 0
        self.voice = Voice(speaker_factory, listener_factory)
        self.partner = Partner(bridge)
        self.bridge.ledger = self.path.with_name("map-quota.sqlite3")
        self.board_link = board_link
        self.closed = False
        self.desk_turn = None
        self.cache = OrderedDict()
        self.next_publish = 0
        self.meter = Meter(clock(), read)
        self.live = Session(Notebook(self.path), simulated=False)
        self.inputs = Inputs(bridge, self.live, feed_factory=feed_factory,
                             probe_factory=probe_factory, source_label=source_label)
        self.models = ModelChannel(model_provider, bridge.signal, inputs=self.inputs, partner=self.partner)
        self.open_mode(mode)

    def open_mode(self, mode):
        self.demo = mode in ("demo", "auto")
        self.sample_boot = mode == "sample"
        self.session = Session(Notebook(), simulated=True) if self.demo else self.live
        self.last = self.clock()
        self.replay = Replay(self.last, auto=mode == "auto")
        if self.demo:
            self.session.start(TASK)
        self.timeline = Timeline()
        self.epoch = uid()
        self.cache.clear()
        self.book_version += 1
        self.book = encode({"epoch": self.epoch, "version": self.book_version, "loaded": False})
        self.history_key = None
        self.history = b"{}"
        self.recent = []
        self.inputs.result = None

    def close_session(self):
        self.partner.sleep(off=True)
        self.voice.reset(self.session, self.clock())
        self.models.reset(self.session)
        self.inputs.stop()
        if self.session.open:
            self.session.command("stop")
        self.session.book.close()
        if not self.demo:
            self.live = Session(Notebook(self.path), simulated=False)
            self.inputs.sensors.s = self.live

    def refresh_book(self):
        book = self.session.book
        data = dict(epoch=self.epoch, loaded=True, prefs={scope: book.prefers_save(scope) for scope in SCOPES},
                    notes=book.notes())
        # Reading a book from a second tab does not change the document being edited.
        if self.book == encode(dict(**data, version=self.book_version)):
            return
        self.book_version += 1
        self.book = encode(dict(**data, version=self.book_version))

    def request_model(self, epoch, event_id, model, *, crop=None, approved=False):
        """Owner-only integration point. No HTTP image upload or client-controlled authorization."""
        if self.closed or epoch != self.epoch or self.inputs.owner:
            return False
        accepted = self.models.start(self.session, epoch, self.clock(), model, event_id,
                                     crop=crop, approved=approved)
        if accepted:
            self.publish()
        return accepted

    def history_token(self):
        last = self.session.entries[-1].observation.event_id if self.session.entries else ""
        if self.session.spoken:
            last += f".v{len(self.session.spoken)}"
        return last if not self.models.revision else f"{last}.{self.models.revision}"

    def update_models(self):
        if not self.bridge.stopping.is_set() and self.bridge.priority.empty():
            self.models.update(self.session, self.epoch, self.clock(), desk_busy=self.desk_turn is not None)

    def tick(self, now):
        s, devices, budget = self.session, self.inputs, self.meter.budget
        # Expire stale subscriptions before polling, even when command traffic is heavy.
        before = (devices.feed_id, bool(devices.sensors.windows), s.current_prompt, s.card)
        preview, notice = s.previewing, s.notice
        if self.desk_turn and (self.desk_turn.is_set() or not self.partner.call
                               or self.desk_turn is not self.partner.call.turn):
            devices.cancel_desk_frame()
            self.desk_turn = None
        devices.settle(now, budget)
        metered = self.meter.poll(now, devices.sensors, devices.charts)
        if metered:
            devices.settle(now, budget)
        step = camera = None
        if not self.demo:
            if s.open:
                s.advance(max(0., now-self.last))
            camera = devices.poll(now, budget)
            if s.notice and s.notice != notice:  # A real return can consume a pending bookmark.
                self.refresh_book()
            # A missing frame may precede Tracker's debounced phone_lost event.
            # Do not commit a question while current visual evidence is missing.
            if (s.phone_review_event and self.models.active
                    and (camera is not None and camera[1] != 1 or not devices.sensors.fresh(now))):
                self.models.cancel(s, "evidence_changed")
            # EOF or a worker exit can revoke inputs after the first lease check.
            # Publish the new tier with the result, even before the next meter tick.
            if before[:2] != (devices.feed_id, bool(devices.sensors.windows)):
                self.models.cancel(s)
                devices.settle(now, budget)
        elif self.replay.auto and now >= self.replay.next_at:
            step = self.replay.advance(s, now, automatic=True)
            if step and step[1] in ("@save", "@return"):
                self.refresh_book()
        self.last = now
        self.timeline.record(s, replay=step, camera=camera)
        # An already queued pause/revocation takes precedence over a returning worker.
        if not self.bridge.stopping.is_set() and self.bridge.priority.empty():
            self.update_models()
            before_partner = self.partner.info()
            self.partner.update(self, now)
            devices.changed |= before_partner != self.partner.info()
            if self.voice.enabled or self.voice.owner or self.voice.speaker:
                previous = self.voice.info()
                self.voice.update(s, devices, now, self.say, defer=s.previewing or s.vision_prompt)
                devices.changed |= previous != self.voice.info()
        devices.changed |= (preview, notice) != (s.previewing, s.notice)
        if before != (devices.feed_id, bool(devices.sensors.windows), s.current_prompt, s.card) or step:
            self.version += 1
            devices.changed = True
        if metered or devices.changed or self.history_key != (self.epoch, self.history_token()) or now >= self.next_publish:
            self.publish()

    def project(self, now):
        s = self.session
        last = self.history_token()
        key = self.epoch, last
        if key != self.history_key:
            rows = []
            for row in reversed(s.entries):
                key_id = (row.decision.evidence[0] if row.decision.basis in ("minicpm", "simulated_response")
                          else row.observation.event_id)
                review = self.models.records.get(key_id)
                if (row.decision.reason == "phone_review_pending" and review
                        and review.get("phase") == "vision" and review["status"] == "valid"):
                    # The final action already links this candidate to the full review.
                    review = None
                rows.append(history_row(row, review))
            self.history = encode(dict(epoch=self.epoch, key=last, rows=rows,
                                       menu=MENU if self.demo else [], example=TASK, scopes=SCOPES))
            self.history_key = key
            self.recent = rows[:3]
        phase, bubble = self.partner.expression(s)
        return dict(epoch=self.epoch, version=self.version, seq=self.seq, demo=self.demo,
                    partner=dict(self.partner.info(), phase=phase, bubble=bubble,
                                 previewLeft=round(s.preview_due-s.now, 2) if s.previewing else 0),
                    accessVersion=self.access_version, model=self.models.status(s), voice=self.voice.info(),
                    boardConnected=not self.demo and getattr(self.board_link, "connected", False) is True,
                    closed=self.closed, **decision(s), recent=self.recent, events=len(s.entries), historyKey=last,
                    bookVersion=self.book_version, sampleBoot=self.sample_boot,
                    replay=self.replay.info() if self.demo else None, devices=self.inputs.info(now),
                    resources=self.meter.info(now, self.inputs.sensors, self.inputs.charts),
                    timeline=self.timeline.read(now, self.inputs.charts and s.open))

    def publish(self):
        now = self.clock()
        self.seq += 1
        d = self.inputs
        self.bridge.publish(Snapshot(self.seq, encode(self.project(now)), self.history, self.book,
                                     d.png, d.number, d.readers, d.expires, d.frame_key))
        d.changed = False
        self.next_publish = now + (1 if self.session.open or d.sensors.active else 5)

    def action(self, op, args, tab, now, *, speaking=False):
        s, d = self.session, self.inputs
        if op == "persona":
            self.partner.set_persona(args.get("persona"))
            return
        if op == "partner_off":
            if s.previewing and self.partner.owner:
                s.withdraw_preview()
            self.partner.sleep(off=True)
            self.access_version += 1
            return
        if op in ("partner_start", "partner_simulate"):
            if self.demo or d.owner or self.sample_boot:
                raise ValueError("请先返回日常模式并结束试播。")
            if args.get("access") != self.access_version or args.get("enabled") is not True:
                raise Conflict("实时语音授权已变化。")
            target = args.get("pet")
            if target is not None:
                if not target or target != self.bridge.pet_tab or not d.visible(target, now):
                    raise Conflict("桌面伙伴已断开，请重新选择语音入口。")
                tab = target
            if not s.open:
                self.start("桌面陪伴", "其他", False)
                self.partner.placeholder = True
            self.partner.begin(s, tab, "simulate" if op == "partner_simulate" else "")
            self.voice.reset(s, now)
            self.access_version += 1
            return
        if not speaking and op in {"exit", "stop_inputs", "camera_off", "windows_off", "background_off",
                  "sample_start", "voice_off", "model_off", "listen_start", "voice_on"}:
            self.partner.sleep(off=True)
        if op == "exit":
            self.closed = True
            self.voice.reset(s, now)
            self.inputs.stop()
            if self.session.open:
                self.session.command("stop")
            return
        if op == "switch" or op == "reset":
            confirmed(args)
            if op == "reset" and not self.demo:
                raise ValueError("仅模拟回放可以重置。")
            demo = True if op == "reset" else boolean(args["demo"])
            if op == "switch" and demo == self.demo:
                raise Conflict("已经在此模式中。")
            self.close_session()
            self.open_mode("demo" if demo else "")
        elif op in DEVICES:
            if self.demo and op not in ("stop_inputs", "camera_off", "windows_off", "background_off"):
                raise ValueError("模拟回放不会开启设备。")
            if op in ("camera_on", "windows_on", "background_on"):
                confirmed(args)
            if op == "stop_inputs":
                self.voice.discard()
                self.voice.silence(s, now)
            d.act(op, args, tab, now, self.meter.budget)
            self.sample_boot = False
            if op in {"stop_inputs", "camera_off", "windows_off", "background_off"}:
                self.models.cancel(s)
                self.access_version += 1
            if op == "camera_on":
                return {"openedFeed": d.feed_id}
        elif op == "model_off":
            self.models.cancel(s)
            self.access_version += 1
        elif d.owner:
            raise ValueError("请先停止公开试播。")
        elif op in VOICE:
            if op == "listen_start" and d.pages[tab].screen != "overview":
                raise Conflict("请从总览页开始说话。")
            if op == "voice_on" and args.get("access", self.access_version) != self.access_version:
                raise Conflict("语音授权已变化，请重新确认。")
            if op == "voice_off":
                self.access_version += 1
            return self.voice.command(op, args, tab, s, now)
        elif op == "phone_vision":
            enabled = boolean(args["enabled"])
            if enabled:
                if (self.demo or not s.running or d.sensors.mode != "camera" or "camera" not in s.sources_enabled
                        or not d.feed_id or args.get("feed") != d.feed_id or tab == self.bridge.pet_tab
                        or type(args.get("access")) is not int or args["access"] != self.access_version
                        or s.review.phone or s.review.pending or s.vision_enabled):
                    raise Conflict("请核对摄像头和单次文字复核授权，再开启持机视觉判断。")
            elif s.vision_enabled:
                self.models.cancel(s)
                if s.vision_prompt:
                    s.withdraw_preview()
            s.vision_enabled = enabled
            self.access_version += 1
        elif op == "model_once":
            confirmed(args)
            if (self.demo or not self.models.status(s)["phoneEnabled"] or d.sensors.mode != "camera"
                    or args.get("feed") != d.feed_id or args.get("scope") != s.scope
                    or type(args.get("access")) is not int or args["access"] != self.access_version):
                raise Conflict("复核授权或输入已变化，请重新确认。")
            # The task title, chat history and preview must never enter a review request.
            context = PhoneContext(s.scope+"任务", clean(args["agreement"], 120))
            if parse(context.agreement):
                raise ValueError("这句可直接在「对话与约定」中处理，未发送给模型。")
            if not self.models.arm_phone(s, context, approved=True):
                raise ValueError("当前无法复核。请核对持机状态、许可和静默设置。")
            self.access_version += 1
        elif op == "start":
            self.start(clean(args["task"]), scope_of(args), boolean(args["allow"]))
        elif op in DIRECT:
            self.act(op, seconds=args.get("seconds", 300))
        elif op == "say":
            return self.say(args["text"])
        elif op in MEMORY:
            self.memory(op, args)
        elif op in REPLAY:
            row = self.replay.act(s, now, op, args)
            self.timeline.record(s, replay=row)
            if row and row[1] in ("@save", "@return"):
                self.refresh_book()
        elif op in ("phone_start", "phone_down"):
            if not s.running:
                raise ValueError("请先恢复任务。")
            if op == "phone_start":
                if not s.manual_phone_start():
                    raise ValueError("请先结束静默或回应上一个提示。")
            else:
                s.manual_phone_down()
                self.timeline.hold[int(s.now)] = 0
            if self.demo:
                self.replay.interrupt()
        else:
            raise ValueError("未知操作。")

    def command(self, data):
        op, tab = data["op"], data["tab"]
        d, budget, now = self.inputs, self.meter.budget, self.clock()
        if op == "view":
            before = d.feed_id, bool(d.sensors.windows)
            d.view(tab, data, now)
            d.settle(now, budget)
            self.voice.check_page(d, now)
            if self.partner.owner == tab and not d.visible(tab, now):
                self.partner.sleep(off=True)
                d.changed = True
            if before != (d.feed_id, bool(d.sensors.windows)):
                self.models.cancel(self.session)
                self.version += 1
            if d.changed:
                self.publish()
            return {"seq": self.seq}
        if op == "rendered":
            d.acknowledge(tab, data, now)
            self.publish()
            return {"seq": self.seq}
        if data.get("epoch") != self.epoch:
            raise Conflict("任务已更换，请核对当前状态。")
        if op == "listen_result":
            self.voice.check_page(d, now)
            result = self.voice.take(tab, data.get("token"))
            self.publish()
            return result
        if op == "load_book":
            self.refresh_book()
            self.publish()
            return {"seq": self.seq}
        key = data.get("id")
        if not isinstance(key, str) or not TAB.fullmatch(key):
            raise ValueError("无效请求编号。")
        if key in self.cache:
            return self.cache[key]
        if not urgent(op, data) and (type(data.get("version")) is not int or data["version"] != self.version):
            raise Conflict("状态已变化，请核对后操作。")
        if not urgent(op, data) and not d.visible(tab, now):
            raise Conflict("请从已连接的可见页面操作。")
        args = data.get("args", {})
        if not isinstance(args, dict):
            raise ValueError("无效参数。")
        extra = self.action(op, args, tab, now) or {}
        self.version += 1
        self.timeline.record(self.session)
        d.settle(self.clock(), budget)
        self.update_models()
        self.publish()
        result = dict(version=self.version, epoch=self.epoch, seq=self.seq, **extra)
        # Draft contents only travel back to their originating request.
        self.cache[key] = {k: v for k, v in result.items() if k not in ("step", "dialog", "token")}
        if len(self.cache) > 256:
            self.cache.popitem(last=False)
        return result

    def handle_tool(self, data):
        """Internal, identity-checked mailbox. The HTTP command schema cannot mint this op."""
        call, turn = data["call"], data["turn"]
        if data.get("release"):
            if self.desk_turn is turn:
                self.inputs.cancel_desk_frame()
                self.desk_turn = None
            return {}
        if (call is not self.partner.call or call.turn is not turn or turn.is_set()
                or self.bridge.stopping.is_set() or not self.bridge.priority.empty()):
            raise ValueError("本轮已中止")
        name = data["name"]
        if name == "look_at_desk" and self.models.capturing:
            # A fresh, explicit user request takes priority over a passive capture.
            self.models.cancel(self.session, "busy")
        result = tools.execute(self, call, name, data["args"], brief=data.get("brief", False))
        if name == "look_at_desk":
            self.desk_turn = turn if result.get("status") == "waiting" else None
        if name not in tools.READ:
            self.version += 1
            self.timeline.record(self.session)
            self.inputs.settle(self.clock(), self.meter.budget)
            self.update_models()
            self.publish()
        return result

    def handle(self, req):
        if time.monotonic() - req.created >= 4 and not urgent(req.data.get("op"), req.data):
            return req.reply(409, {"error": "请求已过期。"})
        try:
            if req.data["op"] is tools.RUN:
                return req.reply(200, self.handle_tool(req.data))
            req.reply(200, self.command(req.data))
        except Conflict as err:
            req.reply(409, {"error": str(err)})
        except (TypeError, KeyError, IndexError, AttributeError, OverflowError, UnicodeError):
            req.reply(400, {"error": "请核对输入。"})
        except ValueError as err:
            req.reply(400, {"error": str(err)})
        except (sqlite3.Error, OSError):
            req.reply(503, {"error": "本机资源暂时不可用，请检查文件和权限。"})

    def run(self):
        try:
            while not self.closed and not self.bridge.stopping.is_set():
                self.bridge.signal.clear()
                self.tick(self.clock())
                req = self.bridge.take()
                if req:
                    self.handle(req)
                    continue
                self.bridge.signal.wait(.045 if self.inputs.sensors.feed else .2)
        finally:
            self.close_session()
            self.live.book.close()
