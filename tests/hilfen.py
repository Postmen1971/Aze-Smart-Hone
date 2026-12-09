import asyncio
import json
from pathlib import Path

from aze.adapter import SimulationsAdapter
from aze.engine import Engine
from aze.geraete import GeraeteRegister
from aze.uhr import Uhr

WURZEL = Path(__file__).resolve().parent.parent
KONFIG = json.loads((WURZEL / "config" / "geraete.beispiel.json").read_text(encoding="utf-8"))
FAKTOR = 0.005   # 1 virtuelle Sekunde = 5 ms

FENSTER_REGEL = """
REGEL "Fenster offen"
MAXLAUFZEIT 2 Minuten
WENN Fensterkontakt Wohnzimmer = OFFEN
DANN SETZE Thermostat Wohnzimmer Solltemperatur = 7 °C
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
  MELDE WARNUNG "Thermostat hat nicht bestätigt"
  PROTOKOLLIERE Fehler
ENDE
"""


def register():
    return GeraeteRegister.aus_dict(KONFIG)


def aufbau(regeltext=None, speicher=None, adapter_klasse=SimulationsAdapter, **engine_args):
    reg = register()
    uhr = Uhr(FAKTOR)
    sim = adapter_klasse.aus_konfiguration(reg, KONFIG, uhr)
    engine = Engine(reg, sim, uhr=uhr, speicher=speicher, **engine_args)
    if regeltext:
        engine.regeln_laden(regeltext)
    return engine, sim, uhr


async def warte_bis_fertig(engine, name, max_virtuell=600):
    rz = engine.regeln[name]
    for _ in range(int(max_virtuell)):
        if rz.aufgabe is not None and rz.aufgabe.done():
            return
        await engine.uhr.schlafe(1)
    raise AssertionError(f"Regel {name} wurde nicht fertig")


def ausfuehren(coro):
    return asyncio.run(coro)


def typen(engine, regel=None):
    return [e.typ for e in engine.log.eintraege if regel is None or e.regel == regel]
