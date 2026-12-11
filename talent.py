"""
OBSBOT Talent 2: Steuerung per OSC (UDP) und Anzeige auf Tasten und Touch-Leiste.

Konfiguration in config["talent"]: {"hosts": ["192.168.42.129", ...], "port": 7000}
Das erste antwortende Gerät wird benutzt. 192.168.42.129 ist die feste Adresse des Talent über USB.

Aktion einer Taste:  {"type": "talent", "cmd": "camera"|"prepare"|"ftb"|"preset"|"store"|
                      "autofocus"|"home"|"speed"|"record", "name": "Tail 1", "n": 1}
Regler:              {"type": "talent", "axis": "pan"|"tilt"|"zoom"}
Tastenbild:          icon {"type": "talent", "view": ..., "name": ..., "n": ...}
Touch-Zone:          live "talent_pgm" | "talent_sel" | "talent_speed" | "talent_rec"

Kein Qt, kein AppKit: Senden ist nicht blockierend, Antworten liest ein Daemon-Thread.
"""

import io
import json
import socket
import struct
import threading
import time

from log_sink import log

USB_HOST = "192.168.42.129"
DEFAULT_PORT = 7000
SPEEDS = (("Langsam", 0.12), ("Mittel", 0.3), ("Schnell", 0.6))
MOVES = {"pan": ("/ptz/moveRight", "/ptz/moveLeft", "/ptz/moveStop"),
         "tilt": ("/ptz/moveUp", "/ptz/moveDown", "/ptz/moveStop"),
         "zoom": ("/ptz/zoomIn", "/ptz/zoomOut", "/ptz/zoomStop")}
MOVE_HOLD = 0.25        # so lange läuft eine Bewegung nach dem letzten Rastschritt
ONLINE_FOR = 4.0        # ohne Antwort in dieser Zeit gilt der Talent als weg
SAVED_FOR = 2.5         # so lange zeigt eine Positionstaste das Ergebnis des Speicherns


# ── OSC ───────────────────────────────────────────────────────────────────────

def _pad(text: str) -> bytes:
    raw = text.encode("utf-8") + b"\0"
    return raw + b"\0" * (-len(raw) % 4)


def encode(address: str, *args) -> bytes:
    tags, body = ",", b""
    for a in args:
        if isinstance(a, int):
            tags += "i"
            body += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            body += struct.pack(">f", a)
        else:
            tags += "s"
            body += _pad(str(a))
    return _pad(address) + _pad(tags) + body


def decode_status(data: bytes):
    """(Bereich, JSON-Inhalt) einer "/status/<Bereich>"-Antwort, sonst None."""
    text = data.decode("utf-8", "replace")
    if not text.startswith("/status/") or "{" not in text:
        return None
    area = text[len("/status/"):text.index("\0")]
    try:
        payload = json.JSONDecoder().raw_decode(text[text.index("{"):])[0]
    except ValueError:
        return None
    return area, payload


# ── Verbindung und Zustand ────────────────────────────────────────────────────

def _whole(name: str) -> str:
    """Geschütztes Leerzeichen: die Leiste setzt sonst die "1" aus "Tail 1" klein wie eine Einheit."""
    return name.replace(" ", "\u00a0") or "–"


class Talent:
    def __init__(self, hosts=None, port=DEFAULT_PORT, sock=None):
        self.hosts = list(hosts or [USB_HOST])
        self.port = port
        self._sock = sock
        self._reader = None
        self._last_poll = 0.0
        self._seen = 0.0
        self._timers: dict = {}
        self.host = None
        self.program = ""
        self.scene_ids: dict = {}    # Szenenname -> Kennung (für die Vorschaubilder)
        self.devices: list = []      # [{"id": ..., "layerName": ...}]
        self.recording = False
        self.rec_time = "00:00"
        self.selected = ""           # Name der Kamera, die Regler und Positionen steuern
        self.prepare = False         # True: Kamerataste wählt nur, ohne umzuschalten
        self.speed = 1
        self.stored = None           # (Platz, Kamera, gelungen, Zeitpunkt) des letzten Speicherns

    # Netz
    def _socket(self):
        if self._sock is None:
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._sock.bind(("", 0))
            self._sock.settimeout(1.0)
            self._reader = threading.Thread(target=self._read, daemon=True, name="Talent")
            self._reader.start()
        return self._sock

    def _read(self):
        while True:
            try:
                data, addr = self._sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                time.sleep(1.0)
                continue
            self.feed(data, addr[0])

    @staticmethod
    def _local_ip(host: str) -> str:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect((host, 9))     # sendet nichts, ermittelt nur die eigene Adresse
            return probe.getsockname()[0]
        finally:
            probe.close()

    def _sendto(self, host: str, address: str, *args):
        try:
            self._socket().sendto(encode(address, *args), (host, self.port))
        except OSError:
            pass                          # Weg gerade nicht vorhanden (Kabel gezogen)

    @property
    def online(self) -> bool:
        return self.host is not None and time.monotonic() - self._seen < ONLINE_FOR

    def send(self, address: str, *args) -> bool:
        if not self.online:
            log(f"talent ✗ nicht erreichbar, verworfen: {address}")
            self.poll(force=True)
            return False
        self._sendto(self.host, address, *args)
        return True

    def poll(self, force: bool = False):
        """Status anfragen (höchstens alle 0,8 s). Ohne Verbindung alle bekannten Adressen probieren."""
        now = time.monotonic()
        if not force and now - self._last_poll < 0.8:
            return
        self._last_poll = now
        sock = self._socket()
        port = sock.getsockname()[1]
        for host in ([self.host] if self.online else self.hosts):
            try:
                me = self._local_ip(host)
            except OSError:
                continue
            for area in ("scene", "ptzDeviceList", "recording"):
                self._sendto(host, "/status/get", area, me, port)

    def feed(self, data: bytes, sender: str):
        """Eine empfangene Antwort einarbeiten."""
        parsed = decode_status(data)
        if not parsed or sender not in self.hosts:
            return
        if self.online and sender != self.host:
            return
        area, payload = parsed
        self.host, self._seen = sender, time.monotonic()
        if area == "scene":
            self.program = next((s.get("name", "") for s in payload.get("sceneList", [])
                                 if s.get("isPGM")), "")
            self.scene_ids = {s.get("name", ""): s.get("uuid", "") for s in payload.get("sceneList", [])}
        elif area == "ptzDeviceList":
            self.devices = payload.get("deviceList", [])
        elif area == "recording":
            status = payload.get("recordStatus", {})
            self.recording = bool(status.get("recording"))
            self.rec_time = status.get("timeRecording", "00:00")

    # Bedienung
    def device_id(self, name: str):
        """PTZ-ID der Kamera: Ebenenname ist z. B. "NDI - TAIL 2_7270B4 (Tail 1)"."""
        for dev in self.devices:
            layer = dev.get("layerName", "")
            if layer == name or layer.endswith(f"({name})") or layer.endswith(f"- {name}"):
                return dev.get("id")
        return None

    def _select(self) -> bool:
        """Gewählte Kamera am Talent aktiv machen. False, wenn keine bekannt ist."""
        ident = self.device_id(self.selected or self.program)
        if not ident:
            log(f"talent ✗ keine PTZ-Kamera für {self.selected or self.program!r}")
            return False
        self.selected = self.selected or self.program
        return self.send("/ptz/selectControl", ident)

    def run(self, action: dict):
        cmd = action.get("cmd")
        log(f"talent ▶ {cmd} {action.get('name') or action.get('n') or ''}")
        if cmd == "camera":
            self.selected = action.get("name", "")
            if not self.prepare and self.send("/scene/switchByName", self.selected):
                self.program = self.selected
            self._select()
        elif cmd == "prepare":
            self.prepare = not self.prepare
            if not self.prepare and self.program:
                self.selected = self.program     # zurück zur Kamera auf Sendung
        elif cmd == "live":
            import talentpreview
            talentpreview.set_enabled(not talentpreview.enabled())
        elif cmd == "ftb":
            self.send("/scene/ftbToggle")
        elif cmd == "store":
            n = int(action.get("n", 1))
            ok = self._select() and self.send("/ptz/storePreset", n)
            self.stored = (n, self.selected or self.program, ok, time.monotonic())
        elif cmd in ("preset", "autofocus", "home"):
            if self._select():
                if cmd == "preset":
                    self.send("/ptz/goToPreset", int(action.get("n", 1)))
                else:
                    self.send("/ptz/autoFocus" if cmd == "autofocus" else "/ptz/home")
        elif cmd == "speed":
            self.speed = (self.speed + 1) % len(SPEEDS)
        elif cmd == "record":
            if self.send("/record/stop" if self.recording else "/record/start"):
                self.recording = not self.recording
        self.poll(force=True)

    def turn(self, axis: str, direction: int):
        """Ein Rastschritt am Regler: Bewegung starten bzw. verlängern, danach selbst stoppen."""
        plus, minus, stop = MOVES[axis]
        old = self._timers.pop(axis, None)
        if old:
            old.cancel()
        elif not self._select():
            return
        if not self.send(plus if direction > 0 else minus, float(SPEEDS[self.speed][1])):
            return

        def _stop():
            self._timers.pop(axis, None)
            if self.host:
                self._sendto(self.host, stop)

        timer = threading.Timer(MOVE_HOLD, _stop)
        timer.daemon = True
        self._timers[axis] = timer
        timer.start()

    # Anzeige: gleiche Bildsprache wie die Seite „Systemmonitor“
    # (Titel, großer Wert, Unterzeile, farbiger Balken; Zustände aus icons.make_status_icon)
    def key_state(self, icon: dict, label: str = ""):
        """(Titel, Wert, Unterzeile, Zustand) einer Taste; dient auch als Änderungs-Signatur."""
        view, name, n = icon.get("view", ""), icon.get("name", ""), icon.get("n")
        title, value = {"camera": ("Kamera", label), "prepare": ("Nur steuern", "AUS"),
                        "ftb": ("Programm", label), "live": (label, "AUS"), "preset": (f"Position {n}", label),
                        "record": (label, "AUS")}.get(view, ("", label))
        if view == "live":
            import talentpreview
            if not talentpreview.enabled():
                return title, "AUS", "drücken: an", "off"
            problem = talentpreview.get().problem
            return title, "AN", problem or ("offline" if not self.online else "1 Bild/s"), \
                "bad" if problem else "on"
        if view == "preset" and self.stored and self.stored[0] == n \
                and time.monotonic() - self.stored[3] < SAVED_FOR:
            if self.stored[2]:
                return title, "Gemerkt", f"für {self.stored[1]}", "on"
            return title, "Fehler", "nicht gespeichert", "bad"
        if not self.online:
            return title, value, "offline", "unknown"
        if view == "camera":
            if self.program == name:
                return title, value, "AUF SENDUNG", "bad"
            if (self.selected or self.program) == name:
                return title, value, "du steuerst", "warn" if self.prepare else "on"
            return title, value, "nur wählen" if self.prepare else "bereit", "off"
        if view == "prepare":
            if self.prepare:
                return title, "AN", "ohne Umschalten", "warn"
            return title, "AUS", "Tasten schalten um", "off"
        if view == "record":
            if self.recording:
                return title, self.rec_time, "halten = Stopp", "bad"
            return title, "AUS", "halten = Start", "off"
        if view == "preset":
            return title, value, "halten = merken", "ok"
        return title, value, "ab-/aufblenden", "off"

    def strip(self, kind: str):
        """Zone der Touch-Leiste im Monitor-Stil: (Titel, Wert, Füllgrad, Zusatz, Verlauf, Farbe)."""
        red, blue, orange, white, grey = ((255, 69, 58), (10, 132, 255), (255, 159, 10),
                                          (200, 200, 208), (110, 110, 118))
        title = {"talent_pgm": "Auf Sendung", "talent_sel": "Du steuerst",
                 "talent_speed": "Tempo", "talent_rec": "Aufnahme"}.get(kind, "")
        if kind == "talent_speed":
            return title, SPEEDS[self.speed][0], (self.speed + 1) / len(SPEEDS), "", (), white
        if not self.online:
            return title, "offline", 1.0, "", (), grey
        if kind == "talent_pgm":
            return title, _whole(self.program), 1.0, "", (), red
        if kind == "talent_sel":
            return (title, _whole(self.selected or self.program), 1.0,
                    "nur steuern" if self.prepare else "", (), orange if self.prepare else blue)
        return (title, self.rec_time if self.recording else "aus", 1.0, "", (),
                red if self.recording else grey)


_instance = None


def get() -> Talent:
    global _instance
    if _instance is None:
        from config.config_manager import cfg
        conf = cfg.get().get("talent") or {}
        _instance = Talent(conf.get("hosts"), int(conf.get("port", DEFAULT_PORT)))
    return _instance


# ── Tastenbilder ──────────────────────────────────────────────────────────────

def preview_for(icon: dict):
    """(Vorschaubild oder None, Zähler) einer Kamerataste; (None, 0) wenn das Live-Bild aus ist."""
    if icon.get("view") != "camera":
        return None, 0
    import talentpreview
    if not talentpreview.enabled():
        return None, 0
    preview = talentpreview.get()
    ident = get().scene_ids.get(icon.get("name", ""), "")
    preview.watch(ident)
    return preview.image(ident), preview.revision(ident)


def render_live(picture, value: str, state: str, size: int, rotation: int, for_device: bool) -> bytes:
    """Kamerabild in voller Breite (16:9), darunter Name und farbiger Balken wie bei den anderen Tasten."""
    from PIL import Image, ImageDraw
    from icons import _STATE_COLORS, _fit
    bar, bg = _STATE_COLORS.get(state, _STATE_COLORS["unknown"])
    k = size / 112
    img = Image.new("RGB", (size, size), bg)
    height = round(size * picture.height / picture.width)
    img.paste(picture.resize((size, height), Image.LANCZOS), (0, 0))
    draw = ImageDraw.Draw(img)
    name, font = _fit(draw, value, round(25 * k), size - round(8 * k), bold=True)
    draw.text((size // 2, (height + size - round(9 * k)) // 2), name, font=font,
              fill=(255, 255, 255), anchor="mm")
    draw.rectangle([0, size - round(9 * k), size, size], fill=bar)
    if state in ("bad", "on", "warn"):
        draw.rectangle([0, 0, size - 1, height - 1], outline=bar, width=max(2, round(4 * k)))
    if for_device:
        img = img.rotate(rotation, expand=False)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def render(icon: dict, label: str, size: int, rotation: int, for_device: bool = True) -> bytes:
    from icons import make_status_icon
    title, value, sub, state = get().key_state(icon, label)
    picture, _ = preview_for(icon)
    if picture is not None and state != "unknown":
        return render_live(picture, value, state, size, rotation, for_device)
    return make_status_icon(title, value, sub, state, for_device=for_device, size=size,
                            rotation=rotation)
