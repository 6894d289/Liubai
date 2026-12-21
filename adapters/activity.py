"""Opt-in Windows activity. Never obtain a window title, key, document or URL."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import PureWindowsPath
import sys


GROUPS = {
    "网页": {"msedge", "chrome", "firefox", "brave", "vivaldi", "opera"},
    "文档": {"winword", "excel", "powerpnt", "wps", "et", "wpp", "onenote", "notepad",
             "obsidian", "typora", "notion", "soffice", "soffice.bin"},
    "文献": {"zotero", "acrord32", "acrobat", "sumatrapdf", "foxitpdfreader"},
    "开发": {"code", "devenv", "pycharm64", "idea64", "cursor", "rstudio",
             "windowsterminal", "powershell", "pwsh", "cmd", "codex"},
    "沟通": {"wechat", "weixin", "wecom", "wxwork", "zoom", "ms-teams", "teams",
             "slack", "qq", "dingtalk", "feishu"},
}


def category(path):
    name = PureWindowsPath(path).stem.casefold()
    return next((group for group, names in GROUPS.items() if name in names), "其他")


class LastInput(ct.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def elapsed_ticks(current, last):
    # LASTINPUTINFO uses DWORD tick counts. A small backwards jump isn't 49 days idle.
    elapsed = (current - last) & 0xFFFFFFFF
    return elapsed // 1000 if elapsed < 0x80000000 else None


class WindowsProbe:
    """Instantiated only by the explicit Windows switch. All handles are short-lived."""

    def __init__(self):
        if sys.platform != "win32":
            raise OSError("仅支持 Windows")
        kernel = ct.WinDLL("kernel32", use_last_error=True)
        user = ct.WinDLL("user32", use_last_error=True)

        def bind(lib, name, result, *params):
            fn = getattr(lib, name)
            fn.argtypes = params
            fn.restype = result
            return fn

        self.last_input = bind(user, "GetLastInputInfo", wt.BOOL, ct.POINTER(LastInput))
        self.ticks = bind(kernel, "GetTickCount", wt.DWORD)
        self.foreground = bind(user, "GetForegroundWindow", wt.HWND)
        self.thread_pid = bind(user, "GetWindowThreadProcessId", wt.DWORD,
                               wt.HWND, ct.POINTER(wt.DWORD))
        self.open_process = bind(kernel, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
        self.image_name = bind(kernel, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE,
                               wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD))
        self.close_handle = bind(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)

    def _category(self):
        hwnd = self.foreground()
        pid = wt.DWORD()
        if not hwnd or not self.thread_pid(hwnd, ct.byref(pid)) or not pid.value:
            return None
        handle = self.open_process(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            buf = ct.create_unicode_buffer(2048)
            n = wt.DWORD(len(buf))
            if self.image_name(handle, 0, buf, ct.byref(n)):
                return category(buf.value)
            return None
        finally:
            self.close_handle(handle)

    def idle_seconds(self):
        info = LastInput(ct.sizeof(LastInput), 0)
        return elapsed_ticks(self.ticks(), info.dwTime) if self.last_input(ct.byref(info)) else None

    def read(self):
        return self.idle_seconds(), self._category()


@dataclass
class Activity:
    """Only the current category, aggregate changes and recent activity remain in memory."""
    idle: int | None = None
    group: str | None = None
    changes: int = 0
    at: float | None = None
    active_at: float | None = None

    def update(self, at, idle, group):
        if self.at is not None and (at < self.at or at - self.at > 12):
            self.active_at = self.group = None
        group = group if group in GROUPS or group == "其他" else None
        if group and self.group and self.group != group:
            self.changes += 1
        self.at, self.idle, self.group = at, idle, group
        if idle is not None and 0 <= idle <= 4:
            self.active_at = at

    def break_signals(self, now):
        if (self.active_at is not None and self.at is not None and 0 <= now-self.at <= 6
                and self.idle is not None and 15 <= self.idle <= 60
                and 12 <= now-self.active_at <= 70):
            return ("change", "pause")
        return ()

    def text(self):
        if self.at is None:
            return "等待首次采样"
        idle = f"空闲 {self.idle} 秒" if self.idle is not None else "空闲未知"
        return f"{self.group or '类别未知'}  ·  {idle}  ·  切换 {self.changes} 次"
