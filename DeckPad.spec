# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller-Spec für DeckPad.app (macOS)

Bauen:
    pyinstaller DeckPad.spec

Ergebnis: dist/DeckPad.app
"""

from PyInstaller.utils.hooks import collect_submodules, collect_data_files

# ── PyObjC: alle Sub-Module sammeln ───────────────────────────────────────────
_pyobjc_hidden = (
    collect_submodules("objc") +
    collect_submodules("Foundation") +
    collect_submodules("AppKit") +
    collect_submodules("Quartz") +
    collect_submodules("CoreFoundation")
)

_pyobjc_datas = (
    collect_data_files("objc") +
    collect_data_files("Foundation") +
    collect_data_files("AppKit") +
    collect_data_files("Quartz") +
    collect_data_files("CoreFoundation")
)

# ── Analyse ───────────────────────────────────────────────────────────────────

a = Analysis(
    ["app_main.py"],
    pathex=["."],
    binaries=[],
    datas=[
        # Button-Bibliothek (read-only, wird beim ersten Start in User-Data kopiert)
        ("data/library/buttons.json", "data/library"),
        # Generische Seiten-Presets (wird beim ersten Start in User-Data kopiert)
        ("data/library/pages/logic_pro_transport.json", "data/library/pages"),
        ("data/library/pages/logic_pro_files.json",     "data/library/pages"),
        ("data/library/pages/systemmonitor.json",       "data/library/pages"),
        ("data/library/pages/talent_cameras.json", "data/library/pages"),
        ("data/library/pages/camera_setup.json", "data/library/pages"),
        ("data/library/pages/obsbot_regie.json", "data/library/pages"),
        ("data/library/pages/obsbot_kamera.json", "data/library/pages"),
        ("data/library/pages/obsbot_tail.json", "data/library/pages"),
        # Statuszeile für Claude Code (liefert die Kontingente in Prozent)
        ("tools/claude_limits_statusline.py",           "tools"),
        # SF-Symbol-Icons für Bibliotheks-Buttons
        ("assets/icons",              "assets/icons"),
        # App-Icon (für Tray-Icon-Fallback)
        ("assets/DeckPad.icns",       "assets"),
    ] + _pyobjc_datas,
    hiddenimports=[
        # Eigene Module (lazy imports via menu_bar._start_hid etc.)
        "app.menu_bar",
        "livedata", "psutil",
        "talent", "talentpreview", "tailcam",
        "builtin_plugins", "obsbot_plugin", "app.editors", "app.obsbot_editor", "app.obsbot_settings",
        "app.config_window",
        "app.hid_thread",
        "app.button_editor",
        "app.library_panel",
        "app.scene_widget",
        "app.styles",
        "app.log_window",
        "config.config_manager",
        "log_sink",
        "autostart",
        "actions",
        "icons",
        "akp03e",
        "akp05",
        "devices",
        # Neue Module (Hauptfenster, Überwachung, Laufzeit, Import)
        "app.preferences",
        "app.action_widgets",
        "monitoring",
        "runtime",
        "keychain",
        "sdprofile_import",
        "plugins_loader",
        "certifi",
        "importlib.util",
        "urllib.request",
        "concurrent.futures",
        "ssl",
        "zipfile",
        # PIL
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageFont",
        "PIL.ImageOps",
        "PIL.JpegImagePlugin",
        "PIL.PngImagePlugin",
        # PySide6
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        # PyObjC
        "objc",
        "Foundation",
        "AppKit",
        "Quartz",
        "Quartz.CoreGraphics",
        "CoreFoundation",
        # urllib braucht email (für Header-Verarbeitung)
        "email",
        "email.mime",
    ] + _pyobjc_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "unittest",
        "xmlrpc", "pydoc", "doctest", "difflib",
        "matplotlib", "numpy", "scipy", "pandas",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DeckPad",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,          # UPX kann PyObjC-Binaries beschädigen → aus
    console=False,      # Kein Terminal-Fenster
    icon="assets/DeckPad.icns",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="DeckPad",
)

app = BUNDLE(
    coll,
    name="DeckPad.app",
    icon="assets/DeckPad.icns",
    bundle_identifier="app.deckpad",
    version="0.2.0",
    info_plist={
        "CFBundleName":               "DeckPad",
        "CFBundleDisplayName":        "DeckPad",
        "CFBundleShortVersionString": "0.2.0",
        "CFBundleVersion":            "0.2.0",
        "NSPrincipalClass":           "NSApplication",
        "NSHighResolutionCapable":    True,
        "LSUIElement":                True,   # Kein Dock-Icon (Menu-Bar-Only)
        "LSMinimumSystemVersion":     "13.0",
        "NSAppleEventsUsageDescription":   "DeckPad benötigt Apple Events für Systemaktionen.",
        "NSAccessibilityUsageDescription": "DeckPad sendet Tastaturkürzel und Scroll-Aktionen an andere Apps.",
    },
)
