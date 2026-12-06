"""
Geheimnisse (z. B. Home-Assistant-Token) im macOS-Schlüsselbund statt in config.json.

Unter macOS über das Werkzeug `security` (Dienst "DeckPad"). Auf anderen Systemen oder wenn
der Schlüsselbund nicht erreichbar ist, landet der Wert in der Konfiguration unter "secrets".
"""

import subprocess
import sys

_SERVICE = "DeckPad"
_cache: dict = {}


def _fallback() -> dict:
    from config.config_manager import cfg
    return cfg.get().setdefault("secrets", {})


def get_secret(name: str) -> str:
    if name in _cache:
        return _cache[name]
    value = ""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["security", "find-generic-password", "-s", _SERVICE,
                                  "-a", name, "-w"], capture_output=True, text=True, timeout=5)
            if out.returncode == 0:
                value = out.stdout.rstrip("\n")
        except Exception:
            pass
    if not value:
        value = _fallback().get(name, "")
    _cache[name] = value
    return value


def set_secret(name: str, value: str):
    from config.config_manager import cfg
    _cache[name] = value
    if sys.platform == "darwin":
        try:
            if value:
                # -U: vorhandenen Eintrag aktualisieren. Wert über Argument (nicht in der Shell).
                out = subprocess.run(["security", "add-generic-password", "-U", "-s", _SERVICE,
                                      "-a", name, "-w", value], capture_output=True, timeout=5)
            else:
                out = subprocess.run(["security", "delete-generic-password", "-s", _SERVICE,
                                      "-a", name], capture_output=True, timeout=5)
            if out.returncode == 0 or not value:
                _fallback().pop(name, None)
                cfg.save()
                return
        except Exception:
            pass
    _fallback()[name] = value
    cfg.save()
