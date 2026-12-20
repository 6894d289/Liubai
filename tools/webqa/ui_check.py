"""Compare the approved HTML and connected Web UI through actual Chrome controls."""
from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import traceback

from .browser import App, Browser, REPORTS, save, stamp

DESIGN = "3b5e6f19d6df6573da960486b330c55f6917d59b9e84f8b97d6947b54daeaa57"
SIZES = [(1366,768), (1440,900), (1920,1080)]
WIDTHS = [320,340,360,369,370,375,390,414,480,520,550,551,600,680,768,790,
          791,820,900,901,940,941,1024,1100,1110,1111,1199,1280,1366,1440]
BOXES = r"""(()=> {
 const selectors=['.hdr','nav','.first','.first .cam','.companion','.workspace','.timeline','.chat','.bottom'];
 const rects=Object.fromEntries(selectors.map(k=>{const b=document.querySelector(k).getBoundingClientRect();
   return [k,[b.x,b.y,b.width,b.height,b.bottom].map(n=>Math.round(n*10)/10)]}));
 const str=k=>document.querySelector(k)?.textContent;
 return {timer:str('#timer'),task:str('.task h1'),left:str('#left'),level:str('#level'),held:str('#duration'),
   active:str('.status strong'),rects}; })()"""
OVERFLOW = r"""(()=> {
 const root=document.documentElement, bad=[];
 if(root.scrollWidth>root.clientWidth+1) bad.push('document+'+(root.scrollWidth-root.clientWidth));
 const items=document.querySelectorAll('button,h1,h2,h3,p,.label,.metric,.entry,.description,.task,.setting,.seg,.prefs,nav,dialog,output,.field,.chart,.resourceLine');
 for(const el of items){
   const r=el.getBoundingClientRect();
   if(!el.getClientRects().length || !r.width)continue;
   if((el.scrollWidth>el.clientWidth+2 && el.clientWidth>0) || r.x < -1 || r.right>root.clientWidth+1) {
     bad.push([el.tagName,el.id||el.dataset.a||el.className,Math.round(r.x),Math.round(r.width),el.scrollWidth,el.clientWidth])
   }
 }
 return bad.slice(0,10) })()"""


def clock_value(text):
    value=0
    for part in text.split(":"):
        value=value*60+int(part)
    return value


def press_confirm(p, name):
    p.click(name)
    p.click("confirm")
    p.wait("!document.querySelector('dialog[open]')")


def test_layout(p, report, name, sizes=WIDTHS):
    for width in sizes:
        h=768 if width==1366 else (740 if width<600 else 900)
        p.size(width,h)
        issue=p.js(OVERFLOW)
        if issue:
            report["overflow"].append(dict(screen=name,width=width,issues=issue))
        report["layout_count"]+=1
    p.size(1440,900)


def compare(p, app, prototype, report, dest):
    assert sha256(prototype.read_bytes()).hexdigest()==DESIGN
    p.navigate(prototype.as_uri())
    # Freeze through the approved prototype's own settings. Never replace DOM text or JS state.
    p.click("settings")
    p.click("freeze")
    p.click("close")
    p.click("scenes")
    p.click("expired")
    p.click("down")
    p.fill("#say","我在思考")
    p.click("#chat .btn",True)
    p.wait("document.querySelector('.status strong').textContent.includes('时间')")
    baseline = p.js(BOXES)
    elapsed=clock_value(baseline["timer"])
    assert 1935<=elapsed<2055 and baseline["left"]=="05:00",baseline["timer"]
    for w,h in SIZES:
        key=f"{w}x{h}"
        p.size(w,h)
        p.shot(dest/f"{key}-prototype.png")
        report["comparisons"][key]=dict(prototype=p.js(BOXES))
    p.navigate(app.url)
    p.click("endMenu")
    p.click("stop")
    p.wait("!!document.getElementById('goal')")
    p.fill("#goal",baseline["task"])
    p.click("label:has([value='阅读']) span",True)
    p.click("#allow",True)
    p.click("#startButton",True)
    p.wait("document.querySelector('#scope')?.textContent==='阅读'")
    p.click("events")
    p.wait("!!document.querySelector('#free [data-a]')")
    # Drive only the supported virtual-time controls, never inject data into Web state.
    elapsed_done=0
    def advance(action,seconds):
        nonlocal elapsed_done
        p.click(action)
        elapsed_done+=seconds
        expected=f"{elapsed_done//3600:02}:{elapsed_done//60%60:02}:{elapsed_done%60:02}"
        p.wait(f"document.querySelector('#demo')?.innerText.includes('{expected}')")
    for delta in (300,120,10):
        while elapsed-elapsed_done>=delta+15:
            advance("skip:"+str(delta),delta)
    advance("inject:0",15)
    while elapsed-elapsed_done>=3:
        advance("inject:8",3)
    while elapsed>elapsed_done:
        advance("inject:11",1)
    p.click("overview")
    p.click("think")
    p.wait("document.querySelector('#left')?.textContent==='05:00'")
    p.wait("!!document.querySelector('.plot svg')")
    p.js("window.scrollTo(0,0)")
    for w,h in SIZES:
        key=f"{w}x{h}"
        p.size(w,h)
        p.shot(dest/f"{key}-web.png")
        result=p.js(BOXES)
        row=report["comparisons"][key]
        row["web"]=result
        row["same_task_work_time_protection"]=all(result[k]==row["prototype"][k] for k in
                                                  ("task","timer","left","held","level"))
        assert row["same_task_work_time_protection"]
        row["column_delta_px"]={k:round(result["rects"][k][2]-row["prototype"]["rects"][k][2],1)
                                for k in (".first",".workspace")}
        row["footer_visible"]=result["rects"][".bottom"][-1]<=h+1
    test_layout(p,report,"protection")
    p.size(390,844)
    p.shot(dest/"390x844-web.png")
    p.size(1440,900)
    p.click("why")
    p.wait("!!document.querySelector('dialog[open]')")
    assert p.js("!!document.activeElement.closest('dialog')")
    p.press("Tab",9)
    assert p.js("!!document.activeElement.closest('dialog')")
    p.press("Escape",27)
    p.wait("!document.querySelector('dialog[open]')")
    assert p.js("document.activeElement.dataset.a==='why'")
    report["keyboard"].append("dialog tab, escape and restored opener")
    p.js("document.querySelector('#axis').focus()")
    p.press("ArrowLeft",37)
    p.wait("document.querySelector('#coords').textContent.includes('-2°')")
    p.press("Home",36)
    p.wait("document.querySelector('#coords').textContent.startsWith('X 0°')")
    p.js("document.querySelector('#light').focus()")
    p.press("ArrowRight",39)
    p.wait("document.querySelector('#pct').value==='86%'")
    report["keyboard"].append("gaze, Home, brightness")
    for name in ("compare","settings","agreement","help"):
        p.click(name)
        p.wait("!!document.querySelector('dialog[open]')")
        if name=="compare":
            p.shot(dest/"rules.png")
        test_layout(p,report,name,[320,360,390,550,768,940,1440])
        p.press("Escape",27)
    for name in ("events","devices","memory"):
        p.click(name)
        p.wait("document.querySelector('#screen').dataset.page==='"+name+"'")
        if name=="memory":
            p.wait("!!document.querySelector('.prefs')")
        if name=="events":
            p.wait("document.querySelectorAll('#free button').length===19")
        test_layout(p,report,name)
    p.click("overview")
    press_confirm(p,"mode")
    p.wait("!!document.querySelector('#goal')")
    test_layout(p,report,"new-task")
    p.size(1440,900)
    p.js("window.scrollTo(0,0)")
    p.shot(dest/"daily-start.png")
    p.click("devices")
    p.wait("!!document.querySelector('#permissions [data-a=camera]')")
    assert p.js("!document.querySelector('#permissions [aria-checked=true]')")
    p.shot(dest/"daily-devices.png")
    p.click("overview")
    p.fill("#goal","界面验收 "+("W"*90))
    p.click("#startButton",True)
    p.wait("!!document.querySelector('#say')")
    p.fill("#say","输入法草稿 abc 表 2")
    p.js("document.getElementById('say').setSelectionRange(2,5)")
    value=p.js("document.getElementById('say').value")
    p.wait("document.querySelector('#timer').textContent >= '00:00:03'")
    assert p.js("document.activeElement.id==='say' && document.activeElement.selectionStart===2 && document.activeElement.selectionEnd===5")
    assert p.js("document.getElementById('say').value")==value
    report["keyboard"].append("selection and draft after three ticks")
    test_layout(p,report,"long-task")
    p.click("save")
    p.fill("#step","测试 "+"W"*136)
    p.click("#bookmark [value='save']",True)
    p.wait("document.querySelector('#judgment')?.textContent.includes('记下')")
    test_layout(p,report,"long-note")
    p.click("memory")
    p.wait("!!document.querySelector('[data-a=\"restore:0\"]')")
    test_layout(p,report,"long-memory")
    p.click("resources")
    test_layout(p,report,"diagnostics")
    p.click("devices")
    p.click("sample")
    test_layout(p,report,"sample-unavailable")
    p.click("overview")
    press_confirm(p,"exit")
    p.wait("document.querySelector('#screen').dataset.closed==='true'")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prototype",required=True,type=Path)
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    dest=args.out or REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-ui")
    if dest.exists():
        parser.error("choose a fresh evidence directory")
    dest.mkdir(parents=True)
    report=dict(start=stamp(), reference_sha256=DESIGN, comparisons={},layout_count=0,
                widths=WIDTHS,overflow=[],keyboard=[],passed=False)
    try:
        with App("demo") as app, Browser() as browser:
            report["chrome"]=browser.version
            try:
                compare(browser.first,app,args.prototype.resolve(),report,dest)
            finally:
                report.update(external=browser.external,errors=browser.failures,requests=browser.requests)
        report["released"]=app.final
        assert not report["overflow"],report["overflow"][:2]
        assert all(r["footer_visible"] for r in report["comparisons"].values())
        assert not browser.failures and not browser.external
        report["passed"]=True
    except Exception as err:
        report["exception"]=type(err).__name__
        report["trace"]=[(Path(t.filename).name,t.lineno,t.name) for t in traceback.extract_tb(err.__traceback__)]
        raise
    finally:
        if "browser" in locals():
            report["browser_exit"]=getattr(browser,"shutdown",None)
        report["end"]=stamp()
        save(dest/"ui.json",report)
        print(dest,report["layout_count"],"checks",len(report["overflow"]),"widths with overflow",flush=True)


if __name__=="__main__":
    main()
