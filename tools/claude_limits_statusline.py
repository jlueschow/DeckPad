#!/usr/bin/env python3
"""
Statuszeile für Claude Code, die nebenbei die Kontingente für DeckPad ablegt.

Claude Code ruft das Skript bei jeder Aktualisierung der Statuszeile auf und übergibt per stdin
ein JSON, das bei Abo-Nutzern "rate_limits" enthält:
  {"rate_limits": {"five_hour": {"used_percentage": 23, "resets_at": 1765000000},
                   "seven_day": {"used_percentage": 49, "resets_at": 1765400000}}, ...}

Das Skript schreibt nur diese Werte (keine Inhalte, keine Tokens) nach
  ~/Library/Application Support/DeckPad/claude_limits.json
und gibt eine kurze Statuszeile aus, z. B. „Opus · 5 h 23 % · Woche 49 %“.

Einrichtung in ~/.claude/settings.json:
  "statusLine": {"type": "command", "command": "python3 /Pfad/zu/claude_limits_statusline.py"}
"""

import json
import os
import sys
import tempfile
import time

CACHE = os.path.expanduser("~/Library/Application Support/DeckPad/claude_limits.json")


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    limits = data.get("rate_limits") or {}
    out = {"updated": time.time()}
    for key in ("five_hour", "seven_day"):
        w = limits.get(key)
        if isinstance(w, dict) and w.get("used_percentage") is not None:
            out[key] = {"used_percentage": float(w["used_percentage"]),
                        "resets_at": w.get("resets_at")}
    if len(out) > 1:
        try:
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(CACHE), prefix=".claude_limits")
            with os.fdopen(fd, "w") as f:
                json.dump(out, f)
            os.replace(tmp, CACHE)
        except OSError:
            pass

    parts = []
    model = (data.get("model") or {}).get("display_name")
    if model:
        parts.append(model)
    if "five_hour" in out:
        parts.append(f"5 h {out['five_hour']['used_percentage']:.0f} %")
    if "seven_day" in out:
        parts.append(f"Woche {out['seven_day']['used_percentage']:.0f} %")
    print(" · ".join(parts))


if __name__ == "__main__":
    main()
