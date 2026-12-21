"""Desktop companion contract. All profiles, events and audio calls are isolated."""
import ctypes
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from app.web.desktop_pet import DesktopPet
from app.web.native_pet import _axis, _window_apis
from app.web.smoke import Client, Service, disabled


class PetTests(unittest.TestCase):
    def setUp(self):
        profile = self.enterContext(tempfile.TemporaryDirectory())
        self.service = self.enterContext(Service(Path(profile), feed_factory=disabled, probe_factory=disabled))
        self.server = self.service.server
        self.web = Client(self.server.invite())
        self.web.login()
        self.web.connect()
        self.addCleanup(self.web.disconnect)
        self.web.view()

    def do(self, op, **args):
        self.web.command(self.web.request("state"), op, **args)
        return self.web.request("state")

    def test_ticket_assets_and_reduced_projection(self):
        url = self.server.invite(pet=True)
        self.assertEqual(urlsplit(url).path, self.web.path + "pet.html")
        client = Client(url)
        client.path = self.web.path
        for name in ("pet.html", "pet.js", "pet.css", "pet-face.js"):
            self.assertTrue(client.request(name))
        client.request("pet-state", expected=403)
        client.request("enter", {"ticket":client.ticket}, headers={"X-Liubai":client.ticket})
        client.request("enter", {"ticket":client.ticket}, headers={"X-Liubai":client.ticket}, expected=403)
        self.do("start", task="不发给小窗的任务", scope="其他", allow=False)
        state = client.request("pet-state")
        self.assertEqual(state["partner"]["phase"], "quiet")
        self.assertNotIn("task", state)
        self.assertNotIn("recent", state)
        self.assertEqual(state["devices"], {"mode":""})
        client.request("pet-state", headers={"Origin":"null"}, expected=403)
        for header in ({"Origin":"https://example.org"}, {"X-Liubai":""}, {"Cookie":""}):
            self.web.request("desktop", {"action":"open","tab":self.web.tab}, headers=header, expected=403)

    def test_missing_or_broken_host_issues_fresh_popup_invitation(self):
        for target in ("app.web.desktop_pet.find_spec", "multiprocessing.get_context"):
            with self.subTest(target=target), patch(target, side_effect=ImportError):
                data = self.web.request("desktop", {"action":"open","tab":self.web.tab})
                self.assertTrue(data["popup"].startswith(self.server.origin+self.web.path+"pet.html#"))
                self.assertTrue(self.server.consume(urlsplit(data["popup"]).fragment))
                self.assertIsNone(self.server.pet.process)
                self.assertFalse(self.service.bridge.call)
        with patch("app.web.desktop_pet.find_spec", return_value=None):
            self.assertFalse(DesktopPet().open(self.server.invite(pet=True)))

    def test_persona_changes_next_prompt_only(self):
        self.assertEqual(self.web.request("state")["partner"]["persona"], "calm")
        self.do("start", task="读论文", scope="阅读", allow=False)
        s = self.do("partner_start", enabled=True, access=self.web.request("state")["accessVersion"])
        call = self.service.bridge.call
        self.assertIn("10～20字", call.context())
        later = self.do("persona", persona="lively")
        self.assertEqual(later["partner"]["persona"], "lively")
        self.assertEqual(s["accessVersion"], later["accessVersion"])
        self.assertIs(self.service.bridge.call, call)
        self.assertIn("10～20字", call.context())
        self.do("partner_off")
        self.do("partner_start", enabled=True, access=self.web.request("state")["accessVersion"])
        new = self.service.bridge.call
        self.assertIn("轻快温暖", new.context())
        self.assertIn("15～28字", new.context())
        for c in (call, new):
            self.assertIn("明确拒绝就停止", c.context())
            self.assertTrue(c.expired(c.started+90))
            c.activity = c.started+290
            self.assertTrue(c.expired(c.started+300))
        self.assertEqual(self.do("think")["partner"]["phase"], "protected")
        self.assertEqual(self.do("persona", persona="calm")["partner"]["phase"], "protected")
        self.assertIsNone(self.service.bridge.call)
        self.assertEqual(self.do("dnd_on")["partner"]["phase"], "sleep")
        self.assertEqual(self.do("persona", persona="lively")["partner"]["phase"], "sleep")

    def test_unknown_persona_rejected(self):
        s = self.web.request("state")
        self.web.request("command", dict(tab=self.web.tab, op="persona", id="invalid_persona",
            epoch=s["epoch"], version=s["version"], args={"persona":"other"}), expected=400)
        self.assertEqual(self.web.request("state")["partner"]["persona"], "calm")

    def test_pet_owns_audio_independently_of_console(self):
        pet = Client(self.server.invite())
        pet.login()
        pet.conn = self.web_connection(pet)
        pet.stream = pet.conn.getresponse()
        self.addCleanup(pet.disconnect)
        self.assertEqual(pet.stream.status, 200)
        pet.view(screen="pet")
        s = self.web.request("state")
        self.assertEqual(s["partner"]["pet"], pet.tab)
        self.do("partner_simulate", enabled=True, access=s["accessVersion"], pet=pet.tab)
        pet_state = pet.read(self.web.request("state")["seq"])
        self.assertNotIn("task",pet_state)
        self.assertEqual(pet_state["partner"]["owner"], pet.tab)
        self.web.view(order=2,visible=False)
        self.assertIsNotNone(self.service.bridge.call)
        self.web.request("desktop", {"action":"close","tab":self.web.tab})
        self.assertIsNone(self.service.bridge.pet_tab)

    @staticmethod
    def web_connection(client):
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", client.port, timeout=4)
        conn.request("GET", client.path+"stream?tab="+client.tab+"&pet=1", headers=client.headers)
        return conn


class SnapTests(unittest.TestCase):
    def test_window_calls_preserve_high_handle_bits(self):
        form = Mock()
        form.Handle.ToInt64.return_value = (1 << 40) + 17
        with patch.object(ctypes, "windll", create=True):
            hwnd, user, dwm = _window_apis(form)
        form.Handle.ToInt32.assert_not_called()
        self.assertEqual(hwnd, (1 << 40) + 17)
        for function, count in ((user.GetWindowLongW, 2), (user.SetWindowLongW, 3),
                                (user.SetWindowPos, 7), (user.ShowWindow, 2),
                                (user.GetDpiForWindow, 1), (dwm.DwmSetWindowAttribute, 4),
                                (dwm.DwmExtendFrameIntoClientArea, 2)):
            self.assertEqual(len(function.argtypes), count)
            self.assertIs(function.argtypes[0], ctypes.c_void_p)
        self.assertIs(user.SetWindowPos.argtypes[1], ctypes.c_void_p)
        self.assertIs(dwm.DwmSetWindowAttribute.argtypes[2], ctypes.c_void_p)
        self.assertIs(dwm.DwmExtendFrameIntoClientArea.argtypes[1], ctypes.c_void_p)

    def test_snap_boundary_and_off_screen(self):
        self.assertEqual([_axis(v, 0, 800, 24) for v in (-80,24,25,775,776,1200)],
                         [0,0,25,775,800,800])
