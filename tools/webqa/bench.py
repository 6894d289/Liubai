"""Independent process, comparable blank-page and uninterrupted real-clock measurements."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import socket
import time
import traceback

from adapters.camera import MemoryGuard
from app.web.smoke import Client
from tools.baseline import sample
from tools.vision_check import SCENES, verified
from .browser import App, Browser, REPORTS, save, stamp, wait_until
from .counters import Counters, CORES
from .functional import change, daily_start, exit_page, offline, visible
from .ui_check import press_confirm


class Protection(Exception):
    pass


def preflight():
    if not MemoryGuard.can_start(sample()[0]):
        raise Protection("memory_preflight")


def point_info(row):
    return {k:row.get(k) for k in ("at","power","available_mib","commit_pct","system_cpu","request",
                "feed","frame_count","active","preview","charts","authorized","started","stopped",
                "level","warning","prompts","restored","api","reads","encoded","target_hz","reduced_s")}


class Run:
    def __init__(self, case, quick, dest):
        self.case,self.quick,self.dest = case,quick,dest
        self.meter=Counters()
        self.start=time.monotonic()
        self.test_start=None
        self.test_end=None
        self.data = dict(case=case, quick=quick, started=stamp(), interval_s=5,
                         clock="time.monotonic", latency_clock="time.perf_counter",
                         latency_resolution_s=time.get_clock_info("perf_counter").resolution,
                         logical_processors=CORES, power="AC or battery per sample",
                         activity=False, microphone=False, camera=False, cloud=False,
                         system_at_start=sample()[0],other_applications="not enumerated",
                         input="verified D4 SCENES every 60 s" if case!="control" else "no visual input",
                         switches=[],phases=[],reason="running")
        self.guard=MemoryGuard()
        self.app=self.browser=self.page=self.client=None
        self.epoch=None
        self.stream=dest.with_suffix(".jsonl").open("x",encoding="utf8")

    def record(self, name, value):
        self.stream.write(json.dumps(dict(kind=name,value=value),ensure_ascii=False,separators=(",",":"))+"\n")
        self.stream.flush()

    def checkpoint(self, row, visual=False):
        if self.app:
            if self.epoch and self.app.state().get("epoch")!=self.epoch:
                raise AssertionError("daily session changed")
            if row["api"] or row["real_camera"] or row["real_activity"]:
                raise AssertionError("unexpected side effect")
            if visual and not row["feed"]:
                raise Protection("visual_stop_"+(row.get("reason") or "worker"))
        if visual and self.guard.blocked(row["at"],row):
            raise Protection("memory_guard")

    def point(self):
        row=self.meter.point(self.app,self.browser)
        row["since_start"]=round(row["at"]-self.start,4)
        if self.page:
            row["page_visible"]=self.page.js("!document.hidden")
            if self.app and row["page_visible"]:
                row["displayed_frame"]=self.page.js("Number(document.querySelector('#canvas')?.dataset.index)||null")
        return row

    def switch(self, name, op, *, vision=False):
        before=self.point()
        started=time.monotonic()
        stages=[before]
        def mark():
            stages.append(self.point())
        try:
            if vision and before.get("started"):
                self.checkpoint(before,True)
            op(mark)
        except Exception as e:
            if self.app and self.app.state().get("resources",{}).get("level")==3:
                self.data["interrupted_action"]=[name,type(e).__name__]
                raise Protection("visual_stop_"+self.app.state()["resources"]["reason"]) from e
            raise
        finally:
            mark()
            entry=dict(name=name,begin_s=round(started-self.start,3),
                       elapsed_s=round(time.monotonic()-started,4),samples=stages)
            self.data["switches"].append(entry)
            self.record("transition",entry)
        self.checkpoint(stages[-1],vision)

    def probe(self, row, cancel=False):
        if not self.client:
            return
        # End-to-end local HTTP time, including serialization and client decoding.
        at=time.perf_counter()
        state=self.client.request("state")
        row["state_roundtrip_ms"]=round((time.perf_counter()-at)*1000,3)
        if cancel:
            t=time.perf_counter()
            answer=self.client.command(state,"cancel")
            row["cancel_roundtrip_ms"]=round((time.perf_counter()-t)*1000,3)
            if self.page and self.page.js("!document.hidden"):
                # Include the CDP read and two visible animation frames in this upper bound.
                self.page.js("""new Promise(resolve=>{
                  const watch=()=>{if(Number(document.querySelector('#screen').dataset.seq)>=
                    """+str(answer["seq"])+""") requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true)));
                    else requestAnimationFrame(watch)};
                  watch()
                })""")
                row["cancel_visible_ms"]=round((time.perf_counter()-t)*1000,3)
            if self.app.state().get("due") is not None:
                raise AssertionError("cancel did not revoke")

    def phase(self,name,seconds,*,mode=None,vision=False,visible_page=None):
        if self.quick:
            seconds=15 if vision else 10
        previous=self.point()
        begin=previous["at"]
        entry=dict(name=name,planned_s=seconds,requested=mode,visible=visible_page,
                   start_s=round(begin-self.start,3),initial=previous,samples=[],complete=False)
        self.data["phases"].append(entry)
        self.record("begin",dict(name=name,point=previous))
        self.checkpoint(previous,vision)
        print(stamp(),name,"starting",seconds,"s",flush=True)
        try:
            for t in range(5,seconds+1,5):
                time.sleep(max(0,begin+t-time.monotonic()))
                row=self.point()
                row["elapsed_s"]=round(row["at"]-begin,4)
                if self.app:
                    row["fps"]=round((row["frame_count"]-previous["frame_count"])/(row["at"]-previous["at"]),5)
                    self.probe(row,cancel=bool(self.epoch and (t%30==0 or self.quick and t==5)))
                entry["samples"].append(row)
                self.record(name,row)
                self.checkpoint(row,vision)
                previous=row
                if t%60==0 or t==seconds:
                    print(name,t,"s",row.get("request"),row.get("frame_count"),
                          row["available_mib"],"MiB",row["commit_pct"],"%, guard",row.get("level"),flush=True)
            entry["complete"]=True
        finally:
            entry["elapsed_s"]=round(time.monotonic()-begin,4)
            self.record("end",dict(name=name,elapsed_s=entry["elapsed_s"],complete=entry["complete"]))

    def connect(self):
        self.client=Client(self.app.invite())
        self.client.login()

    def control(self):
        stills=self.case=="backend-vision"
        if stills:
            for _,name in SCENES:
                verified(name)
        self.phase("system",300)
        def server(mark):
            self.app=App(source="stills" if stills else "blocked").__enter__()
            self.data["server_pid"]=self.app.pid
            self.connect()
            self.client.connect()
            try:
                self.client.view(chart=False)
                self.client.command(self.app.state(),"start",task="虚构的报告",scope="报告",allow=False)
                self.epoch=self.app.state()["epoch"]
                self.client.view(2,visible=False)
            finally:
                self.client.disconnect()
            mark()
        self.switch("start_backend",server)
        self.phase("backend",300,mode="idle",visible_page=False)
        if stills:
            self.switch("start_backend_vision",self.control_capture,vision=True)
            self.phase("backend_vision",300,mode="background",vision=True,visible_page=False)
            self.switch("release_vision",self.control_release)
            self.phase("released",60,mode="idle",visible_page=False)

    def control_capture(self,mark):
        preflight()
        self.client.connect()
        try:
            self.client.view(3,chart=False)
            self.client.command(self.app.state(),"background_on",confirmed=True)
            self.client.command(self.app.state(),"camera_on",confirmed=True)
            self.client.view(4,visible=False)
        finally:
            self.client.disconnect()
        self.wait_first(mark)

    def control_release(self,mark):
        self.client.command(self.app.state(),"stop_inputs")
        mark()
        assert self.app.stats()["active_pid"] is None and self.app.stats()["children"]==0
        assert self.app.stats()["closes"]==1

    def open_blank(self,mark):
        self.browser=Browser().__enter__()
        self.page=self.browser.first
        self.data["chrome"]=self.browser.version
        self.data["viewport"]=[1440,900]
        self.data["browser_pid"]=self.browser.process.pid
        assert self.page.js("location.href==='about:blank' && !document.hidden")
        mark()

    def task(self,mark):
        self.app=App(source="stills").__enter__()
        self.data["server_pid"]=self.app.pid
        self.connect()
        mark()
        self.page.navigate(self.app.url)
        mark()
        daily_start(self.page)
        self.epoch=self.app.state()["epoch"]
        self.test_start=time.monotonic()
        self.data["session_started"]=stamp()
        self.data["launcher_is_interpreter"]=self.app.pid==self.app.process.pid
        self.data["session_begin_s"]=round(self.test_start-self.start,4)
        self.page.click("later:300")
        change(self.app,lambda s:s["due"] is not None)
        self.page.click("cancel")
        change(self.app,lambda s:s["due"] is None)
        mark()

    def background(self,mark):
        preflight()
        p=self.page
        p.click("devices")
        visible(p,"devices")
        press_confirm(p,"background")
        change(self.app,lambda s:s["devices"]["background"])
        mark()
        press_confirm(p,"camera")
        self.wait_first(mark)
        self.cover=self.browser.new()
        self.cover.select()
        p.wait("document.hidden")
        change(self.app,lambda s:not s["devices"]["charts"] and not s["devices"]["encoding"])
        mark()

    def wait_first(self,mark):
        end=time.monotonic()+22
        while True:
            mark()
            d=self.app.state()["devices"]
            if d["frames"]:
                break
            if not d["mode"] and d["note"]:
                raise Protection("visual_start_refused")
            if time.monotonic()>end:
                raise Protection("first_frame_timeout")
            time.sleep(.18)

    def full(self,mark):
        p=self.page
        p.select()
        if self.cover:
            self.cover.close()
            self.cover=None
        p.click("overview")
        visible(p,"overview")
        p.click("preview")
        p.wait("!!document.querySelector('#canvas')?.dataset.index",10)
        mark()
        state=change(self.app,lambda s:s["devices"]["encoding"] and s["devices"]["charts"])
        assert state["resources"]["requested"]=="full"

    def switch_tabs(self,mark):
        p=self.page
        p.click("preview")
        change(self.app,lambda s:not s["devices"]["encoding"])
        mark()
        old=self.app.stats()["preview_encodes"]
        time.sleep(1.3)
        assert self.app.stats()["preview_encodes"]<=old+1
        p.click("preview")
        p.wait("!!document.querySelector('#canvas')?.dataset.index")
        mark()
        second=self.browser.new()
        second.navigate(self.app.invite())
        second.select()
        p.wait("document.hidden")
        change(self.app,lambda s:not s["devices"]["encoding"])
        second.click("preview")
        second.wait("!!document.querySelector('#canvas')?.dataset.index")
        mark()
        second.reload()
        change(self.app,lambda s:not s["devices"]["encoding"])
        second.close()
        p.select()
        p.wait("!document.hidden")
        p.click("preview")
        p.wait("!!document.querySelector('#canvas')?.dataset.index")
        assert self.app.stats()["starts"]==1
        mark()
        before=self.app.stats()
        last=int(p.js("document.querySelector('#canvas').dataset.index"))
        started=time.perf_counter()
        offline(p,True)
        try:
            p.wait("document.querySelector('#screen').dataset.connected==='false'",6)
            state=change(self.app,lambda s:not s["devices"]["encoding"] and not s["devices"]["charts"])
            assert state["devices"]["background"] and state["devices"]["mode"]=="camera"
            assert p.js("document.querySelector('#canvas').hidden")
            stopped=self.app.stats()["preview_encodes"]
            mark()
            time.sleep(1.2)
            assert self.app.stats()["preview_encodes"]<=stopped+1
        finally:
            offline(p,False)
        p.ready()
        assert not self.app.state()["devices"]["encoding"]
        p.click("preview")
        p.wait("Number(document.querySelector('#canvas')?.dataset.index)>"+str(last))
        after=self.app.stats()
        assert before["active_pid"]==after["active_pid"] and after["starts"]==1
        self.data["interruption"]=dict(elapsed_s=round(time.perf_counter()-started,3),
                         last_index=last,fresh_index=int(p.js("document.querySelector('#canvas').dataset.index")),
                         consumed=after["consumed"]-before["consumed"],same_worker=True)
        mark()

    def close_pages(self,mark):
        self.cover=self.browser.new()
        self.cover.select()
        self.page.wait("document.hidden")
        self.page.close()
        self.page=None
        change(self.app,lambda s:not s["devices"]["encoding"] and not s["devices"]["charts"])
        mark()
        assert self.app.state()["devices"]["background"]

    def reenter(self,mark):
        self.page=self.cover
        self.cover=None
        self.page.navigate(self.app.invite())
        self.page.select()
        mark()
        assert self.app.stats()["starts"]==1
        self.page.click("stop_inputs")
        change(self.app,lambda s:not s["devices"]["mode"])
        assert self.app.stats()["children"]==0
        assert self.app.stats()["closes"]==1
        mark()

    def integrated(self):
        for _,name in SCENES:
            verified(name)
        self.switch("launch_blank",self.open_blank)
        self.phase("blank",300,visible_page=True)
        self.switch("start_web",self.task)
        self.phase("idle",300,mode="idle",visible_page=True)
        self.switch("authorize_capture_hide",self.background,vision=True)
        self.phase("background",300,mode="background",vision=True,visible_page=False)
        self.switch("preview",self.full,vision=True)
        self.phase("full",300,mode="full",vision=True,visible_page=True)
        self.switch("toggle_refresh_reconnect",self.switch_tabs,vision=True)
        self.phase("full_return",300,mode="full",vision=True,visible_page=True)
        self.switch("close_all_workbench_pages",self.close_pages,vision=True)
        self.phase("background_closed",300,mode="background",vision=True,visible_page=False)
        self.switch("reopen_and_release",self.reenter)
        self.phase("released",300,mode="idle",visible_page=True)
        last=self.app.state()
        self.test_end=time.monotonic()
        self.data["session_end"]=stamp()
        self.data["same_session"]=last["epoch"]==self.epoch and last["running"]
        self.data["work_s"]=last["summary"]["active_s"]
        self.data["events"]=last["events"]
        self.data["summary"]=last["summary"]
        self.data["interventions"]=last["resources"]["events"]
        self.data["steady_samples"]=sum(len(p["samples"]) for p in self.data["phases"] if p["requested"])
        self.data["max_interval_s"]=max(r["interval"] for p in self.data["phases"]
                                        if p["requested"] for r in p["samples"])
        assert self.data["same_session"]
        assert self.app.stats()["starts"]==1 and last["summary"]["model_calls"]==0
        exit_page(self.page)
        wait_until(lambda:not self.app.stats()["owner"],8,name="owner exit")
        with socket.socket() as sock:
            sock.settimeout(.5)
            self.data["port_released"]=sock.connect_ex(("127.0.0.1",self.app.port))!=0
        assert self.data["port_released"]

    def run(self):
        try:
            self.record("initial",self.data)
            if self.case=="integrated":
                self.integrated()
            else:
                self.control()
            self.data["reason"]="completed"
        except Protection as e:
            self.data["reason"]=str(e)
        except Exception as e:
            self.data["reason"]=type(e).__name__
            self.data["trace"]=[(Path(f.filename).name,f.lineno,f.name) for f in traceback.extract_tb(e.__traceback__)]
            raise
        finally:
            if self.test_start:
                self.data["continuous_s"]=round((self.test_end or time.monotonic())-self.test_start,3)
            if self.browser:
                self.data.update(external=self.browser.external,errors=self.browser.failures,
                                 requests=self.browser.requests)
            try:
                if self.app:
                    self.data["stats"]=self.app.stats()
                    state=self.app.state()
                    if state:
                        resources=state["resources"]
                        self.data["final_resource_status"]={k:resources[k] for k in
                                         ("requested","level","reason","events","sample","duration")}
                        self.data["final_input_note"]=state["devices"]["note"]
                    self.app.__exit__()
                    self.data["release"]=self.app.final
                if self.browser:
                    self.browser.__exit__()
                    self.data["browser_exit"]=self.browser.shutdown
                    self.data["browser_released"]=self.browser.process.poll() is not None
            finally:
                self.meter.close()
                self.data.update(finished=stamp(),system_at_end=sample()[0],
                                 elapsed_s=round(time.monotonic()-self.start,3))
                self.record("complete",self.data["reason"])
                self.stream.close()
                save(self.dest,self.data)
                print(self.dest,self.data["reason"],self.data["elapsed_s"],flush=True)
        return self.data["reason"]=="completed"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case",choices=("control","backend-vision","integrated"))
    parser.add_argument("--quick",action="store_true")
    parser.add_argument("--out",type=Path)
    args=parser.parse_args()
    dest=args.out or REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-"+args.case+".json")
    if dest.exists() or dest.with_suffix(".jsonl").exists():
        parser.error("choose a fresh evidence file")
    dest.parent.mkdir(parents=True,exist_ok=True)
    run=Run(args.case,args.quick,dest)
    if not run.run():
        raise SystemExit(1)


if __name__=="__main__":
    main()
