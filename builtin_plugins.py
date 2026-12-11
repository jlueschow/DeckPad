"""
Eingebaute Plugins: Teil der App und des Quellcodes, in den Einstellungen (Seite „Plugins“)
abschaltbar. Anders als die privaten Plugins aus plugins_loader.py bringen sie eigene Aktionen,
einen eigenen Editor und Seitenvorlagen mit.

Ein eingebautes Plugin ist ein Modul mit
  PLUGIN = {"id", "name", "description", "entry" (Eintrag in den Typ-Listen der Editoren),
            "default" (an/aus ohne Einstellung), "types" (Aktions- und Bildtypen),
            "pages" (IDs der Seitenvorlagen)}
  owns(kind, data) -> bool       gehört Taste/Regler/Zone diesem Plugin?
Der Editor wird über editor(pid, kind, data, parent) gebaut.
"""

import obsbot_plugin

PLUGINS = {obsbot_plugin.PLUGIN["id"]: obsbot_plugin}
_TYPE_OWNER = {t: pid for pid, mod in PLUGINS.items() for t in mod.PLUGIN["types"]}


def _settings() -> dict:
    from config.config_manager import cfg
    return cfg.get().setdefault("plugins", {})


def enabled(pid: str) -> bool:
    mod = PLUGINS.get(pid)
    if mod is None:
        return False
    return bool(_settings().get(pid, {}).get("enabled", mod.PLUGIN.get("default", True)))


def set_enabled(pid: str, on: bool):
    from config.config_manager import cfg
    _settings().setdefault(pid, {})["enabled"] = on
    cfg.save()


def active(type_name) -> bool:
    """False, wenn der Aktions- oder Bildtyp zu einem ausgeschalteten Plugin gehört."""
    pid = _TYPE_OWNER.get(type_name)
    return pid is None or enabled(pid)


def owner(kind: str, data: dict):
    """ID des eingeschalteten Plugins, dem das Element gehört, sonst None."""
    for pid, mod in PLUGINS.items():
        if enabled(pid) and mod.owns(kind, data or {}):
            return pid
    return None


def entries() -> list:
    """[(Schlüssel, Name)] für die Typ-Listen der allgemeinen Editoren."""
    return [(f"plugin:{pid}", mod.PLUGIN["entry"]) for pid, mod in PLUGINS.items() if enabled(pid)]


def hidden_pages() -> set:
    """Seitenvorlagen ausgeschalteter Plugins."""
    return {p for pid, mod in PLUGINS.items() if not enabled(pid) for p in mod.PLUGIN.get("pages", ())}


def editor(pid: str, kind: str, data: dict, parent=None):
    if pid == "obsbot":
        from app.obsbot_editor import ObsbotEditorDialog
        return ObsbotEditorDialog(kind, data, parent)
    raise KeyError(pid)


def settings(pid: str, parent=None):
    """Einstellungs-Widget des Plugins für die Seite „Plugins“, oder None."""
    if pid == "obsbot":
        from app.obsbot_settings import ObsbotSettings
        return ObsbotSettings(parent)
    return None


def listing() -> list:
    """[(id, Name, Beschreibung, eingeschaltet)]"""
    return [(pid, m.PLUGIN["name"], m.PLUGIN["description"], enabled(pid)) for pid, m in PLUGINS.items()]
