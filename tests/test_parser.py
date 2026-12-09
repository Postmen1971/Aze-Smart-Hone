import json

import pytest

from aze.aal import AALFehler, als_dict, aus_dict, parse
from aze.aal.modell import (Ergebnis, Erreichbar, Melde, Nicht, Pruefe, Setze, Und,
                            Vergleich, Warte, Wenn, Wiederhole)
from hilfen import WURZEL, register

# Die Beispielregel genau so, wie sie in der Projektbeschreibung steht
ORIGINAL = """REGEL "Fenster offen – Heizung absenken"

WENN Fensterkontakt Wohnzimmer = OFFEN
DANN Thermostat Wohnzimmer Solltemperatur = 7 °C

WARTE 7 Sekunden
PRÜFE Thermostat Wohnzimmer Solltemperatur = 7 °C

WENN NICHT ERREICHT
  WIEDERHOLE höchstens 3 Versuche:
    SETZE Thermostat Wohnzimmer Solltemperatur = 7 °C
    WARTE 10 Sekunden
    PRÜFE Thermostat Wohnzimmer Solltemperatur = 7 °C

WENN ERREICHT
  MELDE "Heizung erfolgreich abgesenkt"
SONST
  MELDE "Thermostat hat nicht bestätigt"
  PROTOKOLLIERE Fehler

ENDE
"""


def test_originalbeispiel_wird_verstanden():
    [r] = parse(ORIGINAL, register())
    assert r.name == "Fenster offen – Heizung absenken"
    assert isinstance(r.ausloeser, Vergleich)
    assert (r.ausloeser.geraet, r.ausloeser.eigenschaft, r.ausloeser.wert) == ("fenster_wz", "zustand", "OFFEN")
    setze, warte, pruefe, wenn1, wenn2 = r.aktionen
    assert isinstance(setze, Setze) and setze.wert == 7.0 and setze.geraet == "thermo_wz"
    assert isinstance(warte, Warte) and warte.sekunden == 7
    assert isinstance(pruefe, Pruefe)
    assert isinstance(wenn1.bedingung, Nicht) and isinstance(wenn1.bedingung.teil, Ergebnis)
    [schleife] = wenn1.dann
    assert isinstance(schleife, Wiederhole) and schleife.max_versuche == 3
    assert [type(a) for a in schleife.aktionen] == [Setze, Warte, Pruefe]
    assert isinstance(wenn2.dann[0], Melde) and len(wenn2.sonst) == 2


def test_beispieldatei_parst():
    text = (WURZEL / "regeln" / "beispiel.aal").read_text(encoding="utf-8")
    regeln = parse(text, register())
    assert [r.name for r in regeln] == [
        "Fenster offen – Heizung absenken", "Fenster zu – Heizung wiederherstellen",
        "Werkstatt Standby", "Gerät nicht erreichbar"]
    standby = regeln[2]
    assert standby.fuer_sekunden == 600
    assert isinstance(standby.ausloeser, Und)
    # Kurzform „UND Leistungsaufnahme < 2 Watt“ gehört zur Steckdose
    assert standby.ausloeser.teile[1].geraet == "steckdose_ws"
    assert standby.ausloeser.teile[1].einheit == "W"
    offline = regeln[3]
    assert isinstance(offline.ausloeser, Erreichbar) and offline.ausloeser.geraet is None


def test_json_hin_und_zurueck():
    [r] = parse(ORIGINAL, register())
    daten = json.loads(json.dumps(als_dict(r), ensure_ascii=False))
    assert aus_dict(daten) == r


def test_kleinschreibung_und_ascii_umlaute():
    text = """regel "klein"
wenn fensterkontakt wohnzimmer = offen
dann pruefe thermostat wohnzimmer solltemperatur = 7 grad
ende"""
    [r] = parse(text, register())
    assert isinstance(r.aktionen[0], Pruefe)


def test_einzeilige_wenn_sonst_und_zeitfenster():
    text = """REGEL "Kurz"
ZEITFENSTER 22:00 BIS 06:00
WENN Fensterkontakt Küche = OFFEN DANN MELDE "Küche offen"
ENDE

REGEL "Zwei"
WENN Fensterkontakt Küche = OFFEN
DANN PRÜFE Thermostat Küche Solltemperatur > 10 °C
WENN ERREICHT DANN MELDE "warm"
SONST MELDE "kalt"
ENDE"""
    a, b = parse(text, register())
    assert a.zeitfenster == ["22:00", "06:00"]
    assert isinstance(a.aktionen[0], Melde)
    assert isinstance(b.aktionen[1], Wenn) and b.aktionen[1].sonst[0].text == "kalt"


@pytest.mark.parametrize("text, erwartet", [
    ('REGEL "x"\nWENN Fensterkontakt Bad = OFFEN\nDANN STOPPE\nENDE', "Unbekanntes Gerät"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN STOPPE', "ENDE fehlt"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN WIEDERHOLE 50 MAL:\n  STOPPE\nENDE', "Höchstens 10"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN SOLANGE Fensterkontakt Küche = OFFEN:\n  WARTE 1 Sekunden\nENDE',
     "SOLANGE braucht eine Grenze"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN SETZE Thermostat Küche Temperatur = 20 °C\nENDE',
     "nur gelesen"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN SETZE Thermostat Küche Solltemperatur = 7 Watt\nENDE',
     "Falsche Einheit"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = HALB\nDANN STOPPE\nENDE', "kein gültiger Zustand"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN SETZE Thermostat Küche Solltemperatur = 50 °C\nENDE',
     "Maximum"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN WARTE 5\nENDE', "Einheit fehlt"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN TANZE\nENDE', "Unbekannter Befehl"),
    ('REGEL "x"\nWENN Fensterkontakt Küche = OFFEN\nDANN WENN ERREICHT\nMELDE "a"\nENDE', "eingerückte Aktionen"),
    ('REGEL "x"\nMAXLAUFZEIT 5 Stunden\nWENN Fensterkontakt Küche = OFFEN\nDANN STOPPE\nENDE', "höchstens 60 Minuten"),
])
def test_verstaendliche_fehler(text, erwartet):
    with pytest.raises(AALFehler) as f:
        parse(text, register())
    assert erwartet in str(f.value)
    assert f.value.zeile is not None


def test_hinweis_wenn_wartezeit_laenger_als_laufzeit():
    text = """REGEL "Lang"
MAXLAUFZEIT 30 Sekunden
WENN Fensterkontakt Küche = OFFEN
DANN WIEDERHOLE 3 MAL:
  WARTE 20 Sekunden
ENDE"""
    [r] = parse(text, register())
    assert any("MAXLAUFZEIT" in h for h in r.hinweise)
    assert any("kein PRÜFE" in h for h in r.hinweise)


def test_parsen_ohne_register_moeglich():
    [r] = parse(ORIGINAL)
    assert r.ausloeser.geraet is None and r.ausloeser.ref == "Fensterkontakt Wohnzimmer"
