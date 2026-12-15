"""
HID-Kommunikation — alle HIDAPI-Aufrufe auf dem Main-Thread (macOS SIGBUS-sicher).

Warum:
  HIDAPI auf macOS verwendet intern IOKit + CFRunLoopRunInMode().
  Sobald QSystemTrayIcon (NSStatusItem) aktiv ist, kollidiert jeder
  Background-Thread-Aufruf von HIDAPI mit NSApplication's Haupt-Run-Loop
  → SIGBUS. Einzig sichere Lösung: alle HIDAPI-Aufrufe vom Main-Thread.

Architektur (mehrere Geräte gleichzeitig):
  HIDManager (QObject, Main-Thread)
    — _scan()  [2s]      : devices.detect_all(), je neuem Gerät eine DeviceSession
    — leitet die Signale der Sessions mit Geräteschlüssel weiter
  DeviceSession (QObject, Main-Thread) — genau ein Gerät
    — connect_device()   : device.connect(path) + Initialisierung (Main-Thread)
    — _tick()  [10ms]    : device.read() + Upload fertig-gerenderter Icons
    — lost               : HID-Fehler; der Manager verwirft die Session, der nächste Scan
                           verbindet das Gerät neu (der HID-Pfad ändert sich beim Einstecken)
    — _start_render()    : startet Icon-Render in threading.Thread (nur Pillow)

  _IconRenderWorker (threading.Thread, daemon)
    — rendert Icons mit Pillow (kein IOKit, kein HIDAPI)
    — legt fertige JPEG-Bytes in _render_queue ab (→ _tick übernimmt Upload)
"""

import sys, os, time, threading, queue
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QObject, QTimer, Signal
import devices
from akp03e import EventType, Event
from icons import load_app_icon, make_icon, make_strip_image
from config.config_manager import cfg
from log_sink import log
import actions
import runtime


class DeviceSession(QObject):
    """
    Bedient genau ein Gerät (config["devices"][key]). Alle HIDAPI-Aufrufe auf dem Main-Thread.
    Signale ohne Geräteschlüssel; der HIDManager hängt ihn beim Weiterleiten an.
    """
    button_pressed       = Signal(int)      # button index 1–6
    scene_changed        = Signal(int)      # neuer Szenen-Index nach Wechsel
    knob_turned          = Signal(int, int) # knob index, direction +1/-1
    knob_pressed         = Signal(int)      # knob index
    lost                 = Signal()         # Verbindung abgebrochen (Session ist danach tot)
    status_message       = Signal(str)
    open_config_requested = Signal()        # Nav-Button → Einstellungen öffnen
    strip_tapped         = Signal(int)      # Touch-Leiste: Zone 1–4
    button_long_pressed  = Signal(int)      # Taste mit "long_action" lange gedrückt

    def __init__(self, key: str, path: bytes, parent=None):
        super().__init__(parent)
        self._device  = None            # Treiber des verbundenen Modells
        self._key     = key             # Schlüssel des Geräts in config["devices"]
        self._path    = path            # HID-Pfad für connect()
        self._profile = cfg.profile(key)
        self._name    = cfg.display_name(key)
        self._running = False
        self._connected = False
        self._config  = cfg.dev(key)
        self._current_scene = self._config.get("active_scene", 0)

        # Verhindert veraltete Icon-Renders nach schnellen Szenen-Wechseln
        self._render_gen = 0
        # Queue: (generation, scene_index, [(btn_index, jpeg_bytes), ...])
        self._render_queue: queue.Queue = queue.Queue()

        # Dante Voice Status-Polling für Button-Display-Updates
        self._last_dante_status = "DISCONNECTED"

        # 10-ms-Tick: HID-Lesen + Upload fertiger Icons (Main-Thread!)
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(10)
        self._poll_timer.timeout.connect(self._tick)

        # 500-ms-Tick: Dante-Status prüfen und Button ggf. re-rendern
        self._dante_status_timer = QTimer(self)
        self._dante_status_timer.setInterval(500)
        self._dante_status_timer.timeout.connect(self._check_dante_status)

        # 2-s-Tick: Live-Werte (CPU/RAM/Tokens) auf der Touch-Leiste aktualisieren
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(2000)
        self._live_timer.timeout.connect(self._update_live_strip)
        self._last_live = None

        # 1-s-Tick: dynamische Tasten (Überwachung, Timer, Umschalter, Mikrofon) nachziehen
        self._dyn_timer = QTimer(self)
        self._dyn_timer.setInterval(1000)
        self._dyn_timer.timeout.connect(self.refresh_dynamic)
        self._dyn_sig: dict = {}

        # Langer Druck: Taste, die gerade gehalten wird
        self._held: dict = {}            # btn_index -> {"fired": bool}
        self._long_timer = QTimer(self)
        self._long_timer.setSingleShot(True)
        self._long_timer.setInterval(500)
        self._long_timer.timeout.connect(self._on_long_timeout)

    # ── Lifecycle (gleiche API wie zuvor) ──────────────────────────────────────

    def stop(self):
        self._running = False
        self._connected = False
        for t in (self._poll_timer, self._dante_status_timer, self._live_timer,
                  self._dyn_timer, self._long_timer):
            t.stop()
        self._close_device()

    def _close_device(self):
        if self._device:
            try:
                self._device.disconnect()
            except Exception:
                pass
        self._device = None

    def pause_polling(self):
        """Stoppt HID-Polling — aufrufen solange Kontextmenü offen ist."""
        self._poll_timer.stop()

    def resume_polling(self):
        """Setzt HID-Polling fort — aufrufen wenn Kontextmenü geschlossen."""
        if self._connected:
            self._poll_timer.start()

    @property
    def key(self) -> str:
        return self._key

    @property
    def connected(self) -> bool:
        return self._connected

    # ── UI → HID: Befehle ─────────────────────────────────────────────────────

    def upload_scene_now(self, scene_index: int):
        """Startet asynchrones Icon-Rendern; Upload auf Main-Thread wenn fertig."""
        self._start_render(scene_index)

    def set_brightness_now(self, value: int):
        """Helligkeit sofort setzen (Main-Thread, HID-Write)."""
        if self._connected:
            try:
                self._device.set_brightness(value)
            except Exception:
                pass

    # ── Verbindung ─────────────────────────────────────────────────────────────

    connect_error = ""

    def connect_device(self) -> bool:
        """Öffnet das Gerät und lädt die aktive Seite. False bei Fehler (Session dann verwerfen)."""
        try:
            self._close_device()
            self._device = self._profile.make_driver()
            # ── HIDAPI-Connect auf Main-Thread (IOKit-safe!) ──
            brightness = self._config.get("brightness", 80)
            if hasattr(self._device, "_brightness"):
                self._device._brightness = brightness
            self._device.connect(self._path)
            self._device.set_brightness(brightness)
        except Exception as e:
            self._close_device()
            self.connect_error = str(e)
            return False
        self._running = True
        self._connected = True
        # Icons rendern (Background), Upload via _tick() (Main-Thread)
        self._start_render(self._config.get("active_scene", 0))
        self._poll_timer.start()
        self._dante_status_timer.start()
        self._live_timer.start()
        self._dyn_timer.start()
        return True

    # ── 10-ms-Tick (Main-Thread) ───────────────────────────────────────────────

    def _tick(self):
        """
        Läuft alle 10 ms auf dem Main-Thread.
        1. Fertig gerenderte Icons auf Gerät hochladen (HID-Writes).
        2. HID-Events lesen und emittieren.
        """
        # ── 1. Icon-Upload wenn Background-Render fertig ─────────────────────
        try:
            while True:
                gen, scene_idx, rendered, strip_jpeg = self._render_queue.get_nowait()
                if gen != self._render_gen:
                    continue   # Veraltet — neuere Render-Anfrage liegt vor
                self.status_message.emit(
                    f"Lade Szene: {self._config.get('scenes', [{}])[scene_idx].get('name', '?')}"
                    if self._config and scene_idx < len(self._config.get("scenes", []))
                    else "Lade Szene…"
                )
                try:
                    for btn_index, jpeg in rendered:
                        self._device.set_button_image(btn_index, jpeg)
                    if strip_jpeg and hasattr(self._device, "set_strip_image"):
                        self._device.set_strip_image(strip_jpeg)
                    self._device.finalize_display()
                except Exception as e:
                    self.status_message.emit(f"Upload-Fehler: {e}")
        except queue.Empty:
            pass

        # ── 2. HID-Lesen (non-blocking, gibt [] zurück wenn keine Daten) ─────
        try:
            self._device.keep_alive_if_due()
            event = self._device.read_event()
            if event:
                self._dispatch_event(event)
        except Exception as e:
            self._on_hid_error(e)

    def _update_live_strip(self):
        """Lädt die Leiste neu, wenn sich ein Live-Wert geändert hat (nur Main-Thread, nur bei Live-Zonen)."""
        if not self._connected or not self._profile.strip_zones or not self._config:
            return
        scenes = self._config.get("scenes", [])
        if self._current_scene >= len(scenes):
            return
        zones = scenes[self._current_scene].get("strip", [])
        if not any(z.get("live") for z in zones):
            self._last_live = None
            return
        try:
            content = [strip_content(z) for z in zones]
            if content == self._last_live:
                return
            self._last_live = content
            self._device.set_strip_image(make_strip_image(content))
            self._device.finalize_display()
        except Exception as e:
            self._on_hid_error(e)

    def _on_hid_error(self, exc: Exception):
        if not self._running:
            return
        self.stop()
        self.status_message.emit(f"{self._name} getrennt: {exc}")
        log(f"HID ✗ {self._name} getrennt: {exc}")
        self.lost.emit()

    # ── Dante Voice Status-Polling (500-ms-Tick) ────────────────────────────────
    def _check_dante_status(self):
        """
        Prüft ob sich der Dante Voice Control Status geändert hat.
        Wenn ja: re-rendert alle Buttons mit icon.type == "dante_status".
        """
        try:
            from actions import _dante_monitor
            current_status = _dante_monitor.get_status()

            if current_status != self._last_dante_status:
                self._last_dante_status = current_status
                log(f"dante_status ▶ Wechsel zu {current_status}, re-render Button")

                # Finde Szene mit dante_status Button und re-render
                if self._config and self._connected:
                    scenes = self._config.get("scenes", [])
                    scene_idx = self._current_scene
                    if scene_idx < len(scenes):
                        buttons = scenes[scene_idx].get("buttons", [])
                        has_dante = any(
                            btn.get("icon", {}).get("type") == "dante_status"
                            for btn in buttons
                        )
                        if has_dante:
                            self._start_render(scene_idx)
        except Exception as e:
            log(f"dante_status ✗ Check-Fehler: {e}")

    # ── Event-Dispatch ─────────────────────────────────────────────────────────

    def _dispatch_event(self, event: Event):
        if event.type == EventType.BUTTON_DOWN:
            log(f"HID ▶ BUTTON_DOWN  index={event.index}")
            if self._button(event.index).get("long_action"):
                # Kurz oder lang? Entscheidung beim Loslassen bzw. nach 500 ms
                self._held = {event.index: {"fired": False}}
                self._long_timer.start()
                return
            if self._scene_action_for("buttons", event.index):
                return   # Szenenwechsel auf einer LCD-Taste (z. B. AKP05 ohne Navigationstasten)
            self.button_pressed.emit(event.index)

        elif event.type == EventType.BUTTON_UP:
            held = self._held.pop(event.index, None)
            if held is not None:
                self._long_timer.stop()
                if not held["fired"]:
                    log(f"HID ▶ kurzer Druck  index={event.index}")
                    if not self._scene_action_for("buttons", event.index):
                        self.button_pressed.emit(event.index)

        elif event.type == EventType.SCENE_DOWN:
            log(f"HID ▶ SCENE_DOWN  id={event.index!r}")
            scenes = (self._config or {}).get("scenes", [])
            n = len(scenes)
            if n > 0:
                nav_id = event.index   # "prev" | "home" | "next"
                scene = scenes[self._current_scene] if self._current_scene < len(scenes) else {}
                nav_buttons = {b["id"]: b for b in scene.get("nav_buttons", [])}
                nav_btn = nav_buttons.get(nav_id, {})
                # Konfigurierte Aktion — Fallback auf Standard-Szenennavigation
                action = nav_btn.get("action") or {"type": f"scene_{nav_id}"}
                atype  = action.get("type", f"scene_{nav_id}")
                if self._navigate(atype):
                    pass
                elif atype == "open_config":
                    self.open_config_requested.emit()
                else:
                    _run_action(action)

        elif event.type == EventType.STRIP_TAP:
            log(f"HID ▶ STRIP_TAP  zone={event.index}")
            if self._scene_action_for("strip", event.index):
                return
            self.strip_tapped.emit(event.index)

        elif event.type == EventType.KNOB_TURN:
            log(f"HID ▶ KNOB_TURN  index={event.index}  dir={event.value:+d}")
            if self._scroll_scenes(event.index, event.value):
                return
            self.knob_turned.emit(event.index, event.value)

        elif event.type == EventType.KNOB_DOWN:
            log(f"HID ▶ KNOB_DOWN  index={event.index}")
            if self._scene_action_for("knobs", event.index):
                return
            self.knob_pressed.emit(event.index)

    def _button(self, index: int) -> dict:
        scenes = (self._config or {}).get("scenes", [])
        if self._current_scene >= len(scenes):
            return {}
        return next((b for b in scenes[self._current_scene].get("buttons", [])
                     if b.get("index") == index), {}) or {}

    def _on_long_timeout(self):
        for idx, held in self._held.items():
            if not held["fired"]:
                held["fired"] = True
                log(f"HID ▶ langer Druck  index={idx}")
                long_action = self._button(idx).get("long_action") or {}
                if not self._navigate(long_action.get("type", ""), long_action.get("name", "")):
                    self.button_long_pressed.emit(idx)

    # ── Dynamische Tasten (1-s-Tick, Main-Thread) ─────────────────────────────

    def refresh_dynamic(self):
        """Lädt Tasten neu, deren Anzeige sich geändert hat (Status, Timer, Umschalter, Mikrofon)."""
        runtime.tick()
        if not self._connected or not self._device or not self._config:
            return
        scenes = self._config.get("scenes", [])
        si = self._current_scene
        if si >= len(scenes):
            return
        changed = []
        for btn in scenes[si].get("buttons", []):
            k = runtime.key(si, btn.get("index"), self._key)
            sig = runtime.signature(btn, k)
            if sig is None:
                continue
            if self._dyn_sig.get(btn["index"]) != sig:
                self._dyn_sig[btn["index"]] = sig
                changed.append((btn, k))
        if any(str(z.get("live", "")).startswith(("talent_", "tailcam:")) for z in scenes[si].get("strip", [])):
            self._update_live_strip()      # Talent-Anzeigen sekündlich statt alle 2 s
        if not changed:
            return
        try:
            p = self._profile
            for btn, k in changed:
                jpeg = runtime.render(btn, k, p.icon_size, p.icon_rotation)
                if jpeg:
                    self._device.set_button_image(btn["index"], jpeg)
            self._device.finalize_display()
        except Exception as e:
            self._on_hid_error(e)

    @property
    def current_scene(self) -> int:
        return self._current_scene

    def _navigate(self, atype: str, name: str = "") -> bool:
        """Führt scene_prev / scene_home / scene_next aus. True, wenn atype ein Szenenwechsel war."""
        n = len((self._config or {}).get("scenes", []))
        if n == 0 or atype not in ("scene_prev", "scene_home", "scene_next", "scene_goto"):
            return False
        if atype == "scene_goto":
            index = next((i for i, s in enumerate(self._config["scenes"]) if s.get("name") == name), None)
            if index is None:
                return False
            self._current_scene = index
        elif atype == "scene_prev":
            self._current_scene = self._step(-1)
        elif atype == "scene_home":
            self._current_scene = self._visible()[0]
        else:
            self._current_scene = self._step(1)
        self._start_render(self._current_scene)
        self.scene_changed.emit(self._current_scene)
        return True

    def _visible(self) -> list:
        """Indizes der nicht ausgeblendeten Seiten (alle, wenn keine sichtbar wäre)."""
        scenes = (self._config or {}).get("scenes", [])
        shown = [i for i, s in enumerate(scenes) if not s.get("hidden")]
        return shown or list(range(len(scenes)))

    def _step(self, delta: int) -> int:
        """Nächste (+1) bzw. vorherige (−1) sichtbare Seite, auch von einer ausgeblendeten Seite aus."""
        order, cur = self._visible(), self._current_scene
        if cur in order:
            return order[(order.index(cur) + delta) % len(order)]
        if delta > 0:
            return next((i for i in order if i > cur), order[0])
        return next((i for i in reversed(order) if i < cur), order[-1])

    def _scroll_scenes(self, knob_index: int, direction: int) -> bool:
        """Regler mit Aktion "scene_scroll": rechts = nächste, links = vorherige Seite."""
        scenes = (self._config or {}).get("scenes", [])
        if self._current_scene >= len(scenes):
            return False
        knob = next((k for k in scenes[self._current_scene].get("knobs", [])
                     if k.get("index") == knob_index), None)
        if not knob or (knob.get("action") or {}).get("type") != "scene_scroll":
            return False
        return self._navigate("scene_next" if direction > 0 else "scene_prev")

    def _scene_action_for(self, kind: str, index: int) -> bool:
        """
        Prüft, ob die Taste (kind="buttons") bzw. der Regler-Druck (kind="knobs") einen Szenenwechsel
        auslöst, und führt ihn aus. Regler verwenden dafür press_action, Tasten action.
        """
        scenes = (self._config or {}).get("scenes", [])
        if self._current_scene >= len(scenes):
            return False
        item = next((i for i in scenes[self._current_scene].get(kind, []) if i.get("index") == index), None)
        if not item:
            return False
        action = item.get("press_action") if kind == "knobs" else item.get("action")
        return bool(action) and self._navigate(action.get("type", ""), action.get("name", ""))

    # ── Async Icon-Rendering ───────────────────────────────────────────────────

    def _start_render(self, scene_index: int):
        """
        Startet einen daemon-Thread, der Icons mit Pillow rendert (kein IOKit!).
        Das Ergebnis wird in _render_queue gelegt; _tick() führt den Upload durch.
        """
        cfg.set_active_scene(scene_index, self._key)
        self._config = cfg.dev(self._key)
        scenes = self._config.get("scenes", [])
        if scene_index >= len(scenes):
            return
        self._current_scene = scene_index

        # Generationszähler: veraltete Renders werden in _tick() verworfen
        self._render_gen += 1
        gen = self._render_gen
        buttons = list(scenes[scene_index].get("buttons", []))
        zones   = list(scenes[scene_index].get("strip", [])) if self._profile.strip_zones else []
        self._dyn_sig = {}   # dynamische Tasten danach einmal frisch nachziehen
        render_q = self._render_queue
        profile  = self._profile
        dev_key  = self._key

        def _render_worker():
            """Rein in Pillow — kein HIDAPI, kein Quartz, thread-sicher."""
            rendered = []
            for btn in buttons:
                try:
                    jpeg = _render_icon(btn, profile, scene_index, dev_key)
                except Exception:
                    try:
                        jpeg = make_icon(btn.get("label", ""), size=profile.icon_size,
                                         rotation=profile.icon_rotation)
                    except Exception:
                        jpeg = b""
                rendered.append((btn["index"], jpeg))
            strip_jpeg = None
            if zones:
                try:
                    strip_jpeg = make_strip_image([strip_content(z) for z in zones])
                except Exception:
                    strip_jpeg = None
            render_q.put((gen, scene_index, rendered, strip_jpeg))

        t = threading.Thread(target=_render_worker, daemon=True, name="IconRender")
        t.start()


class HIDManager(QObject):
    """
    Findet alle angeschlossenen Geräte und betreibt je Gerät eine DeviceSession.
    Signale tragen den Geräteschlüssel (config["devices"]) als erstes Argument.
    Methoden ohne `key` wirken auf das Gerät, das die Oberfläche bearbeitet (cfg.edit_key()).
    """
    button_pressed        = Signal(str, int)
    scene_changed         = Signal(str, int)
    knob_turned           = Signal(str, int, int)
    knob_pressed          = Signal(str, int)
    strip_tapped          = Signal(str, int)
    button_long_pressed   = Signal(str, int)
    connected             = Signal(str)
    disconnected          = Signal(str)
    status_message        = Signal(str)
    open_config_requested = Signal()
    device_changed        = Signal(str)      # Profil-ID des jetzt bearbeiteten Geräts

    SCAN_INTERVAL = 2000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sessions: dict[str, DeviceSession] = {}
        self._failed: set = set()        # Geräte, deren Öffnen scheiterte (Meldung nur einmal)
        self._running = False
        self._paused = False
        self._last_seen = None
        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(self.SCAN_INTERVAL)
        self._scan_timer.timeout.connect(self._scan)

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self):
        self._running = True
        self._scan_timer.start()
        QTimer.singleShot(0, self._scan)

    def stop(self):
        self._running = False
        self._scan_timer.stop()
        for key in list(self._sessions):
            self._drop(key, emit=False)

    def wait(self, msecs: int = 2000):
        """Kompatibilitäts-Stub (kein Background-Thread)."""
        pass

    def pause_polling(self):
        """Tray-Menü offen: weder lesen noch suchen (NSMenu + HIDAPI → SIGBUS)."""
        self._paused = True
        self._scan_timer.stop()
        for s in self._sessions.values():
            s.pause_polling()

    def resume_polling(self):
        self._paused = False
        if self._running:
            self._scan_timer.start()
        for s in self._sessions.values():
            s.resume_polling()

    # ── Geräte finden ──────────────────────────────────────────────────────────

    def _scan(self):
        if not self._running or self._paused:
            return
        try:
            found = devices.detect_all()
        except Exception as e:
            log(f"HID ✗ Suche: {e}")
            return
        seen = tuple(sorted(d.key for d in found))
        if seen != self._last_seen:
            self._last_seen = seen
            if not found:
                self.status_message.emit("Kein Gerät gefunden")
        new_keys = []
        for d in found:
            if d.key in self._sessions:
                continue
            key = cfg.claim_device(d.key, d.profile.id)
            session = DeviceSession(key, d.path, self)
            name = cfg.display_name(key)
            if not session.connect_device():
                session.deleteLater()
                if key not in self._failed:
                    self._failed.add(key)
                    self.status_message.emit(f"{name}: Verbindungsfehler: {session.connect_error}")
                    log(f"HID ✗ {name} lässt sich nicht öffnen: {session.connect_error}")
                continue
            self._failed.discard(key)
            self._wire(session)
            self._sessions[key] = session
            log(f"HID ▶ {name} verbunden ({key})")
            self.status_message.emit(f"{name} verbunden")
            self.connected.emit(key)
            new_keys.append(key)
        # Erst nach dem ganzen Scan: ist das bearbeitete Gerät nicht angeschlossen,
        # das erste neu verbundene bearbeiten
        if new_keys and cfg.edit_key() not in self._sessions:
            cfg.set_edit_device(new_keys[0])
            self.device_changed.emit(cfg.profile(new_keys[0]).id)

    def _wire(self, s: DeviceSession):
        k = s.key
        s.button_pressed.connect(lambda i: self.button_pressed.emit(k, i))
        s.scene_changed.connect(lambda i: self.scene_changed.emit(k, i))
        s.knob_turned.connect(lambda i, d: self.knob_turned.emit(k, i, d))
        s.knob_pressed.connect(lambda i: self.knob_pressed.emit(k, i))
        s.strip_tapped.connect(lambda i: self.strip_tapped.emit(k, i))
        s.button_long_pressed.connect(lambda i: self.button_long_pressed.emit(k, i))
        s.status_message.connect(self.status_message)
        s.open_config_requested.connect(self.open_config_requested)
        s.lost.connect(lambda: QTimer.singleShot(0, lambda: self._drop(k)))

    def _drop(self, key: str, emit: bool = True):
        s = self._sessions.pop(key, None)
        if s is None:
            return
        s.stop()
        s.deleteLater()
        self._last_seen = None
        if emit:
            self.disconnected.emit(key)

    # ── Abfragen ───────────────────────────────────────────────────────────────

    def connected_keys(self) -> list:
        return list(self._sessions)

    def is_connected(self, key: str = None) -> bool:
        return (key or cfg.edit_key()) in self._sessions

    def current_scene(self, key: str = None):
        s = self._sessions.get(key or cfg.edit_key())
        return s.current_scene if s else None

    # ── UI → Gerät ─────────────────────────────────────────────────────────────

    def upload_scene_now(self, scene_index: int, key: str = None):
        key = key or cfg.edit_key()
        s = self._sessions.get(key)
        if s:
            s.upload_scene_now(scene_index)
        else:
            cfg.set_active_scene(scene_index, key)   # offline: nur merken

    def set_brightness_now(self, value: int, key: str = None):
        s = self._sessions.get(key or cfg.edit_key())
        if s:
            s.set_brightness_now(value)

    def refresh_dynamic(self, key: str = None):
        for k, s in list(self._sessions.items()):
            if key is None or k == key:
                s.refresh_dynamic()

    def edit_device(self, key: str):
        """Oberfläche bearbeitet ab jetzt `key` (die Geräte laufen alle weiter)."""
        if key == cfg.edit_key():
            return
        cfg.set_edit_device(key)
        self.device_changed.emit(cfg.profile(key).id)

    def set_device_mode(self, mode: str):
        """
        Übergang bis zur Geräteliste (Schritt 5): Modellknopf im Hauptfenster wählt das bearbeitete
        Gerät. Bevorzugt ein angeschlossenes Gerät des Modells, sonst ein bekanntes (offline bearbeiten).
        """
        if mode == devices.MODE_AUTO:
            return
        key = next((k for k in self._sessions if cfg.profile(k).id == mode), None) \
            or cfg.find_device(mode) or cfg.claim_device(cfg._placeholder(mode), mode)
        self.edit_device(key)


_STRIP_ACTION_NAMES = {
    "scene_next": "Nächste Seite", "scene_prev": "Vorherige Seite", "scene_home": "Erste Seite",
    "open_config": "Einstellungen", "dante_voice_toggle": "Voice Control",
}


def strip_content(zone: dict):
    """Inhalt einer Zone fürs Bild: Live-Wert (Tupel) oder Beschriftung (Text)."""
    kind = zone.get("live")
    if kind and kind.startswith(("tailcam:", "talent_")):
        import builtin_plugins
        if not builtin_plugins.active(kind.split(":")[0].split("_")[0]):
            return strip_label(zone)
    if kind and kind.startswith("tailcam:"):
        import tailcam
        _, what, name = kind.split(":", 2)
        return tailcam.get().strip(name, what)
    if kind and kind.startswith("talent_"):
        import talent
        talent.get().poll()
        return talent.get().strip(kind)
    if kind:
        try:
            import livedata
            d = livedata.details(kind)
            if d:
                title, value, frac, sub = d
                color = livedata.COLORS.get(kind, (90, 200, 250))
                return (title, value, frac, sub, tuple(livedata.history(kind)), color)
        except Exception:
            pass
    return strip_label(zone)


def strip_label(zone: dict) -> str:
    """Beschriftung einer Touch-Zone: eigener Text, sonst aus der Aktion abgeleitet."""
    label = (zone.get("label") or "").strip()
    if label:
        return label
    action = zone.get("action") or {}
    atype = action.get("type", "")
    if atype == "open_app":
        return action.get("name", "")
    return _STRIP_ACTION_NAMES.get(atype, "")


# ── Icon-Rendering (nur Pillow — kein IOKit/Quartz) ───────────────────────────

# Im Bundle zeigt sys._MEIPASS auf die extrahierten Ressourcen (assets/ liegt dort).
# In der Entwicklung: zwei Ebenen hoch vom app/-Verzeichnis.
if getattr(sys, "frozen", False):
    BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def _render_icon(btn: dict, profile: "devices.DeviceProfile", scene_index: int, dev_key: str) -> bytes:
    size, rot = profile.icon_size, profile.icon_rotation
    dyn = runtime.render(btn, runtime.key(scene_index, btn.get("index"), dev_key), size, rot)
    if dyn:
        return dyn
    icon  = btn.get("icon") or {}
    itype = icon.get("type", "text")
    label = btn.get("label", "")
    try:
        if itype == "app":
            return load_app_icon(icon["path"], size=size, rotation=rot)
        elif itype == "file":
            path = icon["path"]
            if not os.path.isabs(path):
                path = os.path.join(BASE_DIR, path)
            return load_app_icon(path, size=size, rotation=rot)
        elif itype == "emoji":
            return make_icon(label, icon.get("emoji", ""), tuple(icon.get("bg", [30, 30, 40])),
                             size=size, rotation=rot)
        elif itype == "dante_status":
            # Status-basiertes Icon für Dante Voice Control
            from actions import _dante_monitor
            from icons import make_dante_status_icon
            status = _dante_monitor.get_status()
            return make_dante_status_icon(status, size=size, rotation=rot)
        else:
            return make_icon(label, bg=tuple(icon.get("bg", [30, 30, 40])), size=size, rotation=rot)
    except Exception:
        return make_icon(label, size=size, rotation=rot)


# ── Aktionen (werden von menu_bar.py auf dem Main-Thread ausgeführt) ──────────

def _run_action(action: dict):
    if not action:
        return
    atype = action.get("type")
    log(f"ACTION ▶ type={atype!r}  data={action}")
    if runtime.run_extra(action, _run_action):
        return
    if atype == "open_app":
        name = action.get("name", "")
        path = action.get("path")
        if path and os.path.exists(path):
            actions.open_app_by_path(path)
        else:
            actions.open_app(name)
    elif atype == "open_url":
        actions.open_url(action.get("url", ""))
    elif atype == "shortcut":
        actions.send_shortcut(action.get("keys", ""))
    elif atype == "shell":
        import subprocess
        subprocess.Popen(action.get("command", ""), shell=True)
    elif atype == "dante_voice_toggle":
        try:
            result = actions.dante_voice_toggle()
            log(f"dante_voice ▶ {result}")
        except Exception as e:
            log(f"dante_voice ✗ FEHLER: {e}")
            print(f"[dante_voice_toggle] Fehler: {e}")
    elif atype == "dante_route":
        dante_cfg = cfg.get().get("dante", {})
        # Backward-Compat: altes Single-Route-Format → routes-Liste
        if "routes" in action:
            routes = action["routes"]
        else:
            routes = [{
                "rx_device":  action.get("rx_device", ""),
                "rx_channel": action.get("rx_channel", 1),
                "tx_device":  action.get("tx_device", ""),
                "tx_channel": action.get("tx_channel", ""),
            }]
        try:
            result = actions.dante_route(
                routes=routes,
                host=dante_cfg.get("host", ""),
                api_key=dante_cfg.get("api_key", ""),
            )
            log(f"dante_route ▶ {result}")
        except Exception as e:
            log(f"dante_route ▶ FEHLER: {e}")
            print(f"[dante_route] Fehler: {e}")


def _run_knob_action(action: dict, direction: int):
    if not action:
        return
    atype = action.get("type")
    log(f"KNOB_ACTION ▶ type={atype!r}  dir={direction:+d}")
    if atype in ("talent", "tailcam"):
        import builtin_plugins
        if not builtin_plugins.active(atype):
            return
    if atype == "tailcam":
        import tailcam
        tailcam.get().turn(action.get("cam", ""), action.get("axis", "ev"), direction)
    elif atype == "talent":
        import talent
        talent.get().turn(action.get("axis", "pan"), direction, action.get("channel"))
    elif atype == "volume":
        actions.MediaVolumeKnob().turn(direction)
    elif atype == "brightness":
        actions.MediaBrightnessKnob().turn(direction)
    elif atype == "shortcut_turn":
        key = action.get("key_cw") if direction > 0 else action.get("key_ccw")
        if key:
            actions.send_shortcut(key)
    elif atype == "scroll":
        actions.scroll(
            direction,
            axis=action.get("axis", "vertical"),
            speed=action.get("speed", 3),
        )
