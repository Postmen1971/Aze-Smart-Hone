"""Engine-Tests mit simulierten Geräten (Zeitraffer: 1 s = 5 ms)."""
import asyncio

import pytest

from aze import protokoll as P
from aze.adapter import SimulationsAdapter
from aze.speicher import Speicher
from hilfen import FENSTER_REGEL, ausfuehren, aufbau, typen, warte_bis_fertig

REGEL = "Fenster offen"


async def fenster_auf(engine, sim):
    await engine.starten()
    await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
    await warte_bis_fertig(engine, REGEL)


# --------------------------------------------------------------- Pflicht-Testfälle
def test_erfolgreiche_ausfuehrung():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        await fenster_auf(engine, sim)
        rz = engine.regeln[REGEL]
        assert sim.werte["thermo_wz"]["solltemperatur"] == 7.0
        assert len(sim.befehle) == 1                       # keine unnötigen Wiederholungen
        assert rz.letztes_ergebnis == "OK"
        assert rz.letzte_meldung == "Heizung erfolgreich abgesenkt"
        # gesendet -> angenommen -> gelesen -> bestätigt: getrennt und in dieser Reihenfolge
        ablauf = [x for x in typen(engine, REGEL) if x in (
            P.BEFEHL_GESENDET, P.BEFEHL_ANGENOMMEN, P.ZUSTAND_GELESEN, P.PRUEFUNG)]
        assert ablauf == [P.BEFEHL_GESENDET, P.BEFEHL_ANGENOMMEN, P.ZUSTAND_GELESEN, P.PRUEFUNG]
        await engine.beenden()
    ausfuehren(t())


def test_wiederholung_bis_bestaetigt():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 2
        await fenster_auf(engine, sim)
        assert len(sim.befehle) == 3                       # 1 + 2 Wiederholungen, dann Schluss
        assert engine.regeln[REGEL].letztes_ergebnis == "OK"
        await engine.beenden()
    ausfuehren(t())


def test_maximale_wiederholungen_dann_fehler():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99  # Thermostat reagiert nie
        await fenster_auf(engine, sim)
        assert len(sim.befehle) == 4                       # 1 + höchstens 3, nie mehr
        rz = engine.regeln[REGEL]
        assert rz.letztes_ergebnis == "FEHLER"
        assert rz.letzte_meldung == "Thermostat hat nicht bestätigt"
        assert any("Maximale Anzahl von 3" in e.text for e in engine.log.eintraege)
        await engine.beenden()
    ausfuehren(t())


def test_falscher_istzustand():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        sim.verhalten["thermo_wz"].falscher_wert = 5.0     # Gerät stellt 5 °C statt 7 °C ein
        await fenster_auf(engine, sim)
        assert engine.regeln[REGEL].letztes_ergebnis == "FEHLER"
        pruef = engine.log.filtern(typ=P.PRUEFUNG)
        assert all("ist 5 °C" in e.text for e in pruef)
        assert len(sim.befehle) == 4
        await engine.beenden()
    ausfuehren(t())


def test_offline_geraet_kein_blindes_schalten():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        sim.verhalten["thermo_wz"].offline = True
        await fenster_auf(engine, sim)
        assert sim.befehle == []                            # kein einziger Befehl
        assert engine.regeln[REGEL].letztes_ergebnis == "FEHLER"
        assert engine.log.filtern(typ=P.BEFEHL_NICHT_GESENDET)
        assert any("weitere Versuche abgebrochen" in e.text for e in engine.log.eintraege)
        await engine.beenden()
    ausfuehren(t())


def test_cloud_faellt_aus_keine_endlosschleife():
    async def t():
        engine, sim, uhr = aufbau(FENSTER_REGEL)
        await engine.starten()
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await asyncio.sleep(0)
        sim.cloud_erreichbar = False                        # Cloud weg nach dem Auslösen
        await warte_bis_fertig(engine, REGEL)
        assert len(sim.befehle) <= 1
        assert engine.regeln[REGEL].letztes_ergebnis in ("FEHLER", "WARNUNG")
        await engine.beenden()
    ausfuehren(t())


def test_zeitueberschreitung_bricht_ab():
    text = """REGEL "Langsam"
MAXLAUFZEIT 5 Sekunden
WENN Fensterkontakt Küche = OFFEN
DANN WARTE 60 Sekunden
MELDE "sollte nie kommen"
ENDE"""

    async def t():
        engine, sim, _ = aufbau(text)
        await engine.starten()
        await sim.extern_setzen("fenster_ku", "zustand", "OFFEN")
        await warte_bis_fertig(engine, "Langsam", 30)
        rz = engine.regeln["Langsam"]
        assert rz.letztes_ergebnis == "FEHLER"
        assert rz.letzte_meldung == "Maximale Laufzeit überschritten"
        assert not engine.log.filtern(typ=P.MELDUNG)
        await engine.beenden()
    ausfuehren(t())


# --------------------------------------------------------------- Steuerung & Sicherheit
def test_manueller_stopp_jederzeit():
    async def t():
        engine, sim, uhr = aufbau(FENSTER_REGEL)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99
        await engine.starten()
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await uhr.schlafe(3)
        assert engine.regeln[REGEL].laeuft
        await engine.stoppen(REGEL)
        assert not engine.regeln[REGEL].laeuft
        assert engine.sperren == {}                        # Sperren freigegeben
        anzahl = len(sim.befehle)
        await uhr.schlafe(40)
        assert len(sim.befehle) == anzahl                   # danach passiert nichts mehr
        await engine.beenden()
    ausfuehren(t())


def test_pausierte_regel_loest_nicht_aus_und_nicht_rueckwirkend():
    async def t():
        engine, sim, uhr = aufbau(FENSTER_REGEL)
        await engine.starten()
        engine.pausieren(REGEL)
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await uhr.schlafe(3)
        engine.aktivieren(REGEL)
        await uhr.schlafe(3)
        assert sim.befehle == []
        assert engine.regeln[REGEL].aufgabe is None
        await engine.beenden()
    ausfuehren(t())


def test_manueller_start():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        await engine.starten()
        assert await engine.manuell_starten(REGEL)
        await warte_bis_fertig(engine, REGEL)
        assert engine.regeln[REGEL].letztes_ergebnis == "OK"
        await engine.beenden()
    ausfuehren(t())


class LiveSimulation(SimulationsAdapter):
    """Tut so, als wären es echte Geräte."""
    ist_simulation = False


def test_echte_geraete_ohne_freigabe_nur_trockenlauf():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL, adapter_klasse=LiveSimulation)
        await fenster_auf(engine, sim)
        assert sim.befehle == []
        assert engine.log.filtern(typ=P.TROCKENLAUF)
        assert engine.modus == "LIVE"
        await engine.beenden()
    ausfuehren(t())


def test_echte_geraete_mit_freigabe():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL, adapter_klasse=LiveSimulation)
        engine.freigeben(REGEL)
        await fenster_auf(engine, sim)
        assert len(sim.befehle) == 1
        await engine.beenden()
    ausfuehren(t())


def test_sicherheitsrelevant_braucht_ausdrueckliche_bestaetigung():
    text = FENSTER_REGEL.replace("MAXLAUFZEIT 2 Minuten", "MAXLAUFZEIT 2 Minuten\nSICHERHEITSRELEVANT")
    engine, _, _ = aufbau(text, adapter_klasse=LiveSimulation)
    with pytest.raises(PermissionError):
        engine.freigeben(REGEL)
    engine.freigeben(REGEL, sicherheitsrelevant_bestaetigt=True)
    assert engine.regeln[REGEL].freigegeben


def test_befehlslimit_schuetzt():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL, max_befehle_pro_minute=2)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99
        await fenster_auf(engine, sim)
        assert len(sim.befehle) == 2
        assert any("Befehlslimit" in e.text for e in engine.log.eintraege)
        await engine.beenden()
    ausfuehren(t())


def test_zeitfenster():
    text = """REGEL "Nachts"
ZEITFENSTER 22:00 BIS 06:00
WENN Fensterkontakt Küche = OFFEN
DANN MELDE "nachts offen"
ENDE"""

    async def t():
        from datetime import datetime
        from aze.uhr import Uhr
        engine, sim, _ = aufbau(text)
        engine.uhr = Uhr(0.005, start=datetime(2026, 12, 9, 14, 0))
        await engine.starten()
        await sim.extern_setzen("fenster_ku", "zustand", "OFFEN")
        await engine.uhr.schlafe(2)
        assert not engine.log.filtern(typ=P.MELDUNG)
        assert any("ZEITFENSTER" in e.text for e in engine.log.filtern(typ=P.REGEL_UEBERSPRUNGEN))
        await engine.beenden()
    ausfuehren(t())


def test_nur_wenn():
    text = """REGEL "Bedingt"
WENN Fensterkontakt Küche = OFFEN
NUR WENN Thermostat Küche Solltemperatur > 25 °C
DANN MELDE "x"
ENDE"""

    async def t():
        engine, sim, uhr = aufbau(text)
        await engine.starten()
        await sim.extern_setzen("fenster_ku", "zustand", "OFFEN")
        await uhr.schlafe(2)
        assert not engine.log.filtern(typ=P.MELDUNG)
        await engine.beenden()
    ausfuehren(t())


def test_fuer_bedingung_muss_durchgehend_gelten():
    text = """REGEL "Standby"
WENN Steckdose Werkstatt = EIN
UND Leistungsaufnahme < 2 Watt
FÜR 30 Sekunden
DANN MELDE "Möglicherweise Standby"
ENDE"""

    async def t():
        engine, sim, uhr = aufbau(text)
        await engine.starten()
        await sim.extern_setzen("steckdose_ws", "schalter", "EIN")
        await sim.extern_setzen("steckdose_ws", "leistungsaufnahme", 1.0)
        await uhr.schlafe(15)
        await sim.extern_setzen("steckdose_ws", "leistungsaufnahme", 80.0)   # unterbrochen
        await uhr.schlafe(30)
        assert not engine.log.filtern(typ=P.MELDUNG)
        await sim.extern_setzen("steckdose_ws", "leistungsaufnahme", 0.5)
        await uhr.schlafe(40)
        meldungen = engine.log.filtern(typ=P.MELDUNG)
        assert [m.text for m in meldungen] == ["Möglicherweise Standby"]       # genau einmal
        await engine.beenden()
    ausfuehren(t())


def test_irgendein_geraet_offline_meldet_jedes_neue():
    text = """REGEL "Ausfall"
WENN ein Gerät = NICHT ERREICHBAR
DANN MELDE WARNUNG "Gerät {geraet} ist nicht erreichbar"
ENDE"""

    async def t():
        engine, sim, uhr = aufbau(text, abklingzeit=0)
        await engine.starten()
        await sim.offline_setzen("thermo_ku")
        await uhr.schlafe(2)
        await sim.offline_setzen("steckdose_ws")
        await uhr.schlafe(2)
        texte = [m.text for m in engine.log.filtern(typ=P.MELDUNG)]
        assert texte == ["Gerät Thermostat Küche ist nicht erreichbar",
                         "Gerät Steckdose Werkstatt ist nicht erreichbar"]
        await engine.beenden()
    ausfuehren(t())


def test_merken_und_wiederherstellen():
    async def t():
        from hilfen import WURZEL
        text = (WURZEL / "regeln" / "beispiel.aal").read_text(encoding="utf-8")
        engine, sim, uhr = aufbau(text)
        await engine.starten()
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await warte_bis_fertig(engine, "Fenster offen – Heizung absenken")
        assert sim.werte["thermo_wz"]["solltemperatur"] == 7.0
        await sim.extern_setzen("fenster_wz", "zustand", "GESCHLOSSEN")
        await warte_bis_fertig(engine, "Fenster zu – Heizung wiederherstellen")
        assert sim.werte["thermo_wz"]["solltemperatur"] == 21
        assert engine.regeln["Fenster zu – Heizung wiederherstellen"].letztes_ergebnis == "OK"
        await engine.beenden()
    ausfuehren(t())


def test_widerspruch_neuere_ausloesung_hat_vorrang():
    async def t():
        from hilfen import WURZEL
        text = (WURZEL / "regeln" / "beispiel.aal").read_text(encoding="utf-8")
        engine, sim, uhr = aufbau(text)
        assert engine.konflikte()                           # statisch erkannt
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99   # „offen“-Regel hängt in Wiederholungen
        await engine.starten()
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await uhr.schlafe(12)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 0
        await sim.extern_setzen("fenster_wz", "zustand", "GESCHLOSSEN")
        await warte_bis_fertig(engine, "Fenster zu – Heizung wiederherstellen")
        assert not engine.regeln["Fenster offen – Heizung absenken"].laeuft
        assert engine.log.filtern(typ=P.KONFLIKT)
        assert sim.werte["thermo_wz"]["solltemperatur"] == 21
        await engine.beenden()
    ausfuehren(t())


# --------------------------------------------------------------- Neustart & Versionen
def test_neustart_sicherer_zustand(tmp_path):
    async def t():
        speicher = Speicher(tmp_path)
        engine, sim, uhr = aufbau(FENSTER_REGEL, speicher=speicher)
        sim.verhalten["thermo_wz"].ignoriere_befehle = 99
        await engine.starten()
        engine.pausieren(REGEL)
        engine.aktivieren(REGEL)
        await sim.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await uhr.schlafe(3)
        assert speicher.laufend() == [REGEL]
        # „Stromausfall“: Engine verschwindet, ohne sauber zu beenden
        for a in engine._hintergrund:
            a.cancel()
        engine.regeln[REGEL].aufgabe.cancel()
        await asyncio.sleep(0.01)
        speicher.laufend_setzen([REGEL])   # so stand es zum Zeitpunkt des Ausfalls auf der Platte

        # Neustart mit frischem Speicher-Objekt; Fenster ist noch offen
        speicher2 = Speicher(tmp_path)
        engine2, sim2, uhr2 = aufbau(None, speicher=speicher2)
        await sim2.extern_setzen("fenster_wz", "zustand", "OFFEN")
        await engine2.starten()
        await uhr2.schlafe(3)
        assert REGEL in engine2.regeln                      # Regel aus Speicher geladen
        assert any("Neustart unterbrochen" in e.text for e in engine2.log.eintraege)
        assert sim2.befehle == []                           # nicht blind weitergemacht
        assert speicher2.laufend() == []
        await engine2.beenden()
    ausfuehren(t())


def test_gemerkte_werte_ueberleben_neustart(tmp_path):
    async def t():
        text = "REGEL \"Merken\"\nWENN Fensterkontakt Küche = OFFEN\nDANN MERKE Thermostat Küche Solltemperatur\nENDE"
        engine, sim, _ = aufbau(text, speicher=Speicher(tmp_path))
        await engine.starten()
        await sim.extern_setzen("fenster_ku", "zustand", "OFFEN")
        await warte_bis_fertig(engine, "Merken")
        await engine.beenden()
        assert Speicher(tmp_path).gemerkt() == {"thermo_ku.solltemperatur": 20}
    ausfuehren(t())


def test_versionierung(tmp_path):
    speicher = Speicher(tmp_path)
    engine, _, _ = aufbau(None, speicher=speicher)
    engine.regeln_laden(FENSTER_REGEL)
    engine.regeln_laden(FENSTER_REGEL)                      # unverändert -> gleiche Version
    assert engine.regeln[REGEL].version == 1
    engine.freigeben(REGEL)
    engine.regeln_laden(FENSTER_REGEL.replace("WARTE 7 Sekunden", "WARTE 8 Sekunden"))
    assert engine.regeln[REGEL].version == 2
    assert not engine.regeln[REGEL].freigegeben             # Änderung braucht neue Freigabe
    assert len(speicher.versionen(REGEL)) == 2


def test_geheimnisse_werden_nicht_protokolliert():
    engine, _, _ = aufbau(None)
    engine.log.schreibe(P.SYSTEM, "Test", access_id="abc", daten={"token": "geheim123", "ok": 1})
    e = engine.log.eintraege[-1]
    assert "geheim123" not in str(e) and "abc" not in str(e.daten)
    assert e.daten["daten"]["ok"] == 1


def test_status_fuer_dashboard():
    async def t():
        engine, sim, _ = aufbau(FENSTER_REGEL)
        await fenster_auf(engine, sim)
        s = engine.status()
        assert s["modus"] == "SIMULATION"
        thermo = next(g for g in s["geraete"] if g["id"] == "thermo_wz")
        assert thermo["online"] is True
        assert thermo["werte"]["Solltemperatur"]["wert"] == 7.0
        assert thermo["werte"]["Temperatur"]["wert"] == 20.5   # Isttemperatur getrennt vom Sollwert
        assert s["regeln"][0]["ampel"] == "OK"
        await engine.beenden()
    ausfuehren(t())
