"""
OBSBOT Tail 2: Bild- und Tracking-Einstellungen direkt an der Kamera.

Nutzt die (nicht dokumentierte) Schnittstelle der Kamera-Weboberfläche:
  POST /camera/sdk/login            {"username", "password": base64}
  GET  /camera/sdk/image            alle Bildwerte;  GET /camera/sdk/range  die Grenzen
  POST /camera/sdk/image_*          jeweils die ganze Gruppe zurückschreiben
  PUT  /camera/sdk/ai/...           Tracking
  ws://<ip>/ws/                     laufender Status (Tracking, Akku)

Konfiguration: config["tailcams"] = {"Tail 1": "<ip>", ...}; das Passwort liegt im Schlüsselbund
("tail_camera_password"). Alle Netzwerkzugriffe laufen in einem Hintergrund-Thread.
"""

import base64
import copy
import http.cookiejar
import json
import os
import queue
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid

from log_sink import log

SECRET = "tail_camera_password"
VIA_TALENT_RETRY = 30.0  # so oft wird der direkte Weg erneut probiert, solange der Talent vermittelt
IMAGE_CMDS = ("focus_manual", "exposure", "ev_zero", "balance", "balance_auto", "style", "hdr", "match")
TRACK = (("none", "AUS"), ("humanTrackingSingleMode", "Person"), ("humanTrackingGroupMode", "Gruppe"))
TEMPO = (("superLazy", "Super faul"), ("lazy", "Faul"), ("slow", "Langsam"), ("fast", "Schnell"),
         ("crazy", "Verrückt"))
BALANCE = ((0, "AUTO"), (1, "Tageslicht"), (2, "Neon"), (3, "Glühlampe"), (4, "Bewölkt"))
BALANCE_CUSTOM = 255
STYLE = ((0, "Standard"), (1, "Draußen"), (2, "Pastell"))
STYLE_MANUAL = 255
VALUES = (("luma", "Helligkeit"), ("contrast", "Kontrast"), ("saturation", "Sättigung"))
EV_STEPS = (-3, -2.7, -2.3, -2, -1.7, -1.3, -1, -0.7, -0.3, 0, 0.3, 0.7, 1, 1.3, 1.7, 2, 2.3, 2.7, 3)
POSTS = {"exposure": "image_exposure", "balance": "image_balance", "screen": "image_screen",
         "focus": "image_af"}
# Bildausschnitt der Tail 2 (OSC SetAutoZoom, Herstellerdatei): Wert, Name
FRAMES = ((0, "Kein"), (1, "Nahaufnahme"), (2, "Halbkörper"), (3, "Über den Knien"),
          (4, "Nine Head"), (5, "Ganzkörper"), (6, "Totale 1"), (7, "Totale 2"))
OSC_PORT = 57110
FLASH_FOR = 2.5
ACTIVE_FOR = 4.0        # nur Kameras abfragen, deren Seite gerade angezeigt wird


class LoginRejected(Exception):
    pass


class OffAir(Exception):
    """Über den Talent ist nur die Kamera auf Sendung erreichbar."""


def _dns_sd(args: list, seconds: float) -> str:
    """dns-sd läuft endlos: nach der Wartezeit abbrechen und die bisherige Ausgabe nehmen."""
    try:
        return subprocess.run(["dns-sd", *args], capture_output=True, timeout=seconds, text=True).stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        return out.decode("utf-8", "replace") if isinstance(out, bytes) else out


def parse_ndi_browse(output: str) -> dict:
    """{"Tail 1": "TAIL 2_7270B4 (Tail 1)"} aus der Ausgabe von dns-sd -B (NDI-Quellen)."""
    found = {}
    for line in output.splitlines():
        m = re.search(r"\sAdd\s.*?_ndi\._tcp\.\s+(.*\((Tail \d+)\))\s*$", line)
        if m:
            found[m.group(2)] = m.group(1)
    return found


def find_cameras() -> dict:
    """Sucht die Kameras über Bonjour (NDI-Quellname) und liefert {Name: IP}. Blockiert einige Sekunden."""
    found = {}
    for name, instance in parse_ndi_browse(_dns_sd(["-B", "_ndi._tcp", "local."], 4.0)).items():
        m = re.search(r"can be reached at (\S+?)\.?:\d+", _dns_sd(["-L", instance, "_ndi._tcp", "local."], 2.0))
        if not m:
            continue
        try:
            found[name] = socket.gethostbyname(m.group(1))
        except OSError as e:
            log(f"tailcam ✗ {name}: {m.group(1)} nicht auflösbar ({e})")
    log(f"tailcam Suche: {found or 'keine Kamera gefunden'}")
    return found


def read_ws_message(host: str, timeout: float = 3.0, port: int = 80, cookie: str = "") -> dict:
    """Verbindet sich mit ws://host/ws/, liest eine Statusmeldung und trennt wieder."""
    key = base64.b64encode(os.urandom(16)).decode()
    with socket.create_connection((host, port), timeout=timeout) as s:
        head = (f"GET /ws/ HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n")
        if cookie:
            head += f"Cookie: {cookie}\r\n"
        s.sendall((head + "\r\n").encode())
        stream = s.makefile("rb")
        if b" 101 " not in stream.readline():
            raise OSError("WebSocket abgelehnt")
        while stream.readline() not in (b"\r\n", b""):
            pass
        return json.loads(_read_text_frame(stream))


def _read_text_frame(stream) -> str:
    text = b""
    while True:
        first, second = stream.read(2)
        length = second & 0x7F
        if length == 126:
            length = struct.unpack(">H", stream.read(2))[0]
        elif length == 127:
            length = struct.unpack(">Q", stream.read(8))[0]
        if length > 1_000_000:
            raise OSError("Statusmeldung zu groß")
        data = stream.read(length)
        opcode = first & 0x0F
        if opcode in (0x0, 0x1):
            text += data
            if first & 0x80:
                return text.decode("utf-8")
        elif opcode == 0x8:
            raise OSError("WebSocket geschlossen")


class Camera:
    """Eine Kamera: Anmeldung, Zwischenspeicher der Werte, Zugriff über HTTP."""

    def __init__(self, name: str, host: str, password_fn):
        self.name, self.host = name, host
        self._password_fn = password_fn
        self._jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self._token = ""
        self._rejected = None          # abgelehntes Passwort: nicht erneut versuchen
        self.image: dict = {}
        self.range: dict = {}
        self.status: dict = {}
        self.problem = "verbinde …"
        self.via = ""                  # "" direkt, "talent" über den Talent (nur Tracking und Fokus)
        self.direct_tried = 0.0

    # HTTP
    def _http(self, method: str, path: str, body=None) -> dict:
        req = urllib.request.Request(
            f"http://{self.host}/camera/sdk/{path}", method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"})
        if self._token:
            req.add_header("Authorization", "bearer " + self._token)
        with self._opener.open(req, timeout=4) as resp:
            raw = resp.read()
        return json.loads(raw) if raw.strip() else {}

    def login(self):
        password = self._password_fn()
        if not password:
            raise LoginRejected("kein Passwort")
        if password == self._rejected:
            raise LoginRejected("Passwort falsch")
        self._token = ""
        try:
            self._http("POST", "login", {"username": "Admin",
                                         "password": base64.b64encode(password.encode()).decode()})
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):
                self._rejected = password
                raise LoginRejected("Passwort falsch") from None
            raise
        self._token = str(uuid.uuid4())      # wie die Weboberfläche: Kennung erzeugt der Client

    def request(self, method: str, path: str, body=None) -> dict:
        if not self._token:
            self.login()
        try:
            answer = self._http(method, path, body)
            if method != "GET":
                log(f"tailcam {self.name}: {method} {path} {body} → {answer}")
            return answer
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            self.login()
            return self._http(method, path, body)

    def refresh(self):
        self.image = self.request("GET", "image")
        if not self.range:
            self.range = self.request("GET", "range")
        cookie = "; ".join(f"{c.name}={c.value}" for c in self._jar)
        before = self.status.get("ai_mode")
        self.status = read_ws_message(self.host, cookie=cookie)
        if before != self.status.get("ai_mode"):
            log(f"tailcam {self.name}: Tracking laut Kamera {before} → {self.status.get('ai_mode')}")
        if self.problem or self.via:
            self.via = ""
            log(f"tailcam ✓ {self.name} verbunden, Tracking {self.status.get('ai_mode')}, "
                f"Akku {(self.status.get('device_status') or {}).get('battery_cap')} %, "
                f"Bildgruppen {sorted(self.image)}")
        self.problem = ""


def osc_send(host: str, address: str, *args) -> bool:
    """Ein OSC-Befehl direkt an die Kamera (UDP, Port 57110, ohne Antwort)."""
    import talent
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.sendto(talent.encode(address, *args), (host, OSC_PORT))
        return True
    except OSError as e:
        log(f"tailcam ✗ OSC an {host}: {e}")
        return False
    finally:
        sock.close()


def _next(options, current):
    keys = [k for k, _ in options]
    return keys[(keys.index(current) + 1) % len(keys)] if current in keys else keys[0]


def _name_of(options, current, other="Eigene"):
    return dict(options).get(current, other)


def _clamp(value, low, high):
    return max(low, min(high, value))


class TailCams:
    def __init__(self, hosts: dict, password_fn):
        self.cams = {n: Camera(n, h, password_fn) for n, h in hosts.items() if h}
        self.current = next(iter(self.cams), "")   # Kamera der Seite "Kamera einrichten"
        self.frames: dict = {}               # zuletzt gesendeter Bildausschnitt je Kamera
        self.value_index = 0                 # Regler 3: Helligkeit / Kontrast / Sättigung
        self.flash = None                    # (Kamera, gelungen, Zeitpunkt) nach "Angleichen"
        self.asked: dict = {}                # Kamera -> Zeitpunkt des letzten "Verfolgen ein"
        self._jobs: queue.Queue = queue.Queue()
        self._dirty: set = set()             # (Kamera, Gruppe) mit noch nicht gesendeten Werten
        self._lock = threading.Lock()
        self._active: dict = {}              # Name -> letzter Zugriff durch die Anzeige
        self._worker = None

    # Hintergrund
    def _start(self):
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, daemon=True, name="TailCams")
            self._worker.start()

    def _run(self):
        last = 0.0
        while True:
            try:
                name, job = self._jobs.get(timeout=0.2)
                self._guard(self.cams[name], job)
            except queue.Empty:
                pass
            if time.monotonic() - last > 1.5 and self._jobs.empty():
                last = time.monotonic()
                for name, seen in list(self._active.items()):
                    if last - seen < ACTIVE_FOR:
                        self._guard(self.cams[name], self._poll)

    def _guard(self, cam: Camera, job):
        try:
            job(cam)
        except OffAir:
            log(f"tailcam ✗ {cam.name}: über den Talent nur auf Sendung, verworfen")
        except LoginRejected as e:
            if cam.problem != str(e):
                log(f"tailcam ✗ {cam.name}: {e}")
            cam.problem = str(e)
        except Exception as e:
            cam.problem = "offline"
            log(f"tailcam ✗ {cam.name}: {e}")

    def _poll(self, cam: Camera):
        if any(name == cam.name for name, _ in self._dirty):
            return
        # Ist der direkte Weg schon für eine Kamera gescheitert, gilt das für alle: nicht erneut warten
        last_fail = max((c.direct_tried for c in self.cams.values() if c.via == "talent"), default=0.0)
        if last_fail and time.monotonic() - last_fail < VIA_TALENT_RETRY:
            self._refresh_via_talent(cam)
            return
        cam.direct_tried = time.monotonic()
        try:
            cam.refresh()
        except (OSError, ValueError):
            self._refresh_via_talent(cam)        # Kamera direkt nicht erreichbar: über den Talent

    @staticmethod
    def _on_air(name: str) -> bool:
        import talent
        return talent.get().online and talent.get().program == name

    @staticmethod
    def _talent_select(cam: Camera):
        """Der Talent gibt Tracking-Befehle nur an die Kamera auf Sendung weiter (getestet 11.12.2026)."""
        import talentpreview
        if not TailCams._on_air(cam.name):
            raise OffAir()
        return talentpreview.api

    def _refresh_via_talent(self, cam: Camera):
        cam.image = {}
        if not self._on_air(cam.name):
            cam.status, cam.via, cam.problem = {}, "talent", ""
            return
        api = self._talent_select(cam)
        info = api("/mwapi/ptz/get-obsbot-status").get("obsbot") or {}
        cam.status = {"ai_mode": info.get("trackMode") if info.get("AIHumanTracking") else "none",
                      "tracking_settings": {"speed": info.get("trackSpeed")},
                      "only_me": bool(info.get("onlyMe", info.get("only_me")))}
        cam.image = {}
        if cam.via != "talent" or cam.problem:
            log(f"tailcam ✓ {cam.name} über den Talent (direkt nicht erreichbar)")
        cam.via, cam.problem = "talent", ""
        cam.direct_tried = cam.direct_tried or time.monotonic()

    def _talent_job(self, cam: Camera, steps):
        def job(c):
            api = self._talent_select(c)
            for path, body in steps:
                answer = api(path, body)
                log(f"tailcam {c.name} über Talent: {path} {body} → Status {answer.get('status')}")
        self._submit(cam.name, job)

    def _submit(self, name: str, job):
        self._start()
        self._jobs.put((name, job))

    def _post_group(self, cam: Camera, group: str):
        """Gruppe senden; mehrere Rastschritte hintereinander ergeben nur eine Übertragung."""
        mark = (cam.name, group)
        with self._lock:
            if mark in self._dirty:
                return
            self._dirty.add(mark)

        def job(c):
            with self._lock:
                self._dirty.discard(mark)
                body = copy.deepcopy(c.image.get(group))
            c.request("POST", POSTS[group], body)

        self._submit(cam.name, job)

    def _call(self, cam: Camera, method: str, path: str, body):
        self._submit(cam.name, lambda c: c.request(method, path, body))

    # Bedienung
    def resolve(self, name: str) -> str:
        """Leerer Name = die Kamera, die auf der Seite "Kamera einrichten" gerade gewählt ist."""
        return name or self.current

    def run(self, action: dict):
        name, cmd = self.resolve(action.get("cam", "")), action.get("cmd", "")
        if cmd == "next_cam":
            names = list(self.cams)
            if names:
                self.current = names[(names.index(self.current) + 1) % len(names)] \
                    if self.current in names else names[0]
                log(f"tailcam ▶ Seite zeigt jetzt {self.current}")
                self._active = {self.current: time.monotonic()}   # nur noch die neue Kamera abfragen
                if any(c.via == "talent" for c in self.cams.values()):
                    # Ohne Dante-Netz erreicht der Talent nur die Kamera auf Sendung: mitschalten
                    import talent
                    shown = self.current
                    talent.get().switch_to(shown, ("camera", shown), lambda ok: log(
                        f"tailcam {'▶' if ok else '✗'} {shown} "
                        f"{'auf Sendung geschaltet' if ok else 'nicht umgeschaltet'} (ohne Dante-Netz)"))
                    new = self.cams[self.current]
                    if new.via != "talent" or new.problem:
                        new.via, new.problem, new.status, new.image = "talent", "", {}, {}

                    def fresh(c):
                        time.sleep(0.8)            # dem Talent Zeit zum Umschalten geben
                        self._refresh_via_talent(c)
                    self._submit(self.current, fresh)
            return
        cam = self.cams.get(name)
        if cmd == "value_next":
            self.value_index = (self.value_index + 1) % len(VALUES)
            return
        ready = cam and not cam.problem and (cam.image or cam.via == "talent")
        if ready and cam.via == "talent" and not self._on_air(name):
            log(f"tailcam ✗ {name}: über den Talent nur auf Sendung, verworfen: {cmd}")
            return
        if not ready or (cam.via == "talent" and cmd in IMAGE_CMDS + ("frame",)):
            log(f"tailcam ✗ {name}: {'nur im Dante-Netz' if ready else 'noch nicht bereit'}, "
                f"verworfen: {cmd}")
            if cmd == "match":
                self.flash = (name, False, time.monotonic())
            return
        log(f"tailcam ▶ {name}: {cmd}{' (über Talent)' if cam.via else ''}")
        if cam.via == "talent":
            self._run_via_talent(cam, cmd)
            return
        img, st = cam.image, cam.status
        if cmd == "track":
            mode = _next(TRACK, st.get("ai_mode", "none"))
            st["ai_mode"] = mode
            if mode == "none":
                self.asked.pop(name, None)
            else:
                self.asked[name] = time.monotonic()
            self._call(cam, "PUT", "ai/workmode", {"mode": mode})
        elif cmd == "tempo":
            settings = dict(st.get("tracking_settings") or {})
            settings["speed"] = _next(TEMPO, settings.get("speed"))
            st["tracking_settings"] = settings
            self._call(cam, "PUT", "ai/trackspeed", settings)
        elif cmd == "onlyme":
            st["only_me"] = not st.get("only_me")
            self._call(cam, "PUT", "ai/human/onlyme", {"enable": st["only_me"]})
        elif cmd in ("focus_auto", "focus_manual"):
            img["focus"]["focus_mode"] = "afc" if cmd == "focus_auto" else "mf"
            self._post_group(cam, "focus")
        elif cmd == "exposure":
            img["exposure"]["auto"] = not img["exposure"].get("auto")
            self._post_group(cam, "exposure")
        elif cmd == "ev_zero":
            img["exposure"]["compensate"] = 0
            self._post_group(cam, "exposure")
        elif cmd == "balance":
            img["balance"]["mode"] = _next(BALANCE, img["balance"].get("mode"))
            self._post_group(cam, "balance")
        elif cmd == "balance_auto":
            img["balance"]["mode"] = 0
            self._post_group(cam, "balance")
        elif cmd == "style":
            img["screen"]["mode"] = _next(STYLE, img["screen"].get("mode"))
            self._post_group(cam, "screen")
        elif cmd == "hdr":
            enable = not img.get("hdr", {}).get("enable")
            img.setdefault("hdr", {})["enable"] = enable
            self._call(cam, "POST", "image_hdr", {"enable": enable})
        elif cmd == "match":
            self._match(cam)
        elif cmd == "frame":
            n = int(action.get("n", 0))
            if n < 0:                                    # weiterschalten
                order = [k for k, _ in FRAMES]
                last = self.frames.get(name)
                n = order[(order.index(last) + 1) % len(order)] if last in order else order[1]
            if osc_send(cam.host, "/OBSBOT/Camera/Tail2/SetAutoZoom", n):
                self.frames[name] = n
                self.asked[name] = time.monotonic()

    def _run_via_talent(self, cam: Camera, cmd: str):
        st = cam.status
        if cmd == "track":
            mode = _next(TRACK, st.get("ai_mode", "none"))
            st["ai_mode"] = mode
            if mode == "none":
                self.asked.pop(cam.name, None)
                steps = [("/mwapi/ptz/ai-human-tracking", {"working": False})]
            else:
                self.asked[cam.name] = time.monotonic()
                steps = [("/mwapi/ptz/obsbot-track-mode", {"trackMode": mode}),
                         ("/mwapi/ptz/ai-human-tracking", {"working": True})]
        elif cmd == "tempo":
            speed = _next(TEMPO, (st.get("tracking_settings") or {}).get("speed"))
            st["tracking_settings"] = {"speed": speed}
            steps = [("/mwapi/ptz/obsbot-track-speed", {"trackSpeed": speed})]
        elif cmd == "onlyme":
            st["only_me"] = not st.get("only_me")
            steps = [("/mwapi/ptz/obsbot-only-me", {"enable": st["only_me"]})]
        elif cmd == "focus_auto":
            steps = [("/mwapi/ptz/auto-focus", None)]
        else:
            return
        self._talent_job(cam, steps)

    def _match(self, source: Camera):
        """Belichtung, Weißabgleich, Bildwerte und HDR auf die anderen Kameras übertragen."""
        values = copy.deepcopy({k: source.image.get(k) for k in ("exposure", "balance", "screen", "hdr")})
        others = [c for c in self.cams.values() if c is not source]
        self.flash = None

        def job(_):
            failed = []
            for cam in others:
                try:
                    for group in ("exposure", "balance", "screen"):
                        if values.get(group):
                            cam.request("POST", POSTS[group], values[group])
                    if values.get("hdr"):
                        cam.request("POST", "image_hdr", {"enable": bool(values["hdr"].get("enable"))})
                except Exception as e:
                    failed.append(cam.name)
                    log(f"tailcam ✗ Angleichen {cam.name}: {e}")
            self.flash = (source.name, bool(others) and not failed, time.monotonic())

        self._submit(source.name, job)

    def turn(self, name: str, axis: str, direction: int):
        name = self.resolve(name)
        cam = self.cams.get(name)
        if not cam or cam.problem or not cam.image or cam.via:
            return
        img, limits = cam.image, cam.range
        if axis == "ev":
            exp = img["exposure"]
            if exp.get("auto"):
                now = float(exp.get("compensate") or 0)
                i = min(range(len(EV_STEPS)), key=lambda k: abs(EV_STEPS[k] - now))
                exp["compensate"] = EV_STEPS[_clamp(i + direction, 0, len(EV_STEPS) - 1)]
            else:
                lim = limits.get("exposure", {})
                exp["iso"] = _clamp(int(exp.get("iso") or 100) + 100 * direction,
                                    lim.get("iso_min", 100), lim.get("iso_max", 6400))
            self._post_group(cam, "exposure")
        elif axis == "kelvin":
            bal, lim = img["balance"], limits.get("balance", {})
            bal["mode"] = BALANCE_CUSTOM
            bal["color"] = _clamp(int(bal.get("color") or 5600) + 100 * direction,
                                  lim.get("color_min", 2000), lim.get("color_max", 10000))
            self._post_group(cam, "balance")
        elif axis == "value":
            key = VALUES[self.value_index][0]
            screen, lim = img["screen"], limits.get("screen", {})
            screen["mode"] = STYLE_MANUAL
            screen[key] = _clamp(int(screen.get(key, 50)) + 2 * direction,
                                 lim.get(f"{key}_min", 0), lim.get(f"{key}_max", 100))
            self._post_group(cam, "screen")

    # Anzeige
    def watch(self, name: str):
        if name in self.cams:
            self._active[name] = time.monotonic()
            self._start()

    def key_state(self, icon: dict, label: str, on_air: bool):
        """(Titel, Wert, Unterzeile, Zustand) einer Taste."""
        name, view = self.resolve(icon.get("cam", "")), icon.get("view", "")
        self.watch(name)
        cam = self.cams.get(name)
        if view == "head":
            if cam is None or cam.problem:
                return "Einrichten", name, cam.problem if cam else "keine Adresse", "unknown"
            where = " · über Talent" if cam.via else ""
            if not icon.get("cam"):
                return "drücken: nächste", name, ("AUF SENDUNG" if on_air else "bereit") + where, \
                    "bad" if on_air else "on"
            return "Einrichten", name, ("AUF SENDUNG" if on_air else "bereit") + where, \
                "bad" if on_air else "off"
        if view == "match":
            if self.flash and self.flash[0] == name and time.monotonic() - self.flash[2] < FLASH_FOR:
                return (label, "Kopiert", "auf die anderen", "on") if self.flash[1] \
                    else (label, "Fehler", "nicht kopiert", "bad")
        if cam is not None and not cam.problem and cam.via == "talent":
            if view in ("track", "tempo", "onlyme", "focus") and not self._on_air(name):
                return label, "–", "nur auf Sendung", "unknown"
            if view == "focus":
                return label, "AF", "drücken: scharfstellen", "ok"
            if view not in ("track", "tempo", "onlyme"):
                return label, "–", "nur im Dante-Netz", "unknown"
        elif cam is None or cam.problem or not cam.image:
            return label, "–", "", "unknown"
        img, st = cam.image, cam.status
        if view == "track":
            mode = st.get("ai_mode", "none")
            if mode == "none" and time.monotonic() - self.asked.get(name, -ACTIVE_FOR * 3) < ACTIVE_FOR * 2:
                return label, "AUS", "nicht gehalten", "bad"
            return label, _name_of(TRACK, mode, "Andere"), "drücken: wechseln", \
                "off" if mode == "none" else "on"
        if view == "tempo":
            speed = (st.get("tracking_settings") or {}).get("speed")
            return label, _name_of(TEMPO, speed), "drücken: wechseln", "off"
        if view == "onlyme":
            on = bool(st.get("only_me"))
            return label, "AN" if on else "AUS", "KI-Tracking", "on" if on else "off"
        if view == "focus":
            manual = img.get("focus", {}).get("focus_mode") == "mf"
            return (label, "MANUELL", "drücken: Auto", "warn") if manual \
                else (label, "AUTO", "halten = manuell", "ok")
        if view == "exposure":
            auto = img.get("exposure", {}).get("auto")
            return (label, "AUTO", "drücken: manuell", "ok") if auto \
                else (label, "MANUELL", "drücken: Auto", "warn")
        if view == "balance":
            mode = img.get("balance", {}).get("mode")
            return label, _name_of(BALANCE, mode), "drücken: wechseln", "ok" if mode == 0 else "warn"
        if view == "style":
            return label, _name_of(STYLE, img.get("screen", {}).get("mode")), "drücken: wechseln", "off"
        if view == "hdr":
            on = bool(img.get("hdr", {}).get("enable"))
            return (label, "AN", "drücken: aus", "on") if on else (label, "AUS", "drücken: an", "off")
        if view == "frame":
            n = icon.get("n", 0)
            shown = self.frames.get(name)           # die Kamera meldet den Ausschnitt nicht zurück
            if n < 0:
                return (label, _name_of(FRAMES, shown) if shown is not None else "–",
                        "drücken: weiter", "on" if shown else "off")
            return (label, _name_of(FRAMES, n), "gesendet" if shown == n else "drücken: setzen",
                    "on" if shown == n else "off")
        if view == "match":
            return label, "Alle 3", "halten = kopieren", "warn"
        return label, "", "", "off"

    def strip(self, name: str, kind: str):
        """Zone der Touch-Leiste: (Titel, Wert, Füllgrad, Zusatz, Verlauf, Farbe)."""
        green, orange, white, grey, red = ((48, 209, 88), (255, 159, 10), (200, 200, 208),
                                           (110, 110, 118), (255, 69, 58))
        name = self.resolve(name)
        self.watch(name)
        cam = self.cams.get(name)
        title = {"ev": "Belichtung", "kelvin": "Farbtemp.", "value": VALUES[self.value_index][1],
                 "battery": f"Akku {name}"}[kind]
        if cam is None or cam.problem or not cam.image:
            return title, "–", 1.0, "nur Dante-Netz" if cam is not None and cam.via else "", (), grey
        img = cam.image
        if kind == "ev":
            exp = img.get("exposure", {})
            if exp.get("auto"):
                value = float(exp.get("compensate") or 0)
                return title, f"{value:+.1f}", (value + 3) / 6, "EV", (), green
            iso = int(exp.get("iso") or 0)
            return "ISO", str(iso), min(iso / 6400, 1.0), "manuell", (), orange
        if kind == "kelvin":
            bal = img.get("balance", {})
            kelvin = int(bal.get("color") or 0)
            custom = bal.get("mode") == BALANCE_CUSTOM
            value = f"{kelvin} K" if custom else _name_of(BALANCE, bal.get("mode"))
            return title, value, _clamp((kelvin - 2000) / 8000, 0.0, 1.0), "", (), \
                orange if custom else green
        if kind == "value":
            level = int(img.get("screen", {}).get(VALUES[self.value_index][0], 0))
            manual = img.get("screen", {}).get("mode") == STYLE_MANUAL
            return title, str(level), _clamp(level / 100, 0.0, 1.0), "", (), white if manual else grey
        dev = cam.status.get("device_status") or {}
        cap = dev.get("battery_cap")
        if cap is None:
            return title, "–", 1.0, "", (), grey
        return (title, f"{cap}\u00a0%", cap / 100) + battery_hint(dev)


def battery_hint(dev: dict):
    """(Zusatz, Verlauf, Farbe) der Akkuanzeige: lädt / PoE / lädt nicht."""
    cap = dev.get("battery_cap") or 0
    if dev.get("is_charge"):
        return "lädt", (), (48, 209, 88)
    if dev.get("is_poe_attached"):
        return "PoE", (), (48, 209, 88)
    color = (255, 69, 58) if cap < 20 else (255, 159, 10) if cap < 40 else (48, 209, 88)
    return "lädt nicht", (), color


_instance = None


def get() -> TailCams:
    global _instance
    if _instance is None:
        import keychain
        from config.config_manager import cfg
        _instance = TailCams(cfg.get().get("tailcams") or {},
                             lambda: keychain.get_secret(SECRET))
    return _instance


def reset():
    """Nach Änderungen in den Einstellungen neu aufbauen (der alte Thread läuft leer weiter)."""
    global _instance
    if _instance is not None:
        _instance._active.clear()
    _instance = None
