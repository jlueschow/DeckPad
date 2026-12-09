"""
Live-Werte für die Touch-Leiste: CPU, RAM und Claude-Code-Tokenverbrauch.

get(kind) liefert sofort (Titel, Wert-Text, Füllgrad 0–1 oder None) und blockiert nie:
Die Token-Zahlen werden in einem Hintergrund-Thread aus den lokalen Claude-Code-Logs
(~/.claude/projects/**/*.jsonl) berechnet und höchstens alle 30 s aktualisiert.
Es werden nur Zahlen gelesen, kein Gesprächsinhalt gespeichert.
"""

import glob
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import psutil

# (Schlüssel, Anzeigename im Editor)
LIVE_KINDS = [
    ("net_down",     "Netz empfangen (↓)"),
    ("net_up",       "Netz senden (↑)"),
    ("cpu_ram",      "CPU und RAM"),
    ("cpu",          "CPU-Auslastung"),
    ("ram",          "RAM-Belegung"),
    ("claude",       "Claude: 5 h und Woche (%)"),
    ("claude_5h",    "Claude: 5-Stunden-Limit (%)"),
    ("claude_week",  "Claude: Wochenlimit (%)"),
    ("tokens_today", "Claude Code: Tokens heute (Anzahl)"),
    ("tokens_5h",    "Claude Code: Tokens letzte 5 h (Anzahl)"),
]

# Linienfarbe der Verlaufsgrafik je Art (RGB)
COLORS = {
    "net_down": (90, 200, 250), "net_up": (191, 90, 242), "cpu_ram": (48, 209, 88),
    "cpu": (48, 209, 88), "ram": (48, 209, 88), "claude_5h": (255, 159, 10),
    "claude_week": (255, 159, 10), "claude": (255, 159, 10),
}

# Kontingente: zuerst die Ablage der Claude-Code-Statuszeile (tools/claude_limits_statusline.py),
# sonst die Zeitreihe der Claude-Desktop-App (selten aktualisiert, daher mit Stand-Angabe).
_LIMITS_CACHE = os.path.expanduser("~/Library/Application Support/DeckPad/claude_limits.json")
_DESKTOP_HISTORY = os.path.expanduser("~/Library/Application Support/Claude/plan-usage-history.json")

_history: dict = {}          # Art -> deque der letzten Werte (für die Grafik)
_last_sample: dict = {}
_net_prev = {"t": 0.0, "rx": 0, "tx": 0, "down": 0.0, "up": 0.0}
_HISTORY_LEN = 60
_SAMPLE_EVERY = 1.5          # Sekunden

_LOG_GLOB = os.path.expanduser("~/.claude/projects/*/*.jsonl")
_TOKEN_REFRESH = 30.0   # Sekunden

_lock = threading.Lock()
_tokens = {"today": None, "5h": None, "updated": 0.0}
_worker_running = False


def human(n: float) -> str:
    """1234 → '1,2 k', 2 500 000 → '2,5 M'."""
    n = float(n)
    if n >= 1e6:
        return f"{n / 1e6:.1f} M".replace(".", ",")
    if n >= 1e3:
        return f"{n / 1e3:.1f} k".replace(".", ",")
    return str(int(n))


def _parse_ts(s: str):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def compute_tokens(now=None, pattern=None):
    """
    Summe von Eingabe + Ausgabe + Cache-Aufbau (ohne Cache-Lesen, das dominiert sonst alles)
    für „heute“ (lokale Mitternacht) und „letzte 5 h“. Gibt (heute, fünf_stunden) zurück.
    Jede Nachricht zählt einmal (Logs wiederholen sie je Inhaltsblock).
    """
    now = now or datetime.now(timezone.utc)
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    since_today = midnight.astimezone(timezone.utc)
    since_5h = now - timedelta(hours=5)
    oldest = min(since_today, since_5h)
    msgs = {}   # message-id → (Zeitpunkt, Tokens)
    for path in glob.glob(pattern or _LOG_GLOB):
        try:
            if datetime.fromtimestamp(os.path.getmtime(path), timezone.utc) < oldest:
                continue
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if '"usage"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                        m = d["message"]
                        u = m["usage"]
                        ts = _parse_ts(d["timestamp"])
                    except Exception:
                        continue
                    if ts is None or ts < oldest:
                        continue
                    total = (u.get("input_tokens", 0) + u.get("output_tokens", 0)
                             + u.get("cache_creation_input_tokens", 0))
                    key = m.get("id") or d.get("uuid")
                    prev = msgs.get(key)
                    if prev is None or total >= prev[1]:
                        msgs[key] = (ts, total)
        except OSError:
            continue
    today = sum(t for ts, t in msgs.values() if ts >= since_today)
    five = sum(t for ts, t in msgs.values() if ts >= since_5h)
    return today, five


def _token_worker():
    global _worker_running
    try:
        today, five = compute_tokens()
        with _lock:
            _tokens.update(today=today, **{"5h": five}, updated=time.monotonic())
    finally:
        _worker_running = False


def _tokens_value(key: str):
    global _worker_running
    with _lock:
        stale = time.monotonic() - _tokens["updated"] > _TOKEN_REFRESH
        val = _tokens[key]
    if stale and not _worker_running:
        _worker_running = True
        threading.Thread(target=_token_worker, daemon=True, name="TokenScan").start()
    return val


def kinds() -> list:
    """Feste Live-Werte plus alle Quellen der Überwachung ("mon:<id>")."""
    out = list(LIVE_KINDS)
    try:
        import monitoring
        for s in monitoring.get().sources():
            out.append((f"mon:{s['id']}", "Überwachung: " + (s.get("name") or s.get("target") or "?")))
    except Exception:
        pass
    return out


def _push(kind: str, value):
    """Wert in den Verlauf übernehmen (höchstens alle 1,5 s je Art)."""
    from collections import deque
    now = time.monotonic()
    if now - _last_sample.get(kind, 0) < _SAMPLE_EVERY:
        return
    _last_sample[kind] = now
    _history.setdefault(kind, deque(maxlen=_HISTORY_LEN)).append(value)


def history(kind: str) -> list:
    return list(_history.get(kind) or [])


def _rate(n: float) -> tuple:
    """Bytes/s → (Zahl, Einheit), deutsch formatiert."""
    for unit, div in (("GB/s", 1e9), ("MB/s", 1e6), ("kB/s", 1e3)):
        if n >= div:
            return f"{n / div:.1f}".replace(".", ","), unit
    return f"{n:.0f}", "B/s"


def _net():
    """Summe aller Schnittstellen außer Loopback, in Bytes/s."""
    now = time.monotonic()
    if now - _net_prev["t"] < 1.0:
        return _net_prev["down"], _net_prev["up"]
    rx = tx = 0
    for name, c in psutil.net_io_counters(pernic=True).items():
        if name.startswith("lo"):
            continue
        rx += c.bytes_recv
        tx += c.bytes_sent
    if _net_prev["t"]:
        dt = now - _net_prev["t"]
        _net_prev["down"] = max(0.0, (rx - _net_prev["rx"]) / dt)
        _net_prev["up"] = max(0.0, (tx - _net_prev["tx"]) / dt)
    _net_prev.update(t=now, rx=rx, tx=tx)
    return _net_prev["down"], _net_prev["up"]


_limit_sources: list = []     # Plugins: fn() -> {"five_hour": (Prozent, resets_at, Stand), ...}
_limit_refresh: dict = {}     # Quelle -> refresh() für „jetzt abfragen“ (Tipp auf die Anzeige)
_limits_problem = None        # Kurzer Hinweis einer Quelle, z. B. „Anmeldung nötig“


def register_limits_source(fn, refresh=None):
    """fn() darf neben den Fenstern auch "problem": "kurzer Text" liefern (z. B. Login abgelaufen)."""
    if fn not in _limit_sources:
        _limit_sources.append(fn)
    if refresh:
        _limit_refresh[fn] = refresh


def unregister_limits_source(fn):
    if fn in _limit_sources:
        _limit_sources.remove(fn)
    _limit_refresh.pop(fn, None)


def refresh_limits():
    """Quellen sofort abfragen lassen (läuft im Hintergrund der Quelle, blockiert nicht)."""
    for fn in list(_limit_refresh.values()):
        try:
            fn()
        except Exception:
            pass


def claude_limits() -> dict:
    """
    {"five_hour": (Prozent, resets_at|None, Stand-Zeit), "seven_day": (...)} — nur gültige Fenster.
    Je Fenster gewinnt die frischeste Quelle: Plugins, Ablage der Claude-Code-Statuszeile,
    zuletzt die Zeitreihe der Claude-Desktop-App. Abgelaufene Fenster werden weggelassen.
    """
    global _limits_problem
    now = time.time()
    cands = []
    problem = None
    for fn in list(_limit_sources):
        try:
            c = dict(fn() or {})
        except Exception:
            continue
        problem = problem or c.pop("problem", None)
        cands.append(c)
    _limits_problem = problem
    try:
        with open(_LIMITS_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        c = {}
        for key in ("five_hour", "seven_day"):
            w = d.get(key)
            if w:
                c[key] = (float(w["used_percentage"]), w.get("resets_at"), d.get("updated", now))
        cands.append(c)
    except Exception:
        pass
    out = {}
    for c in cands:
        for key, val in c.items():
            if key not in ("five_hour", "seven_day") or not val:
                continue
            pct, resets, stand = val
            if resets and resets <= now:
                continue
            if key not in out or stand > out[key][2]:
                out[key] = (float(pct), resets, stand)
    if len(out) == 2:
        return out
    try:   # Rückfall: Desktop-App
        with open(_DESKTOP_HISTORY, encoding="utf-8") as f:
            samples = json.load(f).get("samples") or []
        last = max(samples, key=lambda x: x.get("t", 0)) if samples else None
        if last:
            t = last["t"] / 1000
            u = last.get("u") or {}
            if "five_hour" not in out and u.get("fh") is not None and now - t < 5 * 3600:
                out["five_hour"] = (float(u["fh"]), None, t)
            if "seven_day" not in out and u.get("sd") is not None and now - t < 7 * 86400:
                out["seven_day"] = (float(u["sd"]), None, t)
    except Exception:
        pass
    return out


# ── Verlauf der Kontingente über das ganze Fenster (5 h bzw. 7 Tage) ─────────
_WINDOW = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}
_LIMIT_HIST_FILE = os.path.expanduser("~/Library/Application Support/DeckPad/claude_limits_history.json")
_limit_hist = None      # {"five_hour": [[t, pct], ...], "seven_day": [...]}


def _load_limit_hist() -> dict:
    """Gespeicherter Verlauf plus ältere Werte aus der Zeitreihe der Desktop-App."""
    global _limit_hist
    if _limit_hist is not None:
        return _limit_hist
    hist = {"five_hour": [], "seven_day": []}
    try:
        with open(_LIMIT_HIST_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        for k in hist:
            hist[k] = [[float(t), float(v)] for t, v in saved.get(k, [])]
    except Exception:
        pass
    try:
        with open(_DESKTOP_HISTORY, encoding="utf-8") as f:
            samples = json.load(f).get("samples") or []
        for smp in samples:
            u = smp.get("u") or {}
            t = smp.get("t", 0) / 1000
            for k, fld in (("five_hour", "fh"), ("seven_day", "sd")):
                if u.get(fld) is not None:
                    hist[k].append([t, float(u[fld])])
    except Exception:
        pass
    for k in hist:
        hist[k] = sorted({round(t): [t, v] for t, v in hist[k]}.values())
    _limit_hist = hist
    return hist


def _record_limit(key: str, pct: float, stand: float):
    hist = _load_limit_hist()[key]
    if hist and stand <= hist[-1][0] + 30:
        return                                   # nichts Neues
    hist.append([stand, pct])
    cutoff = time.time() - 8 * 86400
    hist[:] = [p for p in hist if p[0] >= cutoff]
    try:
        os.makedirs(os.path.dirname(_LIMIT_HIST_FILE), exist_ok=True)
        tmp = _LIMIT_HIST_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_limit_hist, f)
        os.replace(tmp, _LIMIT_HIST_FILE)
    except OSError:
        pass


def limit_series(key: str, resets=None) -> list:
    """
    Verlauf über das ganze aktuelle Fenster für die Grafik:
    [("now", x_jetzt), (x, Prozent), ...] mit x = 0 (Fensterbeginn) … 1 (Reset).
    Am Fensterbeginn steht 0 %, weil das Kontingent dort neu beginnt.
    """
    span = _WINDOW[key]
    now = time.time()
    end = resets if resets else now
    start = end - span
    pts = [(t, v) for t, v in _load_limit_hist()[key] if start <= t <= now]
    out = [("now", max(0.0, min(1.0, (now - start) / span))), (0.0, 0.0)]
    for t, v in pts:
        out.append(((t - start) / span, v))
    return out


def _limit_value(key: str, title: str):
    lim = claude_limits().get(key)
    if not lim:
        return title, "–", None, _limits_problem or "keine aktuelle Angabe"
    pct, resets, stand = lim
    _record_limit(key, pct, stand)
    _history[f"series:{key}"] = limit_series(key, resets)
    if resets:
        r = datetime.fromtimestamp(resets)
        days = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        sub = f"bis {r:%H:%M}" if r.date() == datetime.now().date() else f"bis {days[r.weekday()]} {r:%H:%M}"
    else:
        st = datetime.fromtimestamp(stand)
        days = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        sub = f"Stand {st:%H:%M}" if st.date() == datetime.now().date() else f"Stand {days[st.weekday()]} {st:%H:%M}"
    if _limits_problem:
        sub = _limits_problem          # Wert kann veraltet sein: ehrlich sagen, warum
    return title, f"{pct:.0f} %", pct / 100, sub


def get(kind: str):
    """(Titel, Wert-Text, Füllgrad oder None). Unbekannte Art → None."""
    d = details(kind)
    return None if d is None else d[:3]


def details(kind: str):
    """(Titel, Wert, Füllgrad oder None, Unterzeile) und Verlauf fortschreiben."""
    if kind == "net_down" or kind == "net_up":
        down, up = _net()
        v = down if kind == "net_down" else up
        _push(kind, v)
        num, unit = _rate(v)
        return ("Netz ↓" if kind == "net_down" else "Netz ↑"), f"{num} {unit}", None, ""
    if kind == "cpu_ram":
        c = psutil.cpu_percent(interval=None)
        r = psutil.virtual_memory().percent
        _push(kind, c)
        return "CPU · RAM", f"{c:.0f} %", c / 100, f"RAM {r:.0f} %"
    if kind == "claude_5h":
        t = _limit_value("five_hour", "Claude 5 h")
        _history[kind] = _history.get("series:five_hour", [])
        return t
    if kind == "claude":
        t5 = _limit_value("five_hour", "Claude 5 h")
        tw = _limit_value("seven_day", "Woche")
        _history[kind] = _history.get("series:five_hour", [])
        return "Claude 5 h", t5[1], t5[2], _limits_problem or f"Woche {tw[1]}"
    if kind == "claude_week":
        t = _limit_value("seven_day", "Claude Woche")
        _history[kind] = _history.get("series:seven_day", [])
        return t
    if kind.startswith("mon:"):
        import monitoring
        mon = monitoring.get()
        title, value, sub, state = mon.display(kind[4:])
        hist = [v for v in mon.result(kind[4:]).history if v is not None]
        _history[kind] = hist[-_HISTORY_LEN:]
        return title, value, None, sub
    base = _get_basic(kind)
    if base is None:
        return None
    if base[2] is not None:
        _push(kind, base[2] * 100)
    return base + ("",)


def _get_basic(kind: str):
    if kind.startswith("mon:"):
        import monitoring
        title, value, sub, state = monitoring.get().display(kind[4:])
        return title, value, None
    if kind == "cpu":
        p = psutil.cpu_percent(interval=None)
        return "CPU", f"{p:.0f} %", p / 100
    if kind == "ram":
        p = psutil.virtual_memory().percent
        return "RAM", f"{p:.0f} %", p / 100
    if kind in ("tokens_today", "tokens_5h"):
        v = _tokens_value("today" if kind == "tokens_today" else "5h")
        title = "Tokens heute" if kind == "tokens_today" else "Tokens 5 h"
        return title, ("…" if v is None else human(v)), None
    return None
