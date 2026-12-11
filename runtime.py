"""
Laufzeit-Zustand und neue Aktionen der Tasten.

Zustandsbehaftete Tasten (Umschalter, Timer, Stoppuhr, Mikrofon) und Status-Tasten der
Überwachung werden hier gerendert und bedient. Der Schlüssel einer Taste ist
"<Gerät>/<Szene>:<Index>", damit zwei Geräte ihren Zustand nicht teilen.

Neue zustandslose Aktionen (Mehrfach-Aktion, Home Assistant, Dante „alle trennen“) laufen über
run_extra(); Netzwerkzugriffe dabei in einem Daemon-Thread, nie im Main-Thread.

Alles hier läuft im Main-Thread (Aufruf aus menu_bar / hid_thread), außer den ausdrücklich
gestarteten Worker-Threads, die kein Qt und kein AppKit anfassen.
"""

import json
import subprocess
import sys
import threading
import time

from log_sink import log

toggles: dict = {}      # key -> bool (True = Zustand B)
timers: dict = {}       # key -> {"end": float} | {"done": True}
watches: dict = {}      # key -> {"start": float | None, "elapsed": float}
_timer_done_callbacks: list = []

DYNAMIC_ACTIONS = ("toggle", "timer", "stopwatch", "mic_mute")


def key(scene_index, btn_index, device: str) -> str:
    return f"{device}/{scene_index}:{btn_index}"


def on_timer_done(cb):
    _timer_done_callbacks.append(cb)


def dynamic_kind(btn: dict):
    icon = btn.get("icon") or {}
    if icon.get("type") in ("monitor", "talent", "tailcam"):
        import builtin_plugins
        return icon["type"] if builtin_plugins.active(icon["type"]) else None
    atype = (btn.get("action") or {}).get("type")
    return atype if atype in DYNAMIC_ACTIONS else None


# ── Mikrofon (macOS: Eingangslautstärke) ──────────────────────────────────────
_mic = {"muted": False, "checked": 0.0, "restore": 75, "busy": False}


def _osascript(script: str) -> str:
    out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3)
    return out.stdout.strip()


def _refresh_mic():
    try:
        vol = int(_osascript("input volume of (get volume settings)") or "0")
        _mic["muted"] = vol == 0
        if vol > 0:
            _mic["restore"] = vol
    except Exception:
        pass
    _mic["checked"] = time.monotonic()
    _mic["busy"] = False


def mic_muted() -> bool:
    if sys.platform == "darwin" and not _mic["busy"] and time.monotonic() - _mic["checked"] > 3:
        _mic["busy"] = True
        threading.Thread(target=_refresh_mic, daemon=True, name="MicState").start()
    return _mic["muted"]


def toggle_mic():
    if sys.platform != "darwin":
        log("mic ▶ nur unter macOS")
        return
    try:
        if _mic["muted"]:
            _osascript(f"set volume input volume {_mic['restore']}")
            _mic["muted"] = False
        else:
            vol = int(_osascript("input volume of (get volume settings)") or "0")
            if vol > 0:
                _mic["restore"] = vol
            _osascript("set volume input volume 0")
            _mic["muted"] = True
        _mic["checked"] = time.monotonic()
        log(f"mic ▶ {'stumm' if _mic['muted'] else 'an'}")
    except Exception as e:
        log(f"mic ✗ Fehler: {e}")


# ── Anzeige ───────────────────────────────────────────────────────────────────

def _mmss(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def display(btn: dict, k: str):
    """(Titel, Wert, Unterzeile, Zustand) einer dynamischen Taste, sonst None."""
    kind = dynamic_kind(btn)
    label = btn.get("label", "")
    action = btn.get("action") or {}
    if kind == "talent":
        import talent
        talent.get().poll()
        return talent.get().key_state(btn["icon"], label)
    if kind == "tailcam":
        import tailcam
        cams = tailcam.get()
        return cams.key_state(btn["icon"], label, _on_air(cams.resolve(btn["icon"].get("cam", ""))))
    if kind == "monitor":
        import monitoring
        title, value, sub, state = monitoring.get().display((btn.get("icon") or {}).get("source", ""))
        if (btn.get("icon") or {}).get("hide_value"):
            value = {"ok": "OK", "warn": "!", "bad": "offline"}.get(state, "…")
        return (label or title), value, sub, state
    if kind == "toggle":
        on = toggles.get(k, False)
        txt = action.get("label_b" if on else "label_a") or ("An" if on else "Aus")
        return label, txt, "", "on" if on else "off"
    if kind == "timer":
        t = timers.get(k)
        dur = float(action.get("seconds", 300))
        if not t:
            return label or "Timer", _mmss(dur), "drücken: Start", "off"
        if t.get("done"):
            return label or "Timer", "00:00", "abgelaufen", "bad"
        rest = t["end"] - time.time()
        return label or "Timer", _mmss(rest), "läuft", "on"
    if kind == "stopwatch":
        w = watches.get(k)
        if not w:
            return label or "Stoppuhr", "00:00", "drücken: Start", "off"
        el = w["elapsed"] + (time.time() - w["start"] if w.get("start") else 0)
        return label or "Stoppuhr", _mmss(el), "läuft" if w.get("start") else "angehalten", \
            "on" if w.get("start") else "warn"
    if kind == "mic_mute":
        muted = mic_muted()
        return label or "Mikrofon", "stumm" if muted else "an", "", "bad" if muted else "ok"
    return None


def _on_air(name: str) -> bool:
    import talent
    talent.get().poll()
    return talent.get().online and talent.get().program == name


def signature(btn: dict, k: str):
    d = display(btn, k)
    if d is not None and dynamic_kind(btn) == "talent":
        import talent
        d = d + (talent.preview_for(btn["icon"])[1],)      # neues Vorschaubild = neu zeichnen
    return None if d is None else (d, btn.get("label"))


def render(btn: dict, k: str, size: int, rotation: int, for_device: bool = True):
    """JPEG einer dynamischen Taste oder None."""
    d = display(btn, k)
    if d is None:
        return None
    if dynamic_kind(btn) == "talent":
        import talent
        return talent.render(btn["icon"], btn.get("label", ""), size, rotation, for_device)
    from icons import make_status_icon
    title, value, sub, state = d
    return make_status_icon(title, value, sub, state, for_device=for_device,
                            size=size, rotation=rotation)


def tick():
    """Jede Sekunde aus dem HID-Thread: abgelaufene Timer erkennen."""
    now = time.time()
    for k, t in list(timers.items()):
        if not t.get("done") and t.get("end") and now >= t["end"]:
            t.clear()
            t["done"] = True
            for cb in _timer_done_callbacks:
                try:
                    cb(t.get("label") or "Timer")
                except Exception:
                    pass


# ── Bedienen ──────────────────────────────────────────────────────────────────

def press(btn: dict, k: str, run_action) -> bool:
    """Zustandsbehaftete Taste bedienen. True, wenn erledigt (sonst normale Aktion ausführen)."""
    action = btn.get("action") or {}
    atype = action.get("type")
    if atype in ("talent", "tailcam"):
        return run_extra(action, run_action)
    if atype == "toggle":
        on = toggles.get(k, False)
        sub = action.get("b" if on else "a")
        toggles[k] = not on
        log(f"toggle ▶ {k} → {'B' if not on else 'A'}")
        if sub:
            run_action(sub)
        return True
    if atype == "timer":
        t = timers.get(k)
        if t and not t.get("done"):
            timers.pop(k, None)          # laufender Timer: abbrechen
        elif t and t.get("done"):
            timers.pop(k, None)          # abgelaufen: quittieren
        else:
            timers[k] = {"end": time.time() + float(action.get("seconds", 300)),
                         "label": btn.get("label") or "Timer"}
        return True
    if atype == "stopwatch":
        w = watches.get(k)
        if not w:
            watches[k] = {"start": time.time(), "elapsed": 0.0}
        elif w.get("start"):
            w["elapsed"] += time.time() - w["start"]
            w["start"] = None
        elif w["elapsed"] > 0 and action.get("reset_on_third", True):
            watches.pop(k, None)         # dritter Druck: zurücksetzen
        return True
    if atype == "mic_mute":
        toggle_mic()
        return True
    return False


def run_extra(action: dict, run_action) -> bool:
    """Neue zustandslose Aktionen. True, wenn atype hier behandelt wurde."""
    atype = action.get("type")
    if atype in ("talent", "tailcam"):
        import builtin_plugins
        if not builtin_plugins.active(atype):
            log(f"{atype} ✗ Plugin OBSBOT ist ausgeschaltet")
            return True
    if atype == "talent":
        import talent
        talent.get().run(action)
        return True
    if atype == "tailcam":
        import tailcam
        tailcam.get().run(action)
        return True
    if atype == "multi":
        _run_multi(action.get("steps") or [], run_action)
        return True
    if atype == "ha_service":
        threading.Thread(target=_ha_call, args=(dict(action),), daemon=True, name="HA").start()
        return True
    if atype == "dante_clear":
        threading.Thread(target=_dante_clear, args=(dict(action),), daemon=True,
                         name="DanteClear").start()
        return True
    if atype == "mic_mute":
        toggle_mic()
        return True
    if atype == "monitor_check":
        import monitoring
        monitoring.get().check_now(action.get("source") or None)
        log(f"monitor ▶ prüfen: {action.get('source') or 'alle'}")
        return True
    if atype == "delay":
        return True
    return False


def _run_multi(steps: list, run_action):
    from PySide6.QtCore import QTimer
    t = 0
    for step in steps:
        if not step:
            continue
        if step.get("type") == "delay":
            t += max(0, int(step.get("ms", 500)))
            continue
        QTimer.singleShot(t, lambda s=dict(step): run_action(s))
        t += 60   # kleiner Abstand, damit Tastenkürzel nicht verschmelzen
    log(f"multi ▶ {len(steps)} Schritte, Dauer ca. {t} ms")


def _ha_call(action: dict):
    import urllib.request
    import keychain
    from config.config_manager import cfg
    ha = cfg.get().get("home_assistant", {})
    url, token = ha.get("url", ""), keychain.get_secret("home_assistant_token")
    service = (action.get("service") or "").strip()
    if not url or not token or "." not in service:
        log("ha ✗ Home Assistant nicht eingerichtet oder Dienst fehlt (z. B. light.toggle)")
        return
    domain, name = service.split(".", 1)
    body = {}
    if action.get("data"):
        try:
            body.update(json.loads(action["data"]))
        except Exception:
            log("ha ✗ Zusatzdaten sind kein gültiges JSON")
            return
    if action.get("entity_id"):
        body["entity_id"] = action["entity_id"].strip()
    try:
        from monitoring import ssl_context
        ctx = ssl_context(bool(ha.get("insecure")))
        req = urllib.request.Request(
            f"{url.rstrip('/')}/api/services/{domain}/{name}", data=json.dumps(body).encode(),
            method="POST", headers={"Authorization": f"Bearer {token}",
                                    "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
            log(f"ha ▶ {service} {body.get('entity_id', '')} → HTTP {resp.status}")
    except Exception as e:
        log(f"ha ✗ {service}: {e}")


def _dante_clear(action: dict):
    """Trennt alle belegten RX-Kanäle der genannten Empfänger (DDM-API). Radio-Domains sind gesperrt."""
    from monitoring import ddm_query
    names = [n.strip() for n in (action.get("devices") or "").split(",") if n.strip()]
    if not names:
        log("dante_clear ✗ keine Empfänger angegeben")
        return
    try:
        data = ddm_query("{ domains { name devices { id name rxChannels { index subscribedDevice } } } }")
    except Exception as e:
        log(f"dante_clear ✗ DDM: {e}")
        return
    done = 0
    for dom in data.get("domains", []):
        if "radio" in (dom.get("name") or "").lower():
            continue   # Radio-Domain nie verändern
        for dev in dom.get("devices") or []:
            if dev.get("name") not in names:
                continue
            for ch in dev.get("rxChannels") or []:
                if not ch.get("subscribedDevice"):
                    continue
                try:
                    ddm_query("""mutation($input: DeviceRxChannelsSubscriptionSetInput!) {
                        DeviceRxChannelsSubscriptionSet(input: $input) { __typename } }""",
                              {"input": {"deviceId": dev["id"], "subscriptions": [{
                                  "rxChannelIndex": ch["index"], "subscribedDevice": "",
                                  "subscribedChannel": ""}]}})
                    done += 1
                except Exception as e:
                    log(f"dante_clear ✗ {dev['name']} RX {ch['index']}: {e}")
    log(f"dante_clear ▶ {done} Kanäle getrennt ({', '.join(names)})")
