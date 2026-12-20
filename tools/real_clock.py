"""Automated, unaccelerated five-minute Tk test. No device, network or personal DB."""
import json
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk

from app.window import Window
from coach.notebook import Notebook
from coach.session import Session
from .camera_baseline import process_mib, sample


def test():
    out = {"input": "synthetic", "clock": "real_monotonic", "camera":False,
           "start": datetime.now().astimezone().isoformat(timespec="seconds")}
    errors=[]
    resources=[]
    with tempfile.TemporaryDirectory() as folder:
        root=tk.Tk()
        root.withdraw()
        root.report_callback_exception=lambda err,value,tb:errors.append(err.__name__)
        ui=Window(root,Path(folder))
        ui.buttons["example"].invoke()
        ui.buttons["begin"].invoke()
        ui.message.set("我还差一点，五分钟后再问")
        ui.buttons["send"].invoke()
        control=Session(Notebook(),simulated=False)
        control.start("独立取消对照",allow_once=False)
        control.command("later")
        start=time.monotonic()
        ui_offset=(ui.s.due-300) - (start-ui.clockbase + ui.s.now)
        def poll():
            now=time.monotonic()
            elapsed=now-start
            control.advance(max(0,elapsed-control.now))
            if control.due and elapsed>=240:
                control.command("cancel")
                out["cancelled_at_s"]=round(elapsed,3)
            if not resources or elapsed-resources[-1][0]>=5:
                perf=sample()[0]
                resources.append((elapsed,perf["commit_pct"],perf["available_mib"],
                                  process_mib()["private_ws_mib"]))
            if elapsed>=305 or errors:
                out.update(observed_s=round(elapsed,3), first_at_s=None,
                           callback_count=len(ui.s.prompts), cancelled_count=len(control.prompts),
                           pending_after=[ui.s.due,control.due], ui_errors=errors,
                           scheduled_offset_s=round(ui_offset,3),
                           max_commit_pct=max(row[1] for row in resources),
                           min_available_mib=min(row[2] for row in resources),
                           max_private_ws_mib=max(row[3] for row in resources))
                if ui.s.prompts:
                    out["first_at_s"]=round(next(iter(ui.s.prompts.values()))[0]-ui.s.entries[1].observation.at,3)
                ui.close()
                return
            root.after(100,poll)
        try:
            root.after(100,poll)
            root.mainloop()
        finally:
            if not ui.closed:
                ui.close()
            control.book.close()
        out["persisted_files"]=len(list(Path(folder).iterdir()))
    out["end"]=datetime.now().astimezone().isoformat(timespec="seconds")
    print(json.dumps(out,ensure_ascii=False,indent=2),flush=True)
    return bool(not errors and out["first_at_s"] and 300<=out["first_at_s"]<302 and
                out["callback_count"]==1 and out["cancelled_count"]==0 and not out["persisted_files"]
                and out["pending_after"]==[None,None] and 240<=out["cancelled_at_s"]<242)


if __name__=="__main__":
    sys.exit(0 if test() else 1)
