# DeckPad – Plan für Oberfläche und neue Funktionen (Entwurf 06.12.2026)

Mockups: `01_hauptfenster_hell.png`, `02_hauptfenster_dunkel.png`, `03_einstellungen_ueberwachung.png` (Quelle: `mockup.html`, Parameter `?screen=main|prefs&theme=light|dark`).
Alle Namen, IPs und Werte in den Mockups sind Beispiele.

## 1. Befund: was an der heutigen Oberfläche stört

- Drei Navigationsebenen übereinander: Haupt-Reiter (Szenen, Seiten-Bibliothek, Button-Bibliothek, Einstellungen), darunter Szenen-Reiter, dazu `<<`/`>>` zum Verschieben. Bei sieben Seiten läuft die Reiterzeile über.
- Bearbeiten nur über modale Dialoge. Man sieht beim Bearbeiten das Gerät nicht mehr und muss für jede Taste auf und zu.
- Das Gerät belegt ein Drittel der Fläche, der Rest ist leer. Beim AKP05 (10 Tasten, Leiste, 4 Regler) wird es noch enger und unübersichtlicher.
- Optische Fehler: schwarze Kästen hinter Labels (QLabel ohne transparenten Hintergrund), Gruppen-Titel als Pillen, Regler ohne Beschriftung zeigen „—“, „Zurueck“ ohne Umlaut, Header mit dunklen Blöcken.
- „Auf Gerät laden“ als eigener Knopf: Man weiß nie, ob das Gerät den Stand schon hat.
- Einstellungen sind ein Reiter zwischen Inhalten statt eines eigenen Fensters (macOS-Konvention: ⌘,).
- Nur Dunkel, fest verdrahtet in `styles.py` (595 Zeilen mit festen Farbwerten).

## 2. Neues Bedienkonzept (siehe Mockups)

Aufbau wie beim Stream-Deck-Programm, weil das Muster bekannt ist und sich bewährt hat:

| Bereich | Inhalt |
|---|---|
| Titelleiste | Geräteumschalter AKP05 / AKP03E mit Verbindungspunkt, Sync-Status („Auf dem Gerät“), Hell/Dunkel, Ereignis-Log, Einstellungen |
| Links | Seitenliste mit Mini-Vorschau, Drag & Drop zum Sortieren, Hinweis bei automatischem Wechsel („bei Lightroom Classic“). Darunter Bibliothek (Seiten-Vorlagen, eigene Tasten) |
| Mitte oben | Gerät maßstabsgetreu mit Live-Vorschau. Taste anklicken = auswählen, ziehen = tauschen |
| Mitte unten | Inspektor für die gewählte Taste/Zone/Regler, ohne Dialog. Reiter: Aktion, Aussehen, Druckverhalten. Rechts eine Live-Kachel |
| Rechts | Aktionskatalog mit Suche und Kategorien, Aktion per Drag & Drop auf eine Taste |

Weitere Punkte:
- Änderungen gehen sofort aufs Gerät (Statusanzeige statt Knopf), ⌘Z macht rückgängig.
- Einstellungen als eigenes Fenster mit Seitenleiste: Allgemein, Darstellung, Geräte, Überwachung, Dante DDM, Home Assistant, Ereignis-Log.
- Theme: System / Hell / Dunkel. Standard folgt macOS. Das Gerät selbst bleibt in beiden Themes dunkel dargestellt, weil die echten Tasten so aussehen.
- Technisch: Farben als Tokens (zwei Paletten), Stylesheet aus einer Vorlage erzeugen, bei `QStyleHints.colorSchemeChanged` neu setzen. LCD-Bilder sind vom Theme unabhängig.

## 3. Funktionsvergleich mit dem Stream Deck

Stand nach meinem Wissen über die Elgato-Software (Version 6/7), nicht frisch recherchiert.

| Funktion | Stream Deck | DeckPad heute | Bewertung für Johannes |
|---|---|---|---|
| Hotkey, App, URL, Shell | ja | ja | vorhanden |
| Mehrfach-Aktion (Schritte, Pausen) | ja | nein | **hoch**: z. B. Studio hochfahren, Teams-Call vorbereiten |
| Umschalter mit zwei Zuständen | ja | nein | **hoch**: Mikrofon, Aufnahme, Routing an/aus |
| Druckverhalten: kurz, lang, doppelt | ja (Key Logic) | nein | mittel: verdoppelt die Belegung, AKP03E hat nur 6 Tasten |
| Profilwechsel nach aktiver App | ja (Smart Profiles) | nein | **hoch**: Lightroom, DAW, Teams |
| Ordner / Unterseiten | ja | nur lineare Szenen | mittel: Seitenliste plus Regler 4 reichen erst mal |
| Timer, Stoppuhr | ja | nein | mittel: Lehre, Aufnahmen |
| Text einfügen | ja | nein | niedrig |
| Dial-Layouts auf der Touch-Leiste (Stream Deck+) | ja | Zonen mit Text/Live-Werten | ausbauen: Sparklines, Status |
| Plugins (HA, OBS, Ping, HTTP …) | Marketplace | nein | **nicht nachbauen**, siehe unten |
| Profil exportieren/teilen | ja | Seiten-Bibliothek | niedrig |
| Dante Routing, Voice Control | nein | ja | Alleinstellung, ausbauen |

## 4. Neue Funktionen, priorisiert

### Prio 1 – Überwachung (der größte Nutzen im Alltag)
Ein gemeinsamer Mechanismus statt vieler Sonderfälle: eine Liste **Überwachungs-Quellen** in den Einstellungen, jede Taste oder Leistenzone zeigt eine davon an.

Quellen-Typen:
1. **Ping / Erreichbarkeit**: Host, Intervall, Farbschwellen nach Antwortzeit, rot erst nach N Fehlversuchen. Beispiele: DDM-Server, Mac Studio, Synology, IP-4c, Internet.
2. **Web-Dienst prüfen**: HTTP-Status und Antwortzeit (Home Assistant, DDM-GraphQL, Weboberflächen).
3. **Befehl mit Status**: beliebiger Befehl, Ausgabe als Wert, Exit-Code als Farbe. Deckt Sonderfälle ab, ohne eigene Typen: Benchmark-Lauf auf dem Mac Studio per SSH, Backup-Status, Git-Status.
4. **Netzwerkdurchsatz** je Schnittstelle (en0 ↑/↓) als Wert und Sparkline auf der Leiste.
5. **Dante-Gerätestatus über DDM**: Geräte online/offline, Clock-Status. Nur über die DDM-API (rechtlicher Rahmen: offizielle APIs, kein direkter Netzzugriff).

Dazu: macOS-Mitteilung bei Ausfall (mit Sperrzeit), Überwachungsblock im Menüleisten-Menü, Prüfung nur, solange eine Quelle angezeigt wird. Alle Prüfungen laufen in einem Worker-Thread, das Ergebnis geht per Signal in den Main-Thread (HIDAPI bleibt im Main-Thread, siehe bekannte Fallstricke).

Abgrenzung: Für Matrix, Racks und Analyse bleibt ein eigenes Netzwerk-Monitoring-Werkzeug zuständig. DeckPad zeigt nur den Blick-Status („alles grün?“) und springt per Tastendruck in die richtige Ansicht.

### Prio 2 – Abläufe
6. **Umschalter** (zwei Zustände, zwei Bilder, optional Zustand aus einer Quelle lesen).
7. **Mehrfach-Aktion** mit Pausen.
8. **Automatischer Seitenwechsel** nach aktiver App, mit Rückkehr zur vorherigen Seite.
9. **Mikrofon stumm** (System-Eingang) mit Anzeige.

### Prio 3 – Integrationen und Kleinkram
10. **Home Assistant**: Dienst auslösen (Licht, Szene), Zustand anzeigen (Solar-Log-Leistung, Thermostat). Über die REST-API mit Long-Lived-Token, Token im Schlüsselbund statt in `config.json`.
11. **Dante Routing-Presets und „Alle trennen“** (steht schon auf der To-do-Liste).
12. **Timer / Stoppuhr**.
13. **Druckverhalten** kurz/lang.
14. **Peakmeter** auf der Leiste (schon zurückgestellt, Core Audio Tap).

### Bewusst nicht
- **Kein Plugin-System / Marketplace.** Für eine Freeware mit einem Hauptnutzer ist das zu viel Aufwand und Pflege. „Befehl mit Status“ und „Web-Dienst“ decken das meiste ab.
- **Keine eigene Netzwerkanalyse** (Paketmitschnitt, Dante-Protokoll). Rechtlich ausgeschlossen und Aufgabe eines eigenen Netzwerk-Monitoring-Werkzeugs.

## 5. Reihenfolge

| Schritt | Inhalt | Warum zuerst |
|---|---|---|
| A | Theme-System (Tokens, hell/dunkel/System) und optische Fehler beheben | Klein, sofort spürbar, Basis für alles Weitere |
| B | Neues Hauptfenster: Seitenliste, Inspektor statt Dialoge, Katalog, Auto-Sync, Einstellungsfenster | Größter Umbau, muss vor neuen Aktionstypen stehen, sonst baut man jeden Editor zweimal |
| C | Überwachung (Quellen, Ping, HTTP, Befehl, Durchsatz, Mitteilungen) | Wichtigste neue Funktion |
| D | Umschalter, Mehrfach-Aktion, Auto-Seitenwechsel, Mikrofon | |
| E | Home Assistant, Dante-Presets, Timer, Druckverhalten | |

Risiko: Schritt B ist ein Umbau von `config_window.py`, `button_editor.py` (1900 Zeilen) und `scene_widget.py`. Ich würde die Editoren schrittweise als Inspektor-Panels herauslösen und das alte Fenster bis zum Ende parallel lauffähig lassen.
