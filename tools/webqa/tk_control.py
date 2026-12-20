"""Run the existing verified-still Tk benchmark with per-process counter projections."""
from __future__ import annotations

import time
from unittest.mock import patch

from tools import vision_window_check as tk_test
from tools.baseline import sample
from tools.camera_baseline import process_mib

_original = tk_test.snapshot


def split_snapshot(window, counts):
    # Same workload and clock boundaries, plus CPU accumulated by each process.
    row = _original(window, counts)
    row["backend_cpu_s"] = tk_test.process_seconds(-1)
    row["vision_cpu_s"] = (tk_test.process_seconds(window.sensors.feed.process.sentinel)
                           if window.sensors.feed else 0.)
    row["backend_private_mib"] = process_mib()["private_mib"]
    row["vision_private_mib"] = round(row["private_mib"] - row["backend_private_mib"], 2)
    row["sample_clock"] = row["at"]
    row["system_idle"], row["system_total"] = sample()[1:]
    # A main-loop idle dispatch, separate from capture to Tk paint.
    then=time.perf_counter()
    window.root.update_idletasks()
    row["idle_dispatch_ms"]=round((time.perf_counter()-then)*1000,4)
    return row


if __name__ == "__main__":
    with patch.object(tk_test, "snapshot", split_snapshot):
        tk_test.main()
