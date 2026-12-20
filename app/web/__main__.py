"""Run from the repository with python -m app.web."""
import argparse
import multiprocessing as mp
import os
from pathlib import Path
import sys
import tempfile

from .service import Instance, Service


def options(argv=None):
    parser = argparse.ArgumentParser(description="留白 · 本机 Web 工作台", allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    for name, help_text in (("demo", "模拟回放"), ("auto", "自动播放 12 步模拟回放"),
                            ("sample", "仅在页面可见后试播已校验公开样片"),
                            ("smoke", "独立临时目录自检，完成后退出")):
        modes.add_argument("--" + name, dest="mode", action="store_const", const=name, help=help_text)
    return parser.parse_args(argv).mode or ""


def launch(mode, profile, runtime, browse, *, map_client=None):
    with Instance(runtime) as instance:
        if not instance.primary:
            browse(instance.reopen())
            print("已打开现有留白。保留原会话及其授权。")
            return
        provider = None
        if map_client is not None:
            from .models import ModelProvider
            if mode or not map_client.check_model().get("available"):
                raise RuntimeError("未确认复核权限")
            provider = ModelProvider(map_client, simulated=False)
        with Service(profile, mode, model_provider=provider) as app:
            instance.announce(app.server)
            print("留白在本机运行。重开请再次运行 web.cmd。退出请点页面中的「退出助手」或在此按 Ctrl+C。", flush=True)
            browse(app.server.invite())
            while app.owner.is_alive():
                app.owner.join(.5)


def main():
    mode = options()
    if mode == "smoke":
        from .smoke import exercise
        with tempfile.TemporaryDirectory(prefix="liubai-smoke-") as tmp:
            exercise(Path(tmp))
        return
    profile = Path(__file__).resolve().parents[2] / "local"
    runtime = Path(os.environ["LOCALAPPDATA"]) / "Liubai" / "web"
    try:
        launch(mode, profile, runtime, os.startfile)
    except KeyboardInterrupt:
        return
    except (OSError, RuntimeError):
        print("留白未能正常运行，请检查默认浏览器、现有实例和本地文件权限。", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    mp.freeze_support()
    main()
