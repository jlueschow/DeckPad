"""
AJAZZ AKP05 — USB-HID-Treiber
VID=0x0300, PID=0x3004, usage_page=0xFFA0
10 LCD-Tasten (2×5, 112×112 px), 4 Drehregler mit Druckfunktion, Touch-Leiste (nicht unterstützt).

Protokoll (gleiche Familie wie AKP03E, andere Codes), Quellen:
  github.com/zeccola/ajazz-akp05, github.com/ambiso/opendeck-akp05, Crate "mirajazz".
  Ausgabe: 1025-Byte-Reports  [00] "CRT" 00 00 <Befehl> <Nutzdaten>
  Eingabe: "ACK" 00 00 "OK" 00 00 <Code> <Zustand>   (Code bei Byte 9, Zustand bei Byte 10)
  Das Gerät trennt nach ~15 s ohne Keep-Alive (Befehl "CONNECT"), siehe keep_alive().
"""

import time
from typing import Optional

import hid

from akp03e import Event, EventType, INPUT_SIZE, OUTPUT_SIZE, _CRT

VENDOR_ID  = 0x0300
PRODUCT_ID = 0x3004
USAGE_PAGE = 0xFFA0

KEEPALIVE_INTERVAL = 10.0   # Sekunden

# Tasten 1–10 liefern ihren Index direkt als Code (1–5 obere Reihe, 6–10 untere Reihe).
_KEY_CODES = set(range(1, 11))

# Drehregler 1–4 (von links nach rechts)
_KNOB_PRESS = {0x37: 1, 0x35: 2, 0x33: 3, 0x36: 4}
_KNOB_TURN  = {
    0xA0: (1, -1), 0xA1: (1, +1),
    0x50: (2, -1), 0x51: (2, +1),
    0x90: (3, -1), 0x91: (3, +1),
    0x70: (4, -1), 0x71: (4, +1),
}

# Touch-Leiste: ein Tipp liefert genau eine Meldung mit dem Zonen-Code (1–4 von links nach rechts).
# Am Gerät geprüft (05.12.2026); Wischen wird von dieser Firmware nicht gemeldet.
_STRIP_TAP = {0x40: 1, 0x41: 2, 0x42: 3, 0x43: 4}
STRIP_SIZE = (800, 112)
_STRIP_IMAGE_KEY = 1

# Logische Taste (1–10) → Ziel-Schlüssel der Bild-Befehle (BAT/CLE).
# Die Bild-Nummerierung unterscheidet sich von der Tasten-Nummerierung:
# obere Reihe = 11–15, untere Reihe = 6–10.
_IMAGE_KEY = {1: 11, 2: 12, 3: 13, 4: 14, 5: 15, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10}


def _cmd(*payload) -> bytes:
    data = _CRT + bytes(payload)
    return data + bytes(OUTPUT_SIZE + 1 - len(data))


def _parse(data: bytes) -> Optional[Event]:
    """Wandelt einen Eingabe-Report in ein Event (oder None bei unbekanntem Code)."""
    if len(data) < 11 or data[0:3] != b"ACK":
        return None
    code  = data[9]
    press = data[10] == 0x01

    if code in _KEY_CODES:
        return Event(EventType.BUTTON_DOWN if press else EventType.BUTTON_UP, code)
    if code in _STRIP_TAP:
        return Event(EventType.STRIP_TAP, _STRIP_TAP[code])
    if code in _KNOB_TURN:
        knob, direction = _KNOB_TURN[code]
        return Event(EventType.KNOB_TURN, knob, direction)
    if code in _KNOB_PRESS:
        knob = _KNOB_PRESS[code]
        return Event(EventType.KNOB_DOWN if press else EventType.KNOB_UP, knob)
    return None


class AKP05:
    """Gleiche öffentliche Schnittstelle wie AKP03E (siehe devices.DeviceProfile.make_driver)."""

    def __init__(self):
        self._dev = None
        self._brightness = 50
        self._last_keepalive = 0.0

    # ── Verbindung ─────────────────────────────────────────────────────────────

    def connect(self, path: Optional[bytes] = None):
        """Öffnet das Gerät unter `path` (aus devices.detect_all) oder sonst das erste gefundene."""
        if path is None:
            for d in hid.enumerate(VENDOR_ID, PRODUCT_ID):
                if d["usage_page"] == USAGE_PAGE:
                    path = d["path"]
                    break
        if not path:
            raise RuntimeError("AKP05 nicht gefunden")
        self._dev = hid.device()
        self._dev.open_path(path)
        self._dev.set_nonblocking(1)
        self._write(_cmd(0x44, 0x49, 0x53))                              # DIS
        time.sleep(0.05)
        self._write(_cmd(0x4c, 0x49, 0x47, 0x00, 0x00, 0x00))            # LIG 0
        time.sleep(0.05)
        self._write(_cmd(0x4c, 0x49, 0x47, 0x00, 0x00, self._brightness))
        time.sleep(0.05)
        self.clear_all()
        self.finalize_display()
        time.sleep(0.15)
        self._last_keepalive = time.monotonic()

    def disconnect(self):
        if self._dev:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def _write(self, data: bytes):
        self._dev.write(list(data))

    # ── Ereignisse ─────────────────────────────────────────────────────────────

    def read_event(self) -> Optional[Event]:
        """Nicht blockierend: nächstes Event oder None."""
        data = self._dev.read(INPUT_SIZE)
        return _parse(bytes(data)) if data else None

    def keep_alive_if_due(self):
        """Alle 10 s DIS + LIG + CONNECT senden, sonst trennt das Gerät nach ~15 s."""
        now = time.monotonic()
        if now - self._last_keepalive < KEEPALIVE_INTERVAL:
            return
        self._last_keepalive = now
        self._write(_cmd(0x44, 0x49, 0x53))
        self._write(_cmd(0x4c, 0x49, 0x47, 0x00, 0x00, self._brightness))
        self._write(_cmd(0x43, 0x4f, 0x4e, 0x4e, 0x45, 0x43, 0x54))      # CONNECT

    # ── Befehle ────────────────────────────────────────────────────────────────

    def set_brightness(self, percent: int):
        self._brightness = max(0, min(100, percent))
        self._write(_cmd(0x4c, 0x49, 0x47, 0x00, 0x00, self._brightness))

    def clear_button(self, index: int):
        self._write(_cmd(0x43, 0x4c, 0x45, 0x00, 0x00, 0x00, _IMAGE_KEY[index]))

    def clear_all(self):
        self._write(_cmd(0x43, 0x4c, 0x45, 0x00, 0x00, 0x00, 0xff))

    def set_button_image(self, index: int, jpeg_bytes: bytes):
        """JPEG (112×112, bereits gedreht) auf Taste 1–10 laden; danach finalize_display()."""
        self.set_button_image_raw(_IMAGE_KEY[index], jpeg_bytes)

    def set_button_image_raw(self, wire_key: int, jpeg_bytes: bytes):
        size = len(jpeg_bytes)
        self._write(_cmd(0x42, 0x41, 0x54, 0x00, 0x00,
                         (size >> 8) & 0xFF, size & 0xFF, wire_key))
        offset = 0
        while offset < size:
            chunk = jpeg_bytes[offset:offset + OUTPUT_SIZE]
            self._write(bytes([0x00]) + chunk + bytes(OUTPUT_SIZE - len(chunk)))
            offset += OUTPUT_SIZE

    def set_strip_image(self, jpeg_bytes: bytes):
        """JPEG (800×112, bereits gedreht) auf die Touch-Leiste laden; danach finalize_display()."""
        self.set_button_image_raw(_STRIP_IMAGE_KEY, jpeg_bytes)

    def finalize_display(self):
        self._write(_cmd(0x53, 0x54, 0x50))                              # STP
