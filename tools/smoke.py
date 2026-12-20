"""Exercise the same Tk commands users invoke; no sensors, no network or real database."""
import tempfile
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.window import Window
from adapters.camera import Packet
from adapters.replay import STORY, STEP, TASK
from adapters.vision import Box, Frame


def exercise_sensor_controls(w, run, fake):
    """Drive the real controls with two injected fixtures. Never bind a device."""
    before=set(w.data_dir.iterdir())
    face=Frame(faces=1,people=1,pose=(0,5))
    hold=replace(face,hands=1,contact=True,upright=True,phone=Box(.34,.25,.12,.24))
    desk=replace(face,phone=Box(.43,.77,.13,.07))
    with (patch("app.sensors.CameraFeed") as source, patch("app.sensors.WindowsProbe") as win):
        feed=source.return_value
        feed.mode="camera"
        win.return_value.read.return_value=(2,"文献")

        def drive(f,n):
            for _ in range(n):
                fake[0]+=.25
                feed.poll.return_value=(Packet(fake[0],f,100,4,media_time=fake[0]),0)
                w.root.after_cancel(w.tick_id)
                w.tick()

        run("sensors")
        source.assert_not_called()
        win.assert_not_called()
        run("camera_on")
        source.assert_called_once_with("camera")
        drive(face,6)
        run("cal_screen")
        drive(replace(face,pose=(1,27)),6)
        run("cal_notebook")
        w.sensor_panel.rect=(0,0,396,238)
        w.sensor_panel.zone(SimpleNamespace(x=198,y=194))
        cal=w.sensors.tracker.cal
        assert cal.dock.contains(*desk.phone.center) and cal.direction((1,26))=="writing"
        run("back")
        feed.preview.assert_called_with(False)
        w.task_text.set("本地视觉控件自检")
        w.allow.set(False)
        run("begin")
        assert w.sensors.tracker.cal is cal and w.s.sources_enabled=={"camera"}
        run("sensors")
        run("toggle_windows")
        run("back")
        drive(hold,40)
        assert not w.s.prompts and win.return_value.read.call_count==2
        drive(hold,4)
        assert len(w.s.prompts)==1 and "put_down" in w.buttons
        run("allow")
        drive(hold,6)
        assert w.s.phone_left>110
        drive(desk,7)
        assert w.s.phone_until is None and not w.s.recovered
        run("pause")
        feed.close.assert_called_once()
        assert not w.sensors.active and not w.sensors.tracker.cal.dock
        run("resume")
        assert not w.s.sources_enabled
        run("stop")
        # A missing file, normal EOF and manual stop must not expose a device
        # switch in the place occupied by the sample stop button.
        feed.mode="sample"
        w.show_sample()
        for status in (6,10):
            drive(hold,9)
            feed.poll.return_value=(None,status)
            w.root.after_cancel(w.tick_id)
            w.tick()
            assert "camera_on" not in w.buttons and "sample_done" in w.buttons
            assert not w.sensors.active and w.sensor_panel.image is None
            assert len(w.sensor_panel.samples)==9
            assert ("sample_to_demo" in w.buttons) == (status!=10)
            run("public_clip")
            assert not w.sensor_panel.samples
        run("camera_off")
        assert "camera_on" not in w.buttons and "sample_done" in w.buttons
        run("sample_done")
        assert not w.sensors.active and not w.sensors.note
        w.show_sample()
        feed.poll.return_value=(None,4)
        w.root.after_cancel(w.tick_id)
        w.tick()
        assert w.sensors.last_status==4 and "内存" in w.sensors.note
        run("sample_to_demo")
        assert w.demo and not w.sensors.active and "sensors" not in w.buttons
        assert set(w.data_dir.iterdir())==before


def exercise():
    with tempfile.TemporaryDirectory() as d:
        errors=[]
        r=tk.Tk()
        r.withdraw()
        r.report_callback_exception=lambda *a:errors.append(a)
        fake=[0.]
        w=Window(r,Path(d),clock=lambda:fake[0])
        def run(name):
            w.buttons[name].invoke()
            r.update_idletasks()
            if errors:
                raise errors[0][1]
        def say(phrase):
            w.message.set(phrase)
            run("send")
        try:
            w.task_text.set("日常草稿")
            run("demo_manual")
            assert not w.task_text.get()
            for i,row in enumerate(STORY):
                run("next")
                assert w.s.entries[-1].decision.reason==row[-1],i
            assert w.s.card.detail==STEP
            assert not list(Path(d).iterdir())
            run("reset")
            run("events")
            assert len([k for k in w.buttons if k.startswith("event_")])==16
            run("event_仅见手机")
            assert w.s.card.kind=="unknown" and not w.s.prompts
            run("events")
            run("event_持机 12 秒")
            assert w.s.card.kind=="allowed"
            run("events")
            run("event_再持机 2 分钟")
            assert w.s.card.kind=="phone" and len(w.s.prompts)==1
            run("summary")
            run("daily_now")
            assert w.task_text.get()=="日常草稿"
            run("example")
            run("begin")
            assert w.s.task==TASK
            run("almost")
            assert w.s.card.kind=="duration"
            run("later")
            assert w.s.due==300
            run("cancel")
            fake[0]=304
            w.sync()
            assert not w.s.prompts
            run("notes")
            w.pref_fields["报告"].set(True)
            run("prefs_ok")
            say("还差一点")
            assert w.s.card.kind=="offer"
            run("decline")
            assert w.s.book.prefers_save("报告") and not w.s.book.notes()
            say("还差一点，五分钟后再问")
            assert w.s.due==604
            say("以后也别再问了，删掉这条偏好")
            assert w.s.book.prefers_save("报告")
            run("confirm")
            assert not w.s.book.prefers_save("报告") and w.s.due is None
            say("还差一点")
            assert w.s.card.kind=="duration"
            run("save")
            w.draft.set(STEP)
            run("save_rest")
            run("return")
            assert w.s.card.detail==STEP
            run("rest")
            run("return")
            assert w.s.card.detail!=STEP
            run("stop")
            print("OK: Tk, 12 steps, free replay, isolation, cancellation, preference and deletion, save, resume once, end.")
            exercise_sensor_controls(w,run,fake)
            print("OK: injected camera and activity fixtures, calibration, dock, timer, permission, return, pause. No live input.")
        finally:
            w.close()
        assert not errors


if __name__=="__main__":
    exercise()
