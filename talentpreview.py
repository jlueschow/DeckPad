"""
Live-Vorschaubilder der Talent-Szenen für die Kameratasten (abschaltbar).

Nutzt die (nicht dokumentierte) Schnittstelle der Talent-Weboberfläche:
  POST /api/user/login            {"username", "password": SHA-256}
  POST /mwapi/user/login          {"client"}
  POST /mwapi/image/start-preview {"client", "platform": 1}
  ws://<host>/socket/socket       senden: {"actionType": 100, "visibleSceneList": [<Szene>, …]}
                                  Meldungen {"uuid": <Szene>, "thumbBase64Image": <JPEG>}, ca. 1 je Sekunde

Ein- und ausgeschaltet über config["talent"]["live"]; das Passwort liegt im Schlüsselbund
("talent_password"). Läuft nur, solange eine Seite die Bilder anzeigt. Alles Netz im Hintergrund-Thread.
"""

import base64
import hashlib
import http.cookiejar
import io
import json
import os
import socket
import struct
import threading
import time
import urllib.error
import urllib.request

from log_sink import log

SECRET = "talent_password"
IDLE_AFTER = 5.0        # so lange nach der letzten Anzeige bleibt die Verbindung offen
STALE_AFTER = 5.0       # ältere Bilder werden nicht mehr gezeigt


class LoginRejected(Exception):
    pass


def frame(payload: bytes, opcode: int = 0x1, mask: bytes = None) -> bytes:
    """WebSocket-Rahmen vom Client (immer maskiert)."""
    mask = mask or os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


def split_frames(buffer: bytearray):
    """Vollständige Rahmen aus dem Puffer lösen: Liste (fin, opcode, Daten)."""
    out = []
    while len(buffer) >= 2:
        length, pos = buffer[1] & 0x7F, 2
        if length == 126:
            if len(buffer) < 4:
                break
            length, pos = struct.unpack(">H", buffer[2:4])[0], 4
        elif length == 127:
            if len(buffer) < 10:
                break
            length, pos = struct.unpack(">Q", buffer[2:10])[0], 10
        if length > 4_000_000:
            raise OSError("Meldung zu groß")
        if len(buffer) < pos + length:
            break
        out.append((bool(buffer[0] & 0x80), buffer[0] & 0x0F, bytes(buffer[pos:pos + length])))
        del buffer[:pos + length]
    return out


class Preview:
    def __init__(self, host_fn, user: str, password_fn):
        self._host_fn, self._user, self._password_fn = host_fn, user, password_fn
        self._images: dict = {}          # Szenen-Kennung -> (PIL-Bild, Zeitpunkt, Zähler)
        self._wanted = 0.0
        self._scenes: set = set()        # Szenen, deren Bild angezeigt wird
        self._thread = None
        self._rejected = None
        self.problem = ""
        self.stopped = False

    # Anzeige (Main-Thread)
    def watch(self, uuid_: str = ""):
        if uuid_:
            self._scenes.add(uuid_)
        self._wanted = time.monotonic()
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True, name="TalentPreview")
            self._thread.start()

    def image(self, uuid_: str):
        entry = self._images.get(uuid_)
        if entry and time.monotonic() - entry[1] < STALE_AFTER:
            return entry[0]
        return None

    def revision(self, uuid_: str) -> int:
        entry = self._images.get(uuid_)
        return entry[2] if entry and self.image(uuid_) else 0

    def _active(self) -> bool:
        return not self.stopped and time.monotonic() - self._wanted < IDLE_AFTER

    # Hintergrund
    def _run(self):
        while self._active():
            host = self._host_fn()
            try:
                if host:
                    self._session(host)
            except LoginRejected as e:
                self.problem = str(e)
                log(f"talentpreview ✗ {e}")
                return
            except Exception as e:
                self.problem = "offline"
                log(f"talentpreview ✗ {e}")
            time.sleep(2.0)

    def _login(self, host: str):
        password = self._password_fn()
        if not password:
            raise LoginRejected("kein Passwort")
        if password == self._rejected:
            raise LoginRejected("Passwort falsch")
        try:
            opener, client, cookie = open_session(host, self._user, password)
        except LoginRejected:
            self._rejected = password
            raise
        _post(opener, host, "/mwapi/image/start-preview", {"client": client, "platform": 1})
        return client, cookie

    def _session(self, host: str):
        client, cookie = self._login(host)
        key = base64.b64encode(os.urandom(16)).decode()
        with socket.create_connection((host, 80), timeout=4) as s:
            s.sendall((f"GET /socket/socket HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                       f"Cookie: {cookie}\r\n\r\n").encode())
            buffer = bytearray()
            while b"\r\n\r\n" not in buffer:
                chunk = s.recv(4096)
                if not chunk:
                    raise OSError("WebSocket abgelehnt")
                buffer += chunk
            head, _, rest = bytes(buffer).partition(b"\r\n\r\n")
            if b" 101 " not in head.split(b"\r\n")[0]:
                raise OSError("WebSocket abgelehnt")
            buffer = bytearray(rest)
            for message in ({"eventType": 4001, "info": {"client": client}},
                            {"register": base64.urlsafe_b64encode(os.urandom(12)).decode()}):
                s.sendall(frame(json.dumps(message).encode()))
            s.settimeout(0.5)
            text, last_ping, asked = b"", time.monotonic(), []
            log(f"talentpreview ✓ Vorschau von {host} läuft")
            self.problem = ""
            while self._active() and self._host_fn() == host:
                if time.monotonic() - last_ping > 5:
                    s.sendall(frame(b"ping"))
                    last_ping = time.monotonic()
                if sorted(self._scenes.copy()) != asked:      # Bilder dieser Szenen bestellen
                    asked = sorted(self._scenes.copy())
                    s.sendall(frame(json.dumps({"actionType": 100, "visibleSceneList": asked}).encode()))
                try:
                    chunk = s.recv(65536)
                    if not chunk:
                        raise OSError("Verbindung beendet")
                    buffer += chunk
                except socket.timeout:
                    continue
                for fin, opcode, data in split_frames(buffer):
                    if opcode == 0x9:
                        s.sendall(frame(data, 0xA))
                    elif opcode == 0x8:
                        raise OSError("Verbindung geschlossen")
                    elif opcode in (0x0, 0x1):
                        text += data
                        if fin:
                            self.feed(text)
                            text = b""

    def feed(self, raw: bytes):
        """Eine Textmeldung des Talent auswerten; nur Vorschaubilder interessieren."""
        if b"thumbBase64Image" not in raw:
            return
        try:
            from PIL import Image
            message = json.loads(raw)
            image = Image.open(io.BytesIO(base64.b64decode(message["thumbBase64Image"]))).convert("RGB")
            ident = message["uuid"]
        except Exception:
            return
        count = self._images.get(ident, (None, 0, 0))[2]
        if not count:
            log(f"talentpreview ✓ erstes Bild für Szene {ident[:8]}, {image.width}x{image.height}")
        self._images[ident] = (image, time.monotonic(), count + 1)


def _post(opener, host: str, path: str, body=None) -> dict:
    req = urllib.request.Request(f"http://{host}{path}", data=json.dumps(body or {}).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=4) as resp:
        return json.loads(resp.read() or b"{}")


def open_session(host: str, user: str, password: str):
    """Am Talent anmelden wie die Weboberfläche. Gibt (opener, client, cookie) zurück."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    try:
        answer = _post(opener, host, "/api/user/login",
                       {"username": user, "password": hashlib.sha256(password.encode()).hexdigest()})
    except urllib.error.HTTPError as e:
        if e.code not in (400, 401, 403):
            raise
        answer = {"status": e.code}
    if answer.get("status") != 0:
        raise LoginRejected("Passwort falsch")
    client = int(time.time() * 1000)
    _post(opener, host, "/mwapi/user/login", {"client": client})
    return opener, client, "; ".join(f"{c.name}={c.value}" for c in jar)


_api = {"host": None, "opener": None}
_api_lock = threading.Lock()


def api(path: str, body=None) -> dict:
    """Aufruf der Talent-Weboberfläche (z. B. /mwapi/ptz/...). Meldet sich bei Bedarf an."""
    import keychain
    import talent
    from config.config_manager import cfg
    host = talent.get().host if talent.get().online else None
    if not host:
        raise OSError("Talent nicht erreichbar")
    password = keychain.get_secret(SECRET)
    if not password:
        raise LoginRejected("kein Talent-Passwort")
    user = (cfg.get().get("talent") or {}).get("user") or "Admin"
    with _api_lock:
        for attempt in (1, 2):
            if _api["host"] != host or _api["opener"] is None:
                _api["opener"] = open_session(host, user, password)[0]
                _api["host"] = host
            answer = _post(_api["opener"], host, path, body)
            if answer.get("status") == 0:
                return answer
            _api["opener"] = None          # abgemeldet o. Ä.: einmal neu anmelden
        raise OSError(f"Talent lehnt {path} ab (Status {answer.get('status')})")


_instance = None


def get() -> Preview:
    global _instance
    if _instance is None:
        import keychain
        import talent
        from config.config_manager import cfg
        conf = cfg.get().get("talent") or {}
        _instance = Preview(lambda: talent.get().host if talent.get().online else None,
                            conf.get("user") or "Admin", lambda: keychain.get_secret(SECRET))
    return _instance


def reset():
    """Nach geändertem Zugang neu aufbauen."""
    global _instance
    if _instance is not None:
        _instance.stopped = True
    _instance = None


def enabled() -> bool:
    from config.config_manager import cfg
    return bool((cfg.get().get("talent") or {}).get("live"))


def set_enabled(on: bool):
    from config.config_manager import cfg
    cfg.get().setdefault("talent", {})["live"] = bool(on)
    cfg.save()
    log(f"talentpreview ▶ Live-Bild {'an' if on else 'aus'}")
    if not on:
        reset()
