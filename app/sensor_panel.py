"""Opt-in sensor controls inside the existing single Tk window."""
from __future__ import annotations

import tkinter as tk

from coach.sensing import Calibration, POSE_TEXT
from .presentation import phone_readout
from coach.session import PHONE_WAIT
from .widgets import box, label, line, font, PINE, FOG, MUTED, DEEP


class SensorPanel:
    def __init__(self, window):
        self.w = window
        self.sources = window.sensors
        self.preview = False
        self.image = self.rect = None
        self.samples = []
        self.message = ""
        self.build()

    def build(self):
        w, s = self.w, self.sources
        w.sensor_panel = None
        self.mode = s.mode
        self.windows = bool(s.windows)
        camera, sample = s.mode == "camera", s.mode == "sample"
        c = w.compact
        detail = ("公开样片 · 真实模型推理。未使用本机摄像头、活动数据或日常任务。" if sample else
                  "仅本机处理，不录音、不保存或上传画面。暂停、休息、结束或关闭窗口会停止感知。")
        p = w.modal("感知与校准", detail, 915, badge="公开样片" if sample else None)
        w.sensor_panel = self
        row = box(p)
        row.pack(fill="x")
        if s.feed:
            w.btn(row, "camera_off", "结束样片" if sample else "关闭摄像头",
                  self.stop_camera, "red").pack(side="left")
            if camera:
                w.btn(row, "toggle_preview", "隐藏预览" if self.preview else "显示预览",
                      self.switch_preview, "plain").pack(side="left", padx=8)
        else:
            w.btn(row, "camera_on", "开启摄像头并预览", lambda:self.start_camera("camera"),
                  "primary" if s.allowed else "disabled").pack(side="left")
            if not w.live.open and not s.windows:
                w.btn(row, "public_clip", "▷  试播公开样片", lambda:self.start_camera("sample"),
                      "soft").pack(side="left", padx=8)
        self.rate = label(row, px=13, fg=MUTED)
        self.rate.pack(side="right")
        layout = box(p)
        layout.pack(fill="x", pady=(10 if c else 16, 6))
        self.canvas = tk.Canvas(layout, width=396, height=238, bd=0, highlightthickness=0,
                                background="#E6F0EA")
        self.canvas.pack(side="left", anchor="n")
        self.rect = self.image = None
        self.canvas.bind("<Button-1>", self.zone)
        self.placeholder()
        right = box(layout)
        right.pack(side="left", fill="both", expand=True, padx=(16 if c else 22, 0))
        record = box(right, FOG)
        record.pack(fill="x")
        self.pose = label(record, fg=DEEP, px=16, bold=True)
        self.pose.pack(fill="x", padx=12, pady=(9, 4))
        self.phone = label(record, fg=MUTED, px=13)
        self.phone.pack(fill="x", padx=12, pady=(0, 10))
        if sample:
            label(right, "样片观察", px=15, bold=True).pack(anchor="w", pady=(12, 5))
            label(right, "原片约十一秒，实际处理可能更久。手挡脸或手机侧转时，模型会漏检。"
                  "绿色框表示检出手机，判断手持还需要手部证据。", px=13,
                  fg=MUTED, wraplength=340).pack(anchor="w")
            self.stats = label(right, px=13, fg=PINE, bold=True)
            self.stats.pack(anchor="w", pady=10)
        else:
            label(right, "两种工作姿势", px=14, bold=True).pack(anchor="w", pady=(10, 2))
            label(right, "保持姿势一秒，再点对应按钮。本次关闭相机后清除。",
                  fg=MUTED, px=12, wraplength=343).pack(anchor="w")
            actions = box(right)
            actions.pack(fill="x", pady=(7, 6))
            for key, title in (("screen","看屏幕"), ("notebook","低头写字")):
                checked = getattr(s.tracker.cal, key) is not None
                w.btn(actions, "cal_"+key, ("✓ " if checked else "")+title,
                      lambda val=key:self.calibrate(val), "soft" if camera else "disabled",
                      px=13, padx=10, height=30).pack(side="left", padx=(0, 6))
            w.btn(actions, "reset_cal", "重置", self.reset,
                  "plain" if camera else "disabled", padx=8, px=13, height=30).pack(side="left")
            self.dock = label(right, px=14, bold=True)
            self.dock.pack(anchor="w", pady=(3, 2))
            label(right, "点选手机常放的位置。在框内静放一秒后确认放回。",
                  fg=MUTED, px=12, wraplength=335).pack(anchor="w")
        self.notice = label(p, fg=PINE, px=13, wraplength=790)
        self.notice.pack(fill="x", pady=(1, 0))
        line(p, pady=8 if c else 14)
        bottom = box(p)
        bottom.pack(fill="x")
        if sample:
            label(bottom, "仅用于测试可见线索。不会触发日常提醒或写入个人进度。",
                  fg=MUTED, px=13).pack(side="left")
        else:
            w.btn(bottom, "toggle_windows", "关闭活动统计" if s.windows else "开启活动统计",
                  self.toggle_windows, ("red" if s.windows else "soft") if w.live.running else "disabled",
                  height=32, px=13).pack(side="right")
            self.win_status = label(bottom, px=14, bold=True)
            self.win_status.pack(anchor="w")
            label(bottom, "每 5 秒读取空闲时长和应用类别，不读按键、窗口标题或网址。",
                  px=12, fg=MUTED).pack(anchor="w", pady=(3,0))
        if s.feed:
            s.feed.preview(self.preview)
        w.refresh_sensors()
        self.refresh()

    def sample_result(self):
        """A results view never offers a live input in place of the stop button."""
        w, s = self.w, self.sources
        self.rect = self.image = None
        self.preview = False
        w.sensor_panel = None
        done = s.last_status == 10 and s.frames > 0
        title = "样片分析完成" if done else "样片已停止"
        p = w.modal(title, "仅在本机分析公开文件。摄像头、麦克风和 Windows 活动均未开启。",
                    856, badge="公开样片")
        w.sensor_panel = self
        self.mode = ""
        if s.frames:
            tiles = box(p)
            tiles.pack(fill="x", pady=(2,18))
            for i, (caption, count) in enumerate((("处理帧数",s.frames), ("检出手机",s.sightings),
                                                  ("手持候选",s.grip_frames))):
                tiles.columnconfigure(i,weight=1,uniform="stat")
                tile = box(tiles, FOG)
                tile.grid(row=0,column=i,sticky="ew",padx=(0 if i==0 else 8,0))
                label(tile,caption,px=14,fg=MUTED).pack(anchor="w",padx=18,pady=(16,4))
                label(tile,f"{count} 帧",px=26,fg=PINE,bold=True).pack(anchor="w",padx=18,pady=(0,16))
            if self.samples:
                self.timeline(p)
            label(p,f"最长连续手持证据约 {s.longest_grip:.1f} 秒",px=19,bold=True,
                  fg=DEEP).pack(anchor="w",pady=(10,8))
            text = (f"未满 {PHONE_WAIT} 秒，普通约定下会继续等待。" if s.longest_grip < PHONE_WAIT
                    else "已到普通约定时长，还需核对许可。")
            label(p,text+"手部证据不足或脸被挡住时，计时会中断。",
                  px=14,fg=MUTED,wraplength=725).pack(anchor="w")
        if not done:
            label(p,s.note or "已提前结束。",px=15,bold=True,fg=DEEP,
                  wraplength=700).pack(anchor="w",pady=12)
        line(p,pady=17)
        label(p,"画面已清除。本次试播未向日常任务发送事件，也未保存个人进度。",
              px=13,fg=MUTED).pack(anchor="w")
        actions=box(p)
        actions.pack(fill="x",pady=20)
        w.btn(actions,"public_clip","再播一次" if done else "重新试播",
              lambda:self.start_camera("sample"),"primary").pack(side="left")
        if not done:
            w.btn(actions,"sample_to_demo","改看模拟演示",
                  lambda:w.switch(True,auto=True,reset=True),"soft").pack(side="left",padx=(10,0))
        w.btn(actions,"sample_done","返回首页",w.dismiss,"soft").pack(side="left",padx=10)
        w.refresh_sensors()

    def timeline(self, parent):
        """Only public sample timestamps and four display states, never live telemetry."""
        plot = tk.Canvas(parent, height=71, bd=0, highlightthickness=0, bg=parent.cget("bg"))
        plot.pack(fill="x", pady=(1,4))
        legend = (("手持候选",PINE), ("仅见手机","#80BFAA"),
                  ("无法判断","#E0B66E"), ("未见手机","#D7E1DC"))
        points = tuple(self.samples)
        start, end = points[0][0], points[-1][0]+.25

        def paint(event):
            width = event.width
            plot.delete("all")
            plot.create_text(0,9,text="样片时间线",font=font(14,True),fill=DEEP,anchor="w")
            for i, (title, color) in enumerate(legend):
                x = width - 92*(4-i)
                plot.create_rectangle(x,4,x+10,14,fill=color,outline="")
                plot.create_text(x+16,9,text=title,font=font(12),fill=MUTED,anchor="w")
            scale = width/(end-start)
            for at, state in points:
                x = (at-start)*scale
                plot.create_rectangle(x,28,x+.25*scale-1,44,fill=legend[state][1],outline="")
            for i in range(0,round(end-start),2):
                plot.create_text(i*scale,59,text=f"{i} 秒",font=font(12),fill=MUTED,anchor="w")

        plot.bind("<Configure>",paint)

    def placeholder(self):
        c = self.canvas
        c.delete("all")
        self.rect = self.image = None
        c.create_rectangle(177, 70, 218, 100, outline=PINE, width=2)
        c.create_oval(189, 77, 205, 93, outline=PINE, width=2)
        c.create_line(187, 70, 191, 64, 204, 64, 208, 70, fill=PINE, width=2)
        if self.sources.feed:
            title = "正在载入本地画面…" if self.preview else "预览已隐藏"
            detail = "摄像头已开启" if self.sources.mode == "camera" else "仅从公开样片读取"
        else:
            title, detail = "摄像头已关闭", "开启后可检查脸、手和桌面是否同时入镜"
        c.create_text(198, 132, text=title, fill=DEEP, font=font(18, True))
        c.create_text(198, 164, text=detail, fill=MUTED, font=font(13))

    def render(self, packet):
        self.image = tk.PhotoImage(data=packet.preview, format="png")
        width, height = self.image.width(), self.image.height()
        x, y = (396-width)//2, (238-height)//2
        self.rect = x, y, width, height
        c = self.canvas
        c.delete("all")
        c.create_image(x, y, anchor="nw", image=self.image)
        for b, color in ((self.sources.tracker.cal.dock, "#FFD276"), (packet.facts.phone, "#3FEEB1")):
            if b:
                c.create_rectangle(x+b.x*width, y+b.y*height, x+(b.x+b.w)*width,
                                   y+(b.y+b.h)*height, outline=color, width=2)
        c.configure(cursor="crosshair" if self.sources.mode == "camera" else "")

    def refresh(self, packet=None):
        s = self.sources
        if self.mode == "sample" and not s.feed:
            self.sample_result()
            return
        if self.mode != s.mode or self.windows != bool(s.windows):
            self.preview = False
            self.message = ""
            self.build()
            return
        if self.preview and packet:
            if packet.preview:
                self.render(packet)
            elif self.image is not None:
                self.placeholder()
        if s.mode == "sample" and packet and packet.media_time is not None:
            state = (0 if s.tracker.phone=="held" else 1 if packet.facts.phone
                     else 2 if s.tracker.phone=="unknown" else 3)
            self.samples.append((packet.media_time,state))
        status = "公开样片" if s.mode == "sample" else "本机摄像头"
        self.rate.configure(text=(f"{status}   {s.rate:.1f} 帧/秒   {s.ms} ms" if s.feed and s.rate else
                                  ("正在加载模型" if s.feed else "本机离线运行")))
        track = s.tracker
        if not s.feed:
            self.pose.configure(text="等待你开启")
            self.phone.configure(text="两个开关可分别控制")
        else:
            self.pose.configure(text=POSE_TEXT[track.pose]+f"   ·   手部 {track.hands}")
            if packet is not None or not self.phone.cget("text"):
                self.phone.configure(text=phone_readout(track, packet.facts if packet else None))
        if s.mode == "sample":
            self.stats.configure(text=f"已处理 {s.frames} 帧   ·   手持候选 {s.grip_frames} 帧")
        else:
            self.dock.configure(text="手机放置区"+("  ·  已设置" if track.cal.dock else "  ·  未设置"))
            text = "Windows 活动   "+(s.activity.text() if s.windows else (
                "已关闭" if self.w.live.running else "开始日常专注后可开启"))
            self.win_status.configure(text=text)
        instruction = ("当前只看状态，开始日常任务后才会询问。" if not self.w.live.open
                       else "开启的输入仅用于本轮。仅见手机、低头或空闲都不会触发分心提醒。")
        if not s.allowed:
            instruction = "已停止感知。恢复会话后请手动重新开启。"
        if s.mode == "sample":
            instruction = "正在处理公开素材。退出本页即停止试播。"
        self.notice.configure(text=s.note or self.message or instruction)

    def zone(self, event):
        if not self.rect or self.sources.mode != "camera" or not self.preview:
            return
        x, y, w, h = self.rect
        if x <= event.x < x+w and y <= event.y < y+h:
            self.sources.tracker.cal.set_dock((event.x-x)/w, (event.y-y)/h)
            self.message = "黄色为固定放置区，绿色为手机检测框。可再次点击修改。"
            self.refresh()

    def calibrate(self, key):
        self.sources.tracker.calibrate(key, self.w.clock())
        self.message = "本次姿势已记录。移动相机后请重新校准。"
        self.build()

    def reset(self):
        self.sources.tracker.cal = Calibration()
        self.message = "工作姿势与放置区已清除。"
        self.build()

    def start_camera(self, mode):
        self.samples.clear()
        self.sources.start_camera(mode, self.w.clock())
        if mode == "sample" and not self.sources.feed:
            self.sample_result()
            return
        self.preview = True
        self.message = ""
        self.build()

    def stop_camera(self):
        sample = self.sources.mode == "sample"
        self.sources.stop_camera()
        if sample:
            self.sources.last_status = None
            self.sample_result()
            return
        self.preview = False
        self.message = "已停止画面输入，临时校准已清除。"
        self.build()

    def switch_preview(self):
        self.preview = not self.preview
        self.build()

    def toggle_windows(self):
        if self.sources.windows:
            self.sources.stop_windows()
        else:
            self.sources.start_windows()
        self.build()

    def leave(self):
        self.image = self.rect = None
        self.samples.clear()
        if self.sources.mode == "sample":
            self.sources.stop_camera()
        elif self.sources.feed:
            self.sources.feed.preview(False)
        elif "sample_done" in self.w.buttons:
            self.sources.note = ""
