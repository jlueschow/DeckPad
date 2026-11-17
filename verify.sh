#!/bin/bash
# verify.sh — Prueflauf. Exit-Code 0 = alles bestanden, sonst Fehler.
# Regel: Ein Coding-Agent darf erst "fertig" melden, wenn dieses Skript mit 0 endet
# und die Ausgabe vorliegt.
# Optionen: VERIFY_SMOKE_SECONDS=10 | VERIFY_SKIP_SMOKE=1 | VERIFY_FORCE_SMOKE=1

# ----- Konfiguration dieses Projekts -----
PYTHON="python3"
SRC="."
EXCLUDE="build dist docs"
EMOJI_ALLOW="scenes.py"   # Emoji dort sind Tasten-Icon-Daten fuer die Hardware (PIL), kein Qt-Text
QT=1
PKGS="app"
EXTRA="actions akp03e scenes log_sink icons"
PYTHONPATH_EXTRA=""
ENTRY="$PYTHON app_main.py"
SMOKE=1; SMOKE_NOTE=""
RUNNING_PATTERN="DeckPad.app|app_main.py"   # installierte App haelt die Einzelinstanz-Sperre
SMOKE_SECONDS="${VERIFY_SMOKE_SECONDS:-8}"

# ===================== PRUEFTEIL (fuer alle Projekte identisch, nicht aendern) =====================
# Kanonische Vorlage: "Claude Token-Tracker/verify.sh". Aenderungen am Pruefteil dort machen und
# in die anderen Projekte uebernehmen, nur der Konfigurationskopf oben ist projektspezifisch.

cd "$(dirname "$0")" || exit 2
FAILED=0
step() { printf '\n== %s\n' "$1"; }
ok()   { printf '   OK   %s\n' "$1"; }
fail() { printf '   FAIL %s\n' "$1"; FAILED=1; }
skip() { printf '   SKIP %s\n' "$1"; }

export V_EMOJI_ALLOW="$EMOJI_ALLOW" V_SRC="$SRC" V_EXCLUDE="$EXCLUDE" V_PKGS="$PKGS" V_EXTRA="$EXTRA" V_QT="$QT"
[ -n "$PYTHONPATH_EXTRA" ] && export PYTHONPATH="$PYTHONPATH_EXTRA${PYTHONPATH:+:$PYTHONPATH}"

step "1/5 Syntax"
if "$PYTHON" -B - <<'PY'
import ast, os, pathlib, sys
skip = set(os.environ["V_EXCLUDE"].split()) | {"__pycache__", ".venv", "venv", "node_modules", ".git"}
bad = n = 0
for root in os.environ["V_SRC"].split():
    r = pathlib.Path(root)
    files = [r] if r.is_file() else sorted(r.rglob("*.py"))
    for p in files:
        if skip & set(p.parts):
            continue
        n += 1
        try:
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        except (SyntaxError, UnicodeDecodeError) as e:
            print(f"   {p}: {e}")
            bad += 1
print(f"   {n} Dateien geprueft")
sys.exit(1 if bad else 0)
PY
then ok "keine Syntaxfehler"; else fail "Syntaxfehler (siehe oben)"; fi

step "2/5 Farb-Emoji im Quelltext (Bus Error auf macOS ARM, nur Qt-Projekte)"
if [ "$QT" != "1" ]; then
    skip "kein Qt-Projekt"
elif "$PYTHON" -B - <<'PY'
import os, pathlib, sys
skip = set(os.environ["V_EXCLUDE"].split()) | {"__pycache__", ".venv", "venv", "node_modules", ".git"}
bad = 0
for root in os.environ["V_SRC"].split():
    r = pathlib.Path(root)
    files = [r] if r.is_file() else sorted(r.rglob("*.py"))
    for p in files:
        if skip & set(p.parts) or p.name in os.environ["V_EMOJI_ALLOW"].split():
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if any(ord(c) >= 0x1F000 for c in line):
                print(f"   {p}:{n}: {line.strip()[:80]}")
                bad += 1
sys.exit(1 if bad else 0)
PY
then ok "keine Zeichen ab U+1F000"; else fail "Farb-Emoji gefunden (siehe oben)"; fi

step "3/5 Imports"
if [ -z "$PKGS$EXTRA" ]; then
    skip "keine Module konfiguriert"
elif "$PYTHON" -B - <<'PY'
import importlib, os, pkgutil, sys, traceback
mods = []
if os.environ["V_QT"] == "1":
    # Wie im echten Start: QApplication zuerst, erst danach AppKit/Quartz-Importe
    from PySide6.QtWidgets import QApplication
    _app = QApplication(sys.argv)
for pkg in os.environ["V_PKGS"].split():
    mods.append(pkg)
    p = importlib.import_module(pkg)
    for m in pkgutil.iter_modules(p.__path__):
        if m.name != "__main__":
            mods.append(f"{pkg}.{m.name}")
mods += os.environ["V_EXTRA"].split()
bad = 0
for m in mods:
    try:
        importlib.import_module(m)
    except BaseException:
        print(f"   Import von {m} fehlgeschlagen:")
        print("   " + traceback.format_exc().strip().replace("\n", "\n   "))
        bad += 1
print(f"   {len(mods)} Module importiert")
sys.exit(1 if bad else 0)
PY
then ok "alle konfigurierten Module importierbar"; else fail "Import-Fehler (siehe oben)"; fi

step "4/5 Tests"
if [ -d tests ]; then
    if "$PYTHON" -B -m pytest -q tests 2>/dev/null || "$PYTHON" -B -m unittest discover -q -s tests 2>&1; then
        ok "Tests bestanden"
    else
        fail "Tests fehlgeschlagen"
    fi
else
    skip "kein Ordner tests/ (vorhandene test_*.py werden bewusst nicht ausgefuehrt, sie koennen Hardware, Mikrofon oder Online-Dienste ansprechen)"
fi

step "5/5 Starttest (${SMOKE_SECONDS}s)"
if [ -n "$VERIFY_SKIP_SMOKE" ]; then
    skip "uebersprungen (VERIFY_SKIP_SMOKE gesetzt)"
elif [ "$SMOKE" != "1" ] && [ -z "$VERIFY_FORCE_SMOKE" ]; then
    skip "fuer dieses Projekt abgeschaltet: $SMOKE_NOTE (VERIFY_FORCE_SMOKE=1 erzwingt ihn)"
elif [ -n "$RUNNING_PATTERN" ] && pgrep -f "$RUNNING_PATTERN" >/dev/null 2>&1 && [ -z "$VERIFY_FORCE_SMOKE" ]; then
    skip "eine Instanz laeuft bereits ($RUNNING_PATTERN), Einzelinstanz-Sperre wuerde den Test verfaelschen"
else
    LOG="$(mktemp -t verify-smoke)"
    $ENTRY >"$LOG" 2>&1 &
    PID=$!
    sleep "$SMOKE_SECONDS"
    if kill -0 "$PID" 2>/dev/null; then
        kill "$PID" 2>/dev/null; sleep 1; kill -9 "$PID" 2>/dev/null; { wait "$PID"; } 2>/dev/null
        if grep -q -E "Traceback|Bus error|Segmentation|Fatal" "$LOG"; then
            fail "App lief, schrieb aber Fehler ins Log:"; sed 's/^/   | /' "$LOG" | head -30
        else
            ok "App lief ${SMOKE_SECONDS}s ohne Fehler"
        fi
    else
        { wait "$PID"; } 2>/dev/null; CODE=$?
        fail "App ist vorzeitig beendet (Exit-Code $CODE). Log:"; sed 's/^/   | /' "$LOG" | head -30
    fi
    rm -f "$LOG"
fi

printf '\n'
if [ "$FAILED" -eq 0 ]; then echo "VERIFY: BESTANDEN"; else echo "VERIFY: FEHLGESCHLAGEN"; fi
exit "$FAILED"
