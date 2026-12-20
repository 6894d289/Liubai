"""External counters for exact QA-owned PIDs. No foreground-window or input probes."""
from __future__ import annotations

from collections import Counter
import ctypes as ct
from ctypes import wintypes as wt
import os
import time

import psutil

from app.web.resources import process_seconds
from tools.baseline import sample
from tools.camera_baseline import process_mib

KERNEL=ct.WinDLL("kernel32",use_last_error=True)
KERNEL.OpenProcess.argtypes=(wt.DWORD,wt.BOOL,wt.DWORD)
KERNEL.OpenProcess.restype=wt.HANDLE
KERNEL.CloseHandle.argtypes=(wt.HANDLE,)
KERNEL.CloseHandle.restype=wt.BOOL
CORES=os.cpu_count() or 1


def power():
    status=(ct.c_ubyte*12)()
    if KERNEL.GetSystemPowerStatus(ct.byref(status)):
        return {0:"battery",1:"AC"}.get(status[0],"unknown")
    return "unknown"


class Counters:
    """Keep handles over intervals so final CPU seconds of observed exiting children count."""
    def __init__(self):
        self.handles={}
        self.previous={}
        self.last=None
        self.exited=Counter()
        self.types={}
        self.last_sys=None

    def close(self):
        for h in self.handles.values():
            KERNEL.CloseHandle(h)
        self.handles.clear()

    def process(self, category, pid):
        key=(category,pid)
        if key not in self.handles:
            handle=KERNEL.OpenProcess(0x1000|0x10,False,pid)
            if not handle:
                raise ct.WinError(ct.get_last_error())
            self.handles[key]=handle
        handle=self.handles[key]
        memory=process_mib(handle)
        return dict(pid=pid,seconds=round(process_seconds(handle),6),ws=memory["private_ws_mib"],
                    private=memory["private_mib"], threads=psutil.Process(pid).num_threads())

    def point(self,app=None,browser=None):
        parts={}
        if app:
            stats=app.stats()
            snapshot=app.state()
            # A Windows venv may leave a small redirector alive in front of the interpreter.
            parts["backend"]=[app.pid]
            if app.pid!=app.process.pid and app.process.poll() is None:
                parts["backend"].append(app.process.pid)
            if stats["active_pid"]:
                parts["vision"]=[stats["active_pid"]]
        if browser:
            # Union of Chrome's own process inventory and descendants of this private instance.
            info=browser.call("SystemInfo.getProcessInfo")["processInfo"]
            types={r["id"]:r["type"] for r in info if r["id"]>0}
            self.types.update(types)
            children=psutil.Process(browser.process.pid).children(recursive=True)
            ids={browser.process.pid,*types,*(p.pid for p in children)}
            parts["browser"]=sorted(ids)
        system,idle,total=sample()
        now=time.monotonic()
        output=dict(at=now,power=power(),**system,system_cpu=None,parts={},errors=[])
        if self.last_sys and total>self.last_sys[1]:
            output["system_cpu"]=round(100*(1-(idle-self.last_sys[0])/(total-self.last_sys[1])),4)
        self.last_sys=(idle,total)
        active=set()
        for category, pids in parts.items():
            rows=[]
            for pid in pids:
                try:
                    row=self.process(category,pid)
                    active.add((category,pid))
                    if category=="browser":
                        row["role"]=self.types.get(pid,"auxiliary")
                    rows.append(row)
                except (OSError,psutil.Error) as exc:
                    if psutil.pid_exists(pid):
                        output["errors"].append([category,pid,type(exc).__name__])
            output["parts"][category] = dict(processes=rows,
                ws=round(sum(r["ws"] for r in rows),2),private=round(sum(r["private"] for r in rows),2),
                threads=sum(r["threads"] for r in rows),seconds=sum(r["seconds"] for r in rows))
        for key in list(self.handles):
            if key not in active:
                h=self.handles.pop(key)
                try:
                    self.exited[key[0]]+=process_seconds(h)
                    # Include the last CPU interval even if a whole process group just exited.
                    output["parts"].setdefault(key[0],dict(processes=[],ws=0.,private=0.,
                                                          threads=0,seconds=0.))
                except OSError:
                    output["errors"].append([*key,"exit cpu unavailable"])
                KERNEL.CloseHandle(h)
        dt=now-self.last if self.last else 0
        output["interval"]=round(dt,5)
        for category, data in output["parts"].items():
            absolute=data["seconds"]+self.exited[category]
            data["cumulative"]=round(absolute,6)
            previous=self.previous.get(category,0.)
            data["cpu"]=(round(max(0.,absolute-previous)*100/dt/CORES,5)
                         if dt>0 else None)
            self.previous[category]=absolute
        self.last=now
        if app:
            d=snapshot.get("devices",{})
            r=snapshot.get("resources",{})
            measured=r.get("sample") or {}
            output.update(request=r.get("requested"),level=r.get("level"),reason=r.get("reason"),
                          meter_available_mib=measured.get("available_mib"),
                          meter_commit_pct=measured.get("commit_pct"),
                          warning=r.get("warning"),feed=d.get("mode"),frame_count=stats["consumed"],
                          preview=d.get("encoding"),charts=d.get("charts"),authorized=d.get("background"),
                          started=stats["starts"],stopped=stats["closes"],encoded=stats["preview_encodes"],
                          real_camera=stats["camera"],real_activity=stats["activity"],reads=stats["source_reads"],
                          target_hz=stats["target_hz"],reductions=stats["reductions"],reduced_s=stats["reduced_s"],
                          active=snapshot.get("summary",{}).get("active_s"),
                          prompts=snapshot.get("summary",{}).get("reminders"),
                          restored=snapshot.get("summary",{}).get("recovered"),
                          api=snapshot.get("summary",{}).get("model_calls"))
        return output
