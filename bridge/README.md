# LMU Laptimer – Desktop Bridge

Liest Telemetrie aus Le Mans Ultimate, erkennt Runden und Sektoren und stellt
alles lokal im WLAN für die Android-App bereit.

- **Datenquelle:** LMUs eigene Shared Memory (`LMU_Data`, kein Plugin nötig),
  optional die lokale REST-API für Standings.
- **Fallback:** `--source demo` erzeugt synthetische Le-Mans-Runden, damit App
  und Pipeline ohne Spiel laufen.
- **Speicher:** Spool unter `data/sessions/<session>/`; das Handy ist Master und
  bestätigt Sessions per `POST /api/sessions/{id}/ack`.

## Installation

```powershell
cd bridge
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Auf diesem Rechner liegt Python 3.12 unter
`%LOCALAPPDATA%\Programs\Python\Python312\python.exe`.

## Starten

```powershell
# ohne LMU (Demo-Daten)
.venv\Scripts\python.exe run.py --source demo

# mit LMU (automatisch: Shared Memory, sonst Demo)
.venv\Scripts\python.exe run.py

# nur Shared Memory, kein Demo-Fallback
.venv\Scripts\python.exe run.py --source shmem
```

Die Bridge meldet beim Start URL und Token. Die Pairing-Seite ist nur lokal
erreichbar: <http://127.0.0.1:8756/pair>.

## Fenster auf dem PC

Auf Windows öffnet die Bridge zusätzlich ein Fenster („Bridge-Cockpit“) mit
Quelle, Strecke, Speed, Gang, Delta, Rundenzeiten, Tank, Reifen und
Speicherbelegung. Die Knöpfe öffnen die Pairing-Seite, die Engineer-Ansicht,
den Datenordner; „Token kopieren“ legt den Token in die Zwischenablage.

- Das Fenster liest direkt aus dem laufenden Prozess, nicht über HTTP. Es
  braucht also keinen Token.
- **Beenden** im Fenster beendet die Bridge sauber.
- Ohne Fenster starten: `--no-ui` oder `LMU_BRIDGE_UI=0` (z. B. für einen
  Server ohne Bildschirm).

## Sprachansagen

Die Bridge spricht kurze Renninfos über die Windows-Stimme:

- Flaggen: Gelb (mit Sektor oder Safety Car), Blau, Rot, Zielflagge und Grün
- Kraftstoff: Restrunden bei 3, 1,5 und 0,8 Runden
- neue Bestzeit, Restzeit (5 Minuten und 1 Minute), Boxenstopps und Strafen

Die Ansagen sind beim normalen Start an und laufen nur auf Windows.
Ausschalten mit `--no-voice` oder `LMU_BRIDGE_VOICE=0`; im Bridge-Fenster gibt
es den Knopf „Sprache“. Die Bridge nimmt eine deutsche Windows-Stimme, wenn
eine installiert ist, sonst die Standardstimme.

## Setup-Vergleich

Im Bridge-Fenster **Setups** drücken. Dort Setups anlegen (Name, Fahrzeug,
Strecke, Werte als `Schlüssel=Wert`, Notizen), eine Session wählen und ihre
Stints einem Setup zuordnen. Der Vergleich zeigt die geänderten Werte und die
gefahrenen Ergebnisse:

- **Beste Runde:** die schnellste gültige Runde jedes Setups.
- **Ganzer Stint:** alle gültigen Runden der verknüpften Stints mit Bestzeit,
  Schnitt, Streuung, Topspeed, Tank und VE pro Runde sowie Reifenverschleiß.

Outlaps zählen nicht. Ein Stint ist der Abschnitt zwischen zwei Boxenstopps.
Die Zuordnung liegt in `data/setups.json` neben dem Spool. Werte und Runden
kommen aus der Bridge, das Handy ist dafür nicht nötig.

- **Fair filtern:** Fahrzeug, Strecke, trocken/nass und Mindestrunden
  einschränken. Der Vergleich zeigt eine Konfidenz und warnt bei zu wenigen
  Runden, unterschiedlichen Bedingungen, stark abweichender Rundenzahl,
  Sicherheitsänderungen (Bremsen, Reifendruck, Flügel, Sturz) und großem
  Verschleißunterschied.
- **Auto-Zuordnung:** ordnet jeden noch offenen Stint dem jüngsten Setup mit
  passendem Fahrzeug und passender Strecke zu, das vor dem Stint gespeichert
  wurde.
- **Import:** liest LMU-/rFactor-Setupdateien (`.svm`, verschachteltes JSON)
  und `Schlüssel=Wert`-Text. **Export** schreibt dasselbe Textformat.
- **App-Abgleich:** Das Handy lädt sein Setup-Log per `/api/setups/sync` hoch
  und bekommt neue Einträge zurück. Die lokale ID bleibt als `external_id`
  erhalten, damit nichts doppelt wird. Unveränderte Setups behalten Zeitstempel
  und Herkunft; nur echte Änderungen gelten als neue Version.

## Werkstatt

Im Bridge-Fenster **Werkstatt** öffnen. Dort liegen sechs lokale Auswertungen:

- **Bericht:** Kennzahlen einer Session, Stint-Tabelle mit Setup-Namen,
  Outlap-Hinweise; als Markdown im Ordner `data/reports/` speicherbar.
- **Stint-Vergleich:** zwei Stints nebeneinander – aus derselben Session oder
  aus zwei Sessions mit gleicher Strecke und gleichem Fahrzeug. Gezeigt werden
  Schnitt, Streuung, Tank und VE pro Runde sowie Reifenverschleiß pro Rad. Die
  Spalte **B − A** zeigt die Differenz ohne Kopfrechnen; positiv heißt, Stint B
  liegt höher. Die Werte kommen aus dem Archiv; der Reifenverschleiß braucht
  die 50-Hz-Spuren.
- **Stint-Prognose:** wie viele Runden Tank, VE und Reifen noch reichen,
  welcher Faktor begrenzt und wann das Boxenfenster öffnet.
- **Kurven-Coaching:** vergleicht zwei Runden derselben Session. Es findet
  Bremszonen, zeigt Zeitdelta, Apex- und Ausgangsgeschwindigkeit, Bremspunkt
  und einen kurzen Tipp pro Kurve.
- **Wetter:** aktueller Zustand aus Regen/Nässe, Reifenempfehlung und – wenn
  trockene und nasse Runden im Archiv liegen – der erwartete Zeitunterschied.
- **Fortschritt:** Bestzeit pro Session als Verlauf, mit Filter für Strecke,
  Fahrzeug und Bedingungen.

Im Hauptfenster zeigt die Zeile **FUNK** den wichtigsten Live-Hinweis des
Renningenieurs: Tank, VE, Reifen, Flagge, Boxenfenster, Delta oder Bestzeit.

## Nachlauf für alte Runden

Runden, die vor der Rundenqualität aufgezeichnet wurden, haben keine
Gründe. Ihre 50-Hz-Spuren beweisen aber zwei Fälle: `teleport`
(Distanzsprung) und `incomplete` (zu kurze oder zu dünne Spur). Das Skript
trägt sie einmalig nach:

```powershell
.venv\Scripts\python.exe scripts\backfill_reasons.py --dry-run
.venv\Scripts\python.exe scripts\backfill_reasons.py
```

Nur `invalid_reasons` wird geschrieben; Rundenzeit, Sektoren und `valid`
bleiben gleich. Danach die Bridge neu starten. Doppelklick auf
`backfill_reasons.cmd` geht auch.

## Auf dem Rig prüfen

```powershell
.venv\Scripts\python.exe scripts\probe.py
```

Das Skript öffnet `LMU_Data`, zeigt Struct-Größe, Spielversion, Fahrzeuganzahl
und einen normalisierten Frame. Wenn keine Telemetrie im Shared-Memory-Block
liegt ("No telemetry in the shared memory block."), publiziert LMU gerade
nichts (Spiel nicht gestartet oder nicht auf der Strecke).

## API

| Methode | Pfad | Zweck |
|---|---|---|
| GET | `/health` | Status ohne Token |
| GET | `/pair` | Pairing-Seite, nur Loopback |
| GET | `/engineer` | Engineer-Webansicht (Token im Browser) |
| GET | `/api/live` | aktueller Live-Snapshot |
| WS | `/ws/live?token=` | Live-Snapshot bei Änderung |
| GET | `/api/sessions` | Sessions ohne Lap-Details |
| GET | `/api/sessions/{id}` | Session inkl. Runden |
| GET | `/api/sessions/{id}/analysis` | Konsistenz + theoretisch beste Runde |
| GET | `/api/laps/{id}/samples` | 50-Hz-Spuren (Spaltenarrays) |
| GET | `/api/laps/{id}/delta?reference=` | Delta-Kurve gegen Referenzrunde |
| POST | `/api/sessions/{id}/ack` | Sync bestätigen |
| GET | `/api/strategy/learned?car=&track=` | gelernter Fuel-/VE-Verbrauch |
| GET | `/api/setups` | Setup-Archiv und Stint-Zuordnungen |
| POST | `/api/setups` | Setup anlegen |
| PUT | `/api/setups/{id}` | Setup ändern |
| DELETE | `/api/setups/{id}` | Setup löschen |
| POST | `/api/setups/{id}/link` | Setup einem Stint zuordnen |
| DELETE | `/api/setups/link?session_id=&stint_number=` | Zuordnung lösen |
| POST | `/api/setups/sync` | Setup-Liste der App idempotent übernehmen |
| POST | `/api/setups/auto-link?dry_run=` | offene Stints automatisch zuordnen |
| POST | `/api/setups/import` | Setup aus JSON/Text importieren |
| GET | `/api/setups/{id}/export` | Setup als `Schlüssel=Wert`-Text |
| GET | `/api/setups/compare?left=&right=&mode=&car=&track=&conditions=&min_laps=` | Setups fair vergleichen |
| GET | `/api/laps/{id}/coaching?reference=` | Kurvenvergleich zweier Runden |
| GET | `/api/engineer/advice` | Live-Hinweise des Renningenieurs |
| GET | `/api/sessions/{id}/forecast?target_laps=` | Stint-Prognose |
| GET | `/api/sessions/{id}/report` | Session-Bericht als JSON |
| GET | `/api/sessions/{id}/report.md` | Session-Bericht als Markdown |
| POST | `/api/sessions/{id}/report` | Bericht in `data/reports/` speichern |
| GET | `/api/weather/plan` | Wetter-Empfehlung |
| GET | `/api/progress?track=&car=&wet=` | Bestzeit-Verlauf |
| GET | `/api/diagnostics` | Quellen, Buffer, Fehler |

Token per Header `X-Bridge-Token` oder Query `?token=`. Anfragen von
`127.0.0.1` sind ohne Token erlaubt.

Das Telemetrie-Sampling läuft standardmäßig mit 50 Hz (`LMU_BRIDGE_SAMPLE_HZ`,
1–200), der Live-WebSocket mit 30 Hz. Der Stream ist über
`LMU_BRIDGE_STREAM_HZ` (1–60) anpassbar; höhere Werte liefern bei der
Dashboard-Darstellung keinen zusätzlichen Nutzen und kosten nur CPU/Akku.

## Datenlayout

```
data/
  bridge_token.txt
  setups.json
  reports/<session-id>.md
  sessions/<session-id>/
    session.json
    laps/<lap-id>.json
    samples/<lap-id>.json.gz
```

## Hinweise

- Die Shared-Memory-Strukturen sind aus S397s `SharedMemoryInterface.hpp`
  gespiegelt (vendored: `vendor/pyLMUSharedMemory`, MIT).
- LMU muss als 64-Bit-Prozess unter demselben Windows-Benutzer laufen.
- Die REST-API ist undokumentiert; die Bridge behandelt sie als optional und
  läuft ohne sie weiter.
- Autostart ist bewusst opt-in (Registry wird nur auf expliziten Aufruf
  geschrieben).
- Jede Runde trägt `invalid_reasons`: `out_lap`, `in_lap`, `invalidated`,
  `pit_lane`, `yellow`, `teleport`, `incomplete`, `short`, `slow`. Nur
  `invalidated`, `teleport`, `incomplete` und `short` machen eine Runde
  ungültig; `yellow` und `slow` markieren sie nur.
- Ein Neustart der Session (Rennen neu, Garage) schließt die Session nicht.
  Die Bridge schreibt das Ereignis `restart` und zählt es in
  `/api/diagnostics` unter `restarts`.
