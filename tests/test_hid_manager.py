"""Tests für HIDManager (mehrere Geräte) ohne Hardware: Erkennung und Öffnen werden ersetzt."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QCoreApplication  # noqa: E402

import devices  # noqa: E402
import runtime  # noqa: E402
from config import config_manager as cm  # noqa: E402

_app = QCoreApplication.instance() or QCoreApplication([])

from app import hid_thread  # noqa: E402


def _det(profile, key):
    return devices.DetectedDevice(profile, key, f"path-{key}".encode(), key)


class HIDManagerTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_path = cm.CONFIG_PATH
        cm.CONFIG_PATH = os.path.join(self._tmp.name, "config.json")
        with open(cm.CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump({"device": "akp03e", "scenes": [], "device_data": {}}, f)
        cm.cfg._config = None
        cm.cfg.load()
        self.found = []
        self.fail_keys = set()
        self.opened = []
        test = self

        def fake_connect(session):
            if session.key in test.fail_keys:
                session.connect_error = "belegt"
                return False
            test.opened.append(session.key)
            session._running = session._connected = True
            return True

        self._patches = [
            mock.patch.object(devices, "detect_all", lambda: list(self.found)),
            mock.patch.object(hid_thread.DeviceSession, "connect_device", fake_connect),
        ]
        for p in self._patches:
            p.start()
        self.mgr = hid_thread.HIDManager()
        self.mgr._running = True
        self.events = []
        self.mgr.button_pressed.connect(lambda k, i: self.events.append(("btn", k, i)))
        self.mgr.connected.connect(lambda k: self.events.append(("conn", k)))
        self.mgr.disconnected.connect(lambda k: self.events.append(("disc", k)))
        self.status = []
        self.mgr.status_message.connect(self.status.append)

    def tearDown(self):
        self.mgr.stop()
        for p in self._patches:
            p.stop()
        cm.CONFIG_PATH = self._old_path
        cm.cfg._config = None
        self._tmp.cleanup()

    def test_two_devices_run_side_by_side(self):
        self.found = [_det(devices.AKP03E, "S03"), _det(devices.AKP05, "S05")]
        self.mgr._scan()
        self.assertEqual(sorted(self.mgr.connected_keys()), ["S03", "S05"])
        self.assertEqual(sorted(self.opened), ["S03", "S05"])
        self.assertIn(("conn", "S03"), self.events)
        # alte AKP03E-Daten gehen an das AKP03E, das AKP05 bekommt eigene
        self.assertEqual(cm.cfg.profile("S05").id, "akp05")
        self.assertNotIn("model:akp03e", cm.cfg.device_keys())

    def test_signals_carry_device_key(self):
        self.found = [_det(devices.AKP03E, "S1"), _det(devices.AKP03E, "S2")]
        self.mgr._scan()
        self.mgr._sessions["S2"].button_pressed.emit(4)
        self.mgr._sessions["S1"].button_pressed.emit(1)
        self.assertEqual([e for e in self.events if e[0] == "btn"], [("btn", "S2", 4), ("btn", "S1", 1)])

    def test_scan_does_not_reopen_connected_devices(self):
        self.found = [_det(devices.AKP05, "S05")]
        self.mgr._scan()
        self.mgr._scan()
        self.assertEqual(self.opened, ["S05"])

    def test_lost_device_is_dropped_and_reconnected_on_next_scan(self):
        self.found = [_det(devices.AKP05, "S05")]
        self.mgr._scan()
        self.mgr._drop("S05")
        self.assertIn(("disc", "S05"), self.events)
        self.assertEqual(self.mgr.connected_keys(), [])
        self.mgr._scan()
        self.assertEqual(self.mgr.connected_keys(), ["S05"])

    def test_open_failure_reported_once(self):
        self.found = [_det(devices.AKP05, "S05")]
        self.fail_keys = {"S05"}
        for _ in range(3):
            self.mgr._scan()
        self.assertEqual(len([m for m in self.status if "Verbindungsfehler" in m]), 1)
        self.assertEqual(self.mgr.connected_keys(), [])

    def test_edit_device_follows_connection_only_if_edited_is_absent(self):
        self.found = [_det(devices.AKP03E, "S03")]
        self.mgr._scan()
        self.assertEqual(cm.cfg.edit_key(), "S03")          # Platzhalter übernommen
        self.found.append(_det(devices.AKP05, "S05"))
        self.mgr._scan()
        self.assertEqual(cm.cfg.edit_key(), "S03")          # bleibt beim bearbeiteten Gerät

    def test_edited_device_kept_when_another_is_found_first(self):
        self.found = [_det(devices.AKP03E, "S03"), _det(devices.AKP05, "S05")]
        self.mgr._scan()
        self.mgr.set_device_mode("akp05")
        self.mgr.stop()
        self.mgr._running = True
        self.mgr._scan()                                    # Neustart: AKP03E wird zuerst gefunden
        self.assertEqual(cm.cfg.edit_key(), "S05")

    def test_model_button_selects_connected_device_without_disconnecting(self):
        self.found = [_det(devices.AKP03E, "S03"), _det(devices.AKP05, "S05")]
        self.mgr._scan()
        changed = []
        self.mgr.device_changed.connect(changed.append)
        self.mgr.set_device_mode("akp05")
        self.assertEqual(cm.cfg.edit_key(), "S05")
        self.assertEqual(changed, ["akp05"])
        self.assertEqual(sorted(self.mgr.connected_keys()), ["S03", "S05"])

    def test_paused_manager_does_not_scan(self):
        self.found = [_det(devices.AKP05, "S05")]
        self.mgr.pause_polling()
        self.mgr._scan()
        self.assertEqual(self.mgr.connected_keys(), [])


class RuntimeKeyTest(unittest.TestCase):
    def test_key_contains_device(self):
        self.assertNotEqual(runtime.key(0, 1, "A"), runtime.key(0, 1, "B"))


if __name__ == "__main__":
    unittest.main()
