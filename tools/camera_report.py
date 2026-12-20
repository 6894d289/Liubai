"""Summarize only numeric camera probe data."""
import argparse
import csv
from pathlib import Path
from statistics import mean


def summarize(path):
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("missing samples")
    last = rows[-1]
    values = {}
    for key in ("available_mib", "commit_mib", "commit_pct", "system_cpu_pct",
                "process_cpu_pct", "private_ws_mib", "private_mib", "working_set_mib",
                "peak_ws_mib", "mean_read_ms", "max_read_ms"):
        series = [float(row[key]) for row in rows if row[key]]
        if series:
            values[key] = [round(v, 3) for v in (min(series), mean(series), max(series))]
    return dict(n=len(rows), seconds=float(last["elapsed_s"]), good=int(last["good"]),
                failed=int(last["failed"]), first_read_s=last["first_read_s"],
                effective_fps=round(int(last["good"])/float(last["elapsed_s"]), 3),
                last=last["local_time"], min_mean_max=values)


if __name__ == "__main__":
    import json
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path)
    print(json.dumps(summarize(p.parse_args().path), indent=2))
