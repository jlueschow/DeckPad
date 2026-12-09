"""Tests für die Gerätedaten in config.json (Migration, Zuordnung per Seriennummer)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import devices  # noqa: E402
from config import config_manager as cm  # noqa: E402


def _scene(name, n_buttons):
    return {"id": "scene_0", "name": name,
            "buttons": [{"index": i, "label": f"{name}{i}", "icon": None, "action": None}
                        for i in range(1, n_buttons + 1)],
            "knobs": []}


OLD_FORMAT = {
    "version": "1.0",
    "device": "akp03e",
    "device_mode": "auto",
    "brightness": 60,
    "active_scene": 1,
    "scenes": [_scene("A", 6), _scene("B", 6)],
    "device_data": {"akp05": {"scenes": [_scene("X", 10)], "active_scene": 0, "brightness": 30}},
    "dante": {"host": "h", "api_key": "k"},
    "theme": "dark",
}


class ConfigDevicesTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_path = cm.CONFIG_PATH
        cm.CONFIG_PATH = os.path.join(self._tmp.name, "config.json")
        self._old_active = devices.active().id

    def tearDown(self):
        cm.CONFIG_PATH = self._old_path
        devices.set_active(self._old_active)
        self._tmp.cleanup()

    def _load(self, data=None):
        if data is not None:
            with open(cm.CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f)
        mgr = cm.ConfigManager()
        mgr.load()
        return mgr

    def _saved(self):
        with open(cm.CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)

    # ── Migration ──────────────────────────────────────────────────────────────

    def test_migration_keeps_all_data_under_placeholders(self):
        mgr = self._load(OLD_FORMAT)
        c = mgr.get()
        for gone in ("device", "device_data", "scenes", "active_scene", "brightness"):
            self.assertNotIn(gone, c)
        self.assertEqual(c["edit_device"], "model:akp03e")
        a = mgr.dev("model:akp03e")
        self.assertEqual((a["profile"], a["brightness"], a["active_scene"]), ("akp03e", 60, 1))
        self.assertEqual([s["name"] for s in a["scenes"]], ["A", "B"])
        self.assertEqual(a["scenes"][0]["buttons"][0]["label"], "A1")
        b = mgr.dev("model:akp05")
        self.assertEqual((b["profile"], b["brightness"]), ("akp05", 30))
        self.assertEqual(len(b["scenes"][0]["buttons"]), 10)
        self.assertIn("strip", b["scenes"][0])                 # AKP05-Layout angewendet
        self.assertEqual(c["dante"], {"host": "h", "api_key": "k"})
        self.assertEqual(c["theme"], "dark")
        self.assertEqual(devices.active().id, "akp03e")

    def test_migration_writes_backup_and_saves(self):
        self._load(OLD_FORMAT)
        with open(cm.CONFIG_PATH + ".bak-vor-mehrgeraete", encoding="utf-8") as f:
            self.assertEqual(json.load(f), OLD_FORMAT)
        self.assertIn("devices", self._saved())

    def test_new_format_is_not_migrated_again(self):
        self._load(OLD_FORMAT)
        os.remove(cm.CONFIG_PATH + ".bak-vor-mehrgeraete")
        mgr = self._load()
        self.assertFalse(os.path.exists(cm.CONFIG_PATH + ".bak-vor-mehrgeraete"))
        self.assertEqual(sorted(mgr.device_keys()), ["model:akp03e", "model:akp05"])

    def test_fresh_install(self):
        mgr = self._load()
        self.assertEqual(mgr.device_keys(), ["model:akp03e"])
        self.assertEqual(len(mgr.dev()["scenes"]), 3)

    # ── Zuordnung verbundener Geräte ───────────────────────────────────────────

    def test_first_device_adopts_placeholder(self):
        mgr = self._load(OLD_FORMAT)
        self.assertEqual(mgr.claim_device("SER03", "akp03e"), "SER03")
        self.assertNotIn("model:akp03e", mgr.device_keys())
        self.assertEqual(mgr.edit_key(), "SER03")              # bearbeitetes Gerät mitgezogen
        self.assertEqual(mgr.dev("SER03")["scenes"][0]["name"], "A")
        self.assertIn("SER03", self._saved()["devices"])

    def test_second_device_of_same_model_gets_own_scenes(self):
        mgr = self._load(OLD_FORMAT)
        mgr.claim_device("SER-1", "akp03e")
        mgr.claim_device("SER-2", "akp03e")
        self.assertEqual(mgr.dev("SER-1")["scenes"][0]["name"], "A")
        self.assertEqual(len(mgr.dev("SER-2")["scenes"]), 3)
        self.assertEqual(mgr.dev("SER-2")["scenes"][0]["buttons"][0]["label"], "")
        # getrennte Daten: Änderung an einem Gerät betrifft das andere nicht
        mgr.set_active_scene(2, "SER-2")
        mgr.set_brightness(10, "SER-2")
        self.assertEqual((mgr.dev("SER-1")["active_scene"], mgr.dev("SER-1")["brightness"]), (1, 60))

    def test_known_device_is_kept(self):
        mgr = self._load(OLD_FORMAT)
        mgr.claim_device("SER05", "akp05")
        mgr.dev("SER05")["brightness"] = 77
        self.assertEqual(mgr.claim_device("SER05", "akp05"), "SER05")
        self.assertEqual(mgr.dev("SER05")["brightness"], 77)

    def test_set_edit_device_switches_active_profile(self):
        mgr = self._load(OLD_FORMAT)
        mgr.set_edit_device("model:akp05")
        self.assertEqual(devices.active().id, "akp05")
        self.assertEqual(len(mgr.dev()["scenes"][0]["buttons"]), 10)
        mgr.set_edit_device("gibt-es-nicht")
        self.assertEqual(mgr.edit_key(), "model:akp05")

    def test_find_device_prefers_edited(self):
        mgr = self._load(OLD_FORMAT)
        mgr.claim_device("S1", "akp03e")
        mgr.claim_device("S2", "akp03e")
        mgr.set_edit_device("S2")
        self.assertEqual(mgr.find_device("akp03e"), "S2")
        self.assertEqual(mgr.find_device("akp05"), "model:akp05")

    def test_scene_functions_default_to_edited_device(self):
        mgr = self._load(OLD_FORMAT)
        mgr.set_edit_device("model:akp05")
        idx = mgr.add_scene("Neu")
        self.assertEqual(mgr.dev("model:akp05")["scenes"][idx]["name"], "Neu")
        self.assertEqual(len(mgr.dev("model:akp05")["scenes"][idx]["buttons"]), 10)
        self.assertEqual(len(mgr.dev("model:akp03e")["scenes"]), 2)


if __name__ == "__main__":
    unittest.main()
