"""Tests für talent.py ohne Gerät und ohne Netz.  Start: python3 -m unittest discover tests"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import talent  # noqa: E402

HOST = "192.168.42.129"


class FakeSocket:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append(data.split(b"\0", 1)[0].decode())

    def getsockname(self):
        return ("0.0.0.0", 7001)


def reply(area, payload):
    return talent.encode(f"/status/{area}", json.dumps(payload))


def connected():
    t = talent.Talent(sock=FakeSocket())
    t.feed(reply("scene", {"sceneList": [{"name": "Tail 3", "isPGM": True}]}), HOST)
    t.feed(reply("ptzDeviceList", {"deviceList": [
        {"id": "id1", "layerName": "NDI - TAIL 2_7270B4 (Tail 1)"},
        {"id": "id3", "layerName": "NDI - TAIL 2_160F4A (Tail 3)"}]}), HOST)
    return t


def commands(t):
    return [a for a in t._sock.sent if a != "/status/get"]


class TalentTest(unittest.TestCase):

    def test_osc_encoding_is_padded(self):
        self.assertEqual(talent.encode("/ptz/goToPreset", 2), b"/ptz/goToPreset\0,i\0\0\0\0\0\x02")

    def test_replies_set_state(self):
        t = connected()
        self.assertTrue(t.online)
        self.assertEqual(t.program, "Tail 3")
        self.assertEqual(t.device_id("Tail 1"), "id1")

    def test_foreign_sender_is_ignored(self):
        t = talent.Talent(sock=FakeSocket())
        t.feed(reply("scene", {"sceneList": []}), "10.0.0.9")
        self.assertFalse(t.online)

    def test_camera_key_switches_and_selects(self):
        t = connected()
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(commands(t), ["/scene/switchByName", "/ptz/selectControl"])
        self.assertEqual(t.program, "Tail 1")

    def test_prepare_selects_without_switching(self):
        t = connected()
        t.run({"cmd": "prepare"})
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(commands(t), ["/ptz/selectControl"])
        self.assertEqual((t.program, t.selected), ("Tail 3", "Tail 1"))
        t.run({"cmd": "prepare"})
        self.assertEqual(t.selected, "Tail 3")

    def test_no_ptz_command_without_camera(self):
        t = connected()
        t.run({"cmd": "camera", "name": "HDMI 1"})
        t.run({"cmd": "preset", "n": 1})
        self.assertEqual(commands(t), ["/scene/switchByName"])

    def test_offline_sends_no_command(self):
        t = talent.Talent(sock=FakeSocket())
        t.run({"cmd": "ftb"})
        self.assertEqual(commands(t), [])

    def test_knob_moves_then_stops_once(self):
        t = connected()
        t.turn("pan", 1)
        t.turn("pan", 1)
        t._timers["pan"].join(1)
        self.assertEqual(commands(t), ["/ptz/selectControl", "/ptz/moveRight", "/ptz/moveRight",
                                       "/ptz/moveStop"])

    def test_prepare_is_visible_on_keys_and_strip(self):
        t = connected()
        icon = {"view": "prepare"}
        off = t.key_state(icon, "Nur steuern")
        t.run({"cmd": "prepare"})
        on = t.key_state(icon, "Nur steuern")
        self.assertEqual((off[1], off[3], on[1], on[3]), ("AUS", "off", "AN", "warn"))
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(t.key_state({"view": "camera", "name": "Tail 1"}, "Tail 1")[3], "warn")
        self.assertEqual(t.key_state({"view": "camera", "name": "Tail 3"}, "Tail 3")[3], "bad")
        self.assertEqual(t.strip("talent_sel")[3], "nur steuern")

    def test_store_gives_feedback_on_its_key_only(self):
        t = connected()
        t.run({"cmd": "store", "n": 2})
        key = t.key_state({"view": "preset", "n": 2}, "Halbnah")
        self.assertEqual((key[1], key[2], key[3]), ("Gemerkt", "für Tail 3", "on"))
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[1], "Totale")
        t.stored = t.stored[:3] + (t.stored[3] - talent.SAVED_FOR,)
        self.assertEqual(t.key_state({"view": "preset", "n": 2}, "Halbnah")[1], "Halbnah")

    def test_store_offline_reports_failure(self):
        t = talent.Talent(sock=FakeSocket())
        t.run({"cmd": "store", "n": 1})
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[3], "bad")


if __name__ == "__main__":
    unittest.main()
