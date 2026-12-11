"""
Kleine Editoren für die neuen Aktionen: Unteraktion (MiniActionEditor), Umschalter, Mehrfach-Aktion,
Timer, Home Assistant, Dante „alle trennen“ und die Anzeige einer Überwachungs-Quelle.
"""

from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QFormLayout, QComboBox, QLineEdit, QLabel,
    QPushButton, QSpinBox, QCheckBox, QFrame,
)
from PySide6.QtCore import Signal

# Unteraktionen: einfache Typen mit einem Textfeld
MINI_TYPES = [
    ("none",               "Keine Aktion",              ""),
    ("shortcut",           "Tastenkürzel",              "cmd+shift+4"),
    ("shell",              "Terminal-Befehl",           "open -a Terminal"),
    ("open_url",           "URL öffnen",                "https://…"),
    ("open_app",           "App öffnen",                "App-Name, z. B. Safari"),
    ("ha_service",         "Home Assistant",            "Dienst, z. B. light.toggle"),
    ("mic_mute",           "Mikrofon stumm/an",         ""),
    ("dante_voice_toggle", "Dante Voice Control",       ""),
    ("scene_next",         "Nächste Seite",             ""),
    ("scene_prev",         "Vorherige Seite",           ""),
    ("scene_home",         "Erste Seite",               ""),
    ("open_config",        "Einstellungen öffnen",      ""),
]
_PARAM_KEY = {"shortcut": "keys", "shell": "command", "open_url": "url", "open_app": "name",
              "ha_service": "service", "delay": "ms"}


class MiniActionEditor(QWidget):
    """Typ-Auswahl + ein Textfeld (bei Home Assistant zusätzlich die Entität)."""
    changed = Signal()

    def __init__(self, with_delay: bool = False, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self._type = QComboBox()
        self._type.setMinimumWidth(150)
        types = list(MINI_TYPES)
        if with_delay:
            types.insert(1, ("delay", "Pause (ms)", "500"))
        self._placeholders = {k: ph for k, _, ph in types}
        for k, name, _ in types:
            self._type.addItem(name, k)
        self._param = QLineEdit()
        self._entity = QLineEdit()
        self._entity.setPlaceholderText("Entität, z. B. light.buero")
        lay.addWidget(self._type)
        fields = QHBoxLayout()
        fields.setSpacing(6)
        fields.addWidget(self._param, 1)
        fields.addWidget(self._entity, 1)
        lay.addLayout(fields)
        self._type.currentIndexChanged.connect(self._sync)
        self._param.textChanged.connect(self.changed)
        self._entity.textChanged.connect(self.changed)
        self._sync()

    def _sync(self):
        k = self._type.currentData()
        self._param.setVisible(k in _PARAM_KEY)
        self._param.setPlaceholderText(self._placeholders.get(k, ""))
        self._entity.setVisible(k == "ha_service")
        self.changed.emit()

    def set_action(self, action):
        action = action or {}
        k = action.get("type", "none")
        i = self._type.findData(k)
        if i < 0 and k != "none":
            # Unbekannter Typ (Plugin, Seitenwechsel …): unverändert behalten statt verwerfen
            self._kept = dict(action)
            i = self._type.findData("__keep__")
            if i < 0:
                self._type.addItem("", "__keep__")
                i = self._type.count() - 1
            self._type.setItemText(i, f"Unverändert lassen ({k})")
        self._type.setCurrentIndex(max(i, 0))
        pk = _PARAM_KEY.get(k)
        self._param.setText(str(action.get(pk, "")) if pk else "")
        self._entity.setText(action.get("entity_id", ""))

    def action(self):
        k = self._type.currentData()
        if k == "none":
            return None
        if k == "__keep__":
            return dict(getattr(self, "_kept", None) or {}) or None
        a = {"type": k}
        pk = _PARAM_KEY.get(k)
        if pk:
            v = self._param.text().strip()
            a[pk] = int(v) if (k == "delay" and v.isdigit()) else (v if k != "delay" else 500)
        if k == "ha_service":
            a["entity_id"] = self._entity.text().strip()
        return a


class ToggleEditor(QWidget):
    """Umschalter: zwei Zustände mit Text und je einer Aktion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        form.setSpacing(8)
        self.label_a = QLineEdit(); self.label_a.setPlaceholderText("Aus")
        self.label_b = QLineEdit(); self.label_b.setPlaceholderText("An")
        self.act_a = MiniActionEditor()
        self.act_b = MiniActionEditor()
        form.addRow("Zustand 1:", self.label_a)
        form.addRow("Beim Drücken:", self.act_a)
        form.addRow("Zustand 2:", self.label_b)
        form.addRow("Beim Drücken:", self.act_b)
        hint = QLabel("Jeder Druck führt die Aktion des aktuellen Zustands aus und wechselt dann. "
                      "Zustand 2 wird blau angezeigt.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def load(self, action: dict):
        self.label_a.setText(action.get("label_a", ""))
        self.label_b.setText(action.get("label_b", ""))
        self.act_a.set_action(action.get("a"))
        self.act_b.set_action(action.get("b"))

    def data(self) -> dict:
        return {"type": "toggle", "label_a": self.label_a.text().strip(),
                "label_b": self.label_b.text().strip(),
                "a": self.act_a.action(), "b": self.act_b.action()}


class MultiEditor(QWidget):
    """Mehrfach-Aktion: Liste von Schritten, Pausen als eigener Schritt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 4, 0, 4)
        outer.setSpacing(6)
        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(4)
        outer.addLayout(self._rows_box)
        add = QPushButton("+ Schritt")
        add.setObjectName("GhostButton")
        add.clicked.connect(lambda: self._add_row(None))
        row = QHBoxLayout()
        row.addWidget(add)
        row.addStretch()
        outer.addLayout(row)
        hint = QLabel("Schritte laufen nacheinander. Für Wartezeiten „Pause (ms)“ wählen.")
        hint.setObjectName("Hint")
        outer.addWidget(hint)
        self._rows = []

    def _add_row(self, action):
        w = QWidget()
        l = QHBoxLayout(w)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(4)
        num = QLabel(f"{len(self._rows) + 1}.")
        num.setFixedWidth(18)
        ed = MiniActionEditor(with_delay=True)
        ed.set_action(action)
        rm = QPushButton("×")
        rm.setFixedSize(26, 26)
        rm.setObjectName("IconButton")
        l.addWidget(num)
        l.addWidget(ed, 1)
        l.addWidget(rm)
        entry = {"w": w, "ed": ed, "num": num}
        rm.clicked.connect(lambda: self._remove(entry))
        self._rows.append(entry)
        self._rows_box.addWidget(w)

    def _remove(self, entry):
        self._rows.remove(entry)
        entry["w"].deleteLater()
        for i, e in enumerate(self._rows):
            e["num"].setText(f"{i + 1}.")

    def load(self, action: dict):
        for e in list(self._rows):
            self._remove(e)
        steps = action.get("steps") or []
        for st in steps or [None, None]:
            self._add_row(st)

    def data(self) -> dict:
        return {"type": "multi", "steps": [a for a in (e["ed"].action() for e in self._rows) if a]}


class TimerEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        row = QHBoxLayout()
        self.minutes = QSpinBox(); self.minutes.setRange(0, 600); self.minutes.setSuffix(" min")
        self.seconds = QSpinBox(); self.seconds.setRange(0, 59); self.seconds.setSuffix(" s")
        row.addWidget(self.minutes)
        row.addWidget(self.seconds)
        row.addStretch()
        form.addRow("Dauer:", row)
        hint = QLabel("Drücken startet, nochmal drücken bricht ab. Abgelaufen: rote Taste und Mitteilung.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def load(self, action: dict):
        sec = int(action.get("seconds", 300))
        self.minutes.setValue(sec // 60)
        self.seconds.setValue(sec % 60)

    def data(self) -> dict:
        return {"type": "timer", "seconds": max(1, self.minutes.value() * 60 + self.seconds.value())}


class HAEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        self.service = QLineEdit(); self.service.setPlaceholderText("light.toggle")
        self.entity = QLineEdit(); self.entity.setPlaceholderText("light.buero")
        self.data_edit = QLineEdit(); self.data_edit.setPlaceholderText('optional, JSON: {"brightness_pct": 50}')
        form.addRow("Dienst:", self.service)
        form.addRow("Entität:", self.entity)
        form.addRow("Zusatzdaten:", self.data_edit)
        hint = QLabel("Adresse und Token stehen in den Einstellungen unter Home Assistant. "
                      "Den Zustand einer Entität zeigt eine Überwachungs-Quelle an.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def load(self, action: dict):
        self.service.setText(action.get("service", ""))
        self.entity.setText(action.get("entity_id", ""))
        self.data_edit.setText(action.get("data", ""))

    def data(self) -> dict:
        d = {"type": "ha_service", "service": self.service.text().strip(),
             "entity_id": self.entity.text().strip()}
        if self.data_edit.text().strip():
            d["data"] = self.data_edit.text().strip()
        return d


class DanteClearEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        self.devices = QLineEdit()
        self.devices.setPlaceholderText("Empfänger, kommagetrennt, z. B. Studio-Monitor, Kabine-MP8R")
        form.addRow("Empfänger:", self.devices)
        hint = QLabel("Trennt alle belegten Empfangskanäle dieser Geräte über den DDM. "
                      "Geräte in Radio-Domains werden nie verändert.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def load(self, action: dict):
        self.devices.setText(action.get("devices", ""))

    def data(self) -> dict:
        return {"type": "dante_clear", "devices": self.devices.text().strip()}


class InfoPage(QWidget):
    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        l = QVBoxLayout(self)
        l.setContentsMargins(0, 4, 0, 4)
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        l.addWidget(lbl)


class MonitorIconEditor(QWidget):
    """Icon-Typ „Status aus Überwachung“: Quelle wählen."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        self.source = QComboBox()
        self.hide_value = QCheckBox("Nur Zustand zeigen (OK / offline) statt Messwert")
        form.addRow("Quelle:", self.source)
        form.addRow("", self.hide_value)
        hint = QLabel("Quellen legst du in den Einstellungen unter Überwachung an. "
                      "Die Taste färbt sich grün, gelb oder rot.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)
        self.reload()
        self.source.currentIndexChanged.connect(self.changed)
        self.hide_value.toggled.connect(self.changed)

    def reload(self):
        import monitoring
        cur = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        for s in monitoring.get().sources():
            name = s.get("name") or s.get("target") or "?"
            self.source.addItem(f"{name} · {monitoring.TYPE_NAMES.get(s.get('type'), '')}", s["id"])
        if not self.source.count():
            self.source.addItem("Noch keine Quelle angelegt", "")
        i = self.source.findData(cur)
        self.source.setCurrentIndex(max(i, 0))
        self.source.blockSignals(False)

    def load(self, icon: dict):
        self.reload()
        i = self.source.findData(icon.get("source", ""))
        self.source.setCurrentIndex(max(i, 0))
        self.hide_value.setChecked(bool(icon.get("hide_value")))

    def data(self) -> dict:
        d = {"type": "monitor", "source": self.source.currentData() or ""}
        if self.hide_value.isChecked():
            d["hide_value"] = True
        return d


class MonitorCheckEditor(QWidget):
    """Aktion „Überwachung jetzt prüfen“: ein Eintrag oder alle."""

    def __init__(self, parent=None):
        super().__init__(parent)
        form = QFormLayout(self)
        form.setContentsMargins(0, 4, 0, 4)
        self.source = QComboBox()
        form.addRow("Eintrag:", self.source)
        hint = QLabel("Prüft sofort, auch Einträge, die nur auf Knopfdruck laufen "
                      "(Intervall „nur auf Knopfdruck“, z. B. ein Geschwindigkeitstest).")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        form.addRow("", hint)

    def _fill(self):
        import monitoring
        self.source.clear()
        self.source.addItem("Alle Einträge", "")
        for s in monitoring.get().sources():
            self.source.addItem(s.get("name") or s.get("target") or "?", s["id"])

    def load(self, action: dict):
        self._fill()
        i = self.source.findData(action.get("source", ""))
        self.source.setCurrentIndex(max(i, 0))

    def data(self) -> dict:
        return {"type": "monitor_check", "source": self.source.currentData() or ""}
