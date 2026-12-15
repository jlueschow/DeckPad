"""Tests für ausgeblendete Seiten: Blättern, Konfiguration, Tray-Menü bleibt unberührt."""

import json
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import devices  # noqa: E402
from config import config_manager as cm  # noqa: E402


def _scenes(*names):
    return [{"id": f"s{i}", "name": n, "buttons": [], "knobs": []} for i, n in enumerate(names)]


class HiddenPagesTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_path, self._old_active = cm.CONFIG_PATH, devices.active().id
        cm.CONFIG_PATH = os.path.join(self._tmp.name, "config.json")
        with open(cm.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"version": "1.0", "device": "akp05", "device_mode": "auto", "brightness": 50,
                       "active_scene": 0, "scenes": _scenes("A", "B", "C", "D")}, f)
        self.mgr = cm.ConfigManager()
        self.mgr.load()
        self.key = self.mgr.edit_key()

    def tearDown(self):
        cm.CONFIG_PATH = self._old_path
        devices.set_active(self._old_active)
        self._tmp.cleanup()

    def test_hide_and_show_persist_and_keep_the_page(self):
        self.mgr.set_scene_hidden(1, True)
        with open(cm.CONFIG_PATH, encoding="utf-8") as f:
            saved = json.load(f)["devices"][self.key]["scenes"]
        self.assertTrue(saved[1]["hidden"])
        self.assertEqual(len(saved), 4)                  # nichts gelöscht
        self.assertEqual(self.mgr.visible_scenes(), [0, 2, 3])
        self.mgr.set_scene_hidden(1, False)
        self.assertEqual(self.mgr.visible_scenes(), [0, 1, 2, 3])
        self.assertNotIn("hidden", self.mgr.dev()["scenes"][1])

    def test_never_everything_hidden(self):
        for i in range(4):
            self.mgr.set_scene_hidden(i, True)
        self.assertEqual(self.mgr.visible_scenes(), [0, 1, 2, 3])

    def _thread(self, current):
        from app.hid_thread import DeviceSession as HIDThread
        t = types.SimpleNamespace(_config=self.mgr.dev(), _current_scene=current)
        t._visible = lambda: HIDThread._visible(t)
        t._step = lambda d: HIDThread._step(t, d)
        return t

    def test_paging_skips_hidden_pages(self):
        self.mgr.set_scene_hidden(1, True)
        self.mgr.set_scene_hidden(2, True)
        t = self._thread(0)
        self.assertEqual((t._step(1), t._step(-1)), (3, 3))        # 0 -> 3 -> 0
        t._current_scene = 3
        self.assertEqual(t._step(1), 0)

    def test_paging_from_a_hidden_page_continues_forward_and_back(self):
        self.mgr.set_scene_hidden(1, True)
        t = self._thread(1)                                        # per Sprung erreicht
        self.assertEqual((t._step(1), t._step(-1)), (2, 0))


if __name__ == "__main__":
    unittest.main()
