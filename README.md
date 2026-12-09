# AZE Smart Home / AZE Automation Studio

Eigene, deutschsprachige Smart-Home-Automatisierung, die einfacher sein soll als Home Assistant.
Leitlinie: **Erst zuverlässig simulieren, dann sicher anbinden, dann schrittweise erweitern.**

## Stand (Schritt 1–4 und 6 von 10)

| Baustein | Stand |
|---|---|
| AAL-Sprache, Syntax festgelegt ([docs/AAL-Syntax.md](docs/AAL-Syntax.md)) | ✅ fertig |
| AAL-Parser mit deutschen Fehlermeldungen + JSON-Regelmodell (für späteren grafischen Editor) | ✅ fertig |
| Automatisierungs-Engine | ✅ fertig, **getestet nur mit simulierten Geräten** |
| Simulierte Geräte (inkl. Fehlerfälle) | ✅ fertig |
| Protokoll, Versionierung, Neustart-Verhalten | ✅ fertig |
| Dashboard für Fire Max 11 (Übersicht, Regeln, Protokoll, Regel-Editor, NOT-STOPP) | ✅ fertig, mit simulierten Geräten |
| Tuya-Cloud-Adapter | 🟡 **nur lesend**, Schalten gesperrt; noch nicht mit echten Zugangsdaten getestet ([Anleitung](docs/Tuya-Anbindung.md)) |
| Schalten echter Geräte | ❌ Schritt 7, erst mit einer ungefährlichen Steckdose |
| Raspberry-Pi-Betrieb | ❌ später (Code ist dafür vorbereitet: reines Python, keine Zusatzpakete) |

Es wird **kein echtes Gerät geschaltet**. Für die Tuya-Anbindung kommt später ein eigener Adapter dazu;
Regeln müssen dafür nicht geändert werden.

## Ausprobieren

Benötigt nur Python 3.10 oder neuer, keine weiteren Pakete (für die Tests: `pytest`).

```bash
python -m aze pruefe regeln/beispiel.aal          # Regeln prüfen
python -m aze pruefe regeln/beispiel.aal --json   # Regelmodell als JSON anzeigen
python -m aze demo                                # Fenster auf/zu simulieren
python -m aze demo --stur                         # Thermostat ignoriert die ersten 2 Befehle
python -m aze demo --kaputt                       # Thermostat reagiert nie -> Fehler nach 3 Versuchen
python -m aze demo --offline                      # Thermostat offline -> kein Befehl wird gesendet
python -m aze server                              # Engine + Dashboard: http://127.0.0.1:8080/
python -m aze server --host 0.0.0.0               # im Heimnetz (Fire-Tablet), zeigt eine PIN an
python -m aze tuya-inventar                       # echte Tuya-Geräte auflisten (nur lesen)
python -m pytest                                  # alle Tests
```

### Dashboard auf dem Fire Max 11

1. Auf dem PC `python -m aze server --host 0.0.0.0` starten. Die angezeigte PIN merken.
2. Am Fire Max 11 im Browser (Silk) `http://<IP-des-PCs>:8080/` öffnen.
   Die IP des PCs steht z. B. in der Fritzbox unter Heimnetz → Netzwerk.
3. Zum Steuern fragt das Dashboard einmal nach der PIN. Anschauen geht ohne PIN.
4. Tipp: Im Silk-Menü „Zum Startbildschirm hinzufügen“ – dann startet es wie eine App.

Die Windows-Firewall fragt beim ersten Start evtl., ob Python im privaten Netzwerk erlaubt sein soll – dort „Zulassen“ wählen.
Eine eigene PIN kann man über die Umgebungsvariable `AZE_PIN` festlegen.

Die Demo läuft im Zeitraffer (`--zeitraffer 1` = Echtzeit).

## Aufbau

```
aze/
  aal/modell.py        Regelmodell (dasselbe JSON soll später der grafische Editor erzeugen)
  aal/parser.py        AAL-Text -> Regelmodell
  geraete.py           Geräteregister (Namen, Eigenschaften, Einheiten, Grenzen)
  engine.py            Automatisierungs-Engine
  adapter/basis.py     Schnittstelle für Geräteadapter
  adapter/simulation.py  simulierte Geräte mit einstellbaren Fehlern
  protokoll.py         Ereignisprotokoll (Geheimnisse werden entfernt)
  speicher.py          Regelversionen, Status, gemerkte Werte (JSON, atomar geschrieben)
  uhr.py               Uhr mit Zeitraffer für Tests
  server.py            Webserver + API für das Dashboard (nur Standardbibliothek)
  web/dashboard.html   Dashboard (eine Datei, Touch-optimiert)
  adapter/tuya.py      Tuya-Cloud-Adapter (nur lesend)
config/geraete.beispiel.json   Beispielgeräte (ohne Zugangsdaten!)
regeln/beispiel.aal            Beispielregeln
tests/                         automatische Tests
```

## Sicherheit

* Zugangsdaten gehören **nie** in dieses (öffentliche) Repository, sondern später in Umgebungsvariablen
  bzw. eine lokale Datei, die in `.gitignore` steht.
* Standard ist Simulation. Mit echtem Adapter läuft jede Regel im Trockenlauf, bis sie freigegeben ist.
* Feste Grenzen: max. 10 Wiederholungen, max. 60 Minuten Laufzeit, max. 30 Befehle/Minute.

## Offene Entscheidungen

* Welche Tuya-Geräte und Datenpunkte werden tatsächlich unterstützt?
* Welche Region nutzt das Smart-Life-Konto?
* Welcher kostenlose Vermittlungsdienst eignet sich für den Onlinebetrieb?
* Welche Regeln sollen neben Fenster/Thermostat zuerst umgesetzt werden?
