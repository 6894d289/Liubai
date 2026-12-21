"""WebView2-only, non-activating pet host. Imported solely in the optional UI child."""
import ctypes
import json
import os
from time import monotonic
from urllib.parse import urlsplit


def _axis(value, low, high, margin):
    if value <= low + margin:
        return low
    if value >= high - margin:
        return max(low, high)
    return value


def _window_apis(form):
    # Win32 styles stay 32-bit. HWNDs and all native pointers must be pointer-sized.
    user, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    ptr, integer, uint = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint
    user.GetWindowLongW.argtypes = [ptr, integer]
    user.SetWindowLongW.argtypes = [ptr, integer, integer]
    user.SetWindowPos.argtypes = [ptr, ptr, integer, integer, integer, integer, uint]
    user.ShowWindow.argtypes = [ptr, integer]
    user.GetDpiForWindow.argtypes = [ptr]
    user.GetDpiForWindow.restype = uint
    dwm.DwmSetWindowAttribute.argtypes = [ptr, uint, ptr, uint]
    dwm.DwmExtendFrameIntoClientArea.argtypes = [ptr, ptr]
    return form.Handle.ToInt64(), user, dwm


def run(url, pipe, position):
    import webview

    target = urlsplit(url)
    if (target.scheme != "http" or not target.port or target.netloc != f"127.0.0.1:{target.port}"
            or not target.path.endswith("/pet.html") or target.query or not target.fragment):
        raise ValueError("Expected a local pet invitation")
    page = url.partition("#")[0]
    origin = f"http://{target.netloc}"
    # Automatic event wake after explicit opt-in also needs an AudioContext.
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        "--autoplay-policy=no-user-gesture-required --disable-background-networking"
    )
    webview.settings["ALLOW_FILE_URLS"] = False
    pet = webview.create_window("留白 · 桌面伙伴", url, width=220, height=216, min_size=(220, 216),
                                transparent=True, frameless=True, hidden=True, resizable=False,
                                easy_drag=False, shadow=False, focus=False, on_top=True)
    pet.events.initialized += lambda renderer: renderer == "edgechromium"

    def configure():
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind as Kind
        from Microsoft.Web.WebView2.Core import CoreWebView2PermissionState as State
        from Microsoft.Win32 import SystemEvents
        from System.Drawing import Color, Point
        from System.Windows.Forms import Screen, Timer

        form = pet.native
        view = form.webview
        # pywebview 6.2.1 otherwise calls Focus/Activate, injects a JS bridge and
        # interprets every postMessage as an RPC. Use only the native message event.
        form.Shown -= form.on_shown
        SystemEvents.UserPreferenceChanged -= form.on_system_theme_changed  # Keep Mica off.
        view.NavigationStarting -= form.browser.on_navigation_start
        view.NavigationCompleted -= form.browser.on_navigation_completed
        view.WebMessageReceived -= form.browser.on_script_notify
        view.CoreWebView2InitializationCompleted -= form.browser.on_webview_ready
        form.BackColor = Color.Black
        view.DefaultBackgroundColor = Color.Transparent
        hwnd, user, dwm = _window_apis(form)

        def no_activation():
            # WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, clear WS_EX_APPWINDOW.
            style = user.GetWindowLongW(hwnd, -20)
            user.SetWindowLongW(hwnd, -20, (style | 0x80 | 0x08000000) & ~0x40000)

        no_activation()
        ready = closing = False
        drag = snap = None
        timer = Timer()

        def move(x, y):
            user.SetWindowPos(hwnd, 0, x, y, 0, 0, 0x0015)  # no size, z-order or activation

        def bounded(x, y, margin):
            area = Screen.FromPoint(Point(x+form.Width//2, y+form.Height//2)).WorkingArea
            return (_axis(x, area.Left, area.Right-form.Width, margin),
                    _axis(y, area.Top, area.Bottom-form.Height, margin))

        def show():
            try:
                x, y = json.loads(position.read_text(encoding="utf-8"))
                if not all(type(v) is int and abs(v) < 100000 for v in (x, y)):
                    raise ValueError
            except (OSError, TypeError, ValueError):
                area = Screen.PrimaryScreen.WorkingArea
                x, y = area.Right-form.Width-24, area.Bottom-form.Height-24
            # The initial WinForms hidden Show/Hide resets extended styles. Remove
            # pywebview's opaque Mica backdrop and let DWM blend the entire client.
            no_activation()
            dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(ctypes.c_int(1)), 4)
            margins = (ctypes.c_int * 4)(-1, -1, -1, -1)
            dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
            move(*bounded(x, y, 0))
            user.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            try:
                pipe.send("ready")
            except OSError:
                request_close()

        def message(_, e):
            nonlocal ready, drag, snap
            if e.Source.partition("#")[0] != page:
                return
            data = json.loads(e.WebMessageAsJson)
            if not isinstance(data, dict):
                return
            if data.get("liubai") == "ready" and not ready:
                ready = True
                show()
                return
            if not ready or data.get("liubai") != "drag":
                return
            phase, x, y = data.get("phase"), data.get("x"), data.get("y")
            if not all(isinstance(v, (int, float)) and abs(v) < 100000 for v in (x, y)):
                return
            if phase == "start":
                timer.Stop()
                drag = form.Left, form.Top, x, y, user.GetDpiForWindow(hwnd)/96
            elif drag and phase in ("move", "end"):
                left, top, start_x, start_y, scale = drag
                a, b = left+round((x-start_x)*scale), top+round((y-start_y)*scale)
                move(a, b)
                if phase == "end":
                    drag = None
                    dest = bounded(a, b, round(24*scale))
                    try:
                        position.parent.mkdir(parents=True, exist_ok=True)
                        position.write_text(json.dumps(dest), encoding="utf-8")
                    except OSError:
                        pass
                    if dest != (a, b):
                        snap = monotonic(), a, b, *dest
                        timer.Start()

        def ease(*_):
            at, x, y, dx, dy = snap
            t = max(0., 1-(monotonic()-at)/.14)**3
            move(round(dx+(x-dx)*t), round(dy+(y-dy)*t))
            if not t:
                timer.Stop()

        def permission(core, e):
            allow = (ready and e.PermissionKind == Kind.Microphone
                     and core.Source.partition("#")[0] == page
                     and e.Uri.partition("#")[0] in (page, origin, origin+"/"))
            e.SavesInProfile = False
            e.State = State.Allow if allow else State.Deny

        def request_close(*_):
            nonlocal closing
            closing = True  # Dispose after the current WebView2 callback returns.

        def initialize(sender, e):
            if not e.IsSuccess:
                request_close()
                return
            core = sender.CoreWebView2
            core.Settings.AreDevToolsEnabled = False
            core.Settings.AreDefaultContextMenusEnabled = False
            core.Settings.AreBrowserAcceleratorKeysEnabled = False
            core.Settings.IsStatusBarEnabled = False
            core.Settings.IsZoomControlEnabled = False
            core.PermissionRequested += permission
            core.WindowCloseRequested += request_close
            core.NewWindowRequested += lambda _, ev: setattr(ev, "Handled", True)
            core.NavigationStarting += lambda _, ev: setattr(ev, "Cancel", ev.Uri.partition("#")[0] != page)
            core.WebMessageReceived += message
            core.Navigate(url)

        timer.Interval = 15
        timer.Tick += ease
        view.CoreWebView2InitializationCompleted += initialize

        def watch(*_):
            try:
                if not closing and (not pipe.poll() or pipe.recv() != "close"):
                    return
            except (OSError, EOFError):
                pass
            monitor.Stop()
            form.Close()

        monitor = Timer()
        monitor.Interval = 120
        monitor.Tick += watch
        monitor.Start()

    pet.events.before_show += configure
    webview.start(gui="edgechromium", http_server=False, private_mode=True)
