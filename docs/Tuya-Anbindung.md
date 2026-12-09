# Smart Life / Tuya anbinden – Schritt für Schritt

Stand: Der Tuya-Adapter kann **nur lesen**. Schalten ist im Code gesperrt.
Er wurde bisher nur mit nachgebildeten Antworten getestet, noch nicht mit echten Zugangsdaten.

## 1. Tuya-Entwicklerkonto und Projekt (einmalig, am PC)

1. In der **Smart-Life-App** nachsehen: Ich → Einstellungen → Konto und Sicherheit → Region.
   Deutschland gehört zum Rechenzentrum **Central Europe** (Frankfurt).
2. Auf **iot.tuya.com** anmelden. Ist die Seite auf Chinesisch, oben rechts die Sprache auf Englisch stellen.
   Die Region beim Registrieren ist nicht entscheidend – wichtig ist das Rechenzentrum des Projekts.
3. Cloud → Development → **Create Cloud Project**
   - Development Method: **Smart Home**
   - Data Center: **Central Europe Data Center**
   - Später änderbar unter: Projekt → Overview → Edit → Data Center
4. Dienste hinzufügen: *Industry Basic Service*, *Smart Home Basic Service*, *Device Status Notification*.
5. Projekt → **Devices** → **Link Tuya App Account** → **Add App Account**.
   Oben rechts muss „Central Europe“ ausgewählt sein. QR-Code mit der Smart-Life-App scannen
   (in der App unter „Ich“ oben rechts das Scan-Symbol).
   **Nicht** unter „Users“ verknüpfen – dann liefert die Schnittstelle 0 Geräte.
6. Unter **All Devices** müssen jetzt deine Geräte stehen.

**Kosten:** Nichts kaufen. Wenn „IoT Core“ abläuft: Cloud → Cloud Services → IoT Core →
„View details“ → kostenlose Verlängerung beantragen.

## 2. Zugangsdaten lokal hinterlegen

Projekt → **Overview** → *Access ID* und *Access Secret*.

```bash
cp config/zugang.vorlage.json config/zugang.json
# config/zugang.json öffnen und access_id / access_secret eintragen, region "eu"
```

`config/zugang.json` wird **nie** zu GitHub hochgeladen (steht in `.gitignore`).
Zugangsdaten nicht in den Chat kopieren.

## 3. Geräte-Inventar erstellen (nur lesen)

```bash
python -m aze tuya-inventar
```

Listet alle Geräte mit ihren Datenpunkten (z. B. `temp_set = 70`) und speichert
`daten/tuya-inventar.json`. Diese Datei enthält **keinen** local_key und keine Zugangsdaten
und kann zur Auswertung weitergegeben werden.

## 4. Danach (gemeinsam)

Aus dem Inventar entsteht `config/geraete.json` mit echten `tuya_id`, `datenpunkt`,
`skala` und `abbildung`. Dann:

```bash
python -m aze server --tuya --geraete config/geraete.json
```

Das Dashboard zeigt dann die **echten** Werte. Regeln laufen im Trockenlauf und schalten nichts.
Schreiben wird erst in Schritt 7 mit einer ungefährlichen Steckdose freigeschaltet.
