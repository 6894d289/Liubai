"""Isolate native camera/MediaPipe calls. The public sample never falls back to a camera."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import file_digest
import multiprocessing as mp
import os
from queue import Empty, Full
import time

from adapters.vision import Frame, Vision, fit_bgr
from coach.sensing import analysis_ttl
from tools.baseline import sample as system_sample
from tools.vision_assets import DIR

SAMPLE = DIR.parent / "public" / "phone-usage.mp4"
SAMPLE_SHA = "cd517730eb1369a7e07cbe7e53880aaf281c28fa15d6b4d31ccb66891cea4037"
# Optional lossless copy of just the 45 inputs. Only the offline installer can write it.
SMALL_SAMPLE = SAMPLE.with_name("phone-usage-4hz.avi")
SMALL_SHA = "378a0b7a9bd35f48e3d6bc6e97d383e7be85a58ed4110951b3220e239222ea93"
PREVIEW_HZ = 6
IMAGE_TTL = 1.25  # A thumbnail or a requested photo is never evidence of a new observation.

MESSAGES = {
    2: "视频设备不可用，请检查 Windows 相机权限或其他程序的占用。",
    3: "模型缺失或校验失败，请运行 tools.vision_assets 检查。",
    4: "内存余量不足，视觉已停止。可稍后重试或使用手动报备。",
    5: "未能加载视觉组件，请使用项目的 web.cmd 并检查视觉依赖。",
    6: "公开样片缺失或校验失败。未打开摄像头。",
    7: "取帧中断，已停止感知。请检查设备后手动重开。",
    8: "视觉推理异常，已停止感知。可以继续手动报备。",
    9: "视觉进程超时，已停止感知。可以继续手动报备。",
}


@dataclass(frozen=True)
class Packet:
    at: float
    facts: Frame | None
    ms: int
    fps: float
    preview: bytes | None = None
    media_time: float | None = None
    desk: bytes | None = field(default=None, repr=False)
    interval: float = .25  # Time until the next analysis, not the preview period.
    desk_id: int = 0


class MemoryGuard:
    """Refuse unsafe startup. Confirm pressure with successive runtime samples."""
    MIN_AVAILABLE_MIB = 450
    MAX_COMMIT_PCT = 97
    MAX_SAMPLE_GAP = 8  # Samples are nominally five seconds apart.

    def __init__(self):
        self.reset()

    def reset(self):
        self.since = None
        self.low_at = None
        self.last = None

    @classmethod
    def can_start(cls, perf):
        return perf["available_mib"] >= cls.MIN_AVAILABLE_MIB and perf["commit_pct"] <= cls.MAX_COMMIT_PCT

    @staticmethod
    def warning(perf):
        return perf["available_mib"] < 768 or perf["commit_pct"] >= 95

    def blocked(self, now, perf):
        if self.last is not None and now-self.last > self.MAX_SAMPLE_GAP:
            self.reset()
        self.last = now
        low = perf["available_mib"] < self.MIN_AVAILABLE_MIB
        confirmed = low and self.low_at is not None and now > self.low_at
        self.low_at = now if low else None
        if perf["commit_pct"] <= self.MAX_COMMIT_PCT:
            self.since = None
        elif self.since is None:
            self.since = now
        return confirmed or (self.since is not None and now-self.since >= 30)


def public_sample():
    with SAMPLE.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != SAMPLE_SHA:
            raise ValueError("sample")
    if not SMALL_SAMPLE.exists():
        return SAMPLE
    with SMALL_SAMPLE.open("rb") as f:
        if file_digest(f, "sha256").hexdigest() != SMALL_SHA:
            raise ValueError("sample")
    return SMALL_SAMPLE


@contextmanager
def capture(cv, mode):
    """Open exactly one explicit source, with guaranteed release on every exit path."""
    if mode == "sample":
        cap = cv.VideoCapture(str(public_sample()), cv.CAP_FFMPEG, [cv.CAP_PROP_N_THREADS, 2])
    elif mode == "camera":
        cap = cv.VideoCapture(0, cv.CAP_DSHOW)
    else:
        raise ValueError("source")
    try:
        if not cap.isOpened():
            raise OSError("stream")
        if mode == "camera":
            # Keep one stream. Only an explicit desk request uses the larger
            # source pixels; inference still passes through fit_bgr.
            width = cap.set(cv.CAP_PROP_FRAME_WIDTH, 1280)
            height = cap.set(cv.CAP_PROP_FRAME_HEIGHT, 720)
            if not (width and height):
                cap.set(cv.CAP_PROP_FRAME_WIDTH, 640)
                cap.set(cv.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv.CAP_PROP_BUFFERSIZE, 1)
        yield cap
    finally:
        cap.release()


def preview_png(cv, frame):
    h, w = frame.shape[:2]
    scale = min(396/w, 238/h)
    view = cv.resize(frame, (round(w*scale), round(h*scale)), interpolation=cv.INTER_AREA)
    ok, png = cv.imencode(".png", view, [cv.IMWRITE_PNG_COMPRESSION, 1])
    return png.tobytes() if ok else None


def desk_jpeg(cv, frame):
    """Encode source pixels before the smaller detector and UI resizes."""
    h, w = frame.shape[:2]
    if max(w, h) > 1024:
        scale = 1024 / max(w, h)
        frame = cv.resize(frame, (max(1, round(w*scale)), max(1, round(h*scale))),
                          interpolation=cv.INTER_AREA)
    ok, jpeg = cv.imencode(".jpg", frame, [cv.IMWRITE_JPEG_QUALITY, 90])
    return jpeg.tobytes() if ok else None


def _sample_put(out, item, halt, parent):
    """Preserve media order in the single slot, including EOF. A live feed never waits."""
    while not halt.is_set() and (parent is None or parent.is_alive()):
        try:
            out.put(item, timeout=.08)
            return True
        except Full:
            continue
    return False


def _latest(out, packet):
    """Drop an old item in this channel only, without waiting for a slow consumer."""
    try:
        out.put_nowait(packet)
    except Full:
        try:
            out.get_nowait()
            out.put_nowait(packet)
        except (Empty, Full):
            pass


class _Live:
    def __init__(self, ctx):
        self.wake = ctx.Event()
        self.desk = ctx.Value("I", 0, lock=False)  # Only the controller writes this request number.
        self.photos = ctx.Queue(maxsize=1)
        self.previews = ctx.Queue(maxsize=1)


def analysis_interval(facts, previous_phone, slow):
    if slow:
        return 2.
    # Check a new detection promptly. A phone left lying in view must not keep us at 2 Hz.
    return .5 if facts.phone and (facts.contact or not previous_phone) else 1.


def _analyze(model, pixels, tracking):
    return model.analyze(fit_bgr(model.cv, pixels), live=True, tracking=tracking)


def _live_camera(model, cap, out, halt, parent, show, live, slow, guard):
    """One reader, one inference in flight. Images and observations never evict each other."""
    due = preview_due = checked = time.monotonic()
    pending = previous = last = None
    failures = last_photo = 0
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="vision") as pool:
        while not halt.is_set() and (parent is None or parent.is_alive()):
            live.wake.clear()
            now = time.monotonic()
            if now-checked >= 5:
                if guard.blocked(now, system_sample()[0]):
                    return 4
                checked = now
            if pending and pending.done():
                facts = pending.result()
                interval = analysis_interval(facts, bool(previous and previous.phone),
                                             slow is not None and slow.is_set())
                rate = round(1/(at-last), 2) if last is not None and at > last else 0.
                _latest(out, Packet(at, facts, round((now-at)*1000), rate, interval=interval))
                previous, last, due, pending = facts, at, at+interval, None
            visible = show.is_set()
            request = live.desk.value
            photo = request and request != last_photo
            analyze = pending is None and now >= due
            preview = visible and now >= preview_due
            if not (photo or analyze or preview):
                deadline = min(checked+5, preview_due if visible else float("inf"),
                               due if pending is None else float("inf"))
                live.wake.wait(max(0., deadline-now))
                continue
            ok, pixels = cap.read()
            captured = time.monotonic()
            if halt.is_set():
                break
            if not ok or pixels is None:
                failures += 1
                _latest(out, Packet(captured, Frame("disconnected"), 0, 0.))
                if failures >= 4:
                    return 7
                halt.wait(.25)
                continue
            failures = 0
            if analyze:
                at = captured
                pending = pool.submit(_analyze, model, pixels, bool(previous and previous.contact))
                pending.add_done_callback(lambda _: live.wake.set())
            if photo and live.desk.value == request:
                last_photo = request
                jpeg = desk_jpeg(model.cv, pixels)
                _latest(live.photos, Packet(captured, None, 0, 0., desk=jpeg, desk_id=request))
                del jpeg
            if preview and show.is_set():
                png = preview_png(model.cv, pixels)
                _latest(live.previews, Packet(captured, None, 0, 0., preview=png))
                preview_due = max(preview_due+1/PREVIEW_HZ, captured+.8/PREVIEW_HZ)
                del png
            del pixels
    return 0


def _worker(mode, out, halt, views, status, slow=None):
    show, live = views
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
    guard = MemoryGuard()
    parent = mp.parent_process()
    try:
        first = system_sample()[0]
        if not guard.can_start(first):
            status.value = 4
            return
        if halt.is_set():
            return
        with Vision() as model:
            if halt.is_set():
                return
            perf = system_sample()[0]
            if guard.blocked(time.monotonic(), perf):
                status.value = 4
                return
            code = 6 if mode == "sample" else 2
            try:
                with capture(model.cv, mode) as cap:
                    if mode == "camera":
                        status.value = 1
                        code = 8
                        status.value = _live_camera(model, cap, out, halt, parent, show, live, slow, guard)
                        return
                    start = due = tick = time.monotonic()
                    count = index = 0
                    source_fps = cap.get(model.cv.CAP_PROP_FPS)
                    if not source_fps:
                        status.value = 6
                        return
                    status.value = 1
                    code = 8
                    while not halt.is_set() and (parent is None or parent.is_alive()):
                        if halt.wait(max(0., due-time.monotonic())):
                            break
                        # The public player uses media timestamps, complete inference and ordered delivery.
                        target = round(count * source_fps / 4)
                        while index < target and not halt.is_set():
                            if not cap.grab():
                                break
                            index += 1
                        media_time = index/source_fps
                        if halt.is_set():
                            break
                        ok, pixels = cap.read() if index >= target else (False, None)
                        at = time.monotonic()
                        index += 1
                        if halt.is_set():
                            break
                        if not ok or pixels is None:
                            if _sample_put(out, None, halt, parent):
                                status.value = 10
                            return
                        pixels = fit_bgr(model.cv, pixels)
                        facts = model.analyze(pixels)
                        png = preview_png(model.cv, pixels) if show.is_set() else None
                        del pixels
                        count += 1
                        now = time.monotonic()
                        if now-tick >= 5:
                            perf = system_sample()[0]
                            if guard.blocked(now, perf):
                                status.value = 4
                                return
                            tick = now
                        rate = round((count-1)/max(.001, at-start), 1) if count > 1 else 0.
                        packet = Packet(at, facts, round((now-at)*1000), rate, png, media_time)
                        if not _sample_put(out, packet, halt, parent):
                            return
                        del packet, png
                        due = max(due+.25, at+.2, now)
            except (OSError, ValueError, RuntimeError):
                status.value = code
    except (ImportError, ModuleNotFoundError):
        status.value = 5
    except (FileNotFoundError, ValueError):
        status.value = 3
    except Exception:
        status.value = 8
    finally:
        if halt.is_set():
            out.cancel_join_thread()
            if live:
                live.photos.cancel_join_thread()
                live.previews.cancel_join_thread()


class CameraFeed:
    """One slot per channel and a bounded shutdown for stuck drivers."""
    def __init__(self, mode, *, adaptive=False):
        if mode not in ("camera", "sample"):
            raise ValueError("无效的输入源")
        self.mode = mode
        ctx = mp.get_context("spawn")
        self.out = ctx.Queue(maxsize=1)
        self.halt = ctx.Event()
        self.show = ctx.Event()
        self.live = _Live(ctx) if mode == "camera" else None
        self.desk_id = 0
        self.status = ctx.Value("i", 0, lock=False)
        self.slow = ctx.Event() if adaptive and mode == "camera" else None
        args = (mode, self.out, self.halt, (self.show, self.live), self.status)
        self.process = ctx.Process(target=_worker, daemon=True,
                                   args=args + ((self.slow,) if self.slow is not None else ()))
        self.created = time.monotonic()
        self.last = None
        self.timeout = 4.
        self.process.start()

    def preview(self, enabled):
        if enabled:
            self.show.set()
        else:
            self.show.clear()
        if self.live:
            self.live.wake.set()

    def request_desk(self, enabled):
        if self.live:
            if enabled:
                self.desk_id += 1
                self.live.desk.value = self.desk_id
                self.live.wake.set()
            else:
                self.live.desk.value = 0

    def poll(self):
        try:
            packet = self.out.get_nowait()
            if self.mode == "sample" and packet is None:
                return None, 10
        except Empty:
            packet = None
        except (OSError, EOFError, ValueError):
            return None, 8
        now = time.monotonic()
        if packet is not None and (self.mode == "sample" or now-packet.at <= analysis_ttl(packet.interval)):
            self.last = now
            self.timeout = max(4., analysis_ttl(packet.interval)+1)
            return packet, 0
        if self.status.value > 1:
            return None, self.status.value
        if not self.process.is_alive():
            return None, 8
        if (now-self.last > self.timeout if self.last is not None else now-self.created > 16):
            return None, 9
        if self.live:
            # Rendering must never refresh the watchdog for a stalled detector.
            for channel in (self.live.photos, self.live.previews):
                try:
                    image = channel.get_nowait()
                except Empty:
                    continue
                except (OSError, EOFError, ValueError):
                    return None, 8
                if image.desk_id and image.desk_id != self.live.desk.value:
                    continue
                if now-image.at <= IMAGE_TTL:
                    return image, 0
        return None, 0

    def close(self):
        self.halt.set()
        self.show.clear()
        self.request_desk(False)
        if self.live:
            self.live.wake.set()
        self.process.join(timeout=.45)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=1)
        self.out.close()
        if self.live:
            self.live.photos.close()
            self.live.previews.close()
        if not self.process.is_alive():
            self.process.close()
