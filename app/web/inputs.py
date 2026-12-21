"""Visibility leases, shared sensor ownership and the ordered public player."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
import secrets

from adapters.camera import CameraFeed, IMAGE_TTL, MemoryGuard
from app.presentation import phone_readout
from app.sensors import Sensors
from coach.sensing import Calibration, POSE_TEXT
from coach.session import uid
from tools.baseline import sample

HEARTBEAT = 2
EXPIRE = 6
GRACE = 2
ACK_TIMEOUT = 20
SAMPLE_LENGTH = 45


def web_feed(mode):
    return CameraFeed(mode, adaptive=mode == "camera")


def bounds(box):
    return [box.x, box.y, box.w, box.h] if box else None


@dataclass
class Page:
    order: int
    until: float
    visible: bool
    screen: str
    preview: str
    chart: bool
    lost: float | None = None


class Inputs:
    """Authorization is separate from each page's request to see a preview."""
    def __init__(self, bridge, live, *, feed_factory=None, probe_factory=None, source_label="本机摄像头"):
        self.bridge = bridge
        self.sensors = Sensors(live, feed_factory=feed_factory or web_feed, probe_factory=probe_factory)
        self.source_label = source_label
        self.pages = OrderedDict()
        self.background = self.encoding = self.charts = False
        self.readers = frozenset()
        self.started = 0.
        self.number = 0
        self.feed_id = ""
        self.camera_tab = None
        self.preview_since = 0.
        self.clear_frame()
        self.owner = None
        self.result = None
        self.phone = ""
        self.phone_box = None
        self.note = ""
        self.interrupted = False
        self.changed = False

    def clear_frame(self):
        self.meta = self.png = None
        self.frame_key = ""
        self.expires = 0.

    def desk_frame(self, now) -> tuple[str, bytes | None]:
        return self.sensors.desk_frame(now)

    def cancel_desk_frame(self):
        self.sensors.cancel_desk_frame()

    def view(self, tab, data, now):
        order = data["order"]
        screen = data["screen"]
        if (type(order) is not int or not 0 < order < 2**53 or
                screen not in ("overview", "devices", "sample", "memory", "events", "pet") or
                type(data.get("visible")) is not bool or type(data.get("chart")) is not bool
                or not isinstance(data.get("preview"), str)):
            raise ValueError("无效页面状态")
        old = self.pages.get(tab)
        if old and order <= old.order:
            return
        visible = data["visible"]
        if visible and not self.bridge.attached(tab):
            raise ValueError("请等待页面重新连接。")
        page = Page(order, now+EXPIRE, visible, screen, data["preview"][:64], data["chart"])
        self.pages[tab] = page
        self.pages.move_to_end(tab)
        if len(self.pages) > 48:
            dead = next((k for k, v in self.pages.items() if not v.visible or now >= v.until), None)
            self.pages.pop(dead or next(iter(self.pages)))
        self.changed |= (not old or (old.visible, old.screen, old.preview, old.chart, old.lost) !=
                         (visible, screen, page.preview, page.chart, None))

    def visible(self, tab, now):
        page = self.pages.get(tab)
        return bool(page and page.visible and page.until > now and self.bridge.attached(tab))

    def reset_preview(self):
        if self.encoding and self.sensors.feed:
            self.sensors.feed.preview(False)
        self.readers = frozenset()
        self.encoding = False
        self.clear_frame()
        self.changed = True

    def stop(self, reason="", *, all_sources=True, complete=False, protective=False):
        self.reset_preview()
        self.camera_tab = None
        if self.owner:
            result = self.result
            result["status"] = "complete" if complete else "aborted"
            result["message"] = reason or "试播已中止，可重新播放。"
            self.owner = None
        if all_sources:
            self.sensors.close()
            self.background = False
        else:
            self.sensors.stop_camera()
        self.feed_id = ""
        self.phone = ""
        self.phone_box = None
        self.interrupted = protective
        self.note = reason
        self.changed = True

    def settle(self, now, budget):
        """Expire leases before polling. Explicit hiding has no reconnect grace."""
        visible = set()
        grace = False
        for tab, p in self.pages.items():
            if not p.visible:
                continue
            if now >= p.until:
                p.visible = False
                self.changed = True
                continue
            if not self.bridge.attached(tab):
                if p.lost is None:
                    p.lost = now
                    self.changed = True
                if now-p.lost < GRACE:
                    grace |= p.screen != "pet"
                else:
                    p.visible = False
                continue
            p.lost = None
            # A visible pet alone never grants general background access.
            if p.screen != "pet":
                visible.add(tab)
        s = self.sensors
        # Only set_camera can bind its newly opened camera to this visible pet.
        if self.camera_tab:
            call = self.bridge.call
            if (not call or call.stop.is_set() or call.tab != self.camera_tab
                    or self.camera_tab != self.bridge.pet_tab or not self.visible(self.camera_tab, now)):
                self.camera_tab = None
                self.cancel_desk_frame()
        if self.owner and (self.owner not in visible or self.pages[self.owner].screen != "sample"):
            self.stop("试播页已隐藏或断开，已中止。")
        elif not visible and not grace and s.active and not self.background:
            if self.camera_tab and s.mode == "camera":
                if s.windows:
                    s.stop_windows()
                    self.changed = True
            else:
                self.stop("没有可见页面，已停止采集。恢复时请手动开启。")
        viewers = frozenset(t for t in visible if self.feed_id and
                            self.pages[t].preview == self.feed_id and
                            self.pages[t].screen in ("overview", "devices"))
        if self.owner:
            viewers = frozenset([self.owner])
        chart = any(self.pages[t].chart for t in visible)
        requested = ("full" if viewers or chart else "background" if s.active else "idle")
        if not self.interrupted:
            budget.request(requested, now)
        if budget.level == 3 and s.active:
            self.stop("资源保护已停止采集，请稍后手动开启。", protective=True)
        if self.owner and budget.level:
            self.stop("为降低负载已中止试播，未完整展示。", protective=True)
        if self.owner and self.meta and now >= self.expires:
            self.stop("未及时收到绘制确认，试播已中止。")
        if not s.feed:
            viewers = frozenset()
        if self.charts != (chart and not budget.level):
            self.charts = chart and not budget.level
            self.changed = True
        if s.feed:
            slow = getattr(s.feed, "slow", None)
            if slow is not None:
                if budget.level >= 2 and not slow.is_set():
                    slow.set()
                elif budget.level < 2 and slow.is_set():
                    slow.clear()
            if viewers and not self.encoding:
                self.preview_since = now
                s.feed.preview(True)
                self.encoding = True
                self.changed = True
            elif not viewers and self.encoding:
                self.reset_preview()
        if self.readers != viewers:
            self.readers = viewers
            self.changed = True
        if not self.owner and self.meta and now >= self.expires:
            self.clear_frame()
            self.changed = True

    def start(self, mode, tab, now, budget):
        s = self.sensors
        if not self.visible(tab, now) or s.feed or not s.allowed:
            raise ValueError("请确认工作台可见、任务可运行且没有其他视频输入。")
        if mode == "sample":
            if s.s.open or s.active or self.pages[tab].screen != "sample":
                raise ValueError("请先结束本轮并关闭其他输入，再从试播页开始。")
            if budget.level in (1, 2) and budget.requested == "full":
                raise ValueError("预览因降载暂停，恢复后可重播，也可转入模拟回放。")
            self.owner = tab
            self.background = False
            self.result = dict(status="playing", message="", frames=[], rendered=0,
                               counts=[0, 0, 0, 0], longest=0)
        else:
            self.result = None
        self.interrupted = False
        if budget.level == 3:
            budget.request("idle", now, restart=True)
        self.note = ""
        try:
            if not MemoryGuard.can_start(sample()[0]):
                budget.protect(now, "系统余量不足，拒绝启动视觉")
                self.stop("内存余量不足，未启动视觉。", protective=True)
                return
            s.start_camera(mode, now)
        except OSError:
            self.stop("无法核验系统余量，未启动视觉。")
            return
        if not s.feed:
            self.stop(s.note or "视觉组件暂不可用。")
            return
        self.started = now
        self.feed_id = uid()
        self.changed = True

    def act(self, op, args, tab, now, budget):
        s = self.sensors
        if op in ("stop_inputs", "sample_abort"):
            self.stop("已手动停止。" if self.owner else "")
        elif op == "camera_off":
            self.stop(all_sources=False)
        elif op == "windows_off":
            s.stop_windows()
            self.note = ""
        elif op == "background_off":
            self.background = False
        elif not self.visible(tab, now):
            raise ValueError("请在可见的工作台中操作。")
        elif op == "camera_on":
            self.start("camera", tab, now, budget)
        elif op == "sample_start":
            self.start("sample", tab, now, budget)
        elif self.owner:
            raise ValueError("请先停止试播。")
        elif op == "windows_on":
            s.start_windows()
            if self.interrupted:
                budget.request("background", now, restart=True)
            self.interrupted = False
        elif op == "background_on":
            if not s.allowed:
                raise ValueError("请先恢复任务。")
            self.background = True
        elif s.mode == "camera" and op == "calibrate":
            s.tracker.calibrate(args["name"], now)
            self.note = "姿势已记录。移动相机后请重新校准。"
        elif s.mode == "camera" and op == "cal_reset":
            s.tracker.cal = Calibration()
            self.note = "已清除本次双姿势和放置区。"
        elif s.mode == "camera" and op == "dock":
            x, y = args["x"], args["y"]
            if (tab not in self.readers or not self.meta or args.get("feed") != self.feed_id
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in (x, y))):
                raise ValueError("请在当前预览中点选位置。")
            s.tracker.cal.set_dock(x, y)
            self.note = "放置区已设置。位置随本次采集结束清除。"
        else:
            raise ValueError("当前不能执行此操作。")
        self.changed = True

    def acknowledge(self, tab, data, now):
        if (self.owner != tab or not self.visible(tab, now) or not self.meta or now >= self.expires
                or data.get("key") != self.frame_key or data.get("n") != self.number
                or data.get("pts") != self.meta["pts"] or data.get("index") != self.meta["index"]):
            raise ValueError("绘制确认已失效。")
        self.result["rendered"] += 1
        self.clear_frame()

    def poll(self, now, budget):
        s = self.sensors
        if not s.active or (self.owner and self.meta):
            return None
        mode, activity = s.mode, bool(s.windows)
        packet = s.poll(now)
        if activity and not s.windows and s.note:
            self.note = s.note
            self.changed = True
        if mode and not s.feed:
            code = s.last_status
            if code == 4:
                budget.protect(now, "视觉进程触发整机保护")
            if mode == "sample" and code == 10:
                ok = self.result["rendered"] == s.frames == SAMPLE_LENGTH
                self.stop("已逐帧确认完整展示。" if ok else "数量不符，试播不完整。", complete=ok)
            else:
                self.stop(s.note or "视频输入已停止。", all_sources=code == 4, protective=code == 4)
            return None
        if not packet:
            return None
        if packet.facts is not None:
            self.phone = phone_readout(s.tracker, packet.facts)
            self.phone_box = bounds(packet.facts.phone)
            self.changed = True
        if self.owner:
            pts = packet.media_time
            # Fallback MP4 has native frame timestamps rounded to the nearest source frame.
            if (not packet.preview or pts is None or s.frames > SAMPLE_LENGTH
                    or abs(pts - (s.frames-1)/4) > .06
                    or self.result["frames"] and pts <= self.result["frames"][-1][0]):
                self.stop("样片帧或时间戳异常，已中止。")
                return None
            label = (0 if s.tracker.phone == "held" else 1 if packet.facts.phone
                     else 2 if s.tracker.phone == "unknown" else 3)
            self.result["frames"].append((pts, label))
            self.result["counts"][label] += 1
            self.result["longest"] = round(s.longest_grip, 2)
        if self.encoding and packet.preview and (self.owner or
                packet.at >= self.preview_since and now-packet.at <= IMAGE_TTL):
            self.number += 1
            self.png = packet.preview
            self.meta = dict(n=self.number, index=s.frames if self.owner else self.number,
                             pts=packet.media_time, phone=self.phone_box if s.fresh(now) else None,
                             dock=bounds(s.tracker.cal.dock))
            self.frame_key = secrets.token_urlsafe(16) if self.owner else ""
            self.expires = now+ACK_TIMEOUT if self.owner else packet.at+IMAGE_TTL
            self.changed = True
        elif packet.facts and packet.facts.quality == "disconnected":
            self.clear_frame()
            self.changed = True
        if packet.facts is not None and mode == "camera" and s.s.running:
            value = (1 if s.tracker.phone == "held" else 0 if s.tracker.phone == "dock" or
                     s.tracker.phone in ("none", "book") and not s.tracker.last_grip else -1)
            return max(0, s.s.now-(now-packet.at)), value

    def info(self, now):
        s = self.sensors
        track, cal = s.tracker, s.tracker.cal
        fresh = s.fresh(now)
        return dict(mode=s.mode, feed=self.feed_id, label=self.source_label, windows=bool(s.windows),
                    activity=s.activity.text() if s.windows else "", background=self.background,
                    encoding=self.encoding, charts=self.charts, preview=self.meta, note=self.note,
                    inputStatus=s.description() if fresh or not s.frames or not s.feed else "等待新画面",
                    frames=s.frames if s.feed else 0, hands=track.hands if fresh else None,
                    pose=POSE_TEXT[track.pose] if fresh else "等待画面", phone=self.phone if fresh else "",
                    ms=s.ms if fresh else None, calibrated=[bool(cal.screen), bool(cal.notebook), bool(cal.dock)],
                    sample=self.result, sampleOwner=self.owner, readers=len(self.readers))
