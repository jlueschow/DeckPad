#!/usr/bin/env python3
"""
README-Screenshots mit neutralen Demodaten erzeugen.

Aufruf:
    python3 take_screenshots.py
Ergebnis: docs/screenshots/*.png

Bewusst ohne echte Daten: eigene Demo-Konfiguration (nichts wird gespeichert), Überwachungs-
Ergebnisse und Live-Werte sind fest vorgegeben (keine Netzwerkzugriffe, keine Werte dieses Macs),
keine App-Icons und keine SF Symbols (Urheberrecht). Das Gerät muss nicht angeschlossen sein.
"""

import io
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── QApplication zuerst ───────────────────────────────────────────────────────
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

app = QApplication(sys.argv)
app.setApplicationName("DeckPad")
app.setStyle("Fusion")

from config.config_manager import cfg
cfg.save = lambda *a, **k: None          # Demo: nie auf Platte schreiben

import devices
import livedata
import monitoring
import runtime
from app.styles import apply_theme

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "screenshots")
os.makedirs(OUT_DIR, exist_ok=True)


# ── Demo-Konfiguration ────────────────────────────────────────────────────────

def _btn(i, label="", action=None, icon=None):
    return {"index": i, "label": label, "icon": icon or {"type": "text"}, "action": action}


def _mon(i, sid, label=""):
    return _btn(i, label, {"type": "open_url", "url": "http://example.local"},
                {"type": "monitor", "source": sid})


def build_demo_config():
    cfg.load()
    cfg.set_edit_device(cfg.find_device("akp05") or cfg.claim_device(cfg._placeholder("akp05"), "akp05"))
    c = cfg.get()
    d = cfg.dev()
    c["device_mode"] = "akp05"
    c["theme"] = "light"
    sources = [
        dict(monitoring.new_source("ping"), id="router", name="Router", target="192.168.1.1"),
        dict(monitoring.new_source("ping"), id="nas", name="NAS", target="nas.local"),
        dict(monitoring.new_source("http"), id="web", name="Wiki", target="https://wiki.example.com"),
        dict(monitoring.new_source("ping"), id="cam", name="Kamera Halle", target="192.168.1.40"),
        dict(monitoring.new_source("ddm"), id="dante", name="Dante-Geräte", interval=30),
        dict(monitoring.new_source("command"), id="job", name="Render-Job",
             target="ssh render.local 'tail -1 job.log'"),
    ]
    c["monitor"] = {"notify": True, "sources": sources}

    def scene(name, buttons, strip=None, auto=None):
        sc = cfg._empty_scene(0, name)
        for b in buttons:
            sc["buttons"][b["index"] - 1] = b
        if strip:
            sc["strip"] = strip
        if auto:
            sc["auto_app"] = auto
        for k, (label, action) in zip(sc["knobs"], [
                ("Lautstärke", {"type": "volume"}), ("Helligkeit", {"type": "brightness"}),
                ("Scrollen", {"type": "scroll", "axis": "vertical", "speed": 3}),
                ("Seiten", {"type": "scene_scroll"})]):
            k["label"], k["action"] = label, action
        cfg._fit_scene(sc, cfg.profile())
        return sc

    def zones(*kinds):
        return [{"id": f"strip_{i}", "index": i, "label": "", "live": k, "action": None}
                for i, k in enumerate(kinds, 1)]

    d["scenes"] = [
        scene("Start", [_btn(1, "Kopieren", {"type": "shortcut", "keys": "cmd+c"}),
                        _btn(2, "Einfügen", {"type": "shortcut", "keys": "cmd+v"}),
                        _btn(3, "Sperren", {"type": "shortcut", "keys": "ctrl+cmd+q"}),
                        _btn(6, "Mikro", {"type": "mic_mute"})],
              zones("cpu", "ram", "claude_5h", "claude_week")),
        scene("Netzwerk", [_mon(1, "router"), _mon(2, "nas"), _mon(3, "web"), _mon(4, "cam"),
                           _mon(5, "dante"), _mon(6, "job"),
                           _btn(7, "Licht", {"type": "toggle", "label_a": "Licht aus", "label_b": "Licht an",
                                             "a": {"type": "ha_service", "service": "light.turn_on",
                                                   "entity_id": "light.studio"},
                                             "b": {"type": "ha_service", "service": "light.turn_off",
                                                   "entity_id": "light.studio"}}),
                           _btn(8, "Timer", {"type": "timer", "seconds": 1500}),
                           _btn(9, "Terminal", {"type": "shell", "command": "open -a Terminal"})],
              zones("net_down", "net_up", "cpu_ram", "claude")),
        scene("Logic Pro", [_btn(1, "Anfang", {"type": "shortcut", "keys": "return"}),
                            _btn(2, "Start/Stopp", {"type": "shortcut", "keys": "space"}),
                            _btn(3, "Aufnahme", {"type": "shortcut", "keys": "r"}),
                            _btn(6, "Mute", {"type": "shortcut", "keys": "m"}),
                            _btn(7, "Solo", {"type": "shortcut", "keys": "s"})],
              auto="Logic Pro"),
        scene("Besprechung", [_btn(1, "Mikro", {"type": "mic_mute"}),
                              _btn(2, "Stoppuhr", {"type": "stopwatch"})], auto="Microsoft Teams"),
        scene("Systemmonitor", [], zones("net_down", "net_up", "cpu_ram", "claude")),
    ]
    d["active_scene"] = 1
    return c


# ── Feste Messwerte (keine echten Abfragen) ───────────────────────────────────

def fake_monitor_results():
    mon = monitoring.get()
    demo = {
        "router": ("ok", "2 ms", "Ping", [2, 2, 3, 2, 2, 4, 2, 2]),
        "nas":    ("ok", "4 ms", "Ping", [4, 5, 4, 4, 6, 4, 4, 5]),
        "web":    ("ok", "38 ms", "HTTP 200", [41, 39, 38, 44, 38, 37, 40, 38]),
        "cam":    ("bad", "offline", "keine Antwort", [3, 3, 4, None, None, None]),
        "dante":  ("warn", "42/43", "offline: Stagebox", []),
        "job":    ("ok", "Lauf 2/5", "läuft", []),
    }
    for sid, (state, value, sub, hist) in demo.items():
        r = mon.result(sid)
        r.state = r.raw_state = state
        r.value, r.sub = value, sub
        r.history.extend(hist)
        r.since = time.time() - 180


def _wave(base, amp, n=60, seed=1):
    import math
    return [max(0.0, base + amp * math.sin(i / 3.1 + seed) + amp * 0.6 * math.sin(i / 1.3 + seed * 2))
            for i in range(n)]


def fake_live_values():
    now = time.time()
    five_reset, week_reset = now + 2.2 * 3600, now + 3.1 * 86400
    series5 = [("now", (now - (five_reset - 5 * 3600)) / (5 * 3600)), (0.0, 0.0),
               (0.12, 6.0), (0.25, 14.0), (0.37, 22.0), (0.5, 31.0), (0.56, 34.0)]
    series_w = [("now", (now - (week_reset - 7 * 86400)) / (7 * 86400)), (0.0, 0.0),
                (0.08, 7.0), (0.17, 15.0), (0.3, 24.0), (0.43, 33.0), (0.56, 41.0)]
    fixed = {
        "net_down": (("Netz ↓", "24,1 MB/s", None, ""), _wave(18e6, 7e6, seed=1)),
        "net_up":   (("Netz ↑", "1,8 MB/s", None, ""), _wave(1.5e6, 0.8e6, seed=3)),
        "cpu_ram":  (("CPU · RAM", "23 %", 0.23, "RAM 61 %"), _wave(22, 7, seed=2)),
        "cpu":      (("CPU", "23 %", 0.23, ""), _wave(22, 7, seed=2)),
        "ram":      (("RAM", "61 %", 0.61, ""), _wave(60, 1, seed=4)),
        "claude":   (("Claude 5 h", "34 %", 0.34, "Woche 41 %"), series5),
        "claude_5h": (("Claude 5 h", "34 %", 0.34, "bis 14:30"), series5),
        "claude_week": (("Claude Woche", "41 %", 0.41, "bis Mi 16:00"), series_w),
    }

    def details(kind):
        if kind in fixed:
            return fixed[kind][0]
        return None

    livedata.details = details
    livedata.get = lambda kind: (details(kind) or (None,) * 4)[:3] if details(kind) else None
    livedata.history = lambda kind: list(fixed.get(kind, (None, []))[1])
    runtime.toggles["1:7"] = True


# ── Aufnahmen ─────────────────────────────────────────────────────────────────

def save(widget, name):
    widget.grab().save(os.path.join(OUT_DIR, name), "PNG")
    print(f"  Gespeichert: docs/screenshots/{name}")


def run():
    build_demo_config()
    fake_monitor_results()
    fake_live_values()
    apply_theme(app, "light")

    from app.config_window import ConfigWindow
    w = ConfigWindow()
    w.resize(1440, 900)
    w._load_scenes(select=1)
    w.set_connected(True)
    w.show()
    w._live_timer.stop()            # Demowerte nicht überschreiben lassen

    def btn(si, idx):
        return next(b for b in cfg.dev()["scenes"][si]["buttons"] if b["index"] == idx)

    def shot1():
        w._select("button", 4, btn(1, 4), 1)
        app.processEvents()
        QTimer.singleShot(500, lambda: (save(w, "01_hauptfenster_hell.png"), step2()))

    def step2():
        apply_theme(app, "dark")
        w._select("button", 7, btn(1, 7), 1)
        app.processEvents()
        QTimer.singleShot(600, lambda: (save(w, "02_hauptfenster_dunkel.png"), step3()))

    def step3():
        apply_theme(app, "light")
        from icons import make_strip_image
        from PIL import Image
        content = []
        for k in ("net_down", "net_up", "cpu_ram", "claude"):
            t, v, f, s = livedata.details(k)
            content.append((t, v, f, s, tuple(livedata.history(k)), livedata.COLORS.get(k)))
        img = Image.open(io.BytesIO(make_strip_image(content, rotation=0)))
        img.save(os.path.join(OUT_DIR, "03_touch_leiste.png"))
        print("  Gespeichert: docs/screenshots/03_touch_leiste.png")
        w._open_prefs()
        w._prefs.show_page("Überwachung")
        w._prefs.resize(920, 720)
        app.processEvents()
        QTimer.singleShot(600, lambda: (save(w._prefs, "04_einstellungen_ueberwachung.png"), finish()))

    def finish():
        w._prefs.close()
        w.close()
        QTimer.singleShot(100, app.quit)

    QTimer.singleShot(1200, shot1)
    app.exec()


if __name__ == "__main__":
    run()
