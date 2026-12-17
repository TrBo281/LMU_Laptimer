# LMU Laptimer

Native Android-App für **Le Mans Ultimate** mit Desktop-Bridge: Bestzeiten-Archiv,
Rennstrategie-Rechner, Live-Dashboard und Analyse – ohne Cloud, ohne Account.

**Version 1.3.0** – Stand Dezember 2026

```
LMU (Windows)
  ├─ Shared Memory "LMU_Data"  → 50 Hz Physik (Inputs, Reifen, Fuel, VE)
  └─ lokale REST-API           → Session, Standings, Garage (optional)
        ↓
Bridge  (Python + FastAPI, WLAN)
  • liest Telemetrie, erkennt Runden/Sektoren, zeichnet mit 50 Hz auf
  • lokaler HTTP- + WebSocket-Server, Token-Pairing
        ↓
Android (Kotlin + Jetpack Compose, SQLite = Master)
  • Live, Bestzeiten, Strategie, Analyse, Bridge
```

## Schnellstart

Die ausführliche Anleitung steht in **[ANLEITUNG.md](ANLEITUNG.md)**.

```text
bridge\setup.cmd        einmalig: venv + Abhängigkeiten
bridge\start_demo.cmd   ohne LMU starten (synthetische Runden)
bridge\start_lmu.cmd    mit laufendem LMU
bridge\start_auto.cmd   Wächter: Bridge startet mit LMU automatisch
bridge\autostart_ein.cmd  Wächter mit Windows starten
bridge\probe.cmd        prüft, ob LMU Telemetrie publiziert
android\build_apk.cmd   Debug-APK bauen
android\install_apk.cmd APK per USB installieren
```

Die Bridge zeigt beim Start URL, Pairing-Seite und Token. In der App unter
**Bridge** eintragen, testen, synchronisieren. Emulator: `http://10.0.2.2:8756`.

## Was implementiert ist

| Bereich | Status |
|---|---|
| Shared-Memory-Reader (`LMU_Data`, native LMU-Strukturen) | fertig, auf diesem Rechner nicht gegen LMU verifizierbar |
| Runden-/Sektor-Erkennung inkl. Outlap-Ausschluss, Lap-Samples (50 Hz) | fertig, getestet |
| Spool + Ack-Sync, HTTP/WS-API | fertig, getestet |
| Bridge-Fenster auf dem PC (Live, Tank, Reifen, Speicher, Verknüpfungen) | fertig, lokal gestartet |
| Sprachansagen (Flaggen, Tank, Bestzeit, Restzeit, Boxenstopp, Strafen) | fertig, Regeln getestet |
| Bridge: Setup-Archiv mit App-Abgleich, Auto-Zuordnung, Import/Export | fertig, getestet |
| Bridge: fairer Setup-Vergleich (Filter, Konfidenz, Sicherheitshinweis) | fertig, getestet |
| Bridge: Kurven-Coaching und Live-Renningenieur | fertig, Regeln getestet, auf dem Rig hörbar/prüfbar |
| Bridge: Stint-Prognose (Fuel, VE, Reifen, Boxenfenster) | fertig, getestet |
| Bridge: Session-Bericht als Markdown | fertig, getestet |
| Bridge: Wetter-Empfehlung (trocken/feucht/nass) | fertig, getestet |
| Bridge: Fortschrittsverlauf pro Strecke/Fahrzeug | fertig, getestet |
| Demo-Datenquelle | fertig |
| Android: 6 Tabs, dunkles Pitwall-Theme, Querformat-Rig-Modus, Nachtmodus | fertig |
| Android: Sync + SQLite-Archiv, Bestzeiten | fertig |
| Android: Archivfilter + Session-Browser | fertig |
| Android: Live-Dashboard (Reifen, Fuel+VE, Delta, Stint-Timer, Boxenfenster, Alarme, Querformat-Cockpit mit großem Gang und Rundenzeit) | fertig |
| Android: Echtzeit-Livefeed per WebSocket (REST-Fallback) | fertig |
| Android: Live-Delta gegen eigene Referenzrunde | fertig |
| Android: Flaggen-Tab (Vollbild-Flagge mit Sektoren) | fertig |
| Android: Runden-Detail mit Speed-Trace, Delta-Kurve und Distanz-Heatmap | fertig |
| Android: Bestzeiten getrennt nach Fahrzeug, Klasse und trocken/nass | fertig |
| Android: Strategierechner (Fuel+VE, Stints, Stopps, Boxenstopp-Rechner, Archiv-Presets) | fertig |
| Android: Endurance-Planer + Setup-Log, Abgleich mit dem Bridge-Archiv | fertig, APK gebaut |
| Android: Live-Plan, Boxenstopp- und Stint-Erkennung | fertig |
| Android: Timing-Tower aus dem LMU-Scoring-Block | fertig, nur auf dem Rig real prüfbar |
| Android: Reifenziele + Wetterpanel mit 30-s-Trend | fertig |
| Android: JSON-Export/Import (Sessions, Runden, Setups) | fertig |
| Android: QR-Pairing + Versionsanzeige | fertig |
| Android: Auto-Sync im Hintergrund (WorkManager) | fertig |
| Android: Demo-Sessions erkennen und löschen | fertig |
| Android: Konsistenz + theoretisch beste Runde | fertig |
| Rundenqualität in Bridge und App (Teleport, Boxenfahrt, Gelb, Ausreisser) | fertig, getestet |
| Bridge: Neustart der Session ohne neue Session-Datei | fertig, getestet |
| Bridge: Nachlauf für alte Runden (Reset, unvollständig) | fertig, getestet |
| Android: Streckenkarte pro Strecke mit Bremszonen und Hotspots | fertig, auf dem Handy nicht angesehen |
| Android: tägliche Sicherung (7 Kopien) mit Prüfung | fertig, auf dem Handy nicht angesehen |
| CI: Bridge-Tests und App-Tests bei jedem Push, APK am Release | fertig, beide Workflows grün |
| DuckDB-Import (LMU 1.2) | offen |
| Hue-Flaggenlampe | offen (Hue Bridge + App-Key nötig) |

## Release-Notizen 1.3.0

**Neu**

- **Live-Cockpit:** Im Querformat steht der Gang groß in der Mitte, die
  Rundenzeit darunter, das Delta oben, die Reifen links und eine kleine Flagge
  rechts. Der Timing-Tower lässt sich ein- und ausklappen.
- **Schnellere Live-Werte:** Geschwindigkeit, Gang und Rundenzeit kommen über
  den WebSocket mit bis zu 50 Hz; die übrigen Werte bleiben bei 30 Hz.
- **Flaggen-Tab:** Nur noch Flagge und Sektoren – die Flagge füllt den ganzen
  Bildschirm.

**Geändert**

- **FCY/Safety-Car entfernt:** LMU hat kein FCY und kein Safety-Car. Die
  Erkennung, die Texte und der 85-%-Verbrauchsrabatt unter Gelb sind entfernt.

**Versionen**

- App und Bridge zeigen 1.3.0.
- Der 1.2.1-Stand bleibt als Tag `v1.2.1`.

## Release-Notizen 1.2.1

**Behoben**

- **Zeiten-Tab:** Absturz beim Laden der Bestzeiten (`no such column: carClass`) behoben; neuer Test dazu.
- **Streckenkarte:** Einzahl/Mehrzahl („1 Runde“) und der Hinweis „der Rest hat keine Telemetrie im Cache“ erscheinen nur, wenn er zutrifft.
- **Bridge:** Die mDNS-Suche blockiert den Start nicht mehr. Die Bridge wartet länger auf den Server und nennt den Grund klar, wenn der Port wirklich belegt ist.

## Release-Notizen 1.2.0

**Neu**

- **Rundenqualität:** Die Bridge nennt für jede Runde den Grund – ungültig,
  Reset, Boxenfahrt, Gelbphase, zu kurz, langsam. Die App zeigt die Marke in
  der Runden-Liste und im Runden-Detail als Pillen.
- **Neustart der Session:** Ein Renn-Neustart oder der Weg zurück in die Garage
  bleibt eine Session; Boxenstopps, Stint-Nummer und Archiv bleiben erhalten.
- **Streckenkarte:** Im Analyse-Tab, pro Strecke gelernt, mit Bremszonen und den
  drei Stellen mit dem größten wiederkehrenden Zeitverlust.
- **Sicherung:** Die App sichert ihr Archiv einmal pro Tag in den App-Ordner,
  sieben Kopien, jede prüfbar.
- **Nachlauf:** `bridge\backfill_reasons.cmd` ergänzt für alte Runden die
  sicheren Gründe **RESET** und **UNVOLLST.** aus den gespeicherten Spuren. Der
  Abgleich holt fehlende Gründe einmalig nach.

**Entwicklung**

- GitHub Actions: Bridge-Tests und App-Unit-Tests bei jedem Push; ein Tag `v*`
  hängt die Debug-APK an das Release.
- `tools/check_version.py` prüft, dass README, App und Bridge dieselbe Version
  tragen.
- Die App-Datenbank zieht auf Version 9 nach; vorhandene Runden bleiben.

**Versionen**

- App und Bridge zeigen 1.2.0.
- Der 1.1.0-Stand bleibt als Tag `v1.1.0`.
## Release-Notizen 1.1.0

**Neu**

- **Setups:** Archiv, Abgleich zur App, Auto-Zuordnung der Stints, Import von
  `.svm` und JSON, fairer Vergleich mit Filtern, Konfidenz und Sicherheitshinweis.
- **Werkstatt:** Session-Bericht als Markdown, Stint-Vergleich – auch über zwei
  Sessions mit gleicher Strecke und gleichem Fahrzeug –, Stint-Prognose für Tank,
  VE und Reifen, Kurven-Coaching, Wetter-Empfehlung und Fortschritt pro Strecke
  und Fahrzeug.
- **Renningenieur:** Zeile **FUNK** mit dem wichtigsten Live-Hinweis.
- **App:** Strategie und Setup-Log nutzen die neuen Bridge-Daten.

**Versionen**

- App und Bridge zeigen 1.1.0.
- Der 1.0.0-Stand bleibt als Tag `v1.0.0`.

## Tests und Release

Lokal:

```powershell
cd bridge
.venv\Scripts\python.exe -m pytest tests -q

cd ..\android
.\gradlew.bat :app:testDebugUnitTest
```

Auf GitHub laufen bei jedem Push zwei Jobs: die Bridge-Tests (`pytest`)
und die App-Unit-Tests (`gradlew :app:testDebugUnitTest`). Ein Tag `v*`
hängt die Debug-APK automatisch an das Release. Vorher prüft
`tools/check_version.py`, dass README, App und Bridge dieselbe Version
tragen.

## Wichtige Hinweise

- **Auf diesem Rechner ist LMU nicht installiert.** Der Shared-Memory-Pfad ist
  gegen die offizielle Struktur (S397 `SharedMemoryInterface.hpp`) implementiert,
  aber nur auf dem Rig real verifizierbar. Dort zuerst
  `bridge/scripts/probe.py` ausführen.
- Die REST-API von LMU ist undokumentiert. Die Bridge behandelt sie als optional.
- Alles läuft im lokalen WLAN; die Bridge schreibt nur auf ausdrücklichen Aufruf
  in die Registry (Autostart).
- Rundenqualität und Neustart-Erkennung sind gegen synthetische Frames
  getestet. Ob LMU beim Renn-Neustart die Zeit wirklich zurücksetzt, zeigt
  erst ein Lauf am Rig.
