# AZE Smart Home / AZE Automation Studio

Eigene, deutschsprachige Smart-Home-Automatisierung, die einfacher sein soll als Home Assistant.
Leitlinie: **Erst zuverlässig simulieren, dann sicher anbinden, dann schrittweise erweitern.**

## Stand (Schritt 1–3 von 10)

| Baustein | Stand |
|---|---|
| AAL-Sprache, Syntax festgelegt ([docs/AAL-Syntax.md](docs/AAL-Syntax.md)) | ✅ fertig |
| AAL-Parser mit deutschen Fehlermeldungen + JSON-Regelmodell (für späteren grafischen Editor) | ✅ fertig |
| Automatisierungs-Engine | ✅ fertig, **getestet nur mit simulierten Geräten** |
| Simulierte Geräte (inkl. Fehlerfälle) | ✅ fertig |
| Protokoll, Versionierung, Neustart-Verhalten | ✅ fertig |
| Dashboard für Fire Max 11 | ⏳ nächster Schritt (Schritt 4) |
| Tuya-Cloud-Anbindung | ❌ noch nicht vorhanden – erst Region, API und Datenpunkte prüfen |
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
python -m pytest                                  # alle Tests
```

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
