"""Run a complete public-video test through the actual Tk panel. Never starts a device."""
from pathlib import Path
import json
from statistics import mean, quantiles
import sys
import tempfile
import time
import tkinter as tk
from unittest.mock import patch

from app.window import Window
from adapters.camera import CameraFeed, public_sample
from tools.baseline import sample
from tools.camera_baseline import process_mib


def exercise(inspect=None):
    def public_only(mode):
        if mode != "sample":
            raise AssertionError("No live device allowed")
        return CameraFeed(mode)

    with (tempfile.TemporaryDirectory() as d,
          patch("app.sensors.CameraFeed", side_effect=public_only),
          patch("app.sensors.WindowsProbe", side_effect=AssertionError("Windows source disabled"))):
        root = tk.Tk()
        root.withdraw()
        root.attributes("-alpha", 0.0)
        window = Window(root, Path(d))
        failures, stages = [], []
        root.report_callback_exception = lambda ty, exc, tb: failures.append(exc)
        root.deiconify()
        root.update()

        def click(key):
            window.buttons[key].invoke()
            root.update()
            if failures:
                raise failures[0]

        def inspect_view(name):
            stages.append(name)
            if inspect:
                inspect(window, name)

        try:
            assert not window.sensors.active
            click("sensors")
            assert not window.sensors.active
            inspect_view("sensor-home")
            timings, memory = [], []
            render = window.sensor_panel.render

            def instrumented_render(packet):
                render(packet)
                now = time.monotonic()
                timings.append((now-start, (now-packet.at)*1000, packet.ms))
                if sys.platform == "win32":
                    # Windows Process.sentinel is the handle of our own spawned worker.
                    # Query no other applications and never inspect the foreground window.
                    parent = process_mib()
                    child = process_mib(window.sensors.feed.process.sentinel)
                    perf = sample()[0]
                    memory.append(dict(tree_private_ws_mib=round(parent["private_ws_mib"]+child["private_ws_mib"],2),
                                       tree_private_mib=round(parent["private_mib"]+child["private_mib"],2),
                                       commit_pct=perf["commit_pct"], available_mib=perf["available_mib"]))

            window.sensor_panel.render = instrumented_render
            start = time.monotonic()
            click("public_clip")
            deadline = time.monotonic()+55
            displayed = False
            while window.sensors.active and time.monotonic() < deadline:
                root.update()
                if failures:
                    raise failures[0]
                if window.sensor_panel.image and window.sensors.grip_frames and not displayed:
                    assert window.ui["stop_inputs"].winfo_ismapped()
                    inspect_view("sensor-sample")
                    displayed = True
                time.sleep(.015)
            if failures:
                raise failures[0]
            s = window.sensors
            assert not s.active and "公开样片已结束" in s.note, s.note
            assert displayed and s.frames == len(timings) == 45 and s.sightings > 0 and s.grip_frames > 0
            assert not window.live.entries and not window.live.sources_enabled
            assert window.sensor_panel.image is None and not window.ui["stop_inputs"].winfo_ismapped()
            assert "camera_on" not in window.buttons and "toggle_windows" not in window.buttons
            assert "sample_done" in window.buttons and 0 < s.longest_grip < 10
            events = window.sensor_panel.samples
            assert len(events)==s.frames
            assert sum(state==0 for _,state in events)==s.grip_frames
            assert sum(state in (0,1) for _,state in events)==s.sightings
            assert [at for at,_ in events] == [i/4 for i in range(45)]
            outcome = dict(input_file=public_sample().name, public_frames_processed=s.frames, phone_boxes=s.sightings,
                           held_candidates=s.grip_frames, longest_grip_s=s.longest_grip, live_events=0, camera=False,
                           windows_activity=False, stopped_at_eof=not s.active)
            duration = timings[-1][0]-timings[0][0]
            latency = [item[1] for item in timings]
            outcome.update(previews=len(timings), first_preview_s=round(timings[0][0], 3),
                end_s=round(time.monotonic()-start, 3), fps_after_first=round((len(timings)-1)/duration, 3),
                read_to_tk_ms=dict(mean=round(mean(latency), 1), p95=round(quantiles(latency,n=20)[18], 1),
                                   max=round(max(latency), 1)),
                worker_mean_ms=round(mean(item[2] for item in timings), 1))
            if memory:
                outcome["samples_at_render"] = {k:dict(min=min(values),max=max(values))
                    for k in memory[0] for values in [[row[k] for row in memory]]}
            inspect_view("sensor-end")
            root.geometry("936x615+1+1")
            root.update()
            time.sleep(.12)
            root.update()
            inspect_view("sensor-end-small")
            click("back")
            assert not events
            click("sensors")
            inspect_view("sensor-small")
            click("back")
            window.show_sample()
            assert s.active
            window.ui["stop_inputs"].invoke()
            root.update()
            assert not s.active and not window.pane
            click("example")
            click("begin")
            click("sensors")
            assert "public_clip" not in window.buttons
            inspect_view("sensor-daily-small")
            click("back")
            click("stop")
            assert not failures and not list(Path(d).iterdir())
            outcome.update(early_stop=True, sample_shortcut=True, scenes=stages, files=0, errors=len(failures))
            return outcome
        finally:
            window.close()


if __name__ == "__main__":
    print(json.dumps(exercise(), ensure_ascii=False, indent=2))
