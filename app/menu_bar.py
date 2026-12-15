"""
MenuBarApp — macOS Menu-Bar-Icon via QSystemTrayIcon.
Zeigt Szenen-Wechsel, Konfigurations-Öffner und Quit.
Verbindet HIDManager-Signale (ein Gerät oder mehrere) mit ConfigWindow-Updates.

SIGBUS-Schutz:
  Solange das Kontextmenü offen ist DARF weder setContextMenu() noch
  HID-device.read() aufgerufen werden — beides kollidiert mit
  NSEventTrackingRunLoopMode und erzeugt auf macOS einen Bus Error.
  Lösung:
    • _menu_open-Flag: blockiert _rebuild_menu() + HID-Polling
    • menu.aboutToShow / aboutToHide: steuern Flag + HID-Pause
    • _needs_rebuild-Flag: stellt auf, wenn Rebuild während Menü versucht wurde

triggered-nach-aboutToHide (macOS QSystemTrayIcon):
  Auf macOS feuert QMenu.triggered NACH aboutToHide, nicht davor.
  Wird _rebuild_menu() sofort in _on_menu_hidden aufgerufen, werden die
  alten QAction-Objekte per Python-GC zerstört bevor triggered feuern kann
  → Signal geht verloren, Konfigurationsfenster öffnet sich nicht.
  Fix: Rebuild 200 ms verzögern (QTimer.singleShot), damit triggered zuerst
  verarbeitet wird. _show_config prüft daher _menu_open == False.
"""

import sys, os, io
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QApplication, QLabel
from PySide6.QtGui import QIcon, QPixmap, QImage, QColor, QPainter, QFont
from PySide6.QtCore import Qt, QObject, Slot, QTimer

from config.config_manager import cfg
# HIDManager + ConfigWindow werden lazy importiert:
#   hid_thread  → in _start_hid()        (spart ~4s auf langsamem Volume)
#   config_window → in _init_config_window() (spart ~5s auf langsamem Volume)
from app.log_window import show_log_window
from log_sink import log


# ── Tray-Icon erzeugen ─────────────────────────────────────────────────────────

def _make_tray_icon() -> QIcon:
    """
    Erzeugt ein 44×44 Tray-Icon (Retina: 22pt × 2).
    Weißes Knopf-Symbol auf transparentem Grund — sichtbar auf dunkler Menüleiste.
    """
    try:
        from PIL import Image, ImageDraw
        size = 44
        img  = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        cx, cy, r = size // 2, size // 2, size // 2 - 3
        draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=(255,255,255,240), width=3)
        draw.ellipse([cx-4, cy-4, cx+4, cy+4], fill=(255,255,255,220))
        draw.line([cx, cy-r+2, cx, cy-r+8], fill=(255,255,255,200), width=3)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        pm = QPixmap()
        pm.loadFromData(buf.getvalue())
        pm.setDevicePixelRatio(2.0)
        return QIcon(pm)
    except Exception:
        pm = QPixmap(22, 22)
        pm.fill(QColor(255, 255, 255))
        return QIcon(pm)


# ── MenuBarApp ─────────────────────────────────────────────────────────────────

class MenuBarApp(QObject):
    """
    Verbindet QSystemTrayIcon, HIDManager und ConfigWindow.
    Wird einmal in app_main.py instanziiert.
    """

    def __init__(self, app: QApplication):
        super().__init__()
        self._app              = app
        self._config_window    = None
        self._hid_thread       = None
        self._run_action       = None   # wird in _start_hid() gesetzt
        self._run_knob_action  = None
        self._status_text      = "Verbinde…"

        # Kontextmenü-Sicherheit: kein Rebuild / kein HID-Read wenn Menü offen
        self._menu_open      = False
        self._needs_rebuild  = False
        self._pending_show   = False   # Nur noch als Fallback; triggered kommt nach aboutToHide

        self._setup_tray()

        # Überwachung (Ping, HTTP, …) und Timer-Mitteilungen
        import monitoring, runtime
        self._monitor = monitoring.get()
        self._monitor.alert.connect(self._notify)
        self._monitor.state_changed.connect(lambda *_: self._rebuild_menu())
        self._monitor.start()
        # Private Plugins (nur eingeschaltete werden gestartet)
        try:
            import plugins_loader
            plugins_loader.start_enabled()
        except Exception as e:
            log(f"plugin ✗ Laden: {e}")
        runtime.on_timer_done(lambda label: self._notify(f"{label} abgelaufen", "DeckPad-Timer"))

        # Automatischer Seitenwechsel nach aktiver App
        self._auto_prev: dict = {}   # Gerät -> Seite vor dem automatischen Wechsel
        self._auto_scene: dict = {}  # Gerät -> automatisch gewählte Seite
        self._front_app = ""
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(1000)
        self._auto_timer.timeout.connect(self._check_front_app)
        self._auto_timer.start()

        QTimer.singleShot(400, self._init_config_window)
        QTimer.singleShot(800, self._start_hid)

    # ── Tray-Icon ──────────────────────────────────────────────────────────────

    def _setup_tray(self):
        self._tray = QSystemTrayIcon(_make_tray_icon())
        self._tray.setToolTip("DeckPad")
        # Kein activated-Handler: auf macOS zeigt das Icon immer das Kontextmenü.
        # "Konfigurieren…" im Menü ist der korrekte Weg.
        self._tray.setVisible(True)
        self._rebuild_menu()

    def _rebuild_menu(self):
        """
        Baut das Kontextmenü neu auf und setzt es am Tray-Icon.
        DARF NICHT aufgerufen werden solange das Menü offen ist
        (würde NSMenu mid-display ersetzen → SIGBUS).
        """
        if self._menu_open:
            # Rebuild nach Schließen des Menüs nachholen
            self._needs_rebuild = True
            return

        menu   = QMenu()

        # Status-Zeile (nicht anklickbar)
        status_action = menu.addAction(f"⬤  {self._status_text}")
        status_action.setEnabled(False)
        menu.addSeparator()

        # Überwachung: Störungen einzeln, der Rest zusammengefasst
        try:
            rows = self._monitor.summary() if hasattr(self, "_monitor") else []
        except Exception:
            rows = []
        if rows:
            hdr = menu.addAction("Überwachung")
            hdr.setEnabled(False)
            fine = 0
            for name, value, state in rows:
                if state in ("bad", "warn"):
                    sym = "✕" if state == "bad" else "!"
                    a = menu.addAction(f"    {sym}  {name}: {value}")
                    a.triggered.connect(self._show_config)
                else:
                    fine += 1
            if fine:
                a = menu.addAction(f"    ✓  {fine} in Ordnung")
                a.setEnabled(False)
            menu.addSeparator()

        # Seiten je angeschlossenem Gerät (ohne Gerät: das bearbeitete)
        keys = self._device_keys()
        for key in keys:
            if len(keys) > 1:
                hdr = menu.addAction(cfg.display_name(key))
                hdr.setEnabled(False)
            dev = cfg.dev(key)
            active = dev.get("active_scene", 0)
            for i, scene in enumerate(dev.get("scenes", [])):
                if scene.get("hidden") and i != active:
                    continue
                name = scene.get("name", f"Szene {i+1}")
                prefix = "✓  " if i == active else "    "
                a = menu.addAction(f"{prefix}{name}")
                a.triggered.connect(lambda checked, idx=i, k=key: self._switch_scene(idx, k))

        menu.addSeparator()

        # Konfigurieren
        cfg_action = menu.addAction("⚙  Konfigurieren…")
        cfg_action.triggered.connect(self._show_config)

        # Ereignis-Log
        log_action = menu.addAction("☰  Ereignis-Log…")
        log_action.triggered.connect(self._show_log)
        menu.addSeparator()

        # Beenden
        quit_action = menu.addAction("✕  Beenden")
        quit_action.triggered.connect(self._quit)

        # ── Menü-Sichtbarkeit überwachen ──────────────────────────────────────
        # aboutToShow / aboutToHide sind zuverlässig auf macOS (Qt 6).
        menu.aboutToShow.connect(self._on_menu_shown)
        menu.aboutToHide.connect(self._on_menu_hidden)

        self._tray.setContextMenu(menu)
        self._needs_rebuild = False

    def _device_keys(self) -> list:
        keys = self._hid_thread.connected_keys() if self._hid_thread else []
        return keys or [cfg.edit_key()]

    def _status_summary(self) -> str:
        keys = self._hid_thread.connected_keys() if self._hid_thread else []
        if not keys:
            return "Kein Gerät verbunden"
        if len(keys) == 1:
            return f"{cfg.display_name(keys[0])} verbunden"
        return f"{len(keys)} Geräte verbunden"

    def _on_menu_shown(self):
        """Menü wird geöffnet — HID-Polling pausieren und Rebuilds sperren."""
        self._menu_open = True
        if self._hid_thread:
            self._hid_thread.pause_polling()

    def _on_menu_hidden(self):
        """
        Menü geschlossen — HID-Polling fortsetzen, ggf. Menü neu bauen.

        WICHTIG: triggered feuert auf macOS NACH aboutToHide (nicht davor).
        Deshalb darf _rebuild_menu() hier NICHT sofort aufgerufen werden:
        Der sofortige Rebuild ersetzt das QMenu → alte QAction-Objekte werden
        per Python-GC zerstört → triggered kann nicht mehr feuern → Signal weg.
        Fix: Rebuild 200 ms verzögern, damit triggered zuerst verarbeitet wird.
        """
        self._menu_open = False
        if self._hid_thread:
            self._hid_thread.resume_polling()
        if self._needs_rebuild:
            # Verzögerter Rebuild: triggered muss zuerst feuern können
            QTimer.singleShot(200, self._rebuild_menu)
        # Fallback falls triggered ausnahmsweise vor aboutToHide feuert
        if self._pending_show:
            self._pending_show = False
            QTimer.singleShot(50, self._do_raise_config)

    # ── Lazy-Init ──────────────────────────────────────────────────────────────

    def _init_config_window(self):
        from app.config_window import ConfigWindow   # lazy: spart ~5s auf langsamem Volume
        self._config_window = ConfigWindow()
        self._config_window.scene_changed.connect(self._on_scene_changed_from_ui)
        self._config_window.brightness_changed.connect(self._on_brightness_from_ui)
        self._config_window.device_mode_changed.connect(self._on_device_mode_from_ui)
        if self._hid_thread:
            self._config_window.set_hid_thread(self._hid_thread)

    # ── HID-Thread ─────────────────────────────────────────────────────────────

    def _start_hid(self):
        from app.hid_thread import HIDManager, _run_action, _run_knob_action  # lazy
        self._run_action      = _run_action
        self._run_knob_action = _run_knob_action
        self._hid_thread = HIDManager()
        self._hid_thread.connected.connect(self._on_connected)
        self._hid_thread.disconnected.connect(self._on_disconnected)
        self._hid_thread.status_message.connect(self._on_status)
        self._hid_thread.scene_changed.connect(self._on_scene_changed_from_device)
        self._hid_thread.button_pressed.connect(self._on_button_action)
        self._hid_thread.knob_turned.connect(self._on_knob_action)
        self._hid_thread.knob_pressed.connect(self._on_knob_press_action)
        self._hid_thread.strip_tapped.connect(self._on_strip_action)
        self._hid_thread.button_long_pressed.connect(self._on_button_long)
        self._hid_thread.open_config_requested.connect(self._show_config)
        self._hid_thread.device_changed.connect(self._on_device_changed)
        self._hid_thread.start()
        if self._config_window:
            self._config_window.set_hid_thread(self._hid_thread)

    # ── HID-Signale ────────────────────────────────────────────────────────────

    @Slot(str)
    def _on_connected(self, key: str):
        self._status_text = self._status_summary()
        self._rebuild_menu()
        if self._config_window:
            self._config_window.update_device_status(self._hid_thread.is_connected())

    @Slot(str)
    def _on_disconnected(self, key: str):
        self._auto_prev.pop(key, None)
        self._auto_scene.pop(key, None)
        self._status_text = self._status_summary()
        self._rebuild_menu()
        if self._config_window:
            self._config_window.update_device_status(self._hid_thread.is_connected())

    @Slot(str)
    def _on_status(self, msg: str):
        self._status_text = msg
        self._rebuild_menu()   # Sicher: wird übersprungen wenn _menu_open

    @Slot(str, int)
    def _on_scene_changed_from_device(self, key: str, scene_index: int):
        self._rebuild_menu()
        if key == cfg.edit_key() and self._config_window and self._config_window.isVisible():
            self._config_window.select_scene(scene_index)

    @Slot(str, int)
    def _on_button_action(self, key: str, btn_index: int):
        """Main-Thread-Slot — sicher für Quartz/AppKit."""
        config  = cfg.dev(key)
        si      = config.get("active_scene", 0)
        scenes  = config.get("scenes", [])
        if si >= len(scenes):
            return
        buttons = scenes[si].get("buttons", [])
        btn = next((b for b in buttons if b["index"] == btn_index), None)
        if btn and btn.get("action"):
            import runtime
            if btn["action"].get("type") == "open_config":
                self._show_config()
            elif self._run_action and runtime.press(btn, runtime.key(si, btn_index, key), self._run_action):
                if self._hid_thread:
                    self._hid_thread.refresh_dynamic(key)   # neuen Zustand sofort zeigen
            elif self._run_action:
                self._run_action(btn["action"])

    @Slot(str, int)
    def _on_button_long(self, key: str, btn_index: int):
        config = cfg.dev(key)
        si = config.get("active_scene", 0)
        scenes = config.get("scenes", [])
        if si >= len(scenes):
            return
        btn = next((b for b in scenes[si].get("buttons", []) if b["index"] == btn_index), None)
        action = (btn or {}).get("long_action")
        if not action:
            return
        if action.get("type") == "open_config":
            self._show_config()
        elif self._run_action:
            self._run_action(action)
            if self._hid_thread:
                self._hid_thread.refresh_dynamic(key)

    # ── Mitteilungen ───────────────────────────────────────────────────────────

    def _notify(self, title: str, text: str):
        try:
            self._tray.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information, 6000)
        except Exception:
            pass

    # ── Automatischer Seitenwechsel nach aktiver App ───────────────────────────

    def _frontmost_app(self) -> str:
        if sys.platform != "darwin":
            return ""
        try:
            from AppKit import NSWorkspace
            app = NSWorkspace.sharedWorkspace().frontmostApplication()
            return str(app.localizedName()) if app else ""
        except Exception:
            return ""

    def _check_front_app(self):
        name = self._frontmost_app()
        if not name or name == self._front_app or name == "DeckPad":
            return
        self._front_app = name
        for key in self._device_keys():
            self._auto_page(key, name)

    def _auto_page(self, key: str, app_name: str):
        """Seite mit passender auto_app auf diesem Gerät zeigen bzw. danach zurückwechseln."""
        config = cfg.dev(key)
        scenes = config.get("scenes", [])
        active = config.get("active_scene", 0)
        low = app_name.lower()
        target = next((i for i, sc in enumerate(scenes)
                       if not sc.get("hidden") and (sc.get("auto_app") or "").strip().lower() == low), None)
        if target is not None:
            if target != active:
                if key not in self._auto_scene:
                    self._auto_prev[key] = active
                self._auto_scene[key] = target
                log(f"auto ▶ {app_name} aktiv → {cfg.display_name(key)}: Seite {scenes[target].get('name')}")
                self._switch_scene(target, key)
        elif key in self._auto_scene:
            # App verlassen: zurück zur vorherigen Seite, sofern niemand von Hand gewechselt hat
            prev = self._auto_prev.pop(key, None)
            if active == self._auto_scene.pop(key) and prev is not None and prev < len(scenes):
                log(f"auto ▶ {cfg.display_name(key)}: zurück zur vorherigen Seite")
                self._switch_scene(prev, key)

    @Slot(str, int, int)
    def _on_knob_action(self, key: str, knob_index: int, direction: int):
        """Main-Thread-Slot — sicher für Quartz/AppKit."""
        config = cfg.dev(key)
        si     = config.get("active_scene", 0)
        scenes = config.get("scenes", [])
        if si >= len(scenes):
            return
        knobs = scenes[si].get("knobs", [])
        knob  = next((k for k in knobs if k["index"] == knob_index), None)
        if knob and knob.get("action") and self._run_knob_action:
            self._run_knob_action(knob["action"], direction)

    @Slot(str, int)
    def _on_knob_press_action(self, key: str, knob_index: int):
        """Main-Thread-Slot für Knob-Druck — sicher für Quartz/AppKit."""
        log(f"knob ▶ press  index={knob_index}")
        config = cfg.dev(key)
        si     = config.get("active_scene", 0)
        scenes = config.get("scenes", [])
        if si >= len(scenes):
            log(f"knob ▶ press  FEHLER: Szene {si} nicht gefunden")
            return
        knobs = scenes[si].get("knobs", [])
        knob  = next((k for k in knobs if k["index"] == knob_index), None)
        if not knob:
            log(f"knob ▶ press  FEHLER: Knob {knob_index} nicht in Szene {si}")
            return
        press_action = knob.get("press_action")
        log(f"press ▶ action={press_action!r}")
        if not press_action:
            log("press ▶ keine Aktion konfiguriert")
            return
        if press_action.get("type") == "open_config":
            self._show_config()
        else:
            if self._run_action:
                self._run_action(press_action)

    # ── Szenen-Wechsel ─────────────────────────────────────────────────────────

    def _switch_scene(self, idx: int, key: str = None):
        key = key or cfg.edit_key()
        if self._hid_thread:
            self._hid_thread.upload_scene_now(idx, key)
        self._rebuild_menu()
        if key == cfg.edit_key() and self._config_window and self._config_window.isVisible():
            self._config_window.select_scene(idx)

    @Slot(int)
    def _on_scene_changed_from_ui(self, scene_index: int):
        if self._hid_thread:
            self._hid_thread.upload_scene_now(scene_index)
        self._rebuild_menu()

    @Slot(str, int)
    def _on_strip_action(self, key: str, zone: int):
        """Tipp auf die Touch-Leiste (Main-Thread)."""
        config = cfg.dev(key)
        scenes = config.get("scenes", [])
        si = config.get("active_scene", 0)
        if si >= len(scenes):
            return
        item = next((z for z in scenes[si].get("strip", []) if z.get("index") == zone), None)
        if str((item or {}).get("live", "")).startswith("claude"):
            import livedata
            livedata.refresh_limits()          # Tipp auf die Claude-Anzeige: sofort neu abfragen
            log("Claude-Kontingente: Abruf per Tipp")
        action = (item or {}).get("action")
        if not action:
            return
        if action.get("type") == "open_config":
            self._show_config()
        elif self._run_action:
            self._run_action(action)

    @Slot(str)
    def _on_device_changed(self, profile_id: str):
        import devices
        self._tray.setToolTip(f"{devices.get(profile_id).name} Konfiguration")
        if self._config_window:
            self._config_window.on_device_changed(profile_id)
            if self._hid_thread:
                self._config_window.update_device_status(self._hid_thread.is_connected())
        self._rebuild_menu()

    @Slot(str)
    def _on_device_mode_from_ui(self, mode: str):
        if self._hid_thread:
            self._hid_thread.set_device_mode(mode)

    @Slot(int)
    def _on_brightness_from_ui(self, value: int):
        if self._hid_thread:
            self._hid_thread.set_brightness_now(value)

    # ── Fenster ────────────────────────────────────────────────────────────────

    def _show_config(self):
        """
        Konfigurationsfenster anzeigen.

        Auf macOS mit QSystemTrayIcon feuert triggered NACH aboutToHide.
        Deshalb ist _menu_open hier immer False — direkter Timer-Pfad.
        _pending_show bleibt als Fallback für den umgekehrten Fall erhalten.

        Für Aufrufe außerhalb des Menüs (z.B. open_config-Button am Gerät):
        Verhalten identisch — _menu_open ist False → direkter Timer.
        """
        if self._config_window is None:
            self._init_config_window()
            if self._hid_thread:
                self._config_window.set_hid_thread(self._hid_thread)

        if self._menu_open:
            # Fallback: triggered kam ausnahmsweise vor aboutToHide
            self._pending_show = True
        else:
            # Normalfall (macOS): triggered nach aboutToHide → Menü ist schon zu
            QTimer.singleShot(50, self._do_raise_config)

    def _do_raise_config(self):
        """
        Fenster in den Vordergrund holen — NSMenu ist zu diesem Zeitpunkt
        garantiert vollständig geschlossen.

        winId() liefert auf macOS den NSView-Pointer; .window() gibt den
        zugehörigen NSWindow. Kein Titel-Lookup nötig → kein Race-Risiko.
        NSWindowCollectionBehaviorMoveToActiveSpace (2) stellt sicher, dass
        das Fenster nach mehrmaligem Öffnen/Schließen immer auf dem aktuellen
        Space erscheint.
        """
        if not self._config_window:
            return
        self._config_window.show()
        self._config_window.raise_()
        if sys.platform == "darwin":
            try:
                from AppKit import NSApplication
                import objc
                NSWindowCollectionBehaviorMoveToActiveSpace = 2
                nsapp = NSApplication.sharedApplication()
                nsapp.activateIgnoringOtherApps_(True)
                # winId() → NSView-Pointer → NSWindow (direkt, kein Titel-Lookup)
                nsview = objc.objc_object(c_void_p=int(self._config_window.winId()))
                nswin  = nsview.window()
                if nswin is not None:
                    nswin.setCollectionBehavior_(
                        nswin.collectionBehavior() | NSWindowCollectionBehaviorMoveToActiveSpace
                    )
                    nswin.makeKeyAndOrderFront_(None)
            except Exception:
                self._config_window.activateWindow()
        else:
            self._config_window.activateWindow()

    def _show_log(self):
        """Ereignis-Log-Fenster öffnen (oder in den Vordergrund holen)."""
        show_log_window()

    def _quit(self):
        if self._hid_thread:
            self._hid_thread.stop()
            self._hid_thread.wait(2000)
        self._tray.setVisible(False)
        self._app.quit()
