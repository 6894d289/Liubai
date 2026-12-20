"""Prove ordered public-file inference, receipt and visible canvas presentation in Chrome."""
from __future__ import annotations

import argparse
from datetime import datetime
import time
import traceback
from pathlib import Path

from adapters.camera import MemoryGuard, public_sample
from tools.baseline import sample
from tools.vision_assets import BASELINE, NANO, TINY, TINY_ORT, check, selected
from .browser import App, Browser, REPORTS, save, stamp, wait_until

# Pinned 45-frame sample. Held, box only, unknown, no box, followed by longest grip.
# Expected values are independent of the run being checked. See reports/vision-yolox-compare/.
EXPECTED = {
    BASELINE: ([11, 12, 6, 16], 2.0),
    NANO: ([8, 19, 18, 0], 1.75),
    TINY: ([28, 15, 2, 0], 3.5),
    TINY_ORT: ([28, 15, 2, 0], 3.5),
}

# A test observer tracks successful draws only after two animation frames and a pixel read.
# No test code writes the canvas, emits an acknowledgement, or supplies a result.
PAINTS = r"""
window.painted=[];
const original=CanvasRenderingContext2D.prototype.drawImage;
CanvasRenderingContext2D.prototype.drawImage=function(...args){
  const value=original.apply(this,args), c=this.canvas;
  if(c.id==='canvas')requestAnimationFrame(()=>requestAnimationFrame(()=>{
    const b=c.getBoundingClientRect(), st=getComputedStyle(c);
    if(document.hidden||!c.isConnected||b.width<1||b.height<1||st.visibility!=='visible'||
       b.left>=innerWidth||b.top>=innerHeight||b.bottom<=0||b.right<=0)return;
    const pixel=this.getImageData(Math.floor(c.width/2),Math.floor(c.height/2),1,1);
    if(pixel.data[3]===255 && c.dataset.index && c.dataset.pts!==''){
      window.painted.push([Number(c.dataset.index),Number(c.dataset.pts),Math.round(performance.now())]);
    }
  }));
  return value;
};
"""
SLOW = r"""
const decode=window.createImageBitmap.bind(window);
window.createImageBitmap=async (...args)=>{
  await new Promise(done=>setTimeout(done,460));
  return decode(...args);
};
"""


def receive(p, app, item, case):
    p.add_script(PAINTS+(SLOW if case=="slow" else ""))
    start=time.monotonic()
    p.navigate(app.url)
    def result():
        state=app.state()
        player=state.get("devices",{}).get("sample")
        if player and player["status"]!="playing":
            return player
    if case in ("stop","hidden","lost"):
        p.wait("window.painted.length>=3 || document.body.innerText.includes('试播中止')",16)
        assert p.js("window.painted.length")>=3
        if case=="stop":
            p.click("sample_abort")
        elif case=="hidden":
            cover=p.browser.new()
            cover.select()
            p.wait("document.hidden",4)
        else:
            p.call("Network.emulateNetworkConditions",offline=True,latency=0,downloadThroughput=-1,uploadThroughput=-1)
    player=wait_until(result,80,.15,"completion or explicit abort")
    item.update(elapsed_s=round(time.monotonic()-start,3), result=player,
                daily_events=app.state()["events"], after=app.stats(), end_system=sample()[0])
    if case=="lost":
        p.call("Network.emulateNetworkConditions",offline=False,latency=0,downloadThroughput=-1,uploadThroughput=-1)
    if case=="hidden":
        p.select()
    painted=p.js("window.painted")
    trace=item["after"]
    item["painted"]=painted
    if case in ("normal","slow"):
        assert player["status"]=="complete",player["message"]
        p.wait("document.body.innerText.includes('试播完成')")
        actual=[[a,b] for a,b,t in painted]
        expected=[[j+1,j/4] for j in range(45)]
        assert trace["inferred"]==trace["received"]==actual==expected
        assert [t for _,t in actual]==[x[0] for x in player["frames"]]
        assert all(b[2]>a[2] for a,b in zip(painted,painted[1:]))
        assert player["rendered"]==45 and sum(player["counts"])==45
        item["detector"] = selected()
        assert (player["counts"], player["longest"]) == EXPECTED[item["detector"]]
        assert [sum(label==k for _,label in player["frames"]) for k in range(4)]==player["counts"]
        item["render_fps"]=round(44000/(painted[-1][2]-painted[0][2]),3)
        item["timing_equal"]=True
        if case=="slow":
            assert item["render_fps"]<2.2
        if case=="normal":
            p.shot(item.pop("_shot"))
    else:
        assert player["status"]=="aborted" and 0<len(painted)<45
        assert player["rendered"]<45
        p.wait("document.body.innerText.includes('试播中止')",12)
        item["recovery_ui"]=p.js("""!!document.querySelector('#sampleTools [data-a=sample_start]:enabled')
           && document.querySelector('#sampleTools').innerText.includes('转模拟回放')
           && document.querySelector('#canvas').hidden
           && !document.body.innerText.includes('试播完成')""")
        assert item["recovery_ui"]
    assert item["daily_events"]==trace["children"]==trace["files"]==0
    assert trace["starts"]==trace["closes"]==1 and trace["active_pid"] is None and not trace["tk"]


def run(case,dest):
    dest.mkdir(parents=True, exist_ok=False)
    item=dict(case=case,start=stamp(),start_system=sample()[0], passed=False, physical_camera=False,
              windows_activity=False, source="pinned public clip",delay_ms=460 if case=="slow" else 0,
              _shot=dest/"sample-result.png")
    try:
        check()
        item["input"]=public_sample().name
        if not MemoryGuard.can_start(item["start_system"]):
            raise RuntimeError("system preflight refused")
        with App("sample") as app, Browser() as browser:
            item["chrome"]=browser.version
            item["ready_system"]=sample()[0]
            try:
                receive(browser.first,app,item,case)
            finally:
                item.update(external=browser.external, errors=browser.failures,
                            requests=browser.requests, stop_system=sample()[0])
                if "after" not in item:
                    item["after"]=app.stats()
                    item["result"]=app.state().get("devices",{}).get("sample")
        item["release"]=dict(children=app.final["children"],http=app.final["http"],owner=app.final["owner"])
        assert not browser.failures and not browser.external
        assert not any(item["release"].values())
        item["passed"]=True
    except Exception as err:
        item["exception"]=type(err).__name__
        item["trace"]=[(Path(t.filename).name,t.lineno,t.name) for t in traceback.extract_tb(err.__traceback__)]
        raise
    finally:
        item.pop("_shot",None)
        if "browser" in locals():
            item["browser_exit"]=getattr(browser,"shutdown",None)
        if "app" in locals() and hasattr(app,"final"):
            item["release"]={k:app.final[k] for k in ("children","owner","http","tk","files","active_pid")}
        item["end"]=stamp()
        save(dest/"sample.json",item)
        print(dest, case, item.get("elapsed_s"), (item.get("result") or {}).get("message"),
              len(item.get("painted",[])),item["passed"],flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case",choices=("normal","slow","stop","hidden","lost"))
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    dest=args.out or REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-"+args.case)
    run(args.case,dest)


if __name__=="__main__":
    main()
