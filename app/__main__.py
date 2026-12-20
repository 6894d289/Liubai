"""Start from project root using py -3.12 -X utf8 -m app."""
import argparse
import tkinter as tk
from pathlib import Path

from .window import Window


def main():
    parser=argparse.ArgumentParser(description="留白 · 电脑端桌面专注助手")
    parser.add_argument("--demo",action="store_true",help="打开模拟回放")
    parser.add_argument("--auto",action="store_true",help="自动播放模拟演示")
    parser.add_argument("--sample",action="store_true",help="试播公开样片，设备保持关闭")
    parser.add_argument("--smoke",action="store_true",help="只运行隔离的窗口自检")
    args=parser.parse_args()
    if args.sample and (args.demo or args.auto or args.smoke):
        parser.error("请单独选择 --sample")
    if args.smoke:
        from tools.smoke import exercise
        exercise()
        return
    root=tk.Tk()
    root.withdraw()
    window=Window(root,Path(__file__).resolve().parents[1]/"local",demo=args.demo,auto=args.auto)
    root.deiconify()
    try:
        if args.sample:
            window.show_sample()
        root.mainloop()
    finally:
        if not window.closed:
            window.close()


if __name__=="__main__":
    main()
