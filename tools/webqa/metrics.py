"""Reduce independent raw samples. No device, browser or user database access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import fmean, quantiles

from app.web.resources import LIMITS


def stats(values):
    seq=[x for x in values if x is not None]
    if not seq:
        return None
    p95=quantiles(seq,n=100,method="inclusive")[94] if len(seq)>1 else seq[0]
    return dict(n=len(seq),mean=round(fmean(seq),5),p95=round(p95,5),maximum=round(max(seq),5),
                minimum=round(min(seq),5))


def component(rows, key, field):
    return [row.get("parts",{}).get(key,{}).get(field) for row in rows]


def combine(row, field, blank, chrome=True):
    values={}
    for name in ("backend","vision","browser"):
        values[name]=row.get("parts",{}).get(name,{}).get(field)
    if values["browser"] is not None and blank:
        values["increment"]=max(0.,values["browser"]-blank[field])
    if (values["backend"] is None or row.get("errors") or chrome and values.get("increment") is None
            or row.get("feed") and values["vision"] is None):
        values["total"]=None
    else:
        values["total"]=values["backend"]+(values["vision"] or 0)+(values.get("increment") or 0)
    return values


def totals(rows, field, blank, chrome=True):
    values=[combine(row,field,blank,chrome) for row in rows]
    return {part:stats(r.get(part) for r in values)
            for part in ("backend","vision","browser","increment","total")}


def basic(rows,initial=()):
    def calc(name):
        return stats(v.get(name) for v in rows)
    points=[*initial,*rows]
    return dict(available=stats(p.get("available_mib") for p in points),
                commit=stats(p.get("commit_pct") for p in points),
                load=calc("system_cpu"), watts_source=sorted(set(r["power"] for r in rows)),
                interval=calc("interval"), errors=sum((r.get("errors",[]) for r in rows),[]),
                http_get_ms=calc("state_roundtrip_ms"),cancel_post_ms=calc("cancel_roundtrip_ms"),
                cancel_visible_ms=calc("cancel_visible_ms"))


def limits(mode,cpu,ws):
    if mode is None or cpu is None or ws is None:
        return None
    cpu_limit,ws_limit=LIMITS[mode]
    return dict(cpu_limit=cpu_limit,ws_limit=ws_limit,cpu_ok=cpu["mean"]<=cpu_limit,
                memory_ok=ws["maximum"]<=ws_limit,
                within_budget=cpu["mean"]<=cpu_limit and ws["maximum"]<=ws_limit)


def reduce_phase(phase, blank=None, *, chrome=False):
    rows=phase["samples"]
    mode=phase["requested"]
    if not rows:
        return dict(name=phase["name"],complete=False,elapsed=phase.get("elapsed_s",0))
    start=phase["initial"]
    data=dict(name=phase["name"],order_s=phase["start_s"],complete=phase["complete"],request=mode,
              n=len(rows),elapsed=phase["elapsed_s"],visible=phase["visible"],**basic(rows,[start]))
    chrome=chrome or blank is not None
    for key in ("cpu","ws","private"):
        data[key]=totals(rows if key=="cpu" else [start]+rows, key,blank,chrome)
    stop=rows[-1]
    if mode is not None:
        duration=stop["at"]-start["at"]
        measured=stop["frame_count"]-start["frame_count"]
        fps=measured/duration if duration>0 else 0
        data["frames"]=measured
        data["fps"]=round(fps,4) if mode!="idle" else None
        data["encodes"]=stop["encoded"]-start["encoded"]
        data["rate_reduction_starts"]=stop["reductions"]-start["reductions"]
        data["rate_reduced_s"]=round(stop["reduced_s"]-start["reduced_s"],3)
        data["rate_was_reduced_at_start"]=start["target_hz"]==3.25 and bool(start.get("feed"))
        data["level_seconds"]={str(level):round(sum(x["interval"] for x in rows if x.get("level")==level),3)
                               for level in range(4)}
        data["requested_counts"]={m:sum(x["request"]==m for x in rows) for m in LIMITS}
        data["normal_points"]=sum(
            x["request"]==mode and not x["level"] and
            (phase["visible"] is False and not x.get("page_visible") or
             phase["visible"] is True and x.get("page_visible") is True) and
            (not x["feed"] and not x["charts"] and not x["preview"] if mode=="idle" else
             x["feed"]=="camera" and x["authorized"] and x["preview"]==(mode=="full")
             and x["charts"]==(mode=="full"))
            for x in rows)
        data["function_ok"]=(data["normal_points"]==len(rows) and
                           (mode=="idle" and not measured or mode!="idle" and 3<=fps<=5)
                           and (data["encodes"]>0 if mode=="full" else data["encodes"]==0))
        if mode=="full" and chrome:
            painted=[p.get("displayed_frame") for p in rows]
            data["visible_draw_points"]=sum(v is not None for v in painted)
            data["draws_advanced"]=all(v is not None for v in painted) and all(
                b>a for a,b in zip(painted,painted[1:]))
            data["function_ok"] = data["function_ok"] and data["draws_advanced"]
        integral=(data["ws"]["total"] and data["ws"]["total"]["n"]==len(rows)+1
                  and data["cpu"]["total"] and data["cpu"]["total"]["n"]==len(rows))
        data["budget"]=limits(mode,data["cpu"]["total"],data["ws"]["total"]) if integral else None
        data["last_ws"] = combine(stop,"ws",blank,chrome)
        data["degraded"]=[]
        for label,part in (("system_target_3.25", [r for r in rows if r["target_hz"]==3.25 and r["feed"]]),
                           ("application_shedding", [r for r in rows if r["level"]])):
            if part:
                data["degraded"].append(dict(group=label,n=len(part),cpu=totals(part,"cpu",blank,chrome),
                   ws=totals(part,"ws",blank,chrome),fps=stats(r["fps"] for r in part),**basic(part)))
    return data


def reduce_switch(row,blank,chrome):
    rows=row["samples"]
    data=dict(name=row["name"],began=row["begin_s"],elapsed=row["elapsed_s"],n=len(rows),
              ws=totals(rows,"ws",blank,chrome),cpu=totals(rows[1:],"cpu",blank,chrome),**basic(rows))
    data["max_tree_ws"]=max(sum(x["ws"] for x in s["parts"].values()) for s in rows)
    data["states"]=[{k:r.get(k) for k in ("request","level","feed","preview","charts","encoded","frame_count")}
                    for r in (rows[0],rows[-1])]
    return data


def reduce_run(raw):
    integrated=raw["case"]=="integrated"
    blank=None
    if integrated:
        blank_phase=next((p for p in raw["phases"] if p["name"]=="blank"),None)
        if (blank_phase and blank_phase["complete"] and blank_phase["samples"]
                and all(r.get("page_visible") for r in blank_phase["samples"])
                and not any(p.get("errors") for p in blank_phase["samples"])
                and all(p.get("parts",{}).get("browser",{}).get(k) is not None
                        for p in blank_phase["samples"] for k in ("ws","cpu","private"))):
            blank={key:fmean(component(blank_phase["samples"],"browser",key)) for key in ("ws","cpu","private")}
    phases=[reduce_phase(phase,blank,chrome=integrated) for phase in raw["phases"]]
    out=dict(started=raw["started"],finished=raw["finished"],reason=raw["reason"],blank_baseline=blank,
             phases=phases,transitions=[reduce_switch(row,blank,integrated) for row in raw["switches"]],
             test_only=raw["quick"],timing=raw.get("latency_clock","time.monotonic"))
    if integrated:
        measured=sorted([p for p in phases if p.get("request")],key=lambda r:r["order_s"])
        out["work_s"]=raw.get("work_s")
        out["timer_difference_s"]=(round(raw["work_s"]-raw["continuous_s"],3)
                                    if "work_s" in raw and "continuous_s" in raw else None)
        out["longest_interval_s"]=raw.get("max_interval_s")
        out["steady_samples"]=raw.get("steady_samples")
        ok=(not raw["quick"] and raw.get("same_session") and raw.get("work_s",0)>=1800
            and raw.get("continuous_s",0)>=1800 and len(measured)==6
            and raw.get("steady_samples")==360 and raw.get("max_interval_s",99)<10
            and all(p["complete"] and p["n"]==60 for p in measured))
        out["duration_ok"]=bool(ok)
        out["continuous_s"]=raw.get("continuous_s")
        out["complete_attribution"]=bool(ok and blank and not any(p["errors"] for p in phases)
                 and all(p["budget"] for p in measured))
        out["function_ok"]=bool(ok and raw["reason"]=="completed" and raw.get("port_released")
                 and abs(out["timer_difference_s"])<3 and raw.get("interruption",{}).get("same_worker")
                 and raw.get("browser_released") and not raw["errors"] and not raw["external"]
                 and all(raw.get("release",{}).get(k) == 0 for k in ("owner","http","children","activity","camera","tk"))
                 and raw["stats"]["starts"]==raw["stats"]["closes"]==1
                 and all(p["function_ok"] for p in measured))
        out["budget_ok"]= (all(p["budget"]["within_budget"] for p in measured)
                             if out["complete_attribution"] else None)
        out["by_tier"]={}
        for mode in LIMITS:
            group=[p for p in raw["phases"] if p["requested"]==mode and p["samples"]]
            if not group:
                continue
            rows=[r for p in group for r in p["samples"]]
            cpu=totals(rows,"cpu",blank)
            ws=totals(rows+[p["initial"] for p in group],"ws",blank)
            elapsed=sum(p["samples"][-1]["at"]-p["initial"]["at"] for p in group)
            frames=sum(p["samples"][-1]["frame_count"]-p["initial"]["frame_count"] for p in group)
            out["by_tier"][mode]=dict(n=len(rows),elapsed_s=round(elapsed,3),cpu=cpu,ws=ws,frames=frames,
                    fps=round(frames/elapsed,4) if mode!="idle" else None,
                    budget=limits(mode,cpu["total"],ws["total"]) if out["complete_attribution"] else None,
                    **basic(rows,[p["initial"] for p in group]))
    return out


def reduce_tk(raw):
    out=dict(started=raw["started"],finished=raw["finished"],reason=raw["reason"],
             elapsed=raw["elapsed_s"],test_only=raw["quick"],phases={},transitions=raw["switches"])
    for name,value in raw["phases"].items():
        rows=value["samples"]
        if not rows:
            continue
        mode={"idle":"idle","released":"idle","background":"background","preview":"full"}[name]
        def split(key):
            return stats(100*(b[key]-a[key])/(b["sample_clock"]-a["sample_clock"])/raw["logical_processors"]
                         for a,b in zip(rows,rows[1:]))
        def get(key):
            return stats(v.get(key) for v in rows)
        system=stats(100*(1-(b["system_idle"]-a["system_idle"])/(b["system_total"]-a["system_total"]))
                     for a,b in zip(rows,rows[1:]) if b["system_total"]>a["system_total"])
        cpu=get("cpu_pct")
        ws=get("private_ws_mib")
        out["phases"][name]=dict(complete="elapsed_s" in value,n=len(rows),elapsed=rows[-1]["elapsed_s"],
            watts_source=sorted({row["power"] for row in rows}),frames=value.get("frames"),shown=value.get("previewed"),
            cpu=cpu,ws=ws,request=mode,backend_cpu=split("backend_cpu_s"),vision_cpu=split("vision_cpu_s"),
            backend_ws=get("tk_ws_mib"),vision_ws=get("worker_ws_mib"),load=system,
            available=get("available_mib"),commit=get("commit_pct"),
            budget=limits(mode,cpu,ws),fps=value.get("fps"),reduced_s=value.get("reduced_s"),
            reductions=value.get("reductions"),capture_p95=value.get("capture_to_tk_ms_p95"),
            dispatch=get("idle_dispatch_ms"))
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("control","headless","tk","integrated"):
        parser.add_argument("--"+name,type=Path)
    parser.add_argument("--out",required=True,type=Path)
    args=parser.parse_args()
    summary=dict(method="inclusive p95, blank time-series arithmetic mean, nonnegative per-point differences, simultaneous process totals")
    for key in ("control","headless","tk","integrated"):
        path=getattr(args,key)
        if not path:
            continue
        raw=json.loads(path.read_text(encoding="utf8"))
        item=reduce_tk(raw) if key=="tk" else reduce_run(raw)
        item["evidence"]=path.name
        summary[key]=item
    with args.out.open("x", encoding="utf8") as file:
        json.dump(summary,file,ensure_ascii=False,indent=2,allow_nan=False)
        file.write("\n")


if __name__=="__main__":
    main()
