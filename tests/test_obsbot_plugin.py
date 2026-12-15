"""Tests für obsbot_plugin.py: Editor-Auswahl ↔ gespeicherte Daten.  Start: python3 -m unittest discover tests"""

import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import obsbot_plugin as P  # noqa: E402


def preset(name):
    with open(os.path.join(ROOT, "data", "library", "pages", f"{name}.json"), encoding="utf-8") as f:
        return json.load(f)


PAGES = [preset("talent_cameras"), preset("camera_setup")]


class RoundTrip(unittest.TestCase):
    """Jedes Element der Vorlagen: öffnen und speichern ändert nichts."""

    def test_buttons(self):
        for page in PAGES:
            for btn in page["buttons"]:
                with self.subTest(page=page["id"], key=btn["index"]):
                    self.assertTrue(P.owns("button", btn))
                    icon, action, long_action = P.build_button(P.parse_button(btn))
                    self.assertEqual(icon, btn["icon"])
                    self.assertEqual(action, btn["action"])
                    self.assertEqual(long_action, btn.get("long_action"))

    def test_knobs(self):
        for page in PAGES:
            for knob in page["knobs"]:
                if (knob.get("action") or {}).get("type") not in P.TYPES:
                    self.assertFalse(P.owns("knob", knob))
                    continue
                with self.subTest(page=page["id"], knob=knob["index"]):
                    self.assertEqual(P.build_knob(P.parse_knob(knob)),
                                     (knob["action"], knob["press_action"]))

    def test_strip(self):
        for page in PAGES:
            for zone in page["strip"]:
                with self.subTest(page=page["id"], zone=zone["index"]):
                    self.assertTrue(P.owns("strip", zone))
                    self.assertEqual(P.build_strip(P.parse_strip(zone)), (zone["live"], zone["action"]))


class Choices(unittest.TestCase):
    def test_signal_key(self):
        sel = dict(P.default_button(), signal="HDMI 3")
        icon, action, long_action = P.build_button(sel)
        self.assertEqual(action, {"type": "talent", "cmd": "camera", "name": "HDMI 3"})
        self.assertEqual(icon, {"type": "talent", "view": "camera", "name": "HDMI 3"})
        self.assertIsNone(long_action)
        self.assertEqual(P.button_label(sel), "HDMI 3")

    def test_position_with_store(self):
        sel = dict(P.default_button(), cmd="preset", n=4, opts={"store"})
        _, action, long_action = P.build_button(sel)
        self.assertEqual(action["n"], 4)
        self.assertEqual(long_action, {"type": "talent", "cmd": "store", "n": 4})
        self.assertEqual(P.button_label(sel), "Position 4")

    def test_option_not_allowed_is_ignored(self):
        sel = dict(P.default_button(), cmd="camera", signal="Tail 1", opts={"guard", "store"})
        _, action, long_action = P.build_button(sel)
        self.assertIsNotNone(action)
        self.assertIsNone(long_action)

    def test_guard_moves_action_to_long_press(self):
        sel = dict(P.default_button(), cmd="ftb", opts={"guard"})
        _, action, long_action = P.build_button(sel)
        self.assertIsNone(action)
        self.assertEqual(long_action, {"type": "talent", "cmd": "ftb"})
        self.assertEqual(P.parse_button({"action": None, "long_action": long_action})["opts"], {"guard"})

    def test_fixed_tail_camera(self):
        sel = dict(P.default_button(), area="tailcam", cmd="track", cam="Tail 2")
        icon, action, _ = P.build_button(sel)
        self.assertEqual(action["cam"], "Tail 2")
        self.assertEqual(icon["cam"], "Tail 2")

    def test_tail_knob_camera(self):
        action, press = P.build_knob({"area": "tailcam", "axis": "kelvin", "press": "balance_auto",
                                      "cam": "Tail 3"})
        self.assertEqual(action, {"type": "tailcam", "axis": "kelvin", "cam": "Tail 3"})
        self.assertEqual(press["cam"], "Tail 3")

    def test_vfa_key_roundtrip(self):
        sel = P.default_button()
        sel.update(cmd="vfa", mode="off")
        icon, action, long_action = P.build_button(sel)
        self.assertEqual(action, {"type": "talent", "cmd": "vfa", "mode": "off"})
        self.assertEqual(icon, {"type": "talent", "view": "vfa", "mode": "off"})
        back = P.parse_button({"icon": icon, "action": action})
        self.assertEqual((back["cmd"], back["mode"]), ("vfa", "off"))
        self.assertEqual(P.button_label(back), "VFA aus")

    def test_channel_knob_and_strip_roundtrip(self):
        sel = {"area": "talent", "axis": "volume", "press": "mute", "cam": "", "channel": "512"}
        action, press = P.build_knob(sel)
        self.assertEqual(action, {"type": "talent", "axis": "volume", "channel": 512})
        self.assertEqual(press, {"type": "talent", "cmd": "mute", "channel": 512})
        back = P.parse_knob({"action": action, "press_action": press})
        self.assertEqual((back["axis"], back["press"], back["channel"]), ("volume", "mute", "512"))
        live, tap = P.build_strip({"area": "talent", "view": "talent_volume", "tap": "mute", "channel": "512"})
        self.assertEqual((live, tap["channel"]), ("talent_volume:512", 512))
        zone = P.parse_strip({"live": live, "action": tap})
        self.assertEqual((zone["view"], zone["channel"], zone["tap"]), ("talent_volume", "512", "mute"))

    def test_mute_key_roundtrip_and_channel_list(self):
        sel = P.default_button()
        sel.update(cmd="mute", channel="3")
        icon, action, _ = P.build_button(sel)
        self.assertEqual((action["channel"], icon["view"]), (3, "mute"))
        self.assertEqual(P.parse_button({"icon": icon, "action": action})["channel"], "3")
        self.assertEqual(P.channels({512: {"name": "MIC 1"}}, [], "9"), [("512", "MIC 1"), ("9", "Kanal 9")])
        self.assertEqual(P.channels({}, [["3", "PROGRAM"]]), [("3", "PROGRAM")])

    def test_take_key_roundtrip(self):
        sel = P.default_button()
        sel.update(cmd="take", effect="wipe", duration=300)
        icon, action, _ = P.build_button(sel)
        self.assertEqual(action, {"type": "talent", "cmd": "take", "effect": "wipe", "duration": 300})
        back = P.parse_button({"icon": icon, "action": action})
        self.assertEqual((back["cmd"], back["effect"], back["duration"]), ("take", "wipe", 300))
        sel.update(effect="", duration=0)
        self.assertEqual(P.build_button(sel)[1], {"type": "talent", "cmd": "take"})

    def test_frame_key_roundtrip(self):
        sel = P.default_button()
        sel.update(area="tailcam", cmd="frame", frame=5, cam="Tail 2")
        icon, action, _ = P.build_button(sel)
        self.assertEqual(action, {"type": "tailcam", "cmd": "frame", "n": 5, "cam": "Tail 2"})
        back = P.parse_button({"icon": icon, "action": action})
        self.assertEqual((back["cmd"], back["frame"], back["cam"]), ("frame", 5, "Tail 2"))
        self.assertEqual(P.button_label(back), "Ganzkörper")

    def test_stream_and_gfx_keys_roundtrip(self):
        sel = P.default_button()
        sel.update(cmd="stream", mode="start", item="7", opts={"guard"})
        icon, action, long_action = P.build_button(sel)
        self.assertIsNone(action)
        self.assertEqual(long_action, {"type": "talent", "cmd": "stream", "mode": "start", "item": "7"})
        back = P.parse_button({"icon": icon, "long_action": long_action})
        self.assertEqual((back["cmd"], back["mode"], back["item"], "guard" in back["opts"]),
                         ("stream", "start", "7", True))
        sel.update(cmd="gfx", mode="off", item="g1", item_name="Bauchbinde", opts=set())
        icon, action, _ = P.build_button(sel)
        self.assertEqual(action, {"type": "talent", "cmd": "gfx", "mode": "off", "item": "g1"})
        self.assertEqual(P.button_label(P.parse_button({"icon": icon, "action": action})), "Grafik")
        sel.update(cmd="stream", mode="stopall", item="7", opts=set())
        self.assertNotIn("item", P.build_button(sel)[1])
        sel.update(cmd="freeze", mode="on")
        self.assertEqual(P.build_button(sel)[1], {"type": "talent", "cmd": "freeze", "mode": "on"})
        self.assertEqual(P.button_label(sel), "Standbild an")

    def test_signals(self):
        self.assertEqual(P.signals(["A", "B"], ["X"], "B"), ["A", "B"])
        self.assertEqual(P.signals([], ["X"], "Y"), ["X", "Y"])
        self.assertEqual(P.signals([], [], ""), [])

    def test_foreign_elements(self):
        self.assertFalse(P.owns("button", {"action": {"type": "shortcut", "keys": "cmd+c"}}))
        self.assertFalse(P.owns("nav", {"id": "next", "action": {"type": "scene_next"}}))
        self.assertTrue(P.owns("nav", {"id": "strip_2", "live": "talent_sel"}))


if __name__ == "__main__":
    unittest.main()
