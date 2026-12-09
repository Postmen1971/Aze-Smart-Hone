# AAL – AZE Automationssprache (Version 0.1)

Verbindliche Schreibweise. Groß-/Kleinschreibung ist egal, Umlaute dürfen
auch als `ue`, `oe`, `ae` geschrieben werden (`PRUEFE` = `PRÜFE`).
Zeilen mit `#` oder `//` am Anfang sind Kommentare.

## Aufbau einer Regel

```
REGEL "Name der Regel"
[MAXLAUFZEIT 2 Minuten]          # Standard 5 Minuten, höchstens 60 Minuten
[ZEITFENSTER 06:00 BIS 22:00]    # auch über Mitternacht: 22:00 BIS 06:00
[SICHERHEITSRELEVANT]            # braucht ausdrücklich bestätigte Freigabe

WENN <Bedingung>                 # genau ein Auslöser
[UND <Bedingung>]                # weitere Zeilen mit UND / ODER
[FÜR 10 Minuten]                 # Bedingung muss so lange ununterbrochen gelten
[NUR WENN <Bedingung>]           # Sicherheitsbedingung beim Start

DANN <Aktion>
<Aktion>
...
ENDE
```

Der Auslöser reagiert auf den **Wechsel** von „nicht erfüllt“ zu „erfüllt“.
Ein Fenster, das offen bleibt, löst also nur einmal aus.

## Geräte ansprechen

`<Gerätename> [<Eigenschaft>]`, z. B. `Thermostat Wohnzimmer Solltemperatur`.
Fehlt die Eigenschaft, gilt die Standard-Eigenschaft des Geräts
(`Fensterkontakt Wohnzimmer` = dessen `Zustand`). Direkt nach einem Gerät darf
man es weglassen: `UND Leistungsaufnahme < 2 Watt`.

Die Gerätenamen kommen aus `config/geraete.*.json`.

## Bedingungen

| Schreibweise | Bedeutung |
|---|---|
| `Gerät Eigenschaft = Wert` | gleich (Zahlen mit Toleranz aus der Gerätekonfiguration) |
| `≠ != < > <= >=` | Vergleiche (bei Zuständen nur `=` und `≠`) |
| `Gerät NICHT ERREICHBAR` / `Gerät = NICHT ERREICHBAR` | Gerät offline |
| `ein Gerät NICHT ERREICHBAR` | irgendein Gerät offline (meldet jedes neu ausgefallene) |
| `ERREICHT` / `NICHT ERREICHT` / `UNKLAR` | Ergebnis der letzten `PRÜFE` |
| `UND`, `ODER`, `NICHT`, `( … )` | verknüpfen |
| `… = GEMERKT` | vergleicht mit dem per `MERKE` gespeicherten Wert |

Werte: Zahlen mit Einheit (`7 °C`, `7 Grad`, `2 Watt`, `7,5 °C`) oder Zustände
(`OFFEN`, `GESCHLOSSEN`, `EIN`, `AUS`).

## Aktionen

| Befehl | Wirkung |
|---|---|
| `SETZE Gerät Eigenschaft = Wert` | Befehl senden (auch ohne `SETZE` direkt hinter `DANN`) |
| `MERKE Gerät Eigenschaft` | aktuellen Wert speichern (überlebt Neustart) |
| `STELLE Gerät Eigenschaft WIEDER HER` | gemerkten Wert setzen (= `SETZE … = GEMERKT`) |
| `WARTE 7 Sekunden` | warten (Sekunden / Minuten / Stunden) |
| `PRÜFE <Bedingung>` | Zustand **frisch vom Gerät** lesen → ERREICHT / NICHT ERREICHT / UNKLAR |
| `WENN <Bedingung>` + eingerückter Block, optional `SONST` + Block | Verzweigung |
| `WENN ERREICHT DANN MELDE "…"` | Kurzform in einer Zeile, ebenso `SONST MELDE "…"` |
| `WIEDERHOLE höchstens 3 Versuche:` + Block | höchstens 10; endet sofort, wenn eine `PRÜFE` im Block ERREICHT ergibt, und bricht bei UNKLAR ab |
| `SOLANGE <Bedingung> HÖCHSTENS 5 MAL:` + Block | Grenze ist Pflicht (max. 100) |
| `MELDE [INFO\|WARNUNG\|FEHLER] "Text"` | Meldung; `{geraet}`, `{regel}`, `{zeit}` werden ersetzt |
| `PROTOKOLLIERE [Stufe] "Text"` / `PROTOKOLLIERE Fehler` | Protokolleintrag |
| `STOPPE` | Regel sofort sicher beenden |
| `UND <Aktion>` | erlaubt, bedeutet einfach „noch eine Aktion“ |

Blöcke werden durch **Einrückung** gebildet (Leerzeichen oder Tab).

## Was die Engine garantiert

* `SETZE` allein bedeutet nie Erfolg. Erst `PRÜFE` bestätigt.
  Im Protokoll stehen getrennt: `BEFEHL_GESENDET` → `BEFEHL_ANGENOMMEN` → `ZUSTAND_GELESEN` → `PRUEFUNG`.
* Solltemperatur und Raumtemperatur sind getrennte Eigenschaften.
* Ist ein Gerät offline, wird kein Befehl gesendet und Wiederholungen werden abgebrochen.
* Höchstens 30 Befehle pro Minute insgesamt (einstellbar).
* Eine Regel läuft nie doppelt; zu schnelle Neuauslösungen (< 2 s) werden ignoriert.
* Wollen zwei Regeln dasselbe Ziel steuern, hat die neuere Vorrang, außer die ältere ist sicherheitsrelevant.
* Nach einem Neustart wird nichts automatisch fortgesetzt oder nachgeholt.
* Ohne Freigabe schaltet eine Regel echte Geräte nicht (Trockenlauf).
  Jede geänderte Regel verliert ihre Freigabe.

## Noch nicht enthalten

`SONST WENN` (stattdessen ein `WENN` eingerückt unter `SONST`), Variablen,
Rechnen mit Werten, Sonnenauf-/-untergang als Auslöser.
