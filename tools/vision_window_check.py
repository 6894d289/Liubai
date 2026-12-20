"""Measure the Tk process and its one worker using only the verified public stills."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes as ct
from datetime import datetime
from functools import partial
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
from statistics import mean, quantiles
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
from unittest.mock import patch

from adapters import camera
from app.window import Window
from coach import VERSION
from tools.baseline import sample
from tools.camera_baseline import process_mib
from tools.vision_check import SCENES, image, verified


def forbidden(*args, **kwargs):
    raise AssertionError("Physical devices and activity probes are forbidden")


@contextmanager
def public_stills(counts, cv, mode):
    """Substitute for capture, with no device path, file picker, network or recording."""
    start, last, pixels = time.monotonic(), None, None

    def read():
        nonlocal last, pixels
        tick = (time.monotonic()-start) % 60
        name = next(name for cutoff, name in SCENES if tick < cutoff)
        if name != last:
            pixels = image(cv, name)
            last = name
        counts[0] += 1
        return True, pixels

    yield SimpleNamespace(read=read)


def public_worker(counts, requested, out, halt, show, status):
    # Spawn starts in a fresh interpreter. Keep the device block inside the child.
    if requested != "sample":
        raise ValueError("test input only")
    os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = "1"
    import cv2
    choose = camera.MemoryGuard.target_hz

    def record_target(perf):
        hz, now = choose(perf), time.monotonic()
        if hz < 4 and not counts[2]:
            counts[1] += 1
            counts[2] = now
        if hz == 4 and counts[2]:
            counts[3] += now-counts[2]
            counts[2] = 0
        counts[4] = hz
        return hz

    with (patch.object(cv2, "VideoCapture", forbidden),
          patch.object(camera, "capture", partial(public_stills, counts)),
          patch.object(camera.MemoryGuard, "target_hz", staticmethod(record_target))):
        # Exercise the normal timing and queue, with the only possible read() defined above.
        camera._worker("camera", out, halt, show, status)


def attach(window, counts):
    # Even without the substitution, the constructor can select only the public file.
    with patch.object(camera, "_worker", partial(public_worker, counts)):
        source = camera.CameraFeed("sample")
    source.mode = "camera"  # Route these fixtures through daily-session logic, never the driver.
    window.sensors.feed = source
    window.sensors.begin(time.monotonic())
    window.sensors.tracker.cal.set_dock(.51, .81)
    window.refresh_sensors()


def ac_line():
    # SYSTEM_POWER_STATUS has four BYTEs followed by two DWORDs. Keep the first BYTE only.
    info = (ct.c_ubyte * 12)()
    if ct.windll.kernel32.GetSystemPowerStatus(ct.byref(info)):
        return {0: "battery", 1: "AC"}.get(info[0], "unknown")
    return "unknown"


def process_seconds(handle):
    creation, end, kernel, user = (ct.c_uint64() for _ in range(4))
    if not ct.windll.kernel32.GetProcessTimes(ct.c_void_p(handle), ct.byref(creation),
            ct.byref(end), ct.byref(kernel), ct.byref(user)):
        raise ct.WinError()
    return (kernel.value + user.value) / 10_000_000.


def snapshot(w, counts):
    handles = [-1]
    if w.sensors.feed is not None:
        handles.append(w.sensors.feed.process.sentinel)
    mem = [process_mib(h) for h in handles]
    data = sample()[0]
    now = time.monotonic()
    return dict(at=now, processes=len(handles), power=ac_line(),
                private_ws_mib=round(sum(p["private_ws_mib"] for p in mem), 2),
                private_mib=round(sum(p["private_mib"] for p in mem), 2),
                tk_ws_mib=mem[0]["private_ws_mib"], worker_ws_mib=mem[-1]["private_ws_mib"] if len(mem)>1 else 0.,
                cpu_seconds=sum(process_seconds(h) for h in handles), frames=w.sensors.frames,
                source_reads=int(counts[0]), target_hz=counts[4] if len(handles)>1 else 0,
                reductions=int(counts[1]),
                reduced_s=round(counts[3]+(max(0., now-counts[2]) if counts[2] else 0.),3),
                available_mib=data["available_mib"], commit_pct=data["commit_pct"],
                committed_mib=data["commit_mib"], limit_mib=data["limit_mib"])


class MeteredWindow(Window):
    def tick(self):
        prev = self.sensors.frames
        prompted = len(self.s.prompts)
        super().tick()
        if self.sensors.frames > prev and self.sensors.last_packet is not None:
            self.delays.append(round(1000*(time.monotonic()-self.sensors.last_packet), 2))
            if len(self.s.prompts) > prompted:
                self.prompt_delays.append(self.delays[-1])
            self.preview_count += int(bool(self.sensor_panel and self.sensor_panel.image))

    def flash(self):
        pass  # No desktop notifications or focus queries in the benchmark.


def p95(values):
    return round(quantiles(values, n=20, method="inclusive")[18], 3) if len(values)>1 else (
        values[0] if values else None)


def run(w, quick):
    counts = mp.get_context("spawn").Array("d", 5, lock=False)
    guard = camera.MemoryGuard()
    phases = {}
    start = time.monotonic()
    result = dict(version=VERSION, mode="public Tk measurement", quick=quick,
                  input="verified public stills, SCENES repeated every minute",
                  started=datetime.now().astimezone().isoformat(timespec="seconds"),
                  camera=False, windows_activity=False, microphone=False, model_calls_minicpm=0,
                  other_applications="not collected", logical_processors=os.cpu_count(),
                  phases=phases, switches=[], reason="completed")
    w.delays, w.prompt_delays, w.preview_count, w.failures = [], [], 0, []
    w.root.report_callback_exception = lambda t, exc, tb: w.failures.append(exc)
    timer = tk.BooleanVar(w.root)

    def pump(until):
        delay = max(1, math.ceil(1000*(until-time.monotonic())))
        w.root.after(delay, timer.set, True)
        w.root.wait_variable(timer)
        if w.failures:
            raise w.failures[0]
        if w.sensors.last_status:
            raise InterruptedError("worker_status_"+str(w.sensors.last_status))

    def read():
        row = snapshot(w, counts)
        if guard.blocked(row["at"],row):
            raise InterruptedError("memory_guard")
        return row

    def switch(name, callback, *, wait_first=False):
        t = time.monotonic()
        points = [read()]
        callback()
        w.root.update_idletasks()
        points.append(read())
        if wait_first:
            while not w.sensors.frames:
                pump(time.monotonic()+.10)
                points.append(read())
                if time.monotonic()-t > 20:
                    raise InterruptedError("load_timeout")
        result["switches"].append(dict(name=name, at_s=round(t-start, 3),
            elapsed_ms=round((time.monotonic()-t)*1000, 1), samples=len(points),
            private_ws_peak_mib=max(p["private_ws_mib"] for p in points),
            private_after_mib=points[-1]["private_mib"], ws_after_mib=points[-1]["private_ws_mib"],
            target_hz_after=points[-1]["target_hz"], power=points[-1]["power"]))

    def measure(name, seconds):
        points = []
        prev = initial = read()
        base = prev["at"]
        old_prompts = len(w.s.prompts)
        w.delays.clear()
        w.prompt_delays.clear()
        w.preview_count = 0
        record = phases[name] = dict(planned_s=seconds, began_s=round(base-start, 3), samples=points)
        for step in range(5, seconds+1, 5):
            pump(base+step)
            row = snapshot(w, counts)
            dt = row["at"]-prev["at"]
            cpu = 100*(row["cpu_seconds"]-prev["cpu_seconds"])/dt/(os.cpu_count() or 1)
            item = {k:v for k,v in row.items() if k not in {"at","cpu_seconds"}}
            item.update(elapsed_s=round(row["at"]-base,3), cpu_pct=round(cpu,4),
                        fps=round((row["frames"]-prev["frames"])/dt,3))
            points.append(item)
            if guard.blocked(row["at"],row):
                raise InterruptedError("memory_guard")
            prev = row
            if step%60==0 or step==seconds:
                print(name,step,"s",row["frames"],"packets",row["available_mib"],"MiB available",flush=True)
        elapsed = prev["at"]-base
        cpu_values = [p["cpu_pct"] for p in points]
        frames = prev["frames"]-initial["frames"]
        record.update(elapsed_s=round(elapsed,3), power=sorted({p["power"] for p in points}),
              prompts=len(w.s.prompts)-old_prompts, frames=frames, previewed=w.preview_count,
              source_reads=prev["source_reads"]-initial["source_reads"],
              fps=round(frames/elapsed,3), capture_to_tk_ms_p95=p95(w.delays),
              prompt_from_capture_ms=list(w.prompt_delays), prompt_from_capture_ms_p95=p95(w.prompt_delays),
              cpu_mean_pct=round(mean(cpu_values),3), cpu_p95_pct=p95(cpu_values),
              cpu_max_60s_pct=round(max(mean(cpu_values[i-12:i]) for i in range(12,len(points)+1)),3)
                               if len(points)>=12 else None,
              peak_private_ws_mib=max(p["private_ws_mib"] for p in points),
              peak_private_mib=max(p["private_mib"] for p in points),
              max_commit_pct=max(p["commit_pct"] for p in points),
              min_available_mib=min(p["available_mib"] for p in points),
              reductions=prev["reductions"]-initial["reductions"],
              reduced_s=round(prev["reduced_s"]-initial["reduced_s"],3))

    def begin():
        w.task_text.set("虚构的报告")
        w.allow.set(False)
        w.buttons["begin"].invoke()
        assert w.s.running and not w.sensors.active

    def show():
        w.buttons["sensors"].invoke()
        w.buttons["toggle_preview"].invoke()
        assert w.sensor_panel.preview and w.sensors.feed.show.is_set()

    def release():
        w.buttons["back"].invoke()
        w.stop_devices()
        if counts[2]:
            counts[3] += time.monotonic()-counts[2]
            counts[2] = 0
        assert not w.sensors.active and w.s.running and not mp.active_children()

    try:
        switch("begin",begin)
        measure("idle", 5 if quick else 300)
        if not guard.can_start(sample()[0]):
            raise InterruptedError("memory_preflight")
        switch("start_public_worker",lambda:attach(w,counts),wait_first=True)
        assert not w.sensors.feed.show.is_set()
        measure("background", 15 if quick else 600)
        switch("open_preview",show)
        measure("preview", 5 if quick else 60)
        switch("close_inputs",release)
        measure("released", 5 if quick else 60)
    except InterruptedError as exc:
        result["reason"] = str(exc)
        result["stop_system"] = sample()[0]
    result.update(elapsed_s=round(time.monotonic()-start,3),
                  finished=datetime.now().astimezone().isoformat(timespec="seconds"),
                  prompts=[round(row[0],2) for row in w.s.prompts.values()],
                  reductions=int(counts[1]), reduced_s=round(counts[3],3),
                  recovered=len(w.s.recovered), errors=len(w.failures))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--quick",action="store_true",help="short wiring check, no budget verdict")
    args=p.parse_args()
    if args.out.exists():
        p.error("请指定新文件，保留已有记录。")
    for _, name in SCENES:
        verified(name)
    if not camera.MemoryGuard.can_start(sample()[0]):
        p.error("系统内存余量不足，未启动测试。")
    with (tempfile.TemporaryDirectory() as d,
          patch("app.sensors.CameraFeed", forbidden), patch("app.sensors.WindowsProbe", forbidden)):
        root=tk.Tk()
        root.withdraw()
        root.attributes("-alpha",0.0)
        w=MeteredWindow(root,Path(d))
        try:
            # Keep the test window withdrawn, including the actual preview widget.
            result=run(w,args.quick)
        finally:
            w.close()
        result["files_created"]=len(list(Path(d).iterdir()))
    args.out.parent.mkdir(exist_ok=True,parents=True)
    with args.out.open("x",encoding="utf8") as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        f.write("\n")
    print(result["reason"],"elapsed",result["elapsed_s"],"prompts",len(result["prompts"]),flush=True)
    if result["reason"]!="completed" or result["errors"] or result["files_created"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
