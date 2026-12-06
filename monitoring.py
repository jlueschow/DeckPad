"""
Überwachung: Geräte und Dienste im Hintergrund prüfen (Ping, HTTP, Befehl, Durchsatz, Dante DDM,
Home-Assistant-Zustand).

Die Quellen stehen in der Konfiguration unter "monitor": {"sources": [...], "notify": bool}.
Jede Taste (Icon-Typ "monitor") und jede Leistenzone (live "mon:<id>") kann eine Quelle anzeigen.

Threading: Die Prüfungen laufen in einem kleinen Thread-Pool und liefern ihr Ergebnis in eine Queue.
Der Qt-Timer im Main-Thread holt die Ergebnisse ab und sendet die Signale. Kein HIDAPI, kein AppKit
in den Worker-Threads.

Dante: nur über die offizielle DDM-API (GraphQL), online heißt connection.state == "READY".
"""

import json
import queue
import re
import subprocess
import sys
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QTimer, Signal

SOURCE_TYPES = [
    ("ping",       "Ping / Erreichbarkeit"),
    ("http",       "Web-Dienst (HTTP)"),
    ("command",    "Befehl mit Status"),
    ("throughput", "Netzwerkdurchsatz"),
    ("ddm",        "Dante-Geräte (DDM)"),
    ("ha_state",   "Home-Assistant-Zustand"),
]
TYPE_NAMES = dict(SOURCE_TYPES)

OK, WARN, BAD, UNKNOWN, OFF = "ok", "warn", "bad", "unknown", "off"
STATE_NAMES = {OK: "in Ordnung", WARN: "langsam", BAD: "gestört", UNKNOWN: "noch keine Messung",
               OFF: "nicht im Netz"}


def local_ipv4() -> list:
    """IPv4-Adressen aller Schnittstellen (ohne Loopback)."""
    import psutil
    out = []
    for addrs in psutil.net_if_addrs().values():
        for a in addrs:
            if a.family == 2 and not a.address.startswith("127."):
                out.append(a.address)
    return out


def in_network(prefix: str, addrs: list = None) -> bool:
    """Liegt eine eigene Adresse im Netz? prefix z. B. "172.17." (leer = immer)."""
    prefix = (prefix or "").strip()
    if not prefix:
        return True
    return any(a.startswith(prefix) for a in (addrs if addrs is not None else local_ipv4()))

NOTIFY_COOLDOWN = 15 * 60   # Sekunden


def new_source(stype: str = "ping") -> dict:
    return {
        "id": uuid.uuid4().hex[:8], "name": "", "type": stype, "target": "",
        "interval": 10, "warn_ms": 20, "bad_ms": 100, "fails": 3,
        "notify": True, "iface": "en0", "direction": "down", "insecure": False,
        "network": "", "timeout": 30,
    }


class Result:
    __slots__ = ("state", "value", "sub", "ms", "history", "fail_count", "since", "checked", "raw_state")

    def __init__(self):
        self.state = UNKNOWN      # angezeigter Zustand (nach Fehlversuch-Schwelle)
        self.raw_state = UNKNOWN  # Zustand der letzten Einzelprüfung
        self.value = "…"
        self.sub = ""
        self.ms = None
        self.history = deque(maxlen=90)
        self.fail_count = 0
        self.since = time.time()
        self.checked = 0.0


# ── Einzelprüfungen (laufen im Worker-Thread) ─────────────────────────────────

def _fmt_ms(ms: float) -> str:
    return f"{ms:.0f} ms" if ms >= 1 else "<1 ms"


def _by_latency(src: dict, ms: float) -> str:
    if ms < float(src.get("warn_ms", 20)):
        return OK
    if ms < float(src.get("bad_ms", 100)):
        return WARN
    return BAD


def check_ping(src: dict):
    host = (src.get("target") or "").strip()
    if not host:
        return UNKNOWN, "—", "kein Host", None
    if sys.platform == "win32":
        cmd = ["ping", "-n", "1", "-w", "1000", host]
    else:
        cmd = ["ping", "-c", "1", "-W", "1000", host]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=4)
    except subprocess.TimeoutExpired:
        return BAD, "offline", "keine Antwort", None
    m = re.search(r"(?:time|Zeit)[=<]\s*([\d.,]+)\s*ms", out.stdout)
    if out.returncode != 0 or not m:
        return BAD, "offline", "keine Antwort", None
    ms = float(m.group(1).replace(",", "."))
    return _by_latency(src, ms), _fmt_ms(ms), "Ping", ms


def ssl_context(insecure: bool = False):
    """
    TLS-Kontext mit Stammzertifikaten aus certifi (das Python von python.org und das App-Bundle
    bringen sonst keine mit). insecure=True nur für eigene Server mit selbst signiertem Zertifikat.
    """
    import ssl
    if insecure:
        return ssl._create_unverified_context()
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _http_get(url: str, headers: dict = None, insecure: bool = False, timeout: float = 5):
    import urllib.request
    ctx = ssl_context(insecure)
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "DeckPad"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        body = resp.read(200_000)
        return resp.status, (time.perf_counter() - t0) * 1000, body


def check_http(src: dict):
    import urllib.error
    url = (src.get("target") or "").strip()
    if not url:
        return UNKNOWN, "—", "keine URL", None
    if "://" not in url:
        url = "http://" + url
    try:
        status, ms, _ = _http_get(url, insecure=src.get("insecure", False))
    except urllib.error.HTTPError as e:
        return BAD, f"HTTP {e.code}", "Fehlerantwort", None
    except Exception as e:
        return BAD, "offline", type(e).__name__, None
    state = _by_latency(src, ms) if status < 400 else BAD
    return state, _fmt_ms(ms), f"HTTP {status}", ms


def check_command(src: dict):
    """
    Exit-Code 0 = in Ordnung, 1 = Warnung, 3 = neutral/aus (grau, kein Alarm), sonst gestört.
    Erste Ausgabezeile = Wert, zweite = Unterzeile.
    """
    cmd = (src.get("target") or "").strip()
    if not cmd:
        return UNKNOWN, "—", "kein Befehl", None
    try:
        out = subprocess.run(cmd, shell=True, capture_output=True, text=True,
                             timeout=max(5, int(src.get("timeout") or 30)))
    except subprocess.TimeoutExpired:
        return BAD, "Zeitüberschreitung", "", None
    lines = [l.strip() for l in (out.stdout or "").splitlines() if l.strip()]
    value = lines[0] if lines else ("OK" if out.returncode == 0 else f"Fehler {out.returncode}")
    sub = lines[1] if len(lines) > 1 else f"Exit {out.returncode}"
    state = {0: OK, 1: WARN, 3: OFF}.get(out.returncode, BAD)
    return state, value[:24], sub[:24], None


def _ddm_cfg():
    from config.config_manager import cfg
    d = cfg.get().get("dante", {})
    return d.get("host", ""), d.get("api_key", "")


def ddm_query(query: str, variables: dict = None, timeout: float = 8) -> dict:
    """GraphQL-Abfrage an den DDM (offizielle API). Wirft bei Fehler."""
    import urllib.request
    host, key = _ddm_cfg()
    if not host or not key:
        raise RuntimeError("DDM nicht eingerichtet")
    payload = {"query": query}
    if variables:
        payload["variables"] = variables
    req = urllib.request.Request(
        f"{host.rstrip('/')}/graphql", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": key,
                 "User-Agent": "PostmanRuntime/7.45.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    if "errors" in data:
        raise RuntimeError(data["errors"][0]["message"])
    return data.get("data", {})


def check_ddm(src: dict):
    """Anzahl Dante-Geräte online. target: Domain-Name (leer = alle Domains)."""
    try:
        data = ddm_query("{ domains { name devices { name connection { state } } } }")
    except Exception as e:
        return BAD, "DDM offline", str(e)[:24], None
    want = (src.get("target") or "").strip().lower()
    devs = [d for dom in data.get("domains", []) if not want or dom.get("name", "").lower() == want
            for d in dom.get("devices") or []]
    online = sum(1 for d in devs if (d.get("connection") or {}).get("state") == "READY")
    total = len(devs)
    offline = [d["name"] for d in devs if (d.get("connection") or {}).get("state") != "READY"]
    state = OK if online == total else WARN if online >= total - 1 else BAD
    sub = f"offline: {offline[0]}" if len(offline) == 1 else "online"
    return state, f"{online}/{total}", sub[:24], None


def check_ha_state(src: dict):
    import urllib.error
    import keychain
    from config.config_manager import cfg
    ha = cfg.get().get("home_assistant", {})
    url, token = ha.get("url", ""), keychain.get_secret("home_assistant_token")
    entity = (src.get("target") or "").strip()
    if not url or not token or not entity:
        return UNKNOWN, "—", "HA nicht eingerichtet", None
    try:
        status, ms, body = _http_get(f"{url.rstrip('/')}/api/states/{entity}",
                                     headers={"Authorization": f"Bearer {token}",
                                              "Content-Type": "application/json"},
                                     insecure=ha.get("insecure", False))
        data = json.loads(body.decode())
    except urllib.error.HTTPError as e:
        return BAD, f"HTTP {e.code}", entity[:24], None
    except Exception as e:
        return BAD, "offline", type(e).__name__, None
    st = str(data.get("state", "?"))
    unit = (data.get("attributes") or {}).get("unit_of_measurement", "")
    state = BAD if st in ("unavailable", "unknown") else OK
    value = f"{st} {unit}".strip()
    name = (data.get("attributes") or {}).get("friendly_name", entity)
    return state, value[:24], name[:24], None


def _human_rate(bps: float) -> str:
    for unit, div in (("GB/s", 1e9), ("MB/s", 1e6), ("kB/s", 1e3)):
        if bps >= div:
            return f"{bps / div:.1f} {unit}".replace(".", ",")
    return f"{bps:.0f} B/s"


CHECKS = {"ping": check_ping, "http": check_http, "command": check_command,
          "ddm": check_ddm, "ha_state": check_ha_state}


# ── Monitor (Main-Thread-Objekt) ──────────────────────────────────────────────

class Monitor(QObject):
    updated = Signal(str)             # Quelle hat ein neues Ergebnis
    state_changed = Signal(str, str)  # (Quelle, neuer Zustand) nach Schwelle
    alert = Signal(str, str)          # (Titel, Text) für eine Mitteilung

    def __init__(self):
        super().__init__()
        self.results: dict = {}
        self._last_start: dict = {}
        self._running: set = set()
        self._queue: queue.Queue = queue.Queue()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="Monitor")
        self._net_prev: dict = {}
        self._forced: set = set()
        self._last_alert: dict = {}
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)

    def start(self):
        self._timer.start()

    # Konfiguration
    @staticmethod
    def config() -> dict:
        from config.config_manager import cfg
        return cfg.get().setdefault("monitor", {"sources": [], "notify": True})

    def sources(self) -> list:
        return self.config().get("sources", [])

    def source(self, sid: str):
        return next((s for s in self.sources() if s.get("id") == sid), None)

    def result(self, sid: str) -> Result:
        if sid not in self.results:
            r = Result()
            src = self.source(sid)
            if src and int(src.get("interval", 10)) <= 0:
                r.value, r.sub = "Test", "drücken"
            self.results[sid] = r
        return self.results[sid]

    def check_now(self, sid: str = None):
        """Prüfung sofort anstoßen (auch für Quellen, die nur auf Knopfdruck prüfen)."""
        for s in self.sources():
            if sid is None or s["id"] == sid:
                self._last_start[s["id"]] = 0
                self._forced.add(s["id"])

    def _set_off(self, sid: str):
        r = self.result(sid)
        if r.state != OFF:
            r.state = r.raw_state = OFF
            r.fail_count = 0
            r.since = time.time()
            self.state_changed.emit(sid, OFF)
        r.value, r.sub = "–", "nicht im Netz"
        self.updated.emit(sid)

    def forget(self, sid: str):
        self.results.pop(sid, None)
        self._last_start.pop(sid, None)

    def _tick(self):
        now = time.time()
        addrs = None
        for src in self.sources():
            sid = src.get("id")
            if not sid or sid in self._running:
                continue
            raw_interval = int(src.get("interval", 10))
            manual = raw_interval <= 0                     # nur auf Knopfdruck
            forced = sid in self._forced
            if manual and not forced:
                continue
            interval = max(1, raw_interval)
            if src.get("type") == "throughput":
                interval = min(interval, 2)
            if not forced and now - self._last_start.get(sid, 0) < interval:
                continue
            self._forced.discard(sid)
            self._last_start[sid] = now
            if src.get("network"):
                if addrs is None:
                    addrs = local_ipv4()
                if not in_network(src["network"], addrs):
                    self._set_off(sid)
                    continue
            if manual:
                r = self.result(sid)
                r.value, r.sub = "läuft …", ""
                self.updated.emit(sid)
            if src.get("type") == "throughput":
                self._apply(sid, src, self._throughput(src))   # psutil: schnell, Main-Thread
                continue
            fn = CHECKS.get(src.get("type"))
            if not fn:
                continue
            self._running.add(sid)
            snap = dict(src)

            def job(fn=fn, sid=sid, snap=snap):
                try:
                    res = fn(snap)
                except Exception as e:
                    res = (BAD, "Fehler", type(e).__name__, None)
                self._queue.put((sid, res))
            self._pool.submit(job)
        try:
            while True:
                sid, res = self._queue.get_nowait()
                self._running.discard(sid)
                src = self.source(sid)
                if src:
                    self._apply(sid, src, res)
        except queue.Empty:
            pass

    def _throughput(self, src: dict):
        import psutil
        iface = (src.get("iface") or "en0").strip()
        counters = psutil.net_io_counters(pernic=True).get(iface)
        if not counters:
            return BAD, "—", f"{iface} fehlt", None
        now = time.monotonic()
        prev = self._net_prev.get(src["id"])
        self._net_prev[src["id"]] = (now, counters.bytes_recv, counters.bytes_sent)
        if not prev:
            return UNKNOWN, "…", iface, None
        dt = max(now - prev[0], 0.1)
        down = (counters.bytes_recv - prev[1]) / dt
        up = (counters.bytes_sent - prev[2]) / dt
        d = src.get("direction", "down")
        if d == "up":
            return OK, _human_rate(up), f"↑ {iface}", up
        if d == "both":
            return OK, _human_rate(down + up), f"↓↑ {iface}", down + up
        return OK, _human_rate(down), f"↓ {iface}", down

    def _apply(self, sid: str, src: dict, res):
        state, value, sub, ms = res
        r = self.result(sid)
        r.raw_state, r.value, r.sub, r.ms = state, value, sub, ms
        r.checked = time.time()
        r.history.append(ms if ms is not None else (None if state == BAD else 0))
        if state == BAD:
            r.fail_count += 1
            shown = BAD if r.fail_count >= max(1, int(src.get("fails", 3))) else r.state
            if shown == UNKNOWN:
                shown = WARN   # erste Fehlversuche: noch nicht rot
        else:
            r.fail_count = 0
            shown = state
        if shown != r.state:
            old, r.state, r.since = r.state, shown, time.time()
            self.state_changed.emit(sid, shown)
            self._maybe_alert(src, old, shown, r)
        self.updated.emit(sid)

    def _maybe_alert(self, src: dict, old: str, new: str, r: Result):
        if not src.get("notify") or not self.config().get("notify", True):
            return
        name = src.get("name") or src.get("target") or "Quelle"
        now = time.time()
        if new == BAD:
            if now - self._last_alert.get(src["id"], 0) < NOTIFY_COOLDOWN:
                return
            self._last_alert[src["id"]] = now
            self.alert.emit(f"{name} gestört", f"{r.value} · {r.sub}".strip(" ·"))
        elif new == OK and old == BAD:
            self.alert.emit(f"{name} wieder in Ordnung", r.value)

    # Anzeige-Helfer
    def display(self, sid: str):
        """(Titel, Wert, Unterzeile, Zustand) für Taste oder Leiste."""
        src = self.source(sid)
        if not src:
            return ("?", "—", "Quelle fehlt", UNKNOWN)
        r = self.result(sid)
        title = src.get("name") or src.get("target") or TYPE_NAMES.get(src.get("type"), "")
        sub = r.sub
        if r.state == BAD and r.since:
            mins = int((time.time() - r.since) // 60)
            sub = f"seit {mins} min" if mins >= 1 else sub
        return title, r.value, sub, r.state

    def summary(self):
        """[(Name, Wert, Zustand)] aller Quellen, Störungen zuerst."""
        order = {BAD: 0, WARN: 1, UNKNOWN: 2, OK: 3}
        rows = []
        for s in self.sources():
            r = self.result(s["id"])
            if r.state == OFF:
                continue
            rows.append((s.get("name") or s.get("target") or "?", r.value, r.state))
        return sorted(rows, key=lambda x: order.get(x[2], 9))


_monitor = None


def get() -> Monitor:
    """Singleton (erst nach QApplication aufrufen)."""
    global _monitor
    if _monitor is None:
        _monitor = Monitor()
    return _monitor
