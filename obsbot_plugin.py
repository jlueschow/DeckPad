"""
Eingebautes Plugin „OBSBOT“: Bildmischer Talent 2 (talent.py) und Kameras Tail 2 (tailcam.py).

Hier steht nur, was der Editor braucht: welche Funktionen es für Tasten, Regler und Leistenzonen
gibt und wie eine Auswahl in die gespeicherten Daten übersetzt wird (und zurück). Kein Qt, damit
es ohne Oberfläche testbar bleibt. Der Editor selbst liegt in app/obsbot_editor.py.

Eine Auswahl ist ein dict:
  Taste:  {"area", "cmd", "signal", "n", "cam", "opts": set, "page"}
  Regler: {"area", "axis", "press", "cam"}
  Zone:   {"area", "view", "tap", "cam"}
"""

PLUGIN = {
    "id": "obsbot",
    "name": "OBSBOT Talent und Tail",
    "description": "Bildmischer OBSBOT Talent 2 und Kameras OBSBOT Tail 2: Tasten, Regler und "
                   "Touch-Leiste mit eigenem Editor, die Seitenvorlagen „Talent Kameras“ und "
                   "„Kamera einrichten“.",
    "entry": "OBSBOT-Kamera …",
    "default": True,
    "types": ("talent", "tailcam"),
    "pages": ("talent_cameras", "camera_setup"),
}

AREAS = [("talent", "Talent (Bildmischer)"), ("tailcam", "Tail (Kamera einstellen)")]

# Tastenfunktionen: (Befehl, Name in der Liste, Ansicht auf der Taste, Parameter, Optionen langer Druck, Kurzname)
KEYS = {
    "talent": [
        ("camera",    "Signal auf Sendung schalten", "camera",    "signal",   (),                 ""),
        ("prepare",   "Nur steuern (an/aus)",        "prepare",   None,       (),                 "Nur steuern"),
        ("preset",    "Position abrufen",            "preset",    "position", ("store",),         ""),
        ("ftb",       "Schwarzblende",               "ftb",       None,       ("guard",),         "Schwarz"),
        ("record",    "Aufnahme starten/stoppen",    "record",    None,       ("guard",),         "Aufnahme"),
        ("vfa",       "Bild folgt Ton (VFA)",        "vfa",       "mode",     (),                 "VFA"),
        ("live",      "Live-Bild an/aus",            "live",      None,       (),                 "Live-Bild"),
        ("autofocus", "Autofokus",                   "autofocus", None,       (),                 "Autofokus"),
        ("home",      "Grundstellung",               "home",      None,       (),                 "Grundstellung"),
        ("speed",     "Tempo umschalten",            "speed",     None,       (),                 "Tempo"),
    ],
    "tailcam": [
        ("next_cam",   "Kamera umschalten",          "head",      None,       ("goto",),          "Kamera"),
        ("track",      "Verfolgen an/aus",           "track",     "cam",      (),                 "Verfolgen"),
        ("tempo",      "Folge-Tempo",                "tempo",     "cam",      (),                 "Folge-Tempo"),
        ("onlyme",     "Nur ich",                    "onlyme",    "cam",      (),                 "Nur ich"),
        ("focus_auto", "Fokus",                      "focus",     "cam",      ("manual_focus",),  "Fokus"),
        ("exposure",   "Belichtung (Auto/Manuell)",  "exposure",  "cam",      (),                 "Belichtung"),
        ("balance",    "Weißabgleich",               "balance",   "cam",      (),                 "Weißabgl."),
        ("style",      "Bildstil",                   "style",     "cam",      (),                 "Bildstil"),
        ("hdr",        "HDR",                        "hdr",       "cam",      (),                 "HDR"),
        ("match",      "Angleichen",                 "match",     "cam",      ("guard",),         "Angleichen"),
    ],
}

OPTIONS = {
    "store":        "Langer Druck speichert die aktuelle Position hier",
    "guard":        "Nur mit langem Druck auslösen (Schutz vor Versehen)",
    "manual_focus": "Langer Druck stellt den Fokus auf manuell",
    "goto":         "Langer Druck öffnet die Seite",
}

AXES = {
    "talent": [("pan", "Schwenken"), ("tilt", "Neigen"), ("zoom", "Zoom")],
    "tailcam": [("ev", "Belichtung"), ("kelvin", "Farbtemperatur"), ("value", "Bildwert")],
}
KNOB_PRESS = {
    "talent": [("", "Nichts"), ("home", "Grundstellung"), ("autofocus", "Autofokus"),
               ("speed", "Tempo umschalten"), ("prepare", "Nur steuern (an/aus)")],
    "tailcam": [("", "Nichts"), ("ev_zero", "Belichtung auf 0"),
                ("balance_auto", "Weißabgleich automatisch"),
                ("value_next", "Nächster Bildwert (Helligkeit, Kontrast …)"),
                ("focus_auto", "Autofokus")],
}

STRIP_VIEWS = {
    "talent": [("talent_pgm", "Auf Sendung"), ("talent_sel", "Du steuerst"),
               ("talent_speed", "Tempo"), ("talent_rec", "Aufnahme")],
    "tailcam": [("ev", "Belichtung"), ("kelvin", "Farbtemperatur"), ("value", "Bildwert"),
                ("battery", "Akku")],
}
STRIP_TAPS = {
    "talent": [("", "Nichts"), ("speed", "Tempo umschalten"), ("prepare", "Nur steuern (an/aus)"),
               ("autofocus", "Autofokus"), ("home", "Grundstellung")],
    "tailcam": [("", "Nichts"), ("ev_zero", "Belichtung auf 0"),
                ("balance_auto", "Weißabgleich automatisch"), ("value_next", "Nächster Bildwert"),
                ("track", "Verfolgen an/aus")],
}

# Wirkung der VFA-Taste (gleiche Liste wie talent.VFA_MODES)
VFA_MODES = (("toggle", "Umschalten"), ("on", "Einschalten"), ("off", "Ausschalten"))

TYPES = PLUGIN["types"]


def _key(area: str, cmd: str):
    return next((k for k in KEYS.get(area, []) if k[0] == cmd), None)


def _is_strip(kind: str, data: dict) -> bool:
    return kind == "strip" or str(data.get("id", "")).startswith("strip_")


# ── Gehört ein Element zu diesem Plugin? ─────────────────────────────────────

def owns(kind: str, data: dict) -> bool:
    data = data or {}
    t = lambda d: (d or {}).get("type")
    if _is_strip(kind, data):
        live = str(data.get("live") or "")
        return live.startswith(("talent_", "tailcam:")) or t(data.get("action")) in TYPES
    if kind == "knob":
        return t(data.get("action")) in TYPES or t(data.get("press_action")) in TYPES
    if kind == "button":
        return any(t(data.get(f)) in TYPES for f in ("icon", "action", "long_action"))
    return False


# ── Tasten ────────────────────────────────────────────────────────────────────

def default_button() -> dict:
    return {"area": "talent", "cmd": "camera", "signal": "", "n": 1, "cam": "", "opts": set(),
            "page": "", "mode": "toggle"}


def parse_button(btn: dict) -> dict:
    sel = default_button()
    btn = btn or {}
    action, long_action, icon = btn.get("action") or {}, btn.get("long_action") or {}, btn.get("icon") or {}
    main = action if action.get("type") in TYPES else {}
    if not main and long_action.get("type") in TYPES and long_action.get("cmd") not in ("store", "focus_manual"):
        main = long_action            # nur mit langem Druck
        sel["opts"].add("guard")
    area = main.get("type") or (icon.get("type") if icon.get("type") in TYPES else "talent")
    sel["area"] = area
    cmd = main.get("cmd")
    if not cmd:                        # nur das Bild ist bekannt
        view = icon.get("view", "")
        cmd = next((k[0] for k in KEYS[area] if k[2] == view), KEYS[area][0][0])
    sel["cmd"] = cmd
    sel["signal"] = main.get("name") or icon.get("name") or ""
    sel["n"] = int(main.get("n") or icon.get("n") or 1)
    sel["cam"] = main.get("cam") or icon.get("cam") or ""
    mode = main.get("mode") or icon.get("mode")
    sel["mode"] = mode if mode in dict(VFA_MODES) else "toggle"
    if long_action.get("type") == "talent" and long_action.get("cmd") == "store":
        sel["opts"].add("store")
    if long_action.get("type") == "tailcam" and long_action.get("cmd") == "focus_manual":
        sel["opts"].add("manual_focus")
    if long_action.get("type") == "scene_goto":
        sel["opts"].add("goto")
        sel["page"] = long_action.get("name", "")
    return sel


def build_button(sel: dict):
    """(icon, action, long_action) für die gespeicherten Daten."""
    area, cmd = sel["area"], sel["cmd"]
    spec = _key(area, cmd) or KEYS[area][0]
    cmd, _, view, param, allowed, _ = spec
    opts = set(sel.get("opts") or ()) & set(allowed)
    action = {"type": area, "cmd": cmd}
    icon = {"type": area, "view": view}
    if param == "signal":
        action["name"] = icon["name"] = sel.get("signal", "")
    elif param == "position":
        action["n"] = icon["n"] = int(sel.get("n") or 1)
    elif param == "mode":
        mode = sel.get("mode") if sel.get("mode") in dict(VFA_MODES) else "toggle"
        action["mode"] = icon["mode"] = mode
    elif param == "cam" and sel.get("cam"):
        action["cam"] = icon["cam"] = sel["cam"]
    long_action = None
    if "store" in opts:
        long_action = {"type": "talent", "cmd": "store", "n": action["n"]}
    elif "manual_focus" in opts:
        long_action = dict(action, cmd="focus_manual")
    elif "goto" in opts and sel.get("page"):
        long_action = {"type": "scene_goto", "name": sel["page"]}
    elif "guard" in opts:
        action, long_action = None, action
    return icon, action, long_action


def button_label(sel: dict) -> str:
    spec = _key(sel["area"], sel["cmd"])
    if not spec:
        return ""
    if spec[3] == "signal":
        return sel.get("signal", "")
    if spec[3] == "position":
        return f"Position {int(sel.get('n') or 1)}"
    if spec[3] == "mode":
        return {"on": "VFA an", "off": "VFA aus"}.get(sel.get("mode"), "VFA")
    return spec[5]


# ── Regler ────────────────────────────────────────────────────────────────────

def parse_knob(knob: dict) -> dict:
    knob = knob or {}
    action, press = knob.get("action") or {}, knob.get("press_action") or {}
    area = action.get("type") if action.get("type") in TYPES else \
        press.get("type") if press.get("type") in TYPES else "talent"
    axes = [a for a, _ in AXES[area]]
    return {"area": area,
            "axis": action.get("axis") if action.get("axis") in axes else axes[0],
            "press": press.get("cmd", "") if press.get("type") == area else "",
            "cam": action.get("cam") or press.get("cam") or ""}


def build_knob(sel: dict):
    """(action, press_action)."""
    area = sel["area"]
    action = {"type": area, "axis": sel["axis"]}
    press = {"type": area, "cmd": sel["press"]} if sel.get("press") else None
    if area == "tailcam" and sel.get("cam"):
        action["cam"] = sel["cam"]
        if press:
            press["cam"] = sel["cam"]
    return action, press


def knob_label(sel: dict) -> str:
    name = dict(AXES[sel["area"]]).get(sel["axis"], "")
    return "Farbtemp." if name == "Farbtemperatur" else name


# ── Leistenzonen ──────────────────────────────────────────────────────────────

def parse_strip(zone: dict) -> dict:
    zone = zone or {}
    live, action = str(zone.get("live") or ""), zone.get("action") or {}
    if live.startswith("tailcam:"):
        _, view, cam = (live.split(":", 2) + ["", ""])[:3]
        area = "tailcam"
    elif live.startswith("talent_"):
        area, view, cam = "talent", live, ""
    else:
        area = action.get("type") if action.get("type") in TYPES else "talent"
        view, cam = STRIP_VIEWS[area][0][0], action.get("cam", "")
    tap = action.get("cmd", "") if action.get("type") == area else ""
    return {"area": area, "view": view, "tap": tap, "cam": cam or action.get("cam", "")}


def build_strip(sel: dict):
    """(live, action)."""
    area = sel["area"]
    live = f"tailcam:{sel['view']}:{sel.get('cam', '')}" if area == "tailcam" else sel["view"]
    action = None
    if sel.get("tap"):
        action = {"type": area, "cmd": sel["tap"]}
        if area == "tailcam" and sel.get("cam"):
            action["cam"] = sel["cam"]
    return live, action


# ── Listen für die Auswahl ────────────────────────────────────────────────────

def signals(live: list, cached: list, current: str = "") -> list:
    """Signale des Talent: live gelesen, sonst der letzte bekannte Stand; die aktuelle Wahl immer dabei."""
    names = list(live or cached or [])
    if current and current not in names:
        names.append(current)
    return names
