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
    ("cpu",          "CPU-Auslastung"),
    ("ram",          "RAM-Belegung"),
    ("tokens_today", "Claude Code: Tokens heute"),
    ("tokens_5h",    "Claude Code: Tokens letzte 5 h"),
]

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


def get(kind: str):
    """(Titel, Wert-Text, Füllgrad oder None). Unbekannte Art → None."""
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
