"""End-to-end checks across fresh assistant sessions in one private Chrome instance.

Each case gets a new page, service, session cookie and disposable directory. The
driver never reuses the personal browser. Individual CLI checks remain available.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import time
import traceback

from adapters.camera import MemoryGuard, public_sample
from adapters.replay import STORY
from tools.baseline import sample
from tools.vision_assets import check
from .browser import App, Browser, REPORTS, save, stamp
from . import functional as actions
from . import ui_check
from .sample_check import receive

INTERACTIVE = ("ui", "daily", "demo", "auto", "continuous_auto", "sensors")
MEDIA = ("normal", "slow", "stop", "hidden", "lost")


def continuous_auto(p, app, item):
    """Leave --auto alone and check the displayed and projected decisions at every step."""
    p.navigate(app.url)
    initial=app.state()
    assert initial["demo"] and initial["replay"]["auto"] and initial["replay"]["index"]==0
    rows=item["automatic_steps"]=[]
    began=time.perf_counter()
    for i,step in enumerate(STORY,1):
        state=actions.change(app,lambda s:s["replay"]["index"]>=i,12)
        assert state["replay"]["index"]==i and state["epoch"]==initial["epoch"]
        assert state["recent"][0]["reason"]==step[-1]
        p.wait("Number(document.querySelector('#screen').dataset.seq)>="+str(state["seq"]))
        assert p.js("document.querySelector('#screen').dataset.mode==='demo'")
        rows.append(dict(step=i,elapsed_s=round(time.perf_counter()-began,3),reason=step[-1],
                         reminders=state["summary"]["reminders"],auto=state["replay"]["auto"]))
    assert not state["replay"]["auto"] and state["summary"]["reminders"]==2
    assert app.stats()["files"]==app.stats()["starts"]==0
    item["checks"].append("12 uninterrupted auto steps, matching reasons, two prompts, no persistent data")
    actions.exit_page(p)


def record_problem(item, exc):
    item["exception"]=type(exc).__name__
    item["trace"]=[(Path(t.filename).name,t.lineno,t.name) for t in traceback.extract_tb(exc.__traceback__)]


def run_case(browser, p, case, folder, prototype):
    folder.mkdir(parents=True)
    media=case in MEDIA
    source="synthetic" if case=="sensors" else "blocked"
    mode=("sample" if media else "demo" if case in ("ui","demo") else
          "auto" if case in ("auto","continuous_auto") else "")
    item=dict(start=stamp(),case=case,mode=mode or "daily",source=source,real_devices=False,
              chrome=browser.version,checks=[],passed=False,system=sample()[0],browser_exit="../suite.json")
    dest=folder/("sample.json" if media else case+".json")
    prior=(len(browser.external),len(browser.failures),browser.requests)
    app=None
    try:
        if media:
            check()
            item.update(physical_camera=False,windows_activity=False,source="pinned public clip",
                        input=public_sample().name,delay_ms=460 if case=="slow" else 0,
                        start_system=item["system"],_shot=folder/"sample-result.png")
            if not MemoryGuard.can_start(item["system"]):
                raise RuntimeError("system preflight refused")
        with App(mode,source) as app:
            item["ready_system"]=sample()[0]
            try:
                if case=="ui":
                    item.update(reference_sha256=ui_check.DESIGN,comparisons={},layout_count=0,
                                widths=ui_check.WIDTHS,overflow=[],keyboard=[])
                    ui_check.compare(p,app,prototype.resolve(),item,folder)
                    assert not item["overflow"]
                    for comparison in item["comparisons"].values():
                        assert comparison["footer_visible"] and comparison["same_task_work_time_protection"]
                        assert all(abs(v)<1 for v in comparison["column_delta_px"].values())
                elif media:
                    receive(p,app,item,case)
                    actions.exit_page(p)
                else:
                    {"daily":actions.daily,"auto":actions.replay,"demo":actions.replay,
                     "continuous_auto":continuous_auto,"sensors":actions.sensors}[case](p,app,item)
            finally:
                item.setdefault("after",app.stats())
                state=app.state()
                if state:
                    item["last_resources"]={k:state["resources"][k] for k in
                                          ("requested","level","reason","events","sample")}
                    item["input_note"]=state["devices"]["note"]
                if media and "result" not in item:
                    item["result"]=state.get("devices",{}).get("sample")
        assert not any(app.final[k] for k in ("children","http","owner","camera","activity","tk"))
        if media:
            assert app.final["files"]==0
        assert len(browser.external)==prior[0] and len(browser.failures)==prior[1]
        item["passed"]=True
    except Exception as e:
        record_problem(item,e)
    finally:
        item.pop("_shot",None)
        item.update(external=browser.external[prior[0]:],errors=browser.failures[prior[1]:],
                    requests=browser.requests-prior[2],end=stamp(),system_after=sample()[0])
        if app and hasattr(app,"final"):
            item["release"]=app.final
            item["diagnostic_bytes"]=app.stderr_bytes
        save(dest,item)
        print(item["end"],case,item["passed"],item.get("trace",[])[-3:],flush=True)
    return item["passed"]


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("group",choices=("interactive","media"))
    cli.add_argument("--prototype",type=Path)
    cli.add_argument("--out",type=Path)
    args=cli.parse_args()
    if args.group=="interactive" and not args.prototype:
        cli.error("provide the read-only approved HTML")
    dest=args.out or REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-"+args.group)
    dest.mkdir(parents=True,exist_ok=False)
    tests=MEDIA if args.group=="media" else INTERACTIVE
    record=dict(group=args.group,start=stamp(),passed=False,cases={},shared_browser=True,
                fresh_service_per_case=True,real_devices=False)
    browser=Browser()
    try:
        with browser:
            record["chrome"]=browser.version
            for index,case in enumerate(tests):
                if index==0:
                    page=browser.first
                else:
                    previous=list(browser.pages.values())
                    page=browser.new()
                    page.select()
                    for old in previous:
                        old.close()
                record["cases"][case]=run_case(browser,page,case,dest/case,args.prototype)
        record["passed"]=(all(record["cases"].values()) and not browser.external and not browser.failures)
    except Exception as exc:
        record_problem(record,exc)
        raise
    finally:
        record.update(end=stamp(),browser_exit=getattr(browser,"shutdown",None),
                      requests=browser.requests,external=browser.external,errors=browser.failures)
        save(dest/"suite.json",record)
        print(dest,record["passed"],record["cases"],flush=True)
    if not record["passed"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
