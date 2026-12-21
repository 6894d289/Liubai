"""One optional WebView2 child per local server. No GUI imports in the workbench."""
from importlib.util import find_spec
import os
from pathlib import Path
import threading
import time


def _child(url, pipe, position):
    # The webview only needs a one-use invitation, never the MAP credentials.
    os.environ.pop("MAP_API_KEY", None)
    try:
        from .native_pet import run
        run(url, pipe, position)
    except Exception:
        # Startup errors can contain the invitation. Signal failure by closing the pipe.
        pass
    finally:
        pipe.close()


class DesktopPet:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = self.pipe = None
        self.closing = threading.Event()

    def open(self, url):
        with self.lock:
            if self.closing.is_set():
                return False
            if self.process and self.process.is_alive():
                return True
            self._stop()
            try:
                if os.name != "nt" or find_spec("webview") is None:
                    return False
                from multiprocessing import get_context
                position = Path(os.environ["LOCALAPPDATA"]) / "Liubai/web/pet-position.json"
                ctx = get_context("spawn")
                self.pipe, child = ctx.Pipe()
                with child:
                    proc = ctx.Process(target=_child, args=(url, child, position), daemon=True)
                    proc.start()
                    self.process = proc
                # Wait on the HTTP worker only. A window is ready after SSE login.
                deadline = time.monotonic() + 9
                while not self.closing.is_set() and time.monotonic() < deadline:
                    if self.pipe.poll(.1):
                        if self.pipe.recv() == "ready":
                            return True
                        break
            except (OSError, EOFError, ImportError, KeyError, RuntimeError, ValueError):
                pass
            self._stop()
            return False

    def _stop(self):
        if self.pipe:
            try:
                self.pipe.send("close")
            except OSError:
                pass
            self.pipe.close()
            self.pipe = None
        if self.process:
            # WebView2 waits up to 3 s to release its private browser profile.
            self.process.join(5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(1)
            self.process = None

    def close(self, *, final=False):
        if final:
            self.closing.set()
        with self.lock:
            self._stop()
