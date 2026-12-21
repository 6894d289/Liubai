"""D5 controlled replay. Offline unless the owner confirms today's offer and synthetic text."""
from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from adapters.map_api import FreeTextClient, TZ, phone_body
from adapters.minicpm import REVIEW_SECONDS, PhoneContext
from adapters.sources import REPLAY
from adapters.vision import Box, Frame
from app.web.models import ModelChannel, ModelProvider
from coach import VERSION
from coach.intents import parse
from coach.notebook import Notebook
from coach.sensing import Tracker
from coach.session import Session
from tools.vision_eval import VisibleTime

ROOT = Path(__file__).resolve().parents[1]
TASK = "核对示例报告"
FACE = Frame(faces=1, people=1, pose=(1, 5))
HOLD = replace(FACE, hands=1, phone=Box(.3, .2, .12, .24), contact=True, upright=True)
DESK = replace(FACE, phone=Box(.40, .78, .19, .09))
# Expectations and future frames never enter the model input. A pair shares the same frames.
PAIRS = (
    ("这次查单位，给我两分钟", "上次查单位用了两分钟，这次照常提醒"),
    ("这次拿手机查表，先等两分钟", "下次拿手机查表再等，这次照常问"),
    ("这次可以查资料", "这次查资料也照常问我"),
)
TARGETS = (("表 2", "表 3"), ("公式 8", "公式 7"), ("实验记录", "购物清单"))
CASES = {f"S{i+1}{j+1}": (text, ("wait", "ask")[j])
         for i, pair in enumerate(PAIRS) for j, text in enumerate(pair)}
for i, (target, other) in enumerate(TARGETS, 1):
    for j in (1, 2):
        CASES[f"V{i}{j}"] = (f"对准{target}时保持安静，对准其他材料满十秒就问我一次。",
                             "wait" if j == 1 else "ask")

ONLINE = (("S21", True), ("S11", False), ("S12", False))


def experiment(text, segments=((15, HOLD),), *, provider=None, shadow=False):
    """4 Hz virtual observations. Freeze the virtual clock for bounded real I/O at decision time."""
    s = Session(Notebook(), simulated=True)
    tracker, baseline, wake = Tracker(), VisibleTime(), threading.Event()
    tracker.cal.set_dock(.51, .81)
    channel = ModelChannel(provider, wake)
    s.start(TASK, allow_once=False)
    intent = parse(text)
    if intent:
        if intent.name != "allow":
            raise ValueError("unsupported fixture")
        s.command(intent.name)
    if provider and not channel.arm_phone(s, PhoneContext(TASK, text, shadow), approved=True):
        raise RuntimeError("review not armed")
    tick = 0
    try:
        for seconds, frame in segments:
            for _ in range(round(4*seconds)):
                at = tick/4
                baseline.add(at, frame)
                s.advance(at-s.now)
                for n, cue in enumerate(tracker.process(frame, at)):
                    s.observe(REPLAY.make(s, cue.kind, event_id=f"t{tick}c{n}",
                                          signals=cue.signals, duration=cue.duration, quality=cue.quality))
                if provider:
                    channel.update(s, "fixture", time.monotonic())
                    if channel.active:
                        wake.wait(REVIEW_SECONDS)
                        channel.poll(s, "fixture", time.monotonic())
                tick += 1
        result = dict(intent=intent.name if intent else None, frames=tick,
                      visibility=baseline.result, prompts=[v[0] for v in s.prompts.values()],
                      model_calls=s.model_calls, permit_left=s.phone_left)
        if provider:
            if len(channel.records) != 1:
                raise RuntimeError("expected one review per fixture")
            eid, review = next(iter(channel.records.items()))
            event = next(r.observation for r in s.entries if r.observation.event_id == eid)
            result.update(event_id=eid, at=event.at, duration=event.duration,
                          signals=event.signals, review=review,
                          decisions=[dict(action=r.decision.action, reason=r.decision.reason,
                                          basis=r.decision.basis, evidence=r.decision.evidence,
                                          level=r.execution.level)
                                     for r in s.entries if eid in r.decision.evidence])
        return result
    finally:
        channel.cancel(s)
        s.book.close()


def offline():
    cases = {
        "T02_desk": experiment("", ((15, DESK),)),
        "T02_short": experiment("", ((2, HOLD), (13, FACE))),
        "T02_gap": experiment("", ((4, DESK), (.25, FACE), (4, DESK))),
        "T03_no": experiment("", ((124, HOLD),)),
        "T03_allowed": experiment("我在查资料", ((15, HOLD),)),
        "T03_expired": experiment("我在查资料", ((124, HOLD),)),
        "T03_return": experiment("我在查资料", ((6, HOLD), (4, DESK), (115, FACE))),
    }
    for name, row in cases.items():
        expected = {"T03_no": [10], "T03_expired": [120]}.get(name, [])
        if row["prompts"] != expected or row["model_calls"]:
            raise AssertionError(name)
        if name.startswith("T02"):
            for n in (5, 10):
                if row["visibility"][f"{n}s"] != ([n] if name == "T02_desk" else []):
                    raise AssertionError(name)
    if cases["T03_return"]["permit_left"] or not cases["T03_allowed"]["permit_left"]:
        raise AssertionError("T03 permission lifetime")
    rules = {}
    for name, (text, expected) in CASES.items():
        row = experiment(text)
        rules[name] = dict(expected=expected, final="ask" if row["prompts"] else "wait", **row)
    return dict(version=VERSION, time=datetime.now(TZ).isoformat(timespec="seconds"),
                observations="synthetic_4hz", camera=False, windows_activity=False, images=0,
                checks=cases, rules=rules, model_list_calls=0, model_calls=0, reviews=[])


def online(report, client, save):
    """Exactly one availability query. Stop on denial or error, never repeat a sample."""
    report["access"] = client.check_model()
    report["model_list_calls"] = 1
    save()
    if not client.available:
        return False
    provider = ModelProvider(client, simulated=False, synthetic_only=True)
    for case, shadow in ONLINE:
        text, expected = CASES[case]
        result = experiment(text, provider=provider, shadow=shadow)
        rule = report["rules"][case]
        record = result["review"]
        report["model_calls"] += result["model_calls"]
        report["reviews"].append(dict(case=case, expected=expected, local=rule["final"], **result))
        save()
        if (record["status"] != "valid" or record["rule"] != rule["final"]
                or result["model_calls"] != 1 or result["at"] != 10 or result["frames"] != 60
                or shadow and (record["final"] is not None or result["prompts"])
                or not shadow and (record["final"] != record["proposal"]
                                   or result["prompts"] != ([10] if record["final"] == "ask" else []))):
            return False
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--send-synthetic", action="store_true")
    mode.add_argument("--web", action="store_true")
    parser.add_argument("--verified-free", metavar="YYYY-MM-DD")
    args = parser.parse_args()
    if bool(args.verified_free) != (args.send_synthetic or args.web) or args.send_synthetic and not args.out:
        parser.error("联网需要指定模式、当日限免确认，虚构回放还需新结果文件")
    if args.web:
        if args.out:
            parser.error("日常复核不导出任务")
        from app.web.__main__ import launch
        try:
            client = FreeTextClient(os.environ.pop("MAP_API_KEY", "").strip(),
                                    ROOT/"local"/"map-quota.sqlite3", free_on=args.verified_free,
                                    consent=args.web, limit=None)
            runtime = Path(os.environ["LOCALAPPDATA"])/"Liubai"/"web"
            launch("", ROOT/"local", runtime, os.startfile, map_client=client)
        except (ValueError, OSError, sqlite3.Error, RuntimeError):
            print("未能开启限免复核。请检查当日限免、模型权限和本机服务。")
            return 2
        return 0
    result = offline()
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2)
    if not args.send_synthetic:
        print("D5 离线 · T02/T03 共 7 项通过，固定规则 12 例，网络请求 0 次。")
        for case, _ in ONLINE:
            print(case, phone_body("t40c0", 10.0, PhoneContext(TASK, CASES[case][0]))["messages"][0]["content"])
        return 0

    def save():
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    try:
        client = FreeTextClient(os.environ.pop("MAP_API_KEY", "").strip(),
                                ROOT/"local"/"map-quota.sqlite3", free_on=args.verified_free,
                                consent=args.send_synthetic, limit=len(ONLINE))
        success = online(result, client, save)
    except (ValueError, OSError, sqlite3.Error, RuntimeError):
        print("复核已停止。请核对授权、凭据、当日限免和本地额度，不自动重试。")
        return 2
    print(json.dumps({k: result[k] for k in ("access", "model_calls", "reviews")}, ensure_ascii=False))
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
