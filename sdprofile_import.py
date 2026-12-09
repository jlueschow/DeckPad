"""
Import von Profilen der Hersteller-Software (.SDProfile, Stream-Dock-Format) als DeckPad-Seiten.

Eine .SDProfile-Datei ist ein ZIP-Archiv:
  manifest.json                     Name, Gerät, Seitenliste ("Pages") und eine Grundbelegung ("Actions")
  profiles/<UUID>.sdProfile/        je Seite ein manifest.json mit "Actions" und eigene Bilder in Images/
  Images/                           Bilder der Grundbelegung

Positionen heißen "Spalte,Zeile". Beim AKP03E sind Spalte 0–2 / Zeile 0–1 die LCD-Tasten,
"3,0", "3,1", "4,1" die Regler 1–3. Tastenkürzel stehen als macOS-Tastencodes (VKeyCode) mit
Modifier-Flags; bei Reglern gilt Hotkeys[0] = links drehen, [1] = rechts drehen, [2] = drücken.

Übernommen werden Tastenkürzel, Webseiten, Lautstärke, Home-Assistant-Entitäten (als Umschalten)
und eigene Bilder (nur lokal in die Nutzerdaten, nicht ins Repository). Eingebaute Bilder der
Hersteller-Software („Images/btn_…“) und unbekannte Aktionen werden als Hinweis gemeldet.
"""

import json
import os
import re
import shutil
import zipfile

# Regler-Positionen der Hersteller-Software (AKP03E)
_KNOB_POS = {"3,0": 1, "3,1": 2, "4,1": 3, "4,0": 3}
_SRC_COLS = 3


def _keyname_by_code() -> dict:
    """macOS-Tastencode → Tastenname, wie actions.send_shortcut ihn versteht."""
    from actions import _KEYCODES_MACOS
    names = {}
    for name, code in _KEYCODES_MACOS.items():
        # sprechende Namen bevorzugen (comma statt ",")
        if code not in names or (len(name) > 1 and not names[code].isalpha() and len(names[code]) == 1):
            names[code] = name
    for code, name in ((43, ","), (47, "."), (27, "-"), (24, "=")):
        names[code] = name
    return names


def _hotkey(h: dict, names: dict):
    code = h.get("VKeyCode", -1)
    if code is None or code < 0:
        return None
    key = names.get(code)
    if key is None:
        return None
    mods = [m for flag, m in (("KeyCmd", "cmd"), ("KeyCtrl", "ctrl"), ("KeyOption", "alt"),
                              ("KeyShift", "shift")) if h.get(flag) or h.get("R" + flag)]
    return "+".join(mods + [key])


def _image(state: dict, folder: str, out_dir: str, tag: str):
    """Eigenes Bild in die Nutzerdaten kopieren. Gibt den Zielpfad oder None zurück."""
    img = (state or {}).get("Image") or ""
    if not img or img.startswith(("Images/btn_", "images/", "Images/volume")):
        return None
    for cand in (os.path.join(folder, "Images", img), os.path.join(folder, img)):
        if os.path.isfile(cand):
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, f"{tag}_{os.path.basename(img)}")
            shutil.copyfile(cand, dst)
            return dst
    return None


def _convert_actions(actions: dict, folder: str, out_dir: str, page_tag: str, profile, notes: list):
    names = _keyname_by_code()
    buttons, knobs = {}, {}
    for pos, a in sorted(actions.items()):
        uuid = a.get("UUID", "")
        kind = uuid.rsplit(".", 1)[-1]
        settings = a.get("Settings") or {}
        states = a.get("States") or [{}]
        title = (states[0].get("Title") or "").strip()
        try:
            col, row = (int(x) for x in pos.split(","))
        except ValueError:
            continue
        hotkeys = [_hotkey(h, names) for h in settings.get("Hotkeys", [])]

        if pos in _KNOB_POS and col >= _SRC_COLS:
            k = _KNOB_POS[pos]
            if kind == "volume":
                knobs[k] = {"label": title or "Lautstärke", "action": {"type": "volume"}}
            elif kind == "hotkey" and (hotkeys[:2] != [None, None]):
                ccw, cw = (hotkeys + [None, None])[:2]
                arrows = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
                auto = f"{arrows.get(ccw, ccw) or '–'} {arrows.get(cw, cw) or '–'}"
                knob = {"label": title or auto, "action": {"type": "shortcut_turn",
                                                         "key_ccw": ccw or "", "key_cw": cw or ""}}
                if len(hotkeys) > 2 and hotkeys[2]:
                    knob["press_action"] = {"type": "shortcut", "keys": hotkeys[2]}
                knobs[k] = knob
            else:
                notes.append(f"Regler {k}: „{a.get('Name')}“ nicht übernommen")
            continue

        if col >= _SRC_COLS or col >= profile.key_cols or row >= profile.key_rows:
            notes.append(f"Position {pos} passt nicht auf das {profile.name}")
            continue
        idx = row * profile.key_cols + col + 1
        btn = {"index": idx, "label": title, "icon": None, "action": None}
        if kind == "hotkey":
            if hotkeys and hotkeys[0]:
                btn["action"] = {"type": "shortcut", "keys": hotkeys[0]}
            else:
                notes.append(f"Taste „{title or pos}“: kein Tastenkürzel hinterlegt")
        elif kind == "website":
            btn["action"] = {"type": "open_url", "url": settings.get("path", "")}
        elif kind in ("dual-state-entity", "entity"):
            ent = (settings.get("display") or {}).get("entityId", "")
            btn["action"] = {"type": "ha_service", "service": "homeassistant.toggle", "entity_id": ent}
            btn["label"] = title or ent.split(".")[-1]
        else:
            notes.append(f"Taste {pos}: „{a.get('Name')}“ wird nicht unterstützt")
            continue
        path = _image(states[0], folder, out_dir, page_tag)
        if path:
            btn["icon"] = {"type": "file", "path": path}
        else:
            btn["icon"] = {"type": "text"}
        buttons[idx] = btn
    return buttons, knobs


def import_sdprofile(path: str, profile=None, data_dir: str = None):
    """
    Liest eine .SDProfile-Datei. Gibt (Seiten, Hinweise) zurück; Seiten im DeckPad-Format
    für das Geräteprofil `profile` (Standard: aktives Gerät). Bilder landen unter
    <Nutzerdaten>/icons/imported/<Profilname>/.
    """
    import tempfile
    import devices
    from config.config_manager import _DATA_DIR, cfg
    profile = profile or devices.active()
    data_dir = data_dir or _DATA_DIR
    notes, pages = [], []
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(path) as z:
            for member in z.namelist():   # keine Pfade außerhalb des Arbeitsordners
                target = os.path.realpath(os.path.join(tmp, member))
                if not target.startswith(os.path.realpath(tmp) + os.sep):
                    raise ValueError("Ungültiger Pfad im Archiv")
            z.extractall(tmp)
        root = json.load(open(os.path.join(tmp, "manifest.json"), encoding="utf-8"))
        name = (root.get("Name") or os.path.splitext(os.path.basename(path))[0]).strip()
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", name) or "Profil"
        out_dir = os.path.join(data_dir, "icons", "imported", safe)
        src_dev = root.get("DeviceUUID", "")
        if src_dev and "AKP03" not in src_dev.upper():
            notes.append(f"Profil stammt von „{src_dev}“; Positionen wie beim AKP03E angenommen")

        sources = []
        page_ids = (root.get("Pages") or {}).get("Pages") or []
        for n, pid in enumerate(page_ids, 1):
            folder = os.path.join(tmp, "profiles", pid)
            mf = os.path.join(folder, "manifest.json")
            if os.path.isfile(mf):
                m = json.load(open(mf, encoding="utf-8"))
                sources.append((m.get("Name") or f"{name} {n}", m.get("Actions") or {}, folder, f"p{n}"))
        if root.get("Actions") and not sources:
            # Grundbelegung (meist Werksbelegung der Hersteller-Software) nur ohne eigene Seiten
            sources.append((f"{name} – Grundbelegung", root["Actions"], tmp, "root"))

        for pname, actions, folder, tag in sources:
            buttons, knobs = _convert_actions(actions, folder, out_dir, tag, profile, notes)
            scene = cfg._empty_scene(0, pname, profile)
            for b in scene["buttons"]:
                if b["index"] in buttons:
                    b.update(buttons[b["index"]])
            for k in scene["knobs"]:
                if k["index"] in knobs:
                    k.update(knobs[k["index"]])
            pages.append(scene)
    return pages, notes
