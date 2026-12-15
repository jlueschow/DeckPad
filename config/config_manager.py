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
        if self._migrate_to_devices(self._config):
            self._backup_once("bak-vor-mehrgeraete")
            self.save()
        self._config.setdefault("device_mode", devices.MODE_AUTO)
        store = self._config["devices"]
        if not store:
            store.update(self._default_config()["devices"])
        for d in store.values():
            if d.get("profile") not in devices.PROFILES:
                continue   # unbekanntes Modell: Daten unangetastet lassen
            d.setdefault("name", "")
            d.setdefault("brightness", 80)
            d.setdefault("scenes", [])
            if not d["scenes"]:
                d["scenes"] = self._default_scenes(devices.get(d["profile"]))
            d["active_scene"] = min(max(d.get("active_scene", 0), 0), len(d["scenes"]) - 1)
            for scene in d["scenes"]:
                self._fit_scene(scene, devices.get(d["profile"]))
        if self._config.get("edit_device") not in self._known_keys():
            self._config["edit_device"] = self._known_keys()[0] if self._known_keys() \
                else self._add_device(self._placeholder(devices.DEFAULT_ID), devices.DEFAULT_ID)
        devices.set_active(self.dev()["profile"])
        all_scenes = [s for d in store.values() for s in d.get("scenes", [])]
        # Migration: Claude-Tokens als Prozent der Kontingente (Wunsch 06.12.2026)
        _live_map = {"tokens_5h": "claude_5h", "tokens_today": "claude_week"}
        for scene in all_scenes:
            for z in scene.get("strip", []):
                if z.get("live") in _live_map:
                    z["live"] = _live_map[z["live"]]
        # Migration: alte Nav-Beschriftung ohne Umlaut
        for scene in all_scenes:
            for nav in scene.get("nav_buttons", []):
                if nav.get("label") == "Zurueck":
                    nav["label"] = "Zurück"
        # Migration: dante-Konfiguration einfügen falls fehlend
        if "dante" not in self._config:
            self._config["dante"] = {"host": "", "api_key": ""}
        return self._config

    def _backup_once(self, suffix: str):
        """Legt vor einer Migration einmalig eine Kopie von config.json an."""
        dst = f"{CONFIG_PATH}.{suffix}"
        if os.path.exists(CONFIG_PATH) and not os.path.exists(dst):
            import shutil
            shutil.copy2(CONFIG_PATH, dst)

    @staticmethod
    def _migrate_to_devices(config: dict) -> bool:
        """
        Altes Format (bis 09.12.2026): Top-Level scenes/active_scene/brightness gehören zum Modell
        "device", die anderen Modelle liegen in "device_data". Neu: alles unter "devices", je Gerät
        ein Eintrag. Die Seriennummern sind hier noch unbekannt; die Daten liegen deshalb unter
        Platzhaltern "model:<id>", die das erste verbundene Gerät des Modells übernimmt (claim_device).
        Gibt True zurück, wenn etwas umgebaut wurde.
        """
        if "devices" in config:
            return False
        current = config.pop("device", devices.DEFAULT_ID)
        if current not in devices.PROFILES:
            current = devices.DEFAULT_ID
        per_model = {current: {
            "scenes":       config.pop("scenes", []),
            "active_scene": config.pop("active_scene", 0),
            "brightness":   config.pop("brightness", 80),
        }}
        for pid, data in config.pop("device_data", {}).items():
            if pid not in per_model:
                per_model[pid] = data
        config["devices"] = {
            ConfigManager._placeholder(pid): {
                "profile":      pid,
                "name":         "",
                "scenes":       data.get("scenes", []),
                "active_scene": data.get("active_scene", 0),
                "brightness":   data.get("brightness", 80),
            }
            for pid, data in per_model.items()
        }
        config["edit_device"] = ConfigManager._placeholder(current)
        return True

    def save(self, config: dict = None):
        if config:
            self._config = config
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)

    # ── Mehrere Geräte ────────────────────────────────────────────────────────
    # Jedes Gerät hat unter config["devices"][<Schlüssel>] eigene Szenen, aktive Szene und
    # Helligkeit. Schlüssel = Seriennummer (devices.detect_all) oder Platzhalter "model:<id>"
    # für Daten, die noch keinem Gerät zugeordnet sind. "edit_device" ist das Gerät, das die
    # Oberfläche gerade bearbeitet; dev() ohne Schlüssel liefert dessen Daten.

    PLACEHOLDER = "model:"

    @staticmethod
    def _placeholder(profile_id: str) -> str:
        return ConfigManager.PLACEHOLDER + profile_id

    def _known_keys(self) -> list:
        return [k for k, d in self.get()["devices"].items() if d.get("profile") in devices.PROFILES]

    def device_keys(self) -> list:
        """Alle bekannten Geräte (Schlüssel), in gespeicherter Reihenfolge."""
        return self._known_keys()

    def dev(self, key: str = None) -> dict:
        """Daten eines Geräts (scenes, active_scene, brightness, profile, name); Standard: bearbeitetes."""
        return self.get()["devices"][key or self.get()["edit_device"]]

    def edit_key(self) -> str:
        return self.get()["edit_device"]

    def profile(self, key: str = None) -> devices.DeviceProfile:
        return devices.get(self.dev(key)["profile"])

    def display_name(self, key: str = None) -> str:
        """Eigener Name, sonst Modellname; bei mehreren Geräten des Modells mit Seriennummer-Ende."""
        key = key or self.edit_key()
        d = self.dev(key)
        if d.get("name"):
            return d["name"]
        name = self.profile(key).name
        twins = [k for k in self._known_keys() if self.dev(k)["profile"] == d["profile"]]
        if len(twins) > 1 and not key.startswith(self.PLACEHOLDER):
            name += f" …{key[-4:]}"
        return name

    def set_edit_device(self, key: str):
        """Wählt das Gerät, das die Oberfläche bearbeitet."""
        if key not in self._known_keys() or key == self.edit_key():
            return
        self.get()["edit_device"] = key
        devices.set_active(self.dev(key)["profile"])
        self.save()

    def find_device(self, profile_id: str):
        """Schlüssel eines bekannten Geräts dieses Modells (bearbeitetes zuerst), sonst None."""
        keys = [k for k in self._known_keys() if self.dev(k)["profile"] == profile_id]
        if self.edit_key() in keys:
            return self.edit_key()
        return keys[0] if keys else None

    def claim_device(self, key: str, profile_id: str) -> str:
        """
        Sorgt dafür, dass ein verbundenes Gerät einen Eintrag hat. Ein unbekanntes Gerät übernimmt
        den Platzhalter seines Modells (alte Daten), sonst bekommt es leere Szenen. Gibt `key` zurück.
        """
        store = self.get()["devices"]
        if key in store:
            return key
        placeholder = self._placeholder(profile_id)
        if placeholder in store:
            store[key] = store.pop(placeholder)
            if self.edit_key() == placeholder:
                self.get()["edit_device"] = key
            self.save()
            return key
        self._add_device(key, profile_id)
        self.save()
        return key

    def _add_device(self, key: str, profile_id: str) -> str:
        p = devices.get(profile_id)
        self.get()["devices"][key] = {
            "profile": p.id, "name": "", "scenes": self._default_scenes(p),
            "active_scene": 0, "brightness": 80,
        }
        return key

    def _default_scenes(self, profile: devices.DeviceProfile) -> list:
        return [self._empty_scene(i, f"Szene {i + 1}", profile) for i in range(3)]

    def save(self, config: dict = None):
        if config:
            self._config = config
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(self._config, f, indent=2, ensure_ascii=False)

    # ── Mehrere Geräte ────────────────────────────────────────────────────────

    def set_device_mode(self, mode: str):
        """"auto" oder eine Profil-ID."""
        if mode != devices.MODE_AUTO and mode not in devices.PROFILES:
            mode = devices.MODE_AUTO
        self.get()["device_mode"] = mode
        self.save()

    def _fit_scene(self, scene: dict, p: devices.DeviceProfile):
        """Passt eine Szene an das Layout des Modells `p` an (auffüllen / abschneiden)."""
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
        self._apply_scroll_knob(scene, p)
        self._fit_strip(scene, p)
        if p.has_nav:
            if not scene.get("nav_buttons"):
                scene["nav_buttons"] = self._default_nav_buttons()
        else:
            scene["nav_buttons"] = []

    @staticmethod
    def _fit_strip(scene: dict, p: devices.DeviceProfile):
        """Touch-Leiste: Zonen 1..n (Aktion + Beschriftung); ohne Leiste entfällt der Schlüssel."""
        n = p.strip_zones
        if not n:
            scene.pop("strip", None)
            return
        zones = {z["index"]: z for z in scene.get("strip", []) if isinstance(z, dict)}
        scene["strip"] = [
            zones.get(i, {"id": f"strip_{i}", "index": i, "label": "", "action": None})
            for i in range(1, n + 1)
        ]

    @staticmethod
    def _apply_scroll_knob(scene: dict, p: devices.DeviceProfile):
        """Belegt den Standard-Seitenregler des Modells, solange er noch frei ist."""
        n = p.scroll_knob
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

    # Szenen-Funktionen: `key` = Gerät, ohne Angabe das bearbeitete.

    def set_brightness(self, value: int, key: str = None):
        self.dev(key)["brightness"] = max(0, min(100, value))
        self.save()

    def set_active_scene(self, index: int, key: str = None):
        self.dev(key)["active_scene"] = index
        self.save()

    def get_scene(self, index: int, key: str = None) -> dict:
        return self.dev(key)["scenes"][index]

    def update_scene(self, index: int, scene: dict, key: str = None):
        self.dev(key)["scenes"][index] = scene
        self.save()

    def update_button(self, scene_index: int, button_index: int, button_data: dict, key: str = None):
        self.dev(key)["scenes"][scene_index]["buttons"][button_index] = button_data
        self.save()

    def add_scene(self, name: str = None, key: str = None) -> int:
        """Fügt eine neue leere Szene am Ende hinzu. Gibt den neuen Index zurück."""
        scenes = self.dev(key)["scenes"]
        new_index = len(scenes)
        if name is None:
            name = f"Szene {new_index + 1}"
        scenes.append(self._empty_scene(new_index, name, self.profile(key)))
        self.save()
        return new_index

    def visible_scenes(self, key: str = None) -> list:
        """Indizes der Seiten, die nicht ausgeblendet sind (alle, falls jede ausgeblendet wäre)."""
        scenes = self.dev(key).get("scenes", [])
        shown = [i for i, s in enumerate(scenes) if not s.get("hidden")]
        return shown or list(range(len(scenes)))

    def set_scene_hidden(self, idx: int, hidden: bool, key: str = None):
        """Seite aus- oder einblenden. Ausgeblendete Seiten bleiben erhalten und bearbeitbar; Blättern,
        Tray-Menü und „Automatisch bei App“ überspringen sie, ein direkter Sprung (scene_goto) geht weiter."""
        scene = self.dev(key)["scenes"][idx]
        if hidden:
            scene["hidden"] = True
        else:
            scene.pop("hidden", None)
        self.save()

    def move_scene(self, from_idx: int, to_idx: int, key: str = None):
        """
        Verschiebt eine Szene von from_idx nach to_idx.
        Aktualisiert active_scene entsprechend.
        """
        d = self.dev(key)
        scenes = d["scenes"]
        n = len(scenes)
        if not (0 <= from_idx < n and 0 <= to_idx < n) or from_idx == to_idx:
            return
        scenes.insert(to_idx, scenes.pop(from_idx))
        for i, s in enumerate(scenes):
            s["id"] = f"scene_{i}"
        # active_scene Index nachführen
        active = d.get("active_scene", 0)
        if active == from_idx:
            d["active_scene"] = to_idx
        elif from_idx < to_idx and from_idx < active <= to_idx:
            d["active_scene"] = active - 1
        elif from_idx > to_idx and to_idx <= active < from_idx:
            d["active_scene"] = active + 1
        self.save()

    def delete_scene(self, index: int, key: str = None):
        """Löscht Szene an Position index. Mindestens eine Szene bleibt erhalten."""
        d = self.dev(key)
        scenes = d["scenes"]
        if len(scenes) <= 1:
            return
        scenes.pop(index)
        # IDs neu durchnummerieren
        for i, scene in enumerate(scenes):
            scene["id"] = f"scene_{i}"
        # active_scene ggf. korrigieren
        if d.get("active_scene", 0) >= len(scenes):
            d["active_scene"] = len(scenes) - 1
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

    def apply_page_to_scene(self, scene_index: int, page_id: str, key: str = None):
        """Übernimmt eine Bibliotheks-Seite als Szene."""
        page = self.load_page(page_id)
        if page:
            scene = copy.deepcopy(page)
            scene["id"] = f"scene_{scene_index}"
            scene["source_page"] = page_id
            self._fit_scene(scene, self.profile(key))
            self.dev(key)["scenes"][scene_index] = scene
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
        p = devices.get(devices.DEFAULT_ID)
        key = self._placeholder(p.id)
        return {
            "version": "1.0",
            "device_mode": devices.MODE_AUTO,
            "edit_device": key,
            "devices": {key: {
                "profile": p.id, "name": "", "scenes": self._default_scenes(p),
                "active_scene": 0, "brightness": 80,
            }},
            "dante": {"host": "", "api_key": ""},
        }

    def _default_nav_buttons(self) -> list:
        return [
            {"id": "prev", "label": "Zurück", "action": {"type": "scene_prev"}},
            {"id": "home", "label": "Home",    "action": {"type": "scene_home"}},
            {"id": "next", "label": "Weiter",  "action": {"type": "scene_next"}},
        ]

    def _empty_scene(self, index: int, name: str, p: devices.DeviceProfile = None) -> dict:
        p = p or self.profile()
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
        self._apply_scroll_knob(scene, p)
        self._fit_strip(scene, p)
        return scene


# Globale Instanz
cfg = ConfigManager()
