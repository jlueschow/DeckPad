"""
ConfigWindow — Hauptfenster von DeckPad.

Aufbau (wie das Stream-Deck-Programm):
  Kopfleiste   Gerätewahl, Sync-Status, Hell/Dunkel, Ereignis-Log, Einstellungen
  links        Seitenliste (Ziehen = sortieren, Rechtsklick = Optionen), Bibliothek
  Mitte oben   Gerät mit Live-Vorschau; Klick wählt aus, Ziehen tauscht
  Mitte unten  Inspektor: Editor der gewählten Taste/Regler/Zone, eingebettet statt Dialog
  rechts       Aktionskatalog mit Suche; Eintrag auf eine Taste ziehen oder doppelklicken

Änderungen gehen sofort aufs Gerät (scene_changed). Die öffentliche Schnittstelle für
menu_bar.py ist unverändert: scene_changed, brightness_changed, device_mode_changed,
set_hid_thread, update_device_status, select_scene, on_device_changed.
"""

import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
    QStackedWidget, QInputDialog, QMessageBox, QSplitter, QListWidget, QListWidgetItem,
    QTreeWidget, QTreeWidgetItem, QLineEdit, QMenu, QAbstractItemView, QScrollArea,
    QButtonGroup, QDialog, QSizePolicy, QApplication, QGroupBox,
)
from PySide6.QtCore import Qt, Signal, QSize, QTimer, QMimeData
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter, QKeySequence, QShortcut

import devices
from config.config_manager import cfg
from app.scene_widget import SceneWidget, ButtonSlot
from app.button_editor import ButtonEditorDialog, KnobEditorDialog, NavButtonEditorDialog
from app.library_panel import PageLibraryPanel, ButtonLibraryPanel
from app.styles import C, D


# ── Aktionskatalog ─────────────────────────────────────────────────────────────
# (Kategorie, [(Name, Beschreibung, Vorlage)]); die Vorlage wird in die Taste übernommen.
CATALOG = [
    ("Überwachung", [
        ("Status-Anzeige", "Ping, Web-Dienst, Befehl, Durchsatz",
         {"icon": {"type": "monitor", "source": ""}, "action": None}),
        ("Jetzt prüfen", "einen oder alle Einträge sofort",
         {"label": "Alle prüfen", "action": {"type": "monitor_check", "source": ""}}),
    ]),
    ("Abläufe", [
        ("Mehrfach-Aktion", "Schritte mit Pausen", {"action": {"type": "multi", "steps": []}}),
        ("Umschalter", "zwei Zustände, zwei Aktionen",
         {"action": {"type": "toggle", "label_a": "Aus", "label_b": "An"}}),
        ("Timer", "Restzeit auf der Taste", {"label": "Timer", "action": {"type": "timer", "seconds": 300}}),
        ("Stoppuhr", "Zeit messen", {"label": "Stoppuhr", "action": {"type": "stopwatch"}}),
    ]),
    ("Dante", [
        ("Routing-Preset", "mehrere Routen auf einen Druck",
         {"action": {"type": "dante_route", "routes": []}}),
        ("Empfänger trennen", "alle RX-Kanäle frei",
         {"label": "Trennen", "action": {"type": "dante_clear", "devices": ""}}),
        ("Voice Control", "Aufnahme mit Statusanzeige",
         {"label": "Voice", "icon": {"type": "dante_status"}, "action": {"type": "dante_voice_toggle"}}),
    ]),
    ("Smart Home", [
        ("Home Assistant", "Dienst auslösen", {"action": {"type": "ha_service", "service": ""}}),
    ]),
    ("System", [
        ("App öffnen", "", {"action": {"type": "open_app", "name": ""}}),
        ("Tastenkürzel", "", {"action": {"type": "shortcut", "keys": ""}}),
        ("URL öffnen", "", {"action": {"type": "open_url", "url": ""}}),
        ("Terminal-Befehl", "", {"action": {"type": "shell", "command": ""}}),
        ("Mikrofon stumm", "mit Anzeige", {"label": "Mikro", "action": {"type": "mic_mute"}}),
        ("Einstellungen öffnen", "", {"label": "DeckPad", "action": {"type": "open_config"}}),
    ]),
    ("Seiten", [
        ("Nächste Seite", "", {"label": "Weiter", "action": {"type": "scene_next"}}),
        ("Vorherige Seite", "", {"label": "Zurück", "action": {"type": "scene_prev"}}),
        ("Erste Seite", "", {"label": "Start", "action": {"type": "scene_home"}}),
    ]),
]
_CAT_COLORS = {"Überwachung": "#2E9E55", "Abläufe": "#D9822B", "Dante": "#0FA3C9",
               "Smart Home": "#7B5BD6", "System": "#2F74D9", "Seiten": "#6E6E76",
               "Vorlagen": "#8A8A8F"}
TEMPLATE_MIME = ButtonSlot.TEMPLATE_MIME


def _dot_icon(color: str, size: int = 22) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(2, 2, size - 4, size - 4, 6, 6)
    p.end()
    return QIcon(pm)


def _page_thumb(scene: dict, prof) -> QIcon:
    """Kleine Vorschau einer Seite: belegte Tasten farbig."""
    cols, rows = prof.key_cols, prof.key_rows
    w, h = 40, 28
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(D["body"]))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(0, 0, w, h, 4, 4)
    buttons = {b["index"]: b for b in scene.get("buttons", [])}
    cw, ch = (w - 6) / cols, (h - 6) / rows
    for r in range(rows):
        for c in range(cols):
            b = buttons.get(r * cols + c + 1, {})
            icon_t = (b.get("icon") or {}).get("type")
            atype = (b.get("action") or {}).get("type")
            if icon_t == "monitor":
                col = "#2E9E55"
            elif atype in ("dante_route", "dante_clear", "dante_voice_toggle"):
                col = "#0FA3C9"
            elif atype or b.get("label"):
                col = "#3A6FC4"
            else:
                col = "#34343A"
            p.setBrush(QColor(col))
            p.drawRoundedRect(int(3 + c * cw + 0.5), int(3 + r * ch + 0.5),
                              int(cw - 1.5), int(ch - 1.5), 1.5, 1.5)
    p.end()
    return QIcon(pm)


# ── Seitenliste ────────────────────────────────────────────────────────────────

class _PageList(QListWidget):
    moved = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("PageList")
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setIconSize(QSize(40, 28))
        self.setSpacing(1)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._drag_from = -1

    def startDrag(self, actions):
        self._drag_from = self.currentRow()
        super().startDrag(actions)

    def dropEvent(self, event):
        super().dropEvent(event)
        to = self.currentRow()
        if self._drag_from >= 0 and to >= 0 and to != self._drag_from:
            self.moved.emit(self._drag_from, to)
        self._drag_from = -1


# ── Katalog ────────────────────────────────────────────────────────────────────

class _Catalog(QTreeWidget):
    activated_template = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Catalog")
        self.setHeaderHidden(True)
        self.setIndentation(8)
        self.setIconSize(QSize(22, 22))
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.itemDoubleClicked.connect(self._on_double)
        self.reload()

    def _header_item(self, text: str) -> QTreeWidgetItem:
        top = QTreeWidgetItem([text.upper()])
        top.setFlags(Qt.ItemFlag.ItemIsEnabled)
        f = top.font(0)
        f.setBold(True)
        f.setPointSize(10)
        top.setFont(0, f)
        top.setForeground(0, QColor(C["overlay1"]))
        return top

    def reload(self):
        self.clear()
        for cat, entries in CATALOG:
            top = self._header_item(cat)
            self.addTopLevelItem(top)
            for name, desc, tpl in entries:
                it = QTreeWidgetItem([name if not desc else f"{name}\n{desc}"])
                it.setIcon(0, _dot_icon(_CAT_COLORS.get(cat, "#666")))
                it.setData(0, Qt.ItemDataRole.UserRole, json.dumps(tpl))
                it.setToolTip(0, f"{name}: auf eine Taste ziehen oder doppelklicken")
                top.addChild(it)
            top.setExpanded(True)
        # Vorlagen aus der Button-Bibliothek
        try:
            lib = cfg.load_buttons().get("categories", [])
        except Exception:
            lib = []
        if lib:
            top = self._header_item("Vorlagen")
            self.addTopLevelItem(top)
            for cat in lib:
                sub = QTreeWidgetItem([cat.get("name", "?")])
                sub.setFlags(Qt.ItemFlag.ItemIsEnabled)
                top.addChild(sub)
                for b in cat.get("buttons", []):
                    tpl = {k: copy.deepcopy(b.get(k)) for k in ("label", "icon", "action") if k in b}
                    it = QTreeWidgetItem([b.get("label") or "?"])
                    it.setIcon(0, _dot_icon(_CAT_COLORS["Vorlagen"]))
                    it.setData(0, Qt.ItemDataRole.UserRole, json.dumps(tpl))
                    sub.addChild(it)
            top.setExpanded(False)

    def filter(self, text: str):
        text = text.strip().lower()
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            any_vis = self._filter_item(top, text)
            top.setHidden(bool(text) and not any_vis)
            if text:
                top.setExpanded(True)

    def _filter_item(self, item, text) -> bool:
        if item.childCount() == 0:
            vis = not text or text in item.text(0).lower()
            item.setHidden(not vis)
            return vis
        any_vis = False
        for j in range(item.childCount()):
            any_vis |= self._filter_item(item.child(j), text)
        if item.parent() is not None:
            item.setHidden(bool(text) and not any_vis)
            if text and any_vis:
                item.setExpanded(True)
        return any_vis

    def mimeData(self, items):
        mime = QMimeData()
        if items and items[0].data(0, Qt.ItemDataRole.UserRole):
            mime.setData(TEMPLATE_MIME, items[0].data(0, Qt.ItemDataRole.UserRole).encode())
        return mime

    def mimeTypes(self):
        return [TEMPLATE_MIME]

    def _on_double(self, item, _col):
        raw = item.data(0, Qt.ItemDataRole.UserRole)
        if raw:
            self.activated_template.emit(json.loads(raw))


# ── Inspektor ──────────────────────────────────────────────────────────────────

class _Inspector(QFrame):
    """Eingebetteter Editor der gewählten Taste. applied(kind, index, data) nach „Übernehmen“."""
    applied = Signal(str, object, dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Inspector")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        self._editor = None
        self._ctx = None
        self._empty = QLabel("Taste, Regler oder Leistenzone anklicken, um sie hier zu bearbeiten.\n"
                             "Aktionen aus dem Katalog rechts auf eine Taste ziehen.")
        self._empty.setObjectName("EmptyHint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lay.addWidget(self._empty)

    def clear(self):
        if self._editor is not None:
            try:
                self._editor.finished.disconnect(self._on_finished)
            except Exception:
                pass
            self._editor.hide()
            self._editor.deleteLater()
            self._editor = None
        self._ctx = None
        self._empty.show()

    def edit(self, kind: str, index, data: dict, title: str, force=None):
        from app import editors
        self.clear()
        self._ctx = (kind, index, copy.deepcopy(data), title)
        dlg = editors.make(kind, data, None, force)
        # Als eingebettetes Widget statt Dialog
        dlg._fit_to_content = lambda: None
        dlg._set_wide_layout = lambda wide: None
        dlg.setParent(self, Qt.WindowType.Widget)
        dlg.setMinimumSize(0, 0)
        dlg.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        if hasattr(dlg, "_splitter") and dlg._splitter.count() > 1:
            dlg._splitter.widget(1).hide()       # Bibliothek steckt jetzt im Katalog
        self._two_columns(dlg)
        for b in dlg.findChildren(QPushButton):
            t = b.text()
            if t == "Speichern":
                b.setText("Übernehmen")
                b.setShortcut(QKeySequence("Ctrl+Return"))
                b.setToolTip("Übernehmen und aufs Gerät laden (⌘↩)")
            elif t == "Abbrechen":
                b.setText("Zurücksetzen")
            elif t == "Slot leeren":
                b.setText("Leeren")
        for lbl in dlg.findChildren(QLabel):
            if lbl.text().endswith("bearbeiten"):
                lbl.setText(title)
        dlg.finished.connect(self._on_finished)
        self._editor = dlg
        self._empty.hide()
        self._lay.addWidget(dlg)
        dlg.show()

    @staticmethod
    def _two_columns(dlg):
        """Gruppen nebeneinander statt untereinander (Aktion rechts, Rest links)."""
        content = getattr(dlg, "_scroll_content", None)
        lay = content.layout() if content else None
        if lay is None:
            return
        items = []
        while lay.count():
            items.append(lay.takeAt(0))
        row = QHBoxLayout()
        row.setSpacing(20)
        left, right = QVBoxLayout(), QVBoxLayout()
        left.setSpacing(14)
        right.setSpacing(14)
        for it in items:
            w = it.widget()
            if w is not None and isinstance(w, QGroupBox) and (
                    w.title().startswith("Aktion") or w.title().startswith("Drücken")):
                right.addWidget(w)
            elif w is not None:
                left.addWidget(w)
            elif it.layout() is not None:
                left.addLayout(it.layout())
        left.addStretch()
        right.addStretch()
        row.addLayout(left, 1)
        row.addLayout(right, 1)
        lay.setContentsMargins(22, 14, 22, 8)
        lay.addLayout(row)

    def _on_finished(self, result: int):
        if not self._ctx:
            return
        kind, index, original, title = self._ctx
        data = getattr(self._editor, "result_data", None)
        from app.editors import SWITCH
        if result == SWITCH:              # anderer Editor (Plugin ↔ allgemein); gespeichert wird erst dort
            target, start = self._editor.switch_to, self._editor.switch_data
            self.edit(kind, index, start, title, force=target)
            self._ctx = (kind, index, original, title)    # Zurücksetzen führt zum alten Stand
            return
        if result == QDialog.DialogCode.Accepted and data is not None:
            self.applied.emit(kind, index, data)   # baut den Editor mit dem neuen Stand neu auf
        else:
            self.edit(kind, index, original, title)   # Zurücksetzen


# ── Hauptfenster ───────────────────────────────────────────────────────────────

class ConfigWindow(QMainWindow):
    scene_changed       = Signal(int)   # Szene muss auf Gerät hochgeladen werden
    brightness_changed  = Signal(int)
    device_mode_changed = Signal(str)   # "auto" oder Profil-ID

    def __init__(self, parent=None):
        super().__init__(parent)
        cfg.get()
        self.setWindowTitle("DeckPad")
        self.setMinimumSize(1180, 760)
        self.resize(1440, 900)
        self._hid_thread = None
        self._connected = False
        self._selected = None          # (kind, index)
        self._scene_widgets = []
        self._prefs = None
        self._setup_ui()
        self._load_scenes()

        from app.styles import notifier
        notifier.changed.connect(self._on_theme_changed)

        # Live-Vorschau dynamischer Tasten (Überwachung, Timer …)
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(1000)
        self._live_timer.timeout.connect(self._refresh_live)
        self._live_timer.start()

        QShortcut(QKeySequence("Ctrl+,"), self, activated=self._open_prefs)

    # ── Öffentliche Schnittstelle ──────────────────────────────────────────────

    def set_hid_thread(self, thread):
        self._hid_thread = thread
        if self._prefs:
            self._prefs.set_hid_thread(thread)

    def set_connected(self, connected: bool):
        self._connected = connected
        self._sync_lbl.setText("✓  Auf dem Gerät" if connected else "Nicht verbunden")
        self._sync_lbl.setProperty("ok", connected)
        self._sync_lbl.style().unpolish(self._sync_lbl)
        self._sync_lbl.style().polish(self._sync_lbl)
        self._update_footer()

    def update_device_status(self, connected: bool, message: str = ""):
        self.set_connected(connected)
        if self._prefs:
            self._prefs.update_device_status(connected, message)

    def select_scene(self, index: int):
        """Vom Gerät aus: Seite wechseln, ohne erneut hochzuladen."""
        if 0 <= index < self._scene_stack.count():
            self._pages.blockSignals(True)
            self._pages.setCurrentRow(index)
            self._pages.blockSignals(False)
            self._show_scene(index)

    def on_device_changed(self, profile_id: str):
        self._sync_device_buttons()
        if self._prefs:
            self._prefs.on_device_changed(profile_id)
        self._load_scenes()

    # ── Aufbau ─────────────────────────────────────────────────────────────────

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._make_header())

        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.setHandleWidth(1)
        body.addWidget(self._make_sidebar())

        # Mitte: Editor-Ansicht oder Bibliotheken
        self._center = QStackedWidget()
        self._center.addWidget(self._make_editor_view())
        self._page_lib = PageLibraryPanel()
        self._page_lib.page_applied.connect(self._on_page_applied)
        self._center.addWidget(self._page_lib)
        self._btn_lib = ButtonLibraryPanel()
        self._btn_lib.button_selected.connect(self._apply_template_to_selection)
        self._center.addWidget(self._btn_lib)
        body.addWidget(self._center)

        body.addWidget(self._make_catalog())
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setStretchFactor(2, 0)
        body.setSizes([232, 920, 288])
        root.addWidget(body, 1)

    def _make_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("HeaderBar")
        header.setFixedHeight(52)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(18, 0, 14, 0)
        hl.setSpacing(12)
        title = QLabel("DeckPad")
        title.setObjectName("AppTitle")
        title.setFixedHeight(28)
        hl.addWidget(title)
        hl.addSpacing(8)

        seg = QFrame()
        seg.setObjectName("Segment")
        seg.setFixedHeight(32)
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(2, 2, 2, 2)
        sl.setSpacing(2)
        self._dev_group = QButtonGroup(self)
        self._dev_group.setExclusive(True)
        self._dev_buttons = {}
        for p in devices.PROFILES.values():
            b = QPushButton(p.name.replace("AJAZZ ", ""))
            b.setObjectName("SegButton")
            b.setCheckable(True)
            b.setToolTip(f"Seiten des {p.name} bearbeiten")
            b.clicked.connect(lambda _c=False, pid=p.id: self._on_device_clicked(pid))
            self._dev_group.addButton(b)
            self._dev_buttons[p.id] = b
            sl.addWidget(b)
        hl.addWidget(seg)
        self._sync_device_buttons()

        hl.addStretch()
        self._sync_lbl = QLabel("Nicht verbunden")
        self._sync_lbl.setObjectName("SyncPill")
        self._sync_lbl.setFixedHeight(28)
        hl.addWidget(self._sync_lbl)

        self._theme_btn = QPushButton()
        self._theme_btn.setObjectName("ToolButton")
        self._theme_btn.setToolTip("Hell / Dunkel umschalten")
        self._theme_btn.clicked.connect(self._toggle_theme)
        log_btn = QPushButton("☰")
        log_btn.setObjectName("ToolButton")
        log_btn.setToolTip("Ereignis-Log")
        log_btn.clicked.connect(self._open_log)
        prefs_btn = QPushButton("⚙")
        prefs_btn.setObjectName("ToolButton")
        prefs_btn.setToolTip("Einstellungen (⌘,)")
        prefs_btn.clicked.connect(self._open_prefs)
        for b in (self._theme_btn, log_btn, prefs_btn):
            b.setFixedSize(32, 30)
            hl.addWidget(b)
        self._update_theme_button()
        return header

    def _make_sidebar(self) -> QWidget:
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setMinimumWidth(210)
        side.setMaximumWidth(300)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 14, 10, 12)
        sl.setSpacing(6)

        head = QHBoxLayout()
        lbl = QLabel("SEITEN")
        lbl.setObjectName("SectionLabel")
        add = QPushButton("+")
        add.setObjectName("ToolButton")
        add.setFixedSize(24, 24)
        add.setToolTip("Neue Seite")
        add.clicked.connect(self._add_scene)
        head.addWidget(lbl)
        head.addStretch()
        head.addWidget(add)
        sl.addLayout(head)

        self._pages = _PageList()
        self._pages.currentRowChanged.connect(self._on_page_selected)
        self._pages.moved.connect(self._on_page_moved)
        self._pages.customContextMenuRequested.connect(self._page_menu)
        self._pages.itemDoubleClicked.connect(lambda _i: self._rename_scene())
        sl.addWidget(self._pages, 1)

        sep = QFrame()
        sep.setObjectName("Separator")
        sep.setFixedHeight(1)
        sl.addWidget(sep)
        lib_lbl = QLabel("BIBLIOTHEK")
        lib_lbl.setObjectName("SectionLabel")
        sl.addWidget(lib_lbl)
        self._lib_nav = QListWidget()
        self._lib_nav.setObjectName("PageList")
        self._lib_nav.addItems(["Seiten-Vorlagen", "Eigene Tasten", "Ajazz-Profil importieren …"])
        self._lib_nav.setFixedHeight(102)
        self._lib_nav.itemClicked.connect(self._on_lib_clicked)
        sl.addWidget(self._lib_nav)

        self._footer = QLabel("")
        self._footer.setObjectName("Hint")
        self._footer.setWordWrap(True)
        sl.addWidget(self._footer)
        return side

    def _make_editor_view(self) -> QWidget:
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(1)

        canvas = QFrame()
        canvas.setObjectName("Canvas")
        cl = QVBoxLayout(canvas)
        cl.setContentsMargins(22, 14, 22, 10)
        cl.setSpacing(6)
        top = QHBoxLayout()
        self._page_title = QLabel("")
        self._page_title.setObjectName("PageTitle")
        self._layout_chip = QLabel("")
        self._layout_chip.setObjectName("Chip")
        self._auto_chip = QPushButton("")
        self._auto_chip.setObjectName("ChipButton")
        self._auto_chip.setToolTip("Seite automatisch zeigen, wenn diese App vorne ist")
        self._auto_chip.clicked.connect(self._set_auto_app)
        top.addWidget(self._page_title)
        top.addSpacing(6)
        top.addWidget(self._layout_chip)
        top.addWidget(self._auto_chip)
        top.addStretch()
        cl.addLayout(top)

        self._scene_stack = QStackedWidget()
        self._scene_stack.setObjectName("SceneStack")
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("CanvasScroll")
        scroll.setWidget(self._scene_stack)
        cl.addWidget(scroll, 1)
        hint = QLabel("Klicken: bearbeiten  ·  Ziehen: Tasten tauschen  ·  "
                      "Aktion aus dem Katalog auf eine Taste ziehen")
        hint.setObjectName("Hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(hint)
        split.addWidget(canvas)

        self._inspector = _Inspector()
        self._inspector.applied.connect(self._on_applied)
        insp_scroll = QScrollArea()
        insp_scroll.setObjectName("InspectorScroll")
        insp_scroll.setWidgetResizable(True)
        insp_scroll.setFrameShape(QFrame.Shape.NoFrame)
        insp_scroll.setWidget(self._inspector)
        insp_scroll.setMinimumHeight(220)
        split.addWidget(insp_scroll)
        split.setSizes([540, 330])
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        return split

    def _make_catalog(self) -> QWidget:
        box = QFrame()
        box.setObjectName("CatalogPanel")
        box.setMinimumWidth(250)
        box.setMaximumWidth(340)
        bl = QVBoxLayout(box)
        bl.setContentsMargins(12, 14, 12, 12)
        bl.setSpacing(8)
        lbl = QLabel("AKTIONEN")
        lbl.setObjectName("SectionLabel")
        bl.addWidget(lbl)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Aktion suchen")
        self._search.setClearButtonEnabled(True)
        bl.addWidget(self._search)
        self._catalog = _Catalog()
        self._catalog.activated_template.connect(self._apply_template_to_selection)
        self._search.textChanged.connect(self._catalog.filter)
        bl.addWidget(self._catalog, 1)
        return box

    # ── Seiten laden / wählen ──────────────────────────────────────────────────

    def _load_scenes(self, select: int = -1):
        config = cfg.dev()
        scenes = config.get("scenes", [])
        prof = devices.active()
        self._inspector.clear()
        while self._scene_stack.count():
            w = self._scene_stack.widget(0)
            self._scene_stack.removeWidget(w)
            w.deleteLater()
        self._scene_widgets = []
        for i, scene in enumerate(scenes):
            sw = SceneWidget(scene, show_scene_actions=False, show_name=False,
                             centered=True, scene_index=i)
            sw.button_edit_requested.connect(lambda idx, d, si=i: self._select("button", idx, d, si))
            sw.knob_edit_requested.connect(lambda idx, d, si=i: self._select("knob", idx, d, si))
            sw.nav_button_edit_requested.connect(lambda nid, d, si=i: self._select("nav", nid, d, si))
            sw.strip_edit_requested.connect(lambda zi, d, si=i: self._select("strip", zi, d, si))
            sw.buttons_swapped.connect(lambda a, b, si=i: self._swap(si, "buttons", a, b))
            sw.knobs_swapped.connect(lambda a, b, si=i: self._swap(si, "knobs", a, b))
            sw.template_dropped.connect(lambda idx, tpl, si=i: self._apply_template(si, idx, tpl))
            self._scene_stack.addWidget(sw)
            self._scene_widgets.append(sw)
        self._refresh_page_list()
        active = select if select >= 0 else config.get("active_scene", 0)
        active = min(active, max(len(scenes) - 1, 0))
        self._pages.blockSignals(True)
        self._pages.setCurrentRow(active)
        self._pages.blockSignals(False)
        self._show_scene(active)
        self._layout_chip.setText(self._layout_text(prof))
        self._update_footer()

    @staticmethod
    def _layout_text(prof) -> str:
        parts = [f"{prof.key_count} Tasten"]
        if prof.strip_zones:
            parts.append("Touch-Leiste")
        parts.append(f"{prof.knobs} Regler")
        if prof.has_nav:
            parts.append("3 Navigationstasten")
        return "  ·  ".join(parts)

    def _refresh_page_list(self):
        prof = devices.active()
        cur = self._pages.currentRow()
        self._pages.blockSignals(True)
        self._pages.clear()
        for i, sc in enumerate(cfg.dev().get("scenes", [])):
            name = sc.get("name", f"Seite {i + 1}")
            auto = (sc.get("auto_app") or "").strip()
            hidden = bool(sc.get("hidden"))
            sub = " · ".join(t for t in (f"bei {auto}" if auto else "", "ausgeblendet" if hidden else "") if t)
            it = QListWidgetItem(_page_thumb(sc, prof), f"{name}\n{sub}" if sub else name)
            it.setSizeHint(QSize(0, 44 if sub else 36))
            if hidden:
                it.setForeground(QColor(128, 128, 138))
            self._pages.addItem(it)
        if 0 <= cur < self._pages.count():
            self._pages.setCurrentRow(cur)
        self._pages.blockSignals(False)

    def _current(self) -> int:
        return self._scene_stack.currentIndex()

    def _show_scene(self, idx: int):
        if not (0 <= idx < self._scene_stack.count()):
            return
        self._scene_stack.setCurrentIndex(idx)
        sc = cfg.dev()["scenes"][idx]
        self._page_title.setText(sc.get("name", ""))
        auto = (sc.get("auto_app") or "").strip()
        self._auto_chip.setText(f"Automatisch bei {auto}" if auto else "Automatisch bei App …")
        self._auto_chip.setProperty("active", bool(auto))
        self._auto_chip.style().unpolish(self._auto_chip)
        self._auto_chip.style().polish(self._auto_chip)
        self._center.setCurrentIndex(0)
        self._lib_nav.clearSelection()
        self._deselect()

    def _on_page_selected(self, idx: int):
        if idx < 0:
            return
        self._show_scene(idx)
        self.scene_changed.emit(idx)    # Gerät zeigt dieselbe Seite wie das Fenster

    def _on_page_moved(self, a: int, b: int):
        cfg.move_scene(a, b)
        self._load_scenes(select=b)
        self.scene_changed.emit(b)

    def _on_lib_clicked(self, item):
        row = self._lib_nav.row(item)
        if row == 2:
            self._lib_nav.clearSelection()
            self._import_profile()
            return
        self._deselect()
        if row == 0:
            self._page_lib.reload()
            self._center.setCurrentIndex(1)
        else:
            self._btn_lib.reload()
            self._center.setCurrentIndex(2)

    def _toggle_hidden(self, idx: int):
        """Seite aus-/einblenden. Das Gerät springt von einer jetzt ausgeblendeten Seite zur ersten sichtbaren."""
        scenes = cfg.dev()["scenes"]
        hide = not scenes[idx].get("hidden")
        if hide and all(s.get("hidden") for i, s in enumerate(scenes) if i != idx):
            QMessageBox.information(self, "Seite ausblenden", "Mindestens eine Seite muss sichtbar bleiben.")
            return
        cfg.set_scene_hidden(idx, hide)
        self._refresh_page_list()
        if hide and cfg.dev().get("active_scene") == idx:
            self.scene_changed.emit(cfg.visible_scenes()[0])

    def _page_menu(self, pos):
        idx = self._pages.indexAt(pos).row()
        if idx < 0:
            return
        self._pages.setCurrentRow(idx)
        m = QMenu(self)
        hidden = bool(cfg.dev()["scenes"][idx].get("hidden"))
        m.addAction("Einblenden" if hidden else "Ausblenden", lambda: self._toggle_hidden(idx))
        m.addAction("Umbenennen …", self._rename_scene)
        m.addAction("Automatisch bei App …", self._set_auto_app)
        m.addAction("Duplizieren", lambda: self._duplicate_scene(idx))
        m.addAction("In Bibliothek speichern …", lambda: self._save_scene_to_library(idx))
        m.addSeparator()
        m.addAction("Seite löschen …", lambda: self._delete_scene(idx))
        m.exec(self._pages.mapToGlobal(pos))

    # ── Auswahl + Inspektor ────────────────────────────────────────────────────

    _KIND_NAMES = {"button": "Taste", "knob": "Regler", "strip": "Leistenzone", "nav": "Navigationstaste"}

    def _select(self, kind: str, index, data: dict, scene_index: int):
        self._selected = (kind, index)
        if 0 <= scene_index < len(self._scene_widgets):
            self._scene_widgets[scene_index].set_selected(kind, index)
        nav_names = {"prev": "Zurück", "home": "Home", "next": "Weiter"}
        label = data.get("label") or ""
        idx_txt = nav_names.get(index, index) if kind == "nav" else index
        title = f"{self._KIND_NAMES[kind]} {idx_txt}" + (f" · {label}" if label and label != "—" else "")
        if kind == "strip":
            data = dict(data, id=f"strip_{index}")
        self._inspector.edit(kind, index, data, title)

    def _deselect(self):
        self._selected = None
        for sw in self._scene_widgets:
            sw.set_selected(None, None)
        self._inspector.clear()

    def _on_applied(self, kind: str, index, data: dict):
        si = self._current()
        scene = cfg.dev()["scenes"][si]
        if kind == "button":
            self._replace(scene["buttons"], "index", index, data)
        elif kind == "knob":
            self._replace(scene["knobs"], "index", index, data)
        elif kind == "nav":
            self._replace(scene.setdefault("nav_buttons", []), "id", index, data)
        elif kind == "strip":
            data = dict(data, id=f"strip_{index}", index=index)
            self._replace(scene.setdefault("strip", []), "index", index, data)
        cfg.save()
        self._after_change(si)
        self._select(kind, index, data, si)

    @staticmethod
    def _replace(items: list, key: str, value, data: dict):
        for i, it in enumerate(items):
            if it.get(key) == value:
                items[i] = data
                return
        items.append(data)

    def _after_change(self, si: int):
        self._scene_widgets[si].refresh_scene(cfg.dev()["scenes"][si])
        self._refresh_page_list()
        self.scene_changed.emit(si)      # sofort aufs Gerät

    # ── Katalog / Vorlagen ─────────────────────────────────────────────────────

    def _apply_template_to_selection(self, tpl: dict):
        if self._center.currentIndex() != 0:
            self._center.setCurrentIndex(0)
            self._lib_nav.clearSelection()
        si = self._current()
        if self._selected and self._selected[0] == "button":
            idx = self._selected[1]
        else:
            free = next((b for b in cfg.dev()["scenes"][si]["buttons"]
                         if not b.get("label") and not b.get("action")), None)
            if free is None:
                QMessageBox.information(self, "Keine freie Taste",
                                        "Bitte zuerst die Taste anklicken, die belegt werden soll.")
                return
            idx = free["index"]
        self._apply_template(si, idx, tpl)

    def _apply_template(self, si: int, idx: int, tpl: dict):
        scene = cfg.dev()["scenes"][si]
        btn = next((b for b in scene["buttons"] if b["index"] == idx), None)
        if btn is None:
            return
        if "action" in tpl:
            btn["action"] = copy.deepcopy(tpl["action"])
        if tpl.get("icon"):
            icon = copy.deepcopy(tpl["icon"])
            if icon.get("type") == "monitor" and not icon.get("source"):
                import monitoring
                srcs = monitoring.get().sources()
                icon["source"] = srcs[0]["id"] if srcs else ""
            btn["icon"] = icon
        elif (btn.get("icon") or {}).get("type") in ("monitor", "dante_status"):
            btn["icon"] = {"type": "text"}
        if tpl.get("label") and not btn.get("label"):
            btn["label"] = tpl["label"]
        cfg.save()
        self._after_change(si)
        self._select("button", idx, btn, si)

    def _swap(self, si: int, kind: str, a: int, b: int):
        items = cfg.dev()["scenes"][si][kind]
        ia = next((x for x in items if x["index"] == a), None)
        ib = next((x for x in items if x["index"] == b), None)
        if ia is None or ib is None:
            return
        keys = ("label", "icon", "action", "long_action") if kind == "buttons" \
            else ("label", "action", "press_action")
        for k in keys:
            va, vb = copy.deepcopy(ia.get(k)), copy.deepcopy(ib.get(k))
            if vb is None:
                ia.pop(k, None)
            else:
                ia[k] = vb
            if va is None:
                ib.pop(k, None)
            else:
                ib[k] = va
        cfg.save()
        self._after_change(si)
        self._deselect()

    # ── Seiten verwalten ───────────────────────────────────────────────────────

    def _add_scene(self):
        n = len(cfg.dev().get("scenes", [])) + 1
        idx = cfg.add_scene(f"Seite {n}")
        self._load_scenes(select=idx)
        self.scene_changed.emit(idx)
        self._rename_scene()

    def _duplicate_scene(self, idx: int):
        scenes = cfg.dev()["scenes"]
        new = copy.deepcopy(scenes[idx])
        new["name"] = f"{new.get('name', 'Seite')} Kopie"
        new.pop("auto_app", None)
        new.pop("hidden", None)
        scenes.insert(idx + 1, new)
        cfg.save()
        self._load_scenes(select=idx + 1)

    def _rename_scene(self):
        si = self._current()
        scenes = cfg.dev().get("scenes", [])
        if not (0 <= si < len(scenes)):
            return
        name, ok = QInputDialog.getText(self, "Seite umbenennen", "Name:",
                                        text=scenes[si].get("name", ""))
        if ok and name.strip():
            scenes[si]["name"] = name.strip()
            cfg.save()
            self._refresh_page_list()
            self._show_scene(si)

    def _running_apps(self) -> list:
        names = set()
        if sys.platform == "darwin":
            try:
                from AppKit import NSWorkspace
                for app in NSWorkspace.sharedWorkspace().runningApplications():
                    if app.activationPolicy() == 0 and app.localizedName():
                        names.add(str(app.localizedName()))
            except Exception:
                pass
        names.discard("DeckPad")
        return sorted(names, key=str.lower)

    def _set_auto_app(self):
        si = self._current()
        scenes = cfg.dev().get("scenes", [])
        if not (0 <= si < len(scenes)):
            return
        current = scenes[si].get("auto_app", "")
        apps = ["(keine)"] + self._running_apps()
        if current and current not in apps:
            apps.insert(1, current)
        name, ok = QInputDialog.getItem(
            self, "Automatisch bei App",
            "Diese Seite erscheint, sobald die App im Vordergrund ist,\n"
            "und verschwindet wieder, wenn du die App verlässt:",
            apps, apps.index(current) if current in apps else 0, True)
        if not ok:
            return
        name = name.strip()
        if not name or name == "(keine)":
            scenes[si].pop("auto_app", None)
        else:
            scenes[si]["auto_app"] = name
        cfg.save()
        self._refresh_page_list()
        self._show_scene(si)

    def _save_scene_to_library(self, idx: int):
        scene = cfg.dev()["scenes"][idx]
        name, ok = QInputDialog.getText(self, "In Bibliothek speichern", "Name der Vorlage:",
                                        text=scene.get("name", ""))
        if not ok or not name.strip():
            return
        page = copy.deepcopy(scene)
        page["name"] = name.strip()
        for k in ("id", "source_page", "auto_app"):
            page.pop(k, None)
        cfg.save_page(page)
        self._page_lib.reload()

    def _delete_scene(self, idx: int):
        scenes = cfg.dev().get("scenes", [])
        if len(scenes) <= 1:
            QMessageBox.information(self, "Hinweis", "Die letzte Seite kann nicht gelöscht werden.")
            return
        name = scenes[idx].get("name", f"Seite {idx + 1}")
        if QMessageBox.warning(
                self, "Seite löschen",
                f"Seite „{name}“ mit allen Tasten und Reglern löschen?\n"
                "Das lässt sich nicht rückgängig machen.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            cfg.delete_scene(idx)
            new = min(idx, len(cfg.dev()["scenes"]) - 1)
            self._load_scenes(select=new)
            self.scene_changed.emit(new)

    def _import_profile(self):
        """Profil der Hersteller-Software (.SDProfile) als Seiten übernehmen."""
        from PySide6.QtWidgets import QFileDialog
        start = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "private")
        path, _ = QFileDialog.getOpenFileName(
            self, "Ajazz-Profil importieren", start if os.path.isdir(start) else os.path.expanduser("~"),
            "Ajazz/Stream-Dock-Profil (*.SDProfile *.sdprofile)")
        if not path:
            return
        try:
            from sdprofile_import import import_sdprofile
            pages, notes = import_sdprofile(path)
        except Exception as e:
            QMessageBox.warning(self, "Import fehlgeschlagen", f"Das Profil konnte nicht gelesen werden:\n{e}")
            return
        if not pages:
            QMessageBox.information(self, "Import", "Im Profil wurden keine Seiten gefunden.")
            return
        names = ", ".join(p["name"] for p in pages)
        text = f"{len(pages)} Seite(n) gelesen: {names}."
        if notes:
            text += "\n\nNicht übernommen:\n• " + "\n• ".join(notes)
        box = QMessageBox(self)
        box.setWindowTitle("Ajazz-Profil importieren")
        box.setText(text)
        as_pages = box.addButton("Als Seiten anlegen", QMessageBox.ButtonRole.AcceptRole)
        to_lib = box.addButton("Nur in die Bibliothek", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is as_pages:
            scenes = cfg.dev()["scenes"]
            first = len(scenes)
            for p in pages:
                p.pop("id", None)
                scenes.append(p)
            cfg.save()
            self._load_scenes(select=first)
            self.scene_changed.emit(first)
        elif box.clickedButton() is to_lib:
            for p in pages:
                cfg.save_page(copy.deepcopy(p))
            self._page_lib.reload()
            self._center.setCurrentIndex(1)

    def _on_page_applied(self, page_id: str, scene_index: int):
        self._load_scenes(select=scene_index)
        self.scene_changed.emit(scene_index)

    # ── Kopfleiste ─────────────────────────────────────────────────────────────

    def _sync_device_buttons(self):
        active = devices.active().id
        for pid, b in self._dev_buttons.items():
            b.setChecked(pid == active)

    def _on_device_clicked(self, pid: str):
        if pid == devices.active().id:
            return
        self.device_mode_changed.emit(pid)
        self._sync_device_buttons()

    def _update_footer(self):
        if not hasattr(self, "_footer"):
            return
        state = "verbunden" if self._connected else "nicht verbunden"
        txt = f"{cfg.display_name()}: {state}\nHelligkeit {cfg.dev().get('brightness', 80)} %"
        others = [k for k in (self._hid_thread.connected_keys() if self._hid_thread else [])
                  if k != cfg.edit_key()]
        if others:
            txt += "  ·  läuft auch: " + ", ".join(cfg.display_name(k) for k in others)
        self._footer.setText(txt)

    def _toggle_theme(self):
        from app.styles import apply_theme, current
        mode = "dark" if current() == "light" else "light"
        cfg.set_theme(mode)
        apply_theme(QApplication.instance(), mode)
        if self._prefs:
            self._prefs.sync_theme()

    def _update_theme_button(self):
        from app.styles import current
        self._theme_btn.setText("☾" if current() == "light" else "☀")

    def _on_theme_changed(self, _t):
        self._update_theme_button()
        self.set_connected(self._connected)
        self._catalog.reload()
        self._catalog.filter(self._search.text())

    def _open_log(self):
        from app.log_window import show_log_window
        show_log_window()

    def _open_prefs(self):
        if self._prefs is None:
            from app.preferences import PreferencesWindow
            self._prefs = PreferencesWindow(self)
            self._prefs.brightness_changed.connect(self._on_brightness)
            self._prefs.device_mode_changed.connect(self.device_mode_changed)
            self._prefs.set_hid_thread(self._hid_thread)
            self._prefs.update_device_status(self._connected)
        self._prefs.show()
        self._prefs.raise_()
        self._prefs.activateWindow()

    def _on_brightness(self, v: int):
        self.brightness_changed.emit(v)
        self._update_footer()

    def _refresh_live(self):
        if self.isVisible() and self._center.currentIndex() == 0:
            sw = self._scene_stack.currentWidget()
            if sw:
                sw.refresh_dynamic()
