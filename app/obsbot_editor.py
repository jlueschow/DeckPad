"""
Editor des eingebauten Plugins „OBSBOT“ für Tasten, Regler und Leistenzonen.

Alles wird aus Listen gewählt: Bereich (Talent oder Tail), Funktion und, wo nötig, Signal,
Position, Kamera oder Seite. Die Signale liest der Editor live aus dem Talent; ist er nicht
erreichbar, gilt der zuletzt gelesene Stand (config["talent"]["scenes"]).
Beschriftung und Tastenbild setzt der Editor selbst; die Beschriftung bleibt änderbar.
"""

import copy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

import obsbot_plugin as P
from app.editors import request_switch
from config.config_manager import cfg

_KIND_TITLES = {"button": "Taste", "knob": "Regler", "strip": "Leistenzone"}


class ObsbotEditorDialog(QDialog):
    def __init__(self, kind: str, data: dict, parent=None):
        super().__init__(parent)
        self._data = copy.deepcopy(data or {})
        self._orig_kind = kind
        self._kind = "strip" if str(self._data.get("id", "")).startswith("strip_") else kind
        self.result_data = None
        self.switch_to, self.switch_data = None, None
        self._auto_label = ""
        self._loading = True
        num = self._data.get("index") or str(self._data.get("id", "")).replace("strip_", "")
        self._title = f"{_KIND_TITLES.get(self._kind, 'Element')} {num} bearbeiten"
        self.setWindowTitle(self._title)
        self.setMinimumWidth(520)
        self.setModal(True)
        self._setup_ui()
        self._load()
        self._loading = False
        self._update()

    # ── Aufbau ────────────────────────────────────────────────────────────────

    def _setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(14)

        title = QLabel(self._title)
        f = QFont()
        f.setPointSize(14)
        f.setBold(True)
        title.setFont(f)
        root.addWidget(title)
        hint = QLabel("OBSBOT-Plugin. Wähle Bereich und Funktion aus den Listen."
                      + (" Bild und Farbe der Taste setzt DeckPad automatisch."
                         if self._kind == "button" else ""))
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(20)
        grp = QGroupBox("Funktion")
        self._form = QFormLayout(grp)
        self._form.setSpacing(10)
        row.addWidget(grp, 1)

        self._area = QComboBox()
        for key, name in P.AREAS:
            self._area.addItem(name, key)
        self._area.currentIndexChanged.connect(self._on_area)
        self._form.addRow("Bereich:", self._area)

        self._fn = QComboBox()                     # Taste: Funktion · Regler: Drehen · Zone: Anzeige
        self._fn.currentIndexChanged.connect(self._update)
        self._form.addRow({"button": "Funktion:", "knob": "Drehen:", "strip": "Anzeige:"}[self._kind],
                          self._fn)

        self._second = QComboBox()                 # Regler: Drücken · Zone: Tippen
        self._second.currentIndexChanged.connect(self._update)
        if self._kind != "button":
            self._form.addRow("Drücken:" if self._kind == "knob" else "Tippen:", self._second)

        # Signal (Talent)
        self._signal = QComboBox()
        self._signal.setEditable(True)
        self._signal.setMinimumWidth(180)
        self._signal.currentTextChanged.connect(self._update)
        refresh = QPushButton("Neu lesen")
        refresh.setObjectName("GhostButton")
        refresh.setToolTip("Signalliste aus dem Talent lesen")
        refresh.clicked.connect(self._read_signals)
        sig_row = QHBoxLayout()
        sig_row.addWidget(self._signal, 1)
        sig_row.addWidget(refresh)
        self._sig_box = QWidget()
        sig_lay = QVBoxLayout(self._sig_box)
        sig_lay.setContentsMargins(0, 0, 0, 0)
        sig_lay.setSpacing(3)
        sig_lay.addLayout(sig_row)
        self._sig_hint = QLabel("")
        self._sig_hint.setObjectName("Hint")
        sig_lay.addWidget(self._sig_hint)
        self._form.addRow("Signal:", self._sig_box)

        self._n = QSpinBox()
        self._n.setRange(1, 20)
        self._n.valueChanged.connect(self._update)
        self._form.addRow("Position:", self._n)

        self._channel = QComboBox()                # Tonkanal (Kennung als Daten, Name als Text)
        self._channel.setMinimumWidth(180)
        self._channel.currentIndexChanged.connect(self._update)
        reread = QPushButton("Neu lesen")
        reread.setObjectName("GhostButton")
        reread.setToolTip("Tonkanäle aus dem Talent lesen")
        reread.clicked.connect(self._read_channels)
        ch_row = QHBoxLayout()
        ch_row.addWidget(self._channel, 1)
        ch_row.addWidget(reread)
        self._ch_box = QWidget()
        ch_lay = QVBoxLayout(self._ch_box)
        ch_lay.setContentsMargins(0, 0, 0, 0)
        ch_lay.setSpacing(3)
        ch_lay.addLayout(ch_row)
        self._ch_hint = QLabel("")
        self._ch_hint.setObjectName("Hint")
        ch_lay.addWidget(self._ch_hint)
        self._form.addRow("Tonkanal:", self._ch_box)

        self._mode = QComboBox()
        for key, name in P.VFA_MODES:
            self._mode.addItem(name, key)
        self._mode.currentIndexChanged.connect(self._update)
        self._form.addRow("Wirkung:", self._mode)

        self._cam = QComboBox()
        self._cam.addItem("Gewählte Kamera (Taste „Kamera umschalten“)", "")
        for name in (cfg.get().get("tailcams") or {}):
            self._cam.addItem(name, name)
        self._cam.currentIndexChanged.connect(self._update)
        self._form.addRow("Kamera:", self._cam)

        self._opts = {}
        for key, text in P.OPTIONS.items():
            cb = QCheckBox(text)
            cb.toggled.connect(self._update)
            self._opts[key] = cb
            self._form.addRow("", cb)
        self._page = QComboBox()
        for sc in cfg.dev().get("scenes", []):
            self._page.addItem(sc.get("name", ""), sc.get("name", ""))
        self._page.currentIndexChanged.connect(self._update)
        self._form.addRow("Seite:", self._page)

        self._label = QLineEdit()
        self._label.setPlaceholderText("automatisch")
        self._label.textEdited.connect(self._update_preview)
        self._form.addRow("Beschriftung:", self._label)

        if self._kind == "button":
            prev = QVBoxLayout()
            cap = QLabel("Vorschau")
            cap.setObjectName("Hint")
            cap.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            self._preview = QLabel()
            self._preview.setFixedSize(96, 96)
            prev.addWidget(cap)
            prev.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignHCenter)
            prev.addStretch()
            row.addLayout(prev)
        else:
            self._preview = None
        root.addLayout(row)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("Separator")
        root.addWidget(sep)
        btns = QHBoxLayout()
        other = QPushButton("Andere Aktion …")
        other.setObjectName("GhostButton")
        other.setToolTip("Zum allgemeinen Editor wechseln (Tastenkürzel, Apps, Dante …)")
        other.clicked.connect(self._to_generic)
        btns.addWidget(other)
        if self._kind == "button":
            clear = QPushButton("Slot leeren")
            clear.setObjectName("DangerButton")
            clear.clicked.connect(self._clear)
            btns.addWidget(clear)
        btns.addStretch()
        cancel = QPushButton("Abbrechen")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Speichern")
        save.setObjectName("PrimaryButton")
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        root.addLayout(btns)

    # ── Listen ────────────────────────────────────────────────────────────────

    def _area_key(self) -> str:
        return self._area.currentData() or "talent"

    def _fill_lists(self):
        area = self._area_key()
        if self._kind == "button":
            first = [(k[0], k[1]) for k in P.KEYS[area]]
        elif self._kind == "knob":
            first, second = P.AXES[area], P.KNOB_PRESS[area]
        else:
            first, second = P.STRIP_VIEWS[area], P.STRIP_TAPS[area]
        for combo, items in ((self._fn, first),) + (((self._second, second),) if self._kind != "button" else ()):
            combo.blockSignals(True)
            combo.clear()
            for key, name in items:
                combo.addItem(name, key)
            combo.blockSignals(False)

    def _fill_signals(self, current: str = None):
        import talent
        live = list(talent.get().scene_ids)
        conf = cfg.get().setdefault("talent", {})
        if live and live != conf.get("scenes"):
            conf["scenes"] = live
            cfg.save()
        current = self._signal.currentText() if current is None else current
        names = P.signals(live, conf.get("scenes") or [], current)
        self._signal.blockSignals(True)
        self._signal.clear()
        self._signal.addItems(names)
        self._signal.setCurrentText(current or (names[0] if names else ""))
        self._signal.blockSignals(False)
        if live:
            self._sig_hint.setText(f"{len(live)} Signale aus dem Talent gelesen")
        elif names:
            self._sig_hint.setText("Talent gerade nicht erreichbar: letzter bekannter Stand")
        else:
            self._sig_hint.setText("Talent nicht erreichbar. Name des Signals eintippen.")
        self._update()

    def _fill_channels(self, current: str = None):
        import talent
        live = talent.get().channels
        conf = cfg.get().setdefault("talent", {})
        if live:
            stored = [[str(k), v["name"]] for k, v in live.items()]
            if stored != conf.get("channels"):
                conf["channels"] = stored
                cfg.save()
        current = (self._channel.currentData() or "") if current is None else current
        items = P.channels(live, conf.get("channels") or [], current)
        self._channel.blockSignals(True)
        self._channel.clear()
        for ident, name in items:
            self._channel.addItem(f"{name} ({ident})", ident)
        self._select(self._channel, current)
        self._channel.blockSignals(False)
        if live:
            self._ch_hint.setText(f"{len(live)} Tonkanäle aus dem Talent gelesen")
        elif items:
            self._ch_hint.setText("Talent gerade nicht erreichbar: letzter bekannter Stand")
        else:
            self._ch_hint.setText("Talent nicht erreichbar. Kanäle erscheinen, sobald er antwortet.")
        self._update()

    def _read_channels(self):
        import talent
        talent.get().poll(force=True)
        self._ch_hint.setText("Talent wird gefragt …")
        QTimer.singleShot(1500, lambda: self._fill_channels())

    def _channel_name(self) -> str:
        text = self._channel.currentText()
        return text.rsplit(" (", 1)[0] if " (" in text else ""

    def _read_signals(self):
        import talent
        talent.get().poll(force=True)
        self._sig_hint.setText("Talent wird gefragt …")
        QTimer.singleShot(900, lambda: self._fill_signals())

    # ── Laden / Auswahl ───────────────────────────────────────────────────────

    @staticmethod
    def _select(combo: QComboBox, key):
        i = combo.findData(key)
        combo.setCurrentIndex(max(i, 0))

    def _load(self):
        d = self._data
        if self._kind == "button":
            sel = P.parse_button(d)
        elif self._kind == "knob":
            sel = P.parse_knob(d)
        else:
            sel = P.parse_strip(d)
        self._select(self._area, sel["area"])
        self._fill_lists()
        if self._kind == "button":
            self._select(self._fn, sel["cmd"])
            self._n.setValue(int(sel["n"]))
            self._select(self._mode, sel["mode"])
            self._fill_channels(sel["channel"])
            self._read_channels()
            for key, cb in self._opts.items():
                cb.setChecked(key in sel["opts"])
            if sel.get("page"):
                self._select(self._page, sel["page"])
            self._fill_signals(sel["signal"])
            self._read_signals()
        elif self._kind == "knob":
            self._select(self._fn, sel["axis"])
            self._select(self._second, sel["press"])
            self._fill_channels(sel["channel"])
            self._read_channels()
        else:
            self._select(self._fn, sel["view"])
            self._select(self._second, sel["tap"])
            self._fill_channels(sel["channel"])
            self._read_channels()
        self._select(self._cam, sel.get("cam", ""))
        self._auto_label = self._default_label()
        self._label.setText(d.get("label") or "")

    def _on_area(self):
        if self._loading:
            return
        self._fill_lists()
        self._update()

    def _sel(self) -> dict:
        area = self._area_key()
        cam = self._cam.currentData() or ""
        if self._kind == "button":
            return {"area": area, "cmd": self._fn.currentData(), "signal": self._signal.currentText().strip(),
                    "n": self._n.value(), "cam": cam, "mode": self._mode.currentData() or "toggle",
                    "channel": self._channel.currentData() or "", "channel_name": self._channel_name(), "page": self._page.currentData() or "",
                    "opts": {k for k, cb in self._opts.items() if cb.isChecked()}}
        if self._kind == "knob":
            return {"area": area, "axis": self._fn.currentData(), "press": self._second.currentData() or "",
                    "cam": cam, "channel": self._channel.currentData() or "",
                    "channel_name": self._channel_name()}
        return {"area": area, "view": self._fn.currentData(), "tap": self._second.currentData() or "",
                "cam": cam, "channel": self._channel.currentData() or ""}

    def _default_label(self) -> str:
        sel = self._sel()
        if self._kind == "button":
            return P.button_label(sel)
        if self._kind == "knob":
            return P.knob_label(sel)
        return ""

    # ── Anzeige ───────────────────────────────────────────────────────────────

    def _update(self, *_):
        if self._loading:
            return
        area = self._area_key()
        if self._kind == "button":
            spec = next((k for k in P.KEYS[area] if k[0] == self._fn.currentData()), None)
            param, allowed = (spec[3], spec[4]) if spec else (None, ())
            self._form.setRowVisible(self._sig_box, param == "signal")
            self._form.setRowVisible(self._n, param == "position")
            self._form.setRowVisible(self._cam, param == "cam")
            self._form.setRowVisible(self._mode, param == "mode")
            self._form.setRowVisible(self._ch_box, param == "channel")
            for key, cb in self._opts.items():
                self._form.setRowVisible(cb, key in allowed)
            self._form.setRowVisible(self._page, "goto" in allowed and self._opts["goto"].isChecked())
        else:
            self._form.setRowVisible(self._sig_box, False)
            self._form.setRowVisible(self._n, False)
            self._form.setRowVisible(self._mode, False)
            self._form.setRowVisible(self._ch_box, area == "talent" and (
                self._fn.currentData() in ("volume", "talent_volume")
                or self._second.currentData() == "mute"))
            self._form.setRowVisible(self._cam, area == "tailcam")
            for cb in self._opts.values():
                self._form.setRowVisible(cb, False)
            self._form.setRowVisible(self._page, False)
        self._form.setRowVisible(self._label, self._kind != "strip")
        new_auto = self._default_label()
        if self._label.text() in ("", self._auto_label):
            self._label.setText(new_auto)
        self._auto_label = new_auto
        self._update_preview()

    def _update_preview(self, *_):
        if self._preview is None or self._loading:
            return
        from app.scene_widget import _icon_to_pixmap
        self._preview.setPixmap(_icon_to_pixmap(self._build(), size=96))

    # ── Ergebnis ──────────────────────────────────────────────────────────────

    def _build(self) -> dict:
        d = copy.deepcopy(self._data)
        sel = self._sel()
        d["label"] = self._label.text().strip()
        if self._kind == "button":
            icon, action, long_action = P.build_button(sel)
            d.update(icon=icon, action=action)
            if long_action:
                d["long_action"] = long_action
            else:
                d.pop("long_action", None)
        elif self._kind == "knob":
            d["action"], d["press_action"] = P.build_knob(sel)
        else:
            d["live"], d["action"] = P.build_strip(sel)
            d["label"] = ""
        return d

    def _save(self):
        self.result_data = self._build()
        self.accept()

    def _clear(self):
        self.result_data = {"index": self._data.get("index", 1), "label": "", "icon": None, "action": None}
        self.accept()

    def _to_generic(self):
        d = {k: v for k, v in self._data.items() if k in ("index", "id")}
        d.update(label="", action=None)
        if self._kind == "button":
            d["icon"] = None
        elif self._kind == "knob":
            d["press_action"] = None
        request_switch(self, "", d)
