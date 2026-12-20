"""Loopback protocol, single-instance handshake and backpressure tests."""
import contextlib
import io
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from uuid import uuid4

from app.web.__main__ import launch, options
from app.web.bridge import Bridge
from app.web.service import Instance, Service
from app.web.smoke import Client, disabled


class TransportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.s = self.enterContext(Service(self.path / "fixture", "demo",
                                           probe_factory=disabled, feed_factory=disabled))
        self.c = Client(self.s.server.invite())

    def open(self):
        s = self.c.login()
        self.c.connect()
        self.addCleanup(self.c.disconnect)
        self.c.view()
        return s

    def test_only_loopback_and_one_time_login(self):
        self.assertEqual(self.s.server.server_address[0], "127.0.0.1")
        self.c.request("state", expected=403)
        self.c.login()
        self.c.request("enter", dict(ticket=self.c.ticket), headers={"X-Liubai": self.c.ticket}, expected=403)
        self.c.request("state", headers={"Origin": "null"}, expected=403)
        self.c.request("history", headers={"Host": "localhost"}, expected=403)
        self.c.request("book", headers={"Sec-Fetch-Site": "cross-site"}, expected=403)
        self.c.request("command", dict(op="stop", tab=self.c.tab), headers={"X-Liubai": ""}, expected=403)
        self.c.request("command", dict(op="_shutdown", tab=self.c.tab), expected=400)
        self.c.request("frame?tab=" + self.c.tab + "&n=10", expected=410)
        self.c.request("stream?tab=" + self.c.tab, headers={"Cookie": ""}, expected=403)
        self.c.request("history", headers={"Cookie": ""}, expected=403)
        self.c.request("state", headers={"Cookie": ""}, expected=403)
        for path in ("README.md", "local/progress.sqlite3", "app/web/__main__.py", "../"):
            self.c.request(path, expected=400)

    def test_malformed_payloads_cannot_open_devices(self):
        s = self.open()
        data = dict(id=uuid4().hex, op="say", args={"text": ["abc"]}, tab=self.c.tab,
                    epoch=s["epoch"], version=s["version"])
        self.c.request("command", data, expected=400)
        self.c.request("command", data | {"op": "camera_on"}, expected=400)
        self.c.request("command", data | {"op": "windows_on"}, expected=400)
        self.c.request("command", data | {"op": "unrecognized"}, expected=400)
        self.c.request("command", data | {"op": "say", "args": {"text": "x"*9000}}, expected=400)
        self.assertTrue(self.c.request("state")["demo"])

    def test_single_instance_reentry_does_not_reset(self):
        s = self.open()
        self.c.command(s, "later", seconds=120)
        path = self.path / "lock"
        with Instance(path) as first:
            self.assertTrue(first.primary)
            first.announce(self.s.server)
            with Instance(path) as again:
                self.assertFalse(again.primary)
                other = Client(again.reopen())
                self.assertEqual(other.port, self.c.port)
                self.assertEqual(other.login()["due"], 120)
        self.assertFalse((path/"running.json").exists())
        with Instance(path) as after:
            self.assertTrue(after.primary)

    def test_push_dedupe_stale_slow_reader_and_shutdown(self):
        s = self.open()
        self.c.read()
        data = dict(id=uuid4().hex, op="replay_next", tab=self.c.tab, epoch=s["epoch"], version=s["version"])
        r = self.c.request("command", data)
        self.assertEqual(self.c.request("command", data), r)
        after = self.c.read(r["seq"])
        self.assertEqual(after["now"], 15)
        self.c.request("command", data | dict(id=uuid4().hex), expected=409)
        slow = Client(self.s.server.invite())
        slow.login()
        slow.connect()
        self.addCleanup(slow.disconnect)
        slow.view()
        # This second EventSource deliberately never reads any body bytes.
        for _ in range(45):
            self.c.command(after, "cancel")
        t = time.monotonic()
        self.c.command(after, "stop_inputs")
        self.c.command(after, "exit")
        self.s.owner.join(2)
        self.assertFalse(self.s.owner.is_alive())
        self.assertLess(time.monotonic()-t, 2.)
        self.assertFalse(self.s.bridge.latest.image)

    def test_mutually_exclusive_cli(self):
        self.assertEqual(options([]), "")
        modes = ["--auto", "--demo", "--sample", "--smoke"]
        for i, mode in enumerate(modes):
            self.assertEqual(options([mode]), mode[2:])
            for other in modes[i+1:]:
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    options([mode, other])

    def test_no_waiter_can_fill_the_priority_lane_from_normal_queue(self):
        b = Bridge()
        for _ in range(64):
            b.send({"op": "skip"}, wait=False)
        self.assertEqual(b.send({"op": "skip"})[0], 429)
        b.send({"op": "stop_inputs"}, wait=False)
        self.assertEqual(b.take().data["op"], "stop_inputs")
        b.finish()
        self.assertTrue(b.normal.empty())

    def test_socket_closed_after_exit(self):
        app = Service(self.path/"second", "auto", probe_factory=disabled, feed_factory=disabled)
        with app:
            c = Client(app.server.invite())
            state = c.login()
            self.assertTrue(state["replay"]["auto"])
            c.command(state, "exit")
        self.assertFalse(app.http.is_alive() or app.owner.is_alive())
        with socket.socket() as sock:
            sock.settimeout(.5)
            self.assertNotEqual(sock.connect_ex(("127.0.0.1", app.port)), 0)

    def test_d5_owner_opt_in_does_not_grant_a_review_or_start_inputs(self):
        from unittest.mock import Mock, patch
        profile, runtime = self.path/"d5-launch", self.path/"d5-instance"
        provider = Mock(ready=True)
        provider.check_model.return_value = {"available": True}
        def browse(url):
            client = Client(url)
            state = client.login()
            self.assertTrue(state["model"]["phoneEnabled"])
            self.assertFalse(state["model"]["authorized"] or state["model"]["pending"])
            self.assertFalse(state["devices"]["mode"] or state["devices"]["windows"])
            self.assertEqual(state["summary"]["model_calls"], 0)
            client.command(state, "exit")
        with (patch("app.web.inputs.web_feed", disabled), patch("app.sensors.WindowsProbe", disabled),
              contextlib.redirect_stdout(io.StringIO())):
            launch("", profile, runtime, browse, map_client=provider)
        provider.check_model.assert_called_once_with()
        provider.assert_not_called()
        self.assertFalse(profile.exists())

    def test_launcher_reopens_primary_without_switching_mode(self):
        # Exercise production wiring with a temporary profile and a private client.
        from unittest.mock import patch
        profile, runtime = self.path/"isolated-launch", self.path/"isolated-instance"
        def browse(url):
            client = Client(url)
            state = client.login()
            self.assertTrue(state["demo"])
            def second(invite):
                peer = Client(invite)
                other = peer.login()
                self.assertEqual(peer.port, client.port)
                self.assertEqual(other["epoch"], state["epoch"])
                self.assertFalse(other["sampleBoot"])
            launch("sample", profile, runtime, second)
            client.command(state, "exit")
        with (patch("app.web.inputs.web_feed", disabled), patch("app.sensors.WindowsProbe", disabled),
              contextlib.redirect_stdout(io.StringIO())):
            launch("demo", profile, runtime, browse)
        self.assertFalse((runtime/"running.json").exists())
        self.assertFalse(profile.exists())
