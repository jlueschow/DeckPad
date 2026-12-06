"""
Theme für DeckPad: Hell, Dunkel oder wie macOS (Einstellung "theme": system | light | dark).

C enthält die Farben des aktiven Themes. Das Dict wird beim Umschalten an Ort und Stelle
aktualisiert, damit `from app.styles import C` in anderen Modulen gültig bleibt.
D sind die Farben der Gerätevorschau. Sie bleiben in beiden Themes dunkel, weil die echten
LCD-Tasten so aussehen.

Schlüsselnamen (mauve, crust, …) sind historisch; "mauve" ist der Akzent (macOS-Blau).
"""

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette

THEME_SYSTEM, THEME_LIGHT, THEME_DARK = "system", "light", "dark"
THEME_CHOICES = [
    (THEME_SYSTEM, "Wie macOS"),
    (THEME_LIGHT,  "Hell"),
    (THEME_DARK,   "Dunkel"),
]

PALETTES = {
    THEME_DARK: {
        "base":     "#1C1C1E",   # Fensterhintergrund
        "mantle":   "#2C2C2E",   # Panels, Gruppen
        "crust":    "#161618",   # Kopfleiste
        "surface0": "#3A3A3C",   # Eingabefelder
        "surface1": "#48484A",   # Hover, Standard-Buttons
        "surface2": "#636366",   # Rahmen von Feldern
        "border":   "#38383B",   # feine Trennlinien
        "hover":    "rgba(255,255,255,0.06)",
        "side":     "#19191B",   # Seitenleisten
        "canvas":   "#222224",   # Arbeitsfläche hinter dem Gerät
        "accentSoft": "rgba(10,132,255,0.18)",
        "okSoft":   "rgba(48,209,88,0.16)",
        "text":     "#FFFFFF",
        "subtext1": "#F2F2F7",
        "subtext0": "#C7C7CC",
        "overlay1": "#AEAEB2",
        "overlay0": "#8E8E93",
        "mauve":    "#0A84FF",
        "blue":     "#0A84FF",
        "green":    "#32D74B",
        "red":      "#FF453A",
        "yellow":   "#FFD60A",
        "peach":    "#FF9F0A",
        "teal":     "#5AC8FA",
    },
    THEME_LIGHT: {
        "base":     "#F5F5F7",
        "mantle":   "#FFFFFF",
        "crust":    "#ECECEF",
        "surface0": "#FFFFFF",
        "surface1": "#F2F2F5",
        "surface2": "#C7C7CC",
        "border":   "#DCDCE0",
        "hover":    "rgba(0,0,0,0.05)",
        "side":     "#EEEEF1",
        "canvas":   "#E6E6EB",
        "accentSoft": "rgba(0,122,255,0.11)",
        "okSoft":   "rgba(36,138,61,0.12)",
        "text":     "#1D1D1F",
        "subtext1": "#3A3A3C",
        "subtext0": "#6E6E73",
        "overlay1": "#8A8A8F",
        "overlay0": "#AEAEB2",
        "mauve":    "#007AFF",
        "blue":     "#007AFF",
        "green":    "#248A3D",
        "red":      "#D70015",
        "yellow":   "#A05A00",
        "peach":    "#C93400",
        "teal":     "#0071A4",
    },
}

# Gerätevorschau (beide Themes)
D = {
    "body":     "#202124",
    "edge":     "#0C0C0D",
    "key":      "#0F0F11",
    "keyEdge":  "#2C2C30",
    "keyHover": "#1A1A1E",
    "knob":     "#3A3B40",
    "knobEdge": "#55565C",
    "label":    "#D1D1D6",
    "labelDim": "#8E8E93",
}

C = dict(PALETTES[THEME_DARK])
_current = THEME_DARK

# Kleine Vektor-Symbole für das Stylesheet (selbst gezeichnet). Qt-Stylesheets brauchen
# dafür eine Datei; sie werden je Farbe einmal ins Temp-Verzeichnis geschrieben.
_SVG = {
    "chevron": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
               '<path d="M2 3.5l3 3 3-3" fill="none" stroke="{c}" stroke-width="1.6" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>',
    "chevron_up": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                  '<path d="M2 6.5l3-3 3 3" fill="none" stroke="{c}" stroke-width="1.6" '
                  'stroke-linecap="round" stroke-linejoin="round"/></svg>',
    "check":   '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
               '<path d="M2.5 6.3l2.4 2.4 4.6-5" fill="none" stroke="{c}" stroke-width="1.8" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>',
}


def _icon(name: str, color: str) -> str:
    import os, tempfile
    folder = os.path.join(tempfile.gettempdir(), "deckpad-theme")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{name}-{color.lstrip('#')}.svg")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(_SVG[name].replace("{c}", color))
    return path.replace(os.sep, "/")


def build_style() -> str:
    return f"""

/* ═══════════════════════════════════════════════════════════════════════════════
   BASIS
   ═══════════════════════════════════════════════════════════════════════════════ */

QWidget {{
    color: {C["text"]};
    font-family: -apple-system, "SF Pro Text", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
}}

QMainWindow, QDialog {{
    background-color: {C["base"]};
}}

/* Beschriftungen nie mit eigenem Hintergrund: sonst entstehen Kästen auf Panels */
QLabel, QCheckBox, QRadioButton {{
    background: transparent;
}}

QLabel#Hint {{
    color: {C["overlay1"]};
    font-size: 11px;
}}

QPushButton#IconButton {{
    background: transparent;
    color: {C["overlay1"]};
    border: none;
    font-size: 14px;
    padding: 0;
    min-height: 0;
}}

QPushButton#IconButton:hover {{
    color: {C["text"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   HEADER-LEISTE
   ═══════════════════════════════════════════════════════════════════════════════ */

QFrame#HeaderBar {{
    background-color: {C["crust"]};
    border-bottom: 1px solid {C["border"]};
}}

QFrame#HeaderBar QLabel {{
    background: transparent;
}}

QLabel#AppTitle {{
    color: {C["text"]};
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.05em;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   HAUPT-TABS  (Meine Szenen | Seiten-Bibliothek | …)
   Inaktiv: helles Grau (#C7C7CC) auf dunklem Panel (#2C2C2E) → Kontrast 7.5:1
   Aktiv:   Weiß (#FFF) + blauer Unterstrich
   ═══════════════════════════════════════════════════════════════════════════════ */

QTabWidget::pane {{
    border: none;
    background-color: {C["base"]};
}}

QTabBar {{
    background: transparent;
    border-bottom: 1px solid {C["border"]};
}}

QTabBar::tab {{
    background: transparent;
    color: {C["subtext0"]};
    padding: 11px 26px;
    font-size: 13px;
    font-weight: 500;
    border: none;
    border-bottom: 3px solid transparent;
}}

QTabBar::tab:selected {{
    color: {C["text"]};
    border-bottom: 3px solid {C["mauve"]};
    font-weight: 600;
    background: transparent;
}}

QTabBar::tab:hover:!selected {{
    color: {C["subtext1"]};
    background: {C["hover"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   BUTTONS
   ═══════════════════════════════════════════════════════════════════════════════ */

QPushButton {{
    background-color: {C["surface1"]};
    color: {C["text"]};
    border: 1px solid {C["surface2"]};
    border-radius: 7px;
    padding: 7px 18px;
    font-weight: 500;
    font-size: 13px;
    min-height: 22px;
}}

QPushButton:hover {{
    background-color: {C["surface2"]};
    border-color: {C["overlay0"]};
}}

QPushButton:pressed {{
    background-color: {C["overlay0"]};
}}

QPushButton:disabled {{
    background-color: {C["mantle"]};
    color: {C["overlay0"]};
    border-color: {C["surface0"]};
}}

QPushButton#PrimaryButton {{
    background-color: {C["mauve"]};
    color: #FFFFFF;
    border: none;
    font-weight: 700;
}}

QPushButton#PrimaryButton:hover {{
    background-color: #3395FF;
}}

QPushButton#PrimaryButton:pressed {{
    background-color: #0066CC;
}}

QPushButton#DangerButton {{
    background-color: transparent;
    color: {C["red"]};
    border: 1px solid {C["red"]};
    font-weight: 500;
}}

QPushButton#DangerButton:hover {{
    background-color: {C["red"]};
    color: #FFFFFF;
}}

QPushButton#GhostButton {{
    background-color: transparent;
    border: 1px solid {C["surface2"]};
    color: {C["subtext1"]};
    padding: 5px 12px;
    font-size: 12px;
    min-height: 18px;
}}

QPushButton#GhostButton:hover {{
    background-color: {C["surface1"]};
    color: {C["text"]};
    border-color: {C["overlay0"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   EINGABEFELDER
   ═══════════════════════════════════════════════════════════════════════════════ */

QLineEdit {{
    background-color: {C["surface0"]};
    color: {C["text"]};
    border: 1.5px solid {C["surface2"]};
    border-radius: 7px;
    padding: 7px 11px;
    selection-background-color: {C["mauve"]};
    selection-color: #FFFFFF;
    font-size: 13px;
}}

QLineEdit:focus {{
    border-color: {C["mauve"]};
    background-color: {C["surface1"]};
}}

QLineEdit:disabled {{
    color: {C["overlay0"]};
    background-color: {C["mantle"]};
    border-color: {C["surface0"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   COMBOBOX
   ═══════════════════════════════════════════════════════════════════════════════ */

QComboBox {{
    background-color: {C["surface0"]};
    color: {C["text"]};
    border: 1.5px solid {C["surface2"]};
    border-radius: 7px;
    padding: 7px 11px;
    min-width: 130px;
    font-size: 13px;
}}

QComboBox:focus {{
    border-color: {C["mauve"]};
}}

QComboBox:hover {{
    border-color: {C["overlay1"]};
}}

QComboBox::drop-down {{
    border: none;
    width: 22px;
}}

QComboBox::down-arrow {{
    image: url("{_icon('chevron', C['subtext0'])}");
    width: 10px;
    height: 10px;
    margin-right: 8px;
}}

QComboBox QAbstractItemView {{
    background-color: {C["surface1"]};
    color: {C["text"]};
    border: 1px solid {C["surface2"]};
    border-radius: 7px;
    selection-background-color: {C["mauve"]};
    selection-color: #FFFFFF;
    padding: 4px;
    outline: 0px;
    font-size: 13px;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   SPINBOX
   ═══════════════════════════════════════════════════════════════════════════════ */

QSpinBox {{
    background-color: {C["surface0"]};
    color: {C["text"]};
    border: 1.5px solid {C["surface2"]};
    border-radius: 7px;
    padding: 6px 10px;
    font-size: 13px;
    min-width: 80px;
}}

QSpinBox:focus {{
    border-color: {C["mauve"]};
}}

QSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    background-color: {C["surface1"]};
    border: none;
    border-left: 1px solid {C["surface2"]};
    border-top-right-radius: 6px;
    width: 20px;
}}

QSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    background-color: {C["surface1"]};
    border: none;
    border-left: 1px solid {C["surface2"]};
    border-bottom-right-radius: 6px;
    width: 20px;
}}

QSpinBox::up-arrow {{
    image: url("{_icon('chevron_up', C['subtext0'])}");
    width: 9px;
    height: 9px;
}}

QSpinBox::down-arrow {{
    image: url("{_icon('chevron', C['subtext0'])}");
    width: 9px;
    height: 9px;
}}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {C["surface2"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   SLIDER
   ═══════════════════════════════════════════════════════════════════════════════ */

QSlider::groove:horizontal {{
    height: 4px;
    background: {C["surface2"]};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {C["mauve"]};
    border: 2px solid {C["base"]};
    width: 18px;
    height: 18px;
    border-radius: 9px;
    margin: -7px 0;
}}

QSlider::handle:horizontal:hover {{
    background: #3395FF;
}}

QSlider::sub-page:horizontal {{
    background: {C["mauve"]};
    border-radius: 2px;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   SCROLLBAR
   ═══════════════════════════════════════════════════════════════════════════════ */

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {C["surface2"]};
    border-radius: 4px;
    min-height: 30px;
}}

QScrollBar::handle:vertical:hover {{
    background: {C["overlay1"]};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0;
    border: none;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 8px;
    margin: 2px;
}}

QScrollBar::handle:horizontal {{
    background: {C["surface2"]};
    border-radius: 4px;
    min-width: 30px;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    background: transparent;
    width: 0;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   GROUPBOX
   ═══════════════════════════════════════════════════════════════════════════════ */

QGroupBox {{
    background-color: {C["mantle"]};
    border: 1px solid {C["border"]};
    border-radius: 10px;
    margin-top: 22px;
    padding: 14px 14px 12px 14px;
    font-size: 13px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 4px;
    top: 2px;
    padding: 0 0 4px 0;
    background: transparent;
    color: {C["subtext0"]};
    font-size: 12px;
    font-weight: 600;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   LISTWIDGET
   ═══════════════════════════════════════════════════════════════════════════════ */

QListWidget {{
    background-color: {C["mantle"]};
    border: 1px solid {C["surface2"]};
    border-radius: 8px;
    outline: none;
    padding: 4px;
    font-size: 13px;
}}

QListWidget::item {{
    color: {C["text"]};
    padding: 9px 12px;
    border-radius: 6px;
}}

QListWidget::item:selected {{
    background-color: {C["mauve"]};
    color: #FFFFFF;
    font-weight: 600;
}}

QListWidget::item:hover:!selected {{
    background-color: {C["surface0"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   LABELS
   ═══════════════════════════════════════════════════════════════════════════════ */

QLabel#SectionHeader {{
    color: {C["mauve"]};
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.1em;
}}

QLabel#StatusLabel {{
    color: {C["green"]};
    font-size: 12px;
    font-weight: 600;
}}

QLabel#StatusLabelOff {{
    color: {C["overlay1"]};
    font-size: 12px;
    font-weight: 500;
}}

QLabel#Subtitle {{
    color: {C["subtext0"]};
    font-size: 12px;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   SZENEN-EDITOR — Button- und Knob-Slots
   ═══════════════════════════════════════════════════════════════════════════════ */

QFrame#DeviceFrame {{
    background-color: {D["body"]};
    border: 1px solid {D["edge"]};
    border-radius: 18px;
}}

QFrame#DeviceFrame QLabel {{
    color: {D["label"]};
}}

QWidget#ButtonSlot {{
    background-color: {D["key"]};
    border: 1.5px solid {D["keyEdge"]};
    border-radius: 10px;
}}

QWidget#ButtonSlot:hover {{
    background-color: {D["keyHover"]};
    border-color: {C["mauve"]};
}}

QWidget#ButtonSlot[dropTarget="true"] {{
    background-color: {D["keyHover"]};
    border: 2px dashed {C["mauve"]};
}}

QWidget#KnobSlot {{
    background-color: transparent;
}}

/* KnobCircle: border-radius wird inline per Diameter gesetzt (variiert je Größe) */
QLabel#KnobCircle {{
    background-color: {D["knob"]};
    border: 2.5px solid {D["knobEdge"]};
    color: {D["label"]};
    font-weight: 700;
}}

QWidget#NavButtonSlot {{
    background-color: {D["key"]};
    border: 1.5px solid {D["keyEdge"]};
    border-radius: 8px;
}}

QFrame#DeviceFrame QLabel#SlotSub {{
    color: {D["labelDim"]};
}}

QWidget#NavButtonSlot[hovered="true"] {{
    background-color: {D["keyHover"]};
    border-color: {C["mauve"]};
}}

QLabel#SceneName {{
    color: {C["text"]};
    font-size: 17px;
    font-weight: 700;
}}

QFrame#Separator {{
    background-color: {C["surface2"]};
    color: {C["surface2"]};
    max-height: 1px;
    border: none;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   BIBLIOTHEKS-KARTEN
   ═══════════════════════════════════════════════════════════════════════════════ */

QFrame#Card {{
    background-color: {C["mantle"]};
    border: 1px solid {C["surface2"]};
    border-radius: 10px;
}}

QFrame#Card:hover {{
    border-color: {C["mauve"]};
    background-color: {C["surface0"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   DIALOGE
   ═══════════════════════════════════════════════════════════════════════════════ */

QMessageBox {{
    background-color: {C["base"]};
}}

QMessageBox QLabel {{
    color: {C["text"]};
    font-size: 13px;
}}

QMessageBox QPushButton {{
    min-width: 80px;
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   CHECKBOXEN
   ═══════════════════════════════════════════════════════════════════════════════ */

QCheckBox {{
    color: {C["text"]};
    spacing: 8px;
    font-size: 13px;
}}

QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border: 1.5px solid {C["surface2"]};
    border-radius: 5px;
    background-color: {C["surface0"]};
}}

QCheckBox::indicator:hover {{
    border-color: {C["mauve"]};
}}

QCheckBox::indicator:checked {{
    background-color: {C["mauve"]};
    border-color: {C["mauve"]};
    image: url("{_icon('check', '#FFFFFF')}");
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   TOOLTIP
   ═══════════════════════════════════════════════════════════════════════════════ */

QToolTip {{
    background-color: {C["surface1"]};
    color: {C["text"]};
    border: 1px solid {C["surface2"]};
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 12px;
}}


/* ═══════════════════════════════════════════════════════════════════════════════
   SZENEN-LEISTE (Hauptfenster)
   ═══════════════════════════════════════════════════════════════════════════════ */

QWidget#SceneBar {{
    background: {C["mantle"]};
    border-bottom: 1px solid {C["border"]};
}}

QWidget#SceneBar QLabel {{
    color: {C["subtext0"]};
    font-size: 12px;
}}

QTabBar#SceneTabs {{
    border: none;
}}

QTabBar#SceneTabs::tab {{
    background: transparent;
    color: {C["subtext1"]};
    padding: 6px 16px;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    font-size: 12px;
    font-weight: 500;
}}

QTabBar#SceneTabs::tab:selected {{
    color: {C["mauve"]};
    border-bottom: 2px solid {C["mauve"]};
}}

QTabBar#SceneTabs::tab:hover:!selected {{
    color: {C["text"]};
}}

/* ═══════════════════════════════════════════════════════════════════════════════
   HAUPTFENSTER (Seitenleiste, Arbeitsfläche, Inspektor, Katalog)
   ═══════════════════════════════════════════════════════════════════════════════ */

QFrame#Sidebar, QFrame#CatalogPanel, QListWidget#PrefNav {{
    background: {C["side"]};
    border: none;
}}

QFrame#Sidebar {{ border-right: 1px solid {C["border"]}; }}
QFrame#CatalogPanel {{ border-left: 1px solid {C["border"]}; }}
QListWidget#PrefNav {{ border-right: 1px solid {C["border"]}; padding: 12px 8px; }}

QLabel#SectionLabel {{
    color: {C["overlay1"]};
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.06em;
    padding-left: 4px;
}}

QListWidget#PageList, QListWidget#PrefNav {{
    background: transparent;
    border: none;
    padding: 0;
    outline: none;
}}

QListWidget#PageList::item, QListWidget#PrefNav::item {{
    color: {C["text"]};
    padding: 5px 6px;
    border-radius: 7px;
    margin: 1px 0;
}}

QListWidget#PageList::item:selected, QListWidget#PrefNav::item:selected {{
    background: {C["accentSoft"]};
    color: {C["mauve"]};
    font-weight: 600;
}}

QListWidget#PageList::item:hover:!selected, QListWidget#PrefNav::item:hover:!selected {{
    background: {C["hover"]};
}}

QFrame#Canvas, QStackedWidget#SceneStack, QScrollArea#CanvasScroll,
QScrollArea#CanvasScroll > QWidget > QWidget {{
    background: {C["canvas"]};
}}

QLabel#PageTitle {{
    font-size: 19px;
    font-weight: 700;
    color: {C["text"]};
}}

QLabel#Chip, QPushButton#ChipButton {{
    background: {C["mantle"]};
    color: {C["subtext0"]};
    border: 1px solid {C["border"]};
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11px;
    min-height: 0;
}}

QPushButton#ChipButton:hover {{ color: {C["text"]}; border-color: {C["mauve"]}; }}
QPushButton#ChipButton[active="true"] {{ color: {C["mauve"]}; background: {C["accentSoft"]}; border-color: transparent; }}

QFrame#Inspector, QScrollArea#InspectorScroll, QScrollArea#InspectorScroll > QWidget > QWidget {{
    background: {C["mantle"]};
}}

QScrollArea#InspectorScroll {{ border-top: 1px solid {C["border"]}; }}

QFrame#Inspector QDialog, QFrame#Inspector QScrollArea, QFrame#Inspector QScrollArea > QWidget > QWidget {{
    background: {C["mantle"]};
}}

QFrame#Inspector QGroupBox {{
    background: {C["base"]};
}}

QLabel#EmptyHint {{
    color: {C["overlay1"]};
    font-size: 13px;
    padding: 40px;
}}

QTreeWidget#Catalog {{
    background: transparent;
    border: none;
    outline: none;
    font-size: 12px;
}}

QTreeWidget#Catalog::item {{
    padding: 4px 2px;
    border-radius: 6px;
    color: {C["text"]};
}}

QTreeWidget#Catalog::item:hover {{ background: {C["hover"]}; }}
QTreeWidget#Catalog::item:selected {{ background: {C["accentSoft"]}; color: {C["text"]}; }}
QTreeWidget#Catalog::branch {{ background: transparent; image: none; border: none; }}

QFrame#Segment {{
    background: {C["side"]};
    border: 1px solid {C["border"]};
    border-radius: 8px;
}}

QPushButton#SegButton {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {C["subtext0"]};
    padding: 4px 14px;
    min-height: 0;
    font-weight: 600;
}}

QPushButton#SegButton:checked {{
    background: {C["mantle"]};
    color: {C["text"]};
    border: 1px solid {C["border"]};
}}

QPushButton#ToolButton {{
    background: transparent;
    border: none;
    border-radius: 7px;
    color: {C["subtext0"]};
    font-size: 15px;
    padding: 0;
    min-height: 0;
}}

QPushButton#ToolButton:hover {{ background: {C["hover"]}; color: {C["text"]}; }}

QLabel#SyncPill {{
    color: {C["subtext0"]};
    background: {C["hover"]};
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#SyncPill[ok="true"] {{ color: {C["green"]}; background: {C["okSoft"]}; }}

QWidget#ButtonSlot[selected="true"] {{
    border: 2.5px solid {C["mauve"]};
}}

QWidget#NavButtonSlot[selected="true"] {{
    border: 2px solid {C["mauve"]};
}}

QTableWidget {{
    background: {C["mantle"]};
    border: 1px solid {C["border"]};
    border-radius: 8px;
    gridline-color: {C["border"]};
    selection-background-color: {C["accentSoft"]};
    selection-color: {C["text"]};
    outline: none;
}}

QTableWidget::item {{ padding: 4px 8px; border-bottom: 1px solid {C["border"]}; }}

QHeaderView::section {{
    background: {C["mantle"]};
    color: {C["overlay1"]};
    border: none;
    border-bottom: 1px solid {C["border"]};
    padding: 6px 8px;
    font-size: 11px;
    font-weight: 700;
}}

QSplitter::handle {{ background: {C["border"]}; }}

QMenu {{
    background: {C["mantle"]};
    color: {C["text"]};
    border: 1px solid {C["border"]};
    border-radius: 8px;
    padding: 4px;
}}

QMenu::item {{ padding: 5px 16px; border-radius: 5px; }}
QMenu::item:selected {{ background: {C["mauve"]}; color: #FFFFFF; }}

/* Ereignis-Log: bewusst immer dunkel wie ein Terminal (farbige Präfixe) */
QTextEdit#LogView {{
    background: #1C1C1E;
    color: #E5E5E7;
    border: 1px solid {C["border"]};
    border-radius: 6px;
}}
"""


class _ThemeNotifier(QObject):
    changed = Signal(str)   # "light" oder "dark"


notifier = _ThemeNotifier()
_mode = THEME_SYSTEM
_hooked = False


def resolve(mode: str) -> str:
    """system → light/dark nach macOS-Einstellung."""
    if mode in (THEME_LIGHT, THEME_DARK):
        return mode
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        return THEME_LIGHT if scheme == Qt.ColorScheme.Light else THEME_DARK
    except Exception:
        return THEME_DARK


def current() -> str:
    return _current


def _palette() -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window:          C["base"],
        QPalette.ColorRole.WindowText:      C["text"],
        QPalette.ColorRole.Base:            C["surface0"],
        QPalette.ColorRole.AlternateBase:   C["mantle"],
        QPalette.ColorRole.Text:            C["text"],
        QPalette.ColorRole.Button:          C["surface1"],
        QPalette.ColorRole.ButtonText:      C["text"],
        QPalette.ColorRole.ToolTipBase:     C["surface1"],
        QPalette.ColorRole.ToolTipText:     C["text"],
        QPalette.ColorRole.PlaceholderText: C["overlay0"],
        QPalette.ColorRole.Highlight:       C["mauve"],
        QPalette.ColorRole.HighlightedText: "#FFFFFF",
        QPalette.ColorRole.Link:            C["mauve"],
        # Fusion zeichnet Kanten (z. B. Reiterleiste) mit diesen Rollen; Standard wäre weiß
        QPalette.ColorRole.Light:           C["border"],
        QPalette.ColorRole.Midlight:        C["border"],
        QPalette.ColorRole.Mid:             C["border"],
        QPalette.ColorRole.Dark:            C["border"],
        QPalette.ColorRole.Shadow:          C["border"],
    }
    for role, col in roles.items():
        pal.setColor(role, QColor(col))
    return pal


def apply_theme(app, mode: str = None):
    """
    Setzt Palette und Stylesheet für die ganze App. mode: system | light | dark.
    Ohne mode wird die zuletzt gesetzte Einstellung neu angewandt (z. B. nach
    einem Wechsel des macOS-Erscheinungsbilds).
    """
    global _current, _mode, _hooked
    if mode is not None:
        _mode = mode if mode in PALETTES or mode == THEME_SYSTEM else THEME_SYSTEM
    resolved = resolve(_mode)
    C.clear()
    C.update(PALETTES[resolved])
    _current = resolved
    app.setPalette(_palette())
    app.setStyleSheet(build_style())
    if not _hooked:
        try:
            app.styleHints().colorSchemeChanged.connect(
                lambda _s: _mode == THEME_SYSTEM and apply_theme(app))
            _hooked = True
        except Exception:
            pass
    notifier.changed.emit(resolved)


# Rückwärtskompatibel (take_screenshots.py u. a.): Stylesheet des Standard-Themes
APP_STYLE = build_style()
