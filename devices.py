"""
Geräteprofile — beschreibt, welche AJAZZ-Modelle DeckPad kennt und wie sie aufgebaut sind.

Ein Profil enthält alles, was Treiber, Konfiguration und UI über ein Modell wissen müssen:
USB-IDs, Anzahl LCD-Tasten/Regler, Bildgröße und Drehung der Tasten-Bilder, Navigationstasten.

Neues Modell hinzufügen: Profil unten eintragen und einen Treiber mit gleicher Schnittstelle
(connect/disconnect/read_event/set_button_image/finalize_display/set_brightness) bereitstellen.
"""

from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class DeviceProfile:
    id:         str     # interner Schlüssel (config.json, Moduswahl)
    name:       str     # Anzeigename
    vendor_id:  int
    product_id: int
    key_rows:   int     # LCD-Tasten: Zeilen
    key_cols:   int     # LCD-Tasten: Spalten
    knobs:      int     # Anzahl Drehregler
    has_nav:    bool    # Hat das Gerät eigene Navigationstasten (◀ Home ▶)?
    icon_size:  int     # Kantenlänge der Tasten-Bilder in Pixel
    icon_rotation: int  # PIL-rotate()-Winkel, mit dem Bilder zum Display passen
    driver:     str     # Modulname des Treibers
    scroll_knob: int = 0  # Regler, der standardmäßig durch die Seiten scrollt (0 = keiner)
    strip_zones: int = 0  # Touch-Leiste: Anzahl Tipp-Zonen (0 = keine Leiste)

    @property
    def key_count(self) -> int:
        return self.key_rows * self.key_cols

    def make_driver(self):
        """Erzeugt eine Treiber-Instanz (Import erst hier, damit hid nur bei Bedarf geladen wird)."""
        if self.driver == "akp03e":
            from akp03e import AKP03E
            return AKP03E()
        if self.driver == "akp05":
            from akp05 import AKP05
            return AKP05()
        raise ValueError(f"Unbekannter Treiber: {self.driver}")


AKP03E = DeviceProfile(
    id="akp03e", name="AJAZZ AKP03E",
    vendor_id=0x0300, product_id=0x3002,
    key_rows=2, key_cols=3, knobs=3, has_nav=True,
    icon_size=76, icon_rotation=-90, driver="akp03e",
)

AKP05 = DeviceProfile(
    id="akp05", name="AJAZZ AKP05",
    vendor_id=0x0300, product_id=0x3004,
    key_rows=2, key_cols=5, knobs=4, has_nav=False,
    icon_size=112, icon_rotation=180, driver="akp05", scroll_knob=4, strip_zones=4,
)

PROFILES: dict[str, DeviceProfile] = {p.id: p for p in (AKP03E, AKP05)}
DEFAULT_ID = AKP03E.id

# Moduswahl in der Konfiguration: "auto" oder eine Profil-ID
MODE_AUTO = "auto"


# ── Aktives Profil (Prozess-weit) ──────────────────────────────────────────────
# UI und Konfiguration lesen hier, welches Layout gerade gilt.

_active: DeviceProfile = AKP03E


def active() -> DeviceProfile:
    return _active


def set_active(profile_id: str) -> DeviceProfile:
    global _active
    _active = PROFILES.get(profile_id, AKP03E)
    return _active


def get(profile_id: str) -> DeviceProfile:
    return PROFILES.get(profile_id, AKP03E)


# ── Erkennung ──────────────────────────────────────────────────────────────────

def detect(candidates: Optional[list[DeviceProfile]] = None,
           enumerate_fn: Optional[Callable] = None) -> Optional[DeviceProfile]:
    """
    Gibt das erste angeschlossene Modell aus `candidates` zurück (Reihenfolge = Priorität),
    sonst None. `enumerate_fn` ist für Tests austauschbar (Standard: hid.enumerate).
    """
    if enumerate_fn is None:
        import hid
        enumerate_fn = hid.enumerate
    for p in (candidates if candidates is not None else list(PROFILES.values())):
        try:
            if enumerate_fn(p.vendor_id, p.product_id):
                return p
        except Exception:
            continue
    return None
