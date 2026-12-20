"""Public image/clip checks and separate, time-controlled feature replays for D3/D4."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from statistics import mean, quantiles
import time

from adapters.camera import MemoryGuard
from coach import VERSION
from coach.intents import parse
from coach.sensing import Tracker
from tools.baseline import sample
from tools.replay import simulated
from tools.vision_check import MANIFEST, apply, clip_frames, image


class VisibleTime:
    """AuraGuard visibility rule on the same detector outputs. No UI, no upstream code."""
    def __init__(self):
        self.first = self.last = None
        self.lit = set()
        self.result = {"5s": [], "10s": [], "unknown_frames": 0, "gaps": 0}

    def add(self, at, frame):
        if self.last is not None:
            if at <= self.last:
                raise ValueError("public replay timestamps must increase")
            if at-self.last > .8:
                self.first = None
                self.result["gaps"] += 1
        self.last = at
        if frame is None or frame.quality != "ok":
            self.result["unknown_frames"] += 1
            self.first = None
        elif frame.phone is None:
            self.first = None
        elif self.first is None:
            self.first = at
            self.lit.clear()
        else:
            for threshold in (5, 10):
                if at-self.first >= threshold and threshold not in self.lit:
                    self.result[f"{threshold}s"].append(round(at, 3))
                    self.lit.add(threshold)


def overlap(box, shape, xywh):
    """Compare the selected prediction with a COCO box in original pixel coordinates."""
    if not box:
        return 0.
    h, w = shape[:2]
    x, y, width, height = xywh
    a, b, c, d = box.x*w, box.y*h, box.w*w, box.h*h
    inter = max(0, min(x+width, a+c)-max(x, a))*max(0, min(y+height, b+d)-max(y, b))
    return inter / max(1e-9, width*height+c*d-inter)


def levels(costs):
    return {"mean_ms": round(mean(costs), 1), "p95_ms": round(quantiles(costs, n=20)[18], 1)}


def controlled(stills):
    """Repeat already-inferred features on a virtual clock. Not video or human trials."""
    def case(segments, permit=False):
        s = simulated(False)
        if permit:
            intent = parse("我在查资料")
            if not intent or intent.name != "allow":
                raise AssertionError("permit command not recognized")
            s.command(intent.name)
        tracker = Tracker()
        tracker.cal.set_dock(.51, .81)
        visibility = VisibleTime()
        counts = Counter()
        tick = 0
        for seconds, name in segments:
            for _ in range(round(4*seconds)):
                visibility.add(tick/4, stills[name])
                cues = apply(s, tracker, stills[name], tick/4)
                counts.update(c.kind for c in cues)
                tick += 1
        result = dict(seconds=tick/4, permission=permit, segments=segments,
                      visibility=visibility.result, events=counts, final_pose=tracker.pose, final_phone=tracker.phone,
                      prompts=[row[0] for row in s.prompts.values()], recovered=len(s.recovered),
                      permit_active=s.phone_until is not None and s.phone_left>0)
        s.book.close()
        return result

    front, low, side = "portrait.jpg", "000000099182.jpg", "000000166478.jpg"
    grip, dock, book = "000000179112.jpg", "000000439773.jpg", "000000551439.jpg"
    crowd, desk = "000000287527.jpg", "000000182202.jpg"
    rows = {
        "T01-poses": case([(3,front), (4,low), (4,side), (3,front)]),
        "T01-hands": case([(6,"000000325838.jpg")]),
        "T02-multiple": case([(12,crowd)]),
        "T02-phone_no_face": case([(12,desk)]),
        "T02-static": case([(15,dock)]),
        "T02-book": case([(15,book)]),
        "T02-short_return": case([(2,grip), (3,dock)]),
        "T02-short_out": case([(2,grip), (12,front)]),
        "T02-missed_frame": case([(4,dock), (.25,front), (4,dock)]),
        "T03-no": case([(124,grip)]),
        "T03-yes": case([(124,grip)],True),
        "T03-return": case([(6,grip), (4,dock), (115,front)],True),
        "T03-lost": case([(6,grip), (3,crowd), (5,front)],True),
    }
    checks = {
        "D3_head": all(rows["T01-poses"]["events"][k] for k in ("present","head_down","head_turn","facing_screen")),
        "D3_hands_no_face": (stills["000000325838.jpg"].hands > 0
                             and not stills["000000325838.jpg"].faces
                             and rows["T01-hands"]["final_pose"] == "covered"
                             and not rows["T01-hands"]["events"]["away"]),
        "D3_multiple": rows["T02-multiple"]["final_pose"] == "multiple",
        "D3_obscured": rows["T02-phone_no_face"]["final_pose"] == "covered",
        "D4_dock": rows["T02-static"]["events"]["phone_on_desk"] == 1,
        "D4_book": rows["T02-book"]["events"]["book"] == 1,
        "D4_short": rows["T02-short_return"]["events"]["phone_down"] == 1,
        "visibility_static": all(rows["T02-static"]["visibility"][f"{t}s"] == [t] for t in (5, 10)),
        "visibility_short_or_gap": not any(rows[k]["visibility"][t] for t in ("5s","10s")
                                           for k in ("T02-missed_frame","T02-short_out")),
        "D4_return": (rows["T03-return"]["events"]["phone_down"] == 1
                      and not rows["T03-return"]["permit_active"]),
        "D4_lost": (rows["T03-lost"]["events"]["phone_down"] == 0
                     and rows["T03-lost"]["permit_active"]),
        "D4_no_automatic_recovery": not any(row["recovered"] for row in rows.values()),
        "T03_no": rows["T03-no"]["prompts"] == [10],
        "T03_yes": rows["T03-yes"]["prompts"] == [120],
        "quiet_others": not any(row["prompts"] for key, row in rows.items() if key not in ("T03-no", "T03-yes")),
    }
    return rows, checks


def evaluate(model, *, include_generated=True):
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    guard = MemoryGuard()
    last = 0.

    def infer(pixels, enabled=True):
        nonlocal last
        t = time.monotonic()
        if t-last >= 5:
            last = t
            if guard.blocked(t, sample()[0]):
                raise RuntimeError("Memory guard stopped public evaluation")
        t = time.monotonic()
        facts = model.analyze(pixels, local_check=enabled)
        return facts, 1000*(time.monotonic()-t)

    stills, details = {}, {}
    groups = defaultdict(Counter)
    costs = []
    for name, row in MANIFEST.items():
        if not name.endswith(".jpg"):
            continue
        pix = image(model.cv, name)
        f, ms = infer(pix)
        costs.append(ms)
        stills[name] = f
        gt = row.get("phone_xywh_px", [])
        iou = max((overlap(f.phone, pix.shape, b) for b in gt), default=0.)
        t = Tracker()
        # An independent static test of whether a pose could generate a candidate.
        for i in range(5):
            t.process(f, i/4)
        counts = groups[row["subset"]]
        counts.update(images=1, positive_images=int(bool(gt)), boxes=int(bool(f.phone)),
                      matched_at_50=int(iou >= .5), contact=int(f.contact),
                      candidate_if_repeated=int(t.phone == "held"), book=int(f.book),
                      multiple=int(t.pose=="multiple"), no_clear_face=int(t.pose=="covered"))
        details[name] = dict(subset=row["subset"], pose=t.pose, faces=f.faces, hands=f.hands,
                             has_phone=bool(f.phone), contact=f.contact, ambiguity=f.ambiguous,
                             phone_if_repeated=t.phone, book=f.book, local_check=f.local_check,
                             iou=round(iou, 4) if "license_id" in row else None)
        del pix
    rows, checks = controlled(stills)
    print("Public stills complete", len(stills), flush=True)
    clips, generated = {}, {}
    for name in MANIFEST:
        if not name.endswith(".mp4"):
            continue
        artificial = MANIFEST[name]["subset"] == "generated"
        if artificial and not include_generated:
            continue
        modes = ("with_hand_crop",) if artificial else ("full", "with_hand_crop")
        states = {key:(simulated(), Tracker(), Counter(), Counter(), [], []) for key in modes}
        cue_times = {key:defaultdict(list) for key in modes}
        timers = {key:VisibleTime() for key in modes}
        shared = 0
        for at, pix in clip_frames(model.cv, name):
            enhanced = infer(pix)
            # When the crop never ran, the full-frame calculation is identical.
            # Reuse the exact result, but always run separate trackers and clocks.
            if artificial:
                variants = (enhanced,)
            elif enhanced[0].local_check:
                original = infer(pix, False)
                variants = (original, enhanced)
            else:
                variants = (enhanced, enhanced)
                shared += 1
            for key, (f, ms) in zip(modes, variants):
                s, tracker, counts, poses, latency, times = states[key]
                timers[key].add(at, f)
                latency.append(ms)
                cues = apply(s, tracker, f, at)
                counts.update(frames=1, boxes=int(bool(f.phone)), contact=int(f.contact),
                              cropped=int(f.local_check), held_frames=int(tracker.phone=="held"),
                              hand_frames=int(bool(f.hands)), bilateral_closure_frames=int(f.closed))
                poses.update([tracker.pose])
                for cue in cues:
                    if cue.kind == "phone_held":
                        times.append([round(at, 3), round(cue.duration, 3)])
                    elif cue.kind in {"unknown","head_down","head_turn","book","phone_lost","eyes_closed","nod"}:
                        cue_times[key][cue.kind].append(round(at,3))
            del pix
        results = {}
        for key, (s, tracker, counts, poses, latency, times) in states.items():
            results[key] = dict(**counts, **levels(latency), poses=poses, events=len(times),
                                    shared_full_frame_computations=shared,
                                    max_emitted_hold_s=max([t[1] for t in times] or [0]),
                                    held_at_and_duration_s=times, cue_times=cue_times[key],
                                    visibility=timers[key].result, prompts=len(s.prompts))
            s.book.close()
        if artificial:
            generated[name] = results["with_hand_crop"]
        else:
            clips[name] = results
        print("Public clip complete", name, flush=True)
    checks["D4_video_candidate"] = bool(clips["phone-usage.mp4"]["with_hand_crop"]["events"])
    grips = clips["phone-usage.mp4"]["with_hand_crop"]["held_at_and_duration_s"]
    checks["D4_before_and_after_occlusion"] = (any(at < 2 for at, _ in grips)
                                               and any(at > 5 for at, _ in grips))
    folded = clips["focus-desk.mp4"]["with_hand_crop"]["held_at_and_duration_s"]
    checks["D4_book_closing_at_5s"] = not any(at < 8 for at, _ in folded)
    checks["D4_raised_phone_after_book"] = any(20 <= at < 24 for at, _ in folded)
    checks["D3_unclear_in_video"] = any(clip["with_hand_crop"]["poses"]["covered"] for clip in clips.values())
    checks["no_static_book_holds"] = not groups["book"]["candidate_if_repeated"]
    return dict(version=VERSION, started=started, finished=datetime.now().astimezone().isoformat(timespec="seconds"),
                camera=False, windows_activity=False, mic=False, models=f"MediaPipe face, hand, {model.detector_label}",
                images=groups, image_latency=levels(costs), clips_4hz_media_time=clips,
                separate_ai_generated_4hz=generated, generated_requested=include_generated,
                model_calls_minicpm=0, controlled_clock="repeated public image features at 4 Hz",
                clip_clock="original sampled timestamps, independent policy runs",
                repeated_features_virtual_clock=rows, checks=checks,
                failures=[k for k, ok in checks.items() if not ok], details=details)
