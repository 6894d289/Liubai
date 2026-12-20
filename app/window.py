"""One-window desktop application. All device inputs default to off."""
from __future__ import annotations

import os
import sqlite3
import tkinter as tk
from tkinter import ttk
from pathlib import Path
import time

from adapters.replay import STORY, TASK, STEP, dispatch
from coach.contracts import Card
from coach.intents import parse
from coach.notebook import Notebook, SCOPES, clean
from coach.session import Session, span
from .presentation import countdown, entry_display, phone_label
from .sensors import Sensors
from .sensor_panel import SensorPanel
from .widgets import (PAPER,WHITE,INK,MUTED,SUBTLE,PINE,DEEP,MINT,FOG,LINE,GOLD,HONEY,TERRA,
                      Button,Landscape,box,dispose,font,label,line,logo,pill,short)


class Window:
    def __init__(self, root, data_dir: Path, *, demo=False, auto=False, demo_ms=4800, clock=time.monotonic):
        self.root=root
        self.data_dir=Path(data_dir)
        self.clock=clock
        self.live_book=Notebook(self.data_dir/"progress.sqlite3")
        self.demo_book=Notebook()
        self.demo=demo or auto
        self.step=0
        self.free=False
        self.autoplay=auto
        self.demo_ms=demo_ms
        self.next_auto=self.clock()+self.demo_ms/1000
        self.closed=False
        self.view=None
        self.pane=None
        self.tick_id=None
        self.redraw_id=None
        self.clockbase=self.clock()
        self.ui={}
        self.buttons={}
        self.hint=tk.StringVar()
        self.message=tk.StringVar()
        self.task_text=tk.StringVar()
        self.scope=tk.StringVar(value="报告")
        self.allow=tk.BooleanVar(value=True)
        self.daily_form=("", "报告", True)
        self.last_notice=""
        self.task_input=None
        self.input=None
        self.live=Session(self.live_book,simulated=False)
        self.sensors=Sensors(self.live)
        self.sensor_panel=None
        self.story=Session(self.demo_book,simulated=True)
        self.s=self.story if self.demo else self.live
        if self.demo:
            self.story.start(TASK)
        root.configure(bg=PAPER)
        screen_w,screen_h=root.winfo_screenwidth(),root.winfo_screenheight()
        width=min(1130,max(936,screen_w-56))
        height=min(758,max(615,screen_h-99))
        self.width,self.height=width,height
        self.compact=height<706 or width<1030
        root.geometry(f"{width}x{height}+{max(0,(screen_w-width)//2)}+{max(0,(screen_h-height-42)//2)}")
        root.minsize(936,615)
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.bind("<Escape>",lambda _:self.dismiss() if self.pane else self.stop_auto())
        root.bind("<Control-Return>",lambda _:self.enter())
        root.bind("<Configure>",self.resize,add="+")
        root.option_add("*Font",font(14))
        root.option_add("*TCombobox*Listbox.font",font(14))
        style=ttk.Style(root)
        style.configure("Group.TCombobox",padding=4)
        self.draw()
        self.tick_id=root.after(200,self.tick)

    def resize(self,e):
        if e.widget!=self.root or self.closed or e.width<100 or e.height<100:
            return
        self.width,self.height=e.width,e.height
        updated=e.height<706 or e.width<1030
        if updated!=self.compact and not self.pane:
            self.compact=updated
            if self.redraw_id:
                self.root.after_cancel(self.redraw_id)
            self.redraw_id=self.root.after(70,self.after_resize)

    def after_resize(self):
        self.redraw_id=None
        if not self.pane:
            self.draw()

    @property
    def notebook(self):
        return self.demo_book if self.demo else self.live_book

    def tip(self,text=""):
        self.hint.set(text)

    def safe(self,fn):
        def action():
            try:
                self.tip("")
                return fn()
            except ValueError as exc:
                self.tip(str(exc))
            except (sqlite3.Error,OSError):
                self.tip("本地记录不可用，请检查文件权限或稍后重试。")
        return action

    def btn(self,parent,key,title,fn,style="plain",**kwargs):
        kwargs.setdefault("height",31 if self.compact else 35)
        kwargs.setdefault("px",13 if self.compact else 14)
        kwargs.setdefault("padx",11 if self.compact else 14)
        widget=Button(parent,title,self.safe(fn),style=style,**kwargs)
        self.buttons[key]=widget
        return widget

    def entry(self,parent,var,*,px=15):
        return tk.Entry(parent,textvariable=var,font=font(px),insertbackground=PINE,
                        bg=WHITE,fg=INK,relief="flat",bd=0,highlightbackground="#C8D7D0",
                        highlightcolor=PINE,highlightthickness=1,selectbackground=PINE,
                        selectforeground=WHITE,width=10)

    def cmd_button(self,parent,cmd,title,style="plain",key=None,**kwargs):
        return self.btn(parent,key or cmd,title,lambda:self.act(cmd),style,**kwargs)

    def set_title(self):
        s=self.s
        mode="模拟回放" if self.demo else "日常专注"
        reminder="有一条提醒  ·  " if s.current_prompt else ""
        active = ("摄像头开启  ·  " if self.sensors.mode=="camera" else "")
        active += "活动统计开启  ·  " if self.sensors.windows else ""
        title=f"{active}{reminder}留白  ·  {mode}    |    MiniCPM 桌面专注助手 · 电脑原型"
        if title!=getattr(self,"_title",None):
            self.root.title(title)
            self._title=title

    def sensor_page(self):
        if not self.demo:
            self.sensor_panel=SensorPanel(self)

    def show_sample(self):
        """Same isolated path as the preview button. No live source is a fallback."""
        if self.demo or self.live.open or self.sensors.active:
            raise ValueError("仅能在日常任务开始前试播公开样片。")
        self.sensor_page()
        self.sensor_panel.start_camera("sample")

    def leave_sensor_page(self):
        if self.sensor_panel:
            self.sensor_panel.leave()
            self.sensor_panel=None

    def stop_devices(self):
        self.sensors.close()
        self.draw()
        self.tip("已停止所有感知。可以继续使用文字和按钮。")

    def refresh_sensors(self):
        source=self.sensors
        if self.demo:
            text="模拟回放  ·  无设备输入  ·  模型未联网"
        elif source.mode=="sample":
            text="公开样片  ·  无设备输入"
        else:
            text="离线  ·  摄像头"+("开启" if source.mode=="camera" else "关闭")
            text+="  ·  活动统计"+("开启" if source.windows else "关闭")
        if self.ui.get("privacy") and self.ui["privacy"].cget("text")!=text:
            self.ui["privacy"].configure(text=text,fg=PINE if source.active else SUBTLE)
        if self.ui.get("stop_inputs"):
            button=self.ui["stop_inputs"]
            if source.active and not button.winfo_manager():
                button.pack(side="left",padx=(12,0))
            elif not source.active and button.winfo_manager():
                button.pack_forget()
        if self.ui.get("sensing"):
            detail=source.description() if source.feed else ""
            if source.windows:
                detail+=("  /  " if detail else "")+source.activity.text()
            detail=detail or "默认关闭。也可以直接报备使用手机。"
            if self.ui["sensing"].cget("text")!=detail:
                self.ui["sensing"].configure(text=detail)
        self.set_title()

    def header(self,parent):
        head=box(parent,WHITE,height=58 if self.compact else 68)
        head.pack(fill="x")
        head.pack_propagate(False)
        row=box(head)
        row.pack(fill="both",expand=True,padx=21 if self.compact else 28)
        logo(row).pack(side="left")
        label(row,"留白",px=22,bold=True).pack(side="left",padx=(11,14))
        box(row,LINE,width=1,height=19).pack(side="left")
        label(row,"桌面专注助手",px=14,fg=MUTED).pack(side="left",padx=14)
        tabs=box(row,FOG)
        tabs.place(relx=.5,rely=.5,anchor="center")
        for is_demo,name,title in [(False,"daily","日常专注"),(True,"demo","模拟回放")]:
            self.btn(tabs,name,title,lambda d=is_demo:self.switch(d),
                     "tab" if self.demo==is_demo else "ghost",width=110,height=31).pack(side="left",padx=3,pady=3)
        self.btn(row,"notes","进度与偏好",self.notebook_page,"plain",px=13).pack(side="right")
        if not self.demo:
            self.btn(row,"sensors","感知与校准",self.sensor_page,"soft",px=13).pack(side="right",padx=(0,9))
        else:
            label(row,"●  离线运行",fg=PINE,px=13).pack(side="right",padx=18)
        line(parent)

    def draw(self):
        if self.closed:
            return
        self.leave_sensor_page()
        focus_input=self.input is not None and self.root.focus_get()==self.input
        cursor=self.input.index(tk.INSERT) if focus_input else 0
        self.compact=self.height<706 or self.width<1030
        self.pane=None
        self.task_input=self.input=None
        self.buttons.clear()
        self.ui.clear()
        previous=self.view
        self.view=box(self.root,PAPER)
        self.set_title()
        self.header(self.view)
        foot=box(self.view,PAPER, height=27 if self.compact else 34)
        self.footer=foot
        foot.pack(side="bottom",fill="x")
        foot.pack_propagate(False)
        status=box(foot)
        status.pack(side="right",padx=18)
        self.ui["privacy"]=label(status,fg=SUBTLE,px=12)
        self.ui["privacy"].pack(side="left")
        self.ui["stop_inputs"]=self.btn(status,"stop_inputs","立即停止感知",self.stop_devices,
                                        "red",height=24,px=12,padx=10)
        self.buttons.pop("stop_inputs")
        label(foot,textvariable=self.hint,fg=TERRA,px=13,bold=True).pack(side="left",padx=24)
        body=box(self.view)
        body.pack(fill="both",expand=True,padx=15 if self.compact else 24,pady=(12 if self.compact else 20,0))
        right=box(body,width=290 if self.compact else 329)
        right.pack(side="right",fill="y")
        right.pack_propagate(False)
        left=box(body)
        left.pack(side="left",fill="both",expand=True,padx=(0,13 if self.compact else 18))
        if self.s.state in ("idle","ended"):
            self.setup(left,right)
        else:
            self.workspace(left,right)
        if previous:
            dispose(previous)
        self.view.pack(fill="both",expand=True)
        self.refresh_times()
        self.refresh_sensors()
        if focus_input and self.input:
            self.input.focus_set()
            self.input.icursor(cursor)

    def setup(self,left,right):
        c=self.compact
        s=self.s
        main=box(left,WHITE)
        main.pack(fill="both",expand=True)
        if s.state=="ended":
            summ=s.summary()
            card=Card("这一轮结束了",f"本轮工作 {span(s.active_seconds)}，共 {summ['reminders']} 次屏幕询问。临时约定已清除。",
                      "ended","模拟小结" if self.demo else "本轮小结")
        else:
            card=Card("今天，想推进哪一步？","写下一个具体目标。需要收尾时，告诉我「还差一点」。","ready","日常专注")
        Landscape(main,card,height=164 if c else 211).pack(fill="x")
        area=box(main)
        area.pack(fill="both",expand=True,padx=24 if c else 30,pady=15 if c else 24)
        title=box(area)
        title.pack(fill="x")
        label(title,"本轮目标",px=16,bold=True).pack(side="left")
        if s.state=="ended":
            self.btn(title,"summary","查看上一轮小结",self.summary_page,"ghost",height=27,px=13).pack(side="right")
        else:
            self.btn(title,"example","填入报告示例",self.example,"ghost",height=27,px=13).pack(side="right")
        self.task_input=self.entry(area,self.task_text,px=17)
        self.task_input.pack(fill="x",ipady=9 if not c else 7,pady=(6,13 if c else 20))
        self.task_input.bind("<Return>",lambda _:self.safe(self.begin)())
        scope=box(area)
        scope.pack(fill="x")
        label(scope,"任务类型",px=14,bold=True).pack(side="left",padx=(0,18))
        for category in SCOPES:
            active=self.scope.get()==category
            self.btn(scope,"group_"+category,category,lambda k=category:self.change_scope(k),
                     "soft" if active else "plain",width=74 if not c else 66).pack(side="left",padx=(0,8))
        label(area,"类型只用于匹配你确认的偏好。任务名称和类型一致时才会接续进度。",fg=MUTED,
              px=12 if c else 13,wraplength=515 if c else 590).pack(fill="x",pady=(7,10 if c else 17))
        self.check(area,"允许查一次资料，开始用手机后计时 2 分钟",self.allow).pack(anchor="w")
        note="可手动报备，也可在「感知与校准」试播公开样片。摄像头默认关闭。"
        if self.demo:
            note="模拟事件只在本次演示中使用，不写入日常进度。"
        label(area,note,fg=MUTED,px=12 if c else 13,wraplength=510 if c else 590).pack(fill="x",pady=(4,12))
        strip=box(area)
        strip.pack(fill="x",side="bottom")
        self.btn(strip,"begin","开始模拟" if self.demo else "开始专注   →",self.begin,
                 "primary",height=40 if c else 48,px=16,width=183).pack(side="left")
        self.btn(strip,"from_note","从已存进度继续",self.notebook_page,"ghost").pack(side="left",padx=10)
        tutorial=box(right,WHITE)
        tutorial.pack(fill="both",expand=True)
        inner=box(tutorial)
        inner.pack(fill="both",expand=True,padx=20 if c else 24,pady=18 if c else 23)
        pill(inner,"模拟回放",bg=HONEY,fg=GOLD).pack(anchor="w")
        label(inner,"先体验一分钟",px=20 if c else 23,bold=True).pack(anchor="w",pady=(10,4))
        label(inner,"用虚构的报告任务试一遍。可以随时停下来，自己选择下一步。",fg=MUTED,
              wraplength=240 if c else 274,px=14).pack(anchor="w")
        line(inner,pady=12 if c else 20)
        for number,title,detail in [
            ("01","安静等待","低头写字时，留出思考的时间。"),
            ("02","到时才问","查资料两分钟后，确认是否继续。"),
            ("03","安心收尾","推迟、取消回访，记下下一步。")]:
            row=box(inner)
            row.pack(fill="x",pady=(0,11 if c else 19))
            label(row,number,px=14,fg=PINE,bold=True,family="Consolas").pack(side="left",anchor="n",padx=(0,10),pady=3)
            col=box(row)
            col.pack(side="left",fill="x",expand=True)
            label(col,title,px=15,bold=True).pack(anchor="w")
            label(col,detail,px=13,fg=MUTED,wraplength=206 if c else 235).pack(anchor="w",pady=(3,0))
        self.btn(inner,"demo_manual","逐步查看",lambda:self.switch(True,reset=True),"ghost").pack(side="bottom",fill="x",pady=(4,0))
        self.btn(inner,"demo_play","▶   播放模拟演示",lambda:self.switch(True,auto=True,reset=True),
                 "soft",height=40 if c else 45).pack(side="bottom",fill="x")

    def change_scope(self,k):
        self.scope.set(k)
        self.draw()

    def example(self):
        self.task_text.set(TASK)
        self.scope.set("报告")
        self.draw()
        self.task_input.focus_set()
        self.task_input.icursor(tk.END)

    def check(self,parent,title,variable):
        return tk.Checkbutton(parent,text=title,variable=variable,font=font(14,True),bg=parent.cget("bg"),
                            fg=INK,activebackground=parent.cget("bg"),activeforeground=PINE,selectcolor=WHITE,
                            cursor="hand2",bd=0,highlightthickness=0,padx=1,pady=2,anchor="w")

    def begin(self):
        if not self.task_text.get().strip():
            self.task_input.focus_set()
            self.tip("先写下本轮目标，或选择「填入报告示例」。")
            return
        self.s.start(self.task_text.get(),self.scope.get(),self.allow.get())
        self.clockbase=self.clock()
        if not self.demo:
            self.sensors.begin(self.clockbase)
        self.step=0
        self.free=self.demo and (self.task_text.get()!=TASK or self.scope.get()!="报告" or not self.allow.get())
        self.message.set("")
        self.allow.set(True)
        self.draw()

    def switch(self,demo,auto=False,reset=False,confirm=False):
        if demo==self.demo and not reset:
            return
        if not self.demo and self.live.open and not confirm:
            self.confirm("切换到模拟回放？","切换后会结束当前日常会话，撤销待提醒。已保存的进度仍在本机。",
                         "结束并切换",lambda:self.switch(demo,auto,reset,True))
            return
        self.sensors.close()
        if self.s.open:
            self.s.command("stop")
        if not self.demo:
            self.daily_form=(self.task_text.get(),self.scope.get(),self.allow.get())
        task,scope,allow=("", "报告", True) if demo else self.daily_form
        self.task_text.set(task)
        self.scope.set(scope)
        self.allow.set(allow)
        self.demo=demo
        self.demo_book.close()
        self.story=Session(self.demo_book,simulated=True)
        self.autoplay=bool(demo and auto)
        self.step=0
        self.free=False
        self.message.set("")
        self.s=self.story if demo else self.live
        if demo:
            self.story.start(TASK)
            self.next_auto=self.clock()+self.demo_ms/1000
        self.draw()

    def workspace(self,left,right):
        s=self.s
        c=self.compact
        gap=10 if c else 14
        head=box(left,WHITE)
        head.pack(fill="x")
        row=box(head)
        row.pack(fill="x",padx=17 if c else 22,pady=(12 if c else 15,7))
        pill(row,("模拟任务" if self.demo else "当前任务")+"  /  "+s.scope,
             bg=HONEY if self.demo else MINT,fg=GOLD if self.demo else PINE).pack(side="left")
        self.ui["time"]=label(row,px=15,fg=PINE,bold=True)
        self.ui["time"].pack(side="left",padx=14)
        self.cmd_button(row,"stop","结束","ghost",height=28,px=13,padx=10).pack(side="right")
        if s.state!="resting":
            self.cmd_button(row,"resume" if s.state=="paused" else "pause","继续" if s.state=="paused" else "暂停",
                            "soft" if s.state=="paused" else "plain",height=28,px=13,padx=12).pack(side="right",padx=(0,4))
        text=box(head)
        text.pack(fill="x",padx=18 if c else 24,pady=(0,12 if c else 15))
        label(text,short(s.task,23 if c else 29),px=18 if c else 21,bold=True).pack(side="left")
        if len(s.task)>(23 if c else 29):
            self.btn(text,"full_task","查看",self.agreement,"ghost",height=26,padx=7,px=13).pack(side="right")
        Landscape(head,s.card,height=151 if c else 185).pack(fill="x")
        action=box(head)
        action.pack(fill="x",padx=16 if c else 22,pady=9 if c else 12)
        self.action_row(action)
        if self.demo:
            self.story_panel(left,gap)
        else:
            self.report_panel(left,gap)
        self.command_panel(left)
        self.right_panel(right,gap)

    def action_row(self,row):
        s=self.s
        if s.state=="resting":
            self.cmd_button(row,"return","我回来了   →","primary").pack(side="left")
            label(row,"返回后只显示一次已保存的下一步。",px=13,fg=MUTED).pack(side="left",padx=12)
        elif s.state=="paused":
            self.cmd_button(row,"resume","继续本轮","primary",key="resume_main").pack(side="left")
            label(row,"已取消正在等待的提醒。",px=13,fg=MUTED).pack(side="left",padx=12)
        elif s.dnd:
            self.cmd_button(row,"dnd_off","关闭本轮勿扰","soft",key="unquiet").pack(side="left")
            label(row,"你仍可以主动保存进度或开始休息。",px=13,fg=MUTED).pack(side="left",padx=12)
        elif s.due is not None or s.quiet_until is not None:
            self.cmd_button(row,"cancel","取消回访" if s.due is not None else "结束静默","primary").pack(side="left")
            label(row,"到时只问一次" if s.due is not None else "到时不追问",px=13,fg=MUTED).pack(side="left",padx=13)
        elif s.card.kind=="phone":
            self.cmd_button(row,"allow","还在查资料  +2 分钟","primary").pack(side="left")
            self.btn(row,"put_down","已放下手机",self.phone_down,"soft").pack(side="left",padx=7)
            self.cmd_button(row,"error","误判了","ghost").pack(side="left")
        elif s.card.kind in ("duration","offer","question"):
            if s.card.kind=="offer":
                self.btn(row,"offer_save","先存进度",self.bookmark_page,"primary").pack(side="left")
            self.btn(row,"delay2","再给我 2 分钟",lambda:self.act("later",seconds=120),
                     "soft" if s.card.kind=="offer" else "primary").pack(side="left",padx=(0 if s.card.kind!="offer" else 7,6))
            if s.card.kind!="offer":
                self.cmd_button(row,"think","我在思考","soft").pack(side="left")
            self.cmd_button(row,"decline","这次不用","ghost").pack(side="left",padx=5)
            if s.current_prompt:
                self.cmd_button(row,"error","误判了","ghost").pack(side="left")
        elif s.card.kind=="allowed":
            self.btn(row,"put_down","我已放下手机",self.phone_down,"soft").pack(side="left")
            label(row,"提前结束后不补发提醒。",px=13,fg=MUTED).pack(side="left",padx=12)
        elif s.card.kind=="saved":
            self.btn(row,"edit_save","查看与修改",self.notebook_page,"soft").pack(side="left")
            if s.prompts and s.card.tag=="只提示这一次":
                self.cmd_button(row,"recovered","我已回到任务","plain").pack(side="left",padx=8)
        else:
            self.cmd_button(row,"think","我在思考","soft").pack(side="left")
            self.cmd_button(row,"reported_tired","我有点累","plain").pack(side="left",padx=7)
            if s.prompts and not s.current_prompt:
                self.cmd_button(row,"recovered","已回到任务","ghost").pack(side="left")

    def story_panel(self,parent,gap):
        c=self.compact
        panel=box(parent,WHITE)
        panel.pack(fill="x",pady=gap)
        top=box(panel)
        top.pack(fill="x",padx=17 if c else 21,pady=(9 if c else 13,6))
        if self.free:
            title="自由模拟"
            next_title="选择事件或快进时间"
        else:
            title=f"模拟  {self.step:02} / {len(STORY)}"
            next_title="接下来 · "+STORY[self.step][0] if self.step<len(STORY) else "演示完成 · 进度只提示一次"
        label(top,title,px=13,bold=True,fg=GOLD).pack(side="left")
        label(top,short(next_title,20 if c else 26),px=13,fg=MUTED).pack(side="left",padx=13)
        self.btn(top,"reset","重置",lambda:self.switch(True,reset=True),"ghost",height=28,padx=7,px=13).pack(side="right")
        if not self.free and self.step<len(STORY):
            self.btn(top,"auto","暂停播放" if self.autoplay else "自动演示",self.toggle_auto,
                     "soft" if self.autoplay else "ghost",height=28,padx=10,px=13).pack(side="right")
        bar=box(panel,LINE,height=4)
        bar.pack(fill="x",padx=20)
        box(bar,PINE if not self.free else "#DEA355").place(relx=0,rely=0,relheight=1,relwidth=self.step/len(STORY) if not self.free else 1)
        controls=box(panel)
        controls.pack(fill="x",padx=17 if c else 21,pady=(8 if c else 12,10 if c else 14))
        if self.step==len(STORY) and not self.free:
            self.btn(controls,"next","查看小结   →",self.summary_page,"primary").pack(side="left")
            self.btn(controls,"events","自由测试",self.event_page,"plain").pack(side="left",padx=8)
        elif self.free:
            self.btn(controls,"events","选择事件   →",self.event_page,"primary").pack(side="left")
        else:
            self.btn(controls,"next","下一步   →",self.next_step,"primary",width=111).pack(side="left")
            self.btn(controls,"events","自由测试",self.event_page,"plain").pack(side="left",padx=8)
        for delta,title in [(300,"+5 分钟"),(120,"+2 分钟"),(10,"+10 秒")]:
            self.btn(controls,"skip"+str(delta),title,lambda d=delta:self.skip(d),"plain",px=13,padx=10).pack(side="right",padx=(6,0))

    def report_panel(self,parent,gap):
        s=self.s
        panel=box(parent,WHITE)
        panel.pack(fill="x",pady=gap)
        row=box(panel)
        row.pack(fill="x",padx=20,pady=(12,8))
        label(row,"本机感知",bold=True,px=15).pack(side="left")
        self.ui["sensing"]=label(row,px=13,fg=MUTED)
        self.ui["sensing"].pack(side="left",padx=12)
        btns=box(panel)
        btns.pack(fill="x",padx=20,pady=(0,13 if self.compact else 18))
        if s.manual_phone:
            self.btn(btns,"stop_phone","停止用手机计时",self.phone_down,"primary").pack(side="left")
        else:
            self.btn(btns,"start_phone","我开始用手机",self.phone_start,
                     "disabled" if s.protected or s.current_prompt else "soft").pack(side="left")
        self.btn(btns,"amend","调整约定",self.agreement,"plain").pack(side="left",padx=9)
        self.btn(btns,"done","完成任务",lambda:self.act("finish"),"ghost" if s.running else "disabled").pack(side="right")

    def command_panel(self,parent):
        c=self.compact
        s=self.s
        area=box(parent,WHITE)
        area.pack(fill="both",expand=True)
        controls=box(area)
        controls.pack(fill="x",padx=16 if c else 21,pady=(10 if c else 16,9 if c else 13))
        style="plain" if s.running else "disabled"
        self.cmd_button(controls,"almost","还差一点","soft" if s.running else "disabled").pack(side="left")
        self.cmd_button(controls,"later","五分钟后再问",style if not s.dnd and s.present else "disabled").pack(side="left",padx=7)
        self.btn(controls,"save","存进度",self.bookmark_page,"plain").pack(side="left")
        self.cmd_button(controls,"rest","休息一下",style).pack(side="left",padx=7)
        if s.current_prompt:
            self.cmd_button(controls,"helpful","有帮助","ghost",padx=6).pack(side="right")
        cmd=box(area)
        cmd.pack(fill="x",padx=16 if c else 21)
        self.btn(cmd,"send","发送",self.enter,"primary",width=73,height=36 if c else 39).pack(side="right",padx=(9,0))
        self.input=self.entry(cmd,self.message)
        self.input.pack(side="left",fill="x",expand=True,ipady=6 if c else 8)
        self.input.bind("<Return>",lambda _:self.safe(self.enter)())
        if not c:
            label(area,"可以输入「再给我三分钟」「我在思考」「取消」或「下一步核对表 2 的单位」。",
                  fg=SUBTLE,px=12).pack(anchor="w",padx=21,pady=(7,0))

    def right_panel(self,parent,gap):
        c=self.compact
        s=self.s
        top=box(parent,WHITE)
        top.pack(fill="x",pady=(0,gap))
        a=box(top)
        a.pack(fill="x",padx=18 if c else 21,pady=(11 if c else 15,12 if c else 17))
        title=box(a)
        title.pack(fill="x")
        label(title,"本轮约定",px=16,bold=True).pack(side="left")
        self.btn(title,"agreement","调整",self.agreement,"ghost",height=27,px=13,padx=6).pack(side="right")
        for title,key,txt in [
            ("手机查资料","phone",phone_label(s)),("还差一点","preference","先问要不要存进度" if s.book.prefers_save(s.scope) else "先询问时长")]:
            row=box(a)
            row.pack(fill="x",pady=(7 if c else 11,0))
            label(row,title,px=13,fg=MUTED).pack(side="left")
            self.ui[key]=label(row,txt,px=13,bold=True)
            self.ui[key].pack(side="right")
        line(a,pady=9 if c else 13)
        quiet=box(a)
        quiet.pack(fill="x")
        label(quiet,"本轮勿扰",px=14,bold=True).pack(side="left")
        self.cmd_button(quiet,"dnd_off" if s.dnd else "dnd_on","已开启  ●" if s.dnd else "○  已关闭",
                         ("soft" if s.dnd else "plain") if s.running else "disabled",
                         height=29,px=12,padx=12).pack(side="right")
        panel=box(parent,WHITE)
        panel.pack(fill="both",expand=True)
        a=box(panel)
        a.pack(fill="both",expand=True,padx=17 if c else 21,pady=13 if c else 18)
        title=box(a)
        title.pack(fill="x",pady=(0,9 if c else 15))
        label(title,"模拟记录" if self.demo else "本轮记录",px=16,bold=True).pack(side="left")
        self.btn(title,"summary","小结  ›",self.summary_page,"ghost",height=28,px=13,padx=6).pack(side="right")
        foot=box(a)
        foot.pack(side="bottom",fill="x")
        self.btn(foot,"all_logs","查看完整记录",self.logs_page,"plain",height=31,px=13).pack(fill="x",pady=(7,0))
        self.ui["recent"]=box(a)
        self.ui["recent"].pack(fill="both",expand=True)
        self.recent_rows()

    def recent_rows(self):
        parent=self.ui["recent"]
        for child in parent.winfo_children():
            dispose(child)
        a=box(parent)
        a.pack(fill="both",expand=True)
        c=self.compact
        rows=list(reversed(self.s.entries))[:4 if c else 5]
        for i,entry in enumerate(rows):
            t,title,reason,asked=entry_display(entry)
            wrap=box(a)
            wrap.pack(fill="x",pady=(0,10 if c else 14))
            marker=tk.Canvas(wrap,width=16,height=42,bg=WHITE,highlightthickness=0)
            marker.pack(side="left",anchor="n",padx=(0,6))
            marker.create_oval(2,6,11,15,fill="#D88C41" if asked else (PINE if i==0 else "#BBD2C7"),outline="")
            if i<len(rows)-1:
                marker.create_line(6.5,21,6.5,43,fill=LINE,width=1)
            title_row=box(wrap)
            title_row.pack(fill="x")
            label(title_row,t,family="Consolas",px=13,fg=SUBTLE).pack(side="right")
            label(title_row,short(title,12),px=14,bold=i==0,fg=GOLD if asked else INK).pack(side="left")
            label(wrap,short(reason,18),px=12 if c else 13,fg=MUTED).pack(anchor="w",pady=(2,0))
        if len(rows)==1 and self.height>=704:
            label(a,"新的观察和回应会出现在这里。\n单一线索不会触发提醒。",px=13,
                  fg=SUBTLE).pack(anchor="w",padx=22,pady=8)

    def refresh_times(self):
        for key,text in [("time",countdown(self.s,self.demo)),("phone",phone_label(self.s))]:
            if key in self.ui and self.ui[key].cget("text")!=text:
                self.ui[key].configure(text=text)

    def stop_auto(self):
        if self.autoplay:
            self.autoplay=False
            if not self.pane:
                self.draw()

    def toggle_auto(self):
        self.autoplay=not self.autoplay
        self.next_auto=self.clock()+self.demo_ms/1000
        self.draw()

    def next_step(self, automatic=False):
        if self.free or self.step>=len(STORY):
            return
        if not automatic:
            self.autoplay=False
        if self.s.state=="paused":
            self.s.command("resume")
        row=STORY[self.step]
        result=dispatch(self.s,row[1:])
        if result is None:
            self.free=True
            self.autoplay=False
            self.tip("当前状态已改变，已切换到自由测试。")
        else:
            self.step+=1
        if self.step>=len(STORY):
            self.autoplay=False
        self.next_auto=self.clock()+self.demo_ms/1000
        self.draw()

    def skip(self,seconds):
        if not self.demo:
            return
        self.autoplay=False
        self.free=True
        # Advancing the clock alone does not invent fresh evidence from an old frame.
        old=self.s.entries[-1]
        self.s.advance(seconds)
        self.draw()
        if self.s.entries[-1] is old:
            self.tip(f"模拟时钟已推进 {seconds} 秒。没有新提醒。")

    def emit_event(self,kind,duration=0,signals=(),quality="ok"):
        if self.demo and self.s.running:
            self.autoplay=False
            self.free=True
            dispatch(self.s,(duration,kind,duration,signals,quality))
            self.draw()

    def sync(self):
        now=self.clock()
        if not self.demo and self.s.open:
            delta=max(0,now-self.clockbase)
            if delta:
                self.clockbase=now
                self.s.advance(delta)
        else:
            self.clockbase=now

    def tick(self):
        if self.closed:
            return
        try:
            if self.autoplay and self.clock()>=self.next_auto and not self.pane:
                self.next_step(automatic=True)
            elif not self.demo and (self.s.open or self.sensors.active):
                previous=self.s.card
                before=self.s.entries[-1] if self.s.entries else None
                self.sync()
                if self.sensors.active:
                    packet=self.sensors.poll(self.clock())
                    if self.sensor_panel:
                        self.sensor_panel.refresh(packet)
                    elif self.sensors.note:
                        self.tip(self.sensors.note)
                    self.refresh_sensors()
                if self.s.card!=previous:
                    self.set_title()
                    if self.s.current_prompt and self.s.current_prompt!=self.last_notice:
                        self.last_notice=self.s.current_prompt
                        self.flash()
                    if not self.pane:
                        self.draw()
                elif (not self.pane and "recent" in self.ui and self.s.entries
                      and before is not self.s.entries[-1]):
                    self.recent_rows()
                self.refresh_times()
        finally:
            if not self.closed:
                self.tick_id=self.root.after(200,self.tick)

    def flash(self):
        """Flash only our taskbar button. Never steals focus or starts audio."""
        if os.name!="nt" or self.root.state()=="withdrawn" or self.root.focus_displayof() is not None:
            return
        import ctypes as ct
        from ctypes import wintypes as wt
        class Info(ct.Structure):
            _fields_=[("cb",wt.UINT),("hwnd",wt.HWND),("flags",wt.DWORD),
                      ("count",wt.UINT),("timeout",wt.DWORD)]
        try:
            hwnd=int(self.root.wm_frame(),0)
            info=Info(ct.sizeof(Info),hwnd,2,3,0)
            ct.windll.user32.FlashWindowEx(ct.byref(info))
        except (ValueError,OSError,tk.TclError):
            pass

    def act(self,cmd,**kwargs):
        self.sync()
        if self.demo:
            self.autoplay=False
            if cmd not in {"pause","resume"}:
                self.free=True
        if cmd in ("pause","rest","stop","finish"):
            self.sensors.close()
        got=self.s.command(cmd,**kwargs)
        if got is None:
            self.tip("这个操作暂时不可用，请先恢复当前任务。")
            return
        if cmd in ("stop","finish"):
            self.message.set("")
            self.task_text.set("" if self.demo else self.s.task)
            self.scope.set(self.s.scope)
        self.draw()

    def phone_start(self):
        self.sync()
        if self.s.manual_phone_start() is None:
            self.tip("先结束当前静默或回答上一个提示。")
            return
        self.draw()

    def phone_down(self):
        if self.demo:
            self.emit_event("phone_down")
        else:
            self.sync()
            self.s.manual_phone_down()
            self.draw()

    def enter(self):
        if self.pane:
            return
        if not self.s.open:
            self.safe(self.begin)()
            return
        intent=parse(self.message.get())
        if not intent:
            self.tip("没有执行。可试「再等五分钟」「我在思考」「取消」或「保存进度」。")
            return
        self.message.set("")
        if intent.name in {"request_save","draft"}:
            self.bookmark_page(intent.step)
        elif intent.name=="request_delete_pref":
            if self.notebook.prefers_save(self.s.scope):
                self.confirm("撤销先存进度的偏好？",
                             "将移除「"+self.s.scope+"」类任务的偏好，并撤销待提醒和旧响应。已保存的进度不受影响。",
                             "确认撤销",lambda:self.act("preference_off"))
            else:
                self.tip("这一类任务没有已确认的长期偏好。")
        elif intent.name=="request_pref":
            if self.s.scope!="报告":
                self.tip("当前不是报告任务。请到「进度与偏好」里单独设置报告偏好。")
            else:
                self.confirm("以后写报告，先问是否存进度？",
                             "只对「报告」类任务生效。明确指定时间时仍按时间处理，可随时撤销。",
                             "确认偏好",lambda:self.act("preference_on"))
        elif intent.name=="resume" and self.s.state=="resting":
            self.act("return")
        else:
            self.act(intent.name,seconds=intent.seconds)

    def close(self):
        if self.closed:
            return
        self.closed=True
        self.autoplay=False
        self.sensors.close()
        self.sensor_panel=None
        for timer in (self.tick_id,self.redraw_id):
            if timer:
                self.root.after_cancel(timer)
        if self.s.open:
            self.s.command("stop")
        self.live_book.close()
        self.demo_book.close()
        self.root.destroy()

    def modal(self,title,subtitle,width=690,*,badge=None):
        self.autoplay=False
        self.leave_sensor_page()
        if self.pane:
            dispose(self.pane)
        # Keep Tab navigation inside the visible controls and the footer available for errors.
        for child in self.view.pack_slaves():
            if child is not self.footer:
                child.pack_forget()
        self.buttons={}
        self.pane=box(self.view,"#E4EBE5")
        self.pane.place(x=0,y=0,relwidth=1,relheight=1,height=-int(self.footer.cget("height")))
        layer=box(self.pane,WHITE,width=min(self.width-70,width))
        layer.place(relx=.5,rely=.5,anchor="center",relheight=.92)
        layer.pack_propagate(False)
        inner=box(layer)
        inner.pack(fill="both",expand=True,padx=26 if self.compact else 33,pady=20 if self.compact else 27)
        t=box(inner)
        t.pack(fill="x")
        pill(t,badge or ("模拟回放" if self.demo else "日常专注"),bg=HONEY if self.demo else MINT,
             fg=GOLD if self.demo else PINE).pack(side="left",padx=(0,10))
        label(t,title,px=21,bold=True).pack(side="left")
        self.btn(t,"back","返回  ×",self.dismiss,"plain",px=13).pack(side="right")
        label(inner,subtitle,px=14,fg=MUTED,wraplength=min(self.width-150,width-80)).pack(fill="x",pady=(9,0))
        line(inner,pady=13 if self.compact else 21)
        self.pane.lift()
        self.pane.focus_set()
        return inner

    def dismiss(self):
        self.tip("")
        self.draw()

    def confirm(self,title,detail,button,fn):
        parent=self.modal("请确认",detail,615)
        Landscape(parent,Card(title,detail,"duration","确认后生效"),height=190).pack(fill="x",pady=10)
        row=box(parent)
        row.pack(fill="x",pady=19)
        self.btn(row,"confirm",button,fn,"primary",height=41).pack(side="left")
        self.btn(row,"keep","先不改",self.dismiss,"plain",height=41).pack(side="left",padx=10)

    def bookmark_page(self,initial="",task=None,scope=None):
        s=self.s
        task=task or s.task
        scope=scope or s.scope
        note=self.notebook.get(scope,task)
        parent=self.modal("留住下一步","这条模拟进度只保存在本轮演示中。" if self.demo else
                          "只在点击保存后写入本机。下次回到同名、同类型任务时提示一次。")
        label(parent,scope+"  /  "+short(task,31),px=16,bold=True).pack(anchor="w")
        label(parent,"回来后要做什么？",px=14,fg=MUTED).pack(anchor="w",pady=(19,8))
        self.draft=tk.StringVar(value=initial or note or (STEP if self.demo else ""))
        field=self.entry(parent,self.draft,px=16)
        field.pack(fill="x",ipady=10)
        label(parent,"例如「核对表 2 的单位」。最多 140 个字符，可以随时修改或删除。",px=13,fg=MUTED).pack(anchor="w",pady=10)
        def save(rest=False):
            value=clean(self.draft.get(),140)
            if s.open and (s.scope,s.task)==(scope,task):
                self.act("save",step=value)
                if rest:
                    self.act("rest")
            else:
                self.notebook.save(scope,task,value)
                self.notebook_page()
        controls=box(parent)
        controls.pack(fill="x",pady=14)
        self.btn(controls,"confirm_save","保存下一步",save,"primary",height=41).pack(side="left")
        if s.running and (s.scope,s.task)==(scope,task):
            self.btn(controls,"save_rest","保存并休息",lambda:save(True),"soft",height=41).pack(side="left",padx=9)
        if note:
            self.btn(controls,"remove_note","删除进度",lambda:self.remove_note(scope,task),"red").pack(side="right")
        field.bind("<Return>",lambda _:self.safe(save)())
        field.focus_set()
        field.icursor(tk.END)

    def remove_note(self,scope,task):
        def remove():
            if self.s.open and (self.s.scope,self.s.task)==(scope,task):
                self.act("progress_removed")
            else:
                self.notebook.remove(scope,task)
                self.notebook_page()
        self.confirm("删除这项进度？","将移除这项任务保存的下一步，删除后无法在应用内恢复。","删除",remove)

    def agreement(self):
        s=self.s
        p=self.modal("调整本轮约定","修改只在本轮生效。提前放下手机后，剩余时间不带到下一次。")
        label(p,s.scope+"  /  "+s.task,px=16,bold=True,wraplength=598).pack(fill="x")
        label(p,"使用手机",px=15,bold=True).pack(anchor="w",pady=(18,7))
        label(p,"当前 · "+phone_label(s),fg=MUTED).pack(anchor="w")
        t=box(p)
        t.pack(fill="x",pady=13)
        can=s.running and not s.dnd and s.present
        self.cmd_button(t,"allow","允许查一次资料 · 2 分钟","soft" if can else "disabled").pack(side="left")
        self.cmd_button(t,"disallow","清除许可","plain" if s.running else "disabled").pack(side="left",padx=10)
        line(p,pady=12)
        label(p,"还差一点",px=15,bold=True).pack(anchor="w",pady=(4,7))
        label(p,"没有说具体时间时，按「"+s.scope+"」类任务的已确认偏好处理。",fg=MUTED).pack(anchor="w")
        self.btn(p,"edit_preference","管理长期偏好",self.notebook_page,"plain").pack(anchor="w",pady=13)
        label(p,"新目标请结束本轮后重新开始。新的任务不会继承本轮预约。",px=13,fg=MUTED).pack(anchor="w",side="bottom")

    def notebook_page(self):
        book=self.notebook
        p=self.modal("进度与偏好","模拟操作和日常数据完全分开，重置演示后清空。" if self.demo else
                     "保存在此项目的本机数据库。只在你确认后写入，不会自动推断习惯。",780)
        label(p,"当我说「还差一点」时，先问要不要存进度",px=15,bold=True).pack(anchor="w")
        label(p,"未勾选时先询问时长。明确说了几分钟时，始终按指定时间处理。",fg=MUTED,px=13).pack(anchor="w",pady=(4,9))
        row=box(p)
        row.pack(fill="x")
        choices={}
        for group in SCOPES:
            choices[group]=tk.BooleanVar(value=book.prefers_save(group))
            self.check(row,group,choices[group]).pack(side="left",padx=(0,18))
        def change():
            selected={scope:v.get() for scope,v in choices.items()}
            for scope,value in selected.items():
                if book.prefers_save(scope)==value:
                    continue
                if self.s.open and self.s.scope==scope:
                    self.s.command("preference_on" if value else "preference_off")
                    if self.demo:
                        self.free=True
                else:
                    book.set_preference(scope,value)
            self.draw()
            self.tip("偏好已更新。明确指定的时长优先。")
        self.pref_fields=choices
        self.btn(row,"prefs_ok","确认偏好",change,"primary",px=13).pack(side="right")
        line(p,pady=13 if self.compact else 22)
        items=book.notes()
        label(p,"保存的下一步  ·  "+str(len(items)),px=16,bold=True).pack(anchor="w")
        def clear():
            if self.s.open:
                self.act("forget")
            else:
                book.clear()
                self.draw()
            self.tip("此模式下的进度和偏好已清除。")
        foot=box(p)
        foot.pack(fill="x",side="bottom",pady=(10,0))
        self.btn(foot,"clear","清空进度和偏好",
                 lambda:self.confirm("清除全部进度和偏好？","仅影响当前模式。所有已存的下一步与长期偏好都会被删除。","确认清除",clear),
                 "red",px=13).pack(side="right")
        if not items:
            label(p,"还没有保存的进度。工作时点击「存进度」即可留下下一步。",fg=SUBTLE,px=14).pack(anchor="w",pady=19)
            return
        self.note_list=tk.Listbox(p,relief="flat",bg=FOG,fg=INK,font=font(14),highlightthickness=0,
                                  activestyle="none",selectbackground=PINE,selectforeground=WHITE,
                                  height=4,exportselection=False,bd=5)
        self.note_list.pack(fill="x",pady=9)
        for scope,task,step,shown in items:
            self.note_list.insert("end",f" {scope}   /   {short(task,19)}   ·   {short(step,17)}   {'已提示' if shown else '待接续'}")
        self.note_list.selection_set(0)
        def picked():
            chosen=self.note_list.curselection()
            return items[chosen[0] if chosen else 0]
        def edit():
            group,title,*_=picked()
            self.bookmark_page(task=title,scope=group)
        def restore():
            group,title,*_=picked()
            def go():
                if self.s.open:
                    self.sensors.close()
                    self.s.command("stop")
                self.scope.set(group)
                self.task_text.set(title)
                self.allow.set(False)
                self.begin()
                if self.demo:
                    self.free=True
                    self.draw()
            if self.s.open:
                self.confirm("开始所选任务？","将结束当前会话并清除临时许可与回访预约。已保存的内容会保留。","切换任务",go)
            else:
                go()
        self.btn(foot,"restore","继续这项任务",restore,"soft",px=13).pack(side="left")
        self.btn(foot,"edit_note","查看或修改",edit,"plain",px=13).pack(side="left",padx=8)
        self.btn(foot,"delete_note","删除",lambda:self.remove_note(*picked()[:2]),"ghost",px=13).pack(side="left")
        def selected(_=None):
            group,task,step,_shown=picked()
            preview.configure(text=f"{group} · {task}\n下一步 · {step}")
        preview=label(p,fg=MUTED,px=13,wraplength=690)
        preview.pack(fill="x",pady=(1,0))
        self.note_list.bind("<<ListboxSelect>>",selected)
        self.note_list.bind("<Double-Button-1>",lambda e:edit())
        selected()

    def event_page(self):
        p=self.modal("自由测试","模拟事件只用来测试规则。选择后暂停引导演示，时间按标注的秒数推进。",745)
        groups=[
            ("只有一种线索",[("低头 15 秒","head_down",15),("望窗 10 秒","head_turn",10),
                           ("空闲 60 秒","idle",60),("光线不足","unknown",0,(),"dark")]),
            ("使用手机",[("桌上静放","phone_on_desk",12),("持机 12 秒","phone_held",12,("hand",)),
                         ("再持机 2 分钟","phone_held",120,("hand",)),("放下手机","phone_down",0)]),
            ("停顿与休息",[("较长闭眼","eyes_closed",3),("点头及活动变化","nod",12,("change","pause")),
                         ("离座","away",5),("返回座位","present",1)]),
            ("观察中断",[("仅见手机","phone_held",12,()),("镜头被挡","unknown",0,(),"covered"),
                        ("模拟断连","disconnect",0,(),"disconnected"),("重新连接","present",0)]),
        ]
        if not self.s.running:
            label(p,"请先点击「我回来了」或恢复当前会话，再注入模拟事件。",fg=GOLD).pack(anchor="w")
            return
        for title,events in groups:
            label(p,title,px=15,bold=True).pack(anchor="w",pady=(2,9))
            row=box(p)
            row.pack(fill="x",pady=(0,16))
            for txt,k,*params in events:
                self.btn(row,"event_"+txt,txt,lambda kind=k,args=params:self.emit_event(kind,*args),
                         "soft" if k=="phone_held" else "plain",width=151,px=13).pack(side="left",padx=(0,10))
        label(p,"单纯快进不会产生新的持机证据。要模拟持续使用，请选择「再持机 2 分钟」。",
              px=13,fg=MUTED,wraplength=644).pack(anchor="w",pady=6)

    def logs_page(self):
        p=self.modal("完整记录","本轮最近 800 条摘要，退出或开始新会话即清除。记录不含原始任务文字、语音或图像。",778)
        body=box(p)
        body.pack(fill="both",expand=True)
        scroll=ttk.Scrollbar(body)
        scroll.pack(side="right",fill="y")
        text=tk.Text(body,font=font(14),fg=INK,bg=FOG,bd=0,wrap="word",highlightthickness=0,
                     padx=16,pady=12,spacing3=8,yscrollcommand=scroll.set)
        text.pack(fill="both",expand=True)
        scroll.configure(command=text.yview)
        text.tag_configure("question",foreground=GOLD,font=font(14,True))
        for row in reversed(self.s.entries):
            t,title,reason,asked=entry_display(row)
            mark="询问" if asked else ("确认" if row.execution.level==4 else "状态")
            text.insert("end",f"{t}     {mark}    {title}    ·    {reason}\n","question" if asked else "")
        text.configure(state="disabled")

    def summary_page(self):
        s=self.s
        stats=s.summary()
        p=self.modal("本轮小结",("模拟时间和虚构事件，不能代表真人识别效果。" if self.demo else
                                   "只统计本轮已启用的输入、你的操作和真实计时。休息与暂停不计入工作时长。"),750)
        label(p,short(s.task,33),px=17,bold=True).pack(anchor="w",pady=(0,14))
        grid=box(p)
        grid.pack(fill="x")
        metrics=[("工作计时",span(stats["active_s"])),("屏幕询问",stats["reminders"]),
                 ("本人确认有用",stats["useful"]),("本人确认误扰",stats["unwanted"]),
                 ("未评价是否合适",stats["unconfirmed"]),("确认回到任务",stats["recovered"])]
        for i,(name,value) in enumerate(metrics):
            cell=box(grid,FOG)
            cell.grid(row=i//3,column=i%3,sticky="nsew",padx=3,pady=3)
            grid.columnconfigure(i%3,weight=1,uniform="summary")
            label(cell,name,fg=MUTED,px=13).pack(anchor="w",padx=15,pady=(10,2))
            label(cell,str(value),bold=True,px=23,fg=PINE).pack(anchor="w",padx=15,pady=(0,11))
        note=s.book.get(s.scope,s.task)
        label(p,"已保存的下一步" if note else "下一步尚未保存",bold=True,px=15).pack(anchor="w",pady=(15,4))
        label(p,short(note,79) if note else "需要中途休息时，可以先留下一句具体的操作。",fg=MUTED,wraplength=665).pack(anchor="w")
        label(p,"放下手机不计为恢复。未评价的询问不计作有用或误扰。语音 0 次，模型调用 0 次。",fg=MUTED,
              px=13,wraplength=653).pack(anchor="w",pady=12)
        row=box(p)
        row.pack(fill="x",side="bottom")
        self.btn(row,"back_home","返回本轮" if s.open else "返回首页",self.dismiss,"primary").pack(side="left")
        if self.demo:
            self.btn(row,"daily_now","开始日常专注",lambda:self.switch(False),"soft").pack(side="left",padx=10)
        self.btn(row,"logs","查看记录",self.logs_page,"plain").pack(side="right")
