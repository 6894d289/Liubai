"""Run real Chrome UI actions against a disposable private service, never the user's profile."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import time
import traceback

from adapters.replay import STORY
from tools.baseline import sample
from .browser import App, Browser, REPORTS, save, stamp, wait_until
from .ui_check import press_confirm, OVERFLOW


def change(app, predicate, timeout=6):
    return wait_until(lambda: (s if predicate(s:=app.state()) else None), timeout, name="server projection")


def visible(p, name):
    p.wait("document.querySelector('#screen').dataset.page==="+json.dumps(name))


def daily_start(p, text="虚构的报告"):
    p.fill("#goal",text)
    p.click("#allow",True)
    p.click("#startButton",True)
    p.wait("document.querySelector('#taskName')?.textContent==="+json.dumps(text))


def say(p, phrase):
    p.fill("#say",phrase)
    p.click("#chat button",True)
    p.wait("document.querySelector('#say')?.value===''")


def exit_page(p):
    press_confirm(p,"exit")
    p.wait("document.querySelector('#screen').dataset.closed==='true'")


def daily(p, app, item):
    p.navigate(app.url)
    assert not app.state()["demo"] and app.stats()["files"]==0
    p.click("example")
    p.wait("document.querySelector('#goal').value.includes('报告')")
    daily_start(p,"虚构的报告")
    epoch=app.state()["epoch"]
    p.click("mode")
    p.click("close")
    assert app.state()["epoch"]==epoch
    say(p,"五分钟后再问")
    assert app.state()["due"]
    p.click("cancel")
    change(app,lambda s:s["due"] is None)
    p.click("agreement")
    p.click("dnd")
    change(app,lambda s:s["dnd"])
    p.click("dnd_off")
    change(app,lambda s:not s["dnd"])
    item["checks"].append("daily example, cancel mode switch, appointment, cancel, DND")
    say(p,"记一下，下一步核对表 2 的单位")
    p.wait("document.querySelector('#step')?.value==='核对表 2 的单位'")
    assert app.stats()["files"]==0
    p.press("Escape",27)
    assert app.stats()["files"]==0
    say(p,"以后写报告时先问我要不要存进度")
    p.click("confirm")
    change(app,lambda s:s["recent"][0]["reason"]=="preference_on")
    say(p,"还差一点")
    assert app.state()["card"]["kind"]=="offer"
    p.click("decline")
    change(app,lambda s:s["recent"][0]["reason"]=="decline")
    say(p,"记一下，下一步核对表 2 的单位")
    p.click("#bookmark [value=rest]",True)
    change(app,lambda s:s["status"]=="resting")
    assert app.stats()["files"]==1
    item["checks"].append("draft canceled without write, explicit preference, decline, save and rest")
    press_confirm(p,"mode")
    change(app,lambda s:s["demo"])
    p.click("memory")
    p.wait("!!document.querySelector('.prefs')")
    assert p.js("!document.querySelector('#notes').innerText.includes('表 2')")
    assert p.js("document.querySelectorAll('.prefs [aria-checked=true]').length") == 0
    press_confirm(p,"mode")
    p.wait("!!document.querySelector('#goal')")
    exit_page(p)
    app.restart()
    p.navigate(app.url)
    p.click("memory")
    p.wait("document.querySelector('#notes')?.innerText.includes('待接续')")
    p.click("restore:0")
    p.wait("document.querySelector('#basis')?.textContent==='核对表 2 的单位'")
    assert not app.state()["allowance"] and app.state()["due"] is None
    p.click("rest")
    p.click("return")
    change(app,lambda s:s["running"] and s["recent"][0]["reason"]=="work_active")
    p.click("memory")
    p.wait("document.querySelector('#notes')?.innerText.includes('已提示')")
    p.click("edit:0")
    p.fill("#step","虚构修改")
    p.click("#bookmark [value=save]",True)
    p.wait("document.querySelector('#notes')?.innerText.includes('虚构修改')")
    press_confirm(p,"pref:报告")
    p.wait("document.querySelectorAll('.prefs [aria-checked=true]').length===0")
    press_confirm(p,"remove:0")
    p.wait("!document.querySelector('[data-a=\"remove:0\"]')")
    press_confirm(p,"pref:编程")
    p.wait("document.querySelectorAll('.prefs [aria-checked=true]').length===1")
    press_confirm(p,"clear")
    p.wait("document.querySelectorAll('.prefs [aria-checked=true]').length===0")
    p.click("overview")
    say(p,"还差一点")
    assert app.state()["card"]["kind"]=="duration"
    item["checks"].append("independent modes, restart, resume once, edit, revoke, delete, clear")
    p.click("pause")
    change(app,lambda s:s["status"]=="paused")
    p.click("resume")
    change(app,lambda s:s["running"])
    p.click("phone_start")
    change(app,lambda s:s["manual"])
    p.click("phone_down")
    change(app,lambda s:not s["manual"])
    assert app.state()["summary"]["recovered"]==0
    p.click("endMenu")
    p.click("finish")
    p.wait("!!document.querySelector('.summary')")
    assert app.state()["status"]=="ended" and not app.stats()["starts"]
    item["checks"].append("pause, resume, manual timing, put down without recovery, finish and summary")
    exit_page(p)


def replay(p,app,item):
    p.navigate(app.url)
    s=app.state()
    assert s["demo"]
    if s["replay"]["auto"]:
        after=change(app, lambda state:state["replay"]["index"]>=1,10)
        p.click("replay_pause")
        stop=change(app,lambda state:not state["replay"]["auto"])
        time.sleep(5)
        assert app.state()["replay"]["index"]==stop["replay"]["index"]>=after["replay"]["index"]
        press_confirm(p,"reset")
        change(app,lambda state:state["replay"]["index"]==0)
        item["checks"].append("auto advances, pause prevents next step, confirmed reset")
    reasons=[]
    for index,row in enumerate(STORY,1):
        p.click("replay_next")
        s=change(app,lambda state:state["replay"]["index"]==index)
        assert s["recent"][0]["reason"]==row[-1]
        reasons.append(s["recent"][0]["reason"])
        if index in (2,3):
            p.click("why")
            p.wait("document.querySelector('dialog[open]')?.innerText.includes('判断依据')")
            p.press("Escape",27)
    assert s["summary"]["reminders"]==2
    item["story"]=reasons
    item["checks"].append("12 steps with exact reasons and evidence")
    p.click("events")
    p.wait("document.querySelectorAll('#free button').length===19")
    for index in range(16):
        # The completed story has two reminders, each free event starts independently.
        press_confirm(p,"reset")
        p.wait("document.querySelector('#screen').dataset.page==='overview'")
        p.click("events")
        assert app.state()["summary"]["reminders"]==0
        p.click("inject:"+str(index))
        s=change(app,lambda state:state["replay"]["free"])
        assert s["summary"]["reminders"]==int(index==6)
        if index==5:
            before=s["now"]
            for delta in (10,120,300):
                p.click("skip:"+str(delta))
                before+=delta
                s=change(app,lambda state:state["now"]==before)
                assert s["summary"]["reminders"]==0
    p.click("filter:replay")
    p.wait("document.querySelectorAll('#eventRows .entry').length===1")
    p.click("#eventRows .entry",True)
    p.wait("document.querySelector('dialog[open]').innerText.includes('模拟回放')")
    p.press("Escape",27)
    item["checks"].append("16 free actions, +10/+120/+300 no invented grip, filter and single evidence")
    press_confirm(p,"reset")
    p.click("replay_next")
    p.click("replay_next")
    p.click("replay_next")
    change(app,lambda state:state["summary"]["reminders"]==1)
    p.click("helpful")
    change(app,lambda state:state["summary"]["useful"]==1)
    p.click("recovered")
    change(app,lambda state:state["summary"]["recovered"]==1)
    assert app.stats()["files"]==0
    item["checks"].append("helpful and recovery independently confirmed, no files")
    exit_page(p)


def configure(p, app):
    p.click("devices")
    visible(p,"devices")
    press_confirm(p,"camera")
    state=change(app,lambda s:s["devices"]["mode"]=="camera" or s["devices"]["note"])
    assert state["devices"]["mode"]=="camera",state["devices"]["note"]
    p.click("preview")
    p.wait("document.querySelector('#canvas')?.dataset.index>3",18)


def offline(p, enabled):
    p.call("Network.emulateNetworkConditions",offline=enabled,latency=0,downloadThroughput=-1,uploadThroughput=-1)


def connection_snapshot(p,app):
    # Only the synthetic permission test calls this. Never record a URL, ticket or payload.
    s=app.state()
    return dict(system=sample()[0],server_seq=s["seq"],server_version=s["version"],
                mode=s["devices"]["mode"],note=s["devices"]["note"],
                ui=p.js("""(()=>{const e=document.querySelector('#screen'),t=document.getElementById('toast');
                   return {seq:Number(e.dataset.seq),connected:e.dataset.connected,
                     banner:!document.querySelector('#connection').hidden,online:navigator.onLine,
                     toast:t.hidden?'':t.textContent}})()"""))


def sensors(p, app, item):
    p.navigate(app.url)
    daily_start(p)
    configure(p,app)
    p.wait("document.querySelector('#canvas')?.dataset.index>6")
    p.click("calibrate:screen")
    change(app,lambda s:s["devices"]["calibrated"][0])
    app.ask("writing")
    time.sleep(2.1)
    p.click("calibrate:notebook")
    change(app,lambda s:s["devices"]["calibrated"][1])
    bounds=p.js("""(()=>{const b=document.querySelector('#canvas').getBoundingClientRect();
      return [b.x,b.y,b.width,b.height]})()""")
    x,y,w,h=bounds
    assert h-w*180/320>5
    p.click_at(x+w*.5,y+1)
    time.sleep(.2)
    assert not app.state()["devices"]["calibrated"][2]
    p.click_at(x+w*.54,y+h*.5)
    state=change(app,lambda s:bool((s["devices"]["preview"] or {}).get("dock")))
    dock=state["devices"]["preview"]["dock"]
    assert abs(dock[0]-.40)<.01 and abs(dock[1]-.38)<.01
    item["dock"]=dock
    # The subscription may expose the matching metadata just before the new bitmap finishes.
    p.wait("Number(document.querySelector('#canvas')?.dataset.n)>="+str(state["devices"]["preview"]["n"]))
    item["colors"]=p.js("""(()=>{const c=document.querySelector('#canvas'),x=c.getContext('2d');
      const pixels=x.getImageData(0,0,c.width,c.height).data;let green=0,gold=0;
      for(let i=0;i<pixels.length;i+=4){
        if(pixels[i]===63 && pixels[i+1]===238 && pixels[i+2]===177)green++;
        if(pixels[i]===255 && pixels[i+1]===210 && pixels[i+2]===118)gold++;
      }return [green,gold]})()""")
    assert min(item["colors"])>0
    p.click("boxes")
    p.wait("document.querySelector('#boxToggle button')?.getAttribute('aria-checked')==='false'")
    p.click("cal_reset")
    change(app,lambda s:not any(s["devices"]["calibrated"]))
    item["checks"].append("synthetic double calibration, contain padding rejected, normalized dock, actual overlay pixels and reset")
    p.click("expand")
    p.wait("!!document.querySelector('#large canvas')")
    p.press("Escape",27)
    p.click("preview")
    change(app,lambda s:not s["devices"]["encoding"])
    before=app.stats()["encoded"]
    time.sleep(1)
    assert app.stats()["encoded"]==before and app.state()["devices"]["mode"]=="camera"
    press_confirm(p,"windows")
    p.wait("document.querySelector('#permissions').innerText.includes('开发')")
    assert app.stats()["probe_opens"]==1
    for w in (320,360,550,790,791,1024,1440):
        p.size(w,900)
        assert not p.js(OVERFLOW),w
    press_confirm(p,"background")
    change(app,lambda s:s["devices"]["background"])
    item["checks"].append("expanded preview, subscription off stops encoder, synthetic activity opt-in and visible privacy indicator")
    p.click("preview")
    change(app,lambda s:s["devices"]["encoding"])
    second=p.browser.new()
    second.navigate(app.invite())
    second.select()
    p.wait("document.hidden")
    change(app,lambda s:not s["devices"]["encoding"])
    assert app.stats()["starts"]==1
    second.click("preview")
    second.wait("!!document.querySelector('#canvas').dataset.index")
    second.click("agreement")
    second.click("cancel")
    state=change(app,lambda s:s["recent"][0]["reason"]=="cancel")
    epoch=state["epoch"]
    second.reload()
    assert second.js("!location.hash")
    change(app,lambda s:not s["devices"]["encoding"])
    assert app.state()["epoch"]==epoch and app.stats()["starts"]==1
    second.click("preview")
    second.wait("!!document.querySelector('#canvas').dataset.index")
    second.close()
    p.select()
    p.wait("!document.hidden")
    change(app,lambda s:not s["devices"]["encoding"])
    assert app.stats()["starts"]==1 and app.state()["devices"]["windows"]
    item["checks"].append("two tabs, hide, refresh, close, no duplicate source or task")
    p.click("background")
    change(app,lambda s:not s["devices"]["background"])
    p.click("preview")
    change(app,lambda s:s["devices"]["encoding"])
    cover=p.browser.new()
    cover.select()
    p.wait("document.hidden")
    change(app,lambda s:not s["devices"]["mode"] and not s["devices"]["windows"],3)
    p.select()
    cover.close()
    p.wait("!document.hidden")
    assert app.stats()["starts"]==1
    item["checks"].append("revocation and last hidden page release both sources, no reopen")
    press_confirm(p,"camera")
    change(app,lambda s:s["devices"]["mode"]=="camera")
    p.click("preview")
    change(app,lambda s:s["devices"]["encoding"])
    t=time.monotonic()
    offline(p,True)
    change(app,lambda s:not s["devices"]["mode"],8)
    item["disconnect_release_s"]=round(time.monotonic()-t,3)
    item["after_lease"]=connection_snapshot(p,app)
    assert "没有可见页面" in item["after_lease"]["note"],item["after_lease"]["note"]
    assert item["after_lease"]["ui"]["connected"]=="false" and item["after_lease"]["ui"]["banner"]
    offline(p,False)
    p.wait("document.querySelector('#screen').dataset.connected==='true'",10)
    item["connection_ready"]=connection_snapshot(p,app)
    assert not item["connection_ready"]["ui"]["banner"]
    assert app.state()["epoch"]==epoch and app.stats()["starts"]==2
    press_confirm(p,"camera")
    item["manual_reopen"]=connection_snapshot(p,app)
    assert item["manual_reopen"]["mode"]=="camera",item["manual_reopen"]["note"]
    change(app,lambda s:s["devices"]["mode"]=="camera")
    p.click("stop_inputs")
    change(app,lambda s:not s["devices"]["mode"])
    assert app.stats()["starts"]==app.stats()["closes"]==3
    item["checks"].append("offline lease expiry, reconnect without device activation, manual stop")
    exit_page(p)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case",choices=("daily","demo","auto","sensors"))
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    case=args.case
    dest=args.out or REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-"+case+".json")
    if dest.exists():
        parser.error("choose a fresh evidence file")
    mode=case if case in ("demo","auto") else ""
    item=dict(case=case,mode=mode or "daily",source="synthetic",start=stamp(),checks=[],passed=False,
              system=sample()[0],real_devices=False)
    try:
        with App(mode,"synthetic") as app, Browser() as browser:
            item["chrome"]=browser.version
            try:
                {"daily":daily,"demo":replay,"auto":replay,"sensors":sensors}[case](browser.first,app,item)
            finally:
                item.update(external=browser.external,errors=browser.failures,requests=browser.requests,
                            after=app.stats(),system_after=sample()[0])
                state=app.state()
                if state:
                    item["input_note"]=state["devices"]["note"]
                    item["last_resources"]={k:state["resources"][k] for k in
                                            ("requested","level","reason","events","sample")}
        item["release"]=app.final
        assert not browser.failures and not browser.external
        assert not any(app.final[k] for k in ("children","http","owner","camera","activity","tk"))
        item["passed"]=True
    except Exception as e:
        item["exception"]=type(e).__name__
        item["trace"]=[(Path(t.filename).name,t.lineno,t.name) for t in traceback.extract_tb(e.__traceback__)]
        raise
    finally:
        if "browser" in locals():
            item["browser_exit"]=getattr(browser,"shutdown",None)
        if "app" in locals() and hasattr(app,"final"):
            item["release"]=app.final
        item["end"]=stamp()
        save(dest,item)
        print(dest,case,len(item["checks"]),"checks",item["passed"],flush=True)


if __name__=="__main__":
    main()
