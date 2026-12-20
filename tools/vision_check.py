"""Offline D3 and D4 diagnostics. Only pinned public files are accepted, never a device."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from statistics import mean, quantiles
from tempfile import TemporaryDirectory
import time
from urllib.request import urlopen

from adapters.camera import MemoryGuard, SMALL_SAMPLE, SMALL_SHA, public_sample
from adapters.sources import REPLAY
from adapters.vision import Vision, fit_bgr
from coach import VERSION
from coach.sensing import Tracker
from tools.baseline import sample
from tools.camera_baseline import process_mib
from tools.replay import simulated


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT/"work"/"public"
MANIFEST = json.loads((ROOT/"tests"/"fixtures"/"vision-sources.json").read_text(encoding="utf8"))
COCO = "https://s3.amazonaws.com/images.cocodataset.org/val2017/"
SAMPLE = "phone-usage.mp4"
SCENES = [(8, "portrait.jpg"), (14, "000000099182.jpg"), (20, "000000166478.jpg"),
          (24, "000000287527.jpg"), (34, "000000551439.jpg"), (40, "000000439773.jpg"),
          (54, "000000179112.jpg"), (60, "000000439773.jpg")]


def verified(name, fetch=False):
    row = MANIFEST[name]
    path = PUBLIC/name
    if not path.exists() and fetch:
        url = COCO+name if "license_id" in row else row["source"]
        if not url.startswith(("https://s3.amazonaws.com/images.cocodataset.org/val2017/",
                               "https://storage.googleapis.com/mediapipe-assets/",
                               "https://raw.githubusercontent.com/")):
            raise ValueError("Unexpected public source")
        with urlopen(url, timeout=90) as response:
            data = response.read(60_000_000)
        if sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(name)
        PUBLIC.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as fp:
            fp.write(data)
    with path.open("rb") as fp:
        if file_digest(fp, "sha256").hexdigest() != row["sha256"]:
            raise ValueError(name)
    return path


def image(cv, name):
    if name not in MANIFEST or not name.endswith(".jpg"):
        raise ValueError("public image required")
    data = cv.imread(str(verified(name)))
    if data is None:
        raise ValueError("cannot decode "+name)
    return data


def clip_frames(cv, name):
    if name not in MANIFEST or not name.endswith(".mp4"):
        raise ValueError("public video required")
    cap = cv.VideoCapture(str(verified(name)), cv.CAP_FFMPEG, [cv.CAP_PROP_N_THREADS, 2])
    try:
        fps = cap.get(cv.CAP_PROP_FPS)
        if not cap.isOpened() or not fps:
            raise ValueError(name)
        frame = idx = 0
        while cap.grab():
            if frame >= round(idx*fps/4):
                ok, pix = cap.retrieve()
                if not ok:
                    raise ValueError(name)
                # A fixed public demo contains a webcam panel inside its UI.
                # Only its prerecorded panel is relevant. No screen capture.
                if "roi_xywh" in MANIFEST[name]:
                    x, y, w, h = MANIFEST[name]["roi_xywh"]
                    pix = pix[y:y+h, x:x+w].copy()
                pix = fit_bgr(cv, pix)
                yield frame/fps, pix
                idx += 1
            frame += 1
    finally:
        cap.release()


def prepare_public_sample():
    """Offline setup only. The input is the single hash-pinned public 4K clip."""
    if public_sample() == SMALL_SAMPLE:
        return True
    if not MemoryGuard.can_start(sample()[0]):
        return False
    import cv2
    cv2.setNumThreads(1)
    guard = MemoryGuard()
    with TemporaryDirectory(dir=PUBLIC) as folder:
        output = Path(folder) / SMALL_SAMPLE.name
        writer = cv2.VideoWriter(str(output), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"FFV1"),
                                 4, (768, 432))
        try:
            if not writer.isOpened():
                return False
            for i, (at, pixels) in enumerate(clip_frames(cv2, SAMPLE)):
                if at != i/4 or pixels.shape != (432, 768, 3):
                    raise ValueError("Unexpected public sample format")
                if i % 8 == 0 and guard.blocked(time.monotonic(), sample()[0]):
                    return False
                writer.write(pixels)
        finally:
            writer.release()
        with output.open("rb") as f:
            if file_digest(f, "sha256").hexdigest() != SMALL_SHA:
                return False
        output.rename(SMALL_SAMPLE)
    return True


def apply(s, tracker, facts, at):
    s.advance(at-s.now)
    cues = tracker.process(facts, at)
    for cue in cues:
        event = REPLAY.make(s, cue.kind, duration=cue.duration, signals=cue.signals, quality=cue.quality)
        s.observe(event)
    return cues


def clock_test(model, seconds, fps):
    """Decode public stills on scene changes and infer each tick in real time."""
    guard = MemoryGuard()
    perf, idle0, total0 = sample()
    if not guard.can_start(perf):
        raise RuntimeError("Preflight memory guard")
    s = simulated(False)
    tracker = Tracker()
    tracker.cal.set_dock(.51, .81)
    for _, name in SCENES:
        verified(name)
    rows, costs = [], []
    seen_poses, phone_states = Counter(), Counter()
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    start = prev = due = time.monotonic()
    cpu0 = time.process_time()
    n = last = 0
    prev_scene = None
    reason = "completed"
    while True:
        time.sleep(max(0, min(due, start+seconds)-time.monotonic()))
        t = time.monotonic()
        elapsed = t-start
        if elapsed < seconds:
            current = next(name for cutoff, name in SCENES if elapsed % 60 < cutoff)
            if current != prev_scene:
                pix = image(model.cv, current)
                prev_scene = current
            facts = model.analyze(pix)
            apply(s, tracker, facts, elapsed)
            costs.append(1000*(time.monotonic()-t))
            seen_poses[tracker.pose] += 1
            phone_states[tracker.phone] += 1
            n += 1
            due = max(t+.8/fps, due+1/fps, time.monotonic())
        now = time.monotonic()
        done = now-start >= seconds
        if now-start >= (len(rows)+1)*5 or done:
            p, idle, total = sample()
            cpu = time.process_time()
            duration = max(.001, now-prev)
            rows.append(dict(elapsed=round(now-start, 3), frames=n,
                fps=round((n-last)/duration, 3), cpu_pct=round(100*(cpu-cpu0)/duration/(os.cpu_count() or 1), 3),
                system_cpu_pct=round(100*(1-(idle-idle0)/max(1,total-total0)), 2),
                commit_pct=p["commit_pct"], committed_mib=p["commit_mib"],
                available_mib=p["available_mib"], **process_mib()))
            if guard.blocked(now, p):
                reason = "memory_guard"
                break
            prev, last, cpu0, idle0, total0 = now, n, cpu, idle, total
            if len(rows)%12 == 0:
                print(f"{now-start:.1f}s  {n} frames  {p['commit_pct']}% commit", flush=True)
        if done:
            break
    duration = time.monotonic()-start
    result = dict(version=VERSION, start=stamp, end=datetime.now().astimezone().isoformat(timespec="seconds"),
        input="repeated_public_stills", clock="real_monotonic", camera=False, windows_activity=False,
        mic=False, models=f"MediaPipe face, hand, {model.detector_label}", simulated_session=True,
        requested_seconds=seconds, target_fps=fps, elapsed_s=round(duration, 3), reason=reason,
        frames=n, average_fps=round(n/duration, 3),
        processing_ms=dict(mean=round(mean(costs), 1), p95=round(quantiles(costs,n=20)[18],1),
                           maximum=round(max(costs), 1)),
        poses=seen_poses, phone=phone_states, prompts=len(s.prompts),
        prompt_times=[round(row[0],2) for row in s.prompts.values()],
        metrics={key:dict(min=min(vals), mean=round(mean(vals), 3), max=max(vals))
                 for key in rows[0] if key not in ("elapsed", "frames")
                 for vals in [[row[key] for row in rows]]}, samples=rows)
    s.book.close()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["fetch", "fetch-sample", "soak", "evaluate"])
    p.add_argument("--out", type=Path)
    p.add_argument("--skip-generated", action="store_true",
                   help="evaluate only the public stills and real clips; omit generated clips")
    p.add_argument("--seconds", type=int, default=600, choices=range(5, 601), metavar="5..600")
    p.add_argument("--fps", type=float, default=4, choices=[3, 3.25, 3.5, 4], help="soak only")
    args = p.parse_args()
    if args.skip_generated and args.action != "evaluate":
        p.error("--skip-generated 仅适用于 evaluate")
    if args.action.startswith("fetch"):
        for name in [SAMPLE] if args.action == "fetch-sample" else MANIFEST:
            verified(name, fetch=True)
        print("已核对公开测试文件。")
        if args.action == "fetch-sample":
            print("已校验无损试播文件。" if prepare_public_sample() else "未生成无损试播文件，将使用校验过的原片。")
        return
    if args.out and args.out.exists():
        p.error("请指定新文件，保留已有结果")
    if not MemoryGuard.can_start(sample()[0]):
        p.error("当前内存余量不足，未加载视觉模型。请稍后重试。")
    with Vision() as model:
        if args.action == "soak":
            result = clock_test(model, args.seconds, args.fps)
        else:
            from tools.vision_eval import evaluate
            result = evaluate(model, include_generated=not args.skip_generated)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k not in {"samples", "details"}},
                     ensure_ascii=False, indent=2))
    if result.get("reason","completed") != "completed" or result.get("failures"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
