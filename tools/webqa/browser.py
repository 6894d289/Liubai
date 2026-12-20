"""Offline Chrome QA. Only a new, temporary headless instance is controlled or measured."""
from __future__ import annotations

import base64
import _winapi
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import threading
import time
from urllib.parse import urlsplit

import psutil
import websocket

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT/".venv"/"Scripts"/"python.exe"
REPORTS = ROOT/"reports"
CHROME = Path(os.environ.get("ProgramFiles", "C:/Program Files"))/"Google"/"Chrome"/"Application"/"chrome.exe"
HIDDEN = getattr(sp,"CREATE_NO_WINDOW",0)
ENV = dict(os.environ, PYTHONUTF8="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
           MKL_NUM_THREADS="1", OPENCV_LOG_LEVEL="SILENT", NO_PROXY="127.0.0.1,localhost")


def stamp():
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def save(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def wait_until(read, seconds=8., period=.07, name="condition"):
    end = time.monotonic()+seconds
    while True:
        value=read()
        if value:
            return value
        if time.monotonic()>end:
            raise AssertionError("timed out waiting for "+name)
        time.sleep(period)


class App:
    def __init__(self, mode="", source="blocked"):
        self.mode,self.source=mode,source
        self.stderr_bytes=0

    def drain(self):
        # Drain diagnostics independently. Only the byte count is kept, never the text.
        while block:=self.process.stderr.buffer.read1(4096):
            self.stderr_bytes+=len(block)

    def __enter__(self):
        self.process=sp.Popen([str(PYTHON),"-X","utf8","-m","tools.webqa.fixture"], cwd=ROOT, env=ENV,
                              creationflags=HIDDEN, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, encoding="utf8")
        self.reader=threading.Thread(target=self.drain,daemon=True,name="isolated-diagnostic-drain")
        self.reader.start()
        flags = ["--"+self.mode] if self.mode else []
        hello=self.ask(json.dumps(dict(flags=flags,source=self.source)))
        self.url,self.port=hello["url"],hello["port"]
        self.pid=hello["pid"]
        return self

    def ask(self, op):
        self.process.stdin.write(op+"\n")
        self.process.stdin.flush()
        raw=self.process.stdout.readline()
        if not raw:
            raise RuntimeError("isolated server pipe closed")
        return json.loads(raw)

    def restart(self):
        result=self.ask("restart")
        self.url,self.port=result["url"],result["port"]

    def state(self):
        return self.ask("state")

    def stats(self):
        return self.ask("stats")

    def invite(self):
        return self.ask("invite")["url"]

    def __exit__(self,*_):
        try:
            if self.process.poll() is None:
                self.final=self.ask("finish")
                self.process.wait(8)
                assert self.process.returncode==0
        finally:
            if self.process.poll() is None:
                self.process.terminate()
                self.process.wait(5)
            self.process.stdin.close()
            self.process.stdout.close()
            self.reader.join(3)
            self.process.stderr.close()
            if self.reader.is_alive():
                raise RuntimeError("diagnostic reader still open")


class Browser:
    def __init__(self):
        self.pages={}
        self.external=[]
        self.failures=[]
        self.requests=0
        self.number=0
        self.ws=None

    def __enter__(self):
        self.tmp=tempfile.TemporaryDirectory(prefix="lb-chrome-",ignore_cleanup_errors=True)
        args = [str(CHROME), "--user-data-dir="+self.tmp.name, "--remote-debugging-port=0",
                "--remote-debugging-address=127.0.0.1", "--headless=new", "--no-first-run",
                "--no-default-browser-check", "--no-proxy-server", "--disable-background-networking",
                "--disable-sync", "--disable-component-update", "--disable-extensions", "--disable-default-apps",
                "--disable-search-engine-choice-screen", "--disable-features=Translate,MediaRouter,OptimizationHints",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--metrics-recording-only",
                "--mute-audio", "--window-size=1440,900","about:blank"]
        self.process=sp.Popen(args,creationflags=HIDDEN, stdout=sp.DEVNULL,stderr=sp.DEVNULL,env=ENV)
        try:
            portfile=Path(self.tmp.name)/"DevToolsActivePort"
            def ready():
                if self.process.poll() is not None:
                    raise RuntimeError("Chrome exited at startup")
                if portfile.exists():
                    lines=portfile.read_text(encoding="ascii").splitlines()
                    return lines if len(lines)==2 else None
            port,endpoint = wait_until(ready,20,name="temporary Chrome profile")
            self.ws=websocket.create_connection("ws://127.0.0.1:"+port+endpoint,timeout=20,
                                                 suppress_origin=True,http_proxy_host=None)
            self.version=self.call("Browser.getVersion")["product"]
            target=next(t for t in self.call("Target.getTargets")["targetInfos"] if t["type"]=="page")
            self.first=Page(self,target["targetId"])
            return self
        except BaseException:
            self.__exit__()
            raise

    def event(self, message):
        m,p=message.get("method"),message.get("params",{})
        if m=="Network.requestWillBeSent":
            u=urlsplit(p["request"]["url"])
            self.requests+=1
            if u.scheme not in ("about","file","blob","data") and not (u.scheme=="http" and u.hostname=="127.0.0.1"):
                self.external.append(u.scheme+"://"+str(u.hostname))
        if m=="Runtime.exceptionThrown":
            e=p["exceptionDetails"]
            self.failures.append(dict(kind="exception",file=urlsplit(e.get("url","")).path.split("/")[-1],
                                      line=e.get("lineNumber",-1)+1,column=e.get("columnNumber"),
                                      message=e.get("exception",{}).get("className",e.get("text",""))))
        if m=="Log.entryAdded":
            log=p["entry"]
            if log.get("level")=="error" and log.get("source")!="network":
                self.failures.append(dict(kind=log.get("source"),line=log.get("lineNumber"),
                                          message="browser error"))

    def call(self,method,params=None,session=None):
        self.number+=1
        msg=dict(id=self.number,method=method,params=params or {})
        if session:
            msg["sessionId"]=session
        self.ws.send(json.dumps(msg))
        while True:
            result=json.loads(self.ws.recv())
            if result.get("id")==self.number:
                if "error" in result:
                    raise RuntimeError(method+" failed "+str(result["error"]["code"]))
                return result.get("result",{})
            self.event(result)

    def new(self):
        return Page(self,self.call("Target.createTarget",{"url":"about:blank"})["targetId"])

    def __exit__(self,*_):
        # Keep only this driver's private Chrome descendants, with identity checks for PID reuse.
        try:
            owned=psutil.Process(self.process.pid).children(recursive=True) if self.process.poll() is None else []
        except psutil.NoSuchProcess:
            owned=[]
        handles={}
        unverifiable=[]
        for proc in owned:
            try:
                if proc.is_running():
                    handles[proc.pid]=_winapi.OpenProcess(0x100000,False,proc.pid)  # SYNCHRONIZE
            except (OSError,psutil.Error):
                if proc.is_running():
                    unverifiable.append(proc.pid)
        if self.ws:
            with contextlib.suppress(Exception):
                self.call("Browser.close")
            self.ws.close()
        forced=False
        try:
            self.process.wait(10)
        except sp.TimeoutExpired:
            forced=True
            self.process.terminate()
            self.process.wait(5)
        finally:
            # A terminated Windows process can retain its PID as long as a counter handle
            # is held. Use the signalled process handle as the exit criterion.
            end=time.perf_counter()+6
            try:
                left=[pid for pid,h in handles.items() if _winapi.WaitForSingleObject(
                    h,max(0,int((end-time.perf_counter())*1000)))!=_winapi.WAIT_OBJECT_0]
            finally:
                for h in handles.values():
                    _winapi.CloseHandle(h)
                self.tmp.cleanup()
        self.shutdown=dict(tracked=len(owned),handles=len(handles),remaining=len(left),
                           unknown=len(unverifiable),forced=forced,
                           root_exited=self.process.poll() is not None,profile_removed=not Path(self.tmp.name).exists())
        if left or unverifiable or forced or not self.shutdown["profile_removed"]:
            raise AssertionError("private Chrome did not shut down cleanly")


class Page:
    def __init__(self,browser,target):
        self.browser,self.target=browser,target
        self.session=browser.call("Target.attachToTarget",dict(targetId=target,flatten=True))["sessionId"]
        browser.pages[target]=self
        for name in ("Page","Runtime","Log","Network"):
            self.call(name+".enable")
        self.call("Network.setCacheDisabled",cacheDisabled=True)
        self.call("Network.setBlockedURLs",urls=["https://*","wss://*","ws://*","ftp://*"])
        self.size(1440,900)

    def call(self,method,**params):
        return self.browser.call(method,params,self.session)

    def size(self,w,h):
        self.call("Emulation.setDeviceMetricsOverride",width=w,height=h,deviceScaleFactor=1,mobile=False)

    def js(self,expr):
        result=self.call("Runtime.evaluate",expression=expr,awaitPromise=True,returnByValue=True,userGesture=True)
        if "exceptionDetails" in result:
            info=result["exceptionDetails"]
            raise AssertionError("page check failed: "+info.get("exception",{}).get("className","unknown"))
        return result["result"].get("value")

    def add_script(self,script):
        self.call("Page.addScriptToEvaluateOnNewDocument",source=script)

    def wait(self,test,timeout=8):
        return wait_until(lambda:self.js(test),timeout,name=test[:92])

    def navigate(self,url):
        u=urlsplit(url)
        assert (u.scheme=="http" and u.hostname=="127.0.0.1") or (u.scheme=="file" and u.path.endswith("/liubai.html"))
        self.call("Page.navigate",url=url)
        if u.scheme=="file":
            self.wait("document.readyState==='complete' && !!document.querySelector('#main .workspace')")
        else:
            self.ready()

    def ready(self):
        self.wait("document.readyState==='complete' && !!document.querySelector('#screen[data-seq]')",12)
        self.wait("document.querySelector('#screen')?.dataset.connected==='true'",8)

    def reload(self):
        # Page.reload can return before the former document has been replaced.
        origin=self.js("performance.timeOrigin")
        self.call("Page.reload",ignoreCache=True)
        self.wait("performance.timeOrigin!=="+str(origin)+" && performance.getEntriesByType('navigation')[0]?.type==='reload'")
        self.ready()

    def select(self):
        self.call("Page.bringToFront")
        self.wait("document.visibilityState==='visible'")

    def press(self,key,code=0,modifiers=0):
        for kind in ["keyDown","keyUp"]:
            self.call("Input.dispatchKeyEvent",type=kind,key=key,code=key,
                      modifiers=modifiers,windowsVirtualKeyCode=code,nativeVirtualKeyCode=code)

    def fill(self,selector,value):
        self.wait("!!document.querySelector("+json.dumps(selector)+")?.getClientRects().length")
        self.js("document.querySelector("+json.dumps(selector)+").select()")
        self.call("Input.insertText",text=value)

    def click_at(self,x,y):
        for action in ("mousePressed","mouseReleased"):
            self.call("Input.dispatchMouseEvent",type=action,x=x,y=y,button="left",clickCount=1)

    def click(self,a,selector=False):
        if a not in ("stop_inputs","cancel","exit","sample_abort"):
            self.wait("!document.querySelector('#screen[aria-busy=true]')")
        q=a if selector else '[data-a="'+a+'"]'
        where=self.wait("""(()=>{ const e=[...document.querySelectorAll("""+json.dumps(q)+""")]
          .find(e=>e.getClientRects().length && !e.disabled &&
            (!document.querySelector('dialog[open]') || !!e.closest('dialog')));
          if(!e)return null; e.scrollIntoView({block:'nearest',inline:'nearest'});
          const r=e.getBoundingClientRect(); const x=r.left+r.width/2, y=r.top+r.height/2;
          if(!e.contains(document.elementFromPoint(x,y)))return null;
          return [x,y] })()""",6)
        self.click_at(*where)
        self.wait("!document.querySelector('#screen[aria-busy=true]')")

    def shot(self,path):
        self.js("new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
        data=self.call("Page.captureScreenshot",format="png",fromSurface=True,captureBeyondViewport=False)
        path.parent.mkdir(exist_ok=True,parents=True)
        with path.open("xb") as f:
            f.write(base64.b64decode(data["data"]))

    def close(self):
        self.browser.call("Target.closeTarget",dict(targetId=self.target))
        self.browser.pages.pop(self.target,None)
