"""D5 public pair. Default runs two local replays, without credentials or network."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
import sqlite3
import sys

from adapters import map_api
from adapters.minicpm import MODEL, PhoneContext
from adapters.review_frame import image_size, prepare_jpeg, validate_jpeg
from app.web.models import ModelProvider
from tools import d5, map_probe

ROOT = d5.ROOT
FIXTURE = ROOT / "tests/fixtures/vision-contrast.json"
PUBLIC = ROOT / "work/public/vision-contrast"
LEDGER = ROOT / "local/map-quota.sqlite3"
REPORT = ROOT / "reports/D5-vision.json"
CONTEXT = PhoneContext(d5.TASK, "拿着手机对照桌上纸质资料时先等一下，否则满十秒问我一次。")
EXPECTED = {"A": "wait", "B": "ask"}  # Local labels only.


def preview_body(frame=None):
    body = map_api.contrast_body(CONTEXT, frame, text_only=frame is None)
    if frame is not None:
        body["messages"][0]["content"][1]["image_url"]["url"] = "<one in-memory JPEG, redacted>"
    return body


def prepare(manifest=FIXTURE, directory=PUBLIC):
    rows = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or [row["id"] for row in rows] != ["A", "B"]:
        raise ValueError("需要已核对的 A、B 两张公开图片")
    frames, cases = {}, {}
    for row in rows:
        name = row["id"]
        if row["filename"] != name + ".jpg":
            raise ValueError("公开样片文件名不匹配")
        source = (directory / row["filename"]).read_bytes()
        if (sha256(source).hexdigest() != row["sha256"]
                or image_size(source) != (row["width"], row["height"])):
            raise ValueError("公开图片哈希或尺寸不符")
        frame = prepare_jpeg(source)
        validate_jpeg(frame)
        frames[name] = frame
        local = d5.experiment(CONTEXT.agreement)
        if local["prompts"] != [10] or local["model_calls"] or local["intent"]:
            raise ValueError("原始规则对照不符合约定")
        cases[name] = dict(expected=EXPECTED[name], source_sha256=row["sha256"],
                           size=image_size(frame), jpeg_bytes=len(frame), jpeg_sha256=sha256(frame).hexdigest(),
                           local=dict(final="ask", at=local["prompts"][0]), vision=dict(status="not_requested"))
    if frames["A"] == frames["B"]:
        raise ValueError("两张待发图片内容相同")
    report = dict(mode="offline", model=MODEL, observation="synthetic_4hz", agreement=CONTEXT.agreement,
                  model_calls=0, model_list_calls=0, cases=cases, text_control=dict(status="not_requested"))
    return report, frames


def run_pair(report, frames, *, send_pair, include_text, free_on, verified_billing, env,
             output=REPORT, ledger=LEDGER, transport=map_api.request):
    if (send_pair is not True or type(include_text) is not bool or type(verified_billing) is not bool
            or (free_on is not None) == verified_billing):
        raise ValueError("请明确授权两张图，且只选一种计费确认方式")
    if verified_billing:
        key, cap, _, ri, ro = map_probe.authorize(env, consent=True, rates_checked=True)
        prices = (cap, ri, ro)
    else:
        key, prices = env.get("MAP_API_KEY", "").strip(), None
    # One immutable grant for each independent replay. Never query /models or send a spare sample.
    arms = ["A", "B"] + (["text"] if include_text else [])
    clients = {}
    for arm in arms:
        text = arm == "text"
        frame = None if text else frames[arm]
        if not text and sha256(frame).hexdigest() != report["cases"][arm]["jpeg_sha256"]:
            raise ValueError("单帧与预览不匹配")
        clients[arm] = map_api.VisionClient(
            key, ledger, CONTEXT, frame, approved=include_text if text else send_pair,
            text_only=text, free_on=free_on, prices=prices, transport=transport)

    report.update(mode="online", date=map_api.today(), limit=len(clients),
                  billing="verified_free" if free_on else "explicit_rates")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Refuse to overwrite a previous run, even if it was interrupted.
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    for arm, client in clients.items():
        dest = report["text_control"] if arm == "text" else report["cases"][arm]["vision"]
        result = d5.experiment(CONTEXT.agreement, provider=ModelProvider(
            client, simulated=False, synthetic_only=True))
        review = result["review"]
        status = review["status"]
        report["model_calls"] += result["model_calls"]
        dest.update(status=status, at=result["at"], rule=review["rule"],
                    proposal="uncertain" if status == "uncertain" else review["proposal"],
                    final=review["final"], changed=review["changed"] if status == "valid" else None,
                    prompts=result["prompts"], usage=review["usage"], latency_ms=review["latencyMs"])
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        if (status not in ("valid", "uncertain") or result["model_calls"] != 1
                or result["at"] != 10 or review["rule"] != "ask"
                or result["prompts"] != ([10] if dest["proposal"] == "ask" else [])):
            return False
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--send-pair", action="store_true", help="授权固定公开图 A 和 B 各一次")
    parser.add_argument("--include-text", action="store_true", help="另授权一次无图对照，共三次")
    cost = parser.add_mutually_exclusive_group()
    cost.add_argument("--verified-free", metavar="YYYY-MM-DD")
    cost.add_argument("--verified-billing", action="store_true")
    args = parser.parse_args(argv)
    if args.send_pair != (args.verified_free is not None or args.verified_billing) or (
            args.include_text and not args.send_pair):
        parser.error("请同时确认发送范围和计费方式，无参数仅做离线预览")
    try:
        report, frames = prepare()
        if not args.send_pair:
            report.update(network_requests=0, preview=dict(text=preview_body(),
                          images={name: preview_body(frame) for name, frame in frames.items()}))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        ok = run_pair(report, frames, send_pair=args.send_pair, include_text=args.include_text,
                      free_on=args.verified_free, verified_billing=args.verified_billing, env=os.environ)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1
    except FileExistsError:
        print("保留已有对照报告，未发送。", file=sys.stderr)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
        print("已停止。请核对公开图、当日授权、凭据、预算和报告。不会重试。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
