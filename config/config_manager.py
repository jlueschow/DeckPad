"""
Lädt und speichert config.json, stellt Standard-Config bereit.

Pfad-Strategie:
  Entwicklung  → data/ relativ zum Projektverzeichnis
  PyInstaller  → ~/Library/Application Support/DeckPad/  (schreibbar)
                 Beim ersten Start wird buttons.json aus dem Bundle kopiert.
"""

import json
import os
import sys
import copy

import devices

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ── Pfade je nach Laufzeitumgebung ────────────────────────────────────────────

if getattr(sys, "frozen", False):
    # PyInstaller-Bundle: Nutzerdaten in ~/Library/Application Support/DeckPad/
    _DATA_DIR      = os.path.expanduser("~/Library/Application Support/DeckPad")
    _BUNDLE_ASSETS = getattr(sys, "_MEIPASS", BASE_DIR)  # Bundle-Ressourcen (read-only)
else:
    _DATA_DIR      = os.path.join(BASE_DIR, "data")
    _BUNDLE_ASSETS = None

CONFIG_PATH  = os.path.join(_DATA_DIR, "config.json")
PAGES_DIR    = os.path.join(_DATA_DIR, "library", "pages")
BUTTONS_PATH = os.path.join(_DATA_DIR, "library", "buttons.json")


def _init_user_data():
    """
    Initialisiert ~/Library/Application Support/DeckPad/ beim ersten Start.
    Kopiert buttons.json aus dem Bundle-Ressourcen-Verzeichnis.
    Muss vor dem ersten ConfigManager.load() aufgerufen werden.
    """
    if not getattr(sys, "frozen", False):
        return   # Nur im Bundle nötig

    lib_dir = os.path.join(_DATA_DIR, "library")
    pages_dir = os.path.join(lib_dir, "pages")
    os.makedirs(pages_dir, exist_ok=True)

    import shutil

    # buttons.json aus Bundle kopieren falls noch nicht vorhanden
    if not os.path.exists(BUTTONS_PATH) and _BUNDLE_ASSETS:
        src = os.path.join(_BUNDLE_ASSETS, "data", "library", "buttons.json")
        if os.path.exists(src):
            shutil.copy2(src, BUTTONS_PATH)

    # Generische Seiten-Presets aus Bundle kopieren (nur falls noch nicht vorhanden)
    if _BUNDLE_ASSETS:
        bundle_pages = os.path.join(_BUNDLE_ASSETS, "data", "library", "pages")
        if os.path.isdir(bundle_pages):
            for fname in os.listdir(bundle_pages):
                if fname.endswith(".json"):
                    dst = os.path.join(pages_dir, fname)
                    if not os.path.exists(dst):
                        shutil.copy2(os.path.join(bundle_pages, fname), dst)


class ConfigManager:
    def __init__(self):
        self._config = None
        self._pages_cache = {}
        self._buttons_cache = None

    # ── Config ────────────────────────────────────────────────────────────────

    def load(self) -> dict:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                self._config = json.load(f)
        else:
            self._config = self._default_config()
        # Mehrgeräte-Konfiguration: Top-Level (scenes, active_scene, brightness) gehört immer zum
        # aktiven Gerät "device"; die Daten der anderen Modelle liegen in "device_data".
        self._config.setdefault("device", devices.DEFAULT_ID)
        self._config.setdefault("device_mode", devices.MODE_AUTO)
        self._config.setdefault("device_data", {})
        if self._config["device"] not in devices.PROFILES:
            self._config["device"] = devices.DEFAULT_ID
        devices.set_active(self._config["device"])
        for scene in self._config.get("scenes", []):
            self._fit_scene(scene)
        # Migration: Claude-Tokens als Prozent der Kontingente (Wunsch 06.12.2026)
        _live_map = {"tokens_5h": "claude_5h", "tokens_today": "claude_week"}
        for scene in self._config.get("scenes", []) + [
                s for d in self._config.get("device_data", {}).values() for s in d.get("scenes", [])]:
            for z in scene.get("strip", []):
                if z.get("live") in _live_map:
                    z["live"] = _live_map[z["live"]]
        # Migration: alte Nav-Beschriftung ohne Umlaut
        for scene in self._config.get("scenes", []):
            for nav in scene.get("nav_buttons", []):
                if nav.get("label") == "Zurueck":
                    nav["label"] = "Zurück"
        # Migration: dante-Konfiguration einfügen falls fehlend
        if "dante" not in self._config:
            self._config["dante"] = {"host": "", "api_key": ""}
        return self._config

    def save(self, config: dict = None):
        if config:
            self._config = config
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)

    # ── Mehrere Geräte ────────────────────────────────────────────────────────

    def set_device(self, profile_id: str):
        """
        Schaltet auf die Konfiguration eines anderen Modells um. Szenen, aktive Szene und
        Helligkeit des bisherigen Modells werden abgelegt, die des neuen geladen (bzw. neu angelegt).
        """
        config = self.get()
        if profile_id not in devices.PROFILES or profile_id == config["device"]:
            return
        store = config["device_data"]
        store[config["device"]] = {
            "scenes":       config.get("scenes", []),
            "active_scene": config.get("active_scene", 0),
            "brightness":   config.get("brightness", 80),
        }
        new = store.pop(profile_id, None)
        config["device"] = profile_id
        devices.set_active(profile_id)
        if new is None:
            new = {
                "scenes": [self._empty_scene(i, f"Szene {i + 1}") for i in range(3)],
                "active_scene": 0,
                "brightness": config.get("brightness", 80),
            }
        config["scenes"]       = new["scenes"]
        config["active_scene"] = min(new.get("active_scene", 0), max(len(new["scenes"]) - 1, 0))
        config["brightness"]   = new.get("brightness", 80)
        for scene in config["scenes"]:
            self._fit_scene(scene)
        self.save()

    def set_device_mode(self, mode: str):
        """"auto" oder eine Profil-ID."""
        if mode != devices.MODE_AUTO and mode not in devices.PROFILES:
            mode = devices.MODE_AUTO
        self.get()["device_mode"] = mode
        self.save()

    def _fit_scene(self, scene: dict):
        """Passt eine Szene an das Layout des aktiven Modells an (auffüllen / abschneiden)."""
        p = devices.active()
        buttons = {b["index"]: b for b in scene.get("buttons", []) if isinstance(b, dict)}
        scene["buttons"] = [
            buttons.get(i, {"index": i, "label": "", "icon": None, "action": None})
            for i in range(1, p.key_count + 1)
        ]
        knobs = {k["index"]: k for k in scene.get("knobs", []) if isinstance(k, dict)}
        scene["knobs"] = [
            knobs.get(i, {"index": i, "label": "—", "action": None, "press_action": None})
            for i in range(1, p.knobs + 1)
        ]
        for knob in scene["knobs"]:
            knob.setdefault("press_action", None)
        self._apply_scroll_knob(scene)
        self._fit_strip(scene)
        if p.has_nav:
            if not scene.get("nav_buttons"):
                scene["nav_buttons"] = self._default_nav_buttons()
        else:
            scene["nav_buttons"] = []

    @staticmethod
    def _fit_strip(scene: dict):
        """Touch-Leiste: Zonen 1..n (Aktion + Beschriftung); ohne Leiste entfällt der Schlüssel."""
        n = devices.active().strip_zones
        if not n:
            scene.pop("strip", None)
            return
        zones = {z["index"]: z for z in scene.get("strip", []) if isinstance(z, dict)}
        scene["strip"] = [
            zones.get(i, {"id": f"strip_{i}", "index": i, "label": "", "action": None})
            for i in range(1, n + 1)
        ]

    @staticmethod
    def _apply_scroll_knob(scene: dict):
        """Belegt den Standard-Seitenregler des Modells, solange er noch frei ist."""
        n = devices.active().scroll_knob
        knob = next((k for k in scene.get("knobs", []) if k["index"] == n), None) if n else None
        if knob and not knob.get("action"):
            knob["action"] = {"type": "scene_scroll"}
            if knob.get("label") in ("", "—"):
                knob["label"] = "Seiten"

    def get(self) -> dict:
        if self._config is None:
            self.load()
        return self._config

    def set_theme(self, mode: str):
        """Erscheinungsbild der App: system | light | dark (gilt für alle Geräte)."""
        self.get()["theme"] = mode
        self.save()

    def set_brightness(self, value: int):
        self.get()["brightness"] = max(0, min(100, value))
        self.save()

    def set_active_scene(self, index: int):
        self.get()["active_scene"] = index
        self.save()

    def get_scene(self, index: int) -> dict:
        return self.get()["scenes"][index]

    def update_scene(self, index: int, scene: dict):
        self.get()["scenes"][index] = scene
        self.save()

    def update_button(self, scene_index: int, button_index: int, button_data: dict):
        self.get()["scenes"][scene_index]["buttons"][button_index] = button_data
        self.save()

    def add_scene(self, name: str = None) -> int:
        """Fügt eine neue leere Szene am Ende hinzu. Gibt den neuen Index zurück."""
        scenes = self.get()["scenes"]
        new_index = len(scenes)
        if name is None:
            name = f"Szene {new_index + 1}"
        scenes.append(self._empty_scene(new_index, name))
        self.save()
        return new_index

    def move_scene(self, from_idx: int, to_idx: int):
        """
        Verschiebt eine Szene von from_idx nach to_idx.
        Aktualisiert active_scene entsprechend.
        """
        scenes = self.get()["scenes"]
        n = len(scenes)
        if not (0 <= from_idx < n and 0 <= to_idx < n) or from_idx == to_idx:
            return
        scenes.insert(to_idx, scenes.pop(from_idx))
        for i, s in enumerate(scenes):
            s["id"] = f"scene_{i}"
        # active_scene Index nachführen
        active = self.get().get("active_scene", 0)
        if active == from_idx:
            self.get()["active_scene"] = to_idx
        elif from_idx < to_idx and from_idx < active <= to_idx:
            self.get()["active_scene"] = active - 1
        elif from_idx > to_idx and to_idx <= active < from_idx:
            self.get()["active_scene"] = active + 1
        self.save()

    def delete_scene(self, index: int):
        """Löscht Szene an Position index. Mindestens eine Szene bleibt erhalten."""
        scenes = self.get()["scenes"]
        if len(scenes) <= 1:
            return
        scenes.pop(index)
        # IDs neu durchnummerieren
        for i, scene in enumerate(scenes):
            scene["id"] = f"scene_{i}"
        # active_scene ggf. korrigieren
        active = self.get().get("active_scene", 0)
        if active >= len(scenes):
            self.get()["active_scene"] = len(scenes) - 1
        self.save()

    def save_page(self, page: dict) -> str:
        """
        Speichert eine Seite in der Bibliothek.
        Erzeugt eine eindeutige page_id aus dem Namen (z. B. "Voice Control" → "voice_control").
        Falls die Datei bereits existiert wird _2, _3, … angehängt.
        Gibt die verwendete page_id zurück.
        """
        import re
        name    = page.get("name", "Seite")
        base_id = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "seite"
        os.makedirs(PAGES_DIR, exist_ok=True)
        page_id = base_id
        counter = 2
        while os.path.exists(os.path.join(PAGES_DIR, f"{page_id}.json")):
            page_id = f"{base_id}_{counter}"
            counter += 1
        page["id"] = page_id
        path = os.path.join(PAGES_DIR, f"{page_id}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(page, f, indent=2, ensure_ascii=False)
        self._pages_cache[page_id] = page
        return page_id

    def apply_page_to_scene(self, scene_index: int, page_id: str):
        """Übernimmt eine Bibliotheks-Seite als Szene."""
        page = self.load_page(page_id)
        if page:
            scene = copy.deepcopy(page)
            scene["id"] = f"scene_{scene_index}"
            scene["source_page"] = page_id
            self._fit_scene(scene)
            self.get()["scenes"][scene_index] = scene
            self.save()

    # ── Seiten-Bibliothek ─────────────────────────────────────────────────────

    def load_all_pages(self) -> list[dict]:
        pages = []
        if not os.path.isdir(PAGES_DIR):
            return pages
        for fname in sorted(os.listdir(PAGES_DIR)):
            if fname.endswith(".json"):
                page = self.load_page(fname[:-5])
                if page:
                    pages.append(page)
        return pages

    def load_page(self, page_id: str) -> dict | None:
        if page_id in self._pages_cache:
            return self._pages_cache[page_id]
        path = os.path.join(PAGES_DIR, f"{page_id}.json")
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            page = json.load(f)
        self._pages_cache[page_id] = page
        return page

    # ── Button-Bibliothek ─────────────────────────────────────────────────────

    def load_buttons(self) -> dict:
        if self._buttons_cache:
            return self._buttons_cache
        if not os.path.exists(BUTTONS_PATH):
            return {"categories": []}
        with open(BUTTONS_PATH, "r", encoding="utf-8") as f:
            self._buttons_cache = json.load(f)
        return self._buttons_cache

    def _save_buttons(self, data: dict):
        """Schreibt buttons.json und leert den Cache."""
        self._buttons_cache = data
        os.makedirs(os.path.dirname(BUTTONS_PATH), exist_ok=True)
        with open(BUTTONS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    def _custom_category(self, data: dict) -> dict:
        """Gibt die 'Eigene Buttons'-Kategorie zurück (legt sie bei Bedarf an)."""
        cat = next((c for c in data["categories"] if c["id"] == "custom"), None)
        if cat is None:
            cat = {"id": "custom", "name": "Eigene Buttons", "buttons": []}
            data["categories"].insert(0, cat)
        return cat

    def add_custom_button(self, btn: dict) -> str:
        """
        Fügt einen Benutzer-Button zur Kategorie 'Eigene Buttons' hinzu.
        Generiert eine eindeutige ID aus dem Label. Gibt die ID zurück.
        """
        import re
        data = copy.deepcopy(self.load_buttons())
        cat  = self._custom_category(data)

        label   = btn.get("label", "button")
        base_id = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_") or "button"
        taken   = {b["id"] for b in cat["buttons"]}
        btn_id  = base_id
        counter = 2
        while btn_id in taken:
            btn_id = f"{base_id}_{counter}"
            counter += 1

        new_btn = copy.deepcopy(btn)
        new_btn["id"] = btn_id
        cat["buttons"].append(new_btn)
        self._save_buttons(data)
        return btn_id

    def update_custom_button(self, btn: dict):
        """Aktualisiert einen vorhandenen Benutzer-Button (Suche per id)."""
        data = copy.deepcopy(self.load_buttons())
        cat  = next((c for c in data["categories"] if c["id"] == "custom"), None)
        if cat is None:
            return
        for i, b in enumerate(cat["buttons"]):
            if b["id"] == btn["id"]:
                cat["buttons"][i] = copy.deepcopy(btn)
                break
        self._save_buttons(data)

    def delete_custom_button(self, btn_id: str):
        """Löscht einen Benutzer-Button. Entfernt die Kategorie wenn sie leer wird."""
        data = copy.deepcopy(self.load_buttons())
        cat  = next((c for c in data["categories"] if c["id"] == "custom"), None)
        if cat is None:
            return
        cat["buttons"] = [b for b in cat["buttons"] if b["id"] != btn_id]
        if not cat["buttons"]:
            data["categories"] = [c for c in data["categories"] if c["id"] != "custom"]
        self._save_buttons(data)

    # ── Standard-Config ────────────────────────────────────────────────────────

    def _default_config(self) -> dict:
        return {
            "version": "1.0",
            "device": devices.DEFAULT_ID,
            "device_mode": devices.MODE_AUTO,
            "device_data": {},
            "brightness": 80,
            "active_scene": 0,
            "dante": {"host": "", "api_key": ""},
            "scenes": [
                self._empty_scene(0, "Szene 1"),
                self._empty_scene(1, "Szene 2"),
                self._empty_scene(2, "Szene 3"),
            ]
        }

    def _default_nav_buttons(self) -> list:
        return [
            {"id": "prev", "label": "Zurück", "action": {"type": "scene_prev"}},
            {"id": "home", "label": "Home",    "action": {"type": "scene_home"}},
            {"id": "next", "label": "Weiter",  "action": {"type": "scene_next"}},
        ]

    def _empty_scene(self, index: int, name: str) -> dict:
        p = devices.active()
        scene = {
            "id": f"scene_{index}",
            "name": name,
            "source_page": None,
            "buttons": [
                {"index": i, "label": "", "icon": None, "action": None}
                for i in range(1, p.key_count + 1)
            ],
            "knobs": [
                {"index": i, "label": "—", "action": None, "press_action": None}
                for i in range(1, p.knobs + 1)
            ],
            "nav_buttons": self._default_nav_buttons() if p.has_nav else [],
        }
        self._apply_scroll_knob(scene)
        self._fit_strip(scene)
        return scene


# Globale Instanz
cfg = ConfigManager()
