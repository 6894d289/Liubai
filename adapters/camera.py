"""Isolate native camera/MediaPipe calls. The public sample never falls back to a camera."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import file_digest
import multiprocessing as mp
import os
from queue import Empty, Full
import time

from adapters.vision import Frame, Vision, fit_bgr
from tools.baseline import sample as system_sample
from tools.vision_assets import DIR

SAMPLE = DIR.parent / "public" / "phone-usage.mp4"
SAMPLE_SHA = "cd517730eb1369a7e07cbe7e53880aaf281c28fa15d6b4d31ccb66891cea4037"
# Optional lossless copy of just the 45 inputs. Only the offline installer can write it.
SMALL_SAMPLE = SAMPLE.with_name("phone-usage-4hz.avi")
SMALL_SHA = "378a0b7a9bd35f48e3d6bc6e97d383e7be85a58ed4110951b3220e239222ea93"

MESSAGES = {
    2: "视频设备不可用，请检查 Windows 相机权限或其他程序的占用。",
    3: "模型缺失或校验失败，请运行 tools.vision_assets 检查。",
    4: "内存余量不足，视觉已停止。可稍后重试或使用手动报备。",
    5: "未能加载视觉组件，请使用项目的 start.cmd 并检查视觉依赖。",
    6: "公开样片缺失或校验失败。未打开摄像头。",
    7: "取帧中断，已停止感知。请检查设备后手动重开。",
    8: "视觉推理异常，已停止感知。可以继续手动报备。",
    9: "视觉进程超时，已停止感知。可以继续手动报备。",
}


@dataclass(frozen=True)
class Packet:
    at: float
    facts: Frame
    ms: int
    fps: float
    preview: bytes | None = None
    media_time: float | None = None


class MemoryGuard:
    """Startup is strict. Runtime confirms physical pressure on the next sample."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.since = None
        self.low_at = None

    @staticmethod
    def can_start(perf):
        return perf["available_mib"] >= 819.2 and perf["commit_pct"] <= 95

    @staticmethod
    def target_hz(perf):
        return 3.25 if perf["commit_pct"] >= 93.5 or perf["available_mib"] < 1200 else 4

    def blocked(self, now, perf):
        low = perf["available_mib"] < 819.2
        confirmed = low and self.low_at is not None and now > self.low_at
        self.low_at = now if low else None
        if perf["commit_pct"] <= 95:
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


def _sample_put(out, item, halt, parent):
    """Preserve media order in the single slot, including EOF. A live feed never waits."""
    while not halt.is_set() and (parent is None or parent.is_alive()):
        try:
            out.put(item, timeout=.08)
            return True
        except Full:
            continue
    return False


def _worker(mode, out, halt, show, status, slow=None):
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
            hz = guard.target_hz(perf) if mode == "camera" else 4
            code = 6 if mode == "sample" else 2
            try:
                with capture(model.cv, mode) as cap:
                    start = due = tick = time.monotonic()
                    rate = count = failures = index = 0
                    source_fps = cap.get(model.cv.CAP_PROP_FPS) if mode == "sample" else 0
                    if mode == "sample" and not source_fps:
                        status.value = 6
                        return
                    status.value = 1
                    code = 8
                    while not halt.is_set() and (parent is None or parent.is_alive()):
                        if halt.wait(max(0., due-time.monotonic())):
                            break
                        media_time = None
                        if mode == "sample":
                            # Use only this named video, without audio. Do not loop at EOF.
                            target = round(count * source_fps / 4)
                            while index < target and not halt.is_set():
                                if not cap.grab():
                                    break
                                index += 1
                            media_time = index/source_fps
                        if halt.is_set():
                            break
                        if mode == "sample" and index < target:
                            ok, pixels = False, None
                        else:
                            ok, pixels = cap.read()
                        at = time.monotonic()
                        index += 1
                        if halt.is_set():
                            break
                        if not ok or pixels is None:
                            if mode == "sample":
                                # EOF may not overtake a pending last frame in the queue feeder.
                                if _sample_put(out, None, halt, parent):
                                    status.value = 10
                                return
                            failures += 1
                            if failures >= 4:
                                status.value = 7
                                return
                            facts = Frame("disconnected")
                            png = None
                        else:
                            failures = 0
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
                            if mode == "camera":
                                hz = guard.target_hz(perf)
                            tick = now
                        rate = round((count-1)/max(.001, at-start), 1) if count > 1 else 0.
                        packet = Packet(at, facts, round((now-at)*1000), rate, png, media_time)
                        if mode == "sample":
                            if not _sample_put(out, packet, halt, parent):
                                return
                        elif not halt.is_set():
                            try:
                                out.put_nowait(packet)
                            except Full:
                                try:
                                    out.get_nowait()
                                    out.put_nowait(packet)
                                except (Empty, Full):
                                    pass
                        del packet, png
                        # Only the live Web feed opts into application-level load shedding.
                        rate_hz = 2. if mode == "camera" and slow is not None and slow.is_set() else hz
                        due = max(due+1/rate_hz, at+.8/rate_hz, now)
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


class CameraFeed:
    """Created only on user action. One-slot queue and a bounded shutdown for stuck drivers."""
    def __init__(self, mode, *, adaptive=False):
        if mode not in ("camera", "sample"):
            raise ValueError("无效的输入源")
        self.mode = mode
        ctx = mp.get_context("spawn")
        self.out = ctx.Queue(maxsize=1)
        self.halt = ctx.Event()
        self.show = ctx.Event()
        self.status = ctx.Value("i", 0, lock=False)
        self.slow = ctx.Event() if adaptive and mode == "camera" else None
        args = (mode, self.out, self.halt, self.show, self.status)
        self.process = ctx.Process(target=_worker, daemon=True,
                                   args=args + ((self.slow,) if self.slow is not None else ()))
        self.created = time.monotonic()
        self.last = None
        self.process.start()

    def preview(self, enabled):
        if enabled:
            self.show.set()
        else:
            self.show.clear()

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
        if packet is not None:
            self.last = now
            if self.mode == "sample" or now-packet.at <= 1.25:
                return packet, 0
        if self.status.value > 1:
            return None, self.status.value
        if not self.process.is_alive():
            return None, 8
        if (now-self.last > 4 if self.last is not None else now-self.created > 16):
            return None, 9
        return None, 0

    def close(self):
        self.halt.set()
        self.show.clear()
        self.process.join(timeout=.45)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=1)
        self.out.close()
        if not self.process.is_alive():
            self.process.close()
