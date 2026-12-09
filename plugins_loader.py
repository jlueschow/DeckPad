"""
Private Erweiterungen (Plugins) für DeckPad.

Plugins sind einzelne .py-Dateien in
  ~/Library/Application Support/DeckPad/plugins/   (installierte App)
  <Projekt>/plugins/                              (Entwicklung, in .gitignore)
Sie gehören nicht ins öffentliche Repository und werden über das Daten-Backup gesichert.

Ein Plugin definiert
  PLUGIN = {"id": "...", "name": "...", "description": "..."}
  def start(api): ...      # optional, wird nur aufgerufen, wenn das Plugin eingeschaltet ist
  def stop(): ...          # optional
Eingeschaltet wird ein Plugin in den Einstellungen (Seite „Plugins“); Standard ist aus.

api bietet:
  api.register_limits_source(fn, refresh=None)
                                   fn() -> {"five_hour": (Prozent, resets_at, Stand), "seven_day": ...,
                                            "problem": "kurzer Hinweis" (optional)}
                                   refresh() -> None: sofort neu abfragen (Tipp auf die Anzeige)
  api.log(text)
"""

import importlib.util
import os
import sys

from log_sink import log

_loaded: dict = {}     # id -> Modul
_started: set = set()


class PluginAPI:
    def register_limits_source(self, fn, refresh=None):
        import livedata
        livedata.register_limits_source(fn, refresh)

    def unregister_limits_source(self, fn):
        import livedata
        livedata.unregister_limits_source(fn)

    @staticmethod
    def log(text: str):
        log(f"plugin ▶ {text}")


api = PluginAPI()


def plugin_dirs() -> list:
    dirs = [os.path.expanduser("~/Library/Application Support/DeckPad/plugins")]
    if not getattr(sys, "frozen", False):
        dirs.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins"))
    return dirs


def _settings() -> dict:
    from config.config_manager import cfg
    return cfg.get().setdefault("plugins", {})


def is_enabled(pid: str) -> bool:
    return bool(_settings().get(pid, {}).get("enabled", False))


def discover() -> dict:
    """Lädt alle Plugin-Dateien (ohne sie zu starten). Erste Fundstelle gewinnt."""
    for d in plugin_dirs():
        if not os.path.isdir(d):
            continue
        for fname in sorted(os.listdir(d)):
            if not fname.endswith(".py") or fname.startswith("_"):
                continue
            path = os.path.join(d, fname)
            try:
                spec = importlib.util.spec_from_file_location(f"deckpad_plugin_{fname[:-3]}", path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                meta = getattr(mod, "PLUGIN", None)
                if not isinstance(meta, dict) or not meta.get("id"):
                    continue
                if meta["id"] not in _loaded:
                    mod.__plugin_path__ = path
                    _loaded[meta["id"]] = mod
            except Exception as e:
                log(f"plugin ✗ {fname}: {type(e).__name__}: {e}")
    return _loaded


def start_enabled():
    discover()
    for pid in _loaded:
        if is_enabled(pid):
            start(pid)


def start(pid: str):
    mod = _loaded.get(pid)
    if not mod or pid in _started:
        return
    try:
        if hasattr(mod, "start"):
            mod.start(api)
        _started.add(pid)
        log(f"plugin ▶ {pid} gestartet")
    except Exception as e:
        log(f"plugin ✗ {pid} Start: {type(e).__name__}: {e}")


def stop(pid: str):
    mod = _loaded.get(pid)
    if not mod or pid not in _started:
        return
    try:
        if hasattr(mod, "stop"):
            mod.stop()
    except Exception as e:
        log(f"plugin ✗ {pid} Stopp: {type(e).__name__}: {e}")
    _started.discard(pid)
    log(f"plugin ▶ {pid} gestoppt")


def set_enabled(pid: str, on: bool):
    from config.config_manager import cfg
    _settings().setdefault(pid, {})["enabled"] = on
    cfg.save()
    start(pid) if on else stop(pid)


def plugins() -> list:
    """[(id, Name, Beschreibung, Pfad, eingeschaltet)]"""
    discover()
    return [(pid, m.PLUGIN.get("name", pid), m.PLUGIN.get("description", ""),
             getattr(m, "__plugin_path__", ""), is_enabled(pid)) for pid, m in _loaded.items()]
