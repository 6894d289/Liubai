# -*- coding: utf-8 -*-
"""Double-click launch. The application remains usable without vision packages."""
from pathlib import Path
import os
import sys

if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    os.chdir(root)
    sys.path.insert(0, str(root))
    try:
        venv = root / ".venv"
        exe = venv / "Scripts" / ("python.exe" if "--smoke" in sys.argv else "pythonw.exe")
        if exe.is_file() and Path(sys.prefix) != venv:
            import subprocess
            proc = subprocess.Popen([str(exe), "-X", "utf8", "-m", "app.web", *sys.argv[1:]], cwd=root)
            if "--smoke" in sys.argv:
                sys.exit(proc.wait())
        else:
            from app.web.__main__ import main
            main()
    except Exception as exc:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"未能启动（{type(exc).__name__}）。请运行同目录的 web.cmd 查看信息。", "留白", 16)
