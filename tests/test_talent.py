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


class FakeHTTP:
    """Steht für die HTTP-Schnittstelle: merkt sich Aufrufe, antwortet mit status 0 oder einem Fehler."""
    def __init__(self):
        self.calls, self.answers, self.down = [], {}, False

    def __call__(self, host, path, params):
        if self.down:
            raise talent.Unreachable("refused")
        self.calls.append((path, params))
        return self.answers.get(path, {"status": 0})


def connected(http=None, state=None):
    t = talent.Talent(sock=FakeSocket(), http=http or FakeHTTP(), worker=False,
                      get=lambda host, path: state if state is not None else {})
    t.feed(reply("scene", {"sceneList": [{"name": "Tail 3", "uuid": "u3", "isPGM": True},
                                         {"name": "Tail 1", "uuid": "u1"}]}), HOST)
    t.feed(reply("ptzDeviceList", {"deviceList": [
        {"id": "id1", "layerName": "NDI - TAIL 2_7270B4 (Tail 1)"},
        {"id": "id3", "layerName": "NDI - TAIL 2_160F4A (Tail 3)"}]}), HOST)
    return t


def drain(t):
    while not t._jobs.empty():
        t.execute(t._jobs.get())


def commands(t):
    drain(t)
    return [path for path, _ in t._http.calls]


def osc(t):
    drain(t)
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
        t = talent.Talent(sock=FakeSocket(), worker=False)
        t.feed(reply("scene", {"sceneList": []}), "10.0.0.9")
        self.assertFalse(t.online)

    def test_camera_key_switches_and_selects(self):
        t = connected()
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(commands(t), ["/V1.0/scene/switchByUUID", "/V1.0/ptz/selectedControl"])
        self.assertEqual(t._http.calls[0][1], {"uuid": "u1"})
        self.assertEqual(t.program, "Tail 1")

    def test_prepare_selects_without_switching(self):
        t = connected()
        t.run({"cmd": "prepare"})
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(commands(t), ["/V1.0/ptz/selectedControl"])
        self.assertEqual((t.program, t.selected), ("Tail 3", "Tail 1"))
        t.run({"cmd": "prepare"})
        self.assertEqual(t.selected, "Tail 3")

    def test_no_ptz_command_without_camera(self):
        t = connected()
        t.run({"cmd": "camera", "name": "HDMI 1"})
        t.run({"cmd": "preset", "n": 1})
        self.assertEqual(commands(t), [])                  # HDMI 1 hat keine Kennung: per OSC
        self.assertEqual(osc(t), ["/scene/switchByName"])
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[1:3], ("Fehler", "keine Kamera"))

    def test_offline_sends_no_command(self):
        t = talent.Talent(sock=FakeSocket(), http=FakeHTTP(), worker=False)
        t.run({"cmd": "ftb"})
        self.assertEqual((commands(t), osc(t)), ([], []))
        self.assertEqual(t.key_state({"view": "ftb"}, "Schwarz")[1:3], ("Fehler", "offline"))

    def test_knob_moves_then_stops_once(self):
        t = connected()
        t.turn("pan", 1)
        t.turn("pan", 1)
        t._timers["pan"].join(1)
        self.assertEqual(commands(t), ["/V1.0/ptz/selectedControl", "/V1.0/ptz/moveRight",
                                       "/V1.0/ptz/moveRight", "/V1.0/ptz/moveStop"])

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
        self.assertEqual(t.key_state({"view": "preset", "n": 2}, "Halbnah")[1], "…")
        drain(t)
        key = t.key_state({"view": "preset", "n": 2}, "Halbnah")
        self.assertEqual((key[1], key[2], key[3]), ("Gemerkt", "für Tail 3", "on"))
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[1], "Totale")
        t.stored = t.stored[:3] + (t.stored[3] - talent.SAVED_FOR,)
        self.assertEqual(t.key_state({"view": "preset", "n": 2}, "Halbnah")[1], "Halbnah")

    def test_store_offline_reports_failure(self):
        t = talent.Talent(sock=FakeSocket(), worker=False)
        t.run({"cmd": "store", "n": 1})
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[3], "bad")

    def test_refused_command_shows_on_its_key(self):
        http = FakeHTTP()
        http.answers["/V1.0/ptz/goToPreset"] = {"status": 403}
        t = connected(http)
        t.run({"cmd": "preset", "n": 3})
        drain(t)
        self.assertEqual(t.key_state({"view": "preset", "n": 3}, "Nah")[1:], ("Fehler", "abgelehnt", "bad"))
        self.assertEqual(t.key_state({"view": "preset", "n": 1}, "Totale")[1], "Totale")
        t.failed = t.failed[:2] + (t.failed[2] - talent.FAILED_FOR,)
        self.assertEqual(t.key_state({"view": "preset", "n": 3}, "Nah")[1], "Nah")

    def test_failed_switch_keeps_program(self):
        http = FakeHTTP()
        http.answers["/V1.0/scene/switchByUUID"] = {"status": 403}
        t = connected(http)
        t.run({"cmd": "camera", "name": "Tail 1"})
        drain(t)
        self.assertEqual(t.program, "Tail 3")
        self.assertEqual(t.key_state({"view": "camera", "name": "Tail 1"}, "Tail 1")[1], "Fehler")

    def test_unreachable_http_falls_back_to_osc(self):
        http = FakeHTTP()
        http.down = True
        t = connected(http)
        t.run({"cmd": "ftb"})
        t.run({"cmd": "record"})
        self.assertEqual(osc(t), ["/scene/ftbToggle", "/record/start"])
        self.assertTrue(t.recording)                    # ohne Rückmeldung gilt der Befehl als gelungen
        http.down = False
        t.run({"cmd": "ftb"})
        self.assertEqual(osc(t)[-1], "/scene/ftbToggle")   # bleibt eine Weile bei OSC
        t._http_off_until = 0
        t.run({"cmd": "ftb"})
        self.assertEqual(commands(t), ["/V1.0/scene/toggleFTB"])

    def test_vfa_key_sets_and_shows_state(self):
        t = connected()
        t.run({"cmd": "vfa", "mode": "on"})
        self.assertEqual(commands(t), ["/V1.0/vfa/enable"])
        self.assertEqual(t._http.calls[0][1], {"enable": "true"})
        self.assertTrue(t.vfa)
        self.assertEqual(t.key_state({"view": "vfa", "mode": "on"}, "VFA")[1::2], ("AN", "on"))
        t.run({"cmd": "vfa", "mode": "toggle"})
        drain(t)
        self.assertEqual(t._http.calls[-1][1], {"enable": "false"})
        self.assertFalse(t.vfa)

    def test_vfa_toggle_without_known_state_uses_switch(self):
        t = connected()
        t.run({"cmd": "vfa"})
        self.assertEqual(commands(t), ["/V1.0/vfa/switch"])
        self.assertIsNone(t.vfa)
        self.assertEqual(t.key_state({"view": "vfa"}, "VFA")[3], "off")

    def test_vfa_state_is_read_from_device(self):
        t = connected(state={"data": {"vfa": {"enable": True}}})
        t._state_at = 0
        t.poll(force=True)
        drain(t)
        self.assertTrue(t.vfa)
        self.assertIsNone(talent.find_flag({"scene": {"name": "x"}}, "vfa"))
        self.assertFalse(talent.find_flag([{"isVfaOn": 0}], "vfa"))

    def test_channels_are_parsed_loosely(self):
        ch = talent.parse_channels({"audioList": [
            {"audioInfo": {"type": 512, "name": "MIC 1", "volume": -6, "muted": False, "meter": [-30, -20]}},
            {"type": 3, "volume": 0, "mute": True}, {"name": "ohne Kennung"}]})
        self.assertEqual(ch[512], {"name": "MIC 1", "volume": -6.0, "muted": False, "follows_video": False,
                                "meter": -20})
        self.assertEqual((ch[3]["name"], ch[3]["muted"]), ("Kanal 3", True))
        self.assertEqual(len(ch), 2)
        real = talent.parse_channels({"audioList": [        # Form der echten Antwort (Talent 2, 15.12.2026)
            {"audioSourceId": 2051, "meter": [-100.0, -100.0],
             "audioInfo": {"muted": 2, "name": "HDMI 4", "supportAFV": True, "type": 2051, "volume": 0}}]})
        self.assertEqual((real[2051]["muted"], real[2051]["follows_video"]), (False, True))

    def _with_channel(self, **extra):
        t = connected()
        t.channels = {512: dict({"name": "MIC 1", "volume": -6.0, "muted": False, "meter": -30}, **extra)}
        return t

    def test_volume_knob_steps_in_db_and_clamps(self):
        t = self._with_channel()
        t.turn("volume", 1, 512)
        self.assertEqual(commands(t), ["/V1.0/volume/setVolume"])
        self.assertEqual(t._http.calls[0][1], {"type": 512, "volume": -5})
        t.turn("volume", -100, "512")
        drain(t)
        self.assertEqual(t.channels[512]["volume"], talent.DB_MIN)
        t.turn("volume", 1, 999)                       # unbekannter Kanal: Fehler, kein Befehl
        self.assertEqual(t.failure(("volume", 999)), "kein Kanal")

    def test_mute_toggles_and_strip_shows_it(self):
        t = self._with_channel()
        t.run({"cmd": "mute", "channel": 512})
        drain(t)
        self.assertEqual(t._http.calls[0], ("/V1.0/volume/setState", {"type": 512, "state": 1}))
        self.assertTrue(t.channels[512]["muted"])
        self.assertEqual(t.strip("talent_volume:512")[:2], ("MIC 1", "stumm"))
        self.assertEqual(t.key_state({"view": "mute", "channel": 512}, "Stumm")[1::2], ("STUMM", "bad"))
        t.run({"cmd": "mute", "channel": 512})
        drain(t)
        self.assertEqual(t._http.calls[-1][1]["state"], 0)

    def test_unmute_restores_follow_video_and_200_is_success(self):
        http = FakeHTTP()
        http.answers["/V1.0/volume/setState"] = {"status": 200, "reason": ""}
        t = connected(http)
        t.channels = {2051: {"name": "HDMI 4", "volume": 0.0, "muted": False, "follows_video": True, "meter": None}}
        t.run({"cmd": "mute", "channel": 2051})
        drain(t)
        t.channels = {2051: {"name": "HDMI 4", "volume": 0.0, "muted": True, "follows_video": False, "meter": None}}
        t.run({"cmd": "mute", "channel": 2051})        # neue Kanalliste dazwischen
        drain(t)
        self.assertEqual([c[1]["state"] for c in t._http.calls], [1, 2])
        self.assertIsNone(t.failed)

    def test_preview_then_take_with_effect(self):
        t = connected()
        t.run({"cmd": "preview", "name": "Tail 1"})
        drain(t)
        self.assertEqual(t._http.calls[0], ("/V1.0/scene/setQuickSwitch", {"state": "off"}))
        self.assertEqual(t._http.calls[1], ("/V1.0/scene/switchByUUID", {"uuid": "u1"}))
        t.feed(reply("scene", {"sceneList": [{"name": "Tail 3", "uuid": "u3", "isPGM": True},
                                             {"name": "Tail 1", "uuid": "u1", "isPreview": True}]}), HOST)
        self.assertEqual(t.key_state({"view": "preview", "name": "Tail 1"}, "Tail 1")[2:], ("IN DER VORSCHAU", "warn"))
        self.assertEqual(t.key_state({"view": "take", "effect": "fade", "duration": 500}, "")[1:3],
                         ("Tail 1", "Überblendung 500"))
        t._http.calls.clear()
        t.run({"cmd": "take", "effect": "fade", "duration": 480})
        drain(t)
        self.assertEqual([c[0] for c in t._http.calls], [
            "/V1.0/scene/setTransitionAnimation", "/V1.0/scene/setTransitionDuration",
            "/V1.0/scene/previewToPGM", "/V1.0/scene/setQuickSwitch"])
        self.assertEqual(t._http.calls[1][1], {"duration": 500})      # aufs Raster gerundet
        self.assertEqual(t._http.calls[3][1], {"state": "on"})
        self.assertEqual(t.program, "Tail 1")

    def test_camera_key_leaves_preview_mode_first(self):
        t = connected()
        t.run({"cmd": "preview", "name": "Tail 1"})
        drain(t)
        t._http.calls.clear()
        t.run({"cmd": "camera", "name": "Tail 1"})
        self.assertEqual(commands(t)[:2], ["/V1.0/scene/setQuickSwitch", "/V1.0/scene/switchByUUID"])

    def test_preview_mode_makes_camera_keys_preview_only(self):
        t = connected()
        t.run({"cmd": "preview_mode"})
        self.assertTrue(t.preview_only)
        t._http.calls.clear()
        t.run({"cmd": "camera", "name": "Tail 1"})
        calls = commands(t)
        self.assertIn("/V1.0/scene/setQuickSwitch", calls)
        self.assertEqual(t._http.calls[calls.index("/V1.0/scene/switchByUUID")][1], {"uuid": "u1"})
        self.assertEqual(t.program, "Tail 3")                         # Sendung unverändert
        self.assertEqual(t.key_state({"view": "preview_mode"}, "")[1:], ("AN", "Kameras: Vorschau", "warn"))
        t.run({"cmd": "preview_mode"})
        self.assertFalse(t.preview_only)

    def test_preview_of_unknown_signal_fails_on_key(self):
        t = connected()
        t.run({"cmd": "preview", "name": "Gibt es nicht"})
        self.assertEqual(t.key_state({"view": "preview", "name": "Gibt es nicht"}, "x")[1:3],
                         ("Fehler", "unbekanntes Signal"))

    def test_freeze_snapshot_stream_gfx(self):
        t = connected(state={"isSceneFreezed": True, "streamingStatus": [{"id": 1}]})
        t.run({"cmd": "freeze", "mode": "off"})
        t.run({"cmd": "freeze"})
        t.run({"cmd": "snapshot"})
        t.run({"cmd": "stream", "mode": "start", "item": "7"})
        t.run({"cmd": "stream", "mode": "stopall"})
        t.run({"cmd": "gfx", "mode": "on", "item": "g1"})
        drain(t)
        self.assertEqual([(c[0].rsplit("/", 1)[1], c[1]) for c in t._http.calls], [
            ("unfreeze", {}), ("toggleFreeze", {}), ("screenshot", {}), ("actionById", {"id": "7", "start": "true"}),
            ("stopAll", {}), ("actionByUUID", {"uuid": "g1", "on": "true"})])
        t._state_at = 0
        t.poll(force=True)
        drain(t)
        self.assertTrue(t.frozen)
        self.assertTrue(t.streaming)
        self.assertEqual(t.key_state({"view": "stream"}, "Streaming")[1:], ("SENDET", "halten = stoppen", "bad"))
        self.assertEqual(t.key_state({"view": "freeze"}, "Standbild")[1], "AN")

    def test_stream_without_server_fails_on_key(self):
        t = connected()
        t.run({"cmd": "stream", "mode": "start"})
        self.assertEqual(t.key_state({"view": "stream"}, "x")[1:3], ("Fehler", "kein Server"))

    def test_item_lists_are_parsed_loosely(self):
        self.assertEqual(talent.parse_items({"serverList": [{"id": 5, "name": "RTMP"}, {"name": "x"}, 3]},
                                            "serverList"), {"5": "RTMP"})
        self.assertEqual(talent.parse_items({"gfxList": [{"uuid": "u", "title": "Bauchbinde"}]}, "gfxList"),
                         {"u": "Bauchbinde"})

    def test_strip_shows_db_and_meter(self):
        t = self._with_channel(meter=-6)
        title, value, frac, *_ = t.strip("talent_volume:512")
        self.assertEqual((title, value), ("MIC 1", "-6 dB"))
        self.assertAlmostEqual(frac, 0.9)
        self.assertEqual(t.strip("talent_volume:7")[1], "kein Kanal")
        self.assertEqual(talent.meter_fraction(0.5), 0.5)

    def test_knob_error_shows_on_strip(self):
        http = FakeHTTP()
        http.answers["/V1.0/ptz/moveRight"] = {"status": 10}
        t = connected(http)
        t.turn("pan", 1)
        t._timers["pan"].join(1)
        drain(t)
        self.assertEqual(t.strip("talent_sel")[1:4], ("Fehler", 1.0, "nicht unterstützt"))


if __name__ == "__main__":
    unittest.main()
