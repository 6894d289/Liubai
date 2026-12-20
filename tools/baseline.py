"""Local resource sample. No camera, microphone, network, UI titles or input contents."""
import argparse
import csv
import ctypes as ct
from ctypes import wintypes as w
from datetime import datetime
from pathlib import Path
from statistics import mean
import sys
import time


class PerformanceInfo(ct.Structure):
    _fields_ = ([("cb", w.DWORD)] + [(key, ct.c_size_t) for key in
        "CommitTotal CommitLimit CommitPeak PhysicalTotal PhysicalAvailable SystemCache "
        "KernelTotal KernelPaged KernelNonpaged PageSize".split()]
        + [(key, w.DWORD) for key in "HandleCount ProcessCount ThreadCount".split()])


def sample():
    perf = PerformanceInfo()
    perf.cb = ct.sizeof(perf)
    if not ct.windll.psapi.GetPerformanceInfo(ct.byref(perf), perf.cb):
        raise ct.WinError()
    idle, kernel, user = (ct.c_ulonglong() for _ in range(3))
    if not ct.windll.kernel32.GetSystemTimes(ct.byref(idle), ct.byref(kernel), ct.byref(user)):
        raise ct.WinError()
    scale = perf.PageSize / 1048576
    values = dict(physical_mib=round(perf.PhysicalTotal * scale, 1),
                  available_mib=round(perf.PhysicalAvailable * scale, 1),
                  commit_mib=round(perf.CommitTotal * scale, 1),
                  limit_mib=round(perf.CommitLimit * scale, 1),
                  commit_pct=round(100 * perf.CommitTotal / perf.CommitLimit, 2))
    return values, idle.value, kernel.value + user.value


def log(seconds, interval, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    tick = 0
    prev = None
    with path.open("w", encoding="utf-8", newline="") as f:
        while True:
            time.sleep(max(0, start + tick - time.monotonic()))
            row, idle, total = sample()
            row["elapsed_s"] = round(time.monotonic() - start, 2)
            row["local_time"] = datetime.now().astimezone().isoformat(timespec="seconds")
            row["cpu_pct"] = ""
            if prev and total > prev[1]:
                row["cpu_pct"] = round(100 * (1 - (idle - prev[0]) / (total - prev[1])), 2)
            if prev is None:
                writer = csv.DictWriter(f, fieldnames=row)
                writer.writeheader()
            prev = idle, total
            writer.writerow(row)
            f.flush()
            if tick >= seconds:
                break
            tick = min(seconds, tick + interval)
    return summary(path)


def summary(path):
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    print(rows[0]["local_time"], rows[-1]["local_time"], "n =", len(rows))
    for field in ("available_mib", "commit_mib", "limit_mib", "commit_pct", "cpu_pct"):
        seq = [float(row[field]) for row in rows if row[field]]
        if seq:
            print(field, "min / mean / max", min(seq), round(mean(seq), 2), max(seq))
    for field, limit in (("commit_pct", 95), ("available_mib", 819.2)):
        since, longest = None, 0
        for row in rows:
            at, x = float(row["elapsed_s"]), float(row[field])
            if (x > limit if field == "commit_pct" else x < limit):
                since = at if since is None else since
                longest = max(longest, at - since)
            else:
                since = None
        print(field, "longest sampled excursion (s)", round(longest, 2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seconds", type=int, default=300)
    p.add_argument("--interval", type=int, default=5)
    p.add_argument("--out", type=Path, default=Path("local/baseline.csv"))
    p.add_argument("--read", type=Path)
    a = p.parse_args()
    if a.read:
        summary(a.read)
    elif sys.platform != "win32" or a.seconds < 1 or a.interval < 1:
        p.error("Windows and positive interval/duration required")
    else:
        log(a.seconds, a.interval, a.out)
