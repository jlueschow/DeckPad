"""
OBSBOT Talent 2: Steuerung und Anzeige auf Tasten und Touch-Leiste.

Zustand (Szenen, Kameras, Aufnahme) kommt per OSC (UDP 7000). Befehle gehen über die HTTP-Schnittstelle
des Talent (Port 8083, /V1.0/…, die auch das offizielle Stream-Deck-Plugin nutzt): Sie antwortet mit
Erfolg oder Fehler, und ein Fehler erscheint kurz auf der Taste. Ist sie nicht erreichbar, gehen die
Befehle wie früher per OSC (ohne Rückmeldung). Befehle laufen der Reihe nach in einem eigenen Thread.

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
import queue
import socket
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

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
FAILED_FOR = 3.0        # so lange zeigt eine Taste „Fehler“
HTTP_PORT = 8083
HTTP_TIMEOUT = 2.0
OK_STATUS = (0, 200)     # Erfolg: die Ton-Befehle melden 200, die übrigen 0
HTTP_RETRY = 60.0       # nach einem Verbindungsfehler so lange OSC benutzen
STATE_EVERY = 1.0       # so oft wird der Gerätezustand (z. B. VFA) per HTTP gelesen
CLIENT_ID = int(time.time() * 1000)
STATE_PATH = "/mwapi/statemachine"
VOLUME_PATH = "/V1.0/volume/getConfig"
DB_MIN, DB_MAX = -40.0, 10.0        # Bereich des Talent
DB_STEP = 1.0                       # dB je Rastschritt am Regler
EFFECTS = (("", "Wie eingestellt"), ("cut", "Schnitt"), ("fade", "Überblendung"),
           ("dip", "Abblenden und Aufblenden"), ("wipe", "Wischblende"))
DURATION_MIN, DURATION_MAX, DURATION_STEP = 50, 2000, 50      # ms, wie im Stream-Deck-Plugin
STREAM_MODES = (("toggle", "Starten/Stoppen"), ("start", "Starten"), ("stop", "Stoppen"),
                ("stopall", "Alle Streams stoppen"))
VFA_MODES = (("toggle", "Umschalten"), ("on", "Einschalten"), ("off", "Ausschalten"))

# Bewegungen über HTTP (gleiche Schlüssel wie MOVES)
HTTP_MOVES = {"pan": ("/V1.0/ptz/moveRight", "/V1.0/ptz/moveLeft", "/V1.0/ptz/moveStop"),
              "tilt": ("/V1.0/ptz/moveUp", "/V1.0/ptz/moveDown", "/V1.0/ptz/moveStop"),
              "zoom": ("/V1.0/ptz/zoomIn", "/V1.0/ptz/zoomOut", "/V1.0/ptz/zoomStop")}


class Unreachable(Exception):
    """HTTP-Schnittstelle nicht erreichbar (kein Fehler des Befehls)."""


def http_post(host: str, path: str, params: dict) -> dict:
    """Befehl an die HTTP-Schnittstelle. Antwort als dict; Unreachable, wenn keine Verbindung."""
    url = f"http://{host}:{HTTP_PORT}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, data=b"", method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:          # z. B. 403: Befehl abgelehnt
        try:
            return json.loads(e.read() or b"{}") or {"status": e.code}
        except ValueError:
            return {"status": e.code}
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unreachable(str(e)) from e


def http_get(host: str, path: str) -> dict:
    """Lese-Abfrage an die HTTP-Schnittstelle (die Zustandsabfrage verlangt POST mit Client-Kennung).
    Leeres dict bei jedem Fehler, der Zustand bleibt dann unbekannt."""
    body = json.dumps({"client": CLIENT_ID}).encode() if path.startswith("/mwapi/") else None
    req = urllib.request.Request(f"http://{host}:{HTTP_PORT}{path}", data=body,
                                 method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read() or b"{}")
        return data if isinstance(data, dict) else {}
    except (urllib.error.URLError, OSError, ValueError):
        return {}


def find_flag(payload, word: str):
    """True/False für den ersten Schalter, dessen Name `word` enthält (beliebig tief verschachtelt).

    Ein Wert kann bool, 0/1 oder ein dict mit "enable"/"enabled"/"isOn"/"on"/"state" sein.
    Gibt None zurück, wenn der Talent nichts Passendes meldet (Zustand dann unbekannt)."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            if word in str(key).lower():
                if isinstance(value, dict):
                    for inner in ("enable", "enabled", "isOn", "on", "state", "status"):
                        if isinstance(value.get(inner), (bool, int)):
                            return bool(value[inner])
                elif isinstance(value, (bool, int)):
                    return bool(value)
            found = find_flag(value, word)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = find_flag(item, word)
            if found is not None:
                return found
    return None


def parse_channels(answer: dict) -> dict:
    """{Kennung: {"name", "volume", "muted", "meter"}} aus der Antwort von /V1.0/volume/getConfig.

    Jeder Eintrag von audioList trägt seine Werte direkt oder unter "audioInfo". Fehlende Felder
    bleiben leer: der Name ist dann "Kanal <Kennung>", der Pegel None."""
    channels = {}
    for entry in answer.get("audioList") or []:
        info = entry.get("audioInfo") if isinstance(entry.get("audioInfo"), dict) else entry
        ident = info.get("type", entry.get("type"))
        if ident is None:
            continue
        name = next((str(v) for v in (info.get("name"), entry.get("name"), info.get("title"))
                     if v), f"Kanal {ident}")
        muted = info.get("muted", info.get("mute", info.get("isMute")))
        raw = int(muted) if isinstance(muted, (bool, int)) else 0     # 0 an, 1 stumm, 2 folgt dem Bild
        meter = info.get("meter", entry.get("meter"))
        if isinstance(meter, (list, tuple)):
            meter = max((m for m in meter if isinstance(m, (int, float))), default=None)
        channels[ident] = {"name": name, "volume": float(info.get("volume", 0) or 0),
                           "muted": raw == 1, "follows_video": raw == 2,
                           "meter": meter if isinstance(meter, (int, float)) else None}
    return channels


def parse_items(answer: dict, list_key: str) -> dict:
    """{Kennung: Name} aus einer Liste des Talent (Stream-Server, Grafiken). Fehlende Felder werden übergangen."""
    items = {}
    for entry in answer.get(list_key) or []:
        if not isinstance(entry, dict):
            continue
        ident = entry.get("uuid", entry.get("id"))
        name = entry.get("name") or entry.get("title")
        if ident not in (None, "") and name:
            items[str(ident)] = str(name)
    return items


def clamp_duration(ms) -> int:
    """Dauer auf den Bereich und das Raster des Talent bringen."""
    ms = max(DURATION_MIN, min(DURATION_MAX, int(ms)))
    return DURATION_MIN + round((ms - DURATION_MIN) / DURATION_STEP) * DURATION_STEP


def meter_fraction(meter):
    """Pegel als Anteil 0..1. Werte bis 0 gelten als dBFS (−60 bis 0), Werte von 0 bis 1 als linear."""
    if meter is None:
        return 0.0
    if meter <= 0:
        return min(1.0, max(0.0, (meter + 60.0) / 60.0))
    return min(1.0, meter) if meter <= 1 else min(1.0, meter / 100.0)


def reason_of(answer: dict) -> str:
    """Kurzer Grund für die Taste aus einer Fehlerantwort."""
    status = answer.get("status")
    if status == 403:
        return "abgelehnt"
    if status == 10:
        return "nicht unterstützt"
    return f"Status {status}"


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
    def __init__(self, hosts=None, port=DEFAULT_PORT, sock=None, http=None, worker=True, get=None):
        self.hosts = list(hosts or [USB_HOST])
        self._http = http or http_post
        self._get = get or http_get
        self._state_at = 0.0
        self.servers: dict = {}      # Stream-Server: Kennung -> Name
        self.gfx: dict = {}          # Grafiken: Kennung -> Name
        self.frozen = None           # True/False, None solange unbekannt
        self.streaming = None        # True, wenn mindestens ein Stream sendet
        self.snapped = None          # (gelungen, Zeitpunkt) des letzten Screenshots
        self._refreshes = 0
        self._before: dict = {}      # Kanal -> Zustand vor „stumm“ (0 an, 2 folgt dem Bild)
        self.channels: dict = {}     # Tonkanäle des Talent (siehe parse_channels)
        self.vfa = None              # True/False, None solange der Talent den Zustand nicht meldet
        self._http_off_until = 0.0
        self._jobs = queue.Queue()
        self.failed = None           # (Schlüssel, Grund, Zeitpunkt) des letzten gescheiterten Befehls
        if worker:
            threading.Thread(target=self._work, daemon=True, name="TalentHTTP").start()
        self.port = port
        self._sock = sock
        self._reader = None
        self._last_poll = 0.0
        self._seen = 0.0
        self._timers: dict = {}
        self.host = None
        self.program = ""
        self.preview = ""            # Szene in der Vorschau (gleich der Sendung, wenn keine gewählt ist)
        self.preview_only = False    # True: Kamera-Tasten legen nur in die Vorschau, statt zu schneiden
        self.preview_mode = False    # True: DeckPad hat den Schnellschalter für die Vorschau ausgeschaltet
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
        if self.online and now - self._state_at >= STATE_EVERY and now >= self._http_off_until:
            self._state_at = now
            self._jobs.put({"call": self._refresh_state})

    def _refresh_state(self):
        """Gerätezustand lesen, der nicht per OSC kommt (läuft im Befehls-Thread)."""
        if self.host:
            state = self._get(self.host, STATE_PATH)
            found = find_flag(state, "vfa")
            frozen = find_flag(state, "freez")
            if frozen is not None:
                self.frozen = frozen
            if "streamingStatus" in state:
                self.streaming = bool(state["streamingStatus"])
            self._refreshes += 1
            if self._refreshes % 5 == 1:         # Listen ändern sich selten
                self.servers = parse_items(self._get(self.host, "/V1.0/stream/getStreamServersList"), "serverList") \
                    or self.servers
                self.gfx = parse_items(self._get(self.host, "/V1.0/gfx/getGFXList"), "gfxList") or self.gfx
            self.channels = parse_channels(self._get(self.host, VOLUME_PATH)) or self.channels
            if found is not None:        # meldet der Talent nichts, bleibt der letzte bekannte Stand
                self.vfa = found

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
            self.preview = next((s.get("name", "") for s in payload.get("sceneList", [])
                                 if s.get("isPreview")), "")
            self.scene_ids = {s.get("name", ""): s.get("uuid", "") for s in payload.get("sceneList", [])}
        elif area == "ptzDeviceList":
            self.devices = payload.get("deviceList", [])
        elif area == "recording":
            status = payload.get("recordStatus", {})
            self.recording = bool(status.get("recording"))
            self.rec_time = status.get("timeRecording", "00:00")

    # Befehle
    def _work(self):
        while True:
            self.execute(self._jobs.get())

    def execute(self, job):
        """Einen Befehl ausführen: HTTP, bei Verbindungsfehler OSC. Ruft job["done"](ok) auf."""
        if "call" in job:
            job["call"]()
            return True
        key, path, params, osc, done = job["key"], job["path"], job["params"], job["osc"], job["done"]
        ok, reason = True, ""
        host = self.host
        use_http = bool(path) and time.monotonic() >= self._http_off_until
        if host is None:
            ok, reason = False, "offline"
        elif use_http:
            try:
                answer = self._http(host, path, params)
                ok = answer.get("status") in OK_STATUS
                reason = "" if ok else reason_of(answer)
            except Unreachable as e:
                self._http_off_until = time.monotonic() + HTTP_RETRY
                log(f"talent ✗ HTTP nicht erreichbar ({e}), Befehle {HTTP_RETRY:.0f} s per OSC")
                use_http = False
        if host is not None and not use_http:
            if osc:
                self._sendto(host, *osc)
            else:
                ok, reason = False, "nur über HTTP"
        if not ok:
            log(f"talent ✗ {job['path'] or osc[0]} {params or ''}: {reason}")
            if key:
                self.failed = (key, reason, time.monotonic())
        if done:
            done(ok)
        return ok

    def _do(self, key, path, params=None, osc=None, done=None) -> bool:
        """Befehl einreihen. False (und Fehler auf der Taste), wenn der Talent offline ist."""
        if not self.online:
            self.poll(force=True)
            log(f"talent ✗ nicht erreichbar, verworfen: {path or osc}")
            if key:
                self.failed = (key, "offline", time.monotonic())
            return False
        self._jobs.put({"key": key, "path": path, "params": params or {}, "osc": osc, "done": done})
        return True

    def failure(self, key):
        """Grund, wenn der letzte Befehl dieses Schlüssels gerade gescheitert ist."""
        if self.failed and self.failed[0] == key and time.monotonic() - self.failed[2] < FAILED_FOR:
            return self.failed[1]
        return ""

    def switch_to(self, name: str, key=None, done=None) -> bool:
        """Szene auf Sendung schalten (per Kennung, sonst per Name über OSC)."""
        uuid = self.scene_ids.get(name, "")
        if self.preview_mode:                    # sonst würde die Szene nur in die Vorschau gehen
            self._quick_switch(True)

        def _done(ok):
            if ok:
                self.program = name
            if done:
                done(ok)
        return self._do(key, "/V1.0/scene/switchByUUID" if uuid else None, {"uuid": uuid},
                        ("/scene/switchByName", name), _done)

    # Bedienung
    def device_id(self, name: str):
        """PTZ-ID der Kamera: Ebenenname ist z. B. "NDI - TAIL 2_7270B4 (Tail 1)"."""
        for dev in self.devices:
            layer = dev.get("layerName", "")
            if layer == name or layer.endswith(f"({name})") or layer.endswith(f"- {name}"):
                return dev.get("id")
        return None

    def _select(self, key=None) -> bool:
        """Gewählte Kamera am Talent aktiv machen. False, wenn keine bekannt ist."""
        ident = self.device_id(self.selected or self.program)
        if not ident:
            log(f"talent ✗ keine PTZ-Kamera für {self.selected or self.program!r}")
            return False
        self.selected = self.selected or self.program
        return self._do(key, "/V1.0/ptz/selectedControl", {"id": ident}, ("/ptz/selectControl", ident))

    def run(self, action: dict):
        cmd = action.get("cmd")
        log(f"talent ▶ {cmd} {action.get('name') or action.get('n') or ''}")
        if cmd == "camera":
            self.selected = action.get("name", "")
            key = ("camera", self.selected)
            if not self.prepare:
                if self.preview_only:
                    self.to_preview(self.selected, key)
                else:
                    self.switch_to(self.selected, key)
            self._select(key)
        elif cmd == "prepare":
            self.prepare = not self.prepare
            if not self.prepare and self.program:
                self.selected = self.program     # zurück zur Kamera auf Sendung
        elif cmd == "live":
            import talentpreview
            talentpreview.set_enabled(not talentpreview.enabled())
        elif cmd == "vfa":
            mode = action.get("mode", "toggle")
            if mode == "toggle" and self.vfa is None:        # Zustand unbekannt: das Gerät schaltet selbst um
                self._do(("vfa",), "/V1.0/vfa/switch", None, ("/vfa/switch",), self._vfa_done(None))
            else:
                want = (not self.vfa) if mode == "toggle" else mode == "on"
                self._do(("vfa",), "/V1.0/vfa/enable", {"enable": "true" if want else "false"},
                         ("/vfa/enable", int(want)), self._vfa_done(want))
        elif cmd == "preview_mode":
            self.preview_only = not self.preview_only
        elif cmd == "freeze":
            mode = action.get("mode", "toggle")
            path, osc_addr = {"toggle": ("/V1.0/scene/toggleFreeze", "/scene/freezeToggle"),
                              "on": ("/V1.0/scene/freeze", "/scene/freeze"),
                              "off": ("/V1.0/scene/unfreeze", "/scene/unfreeze")}.get(mode, (None, None))
            if path:
                def _frozen(ok, mode=mode):
                    if ok:
                        self.frozen = (not self.frozen) if mode == "toggle" else mode == "on"
                self._do(("freeze",), path, None, (osc_addr,), _frozen)
        elif cmd == "snapshot":
            self.snapped = (None, time.monotonic())
            self._do(("snapshot",), "/V1.0/record/screenshot", None, ("/record/screenshot",),
                     lambda ok: setattr(self, "snapped", (ok, time.monotonic())))
        elif cmd == "stream":
            mode, ident = action.get("mode", "toggle"), str(action.get("item", ""))
            if mode == "stopall":
                self._do(("stream",), "/V1.0/stream/stopAll", None, None)
            elif not ident:
                self.failed = (("stream",), "kein Server", time.monotonic())
            else:
                params = {"id": ident} if mode == "toggle" else {"id": ident, "start": "true" if mode == "start" else "false"}
                self._do(("stream",), "/V1.0/stream/actionById", params, None)
        elif cmd == "gfx":
            mode, ident = action.get("mode", "toggle"), str(action.get("item", ""))
            name = self.gfx.get(ident) or action.get("name", "")
            if not ident and not name:
                self.failed = (("gfx",), "keine Grafik", time.monotonic())
            else:
                params = {"uuid": ident} if mode == "toggle" else {"uuid": ident, "on": "true" if mode == "on" else "false"}
                osc_cmd = {"toggle": "switchByName", "on": "showByName", "off": "dismissByName"}.get(mode, "switchByName")
                self._do(("gfx",), "/V1.0/gfx/actionByUUID" if ident else None, params, (f"/gfx/{osc_cmd}", name))
        elif cmd == "preview":
            self.to_preview(action.get("name", ""), ("preview", action.get("name", "")))
        elif cmd == "take":
            self.take(action.get("effect", ""), int(action.get("duration") or 0), ("take",))
        elif cmd == "mute":
            self.toggle_mute(action.get("channel"))
        elif cmd == "ftb":
            self._do(("ftb",), "/V1.0/scene/toggleFTB", None, ("/scene/ftbToggle",))
        elif cmd == "store":
            n = int(action.get("n", 1))
            cam = self.selected or self.program
            self.stored = (n, cam, None, time.monotonic())      # None: Antwort steht noch aus

            def _stored(ok):
                self.stored = (n, cam, ok, time.monotonic())
            if not (self._select(("preset", n)) and
                    self._do(("preset", n), "/V1.0/ptz/storePreset", {"position": n},
                             ("/ptz/storePreset", n), _stored)):
                self.stored = (n, cam, False, time.monotonic())
        elif cmd in ("preset", "autofocus", "home"):
            key = ("preset", int(action.get("n", 1))) if cmd == "preset" else (cmd,)
            if self._select(key):
                if cmd == "preset":
                    n = int(action.get("n", 1))
                    self._do(key, "/V1.0/ptz/goToPreset", {"position": n}, ("/ptz/goToPreset", n))
                elif cmd == "autofocus":
                    self._do(key, "/V1.0/ptz/autoFocus", None, ("/ptz/autoFocus",))
                else:
                    self._do(key, "/V1.0/ptz/moveHome", None, ("/ptz/home",))
            elif self.online:
                self.failed = (key, "keine Kamera", time.monotonic())
        elif cmd == "speed":
            self.speed = (self.speed + 1) % len(SPEEDS)
        elif cmd == "record":
            stop = self.recording

            def _rec(ok):
                if ok:
                    self.recording = not stop
            self._do(("record",), "/V1.0/record/stop" if stop else "/V1.0/record/start", None,
                     ("/record/stop" if stop else "/record/start",), _rec)
        self.poll(force=True)

    def channel(self, ident):
        """Kanal mit dieser Kennung (Zahl oder Text) oder None."""
        try:
            return self.channels.get(int(ident))
        except (TypeError, ValueError):
            return None

    def adjust_volume(self, ident, ticks: int):
        """Kanal um ticks Rastschritte lauter (+) oder leiser (-) stellen."""
        ch = self.channel(ident)
        if ch is None:
            self.failed = (("volume", ident), "kein Kanal", time.monotonic())
            return
        db = int(round(min(DB_MAX, max(DB_MIN, ch["volume"] + ticks * DB_STEP))))   # der Talent will ganze dB
        ch["volume"] = db                       # sofort zeigen; die nächste Abfrage bestätigt
        self._do(("volume", ident), "/V1.0/volume/setVolume", {"type": int(ident), "volume": db},
                 ("/audioMixer/setAudioVolume", int(ident), db))

    def toggle_mute(self, ident):
        ch = self.channel(ident)
        if ch is None:
            self.failed = (("volume", ident), "kein Kanal", time.monotonic())
            return
        mute = not ch["muted"]
        if mute:                       # Zustand merken (die Kanalliste wird ständig neu gelesen)
            self._before[int(ident)] = 2 if ch.get("follows_video") else 0
        state = 1 if mute else self._before.get(int(ident), 0)

        def _done(ok):
            if ok:
                ch["muted"], ch["follows_video"] = mute, state == 2
        self._do(("volume", ident), "/V1.0/volume/setState", {"type": int(ident), "state": state},
                 ("/audioMixer/setAudioState", int(ident), state), _done)

    def _quick_switch(self, on: bool):
        """Schnellschalter: an = Szenenwahl schaltet sofort, aus = Szenenwahl geht in die Vorschau."""
        self.preview_mode = not on
        self._do(None, "/V1.0/scene/setQuickSwitch", {"state": "on" if on else "off"},
                 ("/scene/setQuickSwitch", "on" if on else "off"))

    def to_preview(self, name: str, key=None):
        """Szene in die Vorschau legen, ohne die Sendung zu ändern."""
        uuid = self.scene_ids.get(name, "")
        if not uuid:
            self.failed = (key, "unbekanntes Signal", time.monotonic())
            return
        self._quick_switch(False)
        self._do(key, "/V1.0/scene/switchByUUID", {"uuid": uuid}, ("/scene/switchByName", name))

    def take(self, effect: str = "", duration: int = 0, key=None):
        """Vorschau auf Sendung nehmen, optional mit Effekt und Dauer (ms), danach wieder direkt schalten."""
        if effect:
            self._do(None, "/V1.0/scene/setTransitionAnimation", {"name": effect},
                     ("/scene/setTransitionAnimation", effect))
        if duration:
            ms = clamp_duration(duration)
            self._do(None, "/V1.0/scene/setTransitionDuration", {"duration": ms},
                     ("/scene/setTransitionDuration", ms))
        target = self.preview

        def _done(ok):
            if ok and target:
                self.program = target
        self._do(key, "/V1.0/scene/previewToPGM", None, ("/scene/previewToPGM",), _done)
        if self.preview_mode:
            self._quick_switch(True)

    def _vfa_done(self, want):
        def _done(ok):
            if ok and want is not None:
                self.vfa = want
            elif ok:
                self.vfa = None if self.vfa is None else not self.vfa
        return _done

    def turn(self, axis: str, direction: int, channel=None):
        """Ein Rastschritt am Regler: Bewegung starten bzw. verlängern, danach selbst stoppen."""
        if axis == "volume":
            self.adjust_volume(channel, direction)
            return
        plus, minus, stop = MOVES[axis]
        hplus, hminus, hstop = HTTP_MOVES[axis]
        speed = float(SPEEDS[self.speed][1])
        old = self._timers.pop(axis, None)
        if old:
            old.cancel()
        elif not self._select(("move",)):
            return
        if not self._do(("move",), hplus if direction > 0 else hminus, {"speed": speed},
                        (plus if direction > 0 else minus, speed)):
            return

        def _stop():
            self._timers.pop(axis, None)
            self._jobs.put({"key": None, "path": hstop, "params": {}, "osc": (stop,), "done": None})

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
                        "record": (label, "AUS"), "vfa": ("Bild folgt Ton", label), "mute": ("Ton", label), "preview": ("Vorschau", label),
                        "take": ("Übernehmen", label), "freeze": ("Standbild", label),
                        "snapshot": ("Screenshot", label), "stream": ("Streaming", label),
                        "gfx": ("Grafik", label), "preview_mode": ("Vorschau-Modus", "AUS")}.get(view, ("", label))
        if view == "live":
            import talentpreview
            if not talentpreview.enabled():
                return title, "AUS", "drücken: an", "off"
            problem = talentpreview.get().problem
            return title, "AN", problem or ("offline" if not self.online else "1 Bild/s"), \
                "bad" if problem else "on"
        if view == "preset" and self.stored and self.stored[0] == n \
                and time.monotonic() - self.stored[3] < SAVED_FOR:
            if self.stored[2] is None:
                return title, "…", "speichert", "warn"
            if self.stored[2]:
                return title, "Gemerkt", f"für {self.stored[1]}", "on"
            return title, "Fehler", self.failure(("preset", n)) or "nicht gespeichert", "bad"
        fail = self.failure({"camera": ("camera", name), "preset": ("preset", n), "freeze": ("freeze",),
                             "preview": ("preview", name)}.get(view, (view,)))
        if fail:
            return title, "Fehler", fail, "bad"
        if not self.online:
            return title, value, "offline", "unknown"
        if view == "camera":
            if self.program == name:
                return title, value, "AUF SENDUNG", "bad"
            if self.preview == name and self.preview_only:
                return title, value, "IN DER VORSCHAU", "warn"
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
        if view == "freeze":
            if self.frozen is None:
                return title, value, "drücken: Standbild", "off"
            return title, "AN" if self.frozen else "AUS", "Bild eingefroren" if self.frozen else "drücken: einfrieren", \
                "warn" if self.frozen else "off"
        if view == "snapshot":
            if self.snapped and time.monotonic() - self.snapped[1] < SAVED_FOR:
                if self.snapped[0] is None:
                    return title, "…", "speichert", "warn"
                if self.snapped[0]:
                    return title, "Gespeichert", "Bild der Sendung", "on"
            return title, value, "Bild der Sendung", "off"
        if view == "stream":
            if self.streaming is None:
                return title, value, "halten = senden/stoppen", "off"
            return (title, "SENDET", "halten = stoppen", "bad") if self.streaming \
                else (title, "AUS", "halten = starten", "off")
        if view == "gfx":
            ident = str(icon.get("item", ""))
            return title, self.gfx.get(ident) or value or "–", "drücken: ein/aus", "off"
        if view == "preview_mode":
            if self.preview_only:
                return title, "AN", "Kameras: Vorschau", "warn"
            return title, "AUS", "Kameras: direkt", "off"
        if view == "preview":
            if not self.online:
                return title, value, "offline", "unknown"
            if self.preview == name and self.program != name:
                return title, value, "IN DER VORSCHAU", "warn"
            if self.program == name:
                return title, value, "AUF SENDUNG", "bad"
            return title, value, "drücken: Vorschau", "off"
        if view == "take":
            effect = dict(EFFECTS).get(icon.get("effect", ""), "")
            if self.preview and self.preview != self.program:
                return title, self.preview, f"{effect or 'Übergang'} {icon.get('duration') or ''}".strip(), "warn"
            return title, "–", "keine Vorschau", "off"
        if view == "mute":
            ch = self.channel(icon.get("channel"))
            if ch is None:
                return title, label, "kein Kanal", "off"
            return ch["name"], "STUMM" if ch["muted"] else "AN", f"{ch['volume']:+.0f} dB", \
                "bad" if ch["muted"] else "on"
        if view == "vfa":
            mode = icon.get("mode", "toggle")
            hint = {"toggle": "drücken: umschalten", "on": "drücken: ein", "off": "drücken: aus"}[mode]
            if self.vfa is None:
                return title, value, hint, "off"
            return title, "AN" if self.vfa else "AUS", hint, "on" if self.vfa else "off"
        if view == "preset":
            return title, value, "halten = merken", "ok"
        return title, value, "ab-/aufblenden" if view == "ftb" else "", "off"

    def strip(self, kind: str):
        """Zone der Touch-Leiste im Monitor-Stil: (Titel, Wert, Füllgrad, Zusatz, Verlauf, Farbe)."""
        red, blue, orange, white, grey = ((255, 69, 58), (10, 132, 255), (255, 159, 10),
                                          (200, 200, 208), (110, 110, 118))
        if kind.startswith("talent_volume:"):
            ident = kind.split(":", 1)[1]
            ch = self.channel(ident)
            fail = self.failure(("volume", ident))
            if not self.online:
                return "Ton", "offline", 1.0, "", (), grey
            if ch is None:
                return "Ton", "kein Kanal", 1.0, fail or "Kanal wählen", (), grey
            if fail:
                return ch["name"], "Fehler", 1.0, fail, (), red
            if ch["muted"]:
                return ch["name"], "stumm", 1.0, f"{ch['volume']:+.0f} dB", (), red
            level = meter_fraction(ch["meter"])
            return (ch["name"], f"{ch['volume']:+.0f} dB", level if ch["meter"] is not None else 1.0,
                    "", (), orange if level > 0.9 else blue)
        title = {"talent_pgm": "Auf Sendung", "talent_sel": "Du steuerst",
                 "talent_speed": "Tempo", "talent_rec": "Aufnahme"}.get(kind, "")
        if kind == "talent_speed":
            return title, SPEEDS[self.speed][0], (self.speed + 1) / len(SPEEDS), "", (), white
        if not self.online:
            return title, "offline", 1.0, "", (), grey
        if kind == "talent_pgm":
            return title, _whole(self.program), 1.0, "", (), red
        if kind == "talent_sel":
            fail = self.failure(("move",))
            if fail:
                return title, "Fehler", 1.0, fail, (), red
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
