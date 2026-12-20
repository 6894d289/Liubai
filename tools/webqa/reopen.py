"""Exercise the production app.web.launch in separate processes, with private paths and Chrome."""
from __future__ import annotations

import contextlib
from datetime import datetime
import io
import json
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import traceback
from unittest.mock import patch


def child():
    # Invitations travel only over a private pipe. The HTTP service and lock are unmodified.
    from app.web.__main__ import launch, options
    from app.web.smoke import disabled
    if sys.stdin.isatty() or sys.stdout.isatty():
        raise RuntimeError("internal test child only")
    data=json.loads(sys.stdin.readline())
    tmp=Path(data["directory"]).resolve()
    if tmp.parent!=Path(tempfile.gettempdir()).resolve() or not tmp.name.startswith("lb-reentry-"):
        raise ValueError("invalid test directory")
    output=sys.stdout
    def invite(url):
        output.write(url+"\n")
        output.flush()
    with (patch("app.web.inputs.web_feed",disabled),patch("app.sensors.WindowsProbe",disabled),
          contextlib.redirect_stdout(io.StringIO())):
        launch(options(data["flags"]),tmp/"book",tmp/"instance",invite)


def check():
    # These preinstalled browser tools belong to the outside test driver only.
    from .browser import Browser, ENV, HIDDEN, PYTHON, ROOT, REPORTS, save, stamp
    from .functional import daily_start, exit_page
    dest=REPORTS/"web-iterations"/(datetime.now().strftime("%H%M%S")+"-reopen.json")
    item=dict(start=stamp(),passed=False,real_devices=False,checks=[])
    try:
        with tempfile.TemporaryDirectory(prefix="lb-reentry-") as tmp, contextlib.ExitStack() as stack:
            def start(flags):
                proc=sp.Popen([str(PYTHON),"-X","utf8","-m","tools.webqa.reopen","child"],
                              stdin=sp.PIPE,stdout=sp.PIPE,encoding="utf8",env=ENV,cwd=ROOT,creationflags=HIDDEN)
                def release():
                    if proc.poll() is None:
                        proc.terminate()
                        proc.wait(5)
                    proc.stdin.close()
                    proc.stdout.close()
                stack.callback(release)
                proc.stdin.write(json.dumps(dict(directory=tmp,flags=flags))+"\n")
                proc.stdin.flush()
                url=proc.stdout.readline().strip()
                assert url.startswith("http://127.0.0.1:")
                return proc,url
            primary,first=start([])
            info=Path(tmp)/"instance"/"running.json"
            assert info.exists()
            browser=stack.enter_context(Browser())
            item["chrome"]=browser.version
            try:
                p=browser.first
                p.navigate(first)
                daily_start(p,"仅用于重开的虚构报告")
                p.click("later:300")
                p.wait("!!document.querySelector('[data-a=cancel]')")
                then=time.perf_counter()
                p.wait("document.querySelector('#timer')?.textContent>='00:00:02'")
                smoke=sp.run([str(ROOT/"web.cmd"),"--smoke"],capture_output=True,env=ENV,
                             creationflags=HIDDEN,timeout=20)
                assert smoke.returncode==0 and primary.poll() is None
                item["checks"].append("isolated smoke while the primary is running")
                second,url=start(["--sample"])
                assert second.wait(8)==0 and primary.poll() is None
                assert url.split("#")[0]==first.split("#")[0] and url!=first
                other=browser.new()
                other.navigate(url)
                other.select()
                other.wait("document.querySelector('#taskName')?.textContent==='仅用于重开的虚构报告'")
                assert other.js("document.querySelector('#screen').dataset.mode==='daily' && !location.hash")
                assert other.js("!!document.querySelector('[data-a=cancel]')")
                item["checks"].append("second process exits, fresh invitation, same daily task and due reminder")
                cover=browser.new()
                cover.select()
                other.close()
                p.close()
                time.sleep(3)
                third,link=start(["--auto"])
                assert third.wait(8)==0 and primary.poll() is None
                assert link.split("#")[0]==first.split("#")[0] and link!=url
                cover.navigate(link)
                cover.wait("!!document.querySelector('[data-a=cancel]')")
                work=cover.js("document.querySelector('#timer').textContent")
                h,m,s=map(int,work.split(":"))
                item["daily_seconds"]=3600*h+60*m+s
                item["driver_seconds"]=round(time.perf_counter()-then,3)
                assert abs(item["daily_seconds"]-item["driver_seconds"])<2.5
                item["checks"].append("all closed, real clock preserved, repeated launch ignored --auto")
                cover.click("cancel")
                exit_page(cover)
                assert primary.wait(10)==0 and not info.exists()
                assert not (Path(tmp)/"book").exists()
                item["checks"].append("cancel, exit, instance record gone, no database created")
            finally:
                item.update(errors=browser.failures,external=browser.external,requests=browser.requests)
        assert not item["errors"] and not item["external"]
        item["passed"]=True
    except Exception as error:
        item["exception"]=type(error).__name__
        item["trace"]=[(Path(t.filename).name,t.lineno,t.name) for t in traceback.extract_tb(error.__traceback__)]
        raise
    finally:
        if "browser" in locals():
            item["browser_exit"]=getattr(browser,"shutdown",None)
        item["end"]=stamp()
        save(dest,item)
        print(dest,item["passed"],len(item["checks"]),flush=True)


if __name__=="__main__":
    if sys.argv[1:]==["child"]:
        child()
    else:
        check()
