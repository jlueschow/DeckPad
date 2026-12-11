"""
Wählt den passenden Editor für Taste, Regler oder Leistenzone: den eines eingebauten Plugins,
wenn das Element dazu gehört, sonst den allgemeinen.

Ein Editor kann mit done(SWITCH) zu einem anderen wechseln. Er setzt vorher
  switch_to   = Plugin-ID oder "" (allgemeiner Editor)
  switch_data = die Daten, mit denen der neue Editor startet.
"""

SWITCH = 2


def make(kind: str, data: dict, parent=None, force=None):
    """force=None: selbst entscheiden; "" = allgemeiner Editor; sonst Plugin-ID."""
    import builtin_plugins
    pid = builtin_plugins.owner(kind, data) if force is None else force
    if pid:
        return builtin_plugins.editor(pid, kind, data, parent)
    from app.button_editor import ButtonEditorDialog, KnobEditorDialog, NavButtonEditorDialog
    if kind == "button":
        return ButtonEditorDialog(data, parent)
    if kind == "knob":
        return KnobEditorDialog(data, parent)
    return NavButtonEditorDialog(data, parent)


def run(kind: str, data: dict, parent=None):
    """Modal bearbeiten. Ergebnis (result_data) oder None bei Abbruch."""
    force = None
    while True:
        dlg = make(kind, data, parent, force)
        code = dlg.exec()
        if code == SWITCH:
            force, data = dlg.switch_to, dlg.switch_data
            continue
        return dlg.result_data if code else None


def request_switch(dlg, pid: str, data: dict):
    dlg.switch_to, dlg.switch_data = pid, data
    dlg.done(SWITCH)
