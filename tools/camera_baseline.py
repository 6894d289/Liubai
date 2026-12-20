"""One explicit, bounded camera-only measurement. Run from repo root with -m.
Never stores, previews, classifies or sends frames. Does not touch any microphone.
"""
import argparse
import csv
import ctypes as ct
from ctypes import wintypes as w
from datetime import datetime
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

from .baseline import sample


class ProcessMemory(ct.Structure):
    _fields_ = ([('cb', w.DWORD), ('PageFaultCount', w.DWORD)] +
        [(key, ct.c_size_t) for key in
         'PeakWorkingSetSize WorkingSetSize QuotaPeakPagedPoolUsage QuotaPagedPoolUsage '
         'QuotaPeakNonPagedPoolUsage QuotaNonPagedPoolUsage PagefileUsage PeakPagefileUsage '
         'PrivateUsage PrivateWorkingSetSize'.split()] + [('SharedCommitUsage', ct.c_uint64)])


def process_mib(handle=-1):
    """Use this process or a handle to the specific child this program created."""
    p = ProcessMemory()
    p.cb = ct.sizeof(p)
    if not ct.windll.psapi.GetProcessMemoryInfo(ct.c_void_p(handle), ct.byref(p), p.cb):
        raise ct.WinError()
    return {k: round(getattr(p, a) / 1048576, 2) for k, a in (
        ('private_mib', 'PrivateUsage'), ('private_ws_mib', 'PrivateWorkingSetSize'),
        ('working_set_mib', 'WorkingSetSize'), ('peak_ws_mib', 'PeakWorkingSetSize'))}


def monitor(path: Path):
    os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
    import cv2
    cv2.setNumThreads(1)
    before, initial_idle, initial_total = sample()
    print("OpenCV", cv2.__version__, "system", before, "probe", process_mib(), flush=True)
    if before["available_mib"] < 819.2 or before["commit_pct"] > 95:
        print("Skipped before capture due to resource guard")
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="") as f:
        cap = None
        ok_count = errors = failures = 0
        prev_count = 0
        reason = "completed"
        writer = None
        begin = time.monotonic()
        deadline = begin + 299.8
        first = None
        next_sample = begin + 5
        prev_time = begin
        cpu_time = time.process_time()
        pressure = None
        reads = []
        try:
            cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(0, cv2.CAP_MSMF)
            if not cap.isOpened():
                print("No camera stream", flush=True)
                return 3
            print("Camera active, local metrics only.", cap.getBackendName(), flush=True)
            next_frame = time.monotonic()
            while True:
                time.sleep(max(0, min(next_frame, deadline) - time.monotonic()))
                t = time.monotonic()
                if t < deadline - 0.05:
                    ok, frame = cap.read()
                    valid = ok and frame is not None
                    del frame
                    reads.append((time.monotonic() - t) * 1000)
                    if valid:
                        first = first or time.monotonic()
                        ok_count += 1
                        failures = 0
                    else:
                        errors += 1
                        failures += 1
                    next_frame = max(next_frame + 0.25, time.monotonic() + 0.002)
                now = time.monotonic()
                last = now >= deadline - 0.05 or failures >= 12
                if failures >= 12:
                    reason = "read_errors"
                if now >= next_sample or last:
                    row, idle, total = sample()
                    row.update(process_mib())
                    dt = now - prev_time
                    row.update(local_time=datetime.now().astimezone().isoformat(timespec="seconds"),
                               elapsed_s=round(now-begin, 3), good=ok_count, failed=errors,
                               rate=round((ok_count-prev_count)/max(dt, 0.001), 3),
                               first_read_s=round(first-begin, 3) if first else "",
                               system_cpu_pct=round(100*(1-(idle-initial_idle)/max(1, total-initial_total)), 2),
                               process_cpu_pct=round(100*(time.process_time()-cpu_time)
                                                     /max(dt, 0.001)/(os.cpu_count() or 1), 3),
                               mean_read_ms=round(statistics.mean(reads), 2) if reads else "",
                               max_read_ms=round(max(reads), 2) if reads else "")
                    if writer is None:
                        writer = csv.DictWriter(f, fieldnames=row)
                        writer.writeheader()
                    writer.writerow(row)
                    f.flush()
                    if row["available_mib"] < 819.2 or row["commit_pct"] > 95:
                        pressure = pressure or now
                        if now - pressure >= 30:
                            reason = "resource_guard"
                            break
                    else:
                        pressure = None
                    next_sample += 5
                    initial_idle, initial_total = idle, total
                    prev_count, prev_time, cpu_time = ok_count, now, time.process_time()
                    reads.clear()
                    if last:
                        break
        finally:
            if cap is not None:
                cap.release()
                print("Camera released", not cap.isOpened(), "elapsed", round(time.monotonic()-begin, 3),
                      "good", ok_count, "failed", errors, "reason", reason, flush=True)
        return 0 if ok_count and reason == "completed" else 4


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--allow-one-local-camera-test", action="store_true")
    p.add_argument("--out", type=Path, default=Path("local/camera.csv"))
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    if not a.allow_one_local_camera_test or sys.platform != "win32":
        p.error("Explicit permission required on Windows. Camera not opened.")
    if a.out.exists():
        p.error("Log already exists. Choose a new output path. Camera not opened.")
    if a.worker:
        return monitor(a.out)
    # Independent watchdog stops a stalled driver even when native read() hangs.
    command = [sys.executable, "-X", "utf8", "-m", "tools.camera_baseline", *sys.argv[1:], "--worker"]
    with subprocess.Popen(command) as process:
        try:
            return process.wait(timeout=302)
        except subprocess.TimeoutExpired:
            print("Watchdog stopped unresponsive probe.", flush=True)
            return 5
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
