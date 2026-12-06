"""
Icon generator for AKP03E LCD buttons (76×76 px JPEG).

load_app_icon(path) — lädt App-Icon aus .app-Bundle oder Bilddatei.
                      Für Apps mit .icns: Pillow / sips (kein AppKit).
                      Für Apps ohne .icns (Calendar, Notes, Reminders → Assets.car):
                      Fallback via NSWorkspace (macOS Main-Thread, gecacht).
make_icon(label)    — Text/Emoji-Fallback
"""

import io
import os
import plistlib
import subprocess
import tempfile
from PIL import Image, ImageDraw, ImageFont

ICON_SIZE = 76
_BG_DARK  = (28, 28, 36)


def _find_icns(app_path: str) -> str | None:
    """
    Findet die Haupt-.icns-Datei eines .app-Bundles.
    Strategie 1: CFBundleIconFile / CFBundleIconName aus Info.plist
    Strategie 2: Erste .icns-Datei in Contents/Resources als Fallback
    Gibt None zurück wenn nichts gefunden (z. B. Asset-Katalog-only Apps).
    """
    resources_dir = os.path.join(app_path, "Contents", "Resources")

    # Strategie 1: via Info.plist
    plist_path = os.path.join(app_path, "Contents", "Info.plist")
    if os.path.exists(plist_path):
        try:
            with open(plist_path, "rb") as f:
                plist = plistlib.load(f)
            icon_name = (plist.get("CFBundleIconFile") or
                         plist.get("CFBundleIconName") or
                         "AppIcon")
            if not icon_name.endswith(".icns"):
                icon_name += ".icns"
            icns_path = os.path.join(resources_dir, icon_name)
            if os.path.exists(icns_path):
                return icns_path
        except Exception:
            pass  # plist nicht lesbar oder Schlüssel fehlt → Strategie 2

    # Strategie 2: erste .icns-Datei in Resources
    if os.path.isdir(resources_dir):
        for name in sorted(os.listdir(resources_dir)):
            if name.endswith(".icns"):
                return os.path.join(resources_dir, name)

    return None




def _extract_via_nsworkspace(app_path: str) -> str | None:
    """
    Extrahiert das App-Icon über NSWorkspace.iconForFile_ und speichert es als PNG.
    Gedacht für Apps ohne .icns-Datei (Calendar, Notes, Reminders — nutzen Assets.car).

    Nur auf dem Main-Thread aufrufen (AppKit-Voraussetzung).
    Ergebnis wird gecacht in ~/Library/Application Support/DeckPad/icons/<App>.png.
    Gibt den Pfad zur PNG zurück, oder None bei Fehler.
    """
    import sys
    if sys.platform != "darwin":
        return None
    if not os.path.exists(app_path):
        return None

    # Sicherer Dateiname: nur alphanumerisch + Leerzeichen, Bindestriche, Unterstriche
    app_name  = os.path.basename(app_path).replace(".app", "")
    safe_name = "".join(c for c in app_name if c.isalnum() or c in " -_.")

    cache_dir  = os.path.expanduser("~/Library/Application Support/DeckPad/icons")
    os.makedirs(cache_dir, exist_ok=True)
    cache_path = os.path.join(cache_dir, f"{safe_name}.png")

    # Cache-Treffer → sofort zurückgeben
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        return cache_path

    try:
        from AppKit import NSWorkspace, NSBitmapImageRep   # noqa: F401
        ws   = NSWorkspace.sharedWorkspace()
        icon = ws.iconForFile_(app_path)
        if icon is None:
            return None

        # 512 × 512 anfordern — beste verfügbare Repräsentation
        icon.setSize_((512, 512))

        # NSImage → TIFF → NSBitmapImageRep → PNG
        # TIFFRepresentation() benötigt kein lockFocus — nach QApplication-Init sicher
        tiff_data = icon.TIFFRepresentation()
        if not tiff_data:
            return None
        bitmap = NSBitmapImageRep.imageRepWithData_(tiff_data)
        if bitmap is None:
            return None
        # NSBitmapImageFileTypePNG = 4
        png_data = bitmap.representationUsingType_properties_(4, None)
        if not png_data:
            return None

        with open(cache_path, "wb") as f:
            f.write(bytes(png_data))

        return cache_path

    except Exception:
        return None


def _load_via_sips(icns_path: str) -> "Image.Image | None":
    """
    Konvertiert .icns → PNG via sips (macOS-builtin).
    Fallback wenn Pillow die Datei nicht direkt öffnen kann
    (z. B. .icns mit JPEG-2000-Einträgen, die Pillow ohne openjpeg nicht liest).
    """
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        result = subprocess.run(
            ["sips", "-s", "format", "png", icns_path, "--out", tmp_path],
            capture_output=True, timeout=10
        )
        if result.returncode == 0 and os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
            img = Image.open(tmp_path).convert("RGBA")
            img.load()   # in Speicher laden bevor Datei gelöscht wird
            return img
    except Exception:
        pass
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
    return None


def load_app_icon(path: str, size: int = ICON_SIZE, bg: tuple = _BG_DARK,
                  for_device: bool = True, rotation: int = -90) -> bytes:
    """
    Lädt ein Icon aus:
      - einem .app-Bundle  → sucht .icns via Info.plist, Fallback via sips
      - einer Bilddatei    → .icns, .png, .jpg direkt
    for_device=True  → dreht 90° CW für LCD-Display
    for_device=False → natürliche Orientierung (für UI-Vorschau)
    Compositet auf dunklen Hintergrund, gibt JPEG zurück.
    """
    if path.endswith(".app"):
        icns_path = _find_icns(path)
        if not icns_path:
            # Fallback für Apps ohne .icns (Calendar, Notes, Reminders → Assets.car):
            # Icon über NSWorkspace extrahieren und lokal cachen.
            icns_path = _extract_via_nsworkspace(path)
        if not icns_path:
            raise FileNotFoundError(f"Kein Icon in App-Bundle gefunden: {path}")
    else:
        icns_path = path

    # Versuch 1: Pillow direkt
    img = None
    try:
        img = Image.open(icns_path).convert("RGBA")
    except Exception:
        pass

    # Versuch 2: sips als Fallback (macOS-builtin, versteht alle .icns-Formate)
    if img is None and icns_path.endswith(".icns"):
        img = _load_via_sips(icns_path)

    if img is None:
        raise OSError(f"Icon konnte weder per Pillow noch per sips geladen werden: {icns_path}")

    img = img.resize((size, size), Image.LANCZOS)
    if for_device:
        img = img.rotate(rotation, expand=False)   # je Modell (AKP03E: 90° CW, AKP05: 180°)

    background = Image.new("RGB", (size, size), bg)
    background.paste(img, mask=img.split()[3])

    buf = io.BytesIO()
    background.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def make_icon(label: str, symbol: str = "", bg: tuple = (30, 30, 40),
              for_device: bool = True, size: int = ICON_SIZE, rotation: int = -90) -> bytes:
    """
    Text/Emoji-Fallback wenn kein App-Pfad vorhanden.
    for_device=True  → dreht 90° CW (wie load_app_icon) — Standard für Gerät
    for_device=False → natürliche Orientierung — für UI-Vorschau
    """
    k    = size / ICON_SIZE    # Skalierung gegenüber dem 76-px-Layout
    img  = Image.new("RGB", (size, size), bg)
    draw = ImageDraw.Draw(img)

    try:
        # Apple Color Emoji kennt nur feste Bitmap-Größen (u. a. 160) — daher skalieren wir danach.
        font_sym  = ImageFont.truetype("/System/Library/Fonts/Apple Color Emoji.ttc", 36)
        font_text = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", round(12 * k))
    except Exception:
        font_sym  = ImageFont.load_default()
        font_text = font_sym

    cx = size // 2
    if symbol:
        if k != 1:
            # Symbol im 76-px-Layout zeichnen und passend vergrößern
            sym_img = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
            ImageDraw.Draw(sym_img).text((ICON_SIZE // 2, 36), symbol, font=font_sym,
                                         fill=(255, 255, 255), anchor="mm")
            sym_img = sym_img.resize((size, size), Image.LANCZOS)
            img.paste(sym_img, mask=sym_img.split()[3])
        else:
            draw.text((cx, 36), symbol, font=font_sym, fill=(255, 255, 255), anchor="mm")
        draw.text((cx, size - round(8 * k)), label, font=font_text, fill=(200, 200, 200), anchor="mm")
    else:
        draw.text((cx, cx), label, font=font_text, fill=(255, 255, 255), anchor="mm")

    if for_device:
        img = img.rotate(rotation, expand=False)   # je Modell (AKP03E: 90° CW, AKP05: 180°)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


# ── Dante Voice Status Icons ──────────────────────────────────────────────────────
def make_dante_status_icon(status: str, for_device: bool = True,
                           size: int = ICON_SIZE, rotation: int = -90) -> bytes:
    """
    Erzeugt JPEG-Icon für Dante Voice Control Button basierend auf Status.
    Design: dunkler Hintergrund + Farbkreis mit radialem Gradient + Label darunter.
    """
    status_config = {
        "READY":        {"color": (0, 190, 70),    "label": "READY"},
        "REC":          {"color": (220, 60,  60),  "label": "REC"},
        "PROCESSING":   {"color": (220, 150,  40), "label": "…"},
        "ERROR":        {"color": (140, 30,   30), "label": "✗"},
        "DISCONNECTED": {"color": (110, 110, 110), "label": "—"},
    }

    cfg_s  = status_config.get(status, status_config["DISCONNECTED"])
    color  = cfg_s["color"]
    label  = cfg_s["label"]

    bg     = _BG_DARK
    k      = size / ICON_SIZE
    img    = Image.new("RGB", (size, size), bg)
    draw   = ImageDraw.Draw(img)

    # Radial-Gradient-Kreis: helles Zentrum → dunkler Rand
    cx, cy  = size // 2, size // 2 - round(6 * k)
    r_outer = round(26 * k)
    steps   = r_outer
    for i in range(steps, 0, -1):
        t   = i / steps                         # 1.0 = Rand, 0.0 = Zentrum
        # Zentrum: aufgehellt; Rand: leicht abgedunkelt
        bright = 1.0 + 0.45 * (1 - t)          # 1.45 → 1.0
        dark   = 0.55 + 0.45 * (1 - t)         # 0.55 → 1.0  (nur Rand dunkler)
        factor = bright * (1 - t) + dark * t
        rc = tuple(min(255, int(c * factor)) for c in color)
        draw.ellipse(
            [cx - i, cy - i, cx + i, cy + i],
            fill=rc
        )

    # Kleiner Glanz-Fleck oben-links im Kreis
    glare_r = max(4, r_outer // 3)
    gx, gy  = cx - r_outer // 3, cy - r_outer // 3
    glare_color = tuple(min(255, int(c * 1.7)) for c in color)
    glare = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd    = ImageDraw.Draw(glare)
    gd.ellipse([gx - glare_r, gy - glare_r, gx + glare_r, gy + glare_r],
               fill=(*glare_color, 80))
    img.paste(Image.new("RGB", (size, size), bg), mask=Image.new("L", (size, size), 0))
    img   = img.convert("RGBA")
    img.alpha_composite(glare)
    img   = img.convert("RGB")
    draw  = ImageDraw.Draw(img)

    # Label darunter
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", round(11 * k))
    except Exception:
        font = ImageFont.load_default()
    draw.text((cx, size - round(9 * k)), label, font=font, fill=(210, 210, 210), anchor="mm")

    if for_device:
        img = img.rotate(rotation, expand=False)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


# ── Touch-Leiste (AKP05) ──────────────────────────────────────────────────────
def make_strip_image(labels: list, size: tuple = (800, 112), rotation: int = 180) -> bytes:
    """
    Bild für die Touch-Leiste: n gleich breite Zonen mit zentrierter Beschriftung,
    dünne Trennlinien. Leere Beschriftungen bleiben leer. Gibt JPEG zurück.
    """
    w, h = size
    n = max(len(labels), 1)
    zw = w // n
    img  = Image.new("RGB", size, _BG_DARK)
    draw = ImageDraw.Draw(img)
    def _font(px):
        try:
            return ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", px)
        except Exception:
            return ImageFont.load_default()
    for i, text in enumerate(labels):
        if i:
            draw.line([(i * zw, 14), (i * zw, h - 14)], fill=(70, 70, 82), width=2)
        if isinstance(text, tuple) and len(text) >= 6:   # Live-Wert mit Verlauf
            _draw_live_zone(img, draw, i * zw, zw, h, *text[:6])
            continue
        if isinstance(text, tuple):   # Live-Wert: (Titel, Wert, Füllgrad oder None)
            title, value, frac = text[:3]
            cx = i * zw + zw // 2
            draw.text((cx, 22), title, font=_font(18), fill=(150, 150, 165), anchor="mm")
            vpx = 40
            while vpx > 20 and draw.textlength(value, font=_font(vpx)) > zw - 32:
                vpx -= 2
            draw.text((cx, 56 if frac is not None else 68), value, font=_font(vpx),
                      fill=(235, 235, 240), anchor="mm")
            if frac is not None:
                bx0, bx1, by = i * zw + 20, (i + 1) * zw - 20, 92
                draw.rounded_rectangle([bx0, by, bx1, by + 8], 4, fill=(60, 60, 72))
                fill_w = int((bx1 - bx0) * max(0.0, min(1.0, frac)))
                if fill_w > 8:
                    col = (90, 200, 120) if frac < 0.7 else (240, 170, 60) if frac < 0.9 else (235, 80, 70)
                    draw.rounded_rectangle([bx0, by, bx0 + fill_w, by + 8], 4, fill=col)
            continue
        text = (text or "").strip()
        if not text:
            continue
        px = 30
        font = _font(px)
        # Schrift verkleinern, bis der Text in die Zone passt (Rand 16 px je Seite)
        while px > 14 and draw.textlength(text, font=font) > zw - 32:
            px -= 2
            font = _font(px)
        if draw.textlength(text, font=font) > zw - 32:
            while len(text) > 1 and draw.textlength(text + "…", font=font) > zw - 32:
                text = text[:-1]
            text += "…"
        draw.text((i * zw + zw // 2, h // 2), text, font=font, fill=(235, 235, 240), anchor="mm")
    if rotation:
        img = img.rotate(rotation, expand=False)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


# ── Status-Tasten (Überwachung, Umschalter, Timer, Mikrofon) ─────────────────────
_STATE_COLORS = {
    "ok":      ((48, 209, 88),  (16, 16, 18)),
    "warn":    ((255, 159, 10), (42, 29, 8)),
    "bad":     ((255, 69, 58),  (44, 14, 13)),
    "unknown": ((110, 110, 118), (20, 20, 24)),
    "on":      ((10, 132, 255), (12, 32, 62)),
    "off":     ((90, 90, 98),   (18, 18, 22)),
}


def _font(px: int):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", px)
    except Exception:
        return ImageFont.load_default()


def _font_bold(px: int):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", px, index=1)
    except Exception:
        return _font(px)


def _fit(draw, text: str, px: int, max_w: int, bold=False):
    f = (_font_bold if bold else _font)(px)
    while px > 9 and draw.textlength(text, font=f) > max_w:
        px -= 1
        f = (_font_bold if bold else _font)(px)
    if draw.textlength(text, font=f) > max_w:
        while len(text) > 1 and draw.textlength(text + "…", font=f) > max_w:
            text = text[:-1]
        text += "…"
    return text, f


def make_status_icon(title: str, value: str, sub: str = "", state: str = "unknown",
                     for_device: bool = True, size: int = ICON_SIZE, rotation: int = -90) -> bytes:
    """
    Status-Taste: Titel oben, großer Wert in der Mitte, Unterzeile, farbiger Balken unten.
    state: ok | warn | bad | unknown | on | off
    """
    bar, bg = _STATE_COLORS.get(state, _STATE_COLORS["unknown"])
    k = size / ICON_SIZE
    img = Image.new("RGB", (size, size), bg)
    draw = ImageDraw.Draw(img)
    pad = round(5 * k)
    w = size - 2 * pad
    if title:
        t, f = _fit(draw, title, round(10 * k), w)
        draw.text((size // 2, round(10 * k)), t, font=f, fill=(190, 190, 198), anchor="mm")
    v, f = _fit(draw, value or "", round(19 * k), w, bold=True)
    draw.text((size // 2, round(36 * k) if sub else round(40 * k)), v, font=f,
              fill=(255, 255, 255), anchor="mm")
    if sub:
        s, f = _fit(draw, sub, round(9 * k), w)
        draw.text((size // 2, round(55 * k)), s, font=f, fill=(150, 150, 160), anchor="mm")
    draw.rectangle([0, size - round(5 * k), size, size], fill=bar)
    if for_device:
        img = img.rotate(rotation, expand=False)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _draw_live_zone(img, draw, x0: int, zw: int, h: int, title: str, value: str, frac,
                    sub: str, hist: list, color):
    """
    Eine Leistenzone im Stil eines Monitors: Titel (links oben), Zusatz (rechts oben),
    großer Wert mit kleiner Einheit, darunter der Verlauf als Linie mit Fläche.
    """
    pad = 14
    color = tuple(color or (90, 200, 250))
    # Kopfzeile; Pfeile selbst zeichnen (fehlen in der Systemschrift)
    t = (title or "")
    arrow = "down" if "↓" in t else "up" if "↑" in t else None
    t = t.replace("↓", "").replace("↑", "").strip().upper()
    ft = _font(15)
    draw.text((x0 + pad, 16), t, font=ft, fill=(140, 140, 156), anchor="lm")
    if arrow:
        ax = x0 + pad + draw.textlength(t, font=ft) + 9
        if arrow == "down":
            draw.polygon([(ax - 5, 12), (ax + 5, 12), (ax, 20)], fill=color)
        else:
            draw.polygon([(ax - 5, 20), (ax + 5, 20), (ax, 12)], fill=color)
    # Wert + Einheit
    value = value or ""
    num, unit = (value.rsplit(" ", 1) + [""])[:2] if " " in value else (value, "")
    fnum = _font_bold(34)
    while fnum.size > 18 and draw.textlength(num, font=fnum) + draw.textlength(unit, font=_font(16)) > zw - 2 * pad - 6:
        fnum = _font_bold(fnum.size - 2)
    draw.text((x0 + pad, 50), num, font=fnum, fill=(240, 240, 245), anchor="ls")
    nx = x0 + pad + draw.textlength(num, font=fnum) + 5
    if unit:
        draw.text((nx, 50), unit, font=_font(16), fill=(150, 150, 165), anchor="ls")
        nx += draw.textlength(unit, font=_font(16))
    if sub:
        room = x0 + zw - pad - nx - 8
        if room > 30:
            s_, f_ = _fit(draw, sub, 14, int(room))
            draw.text((x0 + zw - pad, 50), s_, font=f_, fill=(140, 140, 156), anchor="rs")
    # Verlauf
    top, bottom = 62, h - 10
    left, right = x0 + pad, x0 + zw - pad
    if hist and isinstance(hist[0], tuple) and hist[0][0] == "now":
        _draw_window_series(draw, hist, left, right, top, bottom, color, frac)
        return
    pts = [v for v in (hist or []) if v is not None]
    if len(pts) >= 2:
        percent = frac is not None
        lo = 0.0
        hi = 100.0 if percent else max(max(pts) * 1.15, 1.0)
        if percent and frac is not None and frac >= 0.9:
            color = (255, 69, 58)
        n = len(pts)
        span = right - left
        coords = [(left + span * k / (n - 1),
                   bottom - (bottom - top) * (min(max(v, lo), hi) - lo) / (hi - lo)) for k, v in enumerate(pts)]
        fill = tuple(int(c * 0.22) for c in color)
        draw.polygon([(left, bottom)] + coords + [(right, bottom)], fill=fill)
        draw.line(coords, fill=color, width=3, joint="curve")
    elif frac is not None:
        by = bottom - 6
        draw.rounded_rectangle([left, by, right, by + 6], 3, fill=(60, 60, 72))
        fw = int((right - left) * max(0.0, min(1.0, frac)))
        if fw > 6:
            draw.rounded_rectangle([left, by, left + fw, by + 6], 3, fill=color)


def _draw_window_series(draw, series, left, right, top, bottom, color, frac):
    """
    Verlauf über das ganze Kontingent-Fenster (x = Fensterbeginn … Reset, y = 0 … 100 %).
    Messpunkte gerade verbunden (dazwischen gab es keine Messung), ab der letzten Messung
    waagerecht bis „jetzt“, danach eine gestrichelte Grundlinie bis zum Reset.
    """
    x_now = series[0][1]
    pts = sorted(p for p in series[1:] if isinstance(p, tuple))
    if frac is not None and frac >= 0.9:
        color = (255, 69, 58)
    span = right - left
    X = lambda x: left + span * max(0.0, min(1.0, x))
    Y = lambda v: bottom - (bottom - top) * max(0.0, min(100.0, v)) / 100.0
    coords = [(X(x), Y(v)) for x, v in pts]
    if coords:
        coords.append((X(x_now), coords[-1][1]))
        fill = tuple(int(c * 0.22) for c in color)
        draw.polygon([(coords[0][0], bottom)] + coords + [(coords[-1][0], bottom)], fill=fill)
        draw.line(coords, fill=color, width=3)
    # Rest des Fensters: gestrichelte Grundlinie, Marke für „jetzt“
    x = X(x_now) + 4
    while x < right:
        draw.line([(x, bottom), (min(x + 4, right), bottom)], fill=(80, 80, 92), width=2)
        x += 9
    draw.line([(X(x_now), top - 2), (X(x_now), bottom)], fill=(110, 110, 124), width=1)
