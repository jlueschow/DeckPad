"""
Einstellungen des eingebauten Plugins „OBSBOT“ (Einstellungen → Plugins):
Talent (Live-Bild, Passwort der Weboberfläche) und Kameras Tail 2 (Adressen, gemeinsames Passwort).
Passwörter liegen im macOS-Schlüsselbund, nie in der Konfiguration.
"""

import threading

from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QCheckBox, QFormLayout, QLabel, QLineEdit, QPushButton, QWidget

from config.config_manager import cfg

CAMERAS = ("Tail 1", "Tail 2", "Tail 3")


def _hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Hint")
    lbl.setWordWrap(True)
    return lbl


def _section(text: str) -> QLabel:
    lbl = QLabel(text)
    f = QFont()
    f.setBold(True)
    lbl.setFont(f)
    return lbl


class ObsbotSettings(QWidget):
    _found = Signal(dict)     # Ergebnis der Kamerasuche aus dem Hintergrund-Thread

    def __init__(self, parent=None):
        super().__init__(parent)
        import keychain, tailcam, talentpreview
        fl = QFormLayout(self)
        fl.setContentsMargins(0, 8, 0, 0)
        fl.setSpacing(10)
        fl.setHorizontalSpacing(18)
        fl.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        fl.addRow(_section("Talent"))
        self._live_on = QCheckBox("Live-Bild auf den Kameratasten (1 Bild je Sekunde)")
        self._live_on.setChecked(talentpreview.enabled())
        self._live_on.toggled.connect(talentpreview.set_enabled)
        fl.addRow("", self._live_on)
        self._talent_password = QLineEdit(keychain.get_secret(talentpreview.SECRET))
        self._talent_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._talent_password.editingFinished.connect(self._save_talent)
        fl.addRow("Passwort:", self._talent_password)
        fl.addRow(_hint("Benutzer „Admin“ der Talent-Weboberfläche. Das Live-Bild lässt sich "
                        "auch am Gerät mit der Taste „Live-Bild“ schalten."))

        fl.addRow(_section("Kameras (Tail 2)"))
        hosts = cfg.get().get("tailcams") or {}
        self._cam_hosts = {}
        for name in CAMERAS:
            edit = QLineEdit(hosts.get(name, ""))
            edit.setPlaceholderText("IP-Adresse der Kamera")
            edit.editingFinished.connect(self._save_cams)
            self._cam_hosts[name] = edit
            fl.addRow(f"{name}:", edit)
        self._search = QPushButton("Kameras suchen")
        self._search.clicked.connect(self._search_cams)
        self._found.connect(self._apply_found)
        fl.addRow("", self._search)
        self._search_result = _hint("Findet die Adressen über den NDI-Namen (Tail 1 bis 3). "
                                    "Der Mac muss im selben Netz wie die Kameras sein.")
        fl.addRow(self._search_result)
        self._cam_password = QLineEdit(keychain.get_secret(tailcam.SECRET))
        self._cam_password.setEchoMode(QLineEdit.EchoMode.Password)
        self._cam_password.editingFinished.connect(self._save_cams)
        fl.addRow("Passwort:", self._cam_password)
        fl.addRow(_hint("Gemeinsames Passwort der Kamera-Weboberflächen. Beide Passwörter liegen im "
                        "macOS-Schlüsselbund (Eintrag „DeckPad“), nicht in der Konfiguration."))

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

    def _search_cams(self):
        import tailcam
        self._search.setEnabled(False)
        self._search_result.setText("Suche läuft …")

        def work():
            try:
                found = tailcam.find_cameras()
            except OSError:
                found = {}
            try:
                self._found.emit(found)
            except RuntimeError:
                pass          # Fenster inzwischen geschlossen

        threading.Thread(target=work, daemon=True).start()

    def _apply_found(self, found: dict):
        self._search.setEnabled(True)
        lines = []
        for name, edit in self._cam_hosts.items():
            ip = found.get(name)
            if not ip:
                lines.append(f"{name}: nicht gefunden, Adresse unverändert")
            elif ip == edit.text().strip():
                lines.append(f"{name}: {ip} (unverändert)")
            else:
                lines.append(f"{name}: {ip} (neu)")
                edit.setText(ip)
        self._search_result.setText("\n".join(lines))
        self._save_cams()
