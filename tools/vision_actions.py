"""Offline stress test of the daily controller. No hardware, audio or persistent session."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
import time
from unittest.mock import Mock, patch

from adapters.camera import MemoryGuard, Packet
from adapters.vision import Vision
from app.sensors import Sensors
from coach import VERSION
from coach.intents import parse
from coach.notebook import Notebook
from coach.session import Session
from tools.baseline import sample
from tools.vision_check import MANIFEST, ROOT, clip_frames, image, verified
from tools.vision_eval import VisibleTime


EXTRA = json.loads((ROOT/"tests/fixtures/vision-actions.json").read_text(encoding="utf8"))


def compare(stream, *, dock=False):
    """Inject the same timestamped evidence before the daily session's camera event boundary."""
    with ExitStack() as stack:
        inputs = []
        for permit in (False, True):
            session = Session(Notebook(), simulated=False)
            stack.callback(session.book.close)
            session.start("虚构的报告", allow_once=False)
            if permit:
                session.command(parse("我在查资料").name)
            source = Sensors(session)
            stack.callback(source.close)
            source.feed = Mock(mode="camera")  # No driver is created or polled.
            source.begin(0.)
            if dock:
                source.tracker.cal.set_dock(.51, .81)
            inputs.append(source)

        visible = VisibleTime()
        counts, poses = Counter(), Counter()
        for at, facts in stream:
            visible.add(at, facts)
            packet = Packet(at, facts, 0, 4)
            for source in inputs:
                source.s.advance(at-source.s.now)
                if not source.consume(packet, at):
                    raise ValueError("rejected public packet")
            counts.update(hands=int(bool(facts.hands)), contact=int(facts.contact),
                          face=int(facts.faces == 1 and facts.quality == "ok"),
                          hand_and_face=int(bool(facts.hands and facts.faces == 1 and facts.quality == "ok")))
            poses[inputs[0].tracker.pose] += 1

        a, b = inputs
        assert a.frames and (a.frames, a.grip_frames, a.sightings) == (b.frames, b.grip_frames, b.sightings)
        assert all(not i.s.ignored and not i.s.recovered for i in inputs)

        def asks(item):
            return [round(row[0], 3) for row in item.s.prompts.values()]

        return dict(frames=a.frames, **counts, boxes=a.sightings, held_frames=a.grip_frames,
                    longest_held_s=round(a.longest_grip, 3), poses=poses, visibility=visible.result,
                    no_permit_s=asks(a), permitted_s=asks(b), last_phone=a.tracker.phone,
                    permit_remaining_s=round(b.s.phone_left, 2))


def evaluate(model):
    guard = MemoryGuard()
    last = 0.

    def infer(pixels):
        nonlocal last
        now = time.monotonic()
        if now - last >= 5:
            last = now
            if guard.blocked(now, sample()[0]):
                raise RuntimeError("memory guard")
        return model.analyze(pixels)

    hand = infer(image(model.cv, "right_hands.jpg"))
    held = infer(image(model.cv, "000000179112.jpg"))
    dock = infer(image(model.cv, "000000439773.jpg"))
    book = infer(image(model.cv, "000000551439.jpg"))

    def repeat(*parts):
        stream = (f for seconds, f in parts for _ in range(4*seconds))
        return compare(((i/4, f) for i, f in enumerate(stream)), dock=True)

    controls = dict(hands=repeat((6, hand)), held=repeat((124, held)),
                    static=repeat((15, dock)), book=repeat((15, book)),
                    returned=repeat((6, held), (5, dock)))
    assert hand.hands == 2 and not hand.faces and not hand.phone
    assert controls["hands"]["poses"] == {"covered": 24}
    assert controls["held"]["no_permit_s"] == [10] and controls["held"]["permitted_s"] == [120]
    assert controls["returned"]["last_phone"] == "dock" and not controls["returned"]["permit_remaining_s"]
    assert all(not row["no_permit_s"] and not row["permitted_s"]
               for name, row in controls.items() if name != "held")
    rows = {}
    for name, item in EXTRA.items():
        if name.endswith(".mp4"):
            row = compare((at, infer(pixels)) for at, pixels in clip_frames(model.cv, name))
            rows[name] = dict(group=item["group"], **row)
            print(name, row["frames"], row["boxes"], row["held_frames"], row["longest_held_s"], flush=True)
    return dict(version=VERSION, camera=False, windows_activity=False, mic=False, model_calls_minicpm=0,
                mode="offline daily controller, mock device, memory only", hand_fixture_detected=hand.hands,
                repeated_public_features_at_4hz=controls, full_videos_original_media_time_4hz=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("请指定新的结果文件。")
    if not MemoryGuard.can_start(sample()[0]):
        parser.error("内存余量不足。")
    with (patch.dict(MANIFEST, EXTRA),
          patch("app.sensors.CameraFeed", side_effect=AssertionError("live camera disabled")),
          patch("app.sensors.WindowsProbe", side_effect=AssertionError("activity disabled"))):
        for name in EXTRA:
            verified(name)
        started = datetime.now().astimezone().isoformat(timespec="seconds")
        with Vision() as model:
            result = evaluate(model)
        result.update(started=started, finished=datetime.now().astimezone().isoformat(timespec="seconds"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf8") as output:
        json.dump(result, output, indent=2, ensure_ascii=False)
        output.write("\n")


if __name__ == "__main__":
    main()
