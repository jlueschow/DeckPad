"""Tests für tailcam.py ohne Kamera und ohne Netz.  Start: python3 -m unittest discover tests"""

import io
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tailcam  # noqa: E402


def connected():
    cams = tailcam.TailCams({"Tail 1": "h1", "Tail 2": "h2", "Tail 3": "h3"}, lambda: "geheim")
    sent = []
    for name, cam in cams.cams.items():
        cam.problem = ""
        cam.image = {"exposure": {"auto": True, "compensate": 0, "iso": 400}, "balance": {"mode": 0, "color": 5600},
                     "screen": {"mode": 0, "luma": 50, "contrast": 50, "saturation": 50},
                     "focus": {"focus_mode": "afc"}, "hdr": {"enable": False}}
        cam.status = {"ai_mode": "none", "only_me": False, "device_status": {"battery_cap": 31}}
        cam.request = lambda m, p, b=None, n=name: sent.append((n, m, p, b)) or {}
    cams._start = lambda: None          # Aufträge hier von Hand abarbeiten
    return cams, sent


def drain(cams):
    while not cams._jobs.empty():
        name, job = cams._jobs.get()
        cams._guard(cams.cams[name], job)


class TailCamTest(unittest.TestCase):

    def test_knob_steps_are_sent_as_one_group(self):
        cams, sent = connected()
        cams.turn("Tail 1", "ev", 1)
        cams.turn("Tail 1", "ev", 1)
        drain(cams)
        self.assertEqual(len(sent), 1)
        self.assertEqual((sent[0][2], sent[0][3]["compensate"]), ("image_exposure", 0.7))

    def test_kelvin_switches_to_manual_white_balance(self):
        cams, sent = connected()
        cams.turn("Tail 1", "kelvin", -1)
        drain(cams)
        self.assertEqual(sent[0][3], {"mode": 255, "color": 5500})

    def test_frame_key_sends_osc_to_the_camera(self):
        cams, _ = connected()
        sent = []
        orig = tailcam.osc_send
        tailcam.osc_send = lambda host, address, *args: sent.append((host, address, args)) or True
        try:
            cams.run({"cam": "Tail 2", "cmd": "frame", "n": 5})
        finally:
            tailcam.osc_send = orig
        self.assertEqual(sent, [("h2", "/OBSBOT/Camera/Tail2/SetAutoZoom", (5,))])
        state = cams.key_state({"cam": "Tail 2", "view": "frame", "n": 5}, "Ausschnitt", False)
        self.assertEqual(state[1:], ("Ganzkörper", "gesendet", "on"))
        self.assertEqual(cams.key_state({"cam": "Tail 2", "view": "frame", "n": 2}, "x", False)[3], "off")

    def test_frame_key_can_cycle(self):
        cams, _ = connected()
        sent = []
        orig = tailcam.osc_send
        tailcam.osc_send = lambda host, address, *args: sent.append(args[0]) or True
        try:
            for _ in range(3):
                cams.run({"cam": "Tail 1", "cmd": "frame", "n": -1})
            for _ in range(6):
                cams.run({"cam": "Tail 1", "cmd": "frame", "n": -1})
        finally:
            tailcam.osc_send = orig
        self.assertEqual(sent, [1, 2, 3, 4, 5, 6, 7, 0, 1])           # beginnt bei Nahaufnahme, läuft rund
        icon = {"cam": "Tail 1", "view": "frame", "n": -1}
        self.assertEqual(cams.key_state(icon, "Ausschnitt", False)[1:3], ("Nahaufnahme", "drücken: weiter"))

    def test_track_cycles(self):
        cams, sent = connected()
        cams.run({"cam": "Tail 2", "cmd": "track"})
        drain(cams)
        self.assertEqual(sent, [("Tail 2", "PUT", "ai/workmode", {"mode": "humanTrackingSingleMode"})])

    def test_dropped_tracking_is_shown(self):
        cams, _ = connected()
        icon = {"cam": "Tail 1", "view": "track"}
        cams.run({"cam": "Tail 1", "cmd": "track"})
        self.assertEqual(cams.key_state(icon, "Verfolgen", False)[1], "Person")
        cams.cams["Tail 1"].status["ai_mode"] = "none"      # Kamera nimmt es zurück
        self.assertEqual(cams.key_state(icon, "Verfolgen", False)[2:], ("nicht gehalten", "bad"))

    def test_match_copies_to_the_other_two_only(self):
        cams, sent = connected()
        cams.run({"cam": "Tail 1", "cmd": "match"})
        drain(cams)
        self.assertEqual({n for n, *_ in sent}, {"Tail 2", "Tail 3"})
        self.assertEqual(len(sent), 8)
        self.assertEqual(cams.key_state({"cam": "Tail 1", "view": "match"}, "Angleichen", False)[1], "Kopiert")

    def test_not_ready_camera_gets_nothing(self):
        cams, sent = connected()
        cams.cams["Tail 1"].problem = "Passwort falsch"
        cams.run({"cam": "Tail 1", "cmd": "hdr"})
        cams.turn("Tail 1", "ev", 1)
        drain(cams)
        self.assertEqual(sent, [])
        self.assertEqual(cams.key_state({"cam": "Tail 1", "view": "head"}, "", False)[2], "Passwort falsch")

    def test_status_frame_is_decoded(self):
        payload = b'{"a": "' + b"x" * 200 + b'"}'
        frame = bytes([0x81, 126]) + len(payload).to_bytes(2, "big") + payload
        self.assertEqual(tailcam._read_text_frame(io.BytesIO(frame)), payload.decode())

    def test_via_talent_only_tracking_and_focus(self):
        cams, sent = connected()
        cam = cams.cams["Tail 1"]
        cam.via, cam.image = "talent", {}
        cams._on_air = lambda n: n == "Tail 1"
        calls = []
        cams._talent_select = lambda c: (lambda path, body=None: calls.append((path, body)) or {"status": 0})
        cams.run({"cam": "Tail 1", "cmd": "hdr"})
        cams.turn("Tail 1", "ev", 1)
        cams.run({"cam": "Tail 1", "cmd": "track"})
        drain(cams)
        self.assertEqual(sent, [])
        self.assertEqual(calls, [("/mwapi/ptz/obsbot-track-mode", {"trackMode": "humanTrackingSingleMode"}),
                                 ("/mwapi/ptz/ai-human-tracking", {"working": True})])
        self.assertEqual(cams.key_state({"cam": "Tail 1", "view": "hdr"}, "HDR", False)[2], "nur im Dante-Netz")

    def test_unreachable_camera_falls_back_to_talent(self):
        cams, _ = connected()
        cam = cams.cams["Tail 2"]
        def down():
            raise OSError("no route")
        cam.refresh = down
        cams._talent_select = lambda c: (lambda path, body=None: {"status": 0, "obsbot": {
            "AIHumanTracking": True, "trackMode": "humanTrackingGroupMode", "trackSpeed": "slow"}})
        cams._on_air = lambda n: True
        cams._poll(cam)
        self.assertEqual((cam.via, cam.status["ai_mode"]), ("talent", "humanTrackingGroupMode"))

    def test_via_talent_off_air_is_refused(self):
        cams, _ = connected()
        cam = cams.cams["Tail 3"]
        cam.via, cam.image = "talent", {}
        cams._on_air = lambda n: False
        cams.run({"cam": "Tail 3", "cmd": "tempo"})
        self.assertTrue(cams._jobs.empty())
        self.assertEqual(cams.key_state({"cam": "Tail 3", "view": "tempo"}, "Folge-Tempo", False)[2], "nur auf Sendung")

    def test_one_page_cycles_cameras(self):
        cams, sent = connected()
        icon = {"view": "head"}
        self.assertEqual(cams.key_state(icon, "Kamera", False)[1], "Tail 1")
        cams.run({"cmd": "next_cam"})
        cams.run({"cmd": "next_cam"})
        self.assertEqual(cams.key_state(icon, "Kamera", False)[1], "Tail 3")
        cams.run({"cmd": "hdr"})
        cams.turn("", "ev", 1)
        drain(cams)
        self.assertEqual({n for n, *_ in sent}, {"Tail 3"})
        cams.run({"cmd": "next_cam"})
        self.assertEqual(cams.current, "Tail 1")

    def test_cycle_switches_program_only_without_dante(self):
        import talent
        cams, _ = connected()
        switched = []
        fake = type("T", (), {"switch_to": lambda self, n, key=None, done=None: switched.append(n) or True,
                              "program": ""})()
        old = talent.get
        talent.get = lambda: fake
        try:
            cams.run({"cmd": "next_cam"})
            cams.cams["Tail 1"].via = "talent"
            cams.run({"cmd": "next_cam"})
        finally:
            talent.get = old
        self.assertEqual(switched, ["Tail 3"])

    def test_new_camera_is_ready_right_after_cycling_without_dante(self):
        import talent
        cams, _ = connected()
        for c in cams.cams.values():
            c.via, c.image, c.direct_tried = "talent", {}, time.monotonic()
        cams.cams["Tail 2"].problem = "verbinde …"
        fake = type("T", (), {"switch_to": lambda self, n, key=None, done=None: setattr(self, "program", n) or True, "program": "", "online": True})()
        old = talent.get
        talent.get = lambda: fake
        try:
            cams.run({"cmd": "next_cam"})
            self.assertEqual(cams.cams["Tail 2"].problem, "")
            calls = []
            cams._talent_select = lambda c: (lambda path, body=None: calls.append(path) or {"status": 0})
            cams.run({"cmd": "tempo"})
            drain(cams)
        finally:
            talent.get = old
        self.assertIn("/mwapi/ptz/obsbot-track-speed", calls)

    def test_direct_failure_skips_direct_for_other_cameras(self):
        cams, _ = connected()
        cams.cams["Tail 1"].via, cams.cams["Tail 1"].direct_tried = "talent", time.monotonic()
        tried = []
        cams.cams["Tail 2"].refresh = lambda: tried.append("direkt")
        cams._refresh_via_talent = lambda c: tried.append("talent")
        cams._poll(cams.cams["Tail 2"])
        self.assertEqual(tried, ["talent"])

    def test_battery_shows_charging_state(self):
        self.assertEqual(tailcam.battery_hint({"battery_cap": 33, "is_charge": True})[0], "lädt")
        self.assertEqual(tailcam.battery_hint({"battery_cap": 33, "is_poe_attached": True})[0], "PoE")
        hint = tailcam.battery_hint({"battery_cap": 10})
        self.assertEqual((hint[0], hint[2]), ("lädt nicht", (255, 69, 58)))
        cams, _ = connected()
        cams.cams["Tail 1"].status["device_status"] = {"battery_cap": 33, "is_charge": True}
        self.assertEqual(cams.strip("Tail 1", "battery")[3], "lädt")

    def test_ndi_browse_finds_named_tails(self):
        out = ("11:22:17.544  Add  3  31 local.  _ndi._tcp.  HOST (macOS AV Output)\n"
               "11:22:17.544  Add  2  31 local.               _ndi._tcp.           TAIL 2_7270B4 (Tail 1)\n")
        self.assertEqual(tailcam.parse_ndi_browse(out), {"Tail 1": "TAIL 2_7270B4 (Tail 1)"})


if __name__ == "__main__":
    unittest.main()
