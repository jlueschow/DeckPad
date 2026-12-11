"""
Einstellungsfenster (⌘,): Allgemein, Gerät, Überwachung, Dante DDM, Home Assistant, Info.

Netzwerktests laufen in Threads und melden sich per Signal im Main-Thread zurück.
"""

import os
import threading

from PySide6.QtWidgets import (
    QDialog, QWidget, QHBoxLayout, QVBoxLayout, QListWidget, QListWidgetItem, QStackedWidget,
    QLabel, QGroupBox, QFormLayout, QComboBox, QCheckBox, QSlider, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QSpinBox, QMessageBox,
    QScrollArea, QFrame,
)
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QFont, QColor

import devices
from config.config_manager import cfg
from app.styles import C


class _Bridge(QObject):
    """Ergebnis aus einem Worker-Thread in den Main-Thread bringen."""
    done = Signal(str, bool, str)   # (Bereich, ok, Text)


def _page(title: str, lead: str = ""):
    """Seite mit Titel, Einleitung und Scrollbereich. Gibt (Seite, Inhalts-Layout) zurück."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    body = QWidget()
    scroll.setWidget(body)
    lay = QVBoxLayout(body)
    lay.setContentsMargins(28, 22, 28, 22)
    lay.setSpacing(14)
    t = QLabel(title)
    t.setObjectName("PageTitle")
    lay.addWidget(t)
    if lead:
        l = QLabel(lead)
        l.setObjectName("Subtitle")
        l.setWordWrap(True)
        lay.addWidget(l)
    return scroll, lay


def _form(grp: QGroupBox) -> QFormLayout:
    fl = QFormLayout(grp)
    fl.setContentsMargins(16, 16, 16, 16)
    fl.setSpacing(10)
    fl.setHorizontalSpacing(18)
    fl.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return fl


class PreferencesWindow(QDialog):
    brightness_changed  = Signal(int)
    device_mode_changed = Signal(str)

    PAGES = ["Allgemein", "Gerät", "Überwachung", "Dante DDM", "Home Assistant", "Kameras", "Plugins", "Info"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Einstellungen")
        self.resize(900, 640)
        self._bridge = _Bridge()
        self._bridge.done.connect(self._on_test_done)
        self._hid_thread = None

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._nav = QListWidget()
        self._nav.setObjectName("PrefNav")
        self._nav.setFixedWidth(200)
        for name in self.PAGES:
            self._nav.addItem(QListWidgetItem(name))
        root.addWidget(self._nav)

        self._stack = QStackedWidget()
        root.addWidget(self._stack, 1)
        self._stack.addWidget(self._general_page())
        self._stack.addWidget(self._device_page())
        self._stack.addWidget(self._monitor_page())
        self._stack.addWidget(self._dante_page())
        self._stack.addWidget(self._ha_page())
        self._stack.addWidget(self._cam_page())
        self._stack.addWidget(self._plugins_page())
        self._stack.addWidget(self._info_page())
        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._nav.setCurrentRow(0)

        import monitoring
        monitoring.get().updated.connect(self._on_monitor_updated)

    def set_hid_thread(self, t):
        self._hid_thread = t

    def show_page(self, name: str):
        if name in self.PAGES:
            self._nav.setCurrentRow(self.PAGES.index(name))

    # ── Allgemein ──────────────────────────────────────────────────────────────

    def _general_page(self):
        page, lay = _page("Allgemein")
        from app.styles import THEME_CHOICES
        look = QGroupBox("Darstellung")
        fl = _form(look)
        self._theme_combo = QComboBox()
        for key, name in THEME_CHOICES:
            self._theme_combo.addItem(name, key)
        self._theme_combo.setCurrentIndex(
            max(0, self._theme_combo.findData(cfg.get().get("theme", "system"))))
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        fl.addRow("Erscheinungsbild:", self._theme_combo)
        lay.addWidget(look)

        auto = QGroupBox("Start")
        al = QVBoxLayout(auto)
        al.setContentsMargins(16, 16, 16, 16)
        self._autostart_cb = QCheckBox("DeckPad beim Anmelden automatisch starten")
        try:
            import autostart as _as
            self._autostart_cb.setChecked(_as.is_enabled())
        except Exception:
            self._autostart_cb.setEnabled(False)
        self._autostart_cb.toggled.connect(self._on_autostart_toggled)
        al.addWidget(self._autostart_cb)
        lay.addWidget(auto)
        lay.addStretch()
        return page

    def _on_theme_changed(self, _idx):
        from PySide6.QtWidgets import QApplication
        from app.styles import apply_theme
        mode = self._theme_combo.currentData()
        cfg.set_theme(mode)
        apply_theme(QApplication.instance(), mode)

    def sync_theme(self):
        self._theme_combo.blockSignals(True)
        self._theme_combo.setCurrentIndex(
            max(0, self._theme_combo.findData(cfg.get().get("theme", "system"))))
        self._theme_combo.blockSignals(False)

    def _on_autostart_toggled(self, checked: bool):
        try:
            import autostart as _as
            ok = _as.enable() if checked else _as.disable()
        except Exception:
            ok = False
        if not ok:
            self._autostart_cb.blockSignals(True)
            self._autostart_cb.setChecked(not checked)
            self._autostart_cb.blockSignals(False)
            QMessageBox.warning(self, "Autostart", "Autostart konnte nicht geändert werden.")

    # ── Gerät ──────────────────────────────────────────────────────────────────

    def _device_page(self):
        page, lay = _page("Gerät")
        grp = QGroupBox("Modell")
        fl = _form(grp)
        self._dev_mode_combo = QComboBox()
        self._dev_mode_combo.addItem("Automatisch erkennen", devices.MODE_AUTO)
        for p in devices.PROFILES.values():
            self._dev_mode_combo.addItem(p.name, p.id)
        self._dev_mode_combo.setCurrentIndex(
            max(0, self._dev_mode_combo.findData(cfg.get().get("device_mode", devices.MODE_AUTO))))
        self._dev_mode_combo.currentIndexChanged.connect(
            lambda _i: self.device_mode_changed.emit(self._dev_mode_combo.currentData()))
        self._dev_name_lbl = QLabel(cfg.display_name())
        self._dev_conn_lbl = QLabel("—")
        fl.addRow("Modellwahl:", self._dev_mode_combo)
        fl.addRow("Bearbeitetes Gerät:", self._dev_name_lbl)
        fl.addRow("Status:", self._dev_conn_lbl)
        lay.addWidget(grp)

        disp = QGroupBox("Display")
        dl = _form(disp)
        row = QHBoxLayout()
        self._bright = QSlider(Qt.Orientation.Horizontal)
        self._bright.setRange(0, 100)
        self._bright.setValue(cfg.dev().get("brightness", 80))
        self._bright_lbl = QLabel(f"{self._bright.value()} %")
        self._bright_lbl.setFixedWidth(48)
        self._bright.valueChanged.connect(self._on_brightness)
        row.addWidget(self._bright, 1)
        row.addWidget(self._bright_lbl)
        dl.addRow("Helligkeit:", row)
        lay.addWidget(disp)
        lay.addStretch()
        return page

    def _on_brightness(self, v: int):
        self._bright_lbl.setText(f"{v} %")
        cfg.set_brightness(v)
        self.brightness_changed.emit(v)

    def on_device_changed(self, profile_id: str):
        self._dev_name_lbl.setText(cfg.display_name())
        self._bright.blockSignals(True)
        self._bright.setValue(cfg.dev().get("brightness", 80))
        self._bright_lbl.setText(f"{self._bright.value()} %")
        self._bright.blockSignals(False)

    def update_device_status(self, connected: bool, message: str = ""):
        self._dev_conn_lbl.setText("Verbunden" if connected else f"Nicht verbunden {message}".strip())

    # ── Überwachung ────────────────────────────────────────────────────────────

    def _monitor_page(self):
        import monitoring
        page, lay = _page(
            "Überwachung",
            "Geräte und Dienste, die DeckPad im Hintergrund prüft. Jede Taste (Icon „Status aus "
            "Überwachung“) und jede Zone der Touch-Leiste kann einen dieser Einträge anzeigen.")

        self._mon_table = QTableWidget(0, 5)
        self._mon_table.setHorizontalHeaderLabels(["Name", "Adresse / Befehl", "Prüfung", "Status", "Intervall"])
        self._mon_table.verticalHeader().setVisible(False)
        self._mon_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._mon_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._mon_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._mon_table.setShowGrid(False)
        self._mon_table.setMinimumHeight(190)
        hh = self._mon_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for c in (2, 3, 4):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        self._mon_table.itemSelectionChanged.connect(self._on_mon_selected)
        lay.addWidget(self._mon_table)

        btns = QHBoxLayout()
        add = QPushButton("+ Eintrag")
        add.setObjectName("GhostButton")
        add.clicked.connect(lambda: self._mon_add("ping"))
        ddm = QPushButton("Dante-Geräte (DDM) hinzufügen")
        ddm.setObjectName("GhostButton")
        ddm.clicked.connect(lambda: self._mon_add("ddm"))
        self._mon_del = QPushButton("Entfernen")
        self._mon_del.setObjectName("DangerButton")
        self._mon_del.clicked.connect(self._mon_remove)
        check = QPushButton("Jetzt alle prüfen")
        check.setObjectName("GhostButton")
        check.clicked.connect(lambda: monitoring.get().check_now())
        btns.addWidget(add)
        btns.addWidget(ddm)
        btns.addStretch()
        btns.addWidget(check)
        btns.addWidget(self._mon_del)
        lay.addLayout(btns)

        # Formular für den gewählten Eintrag
        self._mon_form_grp = QGroupBox("Eintrag")
        f = _form(self._mon_form_grp)
        self._mf_name = QLineEdit(); self._mf_name.setPlaceholderText("z. B. DDM Server")
        self._mf_type = QComboBox()
        for k, n in monitoring.SOURCE_TYPES:
            self._mf_type.addItem(n, k)
        self._mf_target = QLineEdit()
        self._mf_interval = QSpinBox(); self._mf_interval.setRange(0, 3600); self._mf_interval.setSuffix(" s")
        self._mf_interval.setSpecialValueText("nur auf Knopfdruck")
        self._mf_network = QLineEdit()
        self._mf_network.setPlaceholderText("leer = immer prüfen, z. B. 172.17. oder 192.168.178.")
        self._mf_timeout = QSpinBox(); self._mf_timeout.setRange(5, 300); self._mf_timeout.setSuffix(" s")
        thr = QHBoxLayout()
        self._mf_warn = QSpinBox(); self._mf_warn.setRange(1, 60000); self._mf_warn.setSuffix(" ms")
        self._mf_bad = QSpinBox(); self._mf_bad.setRange(1, 60000); self._mf_bad.setSuffix(" ms")
        thr.addWidget(QLabel("gelb ab"))
        thr.addWidget(self._mf_warn)
        thr.addWidget(QLabel("rot ab"))
        thr.addWidget(self._mf_bad)
        thr.addStretch()
        self._mf_thr_w = QWidget(); self._mf_thr_w.setLayout(thr)
        self._mf_fails = QSpinBox(); self._mf_fails.setRange(1, 20); self._mf_fails.setSuffix(" Fehlversuche")
        self._mf_iface = QComboBox()
        self._mf_iface.setEditable(True)
        try:
            import psutil
            self._mf_iface.addItems(sorted(psutil.net_io_counters(pernic=True).keys()))
        except Exception:
            self._mf_iface.addItem("en0")
        self._mf_dir = QComboBox()
        for k, n in (("down", "Empfangen ↓"), ("up", "Senden ↑"), ("both", "Beides")):
            self._mf_dir.addItem(n, k)
        self._mf_notify = QCheckBox("Mitteilung, wenn der Eintrag rot wird")
        self._mf_insecure = QCheckBox("Zertifikat nicht prüfen (eigene Server mit selbst signiertem Zertifikat)")
        self._mf_hint = QLabel()
        self._mf_hint.setObjectName("Hint")
        self._mf_hint.setWordWrap(True)
        f.addRow("Name:", self._mf_name)
        f.addRow("Prüfung:", self._mf_type)
        f.addRow("Ziel:", self._mf_target)
        f.addRow("", self._mf_hint)
        f.addRow("Intervall:", self._mf_interval)
        f.addRow("Nur im Netz:", self._mf_network)
        f.addRow("Zeitlimit:", self._mf_timeout)
        f.addRow("Antwortzeit:", self._mf_thr_w)
        f.addRow("Rot erst nach:", self._mf_fails)
        f.addRow("Schnittstelle:", self._mf_iface)
        f.addRow("Richtung:", self._mf_dir)
        f.addRow("", self._mf_insecure)
        f.addRow("", self._mf_notify)
        self._mf_rows = f
        lay.addWidget(self._mon_form_grp)

        notify = QCheckBox("Mitteilungen der Überwachung insgesamt erlauben")
        notify.setChecked(monitoring.get().config().get("notify", True))
        notify.toggled.connect(self._on_global_notify)
        lay.addWidget(notify)
        lay.addStretch()

        for w in (self._mf_name, self._mf_target, self._mf_network):
            w.editingFinished.connect(self._mon_save_form)
        for w in (self._mf_interval, self._mf_warn, self._mf_bad, self._mf_fails, self._mf_timeout):
            w.valueChanged.connect(self._mon_save_form)
        for w in (self._mf_type, self._mf_dir):
            w.currentIndexChanged.connect(self._mon_save_form)
        self._mf_iface.currentTextChanged.connect(self._mon_save_form)
        self._mf_notify.toggled.connect(self._mon_save_form)
        self._mf_insecure.toggled.connect(self._mon_save_form)
        self._mon_loading = False
        self._mon_reload()
        return page

    _HINTS = {
        "ping": "Hostname oder IP-Adresse, z. B. 192.168.1.10 oder nas.local",
        "http": "URL, z. B. http://ha.local:8123. Rot bei Fehlerantwort oder ohne Antwort.",
        "command": "Shell-Befehl. Erste Ausgabezeile = Wert, zweite = Unterzeile. "
                   "Exit-Code 0 grün, 1 gelb, 3 grau (aus, kein Alarm), sonst rot. Beispiel: ssh mac-studio.local 'tail -1 lauf.log'",
        "throughput": "Misst den Datendurchsatz der gewählten Netzwerkschnittstelle dieses Macs.",
        "ddm": "Optional der Name einer Domain, leer = alle. Zeigt „online/gesamt“; "
               "Zugang wie unter Dante DDM.",
        "ha_state": "Entität, z. B. sensor.solarlog_leistung. Adresse und Token unter Home Assistant.",
    }

    def _mon_reload(self, select_id: str = None):
        import monitoring
        mon = monitoring.get()
        cur = select_id or self._mon_current_id()
        self._mon_table.blockSignals(True)
        self._mon_table.setRowCount(0)
        for s in mon.sources():
            r = self._mon_table.rowCount()
            self._mon_table.insertRow(r)
            name = QTableWidgetItem(s.get("name") or "(ohne Name)")
            name.setData(Qt.ItemDataRole.UserRole, s["id"])
            f = name.font(); f.setBold(True); name.setFont(f)
            self._mon_table.setItem(r, 0, name)
            tgt = s.get("target", "") if s.get("type") != "throughput" else s.get("iface", "")
            self._mon_table.setItem(r, 1, QTableWidgetItem(tgt))
            self._mon_table.setItem(r, 2, QTableWidgetItem(monitoring.TYPE_NAMES.get(s.get("type"), "")))
            self._mon_table.setItem(r, 3, QTableWidgetItem(""))
            iv = int(s.get("interval", 10))
            self._mon_table.setItem(r, 4, QTableWidgetItem(f"{iv} s" if iv > 0 else "Knopfdruck"))
            self._mon_set_status(r, s["id"])
        self._mon_table.blockSignals(False)
        rows = [self._mon_table.item(r, 0).data(Qt.ItemDataRole.UserRole)
                for r in range(self._mon_table.rowCount())]
        if cur in rows:
            self._mon_table.selectRow(rows.index(cur))
        elif rows:
            self._mon_table.selectRow(0)
        self._on_mon_selected()

    def _mon_set_status(self, row: int, sid: str):
        import monitoring
        r = monitoring.get().result(sid)
        item = self._mon_table.item(row, 3)
        if not item:
            return
        sym = {"ok": "●", "warn": "●", "bad": "●"}.get(r.state, "○")
        item.setText(f"{sym}  {r.value}")
        col = {"ok": C["green"], "warn": C["peach"], "bad": C["red"]}.get(r.state, C["overlay1"])
        if r.state == "off":
            item.setText("○  nicht im Netz")
        item.setForeground(QColor(col))

    def _on_monitor_updated(self, sid: str):
        for row in range(self._mon_table.rowCount()):
            it = self._mon_table.item(row, 0)
            if it and it.data(Qt.ItemDataRole.UserRole) == sid:
                self._mon_set_status(row, sid)

    def _mon_current_id(self):
        rows = self._mon_table.selectionModel().selectedRows() if self._mon_table.selectionModel() else []
        if not rows:
            return None
        it = self._mon_table.item(rows[0].row(), 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _on_mon_selected(self):
        import monitoring
        src = monitoring.get().source(self._mon_current_id() or "")
        self._mon_form_grp.setEnabled(src is not None)
        self._mon_del.setEnabled(src is not None)
        if not src:
            return
        self._mon_loading = True
        self._mf_name.setText(src.get("name", ""))
        self._mf_type.setCurrentIndex(max(0, self._mf_type.findData(src.get("type", "ping"))))
        self._mf_target.setText(src.get("target", ""))
        self._mf_interval.setValue(int(src.get("interval", 10)))
        self._mf_network.setText(src.get("network", ""))
        self._mf_timeout.setValue(int(src.get("timeout") or 30))
        self._mf_warn.setValue(int(src.get("warn_ms", 20)))
        self._mf_bad.setValue(int(src.get("bad_ms", 100)))
        self._mf_fails.setValue(int(src.get("fails", 3)))
        self._mf_iface.setCurrentText(src.get("iface", "en0"))
        self._mf_dir.setCurrentIndex(max(0, self._mf_dir.findData(src.get("direction", "down"))))
        self._mf_notify.setChecked(bool(src.get("notify", True)))
        self._mf_insecure.setChecked(bool(src.get("insecure", False)))
        self._mon_loading = False
        self._mon_sync_visibility(src.get("type", "ping"))

    def _mon_sync_visibility(self, stype: str):
        f = self._mf_rows
        show = {
            self._mf_target: stype != "throughput",
            self._mf_thr_w: stype in ("ping", "http"),
            self._mf_iface: stype == "throughput",
            self._mf_dir: stype == "throughput",
            self._mf_insecure: stype == "http",
            self._mf_timeout: stype == "command",
            self._mf_network: stype != "throughput",
        }
        for w, vis in show.items():
            f.setRowVisible(w, vis)
        self._mf_hint.setText(self._HINTS.get(stype, ""))

    def _mon_save_form(self, *_):
        if self._mon_loading:
            return
        import monitoring
        src = monitoring.get().source(self._mon_current_id() or "")
        if not src:
            return
        stype = self._mf_type.currentData()
        src.update({
            "name": self._mf_name.text().strip(), "type": stype,
            "target": self._mf_target.text().strip(), "interval": self._mf_interval.value(),
            "warn_ms": self._mf_warn.value(), "bad_ms": max(self._mf_bad.value(), self._mf_warn.value()),
            "fails": self._mf_fails.value(), "iface": self._mf_iface.currentText().strip() or "en0",
            "direction": self._mf_dir.currentData(), "notify": self._mf_notify.isChecked(),
            "insecure": self._mf_insecure.isChecked(),
            "network": self._mf_network.text().strip(), "timeout": self._mf_timeout.value(),
        })
        cfg.save()
        self._mon_sync_visibility(stype)
        monitoring.get().forget(src["id"])
        if int(src["interval"]) > 0:            # Knopfdruck-Einträge (z. B. Speedtest) nicht auslösen
            monitoring.get().check_now(src["id"])
        row = self._mon_table.currentRow()
        if row >= 0:
            self._mon_table.item(row, 0).setText(src["name"] or "(ohne Name)")
            tgt = src["target"] if stype != "throughput" else src["iface"]
            self._mon_table.item(row, 1).setText(tgt)
            self._mon_table.item(row, 2).setText(monitoring.TYPE_NAMES.get(stype, ""))
            self._mon_table.item(row, 4).setText(f"{src['interval']} s" if src["interval"] > 0 else "Knopfdruck")

    def _mon_add(self, stype: str):
        import monitoring
        src = monitoring.new_source(stype)
        if stype == "ddm":
            src.update({"name": "Dante-Geräte", "interval": 30, "fails": 1})
        monitoring.get().config().setdefault("sources", []).append(src)
        cfg.save()
        self._mon_reload(select_id=src["id"])
        self._mf_name.setFocus()

    def _mon_remove(self):
        import monitoring
        sid = self._mon_current_id()
        src = monitoring.get().source(sid or "")
        if not src:
            return
        used = [sc.get("name") for sc in cfg.dev().get("scenes", [])
                if any((b.get("icon") or {}).get("source") == sid for b in sc.get("buttons", []))
                or any(z.get("live") == f"mon:{sid}" for z in sc.get("strip", []))]
        msg = f"Eintrag „{src.get('name') or src.get('target')}“ entfernen?"
        if used:
            msg += f"\n\nEr wird noch angezeigt auf: {', '.join(used)}. Diese Tasten zeigen dann „Quelle fehlt“."
        if QMessageBox.question(self, "Eintrag entfernen", msg) != QMessageBox.StandardButton.Yes:
            return
        srcs = monitoring.get().config()["sources"]
        srcs[:] = [s for s in srcs if s.get("id") != sid]
        monitoring.get().forget(sid)
        cfg.save()
        self._mon_reload()

    def _on_global_notify(self, on: bool):
        import monitoring
        monitoring.get().config()["notify"] = on
        cfg.save()

    # ── Dante DDM ──────────────────────────────────────────────────────────────

    def _dante_page(self):
        page, lay = _page("Dante DDM",
                          "Zugang zum Dante Domain Manager (offizielle GraphQL-API). Wird für "
                          "Routing-Tasten, „Empfänger trennen“ und die Überwachung der Dante-Geräte genutzt.")
        grp = QGroupBox("Zugang")
        fl = _form(grp)
        d = cfg.get().get("dante", {})
        self._ddm_host = QLineEdit(d.get("host", ""))
        self._ddm_host.setPlaceholderText("http://ddm.example:8000")
        self._ddm_key = QLineEdit(d.get("api_key", ""))
        self._ddm_key.setEchoMode(QLineEdit.EchoMode.Password)
        show = QPushButton("Zeigen")
        show.setObjectName("GhostButton")
        show.setCheckable(True)
        show.toggled.connect(lambda on: (self._ddm_key.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
            show.setText("Verbergen" if on else "Zeigen")))
        krow = QHBoxLayout()
        krow.addWidget(self._ddm_key, 1)
        krow.addWidget(show)
        test = QPushButton("Verbindung testen")
        test.setObjectName("GhostButton")
        test.clicked.connect(self._test_ddm)
        self._ddm_status = QLabel("")
        self._ddm_status.setWordWrap(True)
        trow = QHBoxLayout()
        trow.addWidget(test)
        trow.addWidget(self._ddm_status, 1)
        fl.addRow("Host:", self._ddm_host)
        fl.addRow("API-Key:", krow)
        fl.addRow("", trow)
        hint = QLabel("Der API-Key steht wie bisher in der Konfigurationsdatei. "
                      "Radio-Domains verändert DeckPad nie.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        fl.addRow("", hint)
        self._ddm_host.editingFinished.connect(self._save_ddm)
        self._ddm_key.editingFinished.connect(self._save_ddm)
        lay.addWidget(grp)
        lay.addStretch()
        return page

    def _save_ddm(self):
        d = cfg.get().setdefault("dante", {})
        d["host"] = self._ddm_host.text().strip()
        d["api_key"] = self._ddm_key.text().strip()
        cfg.save()

    def _test_ddm(self):
        self._save_ddm()
        self._set_status(self._ddm_status, None, "Verbinde…")

        def work():
            try:
                from monitoring import ddm_query
                data = ddm_query("{ domains { name devices { name } } }", timeout=6)
                doms = data.get("domains", [])
                n = sum(len(d.get("devices") or []) for d in doms)
                self._bridge.done.emit("ddm", True, f"Verbunden: {len(doms)} Domains, {n} Geräte")
            except Exception as e:
                self._bridge.done.emit("ddm", False, f"Nicht erreichbar: {str(e)[:80]}")
        threading.Thread(target=work, daemon=True).start()

    # ── Home Assistant ─────────────────────────────────────────────────────────

    def _ha_page(self):
        import keychain
        page, lay = _page("Home Assistant",
                          "Für Tasten, die Dienste auslösen (Licht, Szenen …), und für Überwachungs-"
                          "Einträge, die den Zustand einer Entität zeigen.")
        grp = QGroupBox("Zugang")
        fl = _form(grp)
        ha = cfg.get().get("home_assistant", {})
        self._ha_url = QLineEdit(ha.get("url", ""))
        self._ha_url.setPlaceholderText("http://homeassistant.local:8123")
        self._ha_token = QLineEdit(keychain.get_secret("home_assistant_token"))
        self._ha_token.setEchoMode(QLineEdit.EchoMode.Password)
        self._ha_token.setPlaceholderText("Langlebiges Zugriffstoken (Profil → Sicherheit)")
        self._ha_insecure = QCheckBox("Zertifikat nicht prüfen (selbst signiert)")
        self._ha_insecure.setChecked(bool(ha.get("insecure")))
        test = QPushButton("Verbindung testen")
        test.setObjectName("GhostButton")
        test.clicked.connect(self._test_ha)
        self._ha_status = QLabel("")
        self._ha_status.setWordWrap(True)
        trow = QHBoxLayout()
        trow.addWidget(test)
        trow.addWidget(self._ha_status, 1)
        fl.addRow("Adresse:", self._ha_url)
        fl.addRow("Token:", self._ha_token)
        fl.addRow("", self._ha_insecure)
        fl.addRow("", trow)
        hint = QLabel("Das Token liegt im macOS-Schlüsselbund (Eintrag „DeckPad“), nicht in der Konfiguration.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        fl.addRow("", hint)
        self._ha_url.editingFinished.connect(self._save_ha)
        self._ha_token.editingFinished.connect(self._save_ha)
        self._ha_insecure.toggled.connect(self._save_ha)
        lay.addWidget(grp)
        lay.addStretch()
        return page

    def _save_ha(self, *_):
        import keychain
        ha = cfg.get().setdefault("home_assistant", {})
        ha["url"] = self._ha_url.text().strip()
        ha["insecure"] = self._ha_insecure.isChecked()
        cfg.save()
        token = self._ha_token.text().strip()
        if token != keychain.get_secret("home_assistant_token"):
            keychain.set_secret("home_assistant_token", token)

    def _test_ha(self):
        self._save_ha()
        self._set_status(self._ha_status, None, "Verbinde…")
        url = self._ha_url.text().strip().rstrip("/")
        token = self._ha_token.text().strip()
        insecure = self._ha_insecure.isChecked()

        def work():
            try:
                from monitoring import _http_get
                status, ms, body = _http_get(f"{url}/api/", headers={"Authorization": f"Bearer {token}"},
                                             insecure=insecure)
                self._bridge.done.emit("ha", True, f"Verbunden ({ms:.0f} ms)")
            except Exception as e:
                self._bridge.done.emit("ha", False, f"Fehler: {str(e)[:80]}")
        threading.Thread(target=work, daemon=True).start()

    # ── Kameras (OBSBOT Tail 2) ────────────────────────────────────────────────

    def _cam_page(self):
        import keychain, tailcam
        page, lay = _page("Kameras",
                          "Für die Einricht-Seiten der OBSBOT Tail 2: Adresse je Kamera und das gemeinsame "
                          "Passwort der Kamera-Weboberfläche.")
        grp = QGroupBox("Zugang")
        fl = _form(grp)
        hosts = cfg.get().get("tailcams") or {}
        self._cam_hosts = {}
        for name in ("Tail 1", "Tail 2", "Tail 3"):
            edit = QLineEdit(hosts.get(name, ""))
            edit.setPlaceholderText("IP-Adresse der Kamera")
            edit.editingFinished.connect(self._save_cams)
            self._cam_hosts[name] = edit
            fl.addRow(f"{name}:", edit)
        self._cam_password = QLineEdit(keychain.get_secret(tailcam.SECRET))
        self._cam_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._cam_password.editingFinished.connect(self._save_cams)
        fl.addRow("Passwort:", self._cam_password)
        hint = QLabel("Das Passwort liegt im macOS-Schlüsselbund (Eintrag „DeckPad“), nicht in der "
                      "Konfiguration.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        fl.addRow("", hint)
        lay.addWidget(grp)

        import talentpreview
        live = QGroupBox("Live-Bild auf den Kameratasten (Talent)")
        fl2 = _form(live)
        self._live_on = QCheckBox("Vorschaubild des Talent auf den Tasten zeigen (1 Bild je Sekunde)")
        self._live_on.setChecked(talentpreview.enabled())
        self._live_on.toggled.connect(talentpreview.set_enabled)
        fl2.addRow("", self._live_on)
        self._talent_password = QLineEdit(keychain.get_secret(talentpreview.SECRET))
        self._talent_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._talent_password.editingFinished.connect(self._save_talent)
        fl2.addRow("Talent-Passwort:", self._talent_password)
        hint2 = QLabel("Benutzer „Admin“. Lässt sich auch am Deckpad mit der Taste „Live-Bild“ schalten.")
        hint2.setObjectName("Hint")
        hint2.setWordWrap(True)
        fl2.addRow("", hint2)
        lay.addWidget(live)
        lay.addStretch()
        return page

    def _save_talent(self):
        import keychain, talentpreview
        password = self._talent_password.text()
        if password != keychain.get_secret(talentpreview.SECRET):
            keychain.set_secret(talentpreview.SECRET, password)
            talentpreview.reset()

    def _save_cams(self, *_):
        import keychain, tailcam
        hosts = {n: e.text().strip() for n, e in self._cam_hosts.items() if e.text().strip()}
        password = self._cam_password.text()
        if hosts == (cfg.get().get("tailcams") or {}) and password == keychain.get_secret(tailcam.SECRET):
            return
        cfg.get()["tailcams"] = hosts
        cfg.save()
        keychain.set_secret(tailcam.SECRET, password)
        tailcam.reset()

    # ── Plugins ────────────────────────────────────────────────────────────────

    def _plugins_page(self):
        import plugins_loader
        import builtin_plugins
        page, lay = _page("Plugins",
                          "Eingebaute Plugins gehören zu DeckPad und lassen sich hier abschalten. "
                          "Private Plugins kommen aus dem Ordner „plugins“ in den DeckPad-Nutzerdaten, "
                          "sind nicht Teil des öffentlichen Quellcodes und standardmäßig aus.")
        for pid, name, desc, on in builtin_plugins.listing():
            grp = QGroupBox(f"{name} (eingebaut)")
            gl = QVBoxLayout(grp)
            gl.setContentsMargins(16, 16, 16, 16)
            cb = QCheckBox("Eingeschaltet")
            cb.setChecked(on)
            cb.toggled.connect(lambda checked, p=pid: builtin_plugins.set_enabled(p, checked))
            d = QLabel(desc + " Ausgeschaltet bleiben vorhandene Tasten gespeichert, tun aber nichts.")
            d.setWordWrap(True)
            gl.addWidget(cb)
            gl.addWidget(d)
            lay.addWidget(grp)
        items = plugins_loader.plugins()
        if not items:
            empty = QLabel("Keine Plugins gefunden.")
            empty.setObjectName("Hint")
            lay.addWidget(empty)
        for pid, name, desc, path, on in items:
            grp = QGroupBox(name)
            gl = QVBoxLayout(grp)
            gl.setContentsMargins(16, 16, 16, 16)
            cb = QCheckBox("Eingeschaltet")
            cb.setChecked(on)
            cb.toggled.connect(lambda checked, p=pid: plugins_loader.set_enabled(p, checked))
            d = QLabel(desc)
            d.setWordWrap(True)
            f = QLabel(path)
            f.setObjectName("Hint")
            f.setWordWrap(True)
            gl.addWidget(cb)
            gl.addWidget(d)
            gl.addWidget(f)
            lay.addWidget(grp)
        folder = QLabel("Ordner: " + plugins_loader.plugin_dirs()[0])
        folder.setObjectName("Hint")
        folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(folder)
        lay.addStretch()
        return page

    # ── Info ───────────────────────────────────────────────────────────────────

    def _info_page(self):
        page, lay = _page("Info")
        grp = QGroupBox("DeckPad")
        fl = _form(grp)
        from config.config_manager import CONFIG_PATH
        fl.addRow("Version:", QLabel("0.2 (Entwicklung)"))
        p = QLabel(CONFIG_PATH)
        p.setObjectName("Hint")
        p.setWordWrap(True)
        p.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fl.addRow("Konfiguration:", p)
        lay.addWidget(grp)
        lay.addStretch()
        return page

    # ── gemeinsam ──────────────────────────────────────────────────────────────

    def _set_status(self, lbl: QLabel, ok, text: str):
        col = C["overlay1"] if ok is None else (C["green"] if ok else C["red"])
        lbl.setStyleSheet(f"color: {col}; font-size: 12px;")
        lbl.setText(text)

    def _on_test_done(self, area: str, ok: bool, text: str):
        self._set_status(self._ddm_status if area == "ddm" else self._ha_status, ok, text)
